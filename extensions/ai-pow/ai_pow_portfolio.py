# SPDX-License-Identifier: MIT
"""Multi-project portfolio collector, strict public sanitizer, and live monitor server.

Aggregates multiple Git repositories under named project groups (e.g. Laintas -> N repos)
into a strictly sanitized public snapshot containing ONLY:
  1. Total token usage and token source breakdown (by model/source and by repo)
  2. Project & repository maintenance duration (from Git root commit history)
  3. Per-repository code volume and effectiveness (feature expansion / evolution / rework),
     fusing Git commit history with AI-PoW pre-commit observations when available.

Security boundary:
  No source code, diffs, file paths, commit messages, author identities, prompts,
  or local filesystem paths are ever included in the public snapshot, HTML, or HTTP API.
"""
from __future__ import annotations

import base64
from collections import Counter, defaultdict, deque
from datetime import datetime, timezone
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import threading
import time
from urllib.parse import urlparse

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "ai-pow" / "projects.json"
MAX_GIT_LOG_BYTES = 16 * 1024 * 1024
MAX_BLOB_SCAN_BYTES = 64 * 1024 * 1024
MAX_SINGLE_BLOB_BYTES = 2 * 1024 * 1024
MAX_COMMITS_ANALYZED = 4000
REWORK_WINDOW_SECONDS = 14 * 86400

_AGENT_FILE_CACHE = {}
_AGENT_CACHE_LOCK = threading.Lock()
_GIT_REPO_CACHE = {}
_GIT_CACHE_LOCK = threading.Lock()

IGNORED_DIRS = frozenset({
    ".git", ".ai-pow", ".laintas", ".claude", ".codex", ".venv", "venv",
    "node_modules", "vendor", "dist", "build", "out", "target", "coverage",
    "__pycache__", ".next", ".nuxt", ".cache", ".pytest_cache", ".mypy_cache",
    "backups", "backup", "pods", "third_party", "3rdparty",
})

IGNORED_FILENAMES = frozenset({
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lockb", "bun.lock",
    "cargo.lock", "poetry.lock", "uv.lock", "composer.lock", "gemfile.lock",
    "go.sum", "pipfile.lock", "shrinkwrap.json", "flake.lock",
})

IGNORED_EXTENSIONS = frozenset({
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".svg", ".avif",
    ".pdf", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".rar",
    ".woff", ".woff2", ".ttf", ".otf", ".eot",
    ".mp3", ".mp4", ".wav", ".ogg", ".webm", ".mov", ".avi",
    ".wasm", ".pyc", ".pyo", ".so", ".dylib", ".dll", ".exe", ".o", ".a",
    ".sqlite", ".sqlite3", ".db", ".bin", ".dat", ".onnx", ".pt", ".safetensors",
    ".map", ".jar", ".class", ".apk", ".ipa", ".dmg", ".deb", ".rpm",
})

FORBIDDEN_PUBLIC_KEYS = frozenset({
    "content", "source_code", "snippet", "body", "diff", "patch", "file_path", "path",
    "local_path", "root", "cwd", "subject", "commit_message", "title_raw",
    "prompt", "message", "author", "email", "remote", "url", "files_list",
})


def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts_to_iso(ts):
    if ts is None:
        return None
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")
    return slug or "project"


def _is_source_path(rel_path):
    """Return True if a Git-tracked relative path counts as project source code."""
    if not rel_path:
        return False
    norm = rel_path.replace("\\", "/")
    parts = norm.split("/")
    for part in parts[:-1]:
        if part.lower() in IGNORED_DIRS:
            return False
    name = parts[-1].lower()
    if name in IGNORED_FILENAMES or name.endswith(".min.js") or name.endswith(".min.css"):
        return False
    _, dot, ext = name.rpartition(".")
    if dot and ("." + ext) in IGNORED_EXTENSIONS:
        return False
    return True


def _run_git(root, *args, limit=MAX_GIT_LOG_BYTES, timeout=20, stdin_bytes=None):
    """Bounded Git subprocess runner with strict timeout and byte limit."""
    proc = subprocess.Popen(
        ["git", "-C", str(root), *args],
        stdin=subprocess.PIPE if stdin_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    timer = threading.Timer(timeout, proc.kill)
    timer.daemon = True
    timer.start()
    try:
        if stdin_bytes is not None:
            def _feed():
                try:
                    proc.stdin.write(stdin_bytes)
                except BrokenPipeError:
                    pass
                finally:
                    try:
                        proc.stdin.close()
                    except OSError:
                        pass
            feeder = threading.Thread(target=_feed, daemon=True)
            feeder.start()
        chunks = []
        total = 0
        while True:
            chunk = proc.stdout.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                proc.kill()
                chunks.append(chunk[:max(0, limit - (total - len(chunk)))])
                break
            chunks.append(chunk)
        code = proc.wait()
        data = b"".join(chunks)
        return data if code == 0 else None
    finally:
        timer.cancel()
        timer.join()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        if proc.stdout:
            proc.stdout.close()


def _resolve_git_root_and_dir(path):
    p = Path(path).expanduser().resolve()
    out = _run_git(p, "rev-parse", "--show-toplevel", "--git-dir", limit=4096, timeout=8)
    if not out:
        raise ValueError(f"Not a Git repository: {p.name}")
    lines = out.decode("utf-8", "replace").splitlines()
    if len(lines) < 2:
        raise ValueError(f"Could not resolve Git directory: {p.name}")
    root = Path(lines[0]).resolve()
    git_dir = Path(lines[1])
    if not git_dir.is_absolute():
        git_dir = (p / git_dir).resolve()
    return root, git_dir


def normalize_agent_label(source):
    """Map raw recorder/adapter source names into clean Agent names (Claude Code, Codex, Laintas CLI, etc.)."""
    raw = str(source or "").strip()
    low = raw.lower().replace("_", "-")
    if not low or low in {"generic", "unknown", "other"}:
        return "Other Agent"
    if "claude" in low:
        return "Claude Code"
    if "codex" in low:
        return "Codex"
    if "laintas" in low:
        return "Laintas CLI"
    if "opencode" in low:
        return "OpenCode"
    if "gemini" in low:
        return "Gemini CLI"
    if "antigravity" in low:
        return "Antigravity"
    if "cursor" in low:
        return "Cursor"
    if "aider" in low:
        return "Aider"
    return raw.replace("-", " ").replace("_", " ").title()[:40]


def normalize_model_label(model_name, source=None):
    """Turn raw provider model IDs into clean, readable labels for the Token Source chart."""
    raw = str(model_name or "").strip()
    low = raw.lower()
    if not raw or low in {"unknown", "(default)", "default", "<synthetic>"}:
        src = str(source or "").strip()
        if src:
            return normalize_agent_label(src)
        return "Other"
    # Strip provider prefixes like anthropic/, openai/, google/, openrouter/
    if "/" in raw:
        raw = raw.split("/")[-1]
        low = raw.lower()
    # Strip trailing date/release stamps (-20260205, -2025-08-07, -ga-260731, -260617)
    cleaned = re.sub(r"[-@](?:ga-)?(?:20\d{2}[-]?\d{2}[-]?\d{2}|\d{6,8})$", "", raw, flags=re.IGNORECASE)
    # Strip reasoning-effort suffixes (-high, -medium, -low)
    cleaned = re.sub(r"-(?:high|medium|low)$", "", cleaned, flags=re.IGNORECASE)
    clow = cleaned.lower()
    if clow.startswith("claude-"):
        body = cleaned[len("claude-"):]
        parts = body.split("-")
        tokens = []
        i = 0
        while i < len(parts):
            if parts[i].isdigit() and i + 1 < len(parts) and parts[i + 1].isdigit():
                tokens.append(f"{parts[i]}.{parts[i + 1]}")
                i += 2
            else:
                tokens.append(parts[i].capitalize())
                i += 1
        return "Claude " + " ".join(tokens)
    if clow.startswith("gpt-"):
        return "GPT-" + cleaned[4:].replace("-codex", " Codex").replace("-mini", " Mini")
    if clow.startswith("o1") or clow.startswith("o3") or clow.startswith("o4"):
        return "OpenAI " + cleaned
    if clow.startswith("codex"):
        return "Codex" + ("" if clow == "codex" else " " + cleaned[5:].lstrip("-"))
    if clow.startswith("gemini-"):
        parts = cleaned[len("gemini-"):].split("-")
        return "Gemini " + " ".join(p.capitalize() for p in parts)
    if clow.startswith("deepseek-"):
        tail = cleaned[len("deepseek-"):]
        tlow = tail.lower()
        if tlow in {"reasoner", "r1"}:
            return "DeepSeek R1"
        if tlow in {"chat", "v3"}:
            return "DeepSeek V3"
        parts = tail.split("-")
        return "DeepSeek " + " ".join(p.upper() if re.match(r"^v\d", p, re.I) else p.capitalize() for p in parts)
    if clow.startswith("glm-"):
        body = cleaned[4:]
        # glm-5-2 -> GLM-5.2
        body = re.sub(r"^(\d+)-(\d+)$", r"\1.\2", body)
        return "GLM-" + body
    if clow.startswith("kimi-"):
        parts = cleaned[5:].split("-")
        return "Kimi " + " ".join(p.upper() if re.match(r"^k\d", p, re.I) else p.capitalize() for p in parts)
    if clow.startswith("qwen"):
        return cleaned.replace("-", " ").title()
    return cleaned[:42]


def _normalize_percentages(weights):
    """Convert non-negative weights (exp, evo, rew) into integer percentages summing to 100."""
    total = sum(max(0.0, float(v)) for v in weights)
    if total <= 0:
        return (0, 0, 0)
    raw = [max(0.0, float(v)) * 100.0 / total for v in weights]
    floors = [int(x) for x in raw]
    remainder = 100 - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: (raw[i] - floors[i]), reverse=True)
    for idx in order[:remainder]:
        floors[idx] += 1
    return tuple(floors)


