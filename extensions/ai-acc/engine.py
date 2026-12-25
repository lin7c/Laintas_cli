#!/usr/bin/env python3
"""AI-acc (Additional Code Comments) — generate external AI annotations for a
codebase and render them as a browsable static site (GitHub-style reader).

Annotations NEVER enter the source files. They live in a sidecar store
(annotations.json + cache) anchored by file path + symbol + normalized
content hash: unchanged blocks reuse their annotation across commits, only
changed blocks are re-generated.

Backends (BYOK / bring your own agent):
  docstring          offline, no AI: docstring/signature extraction (fallback)
  host               the host environment's model (laintas-cli extension only)
  claude             Claude Code CLI:  claude -p ... --output-format json
  codex              Muse:        codex exec --json -s read-only ...
  laintas-cli        laintas-cli -e TASK --output-format json
  laintas-api        Laintas gateway /v1 with LAINTAS_SESSION_TOKEN
  openai             OpenAI API        (OPENAI_API_KEY)
  anthropic          Anthropic API     (ANTHROPIC_API_KEY)
  openrouter         OpenRouter        (OPENROUTER_API_KEY)
  deepseek           DeepSeek API      (DEEPSEEK_API_KEY)
  ollama             local Ollama      (no key, http://localhost:11434/v1)
  openai-compatible  any OpenAI-compatible endpoint (--base-url, --key-env)

Usage:
  python3 ai_acc.py <repo> --backend docstring
  python3 ai_acc.py <repo> --backend codex --model gpt-5-codex
  python3 ai_acc.py <repo> --backend deepseek --model deepseek-chat --max-blocks 50
  python3 ai_acc.py <repo> --dry-run        # plan only, no AI calls
"""
import argparse, ast, hashlib, html, io, json, keyword, os, re, subprocess
import sys, tokenize, urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LANG_NAMES = {"zh": "Simplified Chinese", "en": "English", "ja": "Japanese",
              "ko": "Korean", "de": "German", "fr": "French", "es": "Spanish"}

PROMPT = """You are a senior code reviewer. Below is one code block from a codebase
(file: {file}, symbol: {symbol}, lines {start}-{end}).
Write an external annotation for it (the annotation never enters the code; it is
shown above the code in a reader UI). Write the annotation in {lang_name}.
Output exactly one JSON object and nothing else:
{{"title": "one-line title: what this block does",
  "annotation": "2-4 sentences: what it does, why, and any edge cases or pitfalls",
  "key_point": "one-line key trade-off or risk, or an empty string"}}

Code:
```
{code}
```"""

# ---------------------------------------------------------------- blocks

def norm_hash(text: str) -> str:
    """Hash of code with comments stripped and whitespace collapsed, so pure
    re-indentation / comment edits do not invalidate an annotation."""
    try:
        toks = [t for t in tokenize.generate_tokens(io.StringIO(text).readline)
                if t.type not in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE,
                                  tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING)]
        norm = " ".join(t.string for t in toks)
    except Exception:
        norm = re.sub(r"\s+", " ", text)
    return hashlib.sha256(norm.encode()).hexdigest()[:10]

class Block:
    def __init__(self, file, symbol, start, end, code):
        self.file, self.symbol, self.start, self.end, self.code = file, symbol, start, end, code
        self.hash = norm_hash(code)
    lang = "zh"
    @property
    def key(self): return f"{self.file}::{self.symbol}::{self.hash}::{self.lang}"

def py_blocks(rel: str, src: str):
    lines = src.splitlines()
    tree = ast.parse(src)
    blocks, covered_until = [], 0
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        start = min([d.lineno for d in node.decorator_list] + [node.lineno]) if node.decorator_list else node.lineno
        if start - 1 > covered_until:
            seg = "\n".join(lines[covered_until:start - 1])
            if seg.strip():
                name = "(module head)" if covered_until == 0 else "(module level)"
                blocks.append(Block(rel, name, covered_until + 1, start - 1, seg))
        end = node.end_lineno
        if isinstance(node, ast.ClassDef) and end - start > 70:
            head_end = node.body[0].lineno - 1 if node.body else end
            blocks.append(Block(rel, node.name + " (class head)", start, head_end,
                                "\n".join(lines[start - 1:head_end])))
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    s2 = min([d.lineno for d in sub.decorator_list] + [sub.lineno]) if sub.decorator_list else sub.lineno
                    blocks.append(Block(rel, f"{node.name}.{sub.name}", s2, sub.end_lineno,
                                        "\n".join(lines[s2 - 1:sub.end_lineno])))
        else:
            blocks.append(Block(rel, node.name, start, end, "\n".join(lines[start - 1:end])))
        covered_until = end
    tail = "\n".join(lines[covered_until:])
    if tail.strip():
        blocks.append(Block(rel, "(module tail)", covered_until + 1, len(lines), tail))
    if not blocks and src.strip():
        blocks.append(Block(rel, "(module)", 1, len(lines), src))
    return blocks

