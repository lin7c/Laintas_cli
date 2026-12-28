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
_request_agents: dict[str, str] = {}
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
    try:
        import agent_loop as runtime
        for agent in runtime.get_all_agents():
            aid = getattr(agent, "id", None)
            if aid:
                ids.add(str(aid))
    except Exception:
        pass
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
                with _request_ids_lock:
                    agent_for = _request_agents.get(req_id) or _agent_id
                for raw in events:
                    event = dict(raw)
                    event.setdefault("reqId", req_id)
                    event.setdefault("agent_id", agent_for)
                    event.setdefault("meta", {})
                    prepared.append(event)
                    saw_final = saw_final or event.get("type") == "final"
                _events.append(_agent_id, prepared)
                if saw_final:
                    with _request_ids_lock:
                        _our_request_ids.discard(req_id)
                        _request_agents.pop(req_id, None)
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
    target = getattr(session, "underlying", None) or session
    try:
        if hasattr(target, "read_output"):
            for _ in range(16):
                if not target.read_output(timeout=0):
                    break
    except Exception:
        pass
    raw = getattr(session, "full_output", "") or getattr(target, "full_output", "")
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
    requested = str((body or {}).get("kind") or "cli").strip().lower()
    if requested in {"nested_cli", "cli", "laintas", ""}:
        requested = "cli"
    elif requested in {"shell", "bash"}:
        requested = "shell"
    elif requested in {"ssh_cli", "ssh-cli"}:
        requested = "ssh_cli"
    elif requested == "ssh":
        requested = "ssh_cli" if bool((body or {}).get("ssh_cli")) else "ssh"
    elif requested == "endloom":
        requested = "endloom"
    else:
        return 400, {"error": "kind must be 'cli' (a nested laintas-cli terminal), 'shell', 'ssh', 'ssh_cli', or 'endloom'"}
    endloom_node = None
    endloom_driver = "native"
    endloom_image = ""
    endloom_role = "owner"
    endloom_access = ""
    endloom_ttl = 0
    if requested == "endloom":
        import terminal_persistence as _tp
        try:
            endloom_node = _tp.validate_endloom_node((body or {}).get("endloom_node") or (body or {}).get("node"))
            endloom_driver = _tp.validate_endloom_driver((body or {}).get("endloom_driver") or (body or {}).get("driver"))
            endloom_image = str((body or {}).get("endloom_image") or (body or {}).get("image") or "").strip()
            endloom_role = _tp.validate_endloom_role((body or {}).get("endloom_role") or (body or {}).get("role"))
            endloom_access = _tp.validate_endloom_access((body or {}).get("endloom_access") or (body or {}).get("access"))
            endloom_ttl = _tp.validate_endloom_ttl((body or {}).get("endloom_ttl") or (body or {}).get("ttl"))
        except ValueError as exc:
            return 400, {"error": str(exc)}
    ssh_target = None
    ssh_port = None
    ssh_identity = None
    ssh_remote_cli = None
    ssh_cmd = None
    if requested in {"ssh", "ssh_cli"}:
        import shutil as _shutil
        import terminal_persistence as _tp
        if not _shutil.which("ssh"):
            return 503, {"error": "OpenSSH client ('ssh') was not found in PATH."}
        raw_target = (
            (body or {}).get("ssh_target")
            or (body or {}).get("ssh")
            or (body or {}).get("target")
            or ""
        )
        raw_port = (body or {}).get("ssh_port")
        if raw_port is None:
            raw_port = (body or {}).get("port")
        raw_identity = (body or {}).get("ssh_identity")
        if raw_identity is None:
            raw_identity = (body or {}).get("identity")
        raw_remote_cli = (body or {}).get("ssh_remote_cli")
        if raw_remote_cli is None:
            raw_remote_cli = (body or {}).get("remote_cli")
        try:
            ssh_target = _tp.validate_ssh_target(raw_target)
            ssh_port = _tp.validate_ssh_port(raw_port)
            ssh_identity = _tp.validate_ssh_identity(raw_identity, must_exist=True)
            if requested == "ssh_cli":
                ssh_remote_cli = _tp.validate_ssh_remote_cli(raw_remote_cli)
            else:
                ssh_cmd = _tp.build_ssh_command(
                    ssh_target, port=ssh_port, identity=ssh_identity)
        except ValueError as exc:
            return 400, {"error": str(exc)}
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
    instance = None
    registry = find_agent_registry()
    parent_identity = (
        (getattr(registry, "terminal_meta", None) or {}).get("name")
        if registry and getattr(registry, "depth", 0) > 0 else cli._LOCAL_TERMINAL_NAME
    ) or cli._LOCAL_TERMINAL_NAME
    try:
        terminal_link.check_terminal_creation()
        if requested in {"cli", "ssh_cli"}:
            try:
                service = terminal_link.get_service()
            except terminal_link.LinkError:
                if terminal_link._service is not None:
                    raise
            if service is None:
                msg = (
                    "A remote CLI terminal needs the terminal-link service. Create a plain SSH shell with kind=ssh instead."
                    if requested == "ssh_cli"
                    else "A CLI terminal needs the terminal-link service. Create a shell with kind=shell instead."
                )
                return 503, {"error": msg}
            owner = runtime.get_current_agent() or runtime.get_agent("primary")
            if requested == "ssh_cli":
                import terminal_persistence as _tp
                launch = _tp.prepare_ssh_cli_launch(
                    service,
                    name,
                    owner.id if owner else "",
                    ssh_target,
                    parent_terminal=parent_identity,
                    depth=cli._REPL_PROCESS_DEPTH + 1,
                    port=ssh_port,
                    identity=ssh_identity,
                    remote_cli=ssh_remote_cli,
                    must_exist_identity=True,
                )
                ssh_cmd = launch["command"]
                instance = launch["instance"]
                invitation = launch["invitation"]
            else:
                instance, invitation = service.prepare_created(name, owner.id if owner else "")
    except Exception as exc:
        return 400, {"error": str(exc)}
    if requested == "cli":
        lain_cmd = cli._build_connected_subterminal_cmd(
            name,
            registry.agent_id if registry else None,
            parent_terminal=parent_identity,
            depth=cli._REPL_PROCESS_DEPTH + 1,
            env={"LAINTAS_INSTANCE_ID": instance, "LAINTAS_TERM_INVITE": json.dumps(invitation)},
        )
        command = "laintas-cli"
        kind = "nested_cli"
    elif requested == "ssh_cli":
        lain_cmd = ssh_cmd
        command = f"ssh-cli:{ssh_target}"
        kind = "ssh_cli"
    elif requested == "ssh":
        lain_cmd = ssh_cmd
        command = f"ssh:{ssh_target}"
        kind = "ssh"
    elif requested == "endloom":
        import terminal_backend as _tb
        import terminal_persistence as _tp
        owner = runtime.get_current_agent() or runtime.get_agent("primary")
        sub = None
        try:
            backend = _tb.EndloomTerminalBackend()
            sub = backend.spawn_terminal(_tb.TerminalSpawnSpec(
                name=name,
                principal=owner.id if owner else "primary",
                role=endloom_role,
                access=endloom_access,
                ttl_seconds=endloom_ttl,
                workdir="" if endloom_node else os.getcwd(),
                driver=endloom_driver,
                image=endloom_image,
                node=endloom_node,
                destroy_env_on_close=False,
            ))
            if not sub.is_alive():
                raise RuntimeError("Endloom terminal did not start")
            display_cmd = _tp.format_endloom_command(
                name, node=endloom_node, driver=endloom_driver, role=endloom_role)
            runtime.register_terminal(
                sub,
                display_cmd,
                0,
                name=name,
                parent_terminal="term0",
                kind=_tp.KIND_ENDLOOM,
                endloom_node=endloom_node,
                endloom_env=name,
                endloom_driver=endloom_driver,
                endloom_image=endloom_image or None,
                endloom_role=endloom_role,
                endloom_access=endloom_access or None,
                endloom_ttl=endloom_ttl or None,
            )
        except Exception as exc:
            if sub is not None:
                try:
                    sub.close()
                except Exception:
                    pass
            return 500, {"error": f"Could not create Endloom terminal '{name}': {exc}"}
        return 200, {
            "ok": True,
            "terminal": {
                "name": name,
                "kind": _tp.KIND_ENDLOOM,
                "command": display_cmd,
                "endloom_node": endloom_node,
                "endloom_env": name,
                "endloom_driver": endloom_driver,
                "endloom_role": endloom_role,
                "seat_id": sub.seat_id,
            },
        }
    else:
        lain_cmd = cli.DEFAULT_SHELL
        command = cli.DEFAULT_SHELL
        kind = "shell"
    sub = None
    try:
        sub = cli.SubTerminalSession(lain_cmd, use_tmux=False)
        sub.start()
        if requested == "ssh_cli":
            _tp.deliver_ssh_bootstrap(sub, launch)
        import time as _time
        _time.sleep(0.1)
        if not sub.is_alive():
            raise RuntimeError("Terminal did not start")
        sub.read_output(timeout=0.1)
        reg_kwargs = {
            "name": name,
            "parent_terminal": "term0",
            "kind": kind,
        }
        if requested in {"ssh", "ssh_cli"}:
            reg_kwargs["ssh_target"] = ssh_target
            if ssh_port is not None:
                reg_kwargs["ssh_port"] = ssh_port
            if ssh_identity:
                reg_kwargs["ssh_identity"] = ssh_identity
        if requested == "ssh_cli" and ssh_remote_cli:
            reg_kwargs["ssh_remote_cli"] = ssh_remote_cli
        if invitation is not None:
            reg_kwargs["link_creation_id"] = invitation["id"]
        runtime.register_terminal(sub, command, 0, **reg_kwargs)
        if invitation is not None:
            term_info = runtime.get_terminal(name)
            if term_info is not None:
                term_info.link_creation_id = invitation["id"]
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
    payload_term = {"name": name, "kind": kind, "parent_terminal": "term0"}
    if requested in {"ssh", "ssh_cli"}:
        payload_term["ssh_target"] = ssh_target
        if ssh_port is not None:
            payload_term["ssh_port"] = ssh_port
    if requested == "ssh_cli" and ssh_remote_cli:
        payload_term["ssh_remote_cli"] = ssh_remote_cli
    return 200, {"ok": True, "terminal": payload_term}


