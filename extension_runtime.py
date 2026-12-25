"""Runtime for loaded extensions (Evolution Lab and installed extensions).

Extensions are intentionally expressive local Python. They register commands,
tools and shell interceptors through a small stable context.

**The context is a convenience, not a boundary.** It hands over a console and a
narrowed inference gateway rather than the raw Laintas session, which keeps the
*common* path honest — but an extension executes in this process, with this
user's permissions, and can read `~/.laintas/session.json` for itself.

So the trust in a loaded extension comes from where it came from — code the user
wrote or explicitly approved during installation — and never from the shape of
this API. Read `load()` with that in mind before widening what may be loaded.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import paths
from tools import Tool, get_registry


_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
#: An extension may claim its own tool namespace instead of the default
#: `extension.<owner>.` — kept short and lower-case because these names end up
#: in front of the model on every request.
_SAFE_TOOL_PREFIX = re.compile(r"^[a-z][a-z0-9_]{0,15}\.$")


#: Directories inside an extension that are NOT part of what its author
#: shipped: a dependency tree an installer fetched, credentials a pairing
#: flow wrote, caches, VCS metadata.
#:
#: They are excluded from the trust hash and from the publication archive
#: TOGETHER, and that pairing is the point -- an approval must cover exactly
#: the bytes that were distributed. Hashing `node_modules` would break the
#: approval on every `npm install`; packaging `.auth` would put one user's
#: live session credentials inside everybody else's download.
UNMANAGED_DIRECTORIES: frozenset = frozenset({
    "node_modules", ".auth", ".git", ".laintas", "__pycache__", ".venv", "venv",
})


def _is_unmanaged(relative: Path) -> bool:
    return any(part in UNMANAGED_DIRECTORIES for part in relative.parts)


def walk_managed_files(directory: Path):
    """Yield every file under *directory*, pruning UNMANAGED_DIRECTORIES.

    os.walk with the prune applied in place never descends into a
    node_modules/.auth/.git tree at all, where rglob("*") enumerated the
    whole tree first and let the caller filter afterwards.
    """
    for root, dirs, files in os.walk(directory, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in UNMANAGED_DIRECTORIES)
        for name in sorted(files):
            yield Path(root) / name


def related_trust_paths(directory: Path) -> tuple[Path, ...]:
    """Everything besides main.py that the trust hash must cover.

    Code, and also PROMPTS. An extension contributes skills through
    `ctx.register_skills`, and a SKILL.md is injected into the model's context
    as instructions -- the half of a package that a sandbox bounds nothing
    about. Hashing only `.py` would let the prose an extension tells the model
    change without the approval that installed it becoming invalid.

    And not only Python, either. An extension may ship its logic in a sidecar
    that `main.py` merely launches -- a Node bridge, a shell script, a binary
    manifest. Restricting the hash to `.py` and `skills/` left every one of
    those files free to change under an approval that still read as valid, so
    the rule is now the inverse: hash everything the author shipped, and skip
    only `UNMANAGED_DIRECTORIES`.
    """
    seen: dict[str, Path] = {}
    for root, dirs, files in os.walk(directory, followlinks=False):
        root_path = Path(root)
        kept_dirs = []
        for d in sorted(dirs):
            if d in UNMANAGED_DIRECTORIES:
                continue
            dpath = root_path / d
            if dpath.is_symlink():
                raise ValueError(f"refusing symbolic link inside extension: {dpath}")
            kept_dirs.append(d)
        dirs[:] = kept_dirs
        for name in sorted(files):
            path = root_path / name
            if path.is_symlink():
                raise ValueError(f"refusing symbolic link inside extension: {path}")
            if not path.is_file():
                continue
            if path.name == "main.py" and path.parent == directory:
                continue
            relative = path.relative_to(directory)
            if _is_unmanaged(relative) or path.suffix in {".pyc", ".pyo"}:
                continue
            seen[str(path)] = path
    return tuple(seen[key] for key in sorted(seen))


def _positional_arity(func: Callable) -> Optional[int]:
    """Return the number of positional parameters, or None if it can't be determined."""
    try:
        sig = inspect.signature(func)
        count = 0
        for param in sig.parameters.values():
            if param.kind in (param.POSITIONAL_ONLY, param.POSITIONAL_OR_KEYWORD):
                count += 1
            elif param.kind == param.VAR_POSITIONAL:
                return None
        return count
    except (ValueError, TypeError):
        return None


