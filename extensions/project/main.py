"""Extension: project

Project is the person's own map of their projects: a registry of what
exists, what state it is in, what its next step is, and a dependency
graph between projects -- A depends on B, drawn and edited as a graph.

    /project                    list projects
    /project add <name> [path]  register a project
    /project show <name>        one project, its dependencies, its AI-PoW proof
    /project set <name> goal|next|status <text>
    /project remove <name>      remove a project and its edges
    /project link <a> <b> [note]    a depends on b
    /project unlink <a> <b>
    /project scan [path]        draft projects and dependencies from a directory
    /project scan apply         accept the whole scan draft
    /project graph              open the dependency graph page

Nothing is offered to the model: no tools, no events, no injected
context. The map describes a person's own work for the person to look
at, the same stance ai-pow takes. Storage is scoped to the active account
(see store.py); a scan only ever produces a draft (see scan.py).
"""
from __future__ import annotations

import os
import sys
import webbrowser
from pathlib import Path
from typing import Optional

from . import graph as _graph
from . import scan as _scan
from . import store as _store

_ctx = None

_SUBCOMMANDS = [
    ("list", "List projects"),
    ("add", "Register a project"),
    ("show", "One project, its dependencies and AI-PoW proof"),
    ("set", "Set a project's goal, next step or status"),
    ("remove", "Remove a project and its edges"),
    ("link", "Record that one project depends on another"),
    ("unlink", "Remove a dependency"),
    ("scan", "Draft projects and dependencies from a directory (scan apply: accept the draft)"),
    ("graph", "Open the dependency graph page"),
    ("help", "Show usage"),
]

_ARG_RULES = (
    ("", 1, "/project [list|add|show|set|remove|link|unlink|scan|graph|help]"),
    ("list", 1, "/project list"),
    ("add", 3, "/project add <name> [path]"),
    ("show", 2, "/project show <name>"),
    ("set", 64, "/project set <name> goal|next|status <text...>"),
    ("remove", 2, "/project remove <name>"),
    ("link", 64, "/project link <a> <b> [note...]"),
    ("unlink", 3, "/project unlink <a> <b>"),
    ("scan", 2, "/project scan [path|apply]"),
    ("graph", 1, "/project graph"),
    ("help", 1, "/project help"),
)

_STATUS_DOTS = {"active": "green", "paused": "yellow", "done": "dim",
                "archived": "dim"}


def _escape(value) -> str:
    try:
        from rich.markup import escape
        return escape(str(value))
    except Exception:
        return str(value).replace("[", "\\[")


def _say(text: str = "") -> None:
    console = getattr(_ctx, "console", None)
    if console is not None:
        console.print(text)
    else:
        print(text)


def _cwd() -> str:
    try:
        return os.path.realpath(os.getcwd())
    except OSError:
        return os.path.realpath(getattr(_ctx, "cwd", None) or os.sep)


def _absolute(value: str, base: str) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = os.path.expanduser(text)
    if not os.path.isabs(text):
        text = os.path.join(base or os.sep, text)
    return os.path.realpath(text)


def _resolve(path: str) -> str:
    return _absolute(path, _cwd())


def _is_git_marker(marker: str) -> bool:
    """A `.git` Git itself would accept -- not an empty stray directory."""
    try:
        if os.path.isdir(marker):
            return os.path.isfile(os.path.join(marker, "HEAD"))
        if os.path.isfile(marker):
            with open(marker, "rb") as handle:
                return handle.read(8) == b"gitdir: "
    except OSError:
        pass
    return False