def _manager_agent(runtime):
    return runtime.get_current_agent() or runtime.get_agent("primary")


def _tool_names():
    try:
        import tools as tools_mod
        return sorted(tool.name for tool in tools_mod.get_registry().list())
    except Exception:
        return []


def _agent_tool_mode(agent, snapshot=None):
    profile = getattr(agent, "profile", None)
    policy = getattr(profile, "tool_policy", None)
    allowed = getattr(policy, "allowed_tools", None) if policy is not None else None
    if allowed is None:
        return "inherit", None
    names = list(allowed)
    role_name = getattr(profile, "specialist_role", None)
    if role_name:
        try:
            import agent_roles
            role = agent_roles.get_role(role_name)
            role_tools = list(getattr(role, "allowed_tools", None) or [])
            if role_tools and sorted(role_tools) == sorted(names):
                return "role", names
        except Exception:
            pass
    snap = snapshot if snapshot is not None else _tool_names()
    if snap and sorted(names) == sorted(snap):
        return "snapshot", names
    return "choose", names


def get_host_agent(agent_id: str) -> tuple[int, dict]:
    """Return the live /hire identity and station state for one host agent."""
    agent_id = str(agent_id or "").strip()
    try:
        import agent_loop as runtime
    except Exception as exc:
        return 503, {"error": f"host roster is unavailable: {exc}"}
    agent = runtime.get_agent(agent_id)
    if agent is None:
        return 404, {"error": f"Agent '{agent_id}' was not found."}
    profile = getattr(agent, "profile", None)
    snapshot = _tool_names()
    tool_mode, tools = _agent_tool_mode(agent, snapshot)
    try:
        deployment = runtime.agent_deployment_terminal(agent)
    except Exception:
        deployment = getattr(agent, "deployment_terminal", None) or getattr(agent, "stationed_terminal", None)
    status = str(getattr(agent, "status", "idle") or "idle")
    working = status in {"queued", "running", "thinking", "waiting"} or (
        getattr(agent, "active_assignment", None) is not None)
    role = str(getattr(agent, "role", "") or "")
    parent_id = getattr(agent, "parent_id", None)
    manager = _manager_agent(runtime)
    manager_id = manager.id if manager is not None else "primary"
    persisted = bool((getattr(agent, "state", None) or {}).get("_persisted_employee"))
    can_edit = role != "subagent"
    can_rename = can_edit
    can_station = can_edit and not working and (
        role != "primary" or True)
    # Primary may only be stationed in term0; other employees may be deployed
    # if they are the manager or a direct child.
    child_ok = (agent.id == manager_id or parent_id == manager_id)
    can_deploy = can_edit and not working and child_ok and role != "primary"
    can_undeploy = (
        can_deploy and bool(deployment) and parent_id == manager_id and role != "primary")
    return 200, {
        "ok": True,
        "agent": {
            "id": agent.id,
            "name": getattr(agent, "name", agent.id),
            "role": role,
            "parent_id": parent_id,
            "status": status,
            "title": getattr(profile, "title", "") or "",
            "description": getattr(profile, "description", "") or "",
            "profile": getattr(profile, "specialist_role", None) or "",
            "prompt": getattr(profile, "prompt", "") or "",
            "tool_mode": tool_mode,
            "tools": tools,
            "base_model": getattr(agent, "base_model", "") or "",
            "base_provider": getattr(agent, "base_provider", "") or "",
            "home_terminal": getattr(agent, "home_terminal", None),
            "deployment_terminal": deployment,
            "persisted": persisted,
            "working": working,
            "can_edit": can_edit,
            "can_rename": can_rename,
            "can_deploy": can_deploy,
            "can_undeploy": can_undeploy,
        },
    }