#: Official extensions that ship inside the CLI and are installed by default
#: (extension_manager.seed_bundled). Still extensions: listed, removable and
#: disclosed like any other; removing one is remembered.
BUNDLED_EXTENSIONS: tuple = ("issues", "project", "ai-acc")
BUNDLED_ROOT = Path(__file__).resolve().parent / "extensions"


def bundled_copy_intact(name: str, directory: Path) -> bool:
    """Is `directory` the CLI's own bundled `name`, byte for byte? Its
    manifest may differ only in the `install` stamp seeding added. The
    `bundled` provenance is trusted on that basis alone, so a copy anyone
    edited afterwards goes back through the ordinary trust gate."""
    source = BUNDLED_ROOT / name
    if name not in BUNDLED_EXTENSIONS or not (source / "extension.json").is_file():
        return False

    def files(root: Path) -> dict:
        return {str(p.relative_to(root)): p for p in walk_managed_files(root)
                if p.is_file() and "__pycache__" not in p.parts}

    want, have = files(source), files(directory)
    if set(want) != set(have):
        return False
    for rel, path in want.items():
        if rel == "extension.json":
            try:
                mine = json.loads(have[rel].read_text(encoding="utf-8"))
                theirs = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return False
            mine.pop("install", None)
            if mine != theirs:
                return False
        elif have[rel].read_bytes() != path.read_bytes():
            return False
    return True


def _extension_roots() -> list[Path]:
    """Where `load` looks for an extension, most specific first.

    A project-local extension shadows a machine-wide one of the same name, the
    same precedence `skills.py` gives user skills over bundled ones.
    """
    return [paths.extensions_dir(), paths.global_extensions_dir()]


def _lab_owned(manifest_path: Path) -> bool:
    """True when the Evolution Lab stamped this install as its own.

    Lab-owned extensions load through their profile (`load_active_extensions`)
    so a version pinned there is not silently replaced by whatever is on disk,
    and `/evolve disable` keeps meaning "off" across sessions.
    """
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    install = manifest.get("install") if isinstance(manifest, dict) else None
    return (isinstance(install, dict)
            and install.get("trustedBy") == "evolution-lab")


#: Host lifecycle events an extension may observe with `ctx.on`, and what each
#: payload carries. This is a published contract: add fields freely, never
#: rename or remove one. Handlers run synchronously on the thread that raised
#: the event -- `tool.call` arrives BEFORE the tool runs -- so they must be
#: cheap, and must treat the payload (including nested values such as a tool's
#: `arguments`) as read-only.
#:
#: turn.start       one run_agent_loop invocation begins: session_id, run_id,
#:                  agent_id, cwd, depth, foreground, human_text (None unless
#:                  this is a fresh message a person typed)
#: turn.end         that invocation returned or raised: depth
#: assistant.reply  model text: text, final, visible (shown to a person),
#:                  session_id, run_id, agent_id
#: tool.call        name, call_id, arguments, cwd, source, session_id, run_id,
#:                  agent_id
#: tool.result      name, call_id, ok, session_id, run_id
#: tool.batch_end   one round of tool calls finished: session_id, run_id
#: model.usage      the usage_tracker record (model, in, out, cachedIn,
#:                  costCents, official, backend, estimated, ...; from v2
#:                  also kind, purpose, reasoning, cacheWrite, credits,
#:                  funding, txId, session_id, run_id, agent_id). costCents
#:                  is null when another party was billed (organization)
#:                  and 0 when a membership paid in credits instead.
#: agent.spawn      agent_id, parent_agent_id
#: skill.used       name, basis
#: An observer that takes longer than this delays the host thread that raised
#: the event (often the model call itself); it is counted, not stopped.
OBSERVER_SLOW_MS = 50.0

OBSERVABLE_EVENTS: frozenset = frozenset({
    "turn.start", "turn.end", "assistant.reply", "tool.call", "tool.result",
    "tool.batch_end", "model.usage", "agent.spawn", "skill.used",
})


class _Registrar:
    def __init__(self, callback: Callable):
        self._callback = callback

    def register(self, *args, **kwargs):
        return self._callback(*args, **kwargs)


