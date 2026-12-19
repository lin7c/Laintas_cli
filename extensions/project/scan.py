"""Directory scanner for the project extension.

`scan` drafts a project map from what is actually on disk. It never writes
the registry: the result is a draft the person reviews (in the graph page,
or with `/project scan apply`).

A directory is a candidate project when it is a Git work tree or carries a
manifest marker. Candidate dependency edges come only from evidence found
in the projects' own manifest/config files, and every candidate edge keeps
the evidence string that produced it. Nothing is inferred beyond that.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Optional

MARKER_FILES = ("package.json", "pyproject.toml", "Cargo.toml", "go.mod",
                "extension.json", "composer.json")
STACK_BY_MARKER = {
    "package.json": "node",
    "pyproject.toml": "python",
    "Cargo.toml": "rust",
    "go.mod": "go",
    "composer.json": "php",
    "extension.json": "laintas-extension",
}
SKIP_DIRS = frozenset({
    "node_modules", ".git", "venv", ".venv", ".laintas", "dist", "build",
    "out", "target", "__pycache__", ".next", ".tox", ".mypy_cache",
    ".pytest_cache", "coverage",
})
# Files whose text may carry a reference to a sibling project.
SCAN_NAMES = frozenset({
    "package.json", "pyproject.toml", "Cargo.toml", "go.mod",
    "composer.json", "extension.json", ".gitmodules",
    "docker-compose.yml", "docker-compose.yaml", "compose.yml",
    "compose.yaml", "pnpm-workspace.yaml", "tsconfig.json",
    "tsconfig.base.json", "go.work", "settings.gradle", "settings.gradle.kts",
})
SCAN_SUFFIXES = (".json", ".toml", ".yaml", ".yml")
MAX_DEPTH = 2
MAX_DIRS = 600
MAX_FILES_PER_PROJECT = 48
MAX_FILE_BYTES = 256 * 1024


def _is_git_marker(marker: Path) -> bool:
    """A `.git` Git itself would accept -- not an empty stray directory."""
    try:
        if marker.is_dir():
            return (marker / "HEAD").is_file()
        if marker.is_file():
            with open(marker, "rb") as handle:
                return handle.read(8) == b"gitdir: "
    except OSError:
        pass
    return False


def _is_candidate(directory: Path) -> bool:
    if _is_git_marker(directory / ".git"):
        return True
    return any((directory / name).is_file() for name in MARKER_FILES)


def enumerate_candidates(root: Path) -> list:
    """Candidate project directories: the root, then down to depth 2."""
    found: list = []
    visited = 0
    frontier = [(root, 0)]
    while frontier:
        directory, depth = frontier.pop(0)
        visited += 1
        if visited > MAX_DIRS:
            break
        if _is_candidate(directory):
            found.append(directory)
        if depth >= MAX_DEPTH:
            continue
        try:
            children = sorted(directory.iterdir())
        except OSError:
            continue
        for child in children:
            if child.is_symlink() or not child.is_dir():
                continue
            if child.name in SKIP_DIRS or child.name.startswith("."):
                continue
            frontier.append((child, depth + 1))
    return found


def _read_text(path: Path, limit: int = MAX_FILE_BYTES) -> str:
    try:
        with open(path, "rb") as handle:
            raw = handle.read(limit)
    except OSError:
        return ""
    return raw.decode("utf-8", "replace")


def _manifest_name(directory: Path) -> str:
    package = directory / "package.json"
    if package.is_file():
        try:
            data = json.loads(_read_text(package))
            if not isinstance(data, dict):
                data = {}
            name = str(data.get("name") or "").strip()
            if name:
                return name
        except ValueError:
            pass
    pyproject = directory / "pyproject.toml"
    if pyproject.is_file():
        match = re.search(r"(?m)^\s*name\s*=\s*\"([^\"]+)\"",
                          _read_text(pyproject))
        if match:
            return match.group(1)
    cargo = directory / "Cargo.toml"
    if cargo.is_file():
        match = re.search(r"(?m)^\s*name\s*=\s*\"([^\"]+)\"",
                          _read_text(cargo))
        if match:
            return match.group(1)
    return directory.name


def _manifest_description(directory: Path) -> str:
    package = directory / "package.json"
    if package.is_file():
        try:
            data = json.loads(_read_text(package))
            if not isinstance(data, dict):
                data = {}
            text = str(data.get("description") or "").strip()
            if text:
                return text[:160]
        except ValueError:
            pass
    pyproject = directory / "pyproject.toml"
    if pyproject.is_file():
        match = re.search(r"(?m)^\s*description\s*=\s*\"([^\"]+)\"",
                          _read_text(pyproject))
        if match:
            return match.group(1)[:160]
    for readme_name in ("README.md", "README", "readme.md"):
        readme = directory / readme_name
        if not readme.is_file():
            continue
        for line in _read_text(readme).splitlines():
            text = line.strip()
            if not text or text.startswith(("#", "<", "!", "[", "```", ">")):
                continue
            return text[:160]
    return ""


def describe_project(directory: Path) -> dict:
    stack = [STACK_BY_MARKER[name] for name in MARKER_FILES
             if (directory / name).is_file()]
    if _is_git_marker(directory / ".git") and "git" not in stack:
        stack.append("git")
    return {
        "name": _manifest_name(directory),
        "path": os.path.realpath(str(directory)),
        "stack": stack,
        "description": _manifest_description(directory),
    }


def _evidence_files(directory: Path) -> list:
    files = []
    try:
        entries = sorted(directory.iterdir())
    except OSError:
        return files
    for entry in entries:
        if entry.is_symlink() or not entry.is_file():
            continue
        if entry.name in SCAN_NAMES or entry.suffix in SCAN_SUFFIXES:
            try:
                if entry.stat().st_size <= MAX_FILE_BYTES:
                    files.append(entry)
            except OSError:
                continue
        if len(files) >= MAX_FILES_PER_PROJECT:
            break
    return files


def _gitmodules_targets(text: str, base: Path) -> list:
    """Paths a .gitmodules file points at, resolved against `base`."""
    targets = []
    for match in re.finditer(r"(?m)^\s*path\s*=\s*(\S+)\s*$", text):
        targets.append(os.path.realpath(str(base / match.group(1))))
    return targets


def candidate_edges(projects: list) -> list:
    """Evidence-backed candidate edges between the scanned projects.

    `projects` is a list of describe_project() dicts. An edge A -> B means
    "A depends on B"; each carries at least one evidence string.
    """
    by_path = {p["path"]: p for p in projects}
    edges: dict = {}

    def record(source: dict, target: dict, evidence: str) -> None:
        key = (source["path"], target["path"])
        if key[0] == key[1]:
            return
        slot = edges.setdefault(key, {
            "from_path": source["path"], "to_path": target["path"],
            "from_name": source["name"], "to_name": target["name"],
            "evidence": [],
        })
        if evidence not in slot["evidence"] and len(slot["evidence"]) < 3:
            slot["evidence"].append(evidence)

    for project in projects:
        base = Path(project["path"])
        siblings = [p for p in projects if p["path"] != project["path"]]
        if not siblings:
            continue
        for file_path in _evidence_files(base):
            text = _read_text(file_path)
            if not text:
                continue
            shown = file_path.name
            if file_path.name == ".gitmodules":
                for target_path in _gitmodules_targets(text, base):
                    target = by_path.get(target_path)
                    if target is not None:
                        record(project, target,
                               f".gitmodules: submodule at {target_path}")
            for sibling in siblings:
                sibling_dir = Path(sibling["path"])
                relative = os.path.relpath(
                    sibling["path"], project["path"]).replace(os.sep, "/")
                # A relative reference only counts when it actually names
                # the sibling ("../b", "extensions/b") -- a bare ".." would
                # match every file ever written.
                if sibling_dir.name in relative.split("/") \
                        and re.search(r"(?<![\w./-])" + re.escape(relative)
                                      + r"""(?=/|["'\s,;\]}]|$)""", text):
                    record(project, sibling,
                           f"{shown}: references {relative}")
                    continue
                # A path segment naming the sibling, e.g. an absolute path
                # or a URL in a manifest, config or compose file.
                segment = re.compile(
                    r"(?:/|\.\./)" + re.escape(sibling_dir.name) +
                    r"(?=/|[\"'\s,;\]]|$)")
                match = segment.search(text)
                if match:
                    record(project, sibling,
                           f"{shown}: references {match.group(0)}")
    return sorted(edges.values(),
                  key=lambda e: (e["from_name"].lower(),
                                 e["to_name"].lower()))


def run_scan(root: Path, known_paths: Optional[dict] = None) -> dict:
    """Scan `root` and return the draft dict (not yet saved).

    `known_paths` maps real paths of already-registered projects to their
    registry ids, so the draft can mark what is already known.
    """
    root = Path(os.path.realpath(str(root)))
    known = known_paths or {}
    projects = []
    for directory in enumerate_candidates(root):
        info = describe_project(directory)
        info["registered"] = info["path"] in known
        info["id"] = known.get(info["path"], "")
        projects.append(info)
    projects.sort(key=lambda p: p["name"].lower())
    return {
        "version": 1,
        "root": str(root),
        "projects": projects,
        "edges": candidate_edges(projects),
    }