def _apply_tool_spec(profile, tool_spec, role_name: str):
    import laintas_cli as cli
    from agent_loop import AgentToolPolicy
    if isinstance(tool_spec, list):
        names = [str(item).strip() for item in tool_spec if str(item).strip()]
        if not names:
            raise ValueError("Choose at least one tool, or use inherit / snapshot.")
        profile.tool_policy = AgentToolPolicy(allowed_tools=names)
        return
    mode = str(tool_spec or "preset").lower()
    if mode in {"inherit"}:
        profile.tool_policy = AgentToolPolicy(allowed_tools=None)
        return
    if mode in {"snapshot"}:
        profile.tool_policy = AgentToolPolicy(allowed_tools=_tool_names() or [])
        return
    if mode in {"role", "preset", "", "default"}:
        if role_name:
            parts = ["tmp", "--profile", role_name]
            _name, parsed, _opts = cli._parse_hire_profile(parts)
            profile.tool_policy = parsed.tool_policy
        else:
            profile.tool_policy = AgentToolPolicy(allowed_tools=_tool_names() or [])
        return
    raise ValueError("tools must be 'role', 'snapshot', 'inherit', or a list of tool names")


def update_host_agent(body: dict) -> tuple[int, dict]:
    """Update a hired (or persistent) employee's /hire settings in place."""
    body = body or {}
    agent_id = str(body.get("id") or body.get("agent_id") or "").strip()
    if not agent_id:
        return 400, {"error": "id is required"}
    display_name = body.get("name")
    if display_name is not None:
        display_name = str(display_name).strip()
        if display_name and not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", display_name):
            return 400, {"error": "name may contain letters, numbers, dot, underscore, and hyphen (max 64)"}
    prompt = body.get("prompt")
    if prompt is not None and not isinstance(prompt, str):
        return 400, {"error": "prompt must be a string"}
    if prompt is not None and len(prompt) > 100_000:
        return 400, {"error": "Employee prompt exceeds the 100,000 character limit."}
    try:
        import agent_loop as runtime
        import agent_persistence
        import laintas_cli as cli
    except Exception as exc:
        return 503, {"error": f"host update path is unavailable: {exc}"}
    agent = runtime.get_agent(agent_id)
    if agent is None:
        return 404, {"error": f"Agent '{agent_id}' was not found."}
    if getattr(agent, "role", "") == "subagent":
        return 400, {"error": "Temporary sub-agents cannot be edited; they end with their parent."}
    if display_name:
        runtime.rename_agent(agent.id, display_name)
    role_name = body.get("profile")
    if role_name is not None:
        role_name = str(role_name or "").strip()
        if role_name:
            try:
                _n, parsed, _o = cli._parse_hire_profile(["tmp", "--profile", role_name])
            except Exception as exc:
                return 400, {"error": str(exc)}
            agent.profile.title = parsed.title
            agent.profile.description = parsed.description
            agent.profile.specialist_role = parsed.specialist_role
            agent.profile.capability_tags = list(parsed.capability_tags or [])
            if body.get("tools") is None and prompt is None:
                agent.profile.tool_policy = parsed.tool_policy
                if not (agent.profile.prompt or "").strip():
                    agent.profile.prompt = parsed.prompt
        else:
            agent.profile.specialist_role = None
            agent.profile.title = "General Agent"
            agent.profile.description = "General-purpose autonomous employee"
            agent.profile.capability_tags = ["general"]
    if "tools" in body:
        try:
            _apply_tool_spec(agent.profile, body.get("tools"), str(getattr(agent.profile, "specialist_role", "") or ""))
        except ValueError as exc:
            return 400, {"error": str(exc)}
    if prompt is not None:
        agent.profile.prompt = prompt.strip()
    if "model" in body:
        model = str(body.get("model") or "").strip()
        provider = ""
        if model:
            try:
                session = refresh_host_session()
                models, _endpoint = cli.fetch_available_models(session or {})
                matching = [item for item in (models or []) if item.get("id") == model]
            except Exception as exc:
                return 400, {"error": f"Failed to fetch models: {exc}"}
            if not matching:
                return 400, {"error": f"Model '{model}' is not in the backend's current available model list."}
            provider = str(matching[0].get("provider") or "")
        agent.base_model = model
        agent.base_provider = provider
    try:
        agent_persistence.save_agent_state(agent)
    except Exception as exc:
        return 502, {"error": f"Could not persist the agent: {exc}"}
    status, payload = get_host_agent(agent.id)
    if status == 200:
        payload["ok"] = True
    return status, payload


