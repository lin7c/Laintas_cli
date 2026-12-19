"""Project registry storage for the project extension.

The host supplies a directory scoped to the active account. Standalone
use retains the original project directory under LAINTAS_HOME.

* ``projects.json``    -- the registry: projects and dependency edges.
* ``layout.json``      -- graph node positions. Pure view state; it never
  feeds back into the registry's meaning.
* ``scan-draft.json``  -- the latest directory scan, awaiting review. A scan
  never writes the registry directly.

Stdlib only, like the ai-pow package: this module must not import the host.
Writes are atomic (temp file, fsync, ``os.replace``) because the registry is
the one copy of the person's project map.

An edge ``{"from": A, "to": B, "kind": "depends"}`` reads "A depends on B".
Cycles are allowed (real projects do depend on each other in loops); every
edge carries a recomputed ``cyclic`` flag saying whether it lies on one.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Optional

STATUSES = ("active", "paused", "done", "archived")
EDGE_KIND = "depends"

_FILES = {"registry": "projects.json", "layout": "layout.json",
          "draft": "scan-draft.json"}


# ── locations and atomic JSON ─────────────────────────────────────────────

_account_dir: Optional[Path] = None


def bind_storage(directory: Optional[Path]) -> None:
    global _account_dir
    _account_dir = Path(directory) if directory is not None else None


def storage_dir() -> Path:
    """The extension's data directory, resolved fresh on every call."""
    if _account_dir is not None:
        return _account_dir
    base = os.environ.get("LAINTAS_HOME") or str(Path.home() / ".laintas")
    return Path(base).expanduser() / "project"


def _file(kind: str) -> Path:
    return storage_dir() / _FILES[kind]


def _read_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return default
    if default is None:
        return value
    return value if isinstance(value, type(default)) else default


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _now() -> float:
    return time.time()


# ── registry ──────────────────────────────────────────────────────────────

def empty_registry() -> dict:
    return {"version": 1, "projects": [], "edges": []}


def load_registry() -> dict:
    data = _read_json(_file("registry"), empty_registry())
    data.setdefault("version", 1)
    data.setdefault("projects", [])
    data.setdefault("edges", [])
    return data


def save_registry(registry: dict) -> None:
    _write_json(_file("registry"), registry)


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")
    return slug or "project"


def _unique_id(registry: dict, name: str) -> str:
    base = slugify(name)
    taken = {p["id"] for p in registry["projects"]}
    candidate, n = base, 2
    while candidate in taken:
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def find_project(registry: dict, ref: str) -> Optional[dict]:
    """A project by id, or by name (case-insensitive)."""
    if not ref:
        return None
    for project in registry["projects"]:
        if project["id"] == ref:
            return project
    lowered = str(ref).lower()
    for project in registry["projects"]:
        if project["name"].lower() == lowered:
            return project
    return None


def project_by_path(registry: dict, path: str) -> Optional[dict]:
    target = os.path.realpath(str(path or ""))
    for project in registry["projects"]:
        if any(os.path.realpath(p) == target for p in project["paths"]):
            return project
    return None


def add_project(registry: dict, name: str, path: str, goal: str = "",
                next_step: str = "") -> dict:
    name = str(name or "").strip()
    if not name:
        raise ValueError("a project needs a name")
    if find_project(registry, name) is not None:
        raise ValueError(f"a project named {name!r} already exists")
    resolved = os.path.realpath(str(path or ""))
    existing = project_by_path(registry, resolved)
    if existing is not None:
        raise ValueError(
            f"{resolved} is already registered as {existing['name']!r}")
    stamp = _now()
    project = {
        "id": _unique_id(registry, name),
        "name": name,
        "paths": [resolved],
        "goal": str(goal or ""),
        "status": "active",
        "next": str(next_step or ""),
        "created": stamp,
        "updated": stamp,
    }
    registry["projects"].append(project)
    return project


def remove_project(registry: dict, ref: str) -> tuple:
    """Remove a project and every edge touching it. Returns (project, edges)."""
    project = find_project(registry, ref)
    if project is None:
        raise ValueError(f"no project named {ref!r}")
    pid = project["id"]
    kept = [e for e in registry["edges"]
            if e["from"] != pid and e["to"] != pid]
    removed = len(registry["edges"]) - len(kept)
    registry["edges"] = kept
    registry["projects"] = [p for p in registry["projects"] if p["id"] != pid]
    _recompute_cycles(registry)
    return project, removed


def set_field(registry: dict, ref: str, field: str, value: str) -> dict:
    project = find_project(registry, ref)
    if project is None:
        raise ValueError(f"no project named {ref!r}")
    if field == "status":
        value = str(value or "").strip().lower()
        if value not in STATUSES:
            raise ValueError(
                f"status must be one of: {', '.join(STATUSES)}")
        project["status"] = value
    elif field in ("goal", "next"):
        project[field] = str(value or "")
    else:
        raise ValueError("field must be one of: goal, next, status")
    project["updated"] = _now()
    return project


# ── edges ─────────────────────────────────────────────────────────────────