_JS_ANCHOR = re.compile(r"^(?:export\s+)?(?:async\s+)?(?:function\s+(\w+)|class\s+(\w+)|const\s+(\w+)\s*=\s*(?:async\s*)?\()")

def js_blocks(rel: str, src: str, chunk=80):
    """Fallback chunking for JS/TS: split at top-level anchors, cap chunk size."""
    lines = src.splitlines(); starts = [0]
    for i, l in enumerate(lines):
        if i > 0 and _JS_ANCHOR.match(l): starts.append(i)
    starts.append(len(lines)); blocks = []
    for a, b in zip(starts, starts[1:]):
        m = _JS_ANCHOR.match(lines[a]) if a < len(lines) else None
        name = next((g for g in m.groups() if g), "(chunk)") if m else "(chunk)"
        for c in range(a, b, chunk):
            e = min(c + chunk, b)
            blocks.append(Block(rel, name if c == a else name + " (cont.)", c + 1, e,
                                "\n".join(lines[c:e])))
    return [b for b in blocks if b.code.strip()]

def docstring_of(block: Block) -> dict:
    """Offline fallback annotation: docstring + signature, no AI involved."""
    try:
        tree = ast.parse(block.code)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
                ds = ast.get_docstring(node)
                if ds:
                    first = ds.strip().splitlines()[0]
                    return {"title": first[:60], "annotation": ds.strip()[:600],
                            "key_point": "", "backend": "docstring"}
    except Exception:
        pass
    head = next((l.strip() for l in block.code.splitlines() if l.strip()), "")
    return {"title": head[:60] or block.symbol,
            "annotation": "(offline mode) No docstring found; connect an AI backend for a full annotation.",
            "key_point": "", "backend": "docstring"}

# ---------------------------------------------------------------- backends

def extract_json(text: str) -> dict:
    # Scan every "{" and raw-decode: robust against prose or code braces
    # around the JSON object (a greedy regex over-matches and breaks).
    dec, best = json.JSONDecoder(), None
    for m in re.finditer(r"\{", text):
        try: obj, _ = dec.raw_decode(text[m.start():])
        except Exception: continue
        if isinstance(obj, dict):
            if "annotation" in obj or "title" in obj: return obj
            if best is None: best = obj
    if best is not None: return best
    raise ValueError("no JSON object in model output")

def run_cli(cmd, prompt, timeout=600):
    r = subprocess.run(cmd + [prompt], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} exited {r.returncode}: {r.stderr[-300:]}")
    return r.stdout

def http_json(url, payload, headers, timeout=300):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read())

class Backend:
    name = "base"
    def available(self): return True, ""
    def annotate(self, block, prompt) -> dict: raise NotImplementedError

class DocstringBackend(Backend):
    name = "docstring"
    def annotate(self, block, prompt): return docstring_of(block)

class ClaudeBackend(Backend):
    name = "claude"
    def __init__(self, model=None): self.model = model
    def available(self):
        ok = subprocess.run(["which", "claude"], capture_output=True).returncode == 0
        return ok, "claude CLI not found (install Claude Code first)"
    def annotate(self, block, prompt):
        cmd = ["claude", "-p", "--output-format", "json"]
        if self.model: cmd += ["--model", self.model]
        out = run_cli(cmd, prompt)
        try: return extract_json(json.loads(out).get("result", out))
        except Exception: return extract_json(out)

class CodexBackend(Backend):
    name = "codex"
    def __init__(self, model=None): self.model = model
    def available(self):
        ok = subprocess.run(["which", "codex"], capture_output=True).returncode == 0
        return ok, "codex CLI not found (install the Muse first)"
    def annotate(self, block, prompt):
        cmd = ["codex", "exec", "--json", "-s", "read-only", "--skip-git-repo-check"]
        if self.model: cmd += ["-m", self.model]
        out = run_cli(cmd, prompt)
        texts = []
        for line in out.splitlines():
            try:
                ev = json.loads(line)
                if ev.get("type") == "item.completed" and ev.get("item", {}).get("type") == "agent_message":
                    texts.append(ev["item"].get("text", ""))
            except Exception: pass
        return extract_json(texts[-1] if texts else out)