def station_host_agent(body: dict) -> tuple[int, dict]:
    """Deploy or unstation through the original station_service path."""
    body = body or {}
    agent_id = str(body.get("id") or body.get("agent_id") or "").strip()
    if not agent_id:
        return 400, {"error": "id is required"}
    undeploy = bool(body.get("undeploy") or body.get("unstation"))
    terminal = str(body.get("terminal") or "").strip()
    if not undeploy and not terminal:
        return 400, {"error": "Specify a terminal, or set undeploy to release the current station."}
    try:
        import agent_loop as runtime
        from station_service import service_for
        import laintas_cli as cli
    except Exception as exc:
        return 503, {"error": f"host station path is unavailable: {exc}"}
    agent = runtime.get_agent(agent_id)
    if agent is None:
        return 404, {"error": f"Agent '{agent_id}' was not found."}
    manager = _manager_agent(runtime)
    if manager is None:
        return 503, {"error": "No manager is available to station this agent."}
    service = service_for(runtime)
    if undeploy:
        result = service.undeploy(agent_id, manager.id)
    else:
        factory = getattr(cli, "_station_terminal_factory", None)
        if factory is None:
            return 503, {"error": "The parent CLI station factory is unavailable."}
        result = service.deploy(agent_id, terminal, owner_id=manager.id, create_terminal=factory)
    if not result.ok:
        return 409, {"error": result.message}
    status, payload = get_host_agent(agent_id)
    if status == 200:
        payload["ok"] = True
        payload["message"] = result.message
    return status, payload if status == 200 else (status, payload)