def find_repo_root(path: str) -> Optional[str]:
    """The innermost Git work tree containing `path`, or None."""
    if not path:
        return None
    current = path
    while current and not os.path.lexists(current):
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent
    if not os.path.isdir(current):
        current = os.path.dirname(current)
    while True:
        if _is_git_marker(os.path.join(current, ".git")):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _confirm(question: str) -> bool:
    """The blocking approval pattern: ask on a terminal, never off one."""
    if not sys.stdin.isatty():
        return True
    try:
        answer = input(f"{question} [y/N] ")
    except (EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in ("y", "yes")


def _load() -> dict:
    return _store.load_registry()


def _counts(registry: dict, project_id: str) -> str:
    down = len(_store.dependencies(registry, project_id))
    up = len(_store.dependents(registry, project_id))
    return f"depends on {down} · {up} depend on it"


# ── commands ──────────────────────────────────────────────────────────────

def _cmd_list() -> None:
    registry = _load()
    visible = [p for p in registry["projects"] if p["status"] != "archived"]
    archived = len(registry["projects"]) - len(visible)
    if not visible:
        _say("[dim]No projects yet.[/dim] Add one with /project add <name> "
             "[path], or draft a map with /project scan.")
    else:
        _say(f"[bold]Projects[/bold] ({len(visible)})")
        for project in sorted(visible, key=lambda p: p["name"].lower()):
            dot = _STATUS_DOTS.get(project["status"], "dim")
            line = (f"  [{dot}]●[/{dot}] [bold]{_escape(project['name'])}"
                    f"[/bold]  [dim]{project['status']}[/dim]")
            if project["next"]:
                line += f"  {_escape(project['next'])}"
            line += f"  [dim]{_counts(registry, project['id'])}[/dim]"
            _say(line)
    if archived:
        _say(f"[dim]{archived} archived -- /project show <name> still "
             f"finds them.[/dim]")


def _cmd_add(argv: list) -> None:
    if not argv:
        _say("Usage: /project add <name> [path]")
        return
    name = argv[0]
    start = _resolve(argv[1]) if len(argv) > 1 else _cwd()
    path = find_repo_root(start) or start
    registry = _load()
    try:
        project = _store.add_project(registry, name, path)
    except ValueError as exc:
        _say(f"[yellow]{_escape(exc)}[/yellow]")
        return
    _store.save_registry(registry)
    _say(f"[green]registered[/green] [bold]{_escape(project['name'])}"
         f"[/bold]  [dim]{_escape(path)}[/dim]")


def _cmd_show(argv: list) -> None:
    if not argv:
        _say("Usage: /project show <name>")
        return
    registry = _load()
    project = _store.find_project(registry, argv[0])
    if project is None:
        _say(f"[yellow]no project named {_escape(argv[0])!r}[/yellow]")
        return
    _say(f"[bold]{_escape(project['name'])}[/bold]  "
         f"[dim]{project['status']}[/dim]")
    for path in project["paths"]:
        _say(f"  [dim]path[/dim]  {_escape(path)}")
    if project["goal"]:
        _say(f"  [dim]goal[/dim]  {_escape(project['goal'])}")
    if project["next"]:
        _say(f"  [dim]next[/dim]  {_escape(project['next'])}")
    down = _store.dependencies(registry, project["id"])
    up = _store.dependents(registry, project["id"])
    _say("  [dim]depends on[/dim]  " + (
        ", ".join(_escape(p["name"]) for p in down) or "nothing"))
    _say("  [dim]depended on by[/dim]  " + (
        ", ".join(_escape(p["name"]) for p in up) or "nothing"))
    evidence = _store.pow_evidence(project)
    if evidence:
        line = (f"  [dim]AI-PoW[/dim]  latest proof {evidence['score']}"
                + (f" ({evidence['grade']})" if evidence["grade"] else "")
                + (f" for {evidence['commit']}" if evidence["commit"]
                   else ""))
        _say(line)


def _cmd_set(argv: list) -> None:
    if len(argv) < 2:
        _say("Usage: /project set <name> goal|next|status <text...>")
        return
    name, field = argv[0], argv[1].lower()
    value = " ".join(argv[2:])
    registry = _load()
    try:
        project = _store.set_field(registry, name, field, value)
    except ValueError as exc:
        _say(f"[yellow]{_escape(exc)}[/yellow]")
        return
    _store.save_registry(registry)
    _say(f"[green]updated[/green] [bold]{_escape(project['name'])}[/bold] "
         f"[dim]{field}[/dim]: {_escape(project[field])}")


def _cmd_remove(argv: list) -> None:
    if not argv:
        _say("Usage: /project remove <name>")
        return
    registry = _load()
    project = _store.find_project(registry, argv[0])
    if project is None:
        _say(f"[yellow]no project named {_escape(argv[0])!r}[/yellow]")
        return
    count = sum(1 for e in registry["edges"]
                if project["id"] in (e["from"], e["to"]))
    if not _confirm(f"Remove {project['name']} and its {count} "
                    f"dependencies?"):
        _say("[dim]cancelled[/dim]")
        return
    _store.remove_project(registry, project["id"])
    _store.save_registry(registry)
    _say(f"[green]removed[/green] [bold]{_escape(project['name'])}[/bold]"
         f"  [dim]{count} dependencies went with it[/dim]")


def _cmd_link(argv: list, unlink: bool = False) -> None:
    verb = "unlink" if unlink else "link"
    if len(argv) < 2:
        _say(f"Usage: /project {verb} <a> <b>" + ("" if unlink else " [note...]"))
        return
    registry = _load()
    try:
        if unlink:
            changed = _store.remove_edge(registry, argv[0], argv[1])
            if not changed:
                _say("[yellow]no such dependency[/yellow]")
                return
            edge = None
        else:
            edge, created = _store.add_edge(
                registry, argv[0], argv[1], " ".join(argv[2:]))
            if not created:
                _say("[dim]that dependency already exists[/dim]")
                return
    except ValueError as exc:
        _say(f"[yellow]{_escape(exc)}[/yellow]")
        return
    _store.save_registry(registry)
    source = _store.find_project(registry, argv[0])
    target = _store.find_project(registry, argv[1])
    if unlink:
        _say(f"[green]removed[/green] {_escape(source['name'])} depends on "
             f"{_escape(target['name'])}")
    else:
        line = (f"[green]linked[/green] {_escape(source['name'])} depends on "
                f"{_escape(target['name'])}")
        if edge and edge.get("cyclic"):
            line += ("  [yellow]this closes a cycle -- the edge is "
                     "flagged cyclic[/yellow]")
        _say(line)


def _cmd_scan(argv: list) -> None:
    if argv and argv[0].lower() == "apply":
        if _store.load_draft() is None:
            _say("[dim]No scan draft to apply.[/dim] Run /project scan first.")
            return
        result = _store.apply_draft()
        _say(f"[green]draft applied[/green]: {result['projects_added']} "
             f"projects added, {result['edges_added']} dependencies added"
             + (f", {result['edges_skipped']} skipped"
                if result["edges_skipped"] else ""))
        return
    root = _resolve(argv[0]) if argv else _cwd()
    if not Path(root).is_dir():
        _say(f"[yellow]{_escape(root)} is not a directory.[/yellow]")
        return
    registry = _load()
    known = {}
    for project in registry["projects"]:
        for path in project["paths"]:
            known[os.path.realpath(path)] = project["id"]
    draft = _scan.run_scan(Path(root), known)
    _store.preview_draft_names(registry, draft)
    _store.save_draft(draft)
    projects = draft["projects"]
    edges = draft["edges"]
    registered = sum(1 for p in projects if p["registered"])
    _say(f"[bold]Scanned[/bold] {_escape(draft['root'])}: "
         f"{len(projects)} projects ({registered} already registered), "
         f"{len(edges)} candidate dependencies.")
    for project in projects:
        mark = "[dim]registered[/dim]" if project["registered"] else "[green]new[/green]"
        line = f"  {mark}  [bold]{_escape(project['name'])}[/bold]  " \
               f"[dim]{_escape(project['path'])}[/dim]"
        if project["description"]:
            line += f"  [dim]{_escape(project['description'])}[/dim]"
        _say(line)
    for edge in edges:
        _say(f"  {_escape(edge['from_name'])} depends on "
             f"{_escape(edge['to_name'])}")
        for evidence in edge["evidence"]:
            _say(f"      [dim]{_escape(evidence)}[/dim]")
    _say("[dim]This is a draft -- nothing was registered. Review it in "
         "/project graph, or accept it all with /project scan apply.[/dim]")


def _cmd_graph() -> None:
    try:
        url = _graph.ensure_server()
    except Exception as exc:
        _say(f"[red]could not start the graph server: {_escape(exc)}[/red]")
        return
    _say(f"Project graph: {url}")
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _cmd_help() -> None:
    for line in (
            "/project                       list projects",
            "/project add <name> [path]     register a project",
            "/project show <name>           details, dependencies, AI-PoW proof",
            "/project set <name> goal|next|status <text>",
            "/project remove <name>         remove a project and its edges",
            "/project link <a> <b> [note]   a depends on b",
            "/project unlink <a> <b>        remove a dependency",
            "/project scan [path]           draft a map from a directory",
            "/project scan apply            accept the whole scan draft",
            "/project graph                 open the dependency graph page"):
        _say(line)


def handle(parts: list, raw_line: str = "") -> None:
    """`/project ...` -- the host passes the split parts and the raw line."""
    argv = [str(p) for p in (parts or [])[1:]]
    verb = argv[0].lower() if argv else "list"
    rest = argv[1:]
    if verb == "list":
        _cmd_list()
    elif verb == "add":
        _cmd_add(rest)
    elif verb == "show":
        _cmd_show(rest)
    elif verb == "set":
        _cmd_set(rest)
    elif verb == "remove":
        _cmd_remove(rest)
    elif verb == "link":
        _cmd_link(rest)
    elif verb == "unlink":
        _cmd_link(rest, unlink=True)
    elif verb == "scan":
        _cmd_scan(rest)
    elif verb == "graph":
        _cmd_graph()
    else:
        _cmd_help()


def setup(ctx) -> None:
    global _ctx
    _store.bind_storage(getattr(ctx, "data_dir", None))
    _ctx = ctx
    ctx.register_command(
        "project", handle,
        description="Project: project registry and dependency graph",
        subcommands=_SUBCOMMANDS,
        arg_rules=_ARG_RULES)


def teardown() -> None:
    global _ctx
    try:
        _graph.stop_server()
    except Exception:
        pass
    _ctx = None
    _store.bind_storage(None)
