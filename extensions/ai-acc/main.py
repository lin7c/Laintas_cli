"""Extension: ai-acc

AI-acc (Additional Code Comments) generates external AI annotations for
a codebase and renders them as a browsable static site. Annotations
never enter the source files: they live in a sidecar store
(annotations.json + cache under <repo>/ai-acc-site) anchored by file
path + symbol + normalized content hash, so unchanged blocks reuse
their annotation across commits and only changed blocks are
re-generated.

    /acc                        status of the last run for this repo
    /acc run [path] [options]   annotate a repo (default: current repo)
    /acc show [path]            open the generated reader site
    /acc help                   show usage

Run options:
    --lang <code>        annotation language (default zh)
    --backend <name>     host (default: this session's model),
                         docstring (offline, no AI), or any engine
                         backend (openai, anthropic, deepseek, ...)
    --model <id>         model for API backends (the host backend
                         always uses the session's current model)
    --max-blocks <n>     blocks to generate this run (default 50)
    --out <dir>          output directory (default <repo>/ai-acc-site)
    --dry-run            plan only, no model calls

Inside the CLI the default backend is the host itself: ctx.backend
runs each prompt on the session's current model, so there is no
recursive laintas-cli subprocess and no second sign-in. The standalone
tool's laintas-cli backend is therefore rejected here -- it would do
exactly that recursion. The generation engine is vendored as
engine.py, byte-identical with the standalone ai_acc.py (the vendored
copy is checked by tests/test_ai_acc_extension.py whenever a
standalone checkout is available).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import webbrowser
from pathlib import Path

from . import engine as _engine

_ctx = None

_SUBCOMMANDS = [
    ("run", "Annotate a repo (options: --lang, --backend, --model, --max-blocks, --out, --dry-run)"),
    ("status", "Status of the last run for a repo"),
    ("show", "Open the generated reader site"),
    ("help", "Show usage"),
]

_ARG_RULES = (
    ("", 1, "/acc [run|status|show|help]"),
    ("run", 64, "/acc run [path] [--lang <code>] [--backend <name>] [--model <id>] [--max-blocks <n>] [--out <dir>] [--dry-run]"),
    ("status", 2, "/acc status [path]"),
    ("show", 2, "/acc show [path]"),
    ("help", 1, "/acc help"),
)

_DEFAULT_MAX_BLOCKS = 50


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


def _resolve(path: str) -> str:
    text = os.path.expanduser(str(path or "").strip())
    if not text:
        return _cwd()
    if not os.path.isabs(text):
        text = os.path.join(_cwd(), text)
    return os.path.realpath(text)


def _host_annotate(prompt: str) -> str:
    """One annotation prompt on the session's own model."""
    backend = getattr(_ctx, "backend", None)
    if backend is None:
        raise RuntimeError("the host backend is not configured in this session")
    result = backend.chat(prompt)
    if not isinstance(result, dict):
        raise RuntimeError("the host backend returned an unexpected result")
    if result.get("error"):
        raise RuntimeError(str(result.get("reply") or "the host backend reported an error"))
    return str(result.get("reply") or "")


# -- run -------------------------------------------------------------------

def _parse_run_args(argv: list) -> tuple:
    """Split run arguments into (path, options dict). Raises ValueError."""
    path = ""
    options = {"lang": "zh", "backend": "host", "model": None,
               "max_blocks": _DEFAULT_MAX_BLOCKS, "out": None,
               "dry_run": False}
    i = 0
    while i < len(argv):
        token = argv[i]
        if token == "--dry-run":
            options["dry_run"] = True
            i += 1
            continue
        if token.startswith("--"):
            name, eq, value = token[2:].partition("=")
            key = {"lang": "lang", "backend": "backend", "model": "model",
                   "max-blocks": "max_blocks", "out": "out"}.get(name)
            if key is None:
                raise ValueError(f"unknown option --{name}")
            if not eq:
                i += 1
                if i >= len(argv):
                    raise ValueError(f"--{name} needs a value")
                value = argv[i]
            options[key] = value
            i += 1
            continue
        if path:
            raise ValueError("only one repo path may be given")
        path = token
        i += 1
    try:
        options["max_blocks"] = int(options["max_blocks"])
    except (TypeError, ValueError):
        raise ValueError("--max-blocks needs a whole number")
    if options["max_blocks"] < 1:
        raise ValueError("--max-blocks must be at least 1")
    return path, options