def list_host_modes() -> dict:
    """The real /mode catalog from the parent CLI process."""
    try:
        import mode_manager
        import plan_mode as plan
    except Exception as exc:
        return {"modes": [], "active": "", "error": str(exc)}
    in_plan = bool(plan.is_plan_mode())
    try:
        active = "plan" if in_plan else mode_manager.get_active_mode()["name"]
    except Exception:
        active = "act"
    always = False
    try:
        import laintas_cli as cli
        always = bool(
            not in_plan and active == "act"
            and cli._session_approval_state.get("all_writes")
            and cli._session_approval_state.get("all_commands"))
    except Exception:
        always = False
    if always:
        active = "act-always"
    modes = [{
        "name": "plan",
        "title": "PLAN",
        "description": "Reviewed, read-only planning",
        "builtin": True,
        "auto_approve": "none",
    }]
    try:
        items = mode_manager.list_modes()
    except Exception:
        items = []
    for item in items:
        modes.append({
            "name": item.get("name"),
            "title": str(item.get("name") or "").upper(),
            "description": item.get("description") or "",
            "builtin": bool(item.get("builtin")),
            "auto_approve": item.get("auto_approve") or "none",
        })
        if item.get("name") == "act":
            modes.append({
                "name": "act-always",
                "title": "ACT*",
                "description": "ACT with file writes and commands auto-approved this session",
                "builtin": True,
                "auto_approve": "all",
            })
    return {"ok": True, "active": active, "modes": modes, "plan": in_plan}


