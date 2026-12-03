"""A small parent-process bridge so hosted apps can read the host CLI roster.

Nested /app processes have their own primary and do not auto-create scout or
foreman, and they do not inherit the parent terminal tree. This module is the
increment that publishes the parent process's existing agents, terminals, and
transcripts to the app command through environment variables, without changing
hire, fire, station, or persistence schemas.

Started from ensure_state when this process is not itself a hosted app.
Chat and event streaming are available when an AgentRegistry can be found
in the launching stack; roster, terminals, and snapshots only need agent_loop.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import secrets
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import json_store

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\x1b[()][AB012]")
_SNAPSHOT_LIMIT = 120_000

_lock = threading.Lock()
_server: Optional[ThreadingHTTPServer] = None
_thread: Optional[threading.Thread] = None
_token: str = ""
_agent_id: str = "primary"
_registry = None
_our_request_ids: set[str] = set()
_request_ids_lock = threading.Lock()


class _EventBuffer:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items: list[tuple[int, str, dict]] = []
        self._seq = 0

    def append(self, agent_id: str, events: list) -> int:
        with self._lock:
            for raw in events:
                self._seq += 1
                event = dict(raw)
                event.setdefault("seq", self._seq)
                self._items.append((self._seq, agent_id, event))
            if len(self._items) > 4000:
                self._items = self._items[-2000:]
            return self._seq

    def get_since(self, agent_id: str, since: int) -> tuple[list, int]:
        with self._lock:
            out = [
                event for seq, aid, event in self._items
                if seq > since and (not agent_id or aid == agent_id)
            ]
            return out, self._seq


_events = _EventBuffer()


def published_path() -> Path:
    import app_host
    return app_host.state_root() / "host-bridge.json"


def load_published() -> dict:
    data = json_store.load_json(published_path(), dict)
    return data if isinstance(data, dict) else {}


def _save_published(data: dict) -> None:
    import app_host
    path = published_path()
    app_host._ensure_private_dir(path.parent)
    json_store.save_json_atomic(path, data, mode=0o600)


def _is_registry(value) -> bool:
    try:
        if value is None or type(value).__name__ != "AgentRegistry":
            return False
        return hasattr(value, "_push_events") and hasattr(value, "_handle_chat")
    except Exception:
        return False


def find_agent_registry():
    """Prefer a registry still on the launch stack; fall back to a heap scan."""
    global _registry
    if _is_registry(_registry):
        return _registry
    seen: set[int] = set()
    frame = sys._getframe()
    try:
        while frame is not None:
            for value in list(frame.f_locals.values()):
                ident = id(value)
                if ident in seen:
                    continue
                seen.add(ident)
                if _is_registry(value):
                    _registry = value
                    return value
            frame = frame.f_back
    finally:
        del frame
    try:
        import gc
        for value in gc.get_objects():
            if _is_registry(value):
                _registry = value
                return value
    except Exception:
        pass
    return None


def _accepted_agent_ids(registry) -> set[str]:
    ids = {"primary", _agent_id}
    for attr in ("agent_id", "agent_name"):
        value = getattr(registry, attr, None) if registry is not None else None
        if isinstance(value, str) and value:
            ids.add(value)
    return ids


def _install_event_intercept(registry) -> None:
    if getattr(registry, "_orig_push_events_for_host_bridge", None) is not None:
        return
    orig = registry._push_events

    def _push(events=None, req_id=None, *args, **kwargs):
        # Accept both (events, req_id=...) and the stub's (req_id, events).
        if isinstance(events, str) and (args or isinstance(req_id, list)):
            req_id, events = events, req_id if req_id is not None else (args[0] if args else [])
        if events:
            with _request_ids_lock:
                is_ours = bool(req_id and req_id in _our_request_ids)
            if is_ours:
                prepared = []
                saw_final = False
                for raw in events:
                    event = dict(raw)
                    event.setdefault("reqId", req_id)
                    event.setdefault("meta", {})
                    prepared.append(event)
                    saw_final = saw_final or event.get("type") == "final"
                _events.append(_agent_id, prepared)
                if saw_final:
                    with _request_ids_lock:
                        _our_request_ids.discard(req_id)
        try:
            return orig(events, req_id=req_id)
        except TypeError:
            try:
                return orig(req_id, events)
            except TypeError:
                return orig(events)

    registry._orig_push_events_for_host_bridge = orig
    registry._push_events = _push


def _strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


def _terminal_output(name: str) -> tuple[Optional[str], Optional[str]]:
    try:
        import agent_loop as runtime
    except Exception as exc:
        return None, f"runtime unavailable: {exc}"
    getter = getattr(runtime, "get_terminal", None)
    if getter is None:
        return None, "terminal lookup is unavailable"
    term = getter(name)
    if term is None:
        return None, f"unknown terminal '{name}'"
    session = getattr(term, "session", None)
    if session is None:
        return "", None
    raw = getattr(session, "full_output", "")
    if callable(raw):
        try:
            raw = raw()
        except Exception:
            raw = ""
    text = _strip_ansi(str(raw or ""))
    if len(text) > _SNAPSHOT_LIMIT:
        text = text[-_SNAPSHOT_LIMIT:]
    return text, None



def refresh_host_session(registry=None) -> dict:
    """Attach the official account login to the host agent registry.

    ``laintas-cli --launch-app`` does not call AgentRegistry.register(), so
    a remote chat would otherwise run with empty credentials even when the
    parent account already has a valid official session on disk.
    """
    registry = registry if registry is not None else find_agent_registry()
    loaded = None
    try:
        import laintas_cli
        loaded = laintas_cli.load_session()
    except Exception:
        loaded = None
    if registry is not None and isinstance(loaded, dict) and loaded.get("userId"):
        registry._session = loaded
    if isinstance(loaded, dict) and loaded.get("userId"):
        return loaded
    current = getattr(registry, "_session", None) if registry is not None else None
    return current if isinstance(current, dict) else {}


def _role_title(role_name: str) -> str:
    return (role_name or "").replace("-", " ").title() or "General Agent"


def list_hire_roles() -> list[dict]:
    try:
        import agent_roles
    except Exception:
        return []
    roles = []
    for role in agent_roles.list_roles():
        tools = list(role.allowed_tools or [])
        roles.append({
            "id": role.name,
            "name": role.name,
            "title": _role_title(role.name),
            "description": getattr(role, "description", "") or "",
            "allowed_tools": tools,
            "tool_mode_default": "role" if tools else "snapshot",
        })
    return roles


def list_hire_options() -> dict:
    """Catalog the parent CLI's /hire settings for the com form."""
    roles = [{
        "id": "",
        "name": "general",
        "title": "General Agent",
        "description": "General-purpose autonomous employee",
        "allowed_tools": [],
        "tool_mode_default": "snapshot",
    }] + list_hire_roles()
    tools = []
    try:
        import tools as tools_mod
        for tool in tools_mod.get_registry().list():
            name = getattr(tool, "name", "") or ""
            if not name:
                continue
            group = name.split(".", 1)[0] if "." in name else "core"
            desc = str(getattr(tool, "description", "") or getattr(tool, "summary", "") or "")
            tools.append({
                "name": name,
                "group": group,
                "description": desc[:160],
            })
    except Exception:
        tools = []
    models = []
    try:
        import laintas_cli as cli
        session = refresh_host_session()
        if session:
            fetched, _endpoint = cli.fetch_available_models(session)
            for item in fetched or []:
                mid = str((item or {}).get("id") or "").strip()
                if not mid:
                    continue
                models.append({
                    "id": mid,
                    "provider": str((item or {}).get("provider") or ""),
                    "label": mid,
                })
    except Exception:
        models = []
    terminals = []
    home_terminal = "term0"
    try:
        import agent_loop as runtime
        owner = runtime.get_current_agent() or runtime.get_agent("primary")
        home = runtime.agent_scope_terminal(owner) if owner else "term0"
        home_terminal = home or "term0"
        for terminal in runtime.get_all_terminals():
            name = getattr(terminal, "name", "") or ""
            if not name:
                continue
            session = getattr(terminal, "session", None)
            alive = bool(session is not None and hasattr(session, "is_alive") and session.is_alive())
            occupied = getattr(terminal, "stationed_agent_id", None)
            terminals.append({
                "name": name,
                "alive": alive,
                "stationed_agent_id": occupied,
                "available": bool(alive and not occupied and name != home_terminal),
            })
    except Exception:
        terminals = []
    return {
        "roles": roles,
        "tools": tools,
        "models": models,
        "terminals": terminals,
        "home_terminal": home_terminal,
        "defaults": {
            "profile": "",
            "tools": "snapshot",
            "model": "",
            "terminal": "",
        },
    }