def resolve_cli(name):
    """Find a CLI binary even when the shell PATH lacks ~/.local/bin."""
    import shutil
    found = shutil.which(name)
    if found: return found
    cand = Path.home() / ".local" / "bin" / name
    return str(cand) if cand.exists() else None

class LaintasCliBackend(Backend):
    name = "laintas-cli"
    def __init__(self, model=None):
        self.model = model
        override = os.environ.get("AI_ACC_LAINTAS_CLI")
        self.prefix = override.split() if override else None
        self.bin = resolve_cli("laintas-cli")
    def available(self):
        return bool(self.prefix or self.bin), "laintas-cli not found (install Laintas CLI first)"
    def annotate(self, block, prompt):
        cmd = (self.prefix or [self.bin]) + ["-e", prompt, "--output-format", "json", "-y"]
        if self.model: cmd += ["--model", self.model]
        account = os.environ.get("AI_ACC_LAINTAS_ACCOUNT")
        if account: cmd += ["--account", account]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        try:
            env = json.loads(r.stdout)
            if isinstance(env, dict) and "result" in env:
                if not env.get("success"):
                    raise RuntimeError(f"laintas-cli error: {env.get('error')}")
                return extract_json(env["result"])
        except json.JSONDecodeError:
            pass
        if r.returncode != 0: raise RuntimeError(f"laintas-cli exited {r.returncode}: {r.stderr[-300:]}")
        return extract_json(r.stdout)

class OpenAICompatBackend(Backend):
    """Any OpenAI-compatible /chat/completions endpoint (BYOK)."""
    def __init__(self, name, base_url, key_env, model, extra_headers=None):
        self.name, self.base_url, self.key_env, self.model = name, base_url, key_env, model
        self.extra_headers = extra_headers or {}
    def available(self):
        if self.key_env and not os.environ.get(self.key_env):
            return False, f"missing env var {self.key_env} (BYOK: export {self.key_env}=... first)"
        return True, ""
    def annotate(self, block, prompt):
        key = os.environ.get(self.key_env, "") if self.key_env else ""
        headers = {"Authorization": f"Bearer {key}", **self.extra_headers} if key else {}
        data = http_json(self.base_url.rstrip("/") + "/chat/completions",
                         {"model": self.model, "temperature": 0.2,
                          "messages": [{"role": "user", "content": prompt}]}, headers)
        return extract_json(data["choices"][0]["message"]["content"])

class AnthropicBackend(Backend):
    name = "anthropic"
    def __init__(self, model): self.model = model
    def available(self):
        return bool(os.environ.get("ANTHROPIC_API_KEY")), "missing env var ANTHROPIC_API_KEY"
    def annotate(self, block, prompt):
        data = http_json("https://api.anthropic.com/v1/messages",
                         {"model": self.model, "max_tokens": 1024,
                          "messages": [{"role": "user", "content": prompt}]},
                         {"x-api-key": os.environ["ANTHROPIC_API_KEY"],
                          "anthropic-version": "2023-06-01"})
        return extract_json("".join(p.get("text", "") for p in data["content"]))

class LaintasApiBackend(OpenAICompatBackend):
    """Laintas gateway: session token, no personal API key exists by design."""
    def __init__(self, model):
        super().__init__("laintas-api", "https://laintas.com/v1", "", model)
    def available(self):
        return bool(os.environ.get("LAINTAS_SESSION_TOKEN")), \
            "missing LAINTAS_SESSION_TOKEN (sign in with a Laintas account via device code to get a session token)"
    def annotate(self, block, prompt):
        data = http_json("https://laintas.com/v1/chat/completions",
                         {"model": self.model, "temperature": 0.2,
                          "messages": [{"role": "user", "content": prompt}]},
                         {"X-Session-Token": os.environ["LAINTAS_SESSION_TOKEN"]})
        return extract_json(data["choices"][0]["message"]["content"])

_HOST_ANNOTATOR = None