def set_host_mode(body: dict) -> tuple[int, dict]:
    """Activate a parent-CLI mode using the same rules as /mode."""
    name = str((body or {}).get("mode") or (body or {}).get("name") or "").strip().lower()
    if not name:
        return 400, {"error": "mode is required"}
    try:
        import mode_manager
        import plan_mode as plan
        import laintas_cli as cli
    except Exception as exc:
        return 503, {"error": f"host mode path is unavailable: {exc}"}
    in_plan = bool(plan.is_plan_mode())
    try:
        if name == "plan":
            if in_plan:
                return 200, {"ok": True, "active": "plan", "message": "Already in PLAN mode."}
            mode_manager.activate("act")
            plan.arm_plan_mode()
            return 200, {"ok": True, "active": "plan",
                         "message": "PLAN mode. Describe the task in your next message."}
        if name in {"act-always", "always"}:
            if in_plan:
                plan.exit_plan_mode(approve=False)
            ok, msg = mode_manager.activate("act")
            cli._session_approval_state["all_writes"] = True
            cli._session_approval_state["all_commands"] = True
            if not ok:
                return 400, {"error": msg}
            return 200, {"ok": True, "active": "act-always",
                         "message": "ACT always-approve: file writes and commands are auto-approved this session (ACT*)."}
        if name == "act":
            if in_plan:
                plan.exit_plan_mode(approve=False)
            ok, msg = mode_manager.activate("act")
            cli._session_approval_state["all_writes"] = False
            cli._session_approval_state["all_commands"] = False
            if not ok:
                return 400, {"error": msg}
            return 200, {"ok": True, "active": "act", "message": msg}
        if mode_manager.get_mode(name) is None:
            return 400, {"error": f"Unknown mode: {name}"}
        if in_plan:
            plan.exit_plan_mode(approve=False)
        ok, msg = mode_manager.activate(name)
        if not ok:
            return 400, {"error": msg}
        sync = getattr(cli, "_sync_session_approval_from_mode", None)
        if callable(sync):
            sync()
        return 200, {"ok": True, "active": name, "message": msg}
    except Exception as exc:
        return 502, {"error": str(exc)}


def list_host_messages() -> dict:
    """The parent CLI /messages inbox (startup_mail notices)."""
    try:
        import startup_mail
    except Exception as exc:
        return {"items": [], "unread": 0, "error": str(exc)}
    items = []
    for item in startup_mail.items():
        items.append({
            "key": item.key,
            "title": item.title,
            "body": item.body or "",
            "action": item.action or "",
            "level": item.level or "info",
            "read": bool(item.read),
            "ts": getattr(item, "ts", None),
        })
    try:
        unread = int(startup_mail.unread_count())
    except Exception:
        unread = sum(1 for item in items if not item["read"])
    return {"ok": True, "items": items, "unread": unread, "count": len(items)}


def act_host_message(body: dict) -> tuple[int, dict]:
    """read / seen / dismiss / clear, matching /messages."""
    body = body or {}
    action = str(body.get("action") or "").strip().lower()
    key = str(body.get("key") or body.get("id") or "").strip()
    try:
        import startup_mail
        import official_messages
    except Exception as exc:
        return 503, {"error": f"host messages are unavailable: {exc}"}
    if action == "read":
        if not key:
            return 400, {"error": "key is required"}
        item = startup_mail.get(key)
        if item is None:
            return 404, {"error": f"No message {key}."}
        startup_mail.mark_read(item.key)
        return 200, {"ok": True, **list_host_messages(),
                     "item": {"key": item.key, "title": item.title, "body": item.body or "",
                              "action": item.action or "", "level": item.level or "info"}}
    if action == "seen":
        changed = startup_mail.mark_all_read()
        return 200, {"ok": True, "changed": changed, **list_host_messages()}
    if action == "dismiss":
        if not key:
            return 400, {"error": "key is required"}
        item = startup_mail.get(key)
        if item is None:
            return 404, {"error": f"No message {key}."}
        title = item.title
        startup_mail.delete(item.key)
        try:
            official_messages.delete([item.key])
        except Exception:
            pass
        return 200, {"ok": True, "dismissed": title, **list_host_messages()}
    if action == "clear":
        items = startup_mail.items()
        keys = [item.key for item in items]
        startup_mail.clear(remember=True)
        if keys:
            try:
                official_messages.delete(keys)
            except Exception:
                pass
        return 200, {"ok": True, "cleared": len(keys), **list_host_messages()}
    return 400, {"error": "action must be read, seen, dismiss, or clear"}


