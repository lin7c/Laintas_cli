#!/usr/bin/env python3
"""com — local web server for the /app team session.

The browser only talks to this origin. Operator and session tokens stay here.

Visible team and terminals come from the parent CLI through the host bridge
when this process is hosted as an /app. Application sessions (open, list,
switch, close) use the hosted app bridge's existing session kinds. Avatar
bindings live under this app's state, keyed by agent id, not in core records.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
PORT = 8787
COMPLETE_HOLD_SECONDS = 4.0
USER_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
PRESET_DIR = STATIC / "avatars"
PRESET_INDEX = PRESET_DIR / "presets.json"

_STYLE_DEFAULTS = {
    "primary": "char-1",
    "scout": "char-2",
    "foreman": "char-3",
}
_FALLBACK_STYLES = tuple(f"char-{i}" for i in range(1, 9))
# AgentInfo.status is the coarse runtime view:
# idle, queued, running, thinking, waiting, done, aborted, error.
# "waiting" means the parent yielded its slot so children can run; the
# assignment is still in flight, so the portrait stays Working.
_WORKING_RAW = frozenset({"queued", "running", "thinking", "waiting"})
_BUSY = _WORKING_RAW
WORKING_MIN_SECONDS = 0.6
_HOST_SESSION = "host"


def _load_presets() -> dict:
    if PRESET_INDEX.is_file():
        try:
            data = json.loads(PRESET_INDEX.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("styles"):
                return data
        except (OSError, ValueError):
            pass
    return {
        "styles": list(_FALLBACK_STYLES),
        "states": ["idle", "working", "success"],
        "labels": {"idle": "Idle", "working": "Working", "success": "Complete"},
        "style_labels": {name: f"Character {name.split('-')[-1]}" for name in _FALLBACK_STYLES},
    }


PRESETS = _load_presets()


def state_dir() -> Path:
    home = Path(os.environ.get("LAINTAS_HOME") or (Path.home() / ".laintas"))
    root = os.path.realpath(os.getcwd())
    key = hashlib.sha256(root.encode("utf-8")).hexdigest()[:16]
    directory = home / "app-state" / "com" / key
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    return directory


def avatar_file() -> Path:
    return state_dir() / "avatars.json"


def load_bindings() -> dict:
    path = avatar_file()
    if not path.is_file():
        return {"schema": 1, "agents": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": 1, "agents": {}}
    if not isinstance(data, dict):
        return {"schema": 1, "agents": {}}
    agents = data.get("agents")
    if not isinstance(agents, dict):
        agents = {}
    return {"schema": 1, "agents": agents}


def save_bindings(data: dict) -> None:
    path = avatar_file()
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps({"schema": 1, "agents": data.get("agents") or {}},
                         indent=2, ensure_ascii=False) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def default_style_for(agent_id: str) -> str:
    styles = list(PRESETS.get("styles") or _FALLBACK_STYLES)
    if agent_id in _STYLE_DEFAULTS and _STYLE_DEFAULTS[agent_id] in styles:
        return _STYLE_DEFAULTS[agent_id]
    if not styles:
        return "char-1"
    digest = int(hashlib.sha256(agent_id.encode("utf-8")).hexdigest()[:8], 16)
    return styles[digest % len(styles)]


def binding_for(agent_id: str, bindings: dict) -> dict:
    record = (bindings.get("agents") or {}).get(agent_id)
    if not isinstance(record, dict):
        record = {}
    style = str(record.get("style") or default_style_for(agent_id))
    styles = set(PRESETS.get("styles") or _FALLBACK_STYLES)
    if style not in styles:
        style = default_style_for(agent_id)
    states = record.get("states") if isinstance(record.get("states"), dict) else {}
    resolved = {}
    for name in ("idle", "working", "success"):
        value = states.get(name) or f"preset:{style}/{name}"
        resolved[name] = value
    return {
        "source": record.get("source") or "preset",
        "style": style,
        "states": resolved,
    }


def assign_style(agent_id: str, style: str) -> dict:
    styles = list(PRESETS.get("styles") or _FALLBACK_STYLES)
    if style not in styles:
        raise ValueError(f"unknown style '{style}'")
    agent_id = str(agent_id or "").strip()
    if not agent_id:
        raise ValueError("missing agent id")
    data = load_bindings()
    data["agents"][agent_id] = {
        "source": "preset",
        "style": style,
        "states": {
            "idle": f"preset:{style}/idle",
            "working": f"preset:{style}/working",
            "success": f"preset:{style}/success",
        },
        "updated_at": time.time(),
    }
    save_bindings(data)
    return binding_for(agent_id, data)


# ── presentation status (Complete is a brief latch, then Idle) ─────────

_status_lock = threading.Lock()
_last_raw: dict[str, str] = {}
_complete_until: dict[str, float] = {}
_working_since: dict[str, float] = {}


def _is_working(raw: str, busy: bool) -> bool:
    return bool(busy or raw in _WORKING_RAW)


def mark_working(agent_id: str) -> None:
    """Optimistic Working as soon as a chat is accepted by the host."""
    if not agent_id:
        return
    now = time.time()
    with _status_lock:
        _last_raw[agent_id] = "thinking"
        _working_since[agent_id] = now
        _complete_until.pop(agent_id, None)


def present_status(agent_id: str, raw: str, busy: bool) -> str:
    """Map AgentInfo.status onto the three portrait states.

    Idle: idle, error, aborted (and waiting is not idle — see _WORKING_RAW).
    Working: queued, running, thinking, waiting, or an active assignment.
    Complete: a brief latch after a working agent reaches idle or done,
    then back to Idle. Errors and aborts skip Complete.
    """
    raw = (raw or "idle").lower()
    now = time.time()
    with _status_lock:
        previous = _last_raw.get(agent_id)
        _last_raw[agent_id] = raw
        if _is_working(raw, busy):
            _complete_until.pop(agent_id, None)
            _working_since.setdefault(agent_id, now)
            return "working"
        started = _working_since.pop(agent_id, None)
        if raw in {"error", "aborted"}:
            _complete_until.pop(agent_id, None)
            if started and (now - started) < WORKING_MIN_SECONDS:
                _working_since[agent_id] = started
                _last_raw[agent_id] = previous or "thinking"
                return "working"
            return "idle"
        if raw == "done" or ((previous in _WORKING_RAW or started) and raw == "idle"):
            _complete_until[agent_id] = now + COMPLETE_HOLD_SECONDS
        until = _complete_until.get(agent_id, 0)
        if until > now:
            return "success"
        _complete_until.pop(agent_id, None)
        return "idle"


# ── bridges and sessions ────────────────────────────────────────────────

def app_bridge_config() -> dict:
    return {
        "name": os.environ.get("LAINTAS_APP_NAME") or "com",
        "url": (os.environ.get("LAINTAS_APP_BRIDGE_URL") or "").rstrip("/"),
        "token": os.environ.get("LAINTAS_APP_TOKEN") or "",
        "agent_id": os.environ.get("LAINTAS_APP_AGENT_ID") or "",
    }


def host_bridge_config() -> dict:
    return {
        "url": (os.environ.get("LAINTAS_HOST_BRIDGE_URL") or "").rstrip("/"),
        "token": os.environ.get("LAINTAS_HOST_BRIDGE_TOKEN") or "",
        "agent_id": os.environ.get("LAINTAS_HOST_BRIDGE_AGENT_ID") or "primary",
    }


_session_lock = threading.Lock()
_current_session = _HOST_SESSION
_user_sessions: dict[str, dict] = {}
_app_event_since = 0
_RESERVED_SESSION_IDS = frozenset({"host", "primary", "term0", "current", "here"})


def current_session_id() -> str:
    with _session_lock:
        return _current_session


def membership_file() -> Path:
    return state_dir() / "sessions.json"


def load_memberships() -> dict:
    path = membership_file()
    if not path.is_file():
        return {"schema": 1, "sessions": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"schema": 1, "sessions": {}}
    sessions = data.get("sessions") if isinstance(data, dict) else None
    if not isinstance(sessions, dict):
        sessions = {}
    return {"schema": 1, "sessions": sessions}


def save_memberships(data: dict) -> None:
    path = membership_file()
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps({"schema": 1, "sessions": data.get("sessions") or {}},
                         indent=2, ensure_ascii=False) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def get_membership(session_id: str) -> dict | None:
    record = (load_memberships().get("sessions") or {}).get(session_id)
    return dict(record) if isinstance(record, dict) else None


def _target_config(session_id: str | None = None) -> dict:
    sid = session_id or current_session_id()
    member = get_membership(sid)
    if sid == _HOST_SESSION or member is not None:
        cfg = host_bridge_config()
        cfg["kind"] = "members" if member is not None else "host"
        cfg["session"] = sid
        if member is not None:
            ids = [str(item) for item in (member.get("agent_ids") or []) if str(item).strip()]
            cfg["agent_ids"] = ids
            cfg["agent_id"] = "primary" if (not ids or "primary" in ids) else ids[0]
        return cfg
    with _session_lock:
        record = dict(_user_sessions.get(sid) or {})
    record["kind"] = "user"
    record["session"] = sid
    return record


def _http_request(url: str, token: str, method: str, path: str,
                  body: dict | None = None, timeout: float = 20.0) -> tuple[int, object]:
    if not url or not token:
        return 503, {"error": "bridge is not configured"}
    target = url.rstrip("/") + path
    data = None
    headers = {"Authorization": f"token {token}"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(target, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            status = response.status
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        status = exc.code
    except urllib.error.URLError as exc:
        return 502, {"error": f"bridge unreachable: {exc.reason}"}
    if not raw:
        return status, {}
    try:
        return status, json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, {"error": "bridge returned non-JSON",
                        "text": raw[:500].decode("utf-8", "replace")}


def _bridge_request(method: str, path: str, body: dict | None = None,
                    timeout: float = 20.0, session_id: str | None = None) -> tuple[int, object]:
    cfg = _target_config(session_id)
    return _http_request(cfg.get("url") or "", cfg.get("token") or "",
                         method, path, body, timeout)


def _app_request(method: str, path: str, body: dict | None = None,
                 timeout: float = 20.0) -> tuple[int, object]:
    cfg = app_bridge_config()
    return _http_request(cfg["url"], cfg["token"], method, path, body, timeout)


def _wait_final(agent_id: str, req_id: str, timeout: float = 30.0) -> tuple[int, object]:
    global _app_event_since
    quoted = urllib.parse.quote(agent_id, safe="")
    deadline = time.time() + timeout
    since = _app_event_since
    while time.time() < deadline:
        status, body = _app_request("GET", f"/api/agents/{quoted}/updates?since={since}")
        if status >= 300 or not isinstance(body, dict):
            time.sleep(0.15)
            continue
        since = int(body.get("seq") or since)
        _app_event_since = since
        for event in body.get("events") or []:
            if event.get("reqId") != req_id:
                continue
            if event.get("type") != "final":
                continue
            meta = event.get("meta") or {}
            summary = meta.get("summary") or event.get("content") or ""
            if meta.get("status") != "success":
                return 502, {"error": summary or "session request failed"}
            if isinstance(summary, str) and summary.lstrip().startswith(("{", "[")):
                try:
                    return 200, json.loads(summary)
                except ValueError:
                    pass
            return 200, {"result": summary}
        time.sleep(0.15)
    return 504, {"error": "timed out waiting for the session API"}


def call_session_kind(kind: str, payload: dict | None = None,
                      timeout: float = 90.0) -> tuple[int, object]:
    cfg = app_bridge_config()
    if not cfg["url"] or not cfg["token"] or not cfg["agent_id"]:
        return 503, {"error": "application session APIs are not configured"}
    req_id = f"com-session-{secrets.token_hex(8)}"
    status, payload_ack = _app_request(
        "POST",
        f"/api/agents/{urllib.parse.quote(cfg['agent_id'], safe='')}/send",
        {"kind": kind, "reqId": req_id, "payload": payload or {}},
        timeout=20.0,
    )
    if status >= 300 or not isinstance(payload_ack, dict) or not payload_ack.get("ok"):
        return status, payload_ack if isinstance(payload_ack, dict) else {"error": "session request failed"}
    return _wait_final(cfg["agent_id"], payload_ack.get("reqId") or req_id, timeout=timeout)


def _is_nested_proxy_id(agent_id: str) -> bool:
    return "/" in str(agent_id or "")


def talk_targets_file() -> Path:
    return state_dir() / "talk.json"


def load_talk_targets() -> dict:
    path = talk_targets_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_talk_target(session_id: str, agent_id: str) -> None:
    path = talk_targets_file()
    data = load_talk_targets()
    data[str(session_id)] = str(agent_id)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def set_talk_target(agent_id: str) -> tuple[int, object]:
    agent_id = str(agent_id or "").strip()
    if not agent_id or _is_nested_proxy_id(agent_id):
        return 400, {"error": "talk to a parent-team agent, not a nested CLI identity"}
    cfg = _target_config()
    members = cfg.get("agent_ids")
    if isinstance(members, list) and members and agent_id not in [str(item) for item in members]:
        return 400, {"error": "that teammate is not in this session"}
    save_talk_target(current_session_id(), agent_id)
    return 200, {"ok": True, "chat_agent_id": agent_id, "session": current_session_id()}


def chat_agent_id(cfg: dict | None = None) -> str:
    cfg = cfg or _target_config()
    members = cfg.get("agent_ids")
    if isinstance(members, list):
        members = [str(item) for item in members if str(item).strip() and not _is_nested_proxy_id(item)]
    else:
        members = None
    wanted = str(load_talk_targets().get(str(cfg.get("session") or current_session_id())) or "").strip()
    if wanted and not _is_nested_proxy_id(wanted):
        if members is None or wanted in members:
            return wanted
    if members:
        if "primary" in members:
            return "primary"
        return str(members[0])
    return str(cfg.get("agent_id") or "primary")



def list_roles() -> list[dict]:
    options = list_hire_options()
    return options.get("roles") or []


def list_hire_options() -> dict:
    try:
        status, body = _bridge_request("GET", "/api/local-hire-options", timeout=20.0)
        if status == 200 and isinstance(body, dict):
            return body
    except Exception:
        pass
    try:
        status, body = _bridge_request("GET", "/api/local-roles", timeout=8.0)
        roles = body.get("roles") if status == 200 and isinstance(body, dict) else None
    except Exception:
        roles = None
    if not roles:
        try:
            import agent_roles
            roles = [{
                "id": role.name,
                "name": role.name,
                "title": (role.name or "").replace("-", " ").title(),
                "description": getattr(role, "description", "") or "",
                "allowed_tools": list(getattr(role, "allowed_tools", None) or []),
                "tool_mode_default": "role" if getattr(role, "allowed_tools", None) else "snapshot",
            } for role in agent_roles.list_roles()]
            roles = [{
                "id": "", "name": "general", "title": "General Agent",
                "description": "General-purpose autonomous employee",
                "allowed_tools": [], "tool_mode_default": "snapshot",
            }] + roles
        except Exception:
            roles = []
    return {
        "roles": roles or [],
        "tools": [],
        "models": [],
        "terminals": [],
        "home_terminal": "term0",
        "defaults": {"profile": "", "tools": "snapshot", "model": "", "terminal": ""},
    }


def hire_agent(body: dict) -> tuple[int, object]:
    return _bridge_request("POST", "/api/local-hire", body or {}, timeout=30.0)


def create_terminal(body: dict) -> tuple[int, object]:
    return _bridge_request("POST", "/api/local-term", body or {}, timeout=30.0)


def send_terminal_input(body: dict) -> tuple[int, object]:
    sid = current_session_id()
    data = dict(body or {})
    if data.pop("session", sid) != sid:
        return 409, {"error": "Terminal session changed"}
    return _bridge_request("POST", "/api/local-terminal-input", data, timeout=15.0, session_id=sid)


def get_agent_settings(agent_id: str) -> tuple[int, object]:
    quoted = urllib.parse.quote(agent_id, safe="")
    return _bridge_request("GET", f"/api/agents/{quoted}/settings")


def update_agent(body: dict) -> tuple[int, object]:
    return _bridge_request("POST", "/api/local-agent-update", body or {}, timeout=30.0)


def station_agent(body: dict) -> tuple[int, object]:
    return _bridge_request("POST", "/api/local-station", body or {}, timeout=30.0)


def list_modes() -> tuple[int, object]:
    return _bridge_request("GET", "/api/local-modes")


def set_mode(body: dict) -> tuple[int, object]:
    return _bridge_request("POST", "/api/local-modes", body or {})


def list_messages() -> tuple[int, object]:
    return _bridge_request("GET", "/api/local-messages")


def act_message(body: dict) -> tuple[int, object]:
    return _bridge_request("POST", "/api/local-messages", body or {})


def list_approvals() -> tuple[int, object]:
    return _bridge_request("GET", "/api/local-approvals")


def send_approval(body: dict) -> tuple[int, object]:
    cfg = _target_config()
    agent_id = chat_agent_id(cfg) or cfg.get("agent_id") or "primary"
    req_id = f"com-appr-{secrets.token_hex(8)}"
    payload = {
        "targetReqId": body.get("targetReqId") or body.get("target") or "",
        "decision": body.get("decision") or "reject",
        "feedback": body.get("feedback") or "",
    }
    status, result = _bridge_request(
        "POST", f"/api/agents/{urllib.parse.quote(agent_id, safe='')}/send",
        {"kind": "approval-response", "reqId": req_id, "payload": payload},
    )
    if isinstance(result, dict) and result.get("ok"):
        result["reqId"] = result.get("reqId") or req_id
    return status, result


def appearance_file() -> Path:
    return state_dir() / "appearance.json"


def load_appearance() -> dict:
    path = appearance_file()
    theme = "light"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                theme = str(data.get("theme") or "light").strip().lower()
        except (OSError, ValueError):
            theme = "light"
    if theme not in {"light", "dark"}:
        theme = "light"
    return {"theme": theme}


def save_appearance(theme: str) -> dict:
    theme = str(theme or "light").strip().lower()
    if theme not in {"light", "dark"}:
        raise ValueError("theme must be light or dark")
    record = {"theme": theme}
    path = appearance_file()
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)
    return record


def send_chat(message: str) -> tuple[int, object]:
    cfg = _target_config()
    agent_id = chat_agent_id(cfg)
    if not agent_id:
        return 503, {"error": "bridge agent id is missing"}
    req_id = f"com-{secrets.token_hex(8)}"
    status, payload = _bridge_request(
        "POST", f"/api/agents/{urllib.parse.quote(agent_id, safe='')}/send",
        {"kind": "chat", "reqId": req_id, "payload": {"message": message}},
    )
    if isinstance(payload, dict) and payload.get("ok"):
        payload["reqId"] = payload.get("reqId") or req_id
        payload["agent_id"] = agent_id
        mark_working(agent_id)
    return status, payload


def poll_updates(since: int) -> tuple[int, object]:
    cfg = _target_config()
    agent_id = cfg.get("agent_id") or ""
    if not agent_id:
        return 503, {"error": "bridge agent id is missing"}
    path = f"/api/agents/{urllib.parse.quote(agent_id, safe='')}/updates?since={int(since)}"
    return _bridge_request("GET", path)


def read_snapshot(name: str, session: str | None = None) -> tuple[int, object]:
    sid = current_session_id()
    if session is not None and session != sid:
        return 409, {"error": "Terminal session changed"}
    quoted = urllib.parse.quote(name, safe="")
    status, body = _bridge_request(
        "GET", f"/api/local-terminal-snapshot?name={quoted}", session_id=sid)
    if status == 404:
        # Host or session bridges without the direct snapshot route.
        return status, body if isinstance(body, dict) else {"error": "snapshot failed"}
    return status, body


def list_sessions_view() -> dict:
    host = host_bridge_config()
    app = app_bridge_config()
    current = current_session_id()
    sessions = [{
        "id": _HOST_SESSION,
        "kind": "host",
        "title": "Host",
        "description": "The parent CLI team: primary, scout, foreman, and hired agents.",
        "agent_ids": None,
        "alive": bool(host["url"] and host["token"]),
        "current": current == _HOST_SESSION,
        "closeable": False,
    }]
    for record in (load_memberships().get("sessions") or {}).values():
        if not isinstance(record, dict) or not record.get("id"):
            continue
        ids = [str(item) for item in (record.get("agent_ids") or []) if str(item).strip()]
        sessions.append({
            "id": record["id"],
            "kind": "members",
            "title": record.get("title") or record["id"],
            "description": "Host teammates: " + (", ".join(ids) if ids else "none") + ".",
            "agent_ids": ids,
            "alive": True,
            "current": current == record["id"],
            "closeable": True,
        })
    max_sessions = None
    status, body = call_session_kind("session-list", {}, timeout=20.0)
    if status == 200 and isinstance(body, dict):
        max_sessions = body.get("max")
        for item in body.get("sessions") or []:
            if not isinstance(item, dict):
                continue
            user = str(item.get("user") or "").strip()
            if not user:
                continue
            sessions.append({
                "id": user,
                "kind": "user",
                "title": user,
                "description": "An isolated application session.",
                "alive": bool(item.get("alive", True)),
                "current": current == user,
                "closeable": True,
            })
    elif status != 503:
        # Surface a failure only when the app bridge is present but unhappy.
        pass
    available = []
    status_roster, roster = _http_request(
        host["url"], host["token"], "GET", "/api/local-roster", timeout=8.0) if host["url"] and host["token"] else (503, {})
    if status_roster == 200 and isinstance(roster, dict):
        for agent in roster.get("agents") or []:
            if not isinstance(agent, dict) or not agent.get("id"):
                continue
            if _is_nested_proxy_id(agent["id"]) or agent.get("remote_terminal") or agent.get("remote_agent"):
                continue
            available.append({
                "id": agent["id"],
                "name": agent.get("name") or agent["id"],
                "title": agent.get("title") or "",
            })
    return {
        "current": current,
        "sessions": sessions,
        "max": max_sessions,
        "available_agents": available,
        "host_configured": bool(host["url"] and host["token"]),
        "app_configured": bool(app["url"] and app["token"] and app["agent_id"]),
    }


def open_user_session(user: str, *, switch: bool = True) -> tuple[int, object]:
    if not USER_ID_RE.fullmatch(user) or user in {"primary", "term0", "host", "current"}:
        return 400, {"error": "user must match [A-Za-z0-9._-]{1,64} and not be a reserved name"}
    status, body = call_session_kind("session-open", {"user": user}, timeout=90.0)
    if status != 200 or not isinstance(body, dict):
        return status, body if isinstance(body, dict) else {"error": "session-open failed"}
    record = {
        "url": (body.get("url") or "").rstrip("/"),
        "token": body.get("token") or "",
        "agent_id": body.get("agentId") or body.get("agent_id") or "",
        "persistent": bool(body.get("persistent")),
        "user": user,
    }
    if not record["url"] or not record["token"] or not record["agent_id"]:
        return 502, {"error": "session-open did not return a complete bridge"}
    with _session_lock:
        _user_sessions[user] = record
        if switch:
            global _current_session
            _current_session = user
    return 200, {"ok": True, "session": user, "current": current_session_id(),
                 "persistent": record["persistent"]}


def close_user_session(user: str) -> tuple[int, object]:
    if not USER_ID_RE.fullmatch(user):
        return 400, {"error": "invalid user"}
    status, body = call_session_kind("session-close", {"user": user}, timeout=30.0)
    with _session_lock:
        _user_sessions.pop(user, None)
        global _current_session
        if _current_session == user:
            _current_session = _HOST_SESSION
    if status != 200:
        return status, body if isinstance(body, dict) else {"error": "session-close failed"}
    return 200, {"ok": True, "user": user, "closed": (body or {}).get("closed", True),
                 "current": current_session_id()}


def open_member_session(session_id: str, agent_ids, title: str | None = None) -> tuple[int, object]:
    session_id = str(session_id or "").strip()
    if not USER_ID_RE.fullmatch(session_id) or session_id in _RESERVED_SESSION_IDS:
        return 400, {"error": "session id must match [A-Za-z0-9._-]{1,64} and not be a reserved name"}
    if not isinstance(agent_ids, list):
        return 400, {"error": "agent_ids must be a list of existing host agent ids"}
    ids = []
    for item in agent_ids:
        name = str(item or "").strip()
        if not name or name in ids or _is_nested_proxy_id(name):
            continue
        ids.append(name)
    if not ids:
        return 400, {"error": "choose at least one existing host agent"}
    data = load_memberships()
    data["sessions"][session_id] = {
        "id": session_id,
        "title": (title or session_id).strip() or session_id,
        "agent_ids": ids,
        "updated_at": time.time(),
    }
    save_memberships(data)
    with _session_lock:
        global _current_session
        _current_session = session_id
    return 200, {"ok": True, "session": session_id, "current": session_id, "agent_ids": ids}


def close_member_session(session_id: str) -> tuple[int, object]:
    data = load_memberships()
    if session_id not in (data.get("sessions") or {}):
        return 404, {"error": "unknown session"}
    data["sessions"].pop(session_id, None)
    save_memberships(data)
    with _session_lock:
        global _current_session
        if _current_session == session_id:
            _current_session = _HOST_SESSION
    return 200, {"ok": True, "session": session_id, "closed": True, "current": current_session_id()}


def switch_session(session_id: str) -> tuple[int, object]:
    if session_id == _HOST_SESSION:
        with _session_lock:
            global _current_session
            _current_session = _HOST_SESSION
        return 200, {"ok": True, "current": _HOST_SESSION}
    if get_membership(session_id) is not None:
        with _session_lock:
            _current_session = session_id
        return 200, {"ok": True, "current": session_id}
    if session_id in _user_sessions:
        with _session_lock:
            _current_session = session_id
        return 200, {"ok": True, "current": session_id}
    # Credentials are not persisted in this process; opening is idempotent.
    return open_user_session(session_id, switch=True)


# ── HTTP ────────────────────────────────────────────────────────────────

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class ReusableThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True


_control_token: str = ""
_active_server: ThreadingHTTPServer | None = None


def control_file() -> Path:
    home = Path(os.environ.get("LAINTAS_HOME") or (Path.home() / ".laintas"))
    directory = home / "app-state" / "com"
    directory.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    return directory / "server-control.json"


def _save_control(token: str, host: str, port: int) -> None:
    path = control_file()
    tmp = path.with_suffix(".json.tmp")
    payload = json.dumps({
        "pid": os.getpid(),
        "token": token,
        "host": host,
        "port": int(port),
        "updated_at": time.time(),
    }, indent=2) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _clear_control(token: str) -> None:
    path = control_file()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("token") == token:
        try:
            path.unlink()
        except OSError:
            pass


def _request_existing_shutdown(host: str, port: int) -> bool:
    path = control_file()
    if not path.is_file():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):
        return False
    token = str(data.get("token") or "")
    if not token or data.get("host") != host or int(data.get("port") or 0) != int(port):
        return False
    status, _body = _http_request(
        f"http://{host}:{port}", token, "POST", "/api/control/shutdown", {}, timeout=2.0)
    return status == 200


_MAX_BODY_BYTES = 2 * 1024 * 1024
_SESSION_COOKIE = "laintas_com_token"


class Handler(BaseHTTPRequestHandler):
    server_version = "com/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _allowed_hosts(self) -> set[str]:
        hosts = {"127.0.0.1", "localhost", "::1", "[::1]"}
        if HOST and HOST not in ("0.0.0.0", "::"):
            hosts.add(HOST.lower())
        return hosts

    def _server_port(self) -> int:
        try:
            return int(self.server.server_address[1])
        except Exception:
            return int(PORT)

    def _trusted_host(self) -> bool:
        raw_host = (self.headers.get("Host") or "").strip().lower()
        if not raw_host:
            return True
        if raw_host.startswith("["):
            host = raw_host.split("]", 1)[0] + "]"
        else:
            host = raw_host.split(":", 1)[0]
        if host in self._allowed_hosts():
            return True
        self._json(421, {"error": "host not allowed"})
        return False

    def _same_origin(self) -> bool:
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("same-origin", "none"):
            return True
        if site in ("cross-site", "same-site"):
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        try:
            parsed = urlparse(origin)
        except ValueError:
            return False
        host = (parsed.hostname or "").lower()
        if host not in self._allowed_hosts():
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return port == self._server_port()

    def _cookie(self, name: str) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def _authorized_post(self) -> bool:
        if not _control_token:
            return True
        header = self.headers.get("Authorization") or ""
        if header.startswith("token ") and secrets.compare_digest(header[6:].strip(), _control_token):
            return True
        if secrets.compare_digest(self._cookie(_SESSION_COOKIE), _control_token):
            return True
        return False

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
        if length <= 0 or length > _MAX_BODY_BYTES:
            return {}
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {}
        return data if isinstance(data, dict) else {}

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Allow", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:
        if not self._trusted_host():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if path.startswith("/api/") and not self._same_origin():
            return self._json(403, {"error": "cross-site request refused"})
        if path == "/api/health":
            app = app_bridge_config()
            host = host_bridge_config()
            return self._json(200, {
                "ok": True,
                "app": app["name"],
                "bridge": bool(app["url"] and app["token"]),
                "host_bridge": bool(host["url"] and host["token"]),
                "session": current_session_id(),
                "url": f"http://{HOST}:{PORT}",
                "capabilities": ["talk_to", "terminal_input"],
            })
        if path == "/api/bootstrap":
            return self._json(200, self._bootstrap())
        if path == "/api/roster":
            return self._roster()
        if path == "/api/transcript":
            return self._transcript()
        if path == "/api/sessions":
            return self._json(200, list_sessions_view())
        if path == "/api/updates":
            qs = parse_qs(parsed.query)
            try:
                since = int((qs.get("since") or ["0"])[0])
            except ValueError:
                since = 0
            status, body = poll_updates(since)
            return self._json(status, body)
        if path == "/api/presets":
            return self._json(200, PRESETS)
        if path == "/api/roles":
            return self._json(200, {"roles": list_roles()})
        if path == "/api/appearance":
            return self._json(200, load_appearance())
        if path == "/api/modes":
            status, payload = list_modes()
            return self._json(status, payload)
        if path == "/api/messages":
            status, payload = list_messages()
            return self._json(status, payload)
        if path == "/api/approvals":
            status, payload = list_approvals()
            return self._json(status, payload)
        if path.startswith("/api/agents/") and path.endswith("/settings"):
            agent_id = path[len("/api/agents/"):-len("/settings")]
            status, payload = get_agent_settings(agent_id)
            return self._json(status, payload)
        if path == "/api/hire-options":
            return self._json(200, list_hire_options())
        if path.startswith("/api/terminals/") and path.endswith("/snapshot"):
            name = urllib.parse.unquote(path[len("/api/terminals/"):-len("/snapshot")])
            session = parse_qs(parsed.query).get("session", [None])[0]
            status, body = read_snapshot(name, session)
            return self._json(status, body)
        if path == "/api/talk-to":
            return self._json(200, {"chat_agent_id": chat_agent_id(), "session": current_session_id()})
        if path.startswith("/avatars/preset/"):
            return self._preset_asset(path[len("/avatars/preset/"):])
        if path in ("", "/"):
            path = "/index.html"
        return self._static(path)

    def do_POST(self) -> None:
        if not self._trusted_host():
            return
        if not self._same_origin():
            return self._json(403, {"error": "cross-site request refused"})
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return self._json(415, {"error": "Content-Type must be application/json"})
        parsed = urlparse(self.path)
        path = parsed.path
        if path != "/api/control/shutdown" and not self._authorized_post():
            return self._json(403, {"error": "unauthorized"})
        try:
            raw_len = int(self.headers.get("Content-Length", 0))
        except ValueError:
            raw_len = 0
        if raw_len > _MAX_BODY_BYTES:
            return self._json(413, {"error": "request body too large"})
        body = self._read_json()
        if path == "/api/chat":
            message = body.get("message")
            if not isinstance(message, str) or not message.strip():
                return self._json(400, {"error": "message must be a non-empty string"})
            status, payload = send_chat(message.strip())
            return self._json(status, payload)
        if path == "/api/agents":
            status, payload = hire_agent(body)
            return self._json(status, payload)
        if path == "/api/terminals":
            status, payload = create_terminal(body)
            return self._json(status, payload)
        if path == "/api/terminals/input":
            status, payload = send_terminal_input(body)
            return self._json(status, payload)
        if path == "/api/talk-to":
            status, payload = set_talk_target(str((body or {}).get("agent_id") or ""))
            return self._json(status, payload)
        if path == "/api/avatars/assign":
            agent_id = str(body.get("agent_id") or "").strip()
            style = str(body.get("style") or "").strip()
            try:
                record = assign_style(agent_id, style)
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"ok": True, "agent_id": agent_id, "binding": record})
        if path == "/api/sessions":
            if "agent_ids" in body:
                session_id = str(body.get("id") or body.get("title") or "").strip()
                status, payload = open_member_session(
                    session_id, body.get("agent_ids"), title=body.get("title"))
                return self._json(status, payload)
            user = str(body.get("user") or body.get("id") or "").strip()
            status, payload = open_user_session(user, switch=True)
            return self._json(status, payload)
        if path == "/api/sessions/switch":
            session_id = str(body.get("id") or body.get("user") or "").strip()
            if not session_id:
                return self._json(400, {"error": "id is required"})
            status, payload = switch_session(session_id)
            return self._json(status, payload)
        if path == "/api/appearance":
            try:
                record = save_appearance(body.get("theme"))
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"ok": True, **record})
        if path == "/api/modes":
            status, payload = set_mode(body)
            return self._json(status, payload)
        if path == "/api/messages":
            status, payload = act_message(body)
            return self._json(status, payload)
        if path == "/api/approval":
            status, payload = send_approval(body)
            return self._json(status, payload)
        if path == "/api/agents/update":
            status, payload = update_agent(body)
            return self._json(status, payload)
        if path == "/api/station":
            status, payload = station_agent(body)
            return self._json(status, payload)
        if path == "/api/sessions/close":
            user = str(body.get("user") or body.get("id") or "").strip()
            if not user or user == _HOST_SESSION:
                return self._json(400, {"error": "a closeable session id is required"})
            if get_membership(user) is not None:
                status, payload = close_member_session(user)
            else:
                status, payload = close_user_session(user)
            return self._json(status, payload)
        if path == "/api/control/shutdown":
            header = self.headers.get("Authorization") or ""
            expected = f"token {_control_token}"
            if not _control_token or not secrets.compare_digest(header, expected):
                return self._json(403, {"error": "unauthorized"})
            self._json(200, {"ok": True})
            srv = _active_server
            if srv is not None:
                threading.Thread(target=srv.shutdown, daemon=True).start()
            return
        self._json(404, {"error": "not found"})

    def _bootstrap(self) -> dict:
        app = app_bridge_config()
        host = host_bridge_config()
        return {
            "app": app["name"],
            "agent_id": host["agent_id"] or app["agent_id"],
            "session": current_session_id(),
            "host_bridge_configured": bool(host["url"] and host["token"]),
            "app_bridge_configured": bool(app["url"] and app["token"]),
            "presets": PRESETS,
            "appearance": load_appearance(),
        }

    def _decorate_roster(self, roster: dict) -> dict:
        bindings = load_bindings()
        cfg = _target_config()
        allowed = cfg.get("agent_ids")
        allowed_set = set(allowed) if isinstance(allowed, list) else None
        agents = []
        for agent in roster.get("agents") or []:
            if not isinstance(agent, dict):
                continue
            item = dict(agent)
            agent_id = str(item.get("id") or "")
            if _is_nested_proxy_id(agent_id) or item.get("remote_terminal") or item.get("remote_agent"):
                continue
            if allowed_set is not None and agent_id not in allowed_set:
                continue
            raw = str(item.get("status") or "idle")
            busy = bool(item.get("busy"))
            item["presentation"] = present_status(agent_id, raw, busy)
            item["avatar"] = binding_for(agent_id, bindings)
            agents.append(item)
        member_ids = {str(item.get("id") or "") for item in agents}
        terminals = []
        for term in roster.get("terminals") or []:
            if not isinstance(term, dict):
                continue
            kind = str(term.get("kind") or "shell")
            if kind == "app":
                continue
            if allowed_set is None:
                terminals.append(term)
                continue
            owner = str(term.get("stationed_agent_id") or "")
            if owner in member_ids or (term.get("name") == "term0" and "primary" in allowed_set):
                terminals.append(term)
        roster = dict(roster)
        roster["agents"] = agents
        roster["terminals"] = terminals
        roster["presets"] = PRESETS
        roster["session"] = current_session_id()
        roster["chat_agent_id"] = chat_agent_id(cfg)
        return roster

    def _roster(self) -> None:
        status, body = _bridge_request("GET", "/api/local-roster")
        if status == 200 and isinstance(body, dict):
            return self._json(200, self._decorate_roster(body))
        empty = {
            "app": "com",
            "source": "unavailable",
            "agents": [],
            "terminals": [],
            "error": (body or {}).get("error") if isinstance(body, dict)
            else "host roster is not available",
        }
        self._json(status if status >= 400 else 503, self._decorate_roster(empty))

    def _transcript(self) -> None:
        agent_id = chat_agent_id()
        quoted = urllib.parse.quote(agent_id, safe="")
        status, body = _bridge_request("GET", f"/api/local-transcript?agent_id={quoted}")
        if status == 200 and isinstance(body, dict):
            return self._json(status, body)
        self._json(status, body if isinstance(body, dict) else {"messages": []})

    def _preset_asset(self, rest: str) -> None:
        rest = rest.strip("/")
        for suffix in (".png", ".svg"):
            if rest.endswith(suffix):
                rest = rest[:-len(suffix)]
                break
        parts = rest.split("/")
        if len(parts) != 2:
            return self._json(404, {"error": "not found"})
        style, state = parts
        if style not in (PRESETS.get("styles") or []) or state not in ("idle", "working", "success"):
            return self._json(404, {"error": "not found"})
        preset_root = PRESET_DIR.resolve()
        for ext, mime in ((".png", "image/png"), (".svg", "image/svg+xml")):
            path = (PRESET_DIR / style / f"{state}{ext}").resolve()
            if path.is_relative_to(preset_root) and path.is_file():
                data = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Cache-Control", "public, max-age=86400")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        self._json(404, {"error": "not found"})

    def _static(self, path: str) -> None:
        if ".." in path or path.startswith("//"):
            self._json(404, {"error": "not found"})
            return
        relative = path.lstrip("/")
        static_root = STATIC.resolve()
        target = (STATIC / relative).resolve()
        if not target.is_relative_to(static_root) or not target.is_file():
            self._json(404, {"error": "not found"})
            return
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(target.suffix.lower(), "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        if _control_token and target.name == "index.html":
            self.send_header(
                "Set-Cookie",
                f"{_SESSION_COOKIE}={_control_token}; Path=/; SameSite=Strict; HttpOnly")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> int:
    global _control_token, _active_server
    if not STATIC.is_dir():
        print(f"com: static files missing at {STATIC}", file=sys.stderr)
        return 1
    app = app_bridge_config()
    host = host_bridge_config()
    server = None
    last_exc: OSError | None = None
    try:
        server = ReusableThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        last_exc = exc
        if _request_existing_shutdown(HOST, PORT):
            deadline = time.time() + 2.5
            while time.time() < deadline:
                time.sleep(0.1)
                try:
                    server = ReusableThreadingHTTPServer((HOST, PORT), Handler)
                    last_exc = None
                    break
                except OSError as retry_exc:
                    last_exc = retry_exc
    if server is None:
        print(f"com: could not bind {HOST}:{PORT}: {last_exc}", file=sys.stderr)
        return 1
    token = secrets.token_urlsafe(24)
    _control_token = token
    _active_server = server
    try:
        _save_control(token, HOST, PORT)
    except OSError:
        pass
    print(f"com listening on http://{HOST}:{PORT}", flush=True)
    if host["url"]:
        print(f"com host bridge {host['url']} agent {host['agent_id']}", flush=True)
    else:
        print("com: LAINTAS_HOST_BRIDGE_URL is not set; the visible team cannot be loaded from the parent CLI",
              flush=True)
    if app["url"]:
        print(f"com app bridge {app['url']} agent {app['agent_id']}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _active_server = None
        _control_token = ""
        _clear_control(token)
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