def _cmd_run(argv: list) -> None:
    try:
        path, options = _parse_run_args(argv)
    except ValueError as exc:
        _say(f"[yellow]{_escape(exc)}[/yellow]")
        _say("Usage: /acc run [path] [--lang <code>] [--backend <name>] "
             "[--model <id>] [--max-blocks <n>] [--out <dir>] [--dry-run]")
        return
    if options["backend"] == "laintas-cli":
        _say("[yellow]The laintas-cli backend is not used inside the CLI: "
             "you are already in it.[/yellow] The default host backend runs "
             "on this session's current model, with no subprocess and no "
             "second sign-in.")
        return
    repo = _resolve(path)
    if not Path(repo).is_dir():
        _say(f"[yellow]{_escape(repo)} is not a directory.[/yellow]")
        return
    engine_args = [repo, "--backend", options["backend"],
                   "--lang", str(options["lang"]),
                   "--concurrency", "1",
                   "--max-blocks", str(options["max_blocks"])]
    if options["model"]:
        engine_args += ["--model", str(options["model"])]
    if options["out"]:
        engine_args += ["--out", _resolve(str(options["out"]))]
    if options["dry_run"]:
        engine_args += ["--dry-run"]
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            _engine.main(engine_args)
    except SystemExit as exc:
        for line in buffer.getvalue().splitlines():
            _say(_escape(line))
        _say(f"[red]AI-acc stopped: {_escape(exc)}[/red]")
        return
    except Exception as exc:
        for line in buffer.getvalue().splitlines():
            _say(_escape(line))
        _say(f"[red]AI-acc failed: {_escape(type(exc).__name__)}: "
             f"{_escape(exc)}[/red]")
        return
    for line in buffer.getvalue().splitlines():
        _say(_escape(line))


# -- status / show -----------------------------------------------------------

def _site_dir(argv: list) -> Path:
    repo = _resolve(argv[0]) if argv else _cwd()
    return Path(repo) / "ai-acc-site"


def _cmd_status(argv: list) -> None:
    site = _site_dir(argv)
    history_path = site / "history.json"
    if not history_path.is_file():
        _say("[dim]No AI-acc run yet for this repo.[/dim] "
             "Generate one with /acc run.")
        return
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
        runs = history.get("runs") or []
        last = runs[-1]
    except Exception:
        _say("[yellow]The AI-acc history file could not be read.[/yellow]")
        return
    _say(f"[bold]AI-acc[/bold]  [dim]{_escape(site.parent)}[/dim]")
    _say(f"  [dim]runs[/dim]  {len(runs)}")
    _say(f"  [dim]last[/dim]  {_escape(last.get('time', ''))}  "
         f"[dim]commit[/dim] {_escape(last.get('commit', ''))}  "
         f"{last.get('annotated', 0)}/{last.get('blocks', 0)} blocks annotated")
    _say(f"  [dim]site[/dim]  {_escape(site / 'index.html')}")


def _cmd_show(argv: list) -> None:
    index = _site_dir(argv) / "index.html"
    if not index.is_file():
        _say("[dim]No reader site yet for this repo.[/dim] "
             "Generate one with /acc run.")
        return
    _say(f"AI-acc reader: {index.as_uri()}")
    try:
        webbrowser.open(index.as_uri())
    except Exception:
        pass


def _cmd_help() -> None:
    for line in (
            "/acc                       status of the last run for this repo",
            "/acc run [path]            annotate a repo with this session's model",
            "    --lang <code>          annotation language (default zh)",
            "    --backend <name>       host (default), docstring (offline), or an API backend",
            "    --model <id>           model for API backends; host uses the session model",
            "    --max-blocks <n>       blocks to generate this run (default 50)",
            "    --out <dir>            output directory (default <repo>/ai-acc-site)",
            "    --dry-run              plan only, no model calls",
            "/acc status [path]         status of the last run for a repo",
            "/acc show [path]           open the generated reader site"):
        _say(line)


def handle(parts: list, raw_line: str = "") -> None:
    """`/acc ...` -- the host passes the split parts and the raw line."""
    argv = [str(p) for p in (parts or [])[1:]]
    verb = argv[0].lower() if argv else "status"
    rest = argv[1:]
    if verb == "run":
        _cmd_run(rest)
    elif verb == "status":
        _cmd_status(rest)
    elif verb in ("show", "open"):
        _cmd_show(rest)
    else:
        _cmd_help()


def setup(ctx) -> None:
    global _ctx
    _ctx = ctx
    _engine.set_host_annotator(_host_annotate)
    ctx.register_command(
        "acc", handle,
        description="AI-acc: external AI annotations for a codebase",
        subcommands=_SUBCOMMANDS,
        arg_rules=_ARG_RULES)


def teardown() -> None:
    global _ctx
    _engine.set_host_annotator(None)
    _ctx = None