def list_host_approvals() -> dict:
    """Pending needs-approval prompts on the parent AgentRegistry."""
    registry = find_agent_registry()
    pending = []
    if registry is not None:
        try:
            with registry._active_req_lock:
                entries = dict(getattr(registry, "_pending_approvals", {}) or {})
        except Exception:
            entries = {}
        for req_id, entry in entries.items():
            meta = {}
            try:
                _ev, response = entry
                meta = dict(response) if isinstance(response, dict) else {}
            except Exception:
                meta = {}
            pending.append({
                "targetReqId": req_id,
                "decision": meta.get("decision") or "",
                "command": meta.get("command") or meta.get("summary") or "",
                "cwd": meta.get("cwd") or "",
                "kind": meta.get("kind") or "",
                "path": meta.get("path") or "",
                "preview": meta.get("preview") or meta.get("diff") or "",
            })
    return {"ok": True, "items": pending}


def _roster_payload() -> dict:
    try:
        import agent_loop as runtime
    except Exception:
        return {"app": "host", "source": "host", "agents": [], "terminals": []}
    listing = runtime.host_team_agents() if hasattr(runtime, "host_team_agents") else [
        agent for agent in runtime.get_all_agents()
        if not (getattr(agent, "remote_terminal", None)
                or getattr(agent, "remote_agent", None)
                or "/" in str(getattr(agent, "id", "") or ""))]
    agents = []
    for agent in listing:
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
            "ssh_target": getattr(terminal, "ssh_target", None),
            "ssh_port": getattr(terminal, "ssh_port", None),
            "ssh_remote_cli": getattr(terminal, "ssh_remote_cli", None),
        })
    return {"app": "host", "source": "host", "agents": agents, "terminals": terminals}


MAX_TERMINAL_INPUT_CHARS = 4096


def send_host_terminal_input(body: dict) -> tuple[int, dict]:
    """Type into a host terminal with length, policy, busy-guard, and lock safety."""
    from contextlib import nullcontext
    name = str((body or {}).get("name") or "").strip()
    literal = "keys" in (body or {})
    raw = (body or {}).get("keys") if literal else (body or {}).get("text")
    if not name:
        return 400, {"error": "name is required"}
    if not isinstance(raw, str):
        return 400, {"error": "text must be a string"}
    if raw == "":
        return 400, {"error": "text is required"}
    if len(raw) > MAX_TERMINAL_INPUT_CHARS:
        return 400, {"error": f"input exceeds {MAX_TERMINAL_INPUT_CHARS} character limit"}
    try:
        import agent_loop as runtime
    except Exception as exc:
        return 503, {"error": "runtime unavailable: %s" % exc}
    term = runtime.get_terminal(name)
    if term is None:
        return 404, {"error": "unknown terminal '%s'" % name}
    kind = str(getattr(term, "kind", "") or "shell")
    if kind == "app":
        return 400, {"error": "the application process is not a workplace terminal"}
    session = getattr(term, "session", None)
    underlying = getattr(session, "underlying", None)
    target = underlying if underlying is not None else session
    if target is None or not hasattr(target, "send_keys"):
        return 409, {"error": "this terminal has no input stream"}
    if hasattr(target, "is_alive") and not target.is_alive():
        return 409, {"error": "this terminal is not live"}
    if name == "term0":
        try:
            import term_attach
            if term_attach.is_busy(target):
                return 409, {"error": term_attach.busy_message(target)}
        except Exception:
            pass
    if kind == "shell":
        probe = raw.strip()
        if probe:
            try:
                import policy as _policy
                decision = _policy.evaluate(probe, os.getcwd())
                if decision.action in ("deny", "needs_approval"):
                    return 403, {"error": f"Blocked by policy ({decision.action}): {decision.reason}"}
            except Exception:
                pass
    payload = raw if (literal or raw.endswith("\n")) else raw + "\n"
    # InteractiveSession.send_keys decodes backslash escapes (\n, \t, \x..).
    # Write literal bytes directly to master_fd when present so backslashes in
    # shell commands or raw keystrokes are never corrupted; fall back to
    # send_keys for tmux or mock sessions.
    lock = getattr(target, "command_lock", None)
    master_fd = getattr(target, "master_fd", -1)
    # Only the terminal may echo input. A password prompt and our own
    # marker-poll shell can both have ECHO disabled.
    try:
        with (lock if lock is not None else nullcontext()):
            if isinstance(master_fd, int) and master_fd >= 0:
                wire = payload.replace("\r\n", "\r").replace("\n", "\r").encode("utf-8")
                os.write(master_fd, wire)
            else:
                target.send_keys(payload)
    except Exception as exc:
        return 502, {"error": "could not write to the terminal: %s" % exc}
    snap_text, snap_err = _terminal_output(name)
    result = {"ok": True, "name": name, "kind": kind}
    if not snap_err and isinstance(snap_text, str):
        result["output"] = snap_text
    return 200, result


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