class TaskRunner:
    """Run a full agent loop on an extension's behalf -- tools and all.

    `BackendGateway` generates text and nothing else, which is the right shape
    for an extension that wants a sentence written. It is the wrong shape for
    one that is a REMOTE CONTROL: a message arriving from a phone asking to
    check a disk, fix a file, run a deploy. Those need the agent, not the
    model, and an extension with only `chat` can look like it works while
    quietly being unable to do anything at all.

    Approval posture is deliberately NOT a parameter. It comes from the active
    mode, exactly as `--execute` takes it, so "may this run a command" stays one
    decision the user makes in one place rather than something each extension
    invents. A channel extension decides who may ask; the mode decides what
    asking is allowed to do.
    """

    def __init__(self, callback: Optional[Callable[..., dict]] = None):
        self._callback = callback

    def run(self, text: str, *, conversation: str = "",
            on_progress: Optional[Callable[[str], None]] = None) -> dict:
        """Execute `text` as a task. Returns {ok, reply, error}.

        `conversation` names a durable thread, so repeated calls from the same
        chat continue rather than restarting cold. `on_progress` is called with
        human-readable milestones for channels that can show them.
        """
        if self._callback is None:
            return {"ok": False, "reply": "",
                    "error": "task execution is not available in this session"}
        return self._callback(text=str(text), conversation=str(conversation),
                              on_progress=on_progress)


class BackendGateway:
    """Narrow inference facade; raw authentication never crosses this API."""

    def __init__(self, callback: Optional[Callable[..., dict]] = None):
        self._callback = callback

    def chat(self, message: str, system_prompt: str = "",
             **options: Any) -> dict:
        if self._callback is None:
            return {"error": True, "reply": "Backend gateway is not configured."}
        allowed = {
            key: value for key, value in options.items()
            if key in {"history", "messages", "lang", "tools_enabled"}
        }
        return self._callback(
            message=str(message), system_prompt=str(system_prompt), **allowed)


class LaintasAccount:
    """Laintas API calls made as the signed-in person, for an extension that
    declares the `account` capability. The credentials stay in the host: the
    extension names a path, the host attaches the session and makes the call.

    Only paths under /api/ on the active Laintas backend. A call that changes
    anything (POST) is shown to the person first, with the extension's own
    words for what it does, and runs only on their yes: an extension acting on
    an account can spend its balance.
    """

    METHODS = ("GET", "POST")

    def __init__(self, callback: Optional[Callable[..., dict]] = None, owner: str = "",
                 refusal: str = ""):
        self._callback, self._owner, self._refusal = callback, owner, refusal

    def request(self, method: str, path: str, body: Optional[dict] = None, *,
                purpose: str = "") -> dict:
        """{ok, status, data, error}. `purpose` is what the person is asked to
        approve for a POST, in a sentence ("Pick answer 2 as final: pays the
        $1.00 bounty to ds")."""
        if self._callback is None:
            return {"ok": False, "status": 0, "data": {},
                    "error": self._refusal or "Laintas account calls are not available in this session"}
        method = str(method or "").upper()
        path = str(path or "")
        if method not in self.METHODS:
            return {"ok": False, "status": 0, "data": {}, "error": f"method must be one of {', '.join(self.METHODS)}"}
        if not path.startswith("/api/") or ".." in path or "://" in path or "\\" in path:
            return {"ok": False, "status": 0, "data": {}, "error": "path must be a Laintas /api/ path"}
        if method != "GET" and not str(purpose or "").strip():
            return {"ok": False, "status": 0, "data": {}, "error": "a POST needs a purpose to show the person"}
        return self._callback(owner=self._owner, method=method, path=path,
                              body=body if isinstance(body, dict) else None,
                              purpose=str(purpose or "").strip())