def _analyze_git_maintenance(root):
    """Compute repository creation time, latest commit time, commit count, and active days."""
    out = _run_git(root, "log", "--format=%ct", "HEAD", limit=2 * 1024 * 1024, timeout=15)
    if not out:
        return {"commits": 0, "first_ts": None, "last_ts": None, "span_days": 0, "active_days": 0}
    timestamps = []
    for line in out.splitlines():
        try:
            timestamps.append(int(line))
        except ValueError:
            continue
    if not timestamps:
        return {"commits": 0, "first_ts": None, "last_ts": None, "span_days": 0, "active_days": 0}
    first_ts = min(timestamps)
    last_ts = max(timestamps)
    now_ts = int(time.time())
    end_ts = max(now_ts, last_ts)
    span_days = max(1, (end_ts - first_ts + 86399) // 86400)
    active_days = len({ts // 86400 for ts in timestamps})
    return {
        "commits": len(timestamps),
        "first_ts": first_ts,
        "last_ts": last_ts,
        "span_days": span_days,
        "active_days": active_days,
    }


def _analyze_git_loc(root):
    """Count current tracked source lines and files without exposing any content."""
    tree = _run_git(root, "ls-tree", "-r", "-l", "-z", "HEAD", limit=4 * 1024 * 1024, timeout=15)
    if not tree:
        return {"loc": 0, "files": 0}
    oids = []
    total_size = 0
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        meta, sep, raw_path = entry.partition(b"\t")
        if not sep:
            continue
        rel_path = raw_path.decode("utf-8", "replace")
        if not _is_source_path(rel_path):
            continue
        parts = meta.split()
        if len(parts) < 4 or parts[1] != b"blob":
            continue
        try:
            size = int(parts[3])
        except ValueError:
            continue
        if size <= 0 or size > MAX_SINGLE_BLOB_BYTES:
            continue
        if total_size + size > MAX_BLOB_SCAN_BYTES:
            continue
        total_size += size
        oids.append(parts[2])
    if not oids:
        return {"loc": 0, "files": 0}
    batch_in = b"\n".join(oids) + b"\n"
    proc = subprocess.Popen(
        ["git", "-C", str(root), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    timer = threading.Timer(25, proc.kill)
    timer.daemon = True
    timer.start()
    loc = 0
    files = 0
    try:
        def _feed():
            try:
                proc.stdin.write(batch_in)
            except BrokenPipeError:
                pass
            finally:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        feeder = threading.Thread(target=_feed, daemon=True)
        feeder.start()
        stdout = proc.stdout
        while True:
            header = stdout.readline()
            if not header:
                break
            fields = header.strip().split()
            if len(fields) < 3 or fields[1] != b"blob":
                continue
            size = int(fields[2])
            blob = stdout.read(size)
            stdout.read(1)  # trailing LF
            if b"\x00" in blob[:4096]:
                continue
            files += 1
            loc += blob.count(b"\n") + (0 if not blob or blob.endswith(b"\n") else 1)
        proc.wait()
    finally:
        timer.cancel()
        timer.join()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        if proc.stdout:
            proc.stdout.close()
    return {"loc": loc, "files": files}


def _analyze_git_churn(root):
    """Analyze Git commit history into Feature Expansion vs Normal Evolution vs Rework.

    Returns aggregate line counts only; file paths are discarded immediately after processing.
    """
    out = _run_git(
        root,
        "log",
        "--no-merges",
        "--no-renames",
        f"-n{MAX_COMMITS_ANALYZED}",
        "--numstat",
        "--format=__C__%ct",
        "HEAD",
        "--",
        ".",
        ":(glob,exclude)**/node_modules/**",
        ":(glob,exclude)**/dist/**",
        ":(glob,exclude)**/build/**",
        ":(glob,exclude)**/backups/**",
        ":(glob,exclude)**/vendor/**",
        ":!*.lock",
        ":!*lock.json",
        ":!*.min.js",
        ":!*.min.css",
        ":!*.map",
        ":!*.mp4",
        ":!*.webm",
        ":!*.zip",
        ":!*.wasm",
        ":!*.png",
        ":!*.jpg",
        ":!*.svg",
        limit=MAX_GIT_LOG_BYTES,
        timeout=45,
    )
    if not out:
        return {
            "insertions": 0,
            "deletions": 0,
            "expansion_lines": 0.0,
            "evolution_lines": 0.0,
            "rework_lines": 0.0,
        }
    commits = []
    cur_ts = None
    cur_files = []
    for raw_line in out.decode("utf-8", "replace").splitlines():
        if raw_line.startswith("__C__"):
            if cur_ts is not None:
                commits.append((cur_ts, cur_files))
            try:
                cur_ts = int(raw_line[5:].strip())
            except ValueError:
                cur_ts = 0
            cur_files = []
            continue
        if "\t" not in raw_line or cur_ts is None:
            continue
        parts = raw_line.split("\t", 2)
        if len(parts) != 3 or parts[0] == "-" or parts[1] == "-":
            continue
        rel_path = parts[2]
        # Handle git rename syntax like dir/{old => new}/file.py
        if " => " in rel_path:
            rel_path = re.sub(r"\{[^{}]* => ([^{}]*)\}", r"\1", rel_path)
            if " => " in rel_path:
                rel_path = rel_path.split(" => ")[-1]
        if not _is_source_path(rel_path):
            continue
        try:
            ins = int(parts[0])
            dels = int(parts[1])
        except ValueError:
            continue
        cur_files.append((rel_path, ins, dels))
    if cur_ts is not None:
        commits.append((cur_ts, cur_files))
    # Process oldest -> newest
    commits.reverse()

    recent_adds = defaultdict(deque)  # path -> deque of [ts, remaining_ins]
    seen_files = set()
    total_ins = 0
    total_dels = 0
    expansion = 0.0
    evolution = 0.0
    rework = 0.0

    for ts, file_changes in commits:
        for path, ins, dels in file_changes:
            total_ins += ins
            total_dels += dels
            total_change = ins + dels
            if total_change <= 0:
                continue
            q = recent_adds[path]
            cutoff = ts - REWORK_WINDOW_SECONDS
            while q and q[0][0] < cutoff:
                q.popleft()

            if path not in seen_files:
                seen_files.add(path)
                expansion += ins
                evolution += dels
            else:
                net_add = max(0, ins - dels)
                paired = total_change - net_add
                # Deletions hitting code added within the 14-day rework window
                to_consume = dels
                short_churn_dels = 0
                while q and to_consume > 0:
                    head_ts, avail = q[0]
                    take = min(avail, to_consume)
                    short_churn_dels += take
                    to_consume -= take
                    if take >= avail:
                        q.popleft()
                    else:
                        q[0][1] = avail - take
                # Both the deleted recent lines and their immediate replacement count as rework
                rework_part = min(paired, short_churn_dels + min(ins, short_churn_dels))
                evo_part = max(0, paired - rework_part)
                expansion += net_add
                rework += rework_part
                evolution += evo_part

            if ins > 0:
                q.append([ts, ins])

    return {
        "insertions": total_ins,
        "deletions": total_dels,
        "expansion_lines": expansion,
        "evolution_lines": evolution,
        "rework_lines": rework,
    }


def _read_aipow_store(git_dir):
    """Read AI-PoW SQLite store (read-only) for token usage and pre-commit rework facts.

    Never mutates the database and never leaks prompts, paths, or source bodies.
    """
    db_path = Path(git_dir) / "ai-pow" / "events.sqlite3"
    empty = {
        "has_store": False,
        "tokens_total": 0,
        "tokens_by_source": {},
        "tokens_by_agent": {},
        "ai_pow_commits": 0,
        "operations": 0,
        "retained": 0,
        "overwritten": 0,
        "reintroduced": 0,
    }
    if not db_path.is_file():
        return empty
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return empty
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        tokens_by_source = Counter()
        tokens_by_agent = Counter()
        text_tokens_by_source = Counter()
        text_tokens_by_agent = Counter()
        tokens_total = 0
        text_tokens_total = 0
        overwritten = 0
        reintroduced = 0

        if "events" in tables:
            seen_by_epoch = defaultdict(dict)
            for epoch, raw in conn.execute("SELECT epoch, body FROM events ORDER BY seq"):
                try:
                    ev = json.loads(raw)
                except ValueError:
                    continue
                kind = ev.get("type")
                data = ev.get("data") or {}
                if kind == "model.usage":
                    inp = data.get("input_tokens") or 0
                    out = data.get("output_tokens") or 0
                    cw = data.get("cache_write_tokens") or 0
                    tok = max(0, int(inp) + int(out) + int(cw))
                    if tok > 0:
                        label = normalize_model_label(data.get("model"), ev.get("source"))
                        agent = normalize_agent_label(ev.get("source"))
                        tokens_by_source[label] += tok
                        tokens_by_agent[agent] += tok
                        tokens_total += tok
                elif kind in {"human.message", "assistant.visible"}:
                    tok = int(data.get("tokens") or 0)
                    if tok > 0:
                        label = normalize_model_label("", ev.get("source") or "Session text")
                        agent = normalize_agent_label(ev.get("source"))
                        text_tokens_by_source[label] += tok
                        text_tokens_by_agent[agent] += tok
                        text_tokens_total += tok
                elif kind == "file.observed":
                    if "units_before" not in data or "units_after" not in data:
                        continue
                    phash = data.get("path_hash")
                    before, after = set(data["units_before"]), set(data["units_after"])
                    seen = seen_by_epoch[epoch]
                    for unit in (after - before):
                        hist = seen.setdefault((phash, unit), [])
                        if hist and hist[-1] == "remove":
                            reintroduced += 1
                        hist.append("add")
                    for unit in (before - after):
                        hist = seen.setdefault((phash, unit), [])
                        if "add" in hist:
                            overwritten += 1
                        hist.append("remove")

        ai_commits = 0
        operations = 0
        retained = 0

        if "proofs" in tables:
            proof_rows = conn.execute("SELECT body FROM proofs").fetchall()
            ai_commits = len(proof_rows)
            for (raw,) in proof_rows:
                try:
                    proof = json.loads(raw)
                except ValueError:
                    continue
                art = ((proof.get("score") or {}).get("evidence") or {}).get("artifact") or {}
                operations += int(art.get("operations") or 0)
                retained += int(art.get("retained") or 0)
                # Fallback model tokens from proofs if events table was empty/pruned
                if tokens_total == 0:
                    for key, bucket in ((proof.get("summary") or {}).get("models") or {}).items():
                        model_name = key.split("/")[0]
                        inp = bucket.get("input_tokens") or 0
                        out = bucket.get("output_tokens") or 0
                        cw = bucket.get("cache_write_tokens") or 0
                        tok = max(0, int(inp) + int(out) + int(cw))
                        if tok > 0:
                            label = normalize_model_label(model_name)
                            tokens_by_source[label] += tok
                            tokens_by_agent["Other Agent"] += tok
                            tokens_total += tok

        if tokens_total == 0 and text_tokens_total > 0:
            tokens_by_source = text_tokens_by_source
            tokens_by_agent = text_tokens_by_agent
            tokens_total = text_tokens_total

        return {
            "has_store": True,
            "tokens_total": tokens_total,
            "tokens_by_source": dict(tokens_by_source),
            "tokens_by_agent": dict(tokens_by_agent),
            "ai_pow_commits": ai_commits,
            "operations": operations,
            "retained": retained,
            "overwritten": overwritten,
            "reintroduced": reintroduced,
        }
    except sqlite3.Error:
        return empty
    finally:
        conn.close()


def _format_source_breakdown(counter_dict, total):
    """Rank token sources descending and group long tail into 'Other' after top 6."""
    items = [(k, int(v)) for k, v in counter_dict.items() if int(v) > 0]
    items.sort(key=lambda pair: (-pair[1], pair[0]))
    if len(items) > 6:
        top = items[:5]
        other = sum(v for _, v in items[5:])
        items = top + [("Other", other)]
    denom = total if total > 0 else sum(v for _, v in items)
    return [
        {
            "label": str(label)[:48],
            "tokens": int(val),
            "share": round(val / denom, 4) if denom > 0 else 0.0,
        }
        for label, val in items
    ]


def collect_repo_metrics(repo_path, display_name=None):
    """Collect strictly numeric, privacy-safe metrics for a single Git repository."""
    root, git_dir = _resolve_git_root_and_dir(repo_path)
    name = (display_name or root.name or "repo").strip()[:64]
    repo_id = _slugify(name)

    head_out = _run_git(root, "rev-parse", "HEAD", limit=128, timeout=5)
    head_sha = head_out.decode("ascii", "ignore").strip() if head_out else ""
    cache_key = str(root)
    cached_git = None
    if head_sha:
        with _GIT_CACHE_LOCK:
            hit = _GIT_REPO_CACHE.get(cache_key)
            if hit and hit[0] == head_sha:
                cached_git = hit[1]
    if cached_git is not None:
        maint, loc_info, churn = cached_git
    else:
        maint = _analyze_git_maintenance(root)
        loc_info = _analyze_git_loc(root)
        churn = _analyze_git_churn(root)
        if head_sha:
            with _GIT_CACHE_LOCK:
                if len(_GIT_REPO_CACHE) > 256:
                    _GIT_REPO_CACHE.clear()
                _GIT_REPO_CACHE[cache_key] = (head_sha, (maint, loc_info, churn))
    aipow = _read_aipow_store(git_dir)

    git_total = churn["expansion_lines"] + churn["evolution_lines"] + churn["rework_lines"]
    if git_total > 0:
        g_exp = churn["expansion_lines"] / git_total
        g_evo = churn["evolution_lines"] / git_total
        g_rew = churn["rework_lines"] / git_total
    else:
        g_exp, g_evo, g_rew = 1.0, 0.0, 0.0

    has_aipow_ops = aipow["operations"] > 0
    if has_aipow_ops:
        ai_rework = max(0.0, min(1.0, 1.0 - (aipow["retained"] / aipow["operations"])))
        coverage = aipow["ai_pow_commits"] / max(1, maint["commits"])
        blend_w = min(0.55, max(0.25, coverage))
        rework_ratio = (1.0 - blend_w) * g_rew + blend_w * ai_rework
        effective_ratio = max(0.0, 1.0 - rework_ratio)
        eff_base = g_exp + g_evo
        if eff_base > 0:
            exp_ratio = effective_ratio * (g_exp / eff_base)
            evo_ratio = effective_ratio * (g_evo / eff_base)
        else:
            exp_ratio = effective_ratio * 0.5
            evo_ratio = effective_ratio * 0.5
        basis = "git+aipow"
    else:
        exp_ratio, evo_ratio, rework_ratio = g_exp, g_evo, g_rew
        ai_rework = None
        basis = "git"

    if git_total == 0 and not has_aipow_ops:
        exp_pct, evo_pct, rew_pct = (0, 0, 0)
        eff_pct = 0
    else:
        exp_pct, evo_pct, rew_pct = _normalize_percentages((exp_ratio, evo_ratio, rework_ratio))
        eff_pct = exp_pct + evo_pct

    overwritten_pct = round(aipow["overwritten"] * 100.0 / aipow["operations"], 1) if has_aipow_ops else None
    reintroduced_pct = round(aipow["reintroduced"] * 100.0 / aipow["operations"], 1) if has_aipow_ops else None
    git_churn_pct = round(g_rew * 100.0, 1) if git_total > 0 else 0.0

    return {
        "id": repo_id,
        "name": name,
        "maintenance": {
            "first_commit_at": _ts_to_iso(maint["first_ts"]),
            "last_commit_at": _ts_to_iso(maint["last_ts"]),
            "span_days": int(maint["span_days"]),
            "active_days": int(maint["active_days"]),
        },
        "code": {
            "loc": int(loc_info["loc"]),
            "files": int(loc_info["files"]),
            "insertions": int(churn["insertions"]),
            "deletions": int(churn["deletions"]),
            "commits": int(maint["commits"]),
        },
        "effectiveness": {
            "score_pct": int(eff_pct),
            "expansion_pct": int(exp_pct),
            "evolution_pct": int(evo_pct),
            "rework_pct": int(rew_pct),
            "basis": basis,
            "ai_pow_commits": int(aipow["ai_pow_commits"]),
            "rework_detail": {
                "git_churn_pct": float(git_churn_pct),
                "precommit_rework_pct": round(ai_rework * 100.0, 1) if ai_rework is not None else None,
                "overwritten_pct": overwritten_pct,
                "reintroduced_pct": reintroduced_pct,
            },
        },
        "tokens": {
            "total": int(aipow["tokens_total"]),
            "by_source": _format_source_breakdown(aipow["tokens_by_source"], aipow["tokens_total"]),
            "by_agent": _format_source_breakdown(aipow["tokens_by_agent"], aipow["tokens_total"]),
        },
        "_internal": {
            "first_ts": maint["first_ts"],
            "last_ts": maint["last_ts"],
            "raw_sources": aipow["tokens_by_source"],
            "raw_agents": aipow["tokens_by_agent"],
            "has_sqlite_tokens": aipow["tokens_total"] > 0,
            "resolved_root": str(root),
            "weight_lines": max(1, loc_info["loc"], churn["insertions"] + churn["deletions"]),
        },
    }


def _match_repo_in_bytes(line_bytes, root_patterns):
    """Fast byte check returning matched repo root paths present in a tool-call line."""
    matched = []
    for root_str, root_bytes in root_patterns:
        idx = line_bytes.find(root_bytes)
        while idx != -1:
            end = idx + len(root_bytes)
            if end >= len(line_bytes) or line_bytes[end:end + 1] in (b"/", b"\\", b'"', b"'", b" ", b",", b"}", b"]", b"\n", b"\r"):
                matched.append(root_str)
                break
            idx = line_bytes.find(root_bytes, end)
    return matched


def _parse_claude_jsonl(file_path, root_patterns=()):
    """Extract numeric token totals per (cwd, model) from a Claude Code JSONL transcript.

    Deduplicates streaming chunks by message.id so each assistant turn is counted once.
    When cwd stays at a workspace root, attributes turns to the repo touched by tool calls.
    Never retains prompts, replies, or file contents.
    """
    msg_final = {}  # msg_id -> (effective_target, model_label, tokens)
    fallback_totals = defaultdict(Counter)
    last_cwd = ""
    active_repo = ""
    session_hits = Counter()
    root_set = {r for r, _ in root_patterns}
    try:
        with open(file_path, "rb") as fh:
            for line in fh:
                if root_patterns and b'"tool_use"' in line and len(line) < 262144:
                    hits = _match_repo_in_bytes(line, root_patterns)
                    if hits:
                        active_repo = hits[0]
                        for h in hits:
                            session_hits[h] += 1
                if b'"usage"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                cwd = obj.get("cwd")
                if isinstance(cwd, str) and cwd:
                    last_cwd = cwd
                msg = obj.get("message")
                if not isinstance(msg, dict):
                    continue
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue
                inp = int(usage.get("input_tokens") or 0)
                c_create = int(usage.get("cache_creation_input_tokens") or 0)
                c_read = int(usage.get("cache_read_input_tokens") or 0)
                out = int(usage.get("output_tokens") or 0)
                tok = max(0, inp + c_create + c_read + out)
                if tok <= 0:
                    continue
                raw_model = msg.get("model")
                if raw_model == "<synthetic>":
                    continue
                label = normalize_model_label(raw_model, "Claude Code")
                mid = msg.get("id")
                eff_cwd = (cwd if isinstance(cwd, str) and cwd else last_cwd).rstrip("/")
                # If cwd is already inside a known repo, trust cwd; otherwise use active tool repo
                in_known = any(eff_cwd == r or eff_cwd.startswith(r + "/") for r in root_set)
                target = eff_cwd if (in_known or not active_repo) else active_repo
                if isinstance(mid, str) and mid:
                    msg_final[mid] = (target, label, tok)
                else:
                    fallback_totals[target][label] += tok
    except OSError:
        return {}
    out_map = defaultdict(Counter)
    # If earlier turns had no active_repo yet, backfill with primary session repo when available
    primary_repo = session_hits.most_common(1)[0][0] if session_hits else ""
    for target, label, tok in msg_final.values():
        in_known = any(target == r or target.startswith(r + "/") for r in root_set)
        final_target = target if (in_known or not primary_repo) else primary_repo
        out_map[final_target][label] += tok
    for target, counts in fallback_totals.items():
        in_known = any(target == r or target.startswith(r + "/") for r in root_set)
        final_target = target if (in_known or not primary_repo) else primary_repo
        out_map[final_target].update(counts)
    return {k: dict(v) for k, v in out_map.items()}


def _parse_codex_jsonl(file_path, root_patterns=()):
    """Extract numeric token totals per (target_repo_or_cwd, model) from a Codex CLI session JSONL.

    Uses incremental deltas of total_token_usage (never double-counting cached/reasoning subsets).
    When session cwd is a workspace root (e.g. /root), attributes each token delta to the repo
    touched by tool calls in that turn (or proportional session touches if a turn has no tool calls).
    Never retains prompts, replies, or file contents.
    """
    cwd = ""
    model = "Codex"
    prev_total = 0
    active_repo = ""
    session_hits = Counter()
    pending_deltas = []  # (target_if_known, model, delta)
    root_set = {r for r, _ in root_patterns}
    try:
        with open(file_path, "rb") as fh:
            for line in fh:
                if root_patterns and len(line) < 262144 and (
                    b'"function_call"' in line or b'"custom_tool_call"' in line
                ):
                    hits = _match_repo_in_bytes(line, root_patterns)
                    if hits:
                        active_repo = hits[0]
                        for h in hits:
                            session_hits[h] += 1
                if len(line) > 65536:
                    continue
                if b'"token_count"' not in line and b'"session_meta"' not in line and b'"turn_context"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                etype = obj.get("type")
                payload = obj.get("payload") or {}
                if etype == "session_meta":
                    c = payload.get("cwd")
                    if isinstance(c, str) and c:
                        cwd = c.rstrip("/")
                elif etype == "turn_context":
                    m = payload.get("model")
                    if isinstance(m, str) and m:
                        model = normalize_model_label(m, "Codex")
                    c = payload.get("cwd")
                    if isinstance(c, str) and c:
                        cwd = c.rstrip("/")
                elif etype == "event_msg" and payload.get("type") == "token_count":
                    info = payload.get("info")
                    if not isinstance(info, dict):
                        continue
                    tu = info.get("total_token_usage")
                    if not isinstance(tu, dict):
                        continue
                    inp = int(tu.get("input_tokens") or 0)
                    out = int(tu.get("output_tokens") or 0)
                    cw = int(tu.get("cache_write_input_tokens") or 0)
                    cur_total = max(int(tu.get("total_tokens") or 0), inp + out + cw)
                    if cur_total > prev_total:
                        delta = cur_total - prev_total
                        in_known = any(cwd == r or cwd.startswith(r + "/") for r in root_set)
                        target = cwd if in_known else active_repo
                        pending_deltas.append((target, model, delta))
                        prev_total = cur_total
    except OSError:
        return {}

    out_map = defaultdict(Counter)
    total_hits = sum(session_hits.values())
    for target, mdl, delta in pending_deltas:
        if target:
            out_map[target][mdl] += delta
        elif total_hits > 0:
            # Distribute early-session turns proportionally across repos touched in this session
            allocated = 0
            items = session_hits.most_common()
            for idx, (repo_root, count) in enumerate(items):
                share = (delta - allocated) if idx == len(items) - 1 else int(round(delta * count / total_hits))
                if share > 0:
                    out_map[repo_root][mdl] += share
                    allocated += share
        else:
            out_map[cwd][mdl] += delta
    return {k: dict(v) for k, v in out_map.items()}


def _cached_parse_agent_file(file_path, parser, root_patterns=()):
    try:
        st = os.stat(file_path)
    except OSError:
        return {}
    key = (str(file_path), tuple(r for r, _ in root_patterns))
    sig = (st.st_mtime_ns, st.st_size)
    with _AGENT_CACHE_LOCK:
        cached = _AGENT_FILE_CACHE.get(key)
        if cached and cached[0] == sig:
            return cached[1]
    parsed = parser(file_path, root_patterns=root_patterns)
    with _AGENT_CACHE_LOCK:
        if len(_AGENT_FILE_CACHE) > 4096:
            _AGENT_FILE_CACHE.clear()
        _AGENT_FILE_CACHE[key] = (sig, parsed)
    return parsed


def _parse_laintas_usage_jsonl(file_path, root_patterns=()):
    """Extract numeric token totals from Laintas CLI monthly usage JSONL (~/.laintas/usage/*.jsonl).

    cachedIn is a subset of `in`; total = in + cacheWrite + out.
    Returns {default_workspace_marker: {model_label: tokens}}.
    """
    counts = Counter()
    try:
        with open(file_path, "rb") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                inp = int(obj.get("in") or 0)
                cw = int(obj.get("cacheWrite") or 0)
                out = int(obj.get("out") or 0)
                tok = max(0, inp + cw + out)
                if tok <= 0:
                    continue
                label = normalize_model_label(obj.get("model"), "Laintas CLI")
                counts[label] += tok
    except OSError:
        return {}
    return {"__workspace__": dict(counts)} if counts else {}


def _parse_opencode_db(file_path, root_patterns=()):
    """Extract numeric token totals per directory & model from OpenCode SQLite (read-only)."""
    out_map = defaultdict(Counter)
    try:
        conn = sqlite3.connect(f"file:{file_path}?mode=ro", uri=True, timeout=2.0)
    except sqlite3.Error:
        return {}
    try:
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "message" not in tables:
            return {}
        has_session = "session" in tables
        query = (
            "SELECT m.data, s.directory FROM message m LEFT JOIN session s ON m.session_id = s.id "
            "WHERE m.data LIKE '%\"tokens\"%'"
            if has_session else
            "SELECT data, '' FROM message WHERE data LIKE '%\"tokens\"%'"
        )
        for raw, sdir in conn.execute(query):
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            t = obj.get("tokens")
            if not isinstance(t, dict):
                continue
            tot = int(t.get("total") or 0)
            if tot <= 0:
                cache = t.get("cache") or {}
                tot = (
                    int(t.get("input") or 0)
                    + int(t.get("output") or 0)
                    + int(cache.get("read") or 0)
                    + int(cache.get("write") or 0)
                )
            if tot <= 0:
                continue
            label = normalize_model_label(obj.get("modelID") or obj.get("model"), "OpenCode")
            path_info = obj.get("path") if isinstance(obj.get("path"), dict) else {}
            cwd = str(path_info.get("cwd") or path_info.get("root") or sdir or "").rstrip("/")
            out_map[cwd or "__workspace__"][label] += tot
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return {k: dict(v) for k, v in out_map.items()}


def _parse_antigravity_jsonl(file_path, root_patterns=()):
    """Extract numeric token totals per repo & model from Antigravity CLI transcript JSONL."""
    active_repo = ""
    session_hits = Counter()
    pending = []  # (target, model_label, tokens)
    try:
        with open(file_path, "rb") as fh:
            for line in fh:
                if root_patterns and len(line) < 262144 and (b'"tool_calls"' in line or b'"/root/' in line or b'"file:///' in line):
                    hits = _match_repo_in_bytes(line, root_patterns)
                    if hits:
                        active_repo = hits[0]
                        for h in hits:
                            session_hits[h] += 1
                if b'"input_tokens"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                inp = int(obj.get("input_tokens") or 0)
                cr = int(obj.get("cache_read_tokens") or 0)
                out = int(obj.get("output_tokens") or 0)
                tok = max(0, inp + cr + out)
                if tok <= 0:
                    continue
                label = normalize_model_label(obj.get("model"), "Antigravity")
                pending.append((active_repo, label, tok))
    except OSError:
        return {}
    out_map = defaultdict(Counter)
    primary = session_hits.most_common(1)[0][0] if session_hits else "__workspace__"
    for target, label, tok in pending:
        out_map[target or primary][label] += tok
    return {k: dict(v) for k, v in out_map.items()}


def scan_local_agent_tokens(agent_logs_cfg=True, known_roots=()):
    """Scan local AI agent logs (Claude Code, Codex, Laintas CLI, OpenCode, Antigravity) incrementally."""
    if not agent_logs_cfg:
        return {}
    home = Path.home()
    if isinstance(agent_logs_cfg, dict):
        claude_dirs = [Path(p).expanduser() for p in (agent_logs_cfg.get("claude_dirs") or [])]
        codex_dirs = [Path(p).expanduser() for p in (agent_logs_cfg.get("codex_dirs") or [])]
        laintas_dirs = [Path(p).expanduser() for p in (agent_logs_cfg.get("laintas_usage_dirs") or [])]
        opencode_dbs = [Path(p).expanduser() for p in (agent_logs_cfg.get("opencode_dbs") or [])]
        antigravity_dirs = [Path(p).expanduser() for p in (agent_logs_cfg.get("antigravity_dirs") or [])]
    else:
        claude_dirs = [home / ".claude" / "projects"]
        codex_dirs = [home / ".codex" / "sessions"]
        laintas_dirs = [home / ".laintas" / "usage"]
        opencode_dbs = [home / ".local" / "share" / "opencode" / "opencode.db"]
        antigravity_dirs = [home / ".gemini" / "antigravity-cli" / "brain"]

    # Longest root path first so /root/Helpwo-Desktop matches before /root/Helpwo
    sorted_roots = sorted({str(r).rstrip("/") for r in known_roots if r}, key=lambda s: -len(s))
    root_patterns = tuple((r, r.encode("utf-8")) for r in sorted_roots)

    by_cwd_models = defaultdict(Counter)
    by_cwd_agents = defaultdict(Counter)

    def _merge(parsed, agent_name):
        for cwd, models in parsed.items():
            by_cwd_models[cwd].update(models)
            by_cwd_agents[cwd][agent_name] += sum(models.values())

    for base in claude_dirs:
        if base.is_dir():
            for f in base.rglob("*.jsonl"):
                _merge(_cached_parse_agent_file(f, _parse_claude_jsonl, root_patterns), "Claude Code")
    for base in codex_dirs:
        if base.is_dir():
            for f in base.rglob("*.jsonl"):
                _merge(_cached_parse_agent_file(f, _parse_codex_jsonl, root_patterns), "Codex")
    for base in laintas_dirs:
        if base.is_dir():
            for f in base.glob("*.jsonl"):
                _merge(_cached_parse_agent_file(f, _parse_laintas_usage_jsonl, ()), "Laintas CLI")
    for db_path in opencode_dbs:
        if db_path.is_file():
            _merge(_cached_parse_agent_file(db_path, _parse_opencode_db, root_patterns), "OpenCode")
    for base in antigravity_dirs:
        if base.is_dir():
            for f in base.rglob("transcript.jsonl"):
                _merge(_cached_parse_agent_file(f, _parse_antigravity_jsonl, root_patterns), "Antigravity")

    return {
        "models": {k: dict(v) for k, v in by_cwd_models.items()},
        "agents": {k: dict(v) for k, v in by_cwd_agents.items()},
    }


def _apply_agent_tokens(repo_results, agent_scan, workspace_roots=None):
    """Attribute local agent transcript tokens (models + agents) to matching repos."""
    if not agent_scan:
        return {"models": {}, "agents": {}}
    models_by_cwd = agent_scan.get("models") or {}
    agents_by_cwd = agent_scan.get("agents") or {}
    if not models_by_cwd and not agents_by_cwd:
        return {"models": {}, "agents": {}}
    # Match longest repo path first so /root/Helpwo-Desktop beats /root/Helpwo
    indexed = []
    for repo in repo_results:
        rpath = (repo.get("_internal") or {}).get("resolved_root")
        if rpath:
            indexed.append((str(rpath).rstrip("/"), repo))
    indexed.sort(key=lambda pair: -len(pair[0]))

    ws_norms = {str(Path(w).expanduser().resolve()).rstrip("/") for w in (workspace_roots or []) if w}
    unassigned_models = Counter()
    unassigned_agents = Counter()

    all_cwds = set(models_by_cwd.keys()) | set(agents_by_cwd.keys())
    for raw_cwd in all_cwds:
        if not raw_cwd:
            continue
        model_counts = models_by_cwd.get(raw_cwd) or {}
        agent_counts = agents_by_cwd.get(raw_cwd) or {}
        norm_cwd = str(raw_cwd).rstrip("/")
        matched_repo = None
        for rpath, repo in indexed:
            if norm_cwd == rpath or norm_cwd.startswith(rpath + "/"):
                matched_repo = repo
                break
        if matched_repo is not None:
            internal = matched_repo.setdefault("_internal", {})
            # Only merge transcript tokens when repo does not already track its own SQLite tokens
            if not internal.get("has_sqlite_tokens"):
                raw_src = Counter(internal.get("raw_sources") or {})
                raw_src.update(model_counts)
                raw_agt = Counter(internal.get("raw_agents") or {})
                raw_agt.update(agent_counts)
                internal["raw_sources"] = dict(raw_src)
                internal["raw_agents"] = dict(raw_agt)
                total = sum(raw_src.values())
                matched_repo["tokens"] = {
                    "total": int(total),
                    "by_source": _format_source_breakdown(raw_src, total),
                    "by_agent": _format_source_breakdown(raw_agt, total),
                }
        elif norm_cwd in ws_norms or norm_cwd == "__workspace__":
            unassigned_models.update(model_counts)
            unassigned_agents.update(agent_counts)
    return {"models": dict(unassigned_models), "agents": dict(unassigned_agents)}


def _aggregate_project(project_id, project_name, repo_results, workspace_tokens=None):
    """Aggregate multiple sanitized repo results into one project group."""
    source_totals = Counter()
    agent_totals = Counter()
    total_tokens = 0
    first_ts_list = []
    last_ts_list = []
    total_loc = 0
    total_files = 0
    total_ins = 0
    total_dels = 0
    total_commits = 0
    weighted_eff = 0.0
    weighted_exp = 0.0
    weighted_evo = 0.0
    weighted_rew = 0.0
    total_weight = 0.0
    total_active_days_cap = 0

    clean_repos = []
    for repo in repo_results:
        internal = repo.pop("_internal", {})
        if internal.get("first_ts") is not None:
            first_ts_list.append(internal["first_ts"])
        if internal.get("last_ts") is not None:
            last_ts_list.append(internal["last_ts"])
        for label, count in (internal.get("raw_sources") or {}).items():
            source_totals[label] += int(count)
        for label, count in (internal.get("raw_agents") or {}).items():
            agent_totals[label] += int(count)
        total_tokens += repo["tokens"]["total"]
        total_loc += repo["code"]["loc"]
        total_files += repo["code"]["files"]
        total_ins += repo["code"]["insertions"]
        total_dels += repo["code"]["deletions"]
        total_commits += repo["code"]["commits"]
        total_active_days_cap = max(total_active_days_cap, repo["maintenance"]["active_days"])

        w = float(internal.get("weight_lines") or 1)
        if repo["effectiveness"]["score_pct"] > 0 or repo["effectiveness"]["rework_pct"] > 0:
            weighted_eff += repo["effectiveness"]["score_pct"] * w
            weighted_exp += repo["effectiveness"]["expansion_pct"] * w
            weighted_evo += repo["effectiveness"]["evolution_pct"] * w
            weighted_rew += repo["effectiveness"]["rework_pct"] * w
            total_weight += w
        clean_repos.append(repo)

    ws_total = 0
    ws_models = (workspace_tokens or {}).get("models") if isinstance(workspace_tokens, dict) and "models" in workspace_tokens else (workspace_tokens or {})
    ws_agents = (workspace_tokens or {}).get("agents") if isinstance(workspace_tokens, dict) and "agents" in workspace_tokens else {}
    for label, count in (ws_models or {}).items():
        c = int(count)
        if c > 0:
            source_totals[label] += c
            ws_total += c
    for label, count in (ws_agents or {}).items():
        c = int(count)
        if c > 0:
            agent_totals[label] += c
    total_tokens += ws_total

    now_ts = int(time.time())
    first_ts = min(first_ts_list) if first_ts_list else None
    last_ts = max(last_ts_list) if last_ts_list else None
    span_days = max(1, (max(now_ts, last_ts or now_ts) - first_ts + 86399) // 86400) if first_ts else 0

    by_repo = []
    for repo in sorted(clean_repos, key=lambda r: (-r["tokens"]["total"], -r["code"]["loc"], r["name"])):
        t = repo["tokens"]["total"]
        if t > 0:
            by_repo.append({
                "id": repo["id"],
                "name": repo["name"],
                "tokens": t,
                "share": round(t / total_tokens, 4) if total_tokens > 0 else 0.0,
            })
    if ws_total > 0:
        by_repo.append({
            "id": "workspace",
            "name": "Cross-repo sessions",
            "tokens": ws_total,
            "share": round(ws_total / total_tokens, 4) if total_tokens > 0 else 0.0,
        })
        by_repo.sort(key=lambda r: -r["tokens"])
    if len(by_repo) > 6:
        top_repos = by_repo[:5]
        rest_tokens = sum(r["tokens"] for r in by_repo[5:])
        by_repo = top_repos + [{
            "id": "other-repos",
            "name": f"Other {len(by_repo) - 5} repos",
            "tokens": rest_tokens,
            "share": round(rest_tokens / total_tokens, 4) if total_tokens > 0 else 0.0,
        }]

    if total_weight > 0:
        avg_exp, avg_evo, avg_rew = _normalize_percentages((weighted_exp, weighted_evo, weighted_rew))
        avg_eff = avg_exp + avg_evo
    else:
        avg_exp, avg_evo, avg_rew, avg_eff = (0, 0, 0, 0)

    clean_repos.sort(key=lambda r: (-r["tokens"]["total"], -r["code"]["loc"], r["name"]))

    return {
        "id": _slugify(project_id),
        "name": str(project_name or project_id).strip()[:64],
        "repo_count": len(clean_repos),
        "tokens": {
            "total": int(total_tokens),
            "by_source": _format_source_breakdown(source_totals, total_tokens),
            "by_agent": _format_source_breakdown(agent_totals, total_tokens),
            "by_repo": by_repo,
        },
        "maintenance": {
            "first_commit_at": _ts_to_iso(first_ts),
            "last_commit_at": _ts_to_iso(last_ts),
            "span_days": int(span_days),
            "active_days": int(total_active_days_cap),
        },
        "code": {
            "loc": int(total_loc),
            "files": int(total_files),
            "insertions": int(total_ins),
            "deletions": int(total_dels),
            "commits": int(total_commits),
        },
        "effectiveness": {
            "score_pct": int(avg_eff),
            "expansion_pct": int(avg_exp),
            "evolution_pct": int(avg_evo),
            "rework_pct": int(avg_rew),
        },
        "repos": clean_repos,
    }


def sanitize_snapshot(snapshot):
    """Strict allowlist sanitizer & leak detector.

    Guarantees ZERO source code, file paths, local paths, commit subjects, or author info
    can ever escape into HTML reports or HTTP API responses.
    """
    def _clean_str(val, maxlen=64):
        s = str(val or "").strip()[:maxlen]
        # Never allow absolute filesystem paths to leak into public labels
        if s.startswith("/") or re.match(r"^[A-Za-z]:\\", s):
            s = Path(s).name[:maxlen] or "repo"
        return s

    def _clean_source_list(items):
        out = []
        for item in (items or [])[:12]:
            out.append({
                "label": _clean_str(item.get("label"), 48),
                "tokens": max(0, int(item.get("tokens") or 0)),
                "share": round(max(0.0, min(1.0, float(item.get("share") or 0.0))), 4),
            })
        return out

    def _clean_repo_share_list(items):
        out = []
        for item in (items or [])[:64]:
            out.append({
                "id": _slugify(item.get("id") or item.get("name")),
                "name": _clean_str(item.get("name"), 64),
                "tokens": max(0, int(item.get("tokens") or 0)),
                "share": round(max(0.0, min(1.0, float(item.get("share") or 0.0))), 4),
            })
        return out

    def _clean_iso(val):
        if val is None:
            return None
        s = str(val).strip()
        return s if re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})$", s) else None

    projects_out = []
    for proj in (snapshot.get("projects") or []):
        repos_out = []
        for repo in (proj.get("repos") or []):
            eff = repo.get("effectiveness") or {}
            rd = eff.get("rework_detail") or {}
            code = repo.get("code") or {}
            maint = repo.get("maintenance") or {}
            toks = repo.get("tokens") or {}
            repos_out.append({
                "id": _slugify(repo.get("id") or repo.get("name")),
                "name": _clean_str(repo.get("name"), 64),
                "maintenance": {
                    "first_commit_at": _clean_iso(maint.get("first_commit_at")),
                    "last_commit_at": _clean_iso(maint.get("last_commit_at")),
                    "span_days": max(0, int(maint.get("span_days") or 0)),
                    "active_days": max(0, int(maint.get("active_days") or 0)),
                },
                "code": {
                    "loc": max(0, int(code.get("loc") or 0)),
                    "files": max(0, int(code.get("files") or 0)),
                    "insertions": max(0, int(code.get("insertions") or 0)),
                    "deletions": max(0, int(code.get("deletions") or 0)),
                    "commits": max(0, int(code.get("commits") or 0)),
                },
                "effectiveness": {
                    "score_pct": max(0, min(100, int(eff.get("score_pct") or 0))),
                    "expansion_pct": max(0, min(100, int(eff.get("expansion_pct") or 0))),
                    "evolution_pct": max(0, min(100, int(eff.get("evolution_pct") or 0))),
                    "rework_pct": max(0, min(100, int(eff.get("rework_pct") or 0))),
                    "basis": "git+aipow" if eff.get("basis") == "git+aipow" else "git",
                    "ai_pow_commits": max(0, int(eff.get("ai_pow_commits") or 0)),
                    "rework_detail": {
                        "git_churn_pct": round(max(0.0, min(100.0, float(rd.get("git_churn_pct") or 0.0))), 1),
                        "precommit_rework_pct": None if rd.get("precommit_rework_pct") is None else round(max(0.0, min(100.0, float(rd["precommit_rework_pct"]))), 1),
                        "overwritten_pct": None if rd.get("overwritten_pct") is None else round(max(0.0, min(100.0, float(rd["overwritten_pct"]))), 1),
                        "reintroduced_pct": None if rd.get("reintroduced_pct") is None else round(max(0.0, min(100.0, float(rd["reintroduced_pct"]))), 1),
                    },
                },
                "tokens": {
                    "total": max(0, int(toks.get("total") or 0)),
                    "by_source": _clean_source_list(toks.get("by_source")),
                    "by_agent": _clean_source_list(toks.get("by_agent")),
                },
            })
        p_maint = proj.get("maintenance") or {}
        p_code = proj.get("code") or {}
        p_eff = proj.get("effectiveness") or {}
        p_tok = proj.get("tokens") or {}
        projects_out.append({
            "id": _slugify(proj.get("id") or proj.get("name")),
            "name": _clean_str(proj.get("name"), 64),
            "repo_count": len(repos_out),
            "tokens": {
                "total": max(0, int(p_tok.get("total") or 0)),
                "by_source": _clean_source_list(p_tok.get("by_source")),
                "by_agent": _clean_source_list(p_tok.get("by_agent")),
                "by_repo": _clean_repo_share_list(p_tok.get("by_repo")),
            },
            "maintenance": {
                "first_commit_at": _clean_iso(p_maint.get("first_commit_at")),
                "last_commit_at": _clean_iso(p_maint.get("last_commit_at")),
                "span_days": max(0, int(p_maint.get("span_days") or 0)),
                "active_days": max(0, int(p_maint.get("active_days") or 0)),
            },
            "code": {
                "loc": max(0, int(p_code.get("loc") or 0)),
                "files": max(0, int(p_code.get("files") or 0)),
                "insertions": max(0, int(p_code.get("insertions") or 0)),
                "deletions": max(0, int(p_code.get("deletions") or 0)),
                "commits": max(0, int(p_code.get("commits") or 0)),
            },
            "effectiveness": {
                "score_pct": max(0, min(100, int(p_eff.get("score_pct") or 0))),
                "expansion_pct": max(0, min(100, int(p_eff.get("expansion_pct") or 0))),
                "evolution_pct": max(0, min(100, int(p_eff.get("evolution_pct") or 0))),
                "rework_pct": max(0, min(100, int(p_eff.get("rework_pct") or 0))),
            },
            "repos": repos_out,
        })

    clean = {
        "schema": "aipow-portfolio-v2",
        "privacy": "metrics-only-no-source",
        "generated_at": _clean_iso(snapshot.get("generated_at")) or _now_iso(),
        "demo": bool(snapshot.get("demo")),
        "active_project": _slugify(snapshot.get("active_project")) if snapshot.get("active_project") else (
            projects_out[0]["id"] if projects_out else None
        ),
        "projects": projects_out,
    }
    _assert_no_forbidden_keys(clean)
    return clean


def _assert_no_forbidden_keys(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in FORBIDDEN_PUBLIC_KEYS:
                raise ValueError(f"Forbidden key in public snapshot: {k}")
            _assert_no_forbidden_keys(v)
    elif isinstance(obj, list):
        for item in obj:
            _assert_no_forbidden_keys(item)


# ---- Multi-project configuration --------------------------------------------


def config_file(path=None):
    if path:
        return Path(path).expanduser().resolve()
    env = os.environ.get("AIPOW_CONFIG")
    if env:
        return Path(env).expanduser().resolve()
    return DEFAULT_CONFIG_PATH


def load_config(path=None):
    cfg_path = config_file(path)
    if not cfg_path.is_file():
        return {"version": 1, "default_project": None, "projects": {}}
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid portfolio config")
    data.setdefault("version", 1)
    data.setdefault("default_project", None)
    data.setdefault("projects", {})
    return data


def save_config(data, path=None):
    cfg_path = config_file(path)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cfg_path.with_suffix(".tmp." + str(os.getpid()))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
    os.replace(tmp, cfg_path)
    return cfg_path


def project_add_repo(project_name, repo_path, alias=None, path=None):
    root, _ = _resolve_git_root_and_dir(repo_path)
    cfg = load_config(path)
    pid = _slugify(project_name)
    proj = cfg["projects"].setdefault(pid, {"name": project_name.strip(), "repos": []})
    if not proj.get("name"):
        proj["name"] = project_name.strip()
    display = (alias or root.name).strip()
    resolved = str(root)
    updated = False
    for entry in proj["repos"]:
        if entry.get("path") == resolved or _slugify(entry.get("name")) == _slugify(display):
            entry["name"] = display
            entry["path"] = resolved
            updated = True
            break
    if not updated:
        proj["repos"].append({"name": display, "path": resolved})
    if not cfg.get("default_project"):
        cfg["default_project"] = pid
    saved = save_config(cfg, path)
    return {"config": str(saved), "project": pid, "name": proj["name"], "repo": display, "repos": len(proj["repos"])}


def project_remove_repo(project_name, target, path=None):
    cfg = load_config(path)
    pid = _slugify(project_name)
    proj = cfg["projects"].get(pid)
    if not proj:
        raise ValueError(f"Project not found: {project_name}")
    target_slug = _slugify(target)
    try:
        target_path = str(Path(target).expanduser().resolve())
    except OSError:
        target_path = target
    before = len(proj["repos"])
    proj["repos"] = [
        r for r in proj["repos"]
        if r.get("name") != target and _slugify(r.get("name")) != target_slug and r.get("path") != target_path
    ]
    if len(proj["repos"]) == before:
        raise ValueError(f"Repository not found in project {project_name}: {target}")
    if not proj["repos"]:
        del cfg["projects"][pid]
        if cfg.get("default_project") == pid:
            cfg["default_project"] = next(iter(cfg["projects"]), None)
    saved = save_config(cfg, path)
    return {"config": str(saved), "project": pid, "removed": target, "remaining": len(proj["repos"])}


def project_list(path=None):
    cfg = load_config(path)
    return {
        "config": str(config_file(path)),
        "default_project": cfg.get("default_project"),
        "projects": [
            {
                "id": pid,
                "name": proj.get("name") or pid,
                "repos": [{"name": r.get("name"), "exists": Path(r.get("path", "")).exists()} for r in proj.get("repos") or []],
            }
            for pid, proj in (cfg.get("projects") or {}).items()
        ],
    }


def discover_git_repos(directories):
    """Find immediate child Git repositories (and the directory itself if it is one)."""
    found = []
    seen = set()
    for raw in (directories or []):
        base = Path(raw).expanduser().resolve()
        if not base.is_dir():
            continue
        candidates = [base] if (base / ".git").exists() else sorted(base.iterdir(), key=lambda p: p.name.lower())
        for cand in candidates:
            if not cand.is_dir() or cand.name.startswith("."):
                continue
            if not (cand / ".git").exists():
                continue
            key = str(cand.resolve())
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found


def collect_portfolio_snapshot(config_path=None, project=None, adhoc_repos=None, adhoc_name=None,
                               scan_agents=False, adhoc_dirs=None):
    """Build a complete, strictly sanitized multi-project snapshot."""
    projects = []
    active_id = None

    discovered = discover_git_repos(adhoc_dirs)
    combined_adhoc = list(adhoc_repos or []) + discovered

    if combined_adhoc:
        if adhoc_name:
            pname = adhoc_name
        elif adhoc_dirs and len(adhoc_dirs) == 1:
            pname = Path(adhoc_dirs[0]).expanduser().resolve().name
        elif len(combined_adhoc) == 1:
            pname = Path(combined_adhoc[0]).expanduser().resolve().name
        else:
            pname = "Workspace"
        pid = _slugify(pname)
        repo_results = []
        for item in combined_adhoc:
            alias = None
            rpath = item
            if "=" in item and not Path(item).exists():
                alias, rpath = item.split("=", 1)
            try:
                repo_results.append(collect_repo_metrics(rpath, display_name=alias))
            except (ValueError, OSError):
                continue
        ws_tokens = {}
        if scan_agents:
            known_roots = [r.get("_internal", {}).get("resolved_root") for r in repo_results]
            agent_by_cwd = scan_local_agent_tokens(True, known_roots=known_roots)
            ws_roots = [str(Path(d).expanduser().resolve()) for d in (adhoc_dirs or [])]
            ws_tokens = _apply_agent_tokens(repo_results, agent_by_cwd, workspace_roots=ws_roots)
        projects.append(_aggregate_project(pid, pname, repo_results, workspace_tokens=ws_tokens))
        active_id = pid
    else:
        cfg = load_config(config_path)
        all_projects = cfg.get("projects") or {}
        if project:
            pid = _slugify(project)
            if pid not in all_projects:
                raise ValueError(f"Project not configured: {project}")
            selected = [(pid, all_projects[pid])]
            active_id = pid
        else:
            selected = list(all_projects.items())
            active_id = cfg.get("default_project") or (selected[0][0] if selected else None)

        global_agent_cfg = cfg.get("agent_logs") if cfg.get("agent_logs") is not None else (True if scan_agents else False)
        agent_cache_by_key = {}

        for pid, proj in selected:
            repo_results = []
            for entry in proj.get("repos") or []:
                rpath = entry.get("path")
                if not rpath or not Path(rpath).exists():
                    continue
                try:
                    repo_results.append(collect_repo_metrics(rpath, display_name=entry.get("name")))
                except (ValueError, OSError):
                    continue
            p_agent_cfg = proj.get("agent_logs") if proj.get("agent_logs") is not None else global_agent_cfg
            ws_tokens = {}
            if p_agent_cfg:
                known_roots = tuple(sorted(
                    r.get("_internal", {}).get("resolved_root")
                    for r in repo_results if r.get("_internal", {}).get("resolved_root")
                ))
                cache_key = (json.dumps(p_agent_cfg, sort_keys=True), known_roots)
                if cache_key not in agent_cache_by_key:
                    agent_cache_by_key[cache_key] = scan_local_agent_tokens(p_agent_cfg, known_roots=known_roots)
                ws_tokens = _apply_agent_tokens(
                    repo_results,
                    agent_cache_by_key[cache_key],
                    workspace_roots=proj.get("workspace_roots"),
                )
            projects.append(_aggregate_project(pid, proj.get("name") or pid, repo_results, workspace_tokens=ws_tokens))

    return sanitize_snapshot({
        "generated_at": _now_iso(),
        "demo": False,
        "active_project": active_id,
        "projects": projects,
    })


def collect_single_repo_snapshot(repo_path, display_name=None):
    """Convenience helper: render a single repository as a 1-repo portfolio snapshot."""
    return collect_portfolio_snapshot(adhoc_repos=[str(repo_path)], adhoc_name=display_name)


# ---- Live monitor HTTP server (read-only, strictly sanitized) ---------------


class SnapshotCache:
    """Thread-safe background-refreshed snapshot holder.

    HTTP handlers NEVER invoke Git directly; they only serve the cached sanitized snapshot.
    """

    def __init__(self, loader, refresh_seconds=60):
        self._loader = loader
        self._refresh = max(5, int(refresh_seconds))
        self._lock = threading.Lock()
        self._snapshot = sanitize_snapshot(self._loader())
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.wait(self._refresh):
            try:
                fresh = sanitize_snapshot(self._loader())
                with self._lock:
                    self._snapshot = fresh
            except Exception:
                pass

    def get(self):
        with self._lock:
            return self._snapshot

    def refresh_now(self):
        fresh = sanitize_snapshot(self._loader())
        with self._lock:
            self._snapshot = fresh
        return fresh

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=2)


def make_monitor_server(loader, host="127.0.0.1", port=8765, refresh_seconds=60, auth_token=None):
    """Create a hardened, read-only live monitor HTTP server."""
    from ai_pow_report import render_portfolio

    cache = SnapshotCache(loader, refresh_seconds=refresh_seconds)
    token = (auth_token or "").strip() or None

    def _authorized(headers):
        if not token:
            return True
        auth = headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            return hmac.compare_digest(auth[7:].strip(), token)
        if auth.startswith("Basic "):
            try:
                decoded = base64.b64decode(auth[6:].strip()).decode("utf-8", "replace")
                _, _, pwd = decoded.partition(":")
                return hmac.compare_digest(pwd, token)
            except Exception:
                return False
        x_tok = headers.get("X-AIPOW-Token") or ""
        if x_tok:
            return hmac.compare_digest(x_tok.strip(), token)
        return False

    class Handler(BaseHTTPRequestHandler):
        server_version = "AI-PoW"
        sys_version = ""

        def log_message(self, fmt, *args):
            pass  # Quiet by default; no request URL/header leakage to logs

        def _security_headers(self, content_type, csp=None):
            self.send_header("Content-Type", content_type)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cache-Control", "no-store")
            if csp:
                self.send_header("Content-Security-Policy", csp)

        def _send_bytes(self, status, body, content_type, csp=None, head_only=False):
            self.send_response(status)
            self._security_headers(content_type, csp=csp)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if not head_only:
                self.wfile.write(body)

        def _handle(self, head_only=False):
            parsed = urlparse(self.path)
            route = parsed.path

            if route == "/healthz":
                snap = cache.get()
                body = json.dumps({"ok": True, "updated_at": snap["generated_at"]}).encode("utf-8")
                self._send_bytes(200, body, "application/json; charset=utf-8",
                                 csp="default-src 'none'", head_only=head_only)
                return

            if not _authorized(self.headers):
                body = b'{"error":"unauthorized"}'
                self.send_response(401)
                self._security_headers("application/json; charset=utf-8", csp="default-src 'none'")
                self.send_header("WWW-Authenticate", 'Basic realm="AI-PoW Monitor"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if not head_only:
                    self.wfile.write(body)
                return

            if route in ("/", "/index.html"):
                snap = cache.get()
                html = render_portfolio(snap, live={"endpoint": "/api/snapshot", "refresh_seconds": cache._refresh})
                body = html.encode("utf-8")
                self._send_bytes(200, body, "text/html; charset=utf-8", head_only=head_only)
                return

            if route == "/api/snapshot":
                snap = cache.get()
                body = json.dumps(snap, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                self._send_bytes(200, body, "application/json; charset=utf-8",
                                 csp="default-src 'none'", head_only=head_only)
                return

            self._send_bytes(404, b'{"error":"not_found"}', "application/json; charset=utf-8",
                             csp="default-src 'none'", head_only=head_only)

        def do_GET(self):
            self._handle(head_only=False)

        def do_HEAD(self):
            self._handle(head_only=True)

        def _reject_method(self):
            self._send_bytes(405, b'{"error":"method_not_allowed"}', "application/json; charset=utf-8",
                             csp="default-src 'none'")

        do_POST = do_PUT = do_DELETE = do_PATCH = do_OPTIONS = _reject_method

    httpd = ThreadingHTTPServer((host, int(port)), Handler)
    httpd.aipow_cache = cache
    return httpd