def hire_host_agent(body: dict) -> tuple[int, dict]:
    """Hire through the existing /hire path: register_agent + persistence."""
    name = str((body or {}).get("name") or "").strip()
    profile = str((body or {}).get("profile") or (body or {}).get("role") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name):
        return 400, {"error": "name may contain letters, numbers, dot, underscore, and hyphen (max 64)"}
    body = body or {}
    prompt = body.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        return 400, {"error": "prompt must be a string"}
    prompt = (prompt or "").strip()
    if len(prompt) > 100_000:
        return 400, {"error": "Employee prompt exceeds the 100,000 character limit."}
    tool_spec = body.get("tools", "preset")
    if (not isinstance(tool_spec, list)
            and str(tool_spec).lower() not in {
                "inherit", "snapshot", "role", "preset", "", "default"}):
        return 400, {"error": "tools must be 'role', 'snapshot', 'inherit', or a list of tool names"}
    try:
        import agent_loop as runtime
        import agent_persistence
        import laintas_cli as cli
    except Exception as exc:
        return 503, {"error": f"host hire path is unavailable: {exc}"}
    if runtime.get_agent(name) is not None:
        return 409, {"error": f"Agent '{name}' already exists."}
    parts = [name]
    if profile:
        parts += ["--profile", profile]
    if isinstance(tool_spec, list):
        names = [str(item).strip() for item in tool_spec if str(item).strip()]
        if not names:
            return 400, {"error": "Choose at least one tool, or use inherit / snapshot."}
        parts += ["--tools", ",".join(names)]
    elif str(tool_spec).lower() in {"inherit"}:
        parts += ["--tools", "inherit"]
    elif str(tool_spec).lower() in {"snapshot"}:
        if profile:
            try:
                import tools as tools_mod
                snapshot = sorted(tool.name for tool in tools_mod.get_registry().list())
            except Exception:
                snapshot = []
            if snapshot:
                parts += ["--tools", ",".join(snapshot)]
    elif str(tool_spec).lower() in {"role", "preset", "", "default"}:
        pass  # let /hire apply the profile whitelist, or snapshot a general agent
    else:
        return 400, {"error": "tools must be 'role', 'snapshot', 'inherit', or a list of tool names"}
    model = str(body.get("model") or "").strip()
    if model:
        parts += ["--model", model]
    requested = str(body.get("terminal") or "").strip()
    if requested:
        parts += ["--terminal", requested]
    try:
        hire_name, employee_profile, hire_options = cli._parse_hire_profile(parts)
    except Exception as exc:
        return 400, {"error": str(exc)}
    if prompt:
        employee_profile.prompt = prompt
    owner = runtime.get_current_agent() or runtime.get_agent("primary")
    home_terminal = runtime.agent_scope_terminal(owner) if owner else "term0"
    home_terminal = home_terminal or "term0"
    requested = str(hire_options.get("terminal") or requested).strip()
    if requested.lower() in {"current", "here"}:
        requested = home_terminal
    if requested == home_terminal:
        return 400, {"error": "A newly hired agent cannot be deployed directly into the current terminal."}
    base_model = str(hire_options.get("model") or model).strip()
    base_provider = ""
    if base_model:
        try:
            session = refresh_host_session()
            models, _endpoint = cli.fetch_available_models(session or {})
            matching = [item for item in models if item.get("id") == base_model]
        except Exception as exc:
            return 400, {"error": f"Failed to fetch models: {exc}"}
        if not matching:
            return 400, {"error": f"Model '{base_model}' is not in the backend's current available model list."}
        base_provider = str(matching[0].get("provider") or "")
    try:
        agent_info = runtime.register_agent(
            name=hire_name, depth=1, role="pool",
            parent_id=owner.id if owner else None,
            profile=employee_profile, replace_existing=False)
    except ValueError as exc:
        return 400, {"error": str(exc)}
    agent_info.state["_persisted_employee"] = True
    agent_info.home_terminal = home_terminal
    agent_info.parent_terminal = home_terminal
    agent_info.base_model = base_model
    agent_info.base_provider = base_provider
    if (not agent_info.profile.prompt.strip()
            and not agent_info.profile.specialist_role):
        agent_info.profile.prompt = (
            f"You are {agent_info.name}, a hired employee of this project. "
            f"You are registered under terminal {home_terminal}. Use only your "
            "assigned capabilities, work only on explicit assignments, and "
            "report concrete results to the manager."
        )
    if requested and not runtime.station_agent(agent_info.id, requested):
        runtime.unregister_agent(agent_info.id, delete_persisted=True)
        return 409, {"error": f"Could not deploy agent '{agent_info.id}' to terminal '{requested}'."}
    agent_persistence.save_agent_state(agent_info)
    allowed = agent_info.profile.tool_policy.allowed_tools
    return 200, {
        "ok": True,
        "agent": {
            "id": agent_info.id,
            "name": agent_info.name,
            "role": agent_info.role,
            "title": getattr(agent_info.profile, "title", "") or "",
            "profile": getattr(agent_info.profile, "specialist_role", None),
            "home_terminal": agent_info.home_terminal,
            "stationed_terminal": agent_info.stationed_terminal,
            "base_model": agent_info.base_model or "",
            "tools": "inherit" if allowed is None else list(allowed),
        },
    }