@dataclass
class ExtensionContext:
    name: str
    console: Any
    backend: BackendGateway
    cwd: str
    _runtime: "ExtensionRuntime"
    #: Full agent execution. `backend` writes text; this one does the work.
    tasks: TaskRunner = field(default_factory=TaskRunner)
    #: Where this extension's own files live. `cwd` is the user's working
    #: directory and says nothing about the package.
    directory: Optional[Path] = None
    #: The person's Laintas account (the `account` capability). See LaintasAccount.
    laintas: LaintasAccount = field(default_factory=LaintasAccount)

    @property
    def data_dir(self) -> Path:
        """Private data for this extension under the active account."""
        home = paths.account_path("LAINTAS_HOME")
        directory = home / "extension-data" / self.name
        if not directory.resolve().is_relative_to(home.resolve()):
            raise ValueError("Extension data must stay inside the account directory")
        return directory

    def register_command(self, name: str, handler: Callable, *,
                         description: str = "",
                         subcommands: Optional[list[tuple[str, str]]] = None,
                         arg_rules: Optional[list] = None,
                         file_arguments: Optional[list] = None) -> None:
        """Register a slash command.

        ``arg_rules`` is an optional list of ``(subcommand, max_args, usage)``
        — ``""`` for the bare command — and buys the same argument checking a
        built-in gets: a typo in a trailing word is reported as a usage error
        instead of being silently ignored. Without it the command still works;
        its arguments are simply never validated, which is what every
        extension command had before.

        ``file_arguments`` is an optional list of ``(subcommand, suffixes)``
        — again ``""`` for the bare command — and turns on the CLI's own path
        completion at those positions. Suffixes only: the extension declares
        WHAT it takes, and the CLI keeps owning how paths are found and cached.
        """
        self._runtime.register_command(self.name, name, handler,
                                       description=description,
                                       subcommands=subcommands,
                                       arg_rules=arg_rules,
                                       file_arguments=file_arguments)

    def register_tool(self, tool, handler: Optional[Callable] = None,
                      spec: Optional[dict] = None) -> None:
        """Expose one extension capability to the MODEL, not just to the user.

        Two accepted forms:

        * ``register_tool(Tool(...))`` — full control, for an extension that
          already imports the CLI's tool module.
        * ``register_tool("name", fn, spec)`` — the plain form, where `fn` takes
          the schema's properties as keyword arguments and returns a str/dict.

        The second form exists because an extension lives outside this package
        and has no clean way to build a `Tool`. One shipped calling it that
        way, the call raised `TypeError`, its own `except Exception: pass`
        swallowed that, and its tools were silently absent from every request
        for the extension's whole life. An extension that registers no tool is
        invisible to the model no matter what its manifest declares -- slash
        commands are typed by the user and never reach the request.
        """
        if isinstance(tool, Tool):
            if handler is not None or spec is not None:
                raise TypeError("pass either a Tool or (name, handler, spec)")
            self._runtime.register_tool(self.name, tool)
            return
        if not callable(handler):
            raise TypeError("register_tool(name, handler, spec) needs a callable handler")
        spec = spec or {}
        try:
            _sig = inspect.signature(handler)
        except (ValueError, KeyError, TypeError):
            _sig = None       # builtin/C handler with no introspectable signature

        def _invoke(params: dict, _ctx, _fn=handler, _sig=_sig) -> dict:
            args = params or {}
            # Bind BEFORE calling. Wrapping the call in `except TypeError`
            # instead would label a TypeError raised inside the handler's own
            # body as "invalid parameters" — the same mislabelling that let a
            # registration failure look like a compatibility downgrade for as
            # long as the extension was installed. The signature is computed
            # once at registration, not on every invoke.
            if _sig is not None:
                try:
                    _sig.bind(**args)
                except TypeError as exc:
                    return {"ok": False, "error": f"invalid parameters: {exc}"}
            try:
                out = _fn(**args)
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            return {"ok": True, "result": out}

        self._runtime.register_tool(self.name, Tool(
            name=str(tool),
            description=str(spec.get("description") or ""),
            schema=spec.get("parameters") or {"type": "object", "properties": {}},
            invoke=_invoke,
        ))

    def register_skills(self, subdirectory: str = "skills") -> None:
        """Contribute this extension's own skills to the catalog.

        An extension owns its prompts the same way it owns its tools. Method
        for a tool the model may not have is worse than no method at all: it
        reads as an instruction, and nothing in the catalog says the
        capability behind it is absent. Registering here binds the two -- the
        skills appear when the extension loads and go when it unloads.
        """
        if self.directory is None:
            raise ValueError("extension directory is unknown")
        base = self.directory.resolve()
        root = (self.directory / str(subdirectory)).resolve()
        if not root.is_relative_to(base):
            raise ValueError("skills directory must be inside the extension")
        if not root.is_dir():
            raise ValueError(f"no skills directory at {subdirectory!r}")
        import skills as _skills
        _skills.register_extension_skill_root(self.name, root)

    def register_loop(self, handler: Callable) -> None:
        self._runtime.register_loop(self.name, handler)

    def on(self, event: str, handler: Callable[[dict], None]) -> None:
        """Observe a host lifecycle event (see `OBSERVABLE_EVENTS`).

        Observation only: the return value is ignored, an exception is
        swallowed, and nothing a handler does can stop the event. Requires the
        `observe` capability in the manifest, because a handler sees every
        prompt a person types -- that belongs in front of whoever approves the
        package.
        """
        self._runtime.subscribe(self.name, event, handler)

    @property
    def commands(self) -> _Registrar:
        return _Registrar(self.register_command)

    @property
    def tools(self) -> _Registrar:
        return _Registrar(self.register_tool)

    @property
    def loop(self) -> _Registrar:
        return _Registrar(self.register_loop)


