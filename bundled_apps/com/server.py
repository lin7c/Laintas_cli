#!/usr/bin/env python3
"""com — local web server for the /app team session.

Talks to the host bridge from this process using LAINTAS_APP_TOKEN.
The browser only talks to this origin. Do not expose the operator token
to the page.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HOST = "127.0.0.1"
PORT = 8787
COMPLETE_HOLD_SECONDS = 4.0

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
PRESET_DIR = STATIC / "avatars"
PRESET_INDEX = PRESET_DIR / "presets.json"

_STYLE_DEFAULTS = {
    "primary": "ink",
    "conductor": "ink",
    "operator": "cedar",
    "explorer": "bloom",
    "reviewer": "tide",
}
_FALLBACK_STYLES = ("ink", "bloom", "cedar", "tide", "ember", "glen")
_BUSY = frozenset({"queued", "running", "thinking", "waiting"})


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
        return "ink"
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


def present_status(agent_id: str, raw: str, busy: bool) -> str:
    raw = (raw or "idle").lower()
    with _status_lock:
        previous = _last_raw.get(agent_id)
        _last_raw[agent_id] = raw
        if busy or raw in _BUSY:
            _complete_until.pop(agent_id, None)
            return "working"
        if raw in {"error", "aborted"}:
            _complete_until.pop(agent_id, None)
            return "idle"
        if previous in _BUSY and raw in {"idle", "done"}:
            _complete_until[agent_id] = time.time() + COMPLETE_HOLD_SECONDS
        until = _complete_until.get(agent_id, 0)
        if until > time.time():
            return "success"
        _complete_until.pop(agent_id, None)
        return "idle"


# ── bridge client ───────────────────────────────────────────────────────

def bridge_config() -> dict:
    return {
        "name": os.environ.get("LAINTAS_APP_NAME") or "com",
        "url": (os.environ.get("LAINTAS_APP_BRIDGE_URL") or "").rstrip("/"),
        "token": os.environ.get("LAINTAS_APP_TOKEN") or "",
        "agent_id": os.environ.get("LAINTAS_APP_AGENT_ID") or "",
    }


def _bridge_request(method: str, path: str, body: dict | None = None,
                    timeout: float = 20.0) -> tuple[int, object]:
    cfg = bridge_config()
    if not cfg["url"] or not cfg["token"]:
        return 503, {"error": "bridge is not configured"}
    url = cfg["url"] + path
    data = None
    headers = {"Authorization": f"token {cfg['token']}"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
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
        return status, {"error": "bridge returned non-JSON", "text": raw[:500].decode("utf-8", "replace")}


def send_chat(message: str) -> tuple[int, object]:
    cfg = bridge_config()
    agent_id = cfg["agent_id"]
    if not agent_id:
        return 503, {"error": "bridge agent id is missing"}
    req_id = f"com-{secrets.token_hex(8)}"
    status, payload = _bridge_request(
        "POST", f"/api/agents/{urllib.request.quote(agent_id, safe='')}/send",
        {"kind": "chat", "reqId": req_id, "payload": {"message": message}},
    )
    if isinstance(payload, dict) and payload.get("ok"):
        payload["reqId"] = payload.get("reqId") or req_id
    return status, payload


def poll_updates(since: int) -> tuple[int, object]:
    cfg = bridge_config()
    agent_id = cfg["agent_id"]
    if not agent_id:
        return 503, {"error": "bridge agent id is missing"}
    path = f"/api/agents/{urllib.request.quote(agent_id, safe='')}/updates?since={int(since)}"
    return _bridge_request("GET", path)


def query_snapshot(name: str) -> tuple[int, object]:
    cfg = bridge_config()
    agent_id = cfg["agent_id"]
    if not agent_id:
        return 503, {"error": "bridge agent id is missing"}
    req_id = f"com-snap-{secrets.token_hex(6)}"
    quoted = urllib.request.quote(agent_id, safe="")
    status, payload = _bridge_request(
        "POST", f"/api/agents/{quoted}/send",
        {"kind": "query", "reqId": req_id,
         "payload": {"what": "term-snapshot", "target": name}},
    )
    if status >= 300 or not isinstance(payload, dict) or not payload.get("ok"):
        return status, payload if isinstance(payload, dict) else {"error": "query failed"}
    deadline = time.time() + 8
    since = 0
    while time.time() < deadline:
        st, body = _bridge_request("GET", f"/api/agents/{quoted}/updates?since={since}")
        if st >= 300 or not isinstance(body, dict):
            time.sleep(0.15)
            continue
        since = int(body.get("seq") or since)
        for event in body.get("events") or []:
            if event.get("reqId") != req_id:
                continue
            if event.get("type") == "final":
                meta = event.get("meta") or {}
                if meta.get("status") == "success":
                    return 200, {"name": name, "data": meta.get("data")}
                return 502, {"error": meta.get("summary") or event.get("content") or "snapshot failed"}
        time.sleep(0.15)
    return 504, {"error": "timed out waiting for a terminal snapshot"}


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


class Handler(BaseHTTPRequestHandler):
    server_version = "com/1.0"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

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

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self.send_header("Allow", "GET, POST, OPTIONS")
        self.end_headers()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/api/health":
            cfg = bridge_config()
            return self._json(200, {
                "ok": True,
                "app": cfg["name"],
                "bridge": bool(cfg["url"] and cfg["token"]),
                "url": f"http://{HOST}:{PORT}",
            })
        if path == "/api/bootstrap":
            return self._json(200, self._bootstrap())
        if path == "/api/roster":
            return self._roster()
        if path == "/api/transcript":
            return self._forward("GET", "/api/local-transcript")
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
        if path.startswith("/api/terminals/") and path.endswith("/snapshot"):
            name = path[len("/api/terminals/"):-len("/snapshot")]
            status, body = query_snapshot(name)
            return self._json(status, body)
        if path.startswith("/avatars/preset/"):
            return self._preset_asset(path[len("/avatars/preset/"):])
        if path in ("", "/"):
            path = "/index.html"
        return self._static(path)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        body = self._read_json()
        if path == "/api/chat":
            message = body.get("message")
            if not isinstance(message, str) or not message.strip():
                return self._json(400, {"error": "message must be a non-empty string"})
            status, payload = send_chat(message.strip())
            return self._json(status, payload)
        if path == "/api/avatars/assign":
            agent_id = str(body.get("agent_id") or "").strip()
            style = str(body.get("style") or "").strip()
            try:
                record = assign_style(agent_id, style)
            except ValueError as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(200, {"ok": True, "agent_id": agent_id, "binding": record})
        self._json(404, {"error": "not found"})

    def _forward(self, method: str, bridge_path: str) -> None:
        status, body = _bridge_request(method, bridge_path)
        self._json(status, body)

    def _decorate_roster(self, roster: dict) -> dict:
        bindings = load_bindings()
        agents = []
        for agent in roster.get("agents") or []:
            if not isinstance(agent, dict):
                continue
            item = dict(agent)
            agent_id = str(item.get("id") or "")
            raw = str(item.get("status") or "idle")
            busy = bool(item.get("busy"))
            item["presentation"] = present_status(agent_id, raw, busy)
            item["avatar"] = binding_for(agent_id, bindings)
            agents.append(item)
        roster = dict(roster)
        roster["agents"] = agents
        roster["presets"] = PRESETS
        return roster

    def _roster(self) -> None:
        status, body = _bridge_request("GET", "/api/local-roster")
        if status == 200 and isinstance(body, dict):
            return self._json(200, self._decorate_roster(body))
        # Manifest-only fallback if the host has no roster route yet.
        if status in {404, 503, 502}:
            return self._json(200, self._decorate_roster(self._manifest_roster()))
        self._json(status, body if isinstance(body, dict) else {"error": "roster failed"})

    def _manifest_roster(self) -> dict:
        path = HERE.parent / "com.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        agents = [{
            "id": "primary",
            "name": "primary",
            "title": (data.get("agent") or {}).get("title") or "Conductor",
            "description": (data.get("agent") or {}).get("description") or "",
            "status": "idle",
            "role": "primary",
            "home_terminal": "term0",
            "deployment_terminal": "term0",
            "stationed_terminal": "term0",
            "busy": False,
        }]
        occupied = {}
        for spec in data.get("agents") or []:
            if not isinstance(spec, dict) or not spec.get("name"):
                continue
            terminal = spec.get("terminal")
            agents.append({
                "id": spec["name"],
                "name": spec["name"],
                "title": spec.get("title") or spec["name"],
                "description": spec.get("description") or "",
                "profile": spec.get("profile"),
                "status": "idle",
                "role": "pool",
                "home_terminal": terminal,
                "deployment_terminal": terminal,
                "stationed_terminal": terminal,
                "busy": False,
            })
            if terminal:
                occupied[terminal] = spec["name"]
        terminals = []
        for spec in data.get("terminals") or []:
            if not isinstance(spec, dict) or not spec.get("name"):
                continue
            terminals.append({
                "name": spec["name"],
                "command": spec.get("command") or "bash",
                "parent": "term0",
                "alive": False,
                "stationed_agent_id": occupied.get(spec["name"]),
                "last_cwd": None,
                "kind": "shell",
            })
        return {"app": "com", "agents": agents, "terminals": terminals, "source": "manifest"}

    def _bootstrap(self) -> dict:
        cfg = bridge_config()
        return {
            "app": cfg["name"],
            "agent_id": cfg["agent_id"],
            "bridge_configured": bool(cfg["url"] and cfg["token"]),
            "presets": PRESETS,
        }

    def _preset_asset(self, rest: str) -> None:
        # rest: style/state.svg or style/state
        rest = rest.strip("/")
        if rest.endswith(".svg"):
            rest = rest[:-4]
        parts = rest.split("/")
        if len(parts) != 2:
            return self._json(404, {"error": "not found"})
        style, state = parts
        if style not in (PRESETS.get("styles") or []) or state not in ("idle", "working", "success"):
            return self._json(404, {"error": "not found"})
        path = (PRESET_DIR / style / f"{state}.svg").resolve()
        if not str(path).startswith(str(PRESET_DIR.resolve())) or not path.is_file():
            return self._json(404, {"error": "not found"})
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml")
        self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _static(self, path: str) -> None:
        if ".." in path or path.startswith("//"):
            self._json(404, {"error": "not found"})
            return
        relative = path.lstrip("/")
        target = (STATIC / relative).resolve()
        if not str(target).startswith(str(STATIC.resolve())) or not target.is_file():
            self._json(404, {"error": "not found"})
            return
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(target.suffix.lower(), "application/octet-stream"))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def main() -> int:
    if not STATIC.is_dir():
        print(f"com: static files missing at {STATIC}", file=sys.stderr)
        return 1
    cfg = bridge_config()
    try:
        server = ThreadingHTTPServer((HOST, PORT), Handler)
    except OSError as exc:
        print(f"com: could not bind {HOST}:{PORT}: {exc}", file=sys.stderr)
        return 1
    print(f"com listening on http://{HOST}:{PORT}", flush=True)
    if cfg["url"]:
        print(f"com bridge {cfg['url']} agent {cfg['agent_id']}", flush=True)
    else:
        print("com: LAINTAS_APP_BRIDGE_URL is not set; UI will run with limited data", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