_MAX_BRIDGE_BODY_BYTES = 4 * 1024 * 1024


def _trusted_bridge_host(handler: BaseHTTPRequestHandler) -> bool:
    raw = (handler.headers.get("Host") or "").strip().lower()
    if not raw:
        return True
    host = (raw.split("]", 1)[0] + "]") if raw.startswith("[") else raw.split(":", 1)[0]
    return host in {"127.0.0.1", "localhost", "::1", "[::1]"}


class Handler(BaseHTTPRequestHandler):
    server_version = "laintas-host-bridge/1.0"

    def log_message(self, fmt, *args):
        # Polling from com would otherwise flood the parent REPL.
        message = fmt % args
        verbose = str(os.environ.get("LAINTAS_BRIDGE_LOG") or "").strip().lower() in {"1", "true", "yes", "on"}
        code = 0
        try:
            code = int(str(args[-1]).split()[0]) if args else 0
        except (TypeError, ValueError, IndexError):
            code = 0
        if verbose or code >= 400:
            sys.stderr.write("host-bridge: %s\n" % message)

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
        if length <= 0 or length > _MAX_BRIDGE_BODY_BYTES:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self) -> None:
        if not _trusted_bridge_host(self):
            return self._json(421, {"error": "host not allowed"})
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
        if path.startswith("/api/agents/") and path.endswith("/settings"):
            agent_id = path[len("/api/agents/"):-len("/settings")]
            status, payload = get_host_agent(agent_id)
            return self._json(status, payload)
        if path == "/api/local-modes":
            return self._json(200, list_host_modes())
        if path == "/api/local-messages":
            return self._json(200, list_host_messages())
        if path == "/api/local-approvals":
            return self._json(200, list_host_approvals())
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not _trusted_bridge_host(self):
            return self._json(421, {"error": "host not allowed"})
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
        if path == "/api/local-terminal-input":
            status, payload = send_host_terminal_input(self._read_json())
            return self._json(status, payload)
        if path == "/api/local-agent-update":
            status, payload = update_host_agent(self._read_json())
            return self._json(status, payload)
        if path == "/api/local-station":
            status, payload = station_host_agent(self._read_json())
            return self._json(status, payload)
        if path == "/api/local-modes":
            status, payload = set_host_mode(self._read_json())
            return self._json(status, payload)
        if path == "/api/local-messages":
            status, payload = act_host_message(self._read_json())
            return self._json(status, payload)
        self._json(404, {"error": "not found"})

    def _handle_send(self, agent_id: str, body: dict) -> None:
        registry = find_agent_registry()
        if registry is None:
            return self._json(503, {"error": "host agent registry is not attached"})
        if agent_id not in _accepted_agent_ids(registry):
            return self._json(404, {"error": "unknown agent"})
        kind = body.get("kind") or "chat"
        if kind not in {"chat", "approval-response", "abort"}:
            return self._json(403, {"error": f"kind '{kind}' is not available on the host bridge"})
        refresh_host_session(registry)
        req_id = body.get("reqId") or body.get("id") or f"host-{secrets.token_hex(8)}"
        payload = dict(body.get("payload") or {})
        if kind == "chat":
            payload["agent_id"] = agent_id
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
            _request_agents[req_id] = agent_id
        msg = {"reqId": req_id, "kind": kind, "payload": payload, "agent_id": agent_id}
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
                _request_agents.pop(req_id, None)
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