def find_edge(registry: dict, from_id: str, to_id: str) -> Optional[dict]:
    for edge in registry["edges"]:
        if edge["from"] == from_id and edge["to"] == to_id:
            return edge
    return None


def _recompute_cycles(registry: dict) -> None:
    """Flag every edge that lies on a directed cycle.

    Edge u->v is on a cycle exactly when v can reach u. Graphs here are
    hand-sized, so plain per-node reachability is the right cost.
    """
    adjacency: dict = {}
    for edge in registry["edges"]:
        adjacency.setdefault(edge["from"], []).append(edge["to"])

    def reachable(start: str) -> set:
        seen, stack = set(), [start]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            stack.extend(adjacency.get(node, ()))
        return seen

    reach = {node: reachable(node) for node in adjacency}
    for edge in registry["edges"]:
        edge["cyclic"] = edge["from"] in reach.get(edge["to"], set())


def add_edge(registry: dict, from_ref: str, to_ref: str,
             note: str = "") -> tuple:
    """Add "from depends on to". Returns (edge, created)."""
    source = find_project(registry, from_ref)
    target = find_project(registry, to_ref)
    if source is None:
        raise ValueError(f"no project named {from_ref!r}")
    if target is None:
        raise ValueError(f"no project named {to_ref!r}")
    if source["id"] == target["id"]:
        raise ValueError("a project cannot depend on itself")
    existing = find_edge(registry, source["id"], target["id"])
    if existing is not None:
        return existing, False
    edge = {"from": source["id"], "to": target["id"], "kind": EDGE_KIND,
            "note": str(note or ""), "cyclic": False}
    registry["edges"].append(edge)
    _recompute_cycles(registry)
    return edge, True


def remove_edge(registry: dict, from_ref: str, to_ref: str) -> bool:
    source = find_project(registry, from_ref)
    target = find_project(registry, to_ref)
    if source is None or target is None:
        return False
    edge = find_edge(registry, source["id"], target["id"])
    if edge is None:
        return False
    registry["edges"].remove(edge)
    _recompute_cycles(registry)
    return True


def set_edge_note(registry: dict, from_id: str, to_id: str,
                  note: str) -> dict:
    edge = find_edge(registry, from_id, to_id)
    if edge is None:
        raise ValueError("no such dependency")
    edge["note"] = str(note or "")
    return edge


def dependencies(registry: dict, project_id: str) -> list:
    """The projects `project_id` depends on, in registry order."""
    wanted = {e["to"] for e in registry["edges"] if e["from"] == project_id}
    return [p for p in registry["projects"] if p["id"] in wanted]


def dependents(registry: dict, project_id: str) -> list:
    """The projects that depend on `project_id`, in registry order."""
    wanted = {e["from"] for e in registry["edges"] if e["to"] == project_id}
    return [p for p in registry["projects"] if p["id"] in wanted]


# ── layout (view state only) ──────────────────────────────────────────────

def load_layout() -> dict:
    data = _read_json(_file("layout"), {})
    return data if isinstance(data, dict) else {}


def save_layout(layout: dict) -> None:
    _write_json(_file("layout"), layout)


def set_position(project_id: str, x: float, y: float) -> dict:
    layout = load_layout()
    layout[project_id] = {"x": float(x), "y": float(y)}
    save_layout(layout)
    return layout


def clear_layout() -> None:
    save_layout({})


# ── scan draft ────────────────────────────────────────────────────────────

def save_draft(draft: dict) -> None:
    _write_json(_file("draft"), draft)


def load_draft() -> Optional[dict]:
    path = _file("draft")
    if not path.is_file():
        return None
    data = _read_json(path, None)
    return data if isinstance(data, dict) else None


def clear_draft() -> None:
    try:
        _file("draft").unlink()
    except OSError:
        pass


def _draft_edge_key(edge: dict) -> tuple:
    return (os.path.realpath(edge.get("from_path", "")),
            os.path.realpath(edge.get("to_path", "")))


def _prune_draft(draft: dict) -> None:
    if not draft.get("projects") and not draft.get("edges"):
        clear_draft()
    else:
        save_draft(draft)


def _register_candidate(registry: dict, item: dict, path: str) -> dict:
    """Two checkouts of the same package still have distinct paths."""
    name = str(item.get("name") or "").strip() or path
    candidate = name
    number = 2
    while find_project(registry, candidate) is not None:
        candidate = f"{name} ({number})"
        number += 1
    return add_project(registry, candidate, path)


def preview_draft_names(registry: dict, draft: dict) -> None:
    """Show the same unique names in the draft, graph edges and bulk apply."""
    preview = {"projects": list(registry["projects"])}
    names = {}
    for item in draft["projects"]:
        path = item["path"]
        project = project_by_path(preview, path) or _register_candidate(preview, item, path)
        names[path] = item["name"] = project["name"]
    for edge in draft["edges"]:
        for side in ("from", "to"):
            edge[side + "_name"] = names[edge[side + "_path"]]