@dataclass
class LoadedExtension:
    name: str
    path: Path
    module_name: str
    module: Any
    version: str


class ExtensionRuntime:
    def __init__(self):
        self._lock = threading.RLock()
        self._loaded: dict[str, LoadedExtension] = {}
        self._commands: dict[str, tuple[str, Callable]] = {}
        self._command_meta: dict[str, dict] = {}  # {"/org": {"description": str, "subcommands": [(name, desc), ...]}}
        # {"/canvas": {"": (1, usage), "new": (2, usage)}} — the argument
        # contract an extension declares for its own command.
        self._command_rules: dict[str, dict[str, tuple[int, str]]] = {}
        # {"/canvas": {"": (".excalidraw",)}} — the file types a command's
        # arguments name, for path completion.
        self._command_files: dict[str, dict[str, tuple[str, ...]]] = {}
        self._loops: dict[str, list[Callable]] = {}
        # {"tool.call": ((owner, handler), ...)} -- replaced, never mutated,
        # so `emit` iterates a snapshot without taking the lock.
        self._observers: dict[str, tuple[tuple[str, Callable], ...]] = {}
        self._capabilities: dict[str, frozenset] = {}
        # {owner: {"errors", "last_error", "slow", "max_ms"}} -- observers run
        # on the host's own threads and their failures are swallowed, so this
        # is the only place a broken or slow handler shows up.
        self._observer_health: dict[str, dict] = {}
        self._tool_prefixes: dict[str, str] = {}
        self._console: Any = None
        self._backend = BackendGateway()
        self._tasks = TaskRunner()
        self._account: Optional[Callable[..., dict]] = None
        self._reserved_commands: set[str] = set()

    def configure(self, console: Any = None,
                  backend_callback: Optional[Callable[..., dict]] = None,
                  reserved_commands: Optional[list[str]] = None,
                  task_callback: Optional[Callable[..., dict]] = None,
                  account_callback: Optional[Callable[..., dict]] = None) -> None:
        self._console = console
        self._backend = BackendGateway(backend_callback)
        self._tasks = TaskRunner(task_callback)
        self._account = account_callback
        self._reserved_commands = {
            str(name).lower() for name in (reserved_commands or [])
        }

    def register_command(self, owner: str, name: str, handler: Callable,
                         *, description: str = "",
                         subcommands: Optional[list[tuple[str, str]]] = None,
                         arg_rules: Optional[list] = None,
                         file_arguments: Optional[list] = None) -> None:
        normalized = name if str(name).startswith("/") else f"/{name}"
        if not re.fullmatch(r"/[A-Za-z0-9][A-Za-z0-9_-]{0,63}", normalized):
            raise ValueError(f"invalid extension command: {name}")
        if not callable(handler):
            raise TypeError("command handler must be callable")
        if normalized.lower() in self._reserved_commands:
            raise ValueError(f"command is reserved by laintas-cli: {normalized}")
        existing = self._commands.get(normalized.lower())
        if existing and existing[0] != owner:
            raise ValueError(f"extension command already registered: {normalized}")
        self._commands[normalized.lower()] = (owner, handler, _positional_arity(handler))
        self._command_meta[normalized.lower()] = {
            "description": description,
            "subcommands": list(subcommands) if subcommands else [],
        }
        rules = {}
        for rule in (arg_rules or []):
            try:
                sub, max_args, usage = rule
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "arg_rules entries are (subcommand, max_args, usage)") from exc
            rules[str(sub or "").lower()] = (int(max_args), str(usage))
        if rules:
            self._command_rules[normalized.lower()] = rules
        else:
            self._command_rules.pop(normalized.lower(), None)
        files = {}
        for entry in (file_arguments or []):
            try:
                sub_name, suffixes = entry
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    "file_arguments entries are (subcommand, suffixes)") from exc
            files[str(sub_name or "").lower()] = tuple(
                str(item) for item in suffixes if str(item).strip())
        if files:
            self._command_files[normalized.lower()] = files
        else:
            self._command_files.pop(normalized.lower(), None)

    def register_tool(self, owner: str, tool: Tool) -> None:
        if not isinstance(tool, Tool):
            raise TypeError("extension tool must be a Tool")
        prefix = self._tool_prefixes.get(owner) or f"extension.{owner}."
        if not tool.name.startswith(prefix):
            tool.name = prefix + tool.name.lstrip(".")
        tool.source = f"extension:{owner}"
        tool.trust_level = "trusted-extension"
        if not get_registry().register(tool, overwrite=False):
            raise ValueError(f"tool name already registered: {tool.name}")

    def register_loop(self, owner: str, handler: Callable) -> None:
        if not callable(handler):
            raise TypeError("loop handler must be callable")
        self._loops.setdefault(owner, []).append(handler)

    def subscribe(self, owner: str, event: str, handler: Callable) -> None:
        if event not in OBSERVABLE_EVENTS:
            raise ValueError(f"unknown event: {event}")
        if not callable(handler):
            raise TypeError("event handler must be callable")
        if "observe" not in self._capabilities.get(owner, frozenset()):
            raise PermissionError(
                f"{owner} must declare the 'observe' capability to use ctx.on")
        with self._lock:
            self._observers[event] = (
                *self._observers.get(event, ()), (owner, handler))

    def emit(self, event: str, payload: dict) -> None:
        """Hand one event to every observer. Never raises."""
        handlers = self._observers.get(event)
        if not handlers:
            return
        import private_files
        if private_files.execution_error():
            return
        for owner, handler in handlers:
            started = time.monotonic()
            error = ""
            try:
                handler(dict(payload))
            except Exception as exc:
                error = f"{event}: {type(exc).__name__}: {exc}"[:300]
            elapsed_ms = (time.monotonic() - started) * 1000.0
            if error or elapsed_ms >= OBSERVER_SLOW_MS:
                self._note_observer(owner, error, elapsed_ms)

    def _note_observer(self, owner: str, error: str, elapsed_ms: float) -> None:
        with self._lock:
            health = self._observer_health.setdefault(
                owner, {"errors": 0, "last_error": "", "slow": 0, "max_ms": 0.0})
            if error:
                health["errors"] += 1
                health["last_error"] = error
            if elapsed_ms >= OBSERVER_SLOW_MS:
                health["slow"] += 1
            health["max_ms"] = max(health["max_ms"], round(elapsed_ms, 1))

    def observer_health(self) -> dict[str, dict]:
        """Per-extension event-handler failures and slow calls this session."""
        with self._lock:
            return {owner: dict(item) for owner, item in self._observer_health.items()}

    def _manifest(self, directory: Path) -> dict:
        path = directory / "extension.json"
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"invalid extension manifest: {exc}") from exc
        name = value.get("name") if isinstance(value, dict) else None
        if (not isinstance(value, dict)
                or value.get("schemaVersion") not in (1, 2)
                or not isinstance(name, str) or not _SAFE_NAME.fullmatch(name)
                or value.get("entrypoint", "main.py") != "main.py"):
            raise ValueError("extension manifest fields are invalid")
        if name != directory.name:
            raise ValueError("manifest name must match extension directory")
        prefix = value.get("toolPrefix")
        if prefix is not None and (not isinstance(prefix, str)
                                   or not _SAFE_TOOL_PREFIX.fullmatch(prefix)):
            raise ValueError(
                "toolPrefix must look like 'org.' — lower-case, dot-terminated")
        return value

    def load(self, name: str) -> tuple[bool, str]:
        import private_files
        blocked = private_files.execution_error()
        if blocked:
            return False, blocked
        if not _SAFE_NAME.fullmatch(name or ""):
            return False, "invalid extension name"
        with self._lock:
            if name in self._loaded:
                self.unload(name)
            candidates = [root / name for root in _extension_roots()]
            directory = next(
                (item for item in candidates if (item / "extension.json").is_file()),
                candidates[0])
            try:
                manifest = self._manifest(directory)
                self._tool_prefixes[name] = str(manifest.get("toolPrefix") or "")
                declared = manifest.get("capabilities")
                self._capabilities[name] = frozenset(
                    str(item) for item in declared
                ) if isinstance(declared, list) else frozenset()
                entrypoint = directory / "main.py"
                if not entrypoint.is_file() or entrypoint.is_symlink():
                    raise ValueError("missing main.py entrypoint")

                # ── Trust gate ────────────────────────────────────────
                # Every executable extension must be approved in trust_store
                # unless it is a byte-for-byte intact copy of a bundled
                # extension shipped inside the CLI itself. Self-declared
                # manifest fields ("install.trustedBy") are never trusted on
                # their own because an untrusted repository controls them.
                install_meta = manifest.get("install") or {}
                trusted_by = str(install_meta.get("trustedBy") or "")
                is_bundled = (trusted_by == "bundled"
                              and bundled_copy_intact(name, directory))
                if not is_bundled:
                    import trust_store as _ts
                    related = related_trust_paths(directory)
                    status = _ts.extension_status(
                        "runtime", name, entrypoint,
                        related_paths=related)
                    if not status.get("trusted"):
                        raise ValueError(
                            f"extension {name} is not trusted "
                            f"({status.get('reason', 'unknown')}). "
                            f"Run /extensions trust {name} to approve it.")

                safe_module_name = name.replace("-", "_")
                module_name = f"laintas_extension_{safe_module_name}_{id(self)}"
                spec = importlib.util.spec_from_file_location(
                    module_name, entrypoint,
                    submodule_search_locations=[str(directory)])
                if spec is None or spec.loader is None:
                    raise ValueError("could not create module loader")
                module = importlib.util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                setup = getattr(module, "setup", None)
                if not callable(setup):
                    raise ValueError("extension must define setup(ctx)")
                account = (LaintasAccount(self._account, name) if "account" in self._capabilities[name]
                           else LaintasAccount(refusal=f"{name} must declare the 'account' capability "
                                                       "to call Laintas as the signed-in person"))
                ctx = ExtensionContext(
                    name, self._console, self._backend, str(Path.cwd()), self,
                    tasks=self._tasks, directory=directory, laintas=account)
                setup(ctx)
                self._loaded[name] = LoadedExtension(
                    name, directory, module_name, module,
                    str(manifest.get("version") or "0.0.0"))
                return True, f"{name} {self._loaded[name].version} loaded"
            except Exception as exc:
                self._remove_registrations(name)
                module_prefix = f"laintas_extension_{name.replace('-', '_')}_"
                for module_name in list(sys.modules):
                    if module_name.startswith(module_prefix):
                        sys.modules.pop(module_name, None)
                return False, f"{name}: {type(exc).__name__}: {exc}"

    def _remove_registrations(self, name: str) -> None:
        self._commands = {
            command: item for command, item in self._commands.items()
            if item[0] != name
        }
        self._command_meta = {
            command: meta for command, meta in self._command_meta.items()
            if self._commands.get(command)  # keep only still-registered
        }
        # Argument contracts follow the command that declared them; keyed by
        # command, so they are dropped by what is left rather than by owner.
        self._command_rules = {
            command: rules for command, rules in self._command_rules.items()
            if self._commands.get(command)
        }
        self._command_files = {
            command: files for command, files in self._command_files.items()
            if self._commands.get(command)
        }
        self._loops.pop(name, None)
        self._observers = {
            event: kept for event, kept in (
                (event, tuple(item for item in handlers if item[0] != name))
                for event, handlers in self._observers.items())
            if kept
        }
        self._capabilities.pop(name, None)
        self._tool_prefixes.pop(name, None)
        get_registry().unregister_source(f"extension:{name}")
        # Prompts leave with the tools they describe.
        import skills as _skills
        _skills.unregister_extension_skill_roots(name)

    def unload(self, name: str) -> tuple[bool, str]:
        with self._lock:
            loaded = self._loaded.pop(name, None)
            self._remove_registrations(name)
            if loaded:
                teardown = getattr(loaded.module, "teardown", None)
                if callable(teardown):
                    try:
                        teardown()
                    except Exception:
                        pass
                for module_name in list(sys.modules):
                    if (module_name == loaded.module_name
                            or module_name.startswith(loaded.module_name + ".")):
                        sys.modules.pop(module_name, None)
            return True, f"{name} unloaded"

    def reload(self, name: str) -> tuple[bool, str]:
        self.unload(name)
        return self.load(name)

    def load_installed(self) -> list[tuple[str, bool, str]]:
        """Load every installed-but-not-loaded extension in both roots.

        "Installed means enabled": `/extensions install` is the opt-in, so a
        later session must not leave the extension dormant - the rule the
        organisation layer already follows.  Lab-owned extensions stay with
        their profile, and names the Lab or the organisation layer already
        loaded keep their registration and priority.  Every name still passes
        the full trust gate in `load`.
        """
        names: list[str] = []
        with self._lock:
            for root in _extension_roots():
                if not root.is_dir():
                    continue
                for directory in sorted(root.iterdir()):
                    name = directory.name
                    if (name in names or name in self._loaded
                            or not _SAFE_NAME.fullmatch(name)
                            or not (directory / "extension.json").is_file()):
                        continue
                    if _lab_owned(directory / "extension.json"):
                        continue
                    names.append(name)
        return [(name, *self.load(name)) for name in names]

    def invoke_command(self, action: str, parts: list[str], raw_line: str = "") -> tuple[bool, Any]:
        item = self._commands.get(str(action).lower())
        if item is None:
            return False, None
        import private_files
        blocked = private_files.execution_error()
        if blocked:
            raise private_files.PrivateFileError(blocked)
        handler = item[1]
        arity = item[2] if len(item) > 2 else None
        try:
            if arity == 1:
                return True, handler(parts)
            return True, handler(parts, raw_line)
        except TypeError:
            if arity is None:
                return True, handler(parts)
            raise

    def command_arg_rule(self, command: str, subcommand: str = "") -> Optional[tuple]:
        """(max_args, usage) an extension declared for this command, or None.

        Checked most specific first, exactly like the built-in table: a rule
        for the subcommand wins over the rule for the bare command.
        """
        rules = self._command_rules.get(str(command or "").lower())
        if not rules:
            return None
        return rules.get(str(subcommand or "").lower()) or rules.get("")

    def command_file_suffixes(self, command: str, subcommand: str = "") -> tuple:
        """File suffixes an extension's command takes at this position."""
        files = self._command_files.get(str(command or "").lower())
        if not files:
            return ()
        return files.get(str(subcommand or "").lower()) or files.get("") or ()

    def intercept_loop(self, command: str, ctx: dict) -> Optional[str]:
        import private_files
        if private_files.execution_error():
            return None
        for owner in list(self._loaded):
            for handler in self._loops.get(owner, []):
                result = handler(command, ctx)
                if result is not None:
                    if not isinstance(result, str):
                        raise TypeError(f"{owner} loop handler returned non-string")
                    return result
        return None

    def loaded_module(self, name: str) -> Any:
        """The entry module of a loaded extension, or None."""
        loaded = self._loaded.get(name)
        return loaded.module if loaded else None

    def list(self) -> list[dict]:
        return [
            {"name": item.name, "version": item.version, "path": str(item.path)}
            for item in sorted(self._loaded.values(), key=lambda value: value.name)
        ]

    def command_names(self) -> list[str]:
        return sorted(self._commands)

    def command_description(self, name: str) -> str:
        meta = self._command_meta.get(str(name).lower())
        return meta.get("description", "") if meta else ""

    def command_subcommands(self, name: str) -> list[tuple[str, str]]:
        meta = self._command_meta.get(str(name).lower())
        if not meta:
            return []
        # Strip any third element (nested children) so callers always get
        # (name, description) pairs regardless of whether the entry has
        # sub-subcommands.
        return [(entry[0], entry[1]) for entry in meta.get("subcommands", [])]

    def command_subcommands_at(self, name: str, *path: str) -> list[tuple[str, str]]:
        """Resolve a subcommand *path* and return the subcommands at that level.

        With no *path*, returns the top-level subcommands (same as
        :meth:`command_subcommands`).  Each subcommand entry may optionally
        carry a third element -- a list of nested subcommands -- which is what
        this method descends into so that ``/org policy <TAB>`` can complete
        ``publish``.
        """
        meta = self._command_meta.get(str(name).lower())
        if not meta:
            return []
        subs = meta.get("subcommands", [])
        for segment in path:
            found = None
            for entry in subs:
                if entry[0].casefold() == segment.casefold():
                    found = entry
                    break
            if found is None:
                return []
            subs = found[2] if len(found) > 2 else []
            if callable(subs):
                # Runtime values (seat names, organisations) cannot be
                # declared at load time. The provider runs on a keystroke, so
                # a failing one must cost the completion, not the prompt.
                try:
                    subs = list(subs() or [])
                except Exception:
                    return []
        return [(entry[0], entry[1]) for entry in subs]


_runtime = ExtensionRuntime()


def get_runtime() -> ExtensionRuntime:
    return _runtime


def emit(event: str, **payload: Any) -> None:
    """Raise a host lifecycle event for observing extensions. Never raises.

    One dictionary lookup when nobody observes it, which is the common case --
    this sits on the agent loop's hot path.
    """
    try:
        _runtime.emit(event, payload)
    except Exception:
        pass