def create_host_terminal(body: dict) -> tuple[int, dict]:
    """Create a sub-terminal through the existing /term <name> path."""
    name = str((body or {}).get("name") or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name.lower() == "term0":
        return 400, {"error": "Use letters, numbers, dot, underscore, or hyphen; term0 is reserved."}
    try:
        import agent_loop as runtime
        import laintas_cli as cli
        import terminal_link
        from terminal_link_runtime import LinkedTerminal
    except Exception as exc:
        return 503, {"error": f"host terminal path is unavailable: {exc}"}
    existing = runtime.get_terminal(name)
    if (existing and existing.session and not isinstance(existing.session, LinkedTerminal)
            and not existing.session.is_alive()):
        runtime.unregister_terminal(name)
        existing = None
    if existing is not None:
        return 409, {"error": f"Terminal '{name}' already exists."}
    service = None
    invitation = None
    try:
        terminal_link.check_terminal_creation()
        try:
            service = terminal_link.get_service()
        except terminal_link.LinkError:
            if terminal_link._service is not None:
                raise
        if service is not None:
            owner = runtime.get_current_agent() or runtime.get_agent("primary")
            instance, invitation = service.prepare_created(name, owner.id if owner else "")
    except Exception as exc:
        return 400, {"error": str(exc)}
    registry = find_agent_registry()
    parent_identity = (
        (getattr(registry, "terminal_meta", None) or {}).get("name")
        if registry and getattr(registry, "depth", 0) > 0 else cli._LOCAL_TERMINAL_NAME
    ) or cli._LOCAL_TERMINAL_NAME
    if service is not None:
        lain_cmd = cli._build_connected_subterminal_cmd(
            name,
            registry.agent_id if registry else None,
            parent_terminal=parent_identity,
            depth=cli._REPL_PROCESS_DEPTH + 1,
            env={"LAINTAS_INSTANCE_ID": instance, "LAINTAS_TERM_INVITE": json.dumps(invitation)},
        )
        command = "laintas-cli"
        kind = "nested_cli"
    else:
        lain_cmd = cli.DEFAULT_SHELL
        command = cli.DEFAULT_SHELL
        kind = "shell"
    sub = None
    try:
        sub = cli.SubTerminalSession(lain_cmd, use_tmux=False)
        sub.start()
        import time as _time
        _time.sleep(0.1)
        if not sub.is_alive():
            raise RuntimeError("Terminal did not start")
        sub.read_output(timeout=0.1)
        runtime.register_terminal(
            sub, command, 0, name=name,
            parent_terminal="term0",
            kind=kind)
        if invitation is not None:
            runtime.get_terminal(name).link_creation_id = invitation["id"]
    except BaseException as exc:
        if sub is not None:
            try:
                sub.close()
            except Exception:
                pass
        if service is not None:
            try:
                service.release(name)
            except Exception:
                pass
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return 502, {"error": f"Could not create terminal '{name}': {exc}"}
    return 200, {"ok": True, "terminal": {"name": name, "kind": kind, "parent_terminal": "term0"}}


def _roster_payload() -> dict:
    try:
        import agent_loop as runtime
    except Exception:
        return {"app": "host", "source": "host", "agents": [], "terminals": []}
    agents = []
    for agent in runtime.get_all_agents():
        profile = getattr(agent, "profile", None)
        deployment = None
        try:
            deployment = runtime.agent_deployment_terminal(agent)
        except Exception:
            deployment = getattr(agent, "stationed_terminal", None)
        raw_status = str(getattr(agent, "status", "idle") or "idle")
        busy = raw_status in {"queued", "running", "thinking", "waiting"} or (
            getattr(agent, "active_assignment", None) is not None)
        agents.append({
            "id": agent.id,
            "name": getattr(agent, "name", agent.id),
            "title": getattr(profile, "title", "") or "",
            "description": getattr(profile, "description", "") or "",
            "profile": getattr(profile, "specialist_role", None),
            "status": raw_status,
            "role": getattr(agent, "role", ""),
            "home_terminal": getattr(agent, "home_terminal", None),
            "deployment_terminal": deployment,
            "stationed_terminal": getattr(agent, "stationed_terminal", None),
            "busy": busy,
        })
    terminals = []
    for terminal in runtime.get_all_terminals():
        name = getattr(terminal, "name", "")
        session = getattr(terminal, "session", None)
        alive = bool(session is not None and hasattr(session, "is_alive") and session.is_alive())
        terminals.append({
            "name": name,
            "command": getattr(terminal, "command", ""),
            "parent": getattr(terminal, "parent_terminal", None),
            "alive": alive,
            "stationed_agent_id": getattr(terminal, "stationed_agent_id", None),
            "last_cwd": getattr(terminal, "last_cwd", None),
            "kind": getattr(terminal, "kind", "shell"),
        })
    return {"app": "host", "source": "host", "agents": agents, "terminals": terminals}


def _transcript_payload(agent_id: str = "primary") -> dict:
    try:
        import agent_loop as runtime
        from helpwo_server import _flatten_transcript
    except Exception:
        return {"messages": [], "agent_id": agent_id}
    agent = runtime.get_agent(agent_id or "primary")
    history = getattr(agent, "chat_history", None) if agent is not None else None
    return {"messages": _flatten_transcript(history), "agent_id": agent_id or "primary"}


def _authorize(handler: BaseHTTPRequestHandler) -> bool:
    header = handler.headers.get("Authorization") or ""
    expected = f"token {_token}"
    if not _token:
        return False
    if len(header) != len(expected):
        # Still compare to keep the timing boring, then reject.
        secrets.compare_digest(header, header)
        return False
    return secrets.compare_digest(header, expected)


class Handler(BaseHTTPRequestHandler):
    server_version = "laintas-host-bridge/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("host-bridge: %s\n" % (fmt % args))

    def _json(self, status: int, body) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return {}
        if length <= 0:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self) -> None:
        if not _authorize(self):
            return self._json(403, {"error": "unauthorized"})
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if path == "/api/local-roster":
            return self._json(200, _roster_payload())
        if path == "/api/local-roles":
            return self._json(200, {"roles": list_hire_roles()})
        if path == "/api/local-hire-options":
            return self._json(200, list_hire_options())
        if path == "/api/local-transcript":
            agent_id = (qs.get("agent_id") or ["primary"])[0]
            return self._json(200, _transcript_payload(agent_id))
        if path == "/api/local-terminal-snapshot":
            name = (qs.get("name") or [""])[0]
            if not name:
                return self._json(400, {"error": "name is required"})
            text, error = _terminal_output(name)
            if error:
                return self._json(404 if "unknown" in error else 502, {"error": error})
            return self._json(200, {"name": name, "output": text, "data": text})
        if path.startswith("/api/agents/") and path.endswith("/updates"):
            agent_id = path[len("/api/agents/"):-len("/updates")]
            registry = find_agent_registry()
            if agent_id not in _accepted_agent_ids(registry):
                return self._json(404, {"error": "unknown agent"})
            try:
                since = int((qs.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            events, high = _events.get_since(_agent_id, since)
            return self._json(200, {"events": events, "seq": high})
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not _authorize(self):
            return self._json(403, {"error": "unauthorized"})
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/agents/") and path.endswith("/send"):
            agent_id = path[len("/api/agents/"):-len("/send")]
            return self._handle_send(agent_id, self._read_json())
        if path == "/api/local-hire":
            status, payload = hire_host_agent(self._read_json())
            return self._json(status, payload)
        if path == "/api/local-term":
            status, payload = create_host_terminal(self._read_json())
            return self._json(status, payload)
        self._json(404, {"error": "not found"})

    def _handle_send(self, agent_id: str, body: dict) -> None:
        registry = find_agent_registry()
        if registry is None:
            return self._json(503, {"error": "host agent registry is not attached"})
        if agent_id not in _accepted_agent_ids(registry):
            return self._json(404, {"error": "unknown agent"})
        kind = body.get("kind") or "chat"
        if kind != "chat":
            return self._json(403, {"error": f"kind '{kind}' is not available on the host bridge"})
        refresh_host_session(registry)
        req_id = body.get("reqId") or body.get("id") or f"host-{secrets.token_hex(8)}"
        payload = body.get("payload") or {}
        _install_event_intercept(registry)
        is_control = kind in getattr(registry, "REMOTE_CONTROL_KINDS", ())
        executor = (getattr(registry, "_remote_control_executor", None) if is_control
                    else getattr(registry, "_remote_executor", None))
        if executor is None:
            return self._json(503, {"error": "host executor is not ready"})
        reserve = getattr(registry, "_reserve_remote_capacity", None)
        if callable(reserve) and not reserve(is_control):
            return self._json(429, {"error": "host runtime is busy"})
        with _request_ids_lock:
            _our_request_ids.add(req_id)
        msg = {"reqId": req_id, "kind": kind, "payload": payload}
        try:
            executor.submit(
                registry._run_bounded_remote, msg,
                getattr(registry, "_state_cb", None) or (lambda: {}),
                getattr(registry, "_chat_cb", None) or (lambda: []),
                is_control,
            )
        except RuntimeError:
            with _request_ids_lock:
                _our_request_ids.discard(req_id)
            return self._json(503, {"error": "host executor is shutting down"})
        self._json(200, {"ok": True, "reqId": req_id})


def current_info() -> Optional[dict]:
    with _lock:
        if _server is None:
            return None
        return {
            "url": f"http://127.0.0.1:{_server.server_address[1]}",
            "token": _token,
            "agent_id": _agent_id,
        }


def start(registry=None, token: Optional[str] = None, port: int = 0) -> dict:
    """Start the singleton host bridge in this process."""
    global _server, _thread, _token, _agent_id, _registry
    with _lock:
        if registry is not None and _is_registry(registry):
            _registry = registry
        elif _registry is None:
            _registry = find_agent_registry()
        if _registry is not None:
            _install_event_intercept(_registry)
            refresh_host_session(_registry)
            if getattr(_registry, "agent_id", None):
                # Prefer a stable "primary" label for the host team chat.
                _agent_id = "primary"
        if _server is not None:
            info = {
                "url": f"http://127.0.0.1:{_server.server_address[1]}",
                "token": _token,
                "agent_id": _agent_id,
            }
            _save_published(info)
            return info
        previous = load_published()
        _token = token or previous.get("token") or secrets.token_urlsafe(32)
        preferred = port or previous.get("port") or 0
        try:
            server = ThreadingHTTPServer(("127.0.0.1", int(preferred)), Handler)
        except OSError:
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        _server = server
        thread = threading.Thread(target=server.serve_forever, name="laintas-host-bridge",
                                  daemon=True)
        _thread = thread
        thread.start()
        info = {
            "url": f"http://127.0.0.1:{server.server_address[1]}",
            "token": _token,
            "agent_id": _agent_id,
            "port": server.server_address[1],
        }
        _save_published({"url": info["url"], "token": info["token"],
                         "agent_id": info["agent_id"], "port": info["port"]})
        atexit.register(stop)
        return info


def stop() -> None:
    global _server, _thread
    with _lock:
        server = _server
        _server = None
        _thread = None
    if server is not None:
        try:
            server.shutdown()
        except Exception:
            pass
        try:
            server.server_close()
        except Exception:
            pass


def attach_to_state(directory: Path, state: dict) -> dict:
    """Publish this process's host bridge into an app launch state directory."""
    info = start()
    import app_host
    return app_host.update_state(
        directory,
        host_bridge_url=info["url"],
        host_bridge_token=info["token"],
        host_bridge_agent_id=info["agent_id"],
    )


def inject_env(env: dict) -> dict:
    """Fill LAINTAS_HOST_BRIDGE_* on an app command if they are not already set."""
    if env.get("LAINTAS_HOST_BRIDGE_URL") and env.get("LAINTAS_HOST_BRIDGE_TOKEN"):
        return env
    published = load_published()
    if published.get("url") and published.get("token"):
        env.setdefault("LAINTAS_HOST_BRIDGE_URL", str(published["url"]))
        env.setdefault("LAINTAS_HOST_BRIDGE_TOKEN", str(published["token"]))
        if published.get("agent_id"):
            env.setdefault("LAINTAS_HOST_BRIDGE_AGENT_ID", str(published["agent_id"]))
    return env