def draft_accept_project(path: str) -> Optional[dict]:
    """Register one draft project (by path). Returns the project or None."""
    draft = load_draft()
    if draft is None:
        return None
    target = os.path.realpath(str(path or ""))
    item = next((p for p in draft.get("projects", [])
                 if os.path.realpath(p.get("path", "")) == target), None)
    if item is None:
        return None
    registry = load_registry()
    project = project_by_path(registry, target)
    if project is None:
        project = _register_candidate(registry, item, target)
        save_registry(registry)
    draft["projects"] = [p for p in draft["projects"] if p is not item]
    _prune_draft(draft)
    return project


def draft_reject_project(path: str) -> bool:
    draft = load_draft()
    if draft is None:
        return False
    target = os.path.realpath(str(path or ""))
    before = len(draft.get("projects", []))
    draft["projects"] = [p for p in draft.get("projects", [])
                         if os.path.realpath(p.get("path", "")) != target]
    if len(draft["projects"]) == before:
        return False
    _prune_draft(draft)
    return True


def draft_accept_edge(from_path: str, to_path: str) -> Optional[dict]:
    draft = load_draft()
    if draft is None:
        return None
    key = (os.path.realpath(str(from_path or "")),
           os.path.realpath(str(to_path or "")))
    item = next((e for e in draft.get("edges", [])
                 if _draft_edge_key(e) == key), None)
    if item is None:
        return None
    registry = load_registry()
    source = project_by_path(registry, key[0])
    target = project_by_path(registry, key[1])
    if source is None or target is None:
        raise ValueError("register both projects before accepting the edge")
    edge, _created = add_edge(registry, source["id"], target["id"],
                              item.get("note", ""))
    save_registry(registry)
    draft["edges"] = [e for e in draft["edges"] if e is not item]
    _prune_draft(draft)
    return edge


def draft_reject_edge(from_path: str, to_path: str) -> bool:
    draft = load_draft()
    if draft is None:
        return False
    key = (os.path.realpath(str(from_path or "")),
           os.path.realpath(str(to_path or "")))
    before = len(draft.get("edges", []))
    draft["edges"] = [e for e in draft.get("edges", [])
                      if _draft_edge_key(e) != key]
    if len(draft["edges"]) == before:
        return False
    _prune_draft(draft)
    return True


def apply_draft() -> dict:
    """Bulk-accept the whole draft. Returns counts of what changed."""
    draft = load_draft()
    if draft is None:
        return {"projects_added": 0, "edges_added": 0, "edges_skipped": 0}
    registry = load_registry()
    added_projects = 0
    for item in draft.get("projects", []):
        path = os.path.realpath(item.get("path", ""))
        if path and project_by_path(registry, path) is None:
            _register_candidate(registry, item, path)
            added_projects += 1
    added_edges = skipped_edges = 0
    for item in draft.get("edges", []):
        source = project_by_path(registry,
                                 os.path.realpath(item.get("from_path", "")))
        target = project_by_path(registry,
                                 os.path.realpath(item.get("to_path", "")))
        if source is None or target is None:
            skipped_edges += 1
            continue
        _edge, created = add_edge(registry, source["id"], target["id"],
                                  item.get("note", ""))
        if created:
            added_edges += 1
        else:
            skipped_edges += 1
    save_registry(registry)
    clear_draft()
    return {"projects_added": added_projects, "edges_added": added_edges,
            "edges_skipped": skipped_edges}


# ── AI-PoW evidence (read-only) ───────────────────────────────────────────

def _aipow_database(project_path: str) -> Optional[Path]:
    """The AI-PoW event database of a repository, if it is recording."""
    marker = Path(project_path) / ".git"
    git_dir: Optional[Path] = None
    try:
        if marker.is_dir():
            git_dir = marker
        elif marker.is_file():
            text = marker.read_text(encoding="utf-8", errors="replace")
            first = text.splitlines()[0] if text.splitlines() else ""
            if first.startswith("gitdir:"):
                raw = first[len("gitdir:"):].strip()
                candidate = Path(raw)
                git_dir = candidate if candidate.is_absolute() \
                    else Path(project_path) / candidate
    except OSError:
        return None
    if git_dir is None:
        return None
    database = git_dir / "ai-pow" / "events.sqlite3"
    return database if database.is_file() else None


def pow_evidence(project: dict) -> Optional[dict]:
    """The latest sealed AI-PoW proof for a project, read-only.

    Returns {"score", "grade", "commit"} or None when the repository is not
    recording with AI-PoW (or its record cannot be read). This only ever
    reads; AI-PoW's store is its own.
    """
    for path in project.get("paths", []):
        database = _aipow_database(path)
        if database is None:
            continue
        try:
            connection = sqlite3.connect(
                f"file:{database}?mode=ro", uri=True)
            try:
                row = connection.execute(
                    "SELECT body FROM proofs ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
            finally:
                connection.close()
        except sqlite3.Error:
            continue
        if not row:
            continue
        try:
            proof = json.loads(row[0])
        except (TypeError, ValueError):
            continue
        score = proof.get("score") or {}
        if score.get("value") is None:
            continue
        return {"score": score.get("value"),
                "grade": score.get("grade"),
                "commit": str(proof.get("commit") or "")[:7]}
    return None