def set_host_annotator(fn):
    """Plug in the host environment's model callable (used by the
    laintas-cli extension: the CLI's own backend gateway, so annotations
    run on the session's current model instead of shelling back out to
    a laintas-cli subprocess). fn(prompt) -> reply text."""
    global _HOST_ANNOTATOR
    _HOST_ANNOTATOR = fn

class HostBackend(Backend):
    name = "host"
    def available(self):
        return _HOST_ANNOTATOR is not None, \
            "host backend is only available inside a host environment (e.g. the laintas-cli extension)"
    def annotate(self, block, prompt):
        return extract_json(_HOST_ANNOTATOR(prompt))

def make_backend(name, model, base_url, key_env):
    m = model
    if name == "docstring": return DocstringBackend()
    if name == "host": return HostBackend()
    if name == "claude": return ClaudeBackend(m)
    if name == "codex": return CodexBackend(m)
    if name == "laintas-cli": return LaintasCliBackend(m)
    if name == "laintas-api": return LaintasApiBackend(m or "gpt-6-luna")
    if name == "anthropic": return AnthropicBackend(m or "claude-sonnet-4-5")
    if name == "openai": return OpenAICompatBackend("openai", "https://api.openai.com/v1", "OPENAI_API_KEY", m or "gpt-5-mini")
    if name == "openrouter": return OpenAICompatBackend("openrouter", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", m or "deepseek/deepseek-chat")
    if name == "deepseek": return OpenAICompatBackend("deepseek", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", m or "deepseek-chat")
    if name == "ollama": return OpenAICompatBackend("ollama", base_url or "http://localhost:11434/v1", "", m or "qwen3:8b")
    if name == "openai-compatible":
        if not base_url: raise SystemExit("openai-compatible requires --base-url")
        return OpenAICompatBackend("openai-compatible", base_url, key_env or "AI_ACC_API_KEY", m or "default")
    raise SystemExit(f"unknown backend: {name}")

# ---------------------------------------------------------------- site

CSS = """
*{box-sizing:border-box} body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;background:#fff;color:#1f2328}
header{position:sticky;top:0;z-index:5;background:#24292f;color:#fff;height:48px;padding:0 16px;display:flex;gap:14px;align-items:center;overflow:hidden}
header .brand{font-weight:700;white-space:nowrap} header .fname{font-family:ui-monospace,Menlo,monospace;font-size:13px;color:#d0d7de;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
header .hmeta{font-size:12px;color:#8b949e;white-space:nowrap} header .spacer{flex:1}
.layout{display:grid;grid-template-columns:272px 1fr 46px;max-width:1440px;margin:0 auto}
aside{border-right:1px solid #d0d7de;padding:14px 10px;position:sticky;top:48px;height:calc(100vh - 48px);overflow:auto}
aside h3{margin:2px 6px 10px;font-size:12px;text-transform:uppercase;color:#656d76}
.tfile{display:block;padding:4px 8px 4px 22px;font-family:ui-monospace,Menlo,monospace;font-size:12.5px;border-radius:6px;white-space:nowrap;color:#1f2328;text-decoration:none}
.tfile:hover{background:#f6f8fa} .tfile.active{background:#ddf4ff;font-weight:600}
.tdir{font-family:ui-monospace,Menlo,monospace;font-size:12.5px;padding:4px 8px;color:#656d76}
main{padding:18px 22px 60px;min-width:0}
.intro{background:#f6f8fa;border:1px solid #d0d7de;border-radius:8px;padding:14px 18px;margin-bottom:18px;font-size:14px;line-height:1.7}
.sample-note{font-size:12px;color:#656d76;margin-bottom:8px}
.block{margin-bottom:22px;scroll-margin-top:64px}
.desc{background:#fff;border:1px solid #d0d7de;border-left:3px solid #0969da;border-radius:8px;padding:12px 16px}
.desc-title{font-weight:700;margin-bottom:6px} .desc p{margin:4px 0;font-size:14px;line-height:1.75}
.desc .key{color:#0969da} .badge{display:inline-block;font-size:11px;font-weight:700;border-radius:9px;padding:1px 8px;margin-right:8px;vertical-align:2px}
.badge.new{background:#dafbe1;color:#116329} .badge.changed{background:#fff8c5;color:#7d4e00} .meta{margin-top:8px;font-size:12px;color:#656d76;font-family:ui-monospace,Menlo,monospace}
.code{background:#f6f8fa;border:1px solid #d0d7de;border-radius:8px;padding:12px 14px;overflow-x:auto;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px;line-height:1.65;margin:8px 0 0}
.code .ln{display:inline-block;width:3em;text-align:right;margin-right:14px;color:#8b949e;user-select:none}
.tk-k{color:#cf222e} .tk-s{color:#0a3069} .tk-c{color:#6e7781;font-style:italic} .tk-n{color:#0550ae}
nav.mini{position:sticky;top:48px;height:calc(100vh - 48px);overflow:hidden;background:#f6f8fa;border-left:1px solid #d0d7de}
.mini-label{writing-mode:vertical-rl;font-size:11px;color:#656d76;padding:6px 0;text-align:center}
.mini-track{position:relative;cursor:pointer;padding:2px 5px}
.ml{height:2px;margin:0 0 1px;background:#a8b3bd;border-radius:1px}
.ml.com{background:#d3dae0} .ml.strs{background:#b6cfe8} .ml.blank{background:transparent}
.mtick{position:absolute;left:0;width:3px;height:14px;background:#0969da;border-radius:2px}
.mini-view{position:absolute;left:0;right:0;background:rgba(9,105,218,.10);border:1px solid rgba(9,105,218,.35);border-radius:3px;pointer-events:none}
table{border-collapse:collapse;width:100%} td,th{border-bottom:1px solid #eaeef2;padding:7px 10px;text-align:left;font-size:13.5px}
td.f{font-family:ui-monospace,Menlo,monospace;font-size:12.5px}
@media (max-width:760px){.layout{grid-template-columns:1fr 34px} aside{display:none} main{padding:14px 12px 48px} header .hmeta{display:none}}
"""
MINI_JS = """
<script>
const track=document.getElementById('miniTrack'), view=document.getElementById('miniView');
function sync(){ const dh=document.documentElement.scrollHeight, mh=track.scrollHeight;
  const k=mh/dh; view.style.height=Math.max(24, innerHeight*k)+'px'; view.style.top=(scrollY*k)+'px'; }
addEventListener('scroll', sync, {passive:true}); addEventListener('resize', sync); sync();
track.addEventListener('click', e=>{ const r=track.getBoundingClientRect();
  const dh=document.documentElement.scrollHeight, mh=track.scrollHeight;
  scrollTo({top: ((e.clientY-r.top)/(mh/dh)) - innerHeight/2, behavior:'smooth'}); });
</script>"""

def esc(t): return html.escape(t)

def highlight_map(src: str):
    lines = src.splitlines(); marks = {}
    try: toks = list(tokenize.tokenize(io.BytesIO(src.encode()).readline))
    except Exception: toks = []
    for t in toks:
        cls = None
        if t.type == tokenize.STRING: cls = "tk-s"
        elif t.type == tokenize.COMMENT: cls = "tk-c"
        elif t.type == tokenize.NUMBER: cls = "tk-n"
        elif t.type == tokenize.NAME and t.string in keyword.kwlist: cls = "tk-k"
        if not cls: continue
        (sr, sc), (er, ec) = t.start, t.end
        for ln in range(sr, er + 1):
            a = sc if ln == sr else 0
            b = ec if ln == er else len(lines[ln - 1])
            if b > a: marks.setdefault(ln, []).append((a, b, cls))
    out = {}
    for ln, segs in marks.items():
        raw = lines[ln - 1]; parts, pos = [], 0
        for a, b, c in sorted(segs):
            if a < pos: continue
            parts.append(esc(raw[pos:a])); parts.append(f'<span class="{c}">{esc(raw[a:b])}</span>'); pos = b
        parts.append(esc(raw[pos:])); out[ln] = "".join(parts)
    return out, {ln for ln, segs in marks.items()
                 if any(c == "tk-s" and (b - a) > 12 for a, b, c in segs)}

def render_file_page(repo_name, rel, src, blocks, anns, all_files, commit, backend_name, changes=None):
    lines = src.splitlines()
    hl, str_lines = highlight_map(src) if rel.endswith(".py") else ({}, set())
    def code_html(n): return hl.get(n, esc(lines[n - 1]))
    tree = []
    for f in all_files:
        cls = "tfile active" if f == rel else "tfile"
        tree.append(f'<a class="{cls}" href="{esc(page_name(f))}">{esc(f)}</a>')
    secs = []
    for i, b in enumerate(blocks):
        a = anns.get(b.key)
        badge = ""
        if changes:
            kind = changes.get(f"{b.file}::{b.symbol}")
            if kind: badge = f'<span class="badge {kind}">{kind}</span>'
        if a:
            desc = (f'<div class="desc"><div class="desc-title">{badge}{esc(a.get("title",""))}</div>'
                    f'<p>{esc(a.get("annotation",""))}</p>'
                    + (f'<p class="key">Key point: {esc(a["key_point"])}</p>' if a.get("key_point") else "")
                    + f'<div class="meta">anchor {esc(b.symbol)} · lines {b.start}-{b.end} · content hash {b.hash} · based on {commit} · {esc(a.get("backend", backend_name))} annotation (external, not in code)</div></div>')
        else:
            desc = (f'<div class="desc"><div class="desc-title">{badge}{esc(b.symbol)}</div>'
                    f'<p>(annotation not generated yet)</p>'
                    f'<div class="meta">anchor {esc(b.symbol)} · lines {b.start}-{b.end} · content hash {b.hash}</div></div>')
        numbered = "\n".join(f'<span class="ln">{n}</span>{code_html(n)}' for n in range(b.start, b.end + 1))
        secs.append(f'<section class="block" id="b{i}">{desc}<pre class="code">{numbered}</pre></section>')
    ml = []
    for n, raw in enumerate(lines, start=1):
        st = raw.strip()
        if not st: ml.append('<div class="ml blank"></div>'); continue
        w = max(10, min(100, len(raw) / 0.95))
        cls = "ml com" if st.startswith("#") else ("ml strs" if n in str_lines else "ml")
        ml.append(f'<div class="{cls}" style="width:{w:.0f}%"></div>')
    ticks = "".join(f'<div class="mtick" style="top:{(b.start - 1) * 3}px"></div>' for b in blocks)
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(rel)} · AI-acc</title><style>{CSS}</style></head><body>
<header><span class="brand">AI-acc · Additional Code Comments</span>
<span class="fname">{esc(repo_name)} / {esc(rel)}</span><span class="spacer"></span>
<span class="hmeta">{len(lines)} lines · {len(blocks)} blocks · git {commit}</span></header>
<div class="layout"><aside><h3>Files</h3>{''.join(tree)}</aside>
<main>{''.join(secs)}</main>
<nav class="mini"><div class="mini-label">overview</div>
<div class="mini-track" id="miniTrack">{''.join(ml)}{ticks}<div class="mini-view" id="miniView"></div></div></nav>
</div>{MINI_JS}</body></html>"""

def page_name(rel: str) -> str:
    return rel.replace("/", "__") + ".html"

def render_index(repo_name, rows, commit, backend_name, history=None):
    trs = "".join(
        f'<tr><td class="f"><a href="{esc(page_name(r["file"]))}">{esc(r["file"])}</a></td>'
        f'<td>{r["stats"]["commits"] if r.get("stats") else "-"}</td>'
        f'<td>{(esc(r["stats"]["last_short"]) + " · " + esc(r["stats"]["last_subject"])) if r.get("stats") else "-"}</td>'
        f'<td>{("+" + str(r["stats"]["added"]) + " / -" + str(r["stats"]["deleted"])) if r.get("stats") else "-"}</td></tr>' for r in rows)
    total_b = sum(r["blocks"] for r in rows); total_a = sum(r["annotated"] for r in rows)
    track = ""
    if history and history.get("runs"):
        runs = list(reversed(history["runs"]))[:10]
        rtrs = "".join(
            f'<tr><td>{esc(r["time"])}</td><td>{esc(r["commit"])}</td><td>{r["blocks"]}</td>'
            f'<td>{r["annotated"]}</td><td>+{r["added"]}</td><td>~{r["changed"]}</td><td>-{r["removed"]}</td></tr>'
            for r in runs)
        last = history["runs"][-1]
        track = (f'<div class="intro" style="margin-top:14px"><b>Update tracking</b>: '
                 f'{len(history["runs"])} run(s) recorded. Latest ({esc(last["time"])}, {esc(last["commit"])}): '
                 f'+{last["added"]} new, ~{last["changed"]} changed, -{last["removed"]} removed block(s) since the previous run. '
                 f'Blocks that are new or changed in the latest run are badged on their file pages.</div>'
                 f'<table><tr><th>Run time</th><th>Commit</th><th>Blocks</th><th>Annotated</th>'
                 f'<th>+New</th><th>~Changed</th><th>-Removed</th></tr>{rtrs}</table>')
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(repo_name)} · AI-acc</title><style>{CSS}</style></head><body>
<header><span class="brand">AI-acc · Additional Code Comments</span>
<span class="fname">{esc(repo_name)}</span><span class="spacer"></span>
<span class="hmeta">git {commit} · backend {esc(backend_name)}</span></header>
<main style="max-width:1100px;margin:0 auto">
<div class="intro"><b>AI-acc overview</b>: {len(rows)} files, {total_b} code blocks, {total_a} annotated.
All annotations live outside the code in annotations.json (anchor = path + symbol + content hash);
sources are never modified, and after a code change only blocks whose hash changed are regenerated.</div>
<table><tr><th>File</th><th>Commits</th><th>Last change</th><th>Changes</th></tr>{trs}</table>
{track}
</main></body></html>"""

# ---------------------------------------------------------------- main

def collect_files(repo: Path, include, limit_files):
    files = []
    r = subprocess.run(["git", "-C", str(repo), "ls-files"], capture_output=True, text=True)
    if r.returncode == 0 and r.stdout.strip():
        cand = r.stdout.splitlines()
    else:
        cand = [str(p.relative_to(repo)) for p in repo.rglob("*") if p.is_file()
                and ".git" not in p.parts]
    for f in cand:
        if not (f.endswith(".py") or f.endswith((".js", ".ts", ".jsx", ".tsx"))): continue
        if any(part in ("node_modules", "dist", "venv", ".venv", "__pycache__") for part in Path(f).parts): continue
        if include and not any(re.search(pat, f) for pat in include): continue
        files.append(f)
    return sorted(files)[:limit_files] if limit_files else sorted(files)

def file_stats(repo: Path):
    """Per-file commit data from git history: commit count, +/- churn,
    and the most recent commit that touched the file."""
    stats = {}
    r = subprocess.run(["git", "-C", str(repo), "log", "--reverse", "--numstat",
                        "--format=COMMIT%x09%h%x09%s"], capture_output=True, text=True)
    if r.returncode != 0: return stats
    cur = ("", "")
    for line in r.stdout.splitlines():
        if line.startswith("COMMIT\t"):
            _, short, subject = line.split("\t", 2); cur = (short, subject); continue
        parts = line.split("\t")
        if len(parts) == 3:
            a, d, fname = parts
            st = stats.setdefault(fname, {"commits": 0, "added": 0, "deleted": 0,
                                          "last_short": "", "last_subject": ""})
            st["commits"] += 1
            st["added"] += int(a) if a.isdigit() else 0
            st["deleted"] += int(d) if d.isdigit() else 0
            st["last_short"], st["last_subject"] = cur
    return stats

def main(argv=None):
    ap = argparse.ArgumentParser(prog="ai-acc", description="AI-acc: Additional Code Comments")
    ap.add_argument("repo")
    ap.add_argument("--backend", default="docstring")
    ap.add_argument("--model", default=None)
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--key-env", default=None)
    ap.add_argument("--out", default=None, help="output directory (default <repo>/ai-acc-site)")
    ap.add_argument("--include", action="append", default=None, help="file-name regex filter, repeatable")
    ap.add_argument("--limit-files", type=int, default=0)
    ap.add_argument("--max-blocks", type=int, default=200, help="max blocks to generate in this run")
    ap.add_argument("--concurrency", type=int, default=3)
    ap.add_argument("--lang", default="zh",
                    help="annotation language: zh/en/ja/ko/... or a full language name (default zh)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    repo = Path(args.repo).resolve()
    out = Path(args.out).resolve() if args.out else repo / "ai-acc-site"
    out.mkdir(parents=True, exist_ok=True)
    commit_r = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True)
    commit = commit_r.stdout.strip() or "nogit"
    Block.lang = args.lang
    backend = make_backend(args.backend, args.model, args.base_url, args.key_env)
    ok, why = backend.available()
    if not ok: raise SystemExit(f"backend {backend.name} unavailable: {why}")

    cache_path = out / "cache.json"
    cache = json.loads(cache_path.read_text()) if cache_path.exists() else {}
    files = collect_files(repo, args.include, args.limit_files)
    all_blocks, per_file = [], {}
    for rel in files:
        src = (repo / rel).read_text(errors="replace")
        try:
            bl = py_blocks(rel, src) if rel.endswith(".py") else js_blocks(rel, src)
        except SyntaxError:
            bl = js_blocks(rel, src)
        per_file[rel] = (src, bl); all_blocks += bl
    todo = [b for b in all_blocks if b.key not in cache]
    print(f"repo={repo} commit={commit} backend={backend.name} model={args.model or '-'} lang={args.lang}")
    print(f"files={len(files)} blocks={len(all_blocks)} cached={len(all_blocks) - len(todo)} to_generate={len(todo)}")
    if args.dry_run:
        for b in todo[:50]: print("  TODO", b.key)
        print("dry-run finished; no AI calls made."); return
    todo = todo[:args.max_blocks]
    def work(b):
        prompt = PROMPT.format(symbol=b.symbol, start=b.start, end=b.end, file=b.file,
                               code=b.code, lang_name=LANG_NAMES.get(args.lang, args.lang))
        a = backend.annotate(b, prompt)
        if not str(a.get("annotation", "")).strip():
            raise RuntimeError("backend returned an empty annotation")
        a.setdefault("backend", backend.name)
        return b.key, {k: a.get(k, "") for k in ("title", "annotation", "key_point")} | {"backend": a["backend"]}
    done, failed = 0, 0
    if backend.name in ("docstring",) or args.concurrency <= 1:
        results = (work(b) for b in todo)
        for k, a in results:
            cache[k] = a; done += 1
    else:
        with ThreadPoolExecutor(max_workers=args.concurrency) as ex:
            futs = {ex.submit(work, b): b for b in todo}
            for fut in futs:
                try: k, a = fut.result(); cache[k] = a; done += 1
                except Exception as e:
                    failed += 1; print("  FAIL", futs[fut].key, str(e)[:160])
    cache_path.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
    # --- update tracking: diff the block manifest against the previous run
    from datetime import datetime
    hist_path = out / "history.json"
    history = json.loads(hist_path.read_text()) if hist_path.exists() else {"runs": [], "manifest": {}}
    manifest_now = {f"{b.file}::{b.symbol}": b.hash for b in all_blocks}
    prev = history.get("manifest", {})
    changes = {}
    if history.get("runs"):
        for k, h in manifest_now.items():
            if k not in prev: changes[k] = "new"
            elif prev[k] != h: changes[k] = "changed"
        n_added = sum(1 for v in changes.values() if v == "new")
        n_changed = sum(1 for v in changes.values() if v == "changed")
        n_removed = sum(1 for k in prev if k not in manifest_now)
    else:
        n_added = n_changed = n_removed = 0  # first run is the baseline
    record = {"time": datetime.now().astimezone().isoformat(timespec="seconds"),
              "commit": commit, "files": len(files), "blocks": len(all_blocks),
              "annotated": sum(1 for b in all_blocks if b.key in cache),
              "added": n_added, "changed": n_changed, "removed": n_removed}
    last = history["runs"][-1] if history.get("runs") else None
    if not last or last["commit"] != commit or (n_added, n_changed, n_removed) != (0, 0, 0) or not history.get("runs"):
        record["diff"] = changes
        history.setdefault("runs", []).append(record)
        render_changes = changes
    else:
        render_changes = last.get("diff", {})  # re-render: keep the latest run's badges
    changes = render_changes
    history["manifest"] = manifest_now
    hist_path.write_text(json.dumps(history, ensure_ascii=False, indent=1))
    print(f"changes since last run: +{n_added} new, ~{n_changed} changed, -{n_removed} removed "
          f"({len(history['runs'])} run(s) tracked)")
    sidecar = [{"file": b.file, "symbol": b.symbol, "lines": [b.start, b.end],
                "content_hash": b.hash, "based_on_commit": commit, "lang": args.lang, **cache[b.key]}
               for b in all_blocks if b.key in cache]
    (out / "annotations.json").write_text(json.dumps(sidecar, ensure_ascii=False, indent=1))
    stats = file_stats(repo)
    rows = []
    for rel in files:
        src, bl = per_file[rel]
        page = render_file_page(repo.name, rel, src, bl, cache, files, commit, backend.name, changes)
        (out / page_name(rel)).write_text(page)
        rows.append({"file": rel, "lines": len(src.splitlines()), "blocks": len(bl),
                     "annotated": sum(1 for b in bl if b.key in cache), "stats": stats.get(rel)})
    (out / "index.html").write_text(render_index(repo.name, rows, commit, backend.name, history))
    print(f"generated={done} failed={failed} site={out}/index.html")

if __name__ == "__main__":
    main()
