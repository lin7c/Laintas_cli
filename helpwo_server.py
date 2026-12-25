"""Local gateway for /helpwo: serves Helpwow's static dist + a minimal
in-process API that bridges the frontend to the running laintas_cli.

Design:
- stdlib http.server (no Flask dependency).
- Binds 127.0.0.1 by default. Whether a machine should be reachable from the
  network is the operator's decision, not this server's, so `host` is settable
  — but the token is always required, and a non-loopback bind is reported for
  what it costs (browsers only grant File System Access, clipboard, microphone
  and Service Workers on a secure context: HTTPS, or localhost).
- Authentication follows Jupyter: the token arrives once in the URL, is
  exchanged for a cookie, and is not needed again. The frontend needs no
  change — its calls are same-origin with credentials already.
- Three API endpoints mirror Helpwow's gateway contract:
    GET  /api/agents                       - list registered agents
    POST /api/agents/<id>/send             - dispatch a message to the CLI
    GET  /api/agents/<id>/updates?since=N  - poll buffered events
- Static files served from the dist directory with path-traversal guard.
- Events are captured in-process by overriding AgentRegistry._do_post_events,
  so the existing _push_events / _push_final pipeline works unchanged.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import functools
import re
import time
import secrets
import shutil
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse, parse_qs, unquote, quote

# Default port: 2913 is the same port _detect_backend() probes, so when the
# local server is up the CLI auto-detects it as the backend.
DEFAULT_PORT = 2913

# ---------------------------------------------------------------------------
# Per-agent event buffer
# ---------------------------------------------------------------------------

_COOKIE_NAME = "laintas_helpwo_token"
_auth_token_value: Optional[str] = None
_bind_host: str = "127.0.0.1"
def _auth_token() -> str:
    """The token this server requires, or "" when explicitly disabled."""
    return _auth_token_value or ""


def _self_origin() -> str:
    """The origin this server actually answers on.

    These headers used to name http://127.0.0.1:<port> unconditionally, which
    was wrong the moment the server bound anywhere else or spoke TLS — it
    advertised an origin that was not the one the browser had loaded.
    """
    host = _bind_host if _bind_host not in ("0.0.0.0", "::") else "127.0.0.1"
    return f"http://{host}:{_server_port()}"


def _allowed_hosts() -> set:
    """Host names a request's Host/Origin header may carry.

    Loopback always, plus whatever the server was actually bound to. Binding
    to a routable address is the user's decision; refusing their own Host
    header afterwards would just look like a broken server.
    """
    hosts = {"127.0.0.1", "localhost", "[::1]", "::1"}
    if _bind_host and _bind_host not in ("0.0.0.0", "::"):
        hosts.add(_bind_host.lower())
    extra = os.environ.get("LAINTAS_HELPWO_HOSTS", "")
    for item in extra.replace(",", " ").split():
        if item.strip():
            hosts.add(item.strip().lower())
    return hosts


# RFC 6455's fixed handshake GUID. Verified against the worked example in the
# spec: key "dGhlIHNhbXBsZSBub25jZQ==" must accept as "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=".
_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
_WS_MAX_FRAME = 8 * 1024 * 1024


def _ws_accept_key(client_key: str) -> str:
    digest = hashlib.sha1((client_key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _ws_frame(payload: bytes, opcode: int = 0x2) -> bytes:
    """Encode one unfragmented server frame (server frames are never masked)."""
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header += length.to_bytes(2, "big")
    else:
        header.append(127)
        header += length.to_bytes(8, "big")
    return bytes(header) + payload


def _ws_read_exact(sock, count: int) -> bytes:
    """Read exactly count bytes, or return b"" if the peer went away."""
    chunks = bytearray()
    while len(chunks) < count:
        chunk = sock.recv(count - len(chunks))
        if not chunk:
            return b""
        chunks += chunk
    return bytes(chunks)


def _ws_unmask(payload: bytes, mask: bytes) -> bytes:
    """Fast RFC 6455 XOR unmasking without per-byte Python loop overhead."""
    n = len(payload)
    if not n:
        return b""
    repeated = (mask * ((n // 4) + 1))[:n]
    return (
        int.from_bytes(payload, "big") ^ int.from_bytes(repeated, "big")
    ).to_bytes(n, "big")


def _ws_read_raw_frame(sock) -> tuple[bool, int, bytes] | None:
    """Read one raw WebSocket frame. Returns (fin, opcode, unmasked_payload) or None."""
    head = _ws_read_exact(sock, 2)
    if len(head) < 2:
        return None
    fin = bool(head[0] & 0x80)
    opcode = head[0] & 0x0F
    masked = bool(head[1] & 0x80)
    length = head[1] & 0x7F
    if length == 126:
        raw = _ws_read_exact(sock, 2)
        if len(raw) < 2:
            return None
        length = int.from_bytes(raw, "big")
    elif length == 127:
        raw = _ws_read_exact(sock, 8)
        if len(raw) < 8:
            return None
        length = int.from_bytes(raw, "big")
    if length > _WS_MAX_FRAME or not masked:
        return None
    mask = _ws_read_exact(sock, 4)
    if len(mask) < 4:
        return None
    payload = _ws_read_exact(sock, length) if length else b""
    if length and len(payload) < length:
        return None
    return fin, opcode, _ws_unmask(payload, mask)


def _ws_read_frame(sock, send_fn=None) -> tuple[int, bytes] | None:
    """Read one logical client message, reassembling RFC 6455 fragmented frames.

    Client frames are always masked; an unmasked one or an oversized
    reassembled message is a protocol violation and closes the connection.
    """
    first = _ws_read_raw_frame(sock)
    if first is None:
        return None
    fin, opcode, payload = first
    if fin:
        return opcode, payload
    # Control frames (0x8..0xF) must never be fragmented per RFC 6455 §5.5.
    if opcode >= 0x8 or opcode == 0x0:
        return None
    chunks = bytearray(payload)
    writer = send_fn or sock.sendall
    while True:
        nxt = _ws_read_raw_frame(sock)
        if nxt is None:
            return None
        n_fin, n_op, n_payload = nxt
        if n_op == 0x8:  # close interleaved mid-message
            return n_op, n_payload
        if n_op in (0x9, 0xA):  # ping/pong interleaved mid-message
            if n_op == 0x9:
                try:
                    writer(_ws_frame(n_payload, opcode=0xA))
                except OSError:
                    return None
            continue
        if n_op != 0x0:
            return None
        if len(chunks) + len(n_payload) > _WS_MAX_FRAME:
            return None
        chunks += n_payload
        if n_fin:
            return opcode, bytes(chunks)


class _EventBuffer:
    """Thread-safe per-agent event store with monotonic sequence numbers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # agent_id -> list of (seq, event_dict)
        self._buffers: dict[str, list[tuple[int, dict]]] = {}
        # agent_id -> next seq
        self._seqs: dict[str, int] = {}
        # agent_id -> high-water mark (last seq returned to any poller)
        self._cursors: dict[str, int] = {}

    def append(self, agent_id: str, events: list[dict]) -> None:
        if not agent_id or not events:
            return
        with self._lock:
            buf = self._buffers.setdefault(agent_id, [])
            seq = self._seqs.get(agent_id, 0)
            for ev in events:
                seq += 1
                buf.append((seq, dict(ev)))
            self._seqs[agent_id] = seq

    def get_since(self, agent_id: str, since: int) -> tuple[list[dict], int]:
        """Return (events_with_seq_injected, current_high_seq)."""
        with self._lock:
            buf = self._buffers.get(agent_id, [])
            high = self._seqs.get(agent_id, 0)
            out: list[dict] = []
            for seq, ev in buf:
                if seq > since:
                    e = dict(ev)
                    e["seq"] = seq
                    out.append(e)
            return out, high

    def clear(self, agent_id: Optional[str] = None) -> None:
        with self._lock:
            if agent_id:
                self._buffers.pop(agent_id, None)
                self._seqs.pop(agent_id, None)
                self._cursors.pop(agent_id, None)
            else:
                self._buffers.clear()
                self._seqs.clear()
                self._cursors.clear()


# Module-level singleton (the HTTP handler is stateless across requests).
_event_buffer = _EventBuffer()


def install_event_intercept(agent_registry) -> None:
    """Route local-bridge request events into the in-process buffer.

    Patch ``_push_events`` rather than ``_do_post_events`` so offline mode
    works even when the CLI has no cloud ``agent_id`` (the normal method
    intentionally drops events before they reach ``_do_post_events`` in that
    state). Requests received from the local bridge are tracked explicitly;
    unrelated cloud requests keep using the original sender. This prevents a
    local /helpwo session from hijacking or duplicating an already-connected
    cloud agent's event stream.
    """
    if hasattr(agent_registry, "_orig_push_events_for_helpwo"):
        return
    orig = agent_registry._push_events

    def _local_push(events: list, req_id: str = None) -> None:
        if not events:
            return
        with _local_requests_lock:
            is_local = bool(req_id and req_id in _local_request_ids)
        if not is_local:
            orig(events, req_id=req_id)
            return

        prepared = []
        saw_final = False
        for raw in events:
            event = dict(raw)
            event.setdefault("reqId", req_id)
            event.setdefault("meta", {})
            prepared.append(event)
            saw_final = saw_final or event.get("type") == "final"
        _event_buffer.append(_effective_agent_id(agent_registry), prepared)
        if saw_final:
            with _local_requests_lock:
                _local_request_ids.discard(req_id)

    agent_registry._orig_push_events_for_helpwo = orig
    agent_registry._push_events = _local_push


def push_unsolicited(events: list) -> bool:
    """Deliver events nobody requested to the browser's update stream.

    Every other event this bridge carries answers a `reqId` the frontend sent.
    A CLI-initiated announcement — "the API contract changed, re-read it" — has
    no request to answer, and the normal path drops it: `_push_events` returns
    early when there is no cloud agent id, which is exactly the offline local
    mode this bridge exists to serve.

    Returns whether the events were buffered.
    """
    reg = _agent_registry()
    if reg is None or not events:
        return False
    prepared = []
    for raw in events:
        event = dict(raw)
        event.setdefault("meta", {})
        event.setdefault("reqId", None)
        prepared.append(event)
    _event_buffer.append(_effective_agent_id(reg), prepared)
    return True


def uninstall_event_intercept(agent_registry) -> None:
    """Restore the original event dispatcher."""
    orig = getattr(agent_registry, "_orig_push_events_for_helpwo", None)
    if orig is not None:
        agent_registry._push_events = orig
        del agent_registry._orig_push_events_for_helpwo


# ---------------------------------------------------------------------------
# Static file serving
# ---------------------------------------------------------------------------

_MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".wasm": "application/wasm",
    ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}

# Paths that look like files but should serve index.html (SPA routing).
_SPA_ROUTES = re.compile(r"^/(?!api/|assets/|favicon\.|icons\.|oauth-)")


def _resolve_dist_path(dist_dir: Path, path: str) -> Optional[Path]:
    """Resolve a URL path to a real file under dist_dir, safely.

    Returns None if the path escapes dist_dir or doesn't exist.
    """
    # Strip query, decode
    path = unquote(path.split("?")[0])
    if not path or path == "/":
        path = "/index.html"
    # Normalise: prevent path traversal
    candidate = (dist_dir / path.lstrip("/")).resolve()
    try:
        candidate.relative_to(dist_dir.resolve())
    except ValueError:
        return None  # escaped dist_dir
    if candidate.is_file():
        return candidate
    # SPA fallback: non-asset, non-api paths serve index.html
    if _SPA_ROUTES.match(path) and (dist_dir / "index.html").is_file():
        return (dist_dir / "index.html").resolve()
    return None


# ---------------------------------------------------------------------------
# HTTP request handler
# ---------------------------------------------------------------------------

def _serialized_local_access(function):
    @functools.wraps(function)
    def handle(self, body):
        import peer_coordination
        request = body if isinstance(body, dict) else {"path": body}
        source = _resolve_local_path(str(request.get("path") or ""), follow_leaf=False)
        filenames = [source] if source is not None else []
        if source is not None and request.get("newName"):
            target = _resolve_local_path(str(source.parent / str(request["newName"])),
                                         follow_leaf=False)
            if target is not None:
                filenames.append(target)
        if source is not None and "newParentPath" in request:
            parent = _resolve_local_path(str(request.get("newParentPath") or ""))
            if parent is not None:
                filenames.append(parent / source.name)
        try:
            with peer_coordination.write_guard(*filenames):
                return function(self, body)
        except OSError as exc:
            self._json(500, {"error": str(exc)})
    return handle


class _HelpwoHandler(BaseHTTPRequestHandler):
    """Handles API + static file requests for /helpwo.

    The handler accesses module-level globals (_event_buffer, _agent_registry,
    _dist_dir) set by start_server().  This avoids per-instance state since
    BaseHTTPRequestHandler instantiates a new object per request.
    """

    # Quieter logging - the default writes every request to stderr.
    def log_message(self, fmt, *args):  # noqa: A003
        pass

    # -- helpers --

    def _json(self, status: int, body: Any) -> None:
        data = json.dumps(body, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        # CORS headers so the browser's same-origin policy is satisfied
        # (all requests are localhost, but be explicit).
        self.send_header("Access-Control-Allow-Origin", _self_origin())
        self.send_header("Access-Control-Allow-Credentials", "true")
        self._emit_auth_cookie()
        self.end_headers()
        self.wfile.write(data)

    def _emit_auth_cookie(self) -> None:
        """Emit the Set-Cookie queued by a successful ?token= exchange."""
        pending = getattr(self, "_pending_cookie", "")
        if pending:
            self.send_header("Set-Cookie", pending)
            self._pending_cookie = ""

    def _trusted_host(self) -> bool:
        """Reject DNS-rebinding requests before they reach loopback APIs."""
        host = (self.headers.get("Host") or "").split(":", 1)[0].strip().lower()
        if host in _allowed_hosts():
            return True
        self._json(421, {"error": "local Helpwow bridge: host not allowed"})
        return False

    # -- authentication (Jupyter's model) --
    #
    # The token arrives once in the URL, is exchanged for a cookie, and is not
    # needed again. The browser carries the cookie on its own, so the Helpwow
    # frontend needs no change: every one of its /api calls is already
    # same-origin with credentials: 'include'.
    #
    # Before this there was no authentication at all — any process on the
    # machine could drive the bridge, and any web page could POST to it.

    def _cookie(self, name: str) -> str:
        raw = self.headers.get("Cookie") or ""
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
        return ""

    def _authenticated(self, query: dict) -> bool:
        token = _auth_token()
        if not token:
            return True  # token disabled explicitly
        if hmac.compare_digest(self._cookie(_COOKIE_NAME), token):
            return True
        supplied = (query.get("token") or [""])[0]
        if supplied and hmac.compare_digest(supplied, token):
            self._set_auth_cookie(token)
            return True
        header = (self.headers.get("Authorization") or "")
        if header.startswith("token ") and hmac.compare_digest(header[6:].strip(), token):
            return True
        return False

    def _set_auth_cookie(self, token: str) -> None:
        # Marked for the rest of this response cycle; _json/_static emit it.
        self._pending_cookie = (
            f"{_COOKIE_NAME}={token}; Path=/; SameSite=Strict; HttpOnly; Max-Age=31536000"
        )

    def _require_auth(self, parsed) -> bool:
        if self._authenticated(parse_qs(parsed.query)):
            return True
        self._json(403, {
            "error": "authentication required",
            "detail": (
                "open the Bridge login URL printed by /app start, which carries ?token=; "
                "API clients must send Authorization: token <LAINTAS_APP_TOKEN>"
                if _app_profile is not None else
                "open the URL printed by /helpwo, which carries ?token=; "
                "API clients may send Authorization: token <token>"
            ),
        })
        return False

    def _same_origin(self) -> bool:
        """Reject cross-site state changes without needing frontend cooperation.

        Two independent checks, either of which is enough:
          - Sec-Fetch-Site, which the browser sets and a page cannot forge;
          - Origin, matched against this server's own origins.

        This replaces Jupyter's _xsrf header, which would require the frontend
        to send something it does not send today.
        """
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site in ("same-origin", "none"):
            return True
        if site in ("cross-site", "same-site"):
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True  # non-browser client (curl, the CLI itself)
        try:
            parsed = urlparse(origin)
        except ValueError:
            return False
        host = (parsed.hostname or "").lower()
        if host not in _allowed_hosts():
            return False
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return port == _server_port()

    def _guard_write(self, parsed) -> bool:
        """Everything a state-changing request must satisfy.

        The Content-Type check is load-bearing, not cosmetic: without it a
        cross-site form post of text/plain is a "simple request", skips the
        CORS preflight entirely, and reaches /api/local-fs/write. Requiring
        JSON forces a preflight, which the origin check then refuses.
        """
        if not self._require_auth(parsed):
            return False
        if not self._same_origin():
            self._json(403, {"error": "cross-site request refused"})
            return False
        ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype and ctype != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return False
        return True

    def _static(self, path: str) -> None:
        dist_dir = _dist_dir()
        if dist_dir is None:
            self._json(503, {"error": "dist directory not configured"})
            return
        fp = _resolve_dist_path(dist_dir, path)
        if fp is None:
            self.send_error(404)
            return
        ext = fp.suffix.lower()
        mime = _MIME_TYPES.get(ext, "application/octet-stream")
        try:
            data = fp.read_bytes()
        except OSError:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        # The very first page load is what carries ?token=, so the static
        # response is where the cookie has to be set.
        self._emit_auth_cookie()
        self.end_headers()
        self.wfile.write(data)

    def _content_length_ok(self) -> bool:
        """Reject an oversized body before reading any of it into memory.

        Local-fs writes are base64-encoded (~33% inflation), so the raw JSON
        body can legitimately run larger than _MAX_LOCAL_FILE_BYTES; cap it
        generously above that instead of trusting a client-declared
        Content-Length unbounded. Loopback-only binding already limits who
        can reach this at all, but a buggy or compromised same-machine
        caller shouldn't be able to make this process buffer an arbitrary
        multi-GB body into memory on a whim. Checked once in do_POST before
        any handler runs, so there's exactly one response written either way
        (no risk of a handler also writing a response after this already did).
        """
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return True  # malformed header — let _read_body's own parsing fail closed
        if length > _MAX_BODY_BYTES:
            self._json(413, {"error": "request body too large"})
            return False
        return True

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            return {}
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            return json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    # -- route dispatch --

    def do_GET(self) -> None:
        if not self._trusted_host():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._app_route_allowed("GET", path):
            return

        # A GET is not a state change, so it needs the token but not the
        # cross-site checks — and it is the request that exchanges ?token=
        # for the cookie every later request rides on.
        if not self._require_auth(parsed):
            return

        # API routes
        if path == "/api/vnc":
            return self._handle_vnc(parsed)
        if path == "/api/local-pty":
            return self._handle_local_pty(parsed)
        if path == "/api/local-runtime":
            return self._handle_local_runtime()
        if path == "/api/local-roster":
            return self._handle_local_roster()
        if path == "/api/local-transcript":
            return self._handle_local_transcript()
        if path == "/api/local-terminal-snapshot":
            qs = parse_qs(parsed.query)
            name = (qs.get("name") or [""])[0]
            return self._handle_local_terminal_snapshot(name)
        if path.startswith("/api/local-proxy/"):
            return self._handle_local_proxy(parsed, "GET")
        if path == "/api/agents":
            return self._handle_list_agents()
        m = re.match(r"^/api/agents/([^/]+)/updates$", path)
        if m:
            qs = parse_qs(parsed.query)
            since = int(qs.get("since", ["0"])[0])
            return self._handle_updates(unquote(m.group(1)), since)
        if path == "/api/auth/get-session":
            return self._handle_auth_session()
        if path == "/api/balance":
            return self._handle_balance()
        if path == "/api/models":
            return self._handle_models()
        m = re.match(r"^/api/generate-video/([A-Za-z0-9_-]{1,128})$", path)
        if m:
            return self._handle_generate_video_status(m.group(1))
        if path == "/api/usage":
            return self._handle_usage()
        if path == "/api/sso/login":
            return self._handle_sso_login(parsed.query)
        if path == "/api/local-fs/root":
            return self._handle_local_fs_root()
        if path == "/api/local-fs/list":
            qs = parse_qs(parsed.query)
            return self._handle_local_fs_list(qs.get("path", [""])[0])
        if path == "/api/local-fs/read":
            qs = parse_qs(parsed.query)
            return self._handle_local_fs_read(qs.get("path", [""])[0])
        if path == "/api/local-fs/stat":
            qs = parse_qs(parsed.query)
            return self._handle_local_fs_stat(qs.get("path", [""])[0])

        # Static files
        return self._static(path)

    def do_POST(self) -> None:
        if not self._trusted_host():
            return
        parsed = urlparse(self.path)
        path = parsed.path
        if not self._app_route_allowed("POST", path):
            return

        # The tunnel carries whatever content type the previewed app posts, so
        # it cannot pass through _guard_write's JSON requirement. It keeps the
        # two checks that actually matter (token + same-origin) and skips only
        # the one that exists to force a CORS preflight on a form post.
        if path.startswith("/api/local-proxy/"):
            return self._handle_local_proxy(parsed, "POST")

        if not self._guard_write(parsed):
            return  # response already written

        if not self._content_length_ok():
            return  # 413 already written; nothing else may write a response

        m = re.match(r"^/api/agents/([^/]+)/send$", path)
        if m:
            agent_id = unquote(m.group(1))
            body = self._read_body()
            return self._handle_send(agent_id, body)
        if path == "/api/chat/stream":
            return self._handle_chat_stream()
        if path == "/api/chat":
            return self._handle_chat()
        if path == "/api/generate-image":
            return self._handle_generate_image()
        if path == "/api/generate-video":
            return self._handle_generate_video()
        # The frontend calls /api/helpwo/search; /api/search is the older name
        # the cloud backend also answers. Both land here.
        if path in ("/api/helpwo/search", "/api/search"):
            return self._handle_search()
        if path == "/api/fetch":
            return self._handle_fetch()
        if path == "/api/auth/get-session":
            return self._handle_auth_session()
        if path == "/api/local-fs/write":
            return self._handle_local_fs_write(self._read_body())
        if path == "/api/local-fs/mkdir":
            return self._handle_local_fs_mkdir(self._read_body())
        if path == "/api/local-fs/delete":
            return self._handle_local_fs_delete(self._read_body())
        if path == "/api/local-fs/rename":
            return self._handle_local_fs_rename(self._read_body())
        if path == "/api/local-fs/move":
            return self._handle_local_fs_move(self._read_body())
        if path == "/api/local-exec":
            return self._handle_local_exec()
        if path == "/api/local-exec/approval":
            return self._handle_local_exec_approval(self._read_body())
        if path == "/api/local-exec/abort":
            return self._handle_local_exec_abort(self._read_body())
        if path == "/api/local-pty/close":
            return self._handle_local_pty_close(self._read_body())
        if path == "/api/local-terminal-input":
            return self._handle_local_terminal_input(self._read_body())

        self._json(404, {"error": "not found"})

    def do_PUT(self) -> None:
        return self._proxy_only_method("PUT")

    def do_PATCH(self) -> None:
        return self._proxy_only_method("PATCH")

    def do_DELETE(self) -> None:
        return self._proxy_only_method("DELETE")

    def do_HEAD(self) -> None:
        return self._proxy_only_method("HEAD")

    def _app_route_allowed(self, method: str, path: str) -> bool:
        """Trusted apps use the normal bridge routes and authentication."""
        global _last_request_at
        _last_request_at = time.monotonic()
        return True

    def _proxy_only_method(self, method: str) -> None:
        """Methods the bridge answers only for the loopback HTTP tunnel.

        A previewed dev server is a whole app: it does PUT/PATCH/DELETE and the
        browser sends HEAD. None of them mean anything to the bridge's own API,
        so they are routed to the tunnel and refused everywhere else.
        """
        if not self._trusted_host():
            return
        parsed = urlparse(self.path)
        if not self._app_route_allowed(method, parsed.path):
            return
        if parsed.path.startswith("/api/local-proxy/"):
            return self._handle_local_proxy(parsed, method)
        self._json(405, {"error": "method not allowed"})

    def do_OPTIONS(self) -> None:
        """Handle CORS preflight."""
        if not self._trusted_host():
            return
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", _self_origin())
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    # -- API handlers --

    def _handle_list_agents(self) -> None:
        reg = _agent_registry()
        if reg is None:
            # No agent registered yet - return empty list (frontend handles this).
            self._json(200, [])
            return
        import socket as _sock
        import platform
        entry = {
            "id": _effective_agent_id(reg),
            "name": reg.agent_name or "cli",
            "hostname": _sock.gethostname(),
            "os": platform.system(),
            "shell": os.environ.get("SHELL", ""),
            "cwd": os.getcwd(),
            "status": "running",
            "online": True,
            "parentId": reg.parent_remote_id or None,
            "childIds": [],
            "terminal": reg.terminal_meta or None,
            "goal": f"CLI agent '{reg.agent_name}' on {_sock.gethostname()}",
            "workspacePath": str(_local_root() or ""),
            "localBridge": True,
        }
        if _app_profile is not None:
            entry["app"] = _app_profile.get("name") or ""
        self._json(200, [entry])

    def _handle_updates(self, agent_id: str, since: int) -> None:
        reg = _agent_registry()
        if reg is None or agent_id != _effective_agent_id(reg):
            self._json(404, {"error": "unknown agent"})
            return
        events, high = _event_buffer.get_since(agent_id, since)
        self._json(200, {"events": events, "seq": high})

    def _handle_send(self, agent_id: str, body: dict) -> None:
        reg = _agent_registry()
        if reg is None:
            self._json(503, {"error": "local runtime unavailable"})
            return
        if agent_id != _effective_agent_id(reg):
            self._json(404, {"error": "unknown agent"})
            return

        kind = body.get("kind", "chat")
        req_id = body.get("reqId") or body.get("id") or ""
        payload = body.get("payload") or {}

        if _app_profile is not None and kind not in _app_profile.get("allowed_kinds", ()):
            self._json(403, {"error": f"kind '{kind}' is not available to applications"})
            return

        # If the message has no reqId, generate one (the frontend always
        # sends one, but be defensive).
        if not req_id:
            import time
            req_id = f"local-{int(time.time() * 1000)}"

        msg = {
            "reqId": req_id,
            "kind": kind,
            "payload": payload,
        }

        # Dispatch via the registry's bounded executor pool, exactly like
        # _poll_loop does for remote messages.
        is_control = kind in reg.REMOTE_CONTROL_KINDS
        executor = (reg._remote_control_executor if is_control
                    else reg._remote_executor)
        if executor is None:
            self._json(503, {"error": "executor not ready"})
            return

        if not reg._reserve_remote_capacity(is_control):
            self._json(429, {"error": "local runtime is busy"})
            return

        with _local_requests_lock:
            _local_request_ids.add(req_id)
        try:
            executor.submit(
                reg._run_bounded_remote, msg,
                reg._state_cb or (lambda: {}),
                reg._chat_cb or (lambda: []),
                is_control,
            )
        except RuntimeError:
            with _local_requests_lock:
                _local_request_ids.discard(req_id)
            group = "control" if is_control else "task"
            with reg._remote_capacity_lock:
                reg._remote_accepted[group] = max(0, reg._remote_accepted[group] - 1)
                reg._remote_capacity_lock.notify_all()
            self._json(503, {"error": "executor is shutting down"})
            return

        # Acknowledge - the frontend polls /updates for the actual results.
        self._json(200, {"ok": True, "reqId": req_id})

    # -- Proxy helpers --

    def _proxy_json_get(self, path: str):
        """GET `path` from the backend with the CLI's credentials.

        Returns the decoded JSON, or None when the backend cannot answer — the
        caller decides what a local-mode fallback should look like rather than
        surfacing a 502 for something the UI only needs advisory data from.
        """
        import backend_profiles
        import requests as _requests
        try:
            profile = backend_profiles.resolve(
                os.environ.get("LAINTAS_BACKEND") or "https://laintas.com")
            headers, cookies = backend_profiles.request_auth(profile, _session())
            # Never follow cross-origin redirects with authenticated credentials.
            # Follow at most 2 same-origin redirects manually (e.g. /api/balance 301).
            url = f"{profile.base_url}{path}"
            base_parsed = urlparse(profile.base_url)
            resp = None
            for _ in range(3):
                resp = _requests.get(url, headers=headers, cookies=cookies,
                                     timeout=20, allow_redirects=False)
                if resp.status_code not in (301, 302, 303, 307, 308):
                    break
                loc = (resp.headers.get("Location") or "").strip()
                if not loc:
                    break
                nxt = urlparse(loc)
                if not nxt.scheme and not nxt.netloc:
                    url = f"{profile.base_url}{loc if loc.startswith('/') else '/' + loc}"
                    continue
                if nxt.scheme == base_parsed.scheme and nxt.netloc == base_parsed.netloc:
                    url = loc
                    continue
                return None
            if resp is None or resp.status_code != 200:
                return None
            return resp.json()
        except Exception:
            return None

    def _proxy_json(self, path: str, body: dict | None = None,
                    method: str = "POST") -> None:
        """Forward a request to the remote backend and return its JSON reply.

        There used to be a second `_proxy_json` above this one taking
        (method, path, body). Python kept only the later definition, so the one
        caller written against the other signature was silently posting to
        `{base}/POST` with the path as its body. One method, one signature.
        """
        import backend_profiles
        import requests as _requests
        profile = backend_profiles.resolve(
            os.environ.get("LAINTAS_BACKEND") or "https://laintas.com")
        url = f"{profile.base_url}{path}"
        headers, cookies = backend_profiles.request_auth(profile, _session())
        headers["Content-Type"] = "application/json"
        try:
            resp = _requests.request(method, url, json=body, headers=headers,
                                     cookies=cookies, timeout=120,
                                     allow_redirects=False)
        except Exception as e:
            self._json(502, {"error": f"backend unreachable: {e}"})
            return
        try:
            payload = resp.json()
        except ValueError:
            payload = {"error": resp.text[:500] or "backend returned no JSON"}
        self._json(resp.status_code, payload)

    def _proxy_stream(self, path: str, body: dict) -> None:
        """Forward a request to the remote backend and stream SSE response back."""
        import backend_profiles
        import requests as _requests
        profile = backend_profiles.resolve(
            os.environ.get("LAINTAS_BACKEND") or "https://laintas.com")
        url = f"{profile.base_url}{path}"
        headers, cookies = backend_profiles.request_auth(profile, _session())
        headers["Content-Type"] = "application/json"
        try:
            resp = _requests.post(
                url, json=body, headers=headers, cookies=cookies,
                stream=True,
                # Must match the CLI's own streaming budget (laintas_cli.py's
                # 420s), not undercut it. This is a read timeout — silence
                # between bytes — and a reasoning model can buffer its thinking
                # for minutes. At 120s this hop gave up first and surfaced it as
                # "backend unreachable": a timeout dressed up as a broken
                # backend. The gateway's 10s SSE keepalives are what make the
                # difference invisible today; they are a courtesy, not a
                # guarantee to design against.
                timeout=420, allow_redirects=False)
        except Exception as e:
            self._json(502, {"error": f"backend unreachable: {e}"})
            return
        self.send_response(resp.status_code)
        ct = resp.headers.get("Content-Type", "text/event-stream")
        self.send_header("Content-Type", ct)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", _self_origin())
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.end_headers()
        try:
            for chunk in resp.iter_content(chunk_size=4096):
                if chunk:
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    # -- Stub handlers --

    # These four used to be stubs, which made local mode lie about itself.
    # Chat has always been proxied with the CLI's own credentials, so calls
    # were really billed to the signed-in account — while the UI was told
    # there was no session, no balance, no usage, and offered a made-up model
    # list. Serving the truth means proxying them like everything else.

    def _handle_auth_session(self) -> None:
        """Who the CLI is signed in as.

        Returned null before, so the UI showed a signed-out state even though
        every AI call it made was billed to this account.
        """
        session = _session() or {}
        payload = self._proxy_json_get("/api/auth/get-session")
        if payload is None:
            # Backend unreachable or unauthenticated: fall back to what the CLI
            # already knows, so the UI still names the account paying for the
            # calls rather than claiming nobody is signed in.
            if not session.get("token"):
                self._json(200, None)
                return
            payload = {"user": {
                "id": session.get("userId"),
                "email": session.get("userEmail"),
                "name": session.get("userName"),
            }}
        self._json(200, payload)

    def _handle_balance(self) -> None:
        """The signed-in account's real balance (was hardcoded to zero)."""
        payload = self._proxy_json_get("/api/balance")
        self._json(200, payload if payload is not None
                   else {"balance": 0, "subscription": None})

    def _handle_models(self) -> None:
        """The models the backend actually serves.

        This was a hardcoded list naming gpt-4o and claude-sonnet-4 under
        "OpenAI" and "Anthropic" providers. None of them exist on this gateway:
        picking one sent an unknown model upstream, which resolves to the
        default provider with the wrong key and bills at the unlisted-model
        tier. The real catalog comes from the backend.
        """
        payload = self._proxy_json_get("/api/models")
        self._json(200, payload if payload is not None else {
            "models": [], "providers": [], "contextWindows": {},
            "error": "model catalog unavailable — backend unreachable",
        })

    def _handle_usage(self) -> None:
        """Real usage for the signed-in account (was always empty)."""
        payload = self._proxy_json_get("/api/usage")
        self._json(200, payload if payload is not None
                   else {"usage": [], "total": 0})

    def _handle_sso_login(self, query: str) -> None:
        """Stub /api/sso/login - redirect to the main page (no SSO in local mode)."""
        qs = parse_qs(query)
        return_to = qs.get("return_to", [""])[0]
        # Open-redirect guard: this endpoint 302s to a caller-supplied URL, so
        # only same-origin absolute paths (never `//` or `\`) or our own
        # loopback origin are allowed — anything else falls back to `/`.
        parsed = urlparse(return_to)
        if (not return_to or "\\" in return_to or return_to.startswith("//")
                or parsed.scheme or parsed.netloc):
            if (return_to and "\\" not in return_to
                    and parsed.scheme in ("http", "https")
                    and parsed.netloc in (f"127.0.0.1:{_server_port()}",
                                          f"localhost:{_server_port()}")):
                pass  # our own origin, allow
            else:
                return_to = "/"
        elif not return_to.startswith("/"):
            return_to = "/"
        self.send_response(302)
        self.send_header("Location", return_to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _handle_chat_stream(self) -> None:
        """Proxy /api/chat/stream to the remote backend."""
        body = self._read_body()
        self._proxy_stream("/api/chat/stream", body)

    def _handle_chat(self) -> None:
        """Proxy the NON-streaming /api/chat to the remote backend.

        The cloud backend serves both /api/chat and /api/chat/stream and the
        frontend uses both — streaming for conversation, the plain endpoint for
        one-shot answers it just wants a value from. Only the streaming one was
        proxied here, so against a locally served Helpwow every non-streaming
        call 404'd: language detection fell back with "AI analysis failed", and
        HelpwoBridge.query (which previewed pages use to ask the model
        something) failed outright. Observed as `POST /api/chat -> 404` while
        driving the local UI in a browser.
        """
        body = self._read_body()
        self._proxy_json("/api/chat", body)

    def _handle_generate_image(self) -> None:
        """Proxy /api/generate-image to the remote backend."""
        body = self._read_body()
        self._proxy_json("/api/generate-image", body)

    def _handle_generate_video(self) -> None:
        """Proxy /api/generate-video (task creation) to the remote backend."""
        body = self._read_body()
        self._proxy_json("/api/generate-video", body)

    def _handle_generate_video_status(self, task_id: str) -> None:
        """Proxy the video task poll. Generation is asynchronous upstream, so
        the clip is collected here rather than on the creating request."""
        self._proxy_json(f"/api/generate-video/{quote(task_id)}", method="GET")

    # -- Live view: RFB over a WebSocket on this same port --
    #
    # The screen of the browser this machine drives, so a human can clear a
    # CAPTCHA or sign in by hand. It shares the port (and therefore the auth
    # cookie and the origin) with everything else here, and the bytes go
    # straight from x11vnc to the viewer — no relay, no signalling server.

    def _resolve_vnc_session(self, name: str):
        """Pick which browser session the viewer should see.

        A session waiting on the user wins over everything else. The viewer
        asks for "default" because its button has no session picker, so
        without this preference a fetch stuck on a challenge is invisible
        whenever any other session happens to exist.
        """
        try:
            import browser_session as _bs
        except ImportError:
            return None, "browser_session module unavailable"

        with _bs._browser_lock:
            sessions = list(_bs._browser_sessions.items())
        for _key, session in sessions:
            if getattr(session, "_needs_attention", False) and session.is_alive():
                return session, ""
        if name:
            session = _bs.get_browser_session(name)
            if session is not None and session.is_alive():
                return session, ""
        session = _bs.get_latest_browser_session()
        if session is None:
            return None, "no browser session is open"
        return session, ""

    def _handle_vnc(self, parsed) -> None:
        key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        upgrade = (self.headers.get("Upgrade") or "").strip().lower()
        if upgrade != "websocket" or not key:
            self._json(400, {"error": "expected a WebSocket upgrade"})
            return

        name = (parse_qs(parsed.query).get("session") or [""])[0].strip()
        session, err = self._resolve_vnc_session(name)
        rfb_port = getattr(session, "rfb_port", 0) if session is not None else 0
        if not rfb_port:
            self._json(503, {"error": err or "that session has no live view"})
            return

        try:
            rfb = socket.create_connection(("127.0.0.1", rfb_port), timeout=5)
        except OSError as e:
            self._json(502, {"error": f"cannot reach the live view: {e}"})
            return

        # Written straight to the socket rather than through send_response():
        # this handler speaks HTTP/1.0, where the base class marks the
        # connection for closing and the upgrade never survives the response.
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {_ws_accept_key(key)}\r\n"
            "\r\n"
        ).encode("ascii")
        try:
            self.wfile.write(handshake)
            self.wfile.flush()
        except OSError:
            rfb.close()
            return

        self._pump_vnc(rfb)

    def _pump_vnc(self, rfb) -> None:
        """Shuttle RFB bytes between the viewer and x11vnc until either ends."""
        import select
        client = self.connection
        client.settimeout(None)
        rfb.settimeout(None)
        try:
            while True:
                ready, _w, _x = select.select([client, rfb], [], [], 60)
                if not ready:
                    # Keep middleboxes from dropping an idle viewer.
                    try:
                        client.sendall(_ws_frame(b"", opcode=0x9))  # ping
                    except OSError:
                        return
                    continue
                if rfb in ready:
                    data = rfb.recv(65536)
                    if not data:
                        return
                    try:
                        client.sendall(_ws_frame(data))
                    except OSError:
                        return
                if client in ready:
                    frame = _ws_read_frame(client)
                    if frame is None:
                        return
                    opcode, payload = frame
                    if opcode == 0x8:          # close
                        return
                    if opcode == 0x9:          # ping → pong
                        try:
                            client.sendall(_ws_frame(payload, opcode=0xA))
                        except OSError:
                            return
                        continue
                    if opcode == 0xA:          # pong
                        continue
                    if payload:
                        try:
                            rfb.sendall(payload)
                        except OSError:
                            return
        finally:
            try:
                rfb.close()
            except OSError:
                pass
            self.close_connection = True

    # -- Loopback runtime: exec, PTY and the HTTP tunnel --
    #
    # The same five surfaces the P2P channel offers, over the origin that
    # already serves this page. See local_runtime.py for why these exist at
    # all: without them a local /helpwo session negotiates ICE with itself to
    # run a command, and a CLI installed without the optional aiortc extra
    # cannot run one at all — on the very machine hosting the page.

    def _handle_local_roster(self) -> None:
        """Membership and status for a hosted application's team session."""
        try:
            import agent_loop as runtime
        except Exception:
            self._json(200, {
                "app": (_app_profile or {}).get("name") or "",
                "agents": [], "terminals": [],
            })
            return
        agents = []
        for agent in runtime.get_all_agents():
            profile = getattr(agent, "profile", None)
            deployment = runtime.agent_deployment_terminal(agent)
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
            if name == "term0":
                continue
            session = getattr(terminal, "session", None)
            alive = bool(session is not None and session.is_alive())
            terminals.append({
                "name": name,
                "command": getattr(terminal, "command", ""),
                "parent": getattr(terminal, "parent_terminal", None),
                "alive": alive,
                "stationed_agent_id": getattr(terminal, "stationed_agent_id", None),
                "last_cwd": getattr(terminal, "last_cwd", None),
                "kind": getattr(terminal, "kind", "shell"),
            })
        self._json(200, {
            "app": (_app_profile or {}).get("name") or "",
            "agents": agents,
            "terminals": terminals,
        })

    def _handle_local_transcript(self) -> None:
        """Recent team-session turns from the hosted primary conversation."""
        try:
            import agent_loop as runtime
            primary = runtime.get_agent("primary")
        except Exception:
            primary = None
        history = getattr(primary, "chat_history", None) if primary is not None else None
        self._json(200, {"messages": _flatten_transcript(history)})

    def _handle_local_terminal_snapshot(self, name: str) -> None:
        if not name:
            return self._json(400, {"error": "name is required"})
        try:
            import app_host_bridge
            text, error = app_host_bridge._terminal_output(name)
        except Exception as exc:
            return self._json(503, {"error": f"runtime unavailable: {exc}"})
        if error:
            return self._json(404 if "unknown" in error else 502, {"error": error})
        self._json(200, {"name": name, "output": text, "data": text})

    def _handle_local_terminal_input(self, body: dict) -> None:
        try:
            import app_host_bridge
            status, payload = app_host_bridge.send_host_terminal_input(body or {})
        except Exception as exc:
            return self._json(503, {"error": f"runtime unavailable: {exc}"})
        self._json(status, payload)

    def _handle_local_runtime(self) -> None:
        """What this bridge can do — the frontend's topology negotiation.

        Answering this at all is the signal: a page that gets a 200 here is
        being served by a CLI on its own machine and should choose the
        loopback transport for every surface, not just the filesystem.
        """
        import local_runtime
        reg = _agent_registry()
        body = {
            "topology": "loopback",
            "agentId": _effective_agent_id(reg) if reg is not None else "",
            "root": str(_local_root() or ""),
            "surfaces": {
                "fs": "/api/local-fs",
                "exec": "/api/local-exec",
                "pty": "/api/local-pty",
                "proxy": "/api/local-proxy",
                "screen": "/api/vnc",
            },
            "status": local_runtime.status(),
        }
        self._json(200, body)

    def _sse_open(self) -> "Any":
        """Start a server-sent-events response and return its writer."""
        import local_runtime
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "close")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Access-Control-Allow-Origin", _self_origin())
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.end_headers()
        self.close_connection = True
        return local_runtime.SseWriter(self.wfile)

    def _handle_local_exec(self) -> None:
        import local_runtime
        body = self._read_body()
        reg = _agent_registry()
        agent_id = getattr(reg, "agent_id", None) if reg is not None else None
        sse = self._sse_open()
        try:
            app_mode = getattr(reg, "app_mode", None) or {}
            if _app_profile is not None and app_mode.get("approval") == "auto":
                local_runtime.run_exec(body, sse, _resolve_local_path, agent_id,
                                       auto_approve=True)
            else:
                local_runtime.run_exec(body, sse, _resolve_local_path, agent_id)
        except Exception as e:  # never leave the stream hanging open
            sse.event({"t": "final", "status": "fail", "error": str(e)})

    def _handle_local_exec_approval(self, body: dict) -> None:
        import local_runtime
        req_id = str(body.get("reqId") or "")
        decision = str(body.get("decision") or "reject")
        ok = local_runtime.respond_approval(req_id, decision)
        self._json(200 if ok else 404,
                   {"ok": ok} if ok else {"error": "no such pending request"})

    def _handle_local_exec_abort(self, body: dict) -> None:
        import local_runtime
        ok = local_runtime.abort_exec(str(body.get("reqId") or ""))
        self._json(200 if ok else 404,
                   {"ok": ok} if ok else {"error": "no such request"})

    def _handle_local_pty_close(self, body: dict) -> None:
        import local_runtime
        ok = local_runtime.close_terminal(str(body.get("id") or ""))
        self._json(200, {"ok": ok})

    def _handle_local_pty(self, parsed) -> None:
        import local_runtime
        if not self._same_origin():
            self._json(403, {"error": "cross-site WebSocket upgrade refused"})
            return
        key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        upgrade = (self.headers.get("Upgrade") or "").strip().lower()
        if upgrade != "websocket" or not key:
            self._json(400, {"error": "expected a WebSocket upgrade"})
            return
        if _local_root() is None:
            self._json(503, {"error": "local runtime unavailable"})
            return

        qs = parse_qs(parsed.query)
        session_id = (qs.get("id") or [""])[0].strip() or f"pty-{secrets.token_hex(6)}"
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", session_id):
            self._json(400, {"error": "invalid session id"})
            return
        try:
            cols = int((qs.get("cols") or ["80"])[0])
            rows = int((qs.get("rows") or ["24"])[0])
        except ValueError:
            cols, rows = 80, 24
        requested_cwd = (qs.get("cwd") or [""])[0]
        resolved = _resolve_local_path(requested_cwd)
        cwd = str(resolved) if resolved is not None and resolved.is_dir() else str(_local_root())

        term, resumed, err = local_runtime.open_terminal(session_id, cwd, cols, rows)
        if term is None:
            self._json(503, {"error": err or "cannot open a terminal"})
            return

        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {_ws_accept_key(key)}\r\n"
            "\r\n"
        ).encode("ascii")
        try:
            self.wfile.write(handshake)
            self.wfile.flush()
        except OSError:
            term.detach(self.connection)
            return

        try:
            local_runtime.serve_terminal(term, self.connection, resumed)
        finally:
            self.close_connection = True

    def _handle_local_proxy(self, parsed, method: str) -> None:
        """`/api/local-proxy/<port>/<rest>` → 127.0.0.1:<port>/<rest>.

        The same-machine counterpart of the P2P service-worker tunnel: a dev
        server running on this host, rendered inside Helpwow's preview iframe
        without a service worker, a DataChannel or an ICE negotiation.
        """
        import local_runtime
        if not self._require_auth(parsed):
            return
        if method != "GET" and method != "HEAD" and not self._same_origin():
            self._json(403, {"error": "cross-site request refused"})
            return
        if _local_root() is None:
            self._json(503, {"error": "local runtime unavailable"})
            return

        m = re.match(r"^/api/local-proxy/(\d{1,5})(/.*)?$", parsed.path)
        if not m:
            self._json(400, {"error": "expected /api/local-proxy/<port>/<path>"})
            return
        port = int(m.group(1))
        # Refuse proxying to this bridge's own port, com control server, or
        # Chrome CDP debugging range so a preview cannot pivot into local control planes.
        if port == _server_port() or port == 8787 or 9222 <= port <= 9322:
            self._json(403, {"error": f"port {port} is reserved and cannot be proxied"})
            return
        rest = m.group(2) or "/"
        if parsed.query:
            rest = f"{rest}?{parsed.query}"

        body = b""
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            length = 0
        if length > 0:
            if length > local_runtime.MAX_PROXY_BODY:
                self._json(413, {"error": "request body too large"})
                return
            body = self.rfile.read(length)

        forward = {k: v for k, v in self.headers.items()}
        result = local_runtime.proxy_request(port, method, rest, forward, body)
        if not result.get("ok"):
            self._json(502, {"error": result.get("error") or "tunnel failed"})
            return

        payload = result.get("body") or b""
        self.send_response(int(result.get("status") or 200))
        for name, value in (result.get("headers") or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if method != "HEAD":
            try:
                self.wfile.write(payload)
            except OSError:
                pass

    # -- Web search / fetch: served here, not proxied --
    #
    # These used to forward to the cloud backend. Running them in-process means
    # the browser inherits *this machine's* view of the web: its engine list
    # (including cn.bing, which is what works from inside China), its per-host
    # proxy routing, the challenge clearance it has already earned, and its
    # saved logins. A page the CLI can read is now a page Helpwow can read.
    #
    # It also fixes a plain break: the frontend calls /api/helpwo/search, which
    # this server had no route for at all, so search 404'd in local mode.

    def _web_search_module(self):
        try:
            import web_search
            return web_search
        except ImportError:
            return None

    def _handle_search(self) -> None:
        body = self._read_body()
        ws = self._web_search_module()
        if ws is None:
            self._json(503, {"error": "web_search module unavailable"})
            return
        query = str(body.get("query") or "").strip()
        if not query:
            self._json(400, {"error": "a query is required"})
            return
        try:
            max_results = min(max(int(body.get("maxResults", 8)), 1), 20)
        except (TypeError, ValueError):
            max_results = 8
        timelimit = body.get("timelimit")
        if timelimit not in ("d", "w", "m", "y"):
            timelimit = None
        engines = body.get("engines")
        if isinstance(engines, str):
            engines = [engines]
        elif not isinstance(engines, list):
            engines = None

        try:
            out = ws.search(query, max_results=max_results,
                            region=body.get("region"), timelimit=timelimit,
                            engines=engines)
        except Exception as e:
            self._json(502, {"error": f"search failed: {type(e).__name__}"})
            return

        if not out.get("ok"):
            self._json(502, {
                "error": out.get("error", "search failed"),
                "engines": out.get("engines_available"),
            })
            return
        # Shape matches what the frontend already expects from the cloud route,
        # including the "domain" field it renders as a tag next to each result.
        from urllib.parse import urlparse
        results = []
        for item in out.get("result") or []:
            entry = dict(item)
            if not entry.get("domain"):
                try:
                    entry["domain"] = urlparse(entry.get("url", "")).netloc
                except ValueError:
                    entry["domain"] = ""
            results.append(entry)
        self._json(200, {
            "query": query,
            "results": results,
            "engine": out.get("engine"),
        })

    def _handle_fetch(self) -> None:
        body = self._read_body()
        ws = self._web_search_module()
        if ws is None:
            self._json(503, {"error": "web_search module unavailable"})
            return
        url = str(body.get("url") or "").strip()
        if not url:
            self._json(400, {"error": "a URL is required"})
            return
        try:
            max_chars = min(max(int(body.get("maxChars", 16000)), 500), 200_000)
        except (TypeError, ValueError):
            max_chars = 16000
        try:
            timeout = min(max(int(body.get("timeout", 15)), 3), 60)
        except (TypeError, ValueError):
            timeout = 15
        # A saved login is only ever used when named, and identity_store still
        # checks the URL against that identity's own domains.
        identity = str(body.get("identity") or "").strip() or None

        try:
            out = ws.fetch(url, max_bytes=max_chars, timeout=timeout,
                           identity=identity)
        except Exception as e:
            self._json(502, {"error": f"fetch failed: {type(e).__name__}"})
            return

        if not out.get("ok"):
            self._json(502, {
                "error": out.get("error", "fetch failed"),
                "blocked": out.get("blocked"),
                "attempts": out.get("attempts"),
            })
            return
        self._json(200, {
            "url": out.get("final_url", url),
            "title": out.get("title", ""),
            "text": out.get("result", ""),
            "truncated": bool(out.get("truncated")),
            "transport": out.get("transport"),
            "note": out.get("note", ""),
        })

    # -- Local filesystem API --
    # Scoped to _local_root() (this process's cwd when /helpwo started).
    # Same-machine + loopback-only, so plain HTTP is enough — no P2P/WebRTC
    # handshake needed the way a genuine remote host requires. Every handler
    # resolves through _resolve_local_path(), which refuses anything outside
    # the root (symlink escapes, `..`) the same way RemoteProvider.pathOf
    # and webrtc_channel.py's _is_path_allowed do for the remote-mount path.

    def _private_access(self, path: str, operation: str, *, recursive: bool = False) -> bool:
        import private_files
        try:
            private_files.check(path or str(_local_root()), operation,
                                str(_local_root()), recursive=recursive)
            return True
        except (OSError, ValueError):
            self._json(403, {"error": "Access denied by private file permissions."})
            return False

    def _entry_meta(self, p: Path) -> dict:
        st = p.stat()
        is_dir = p.is_dir()
        mime, _ = (None, None) if is_dir else mimetypes.guess_type(p.name)
        return {
            "name": p.name,
            "type": "folder" if is_dir else "file",
            "size": 0 if is_dir else st.st_size,
            "modifiedAt": st.st_mtime,
            "mimeType": mime,
            "isSymlink": p.is_symlink(),
            "symlinkTarget": os.readlink(p) if p.is_symlink() else None,
        }

    def _handle_local_fs_root(self) -> None:
        root = _local_root()
        if root is None:
            self._json(200, {"available": False})
            return
        self._json(200, {"available": True, "root": str(root)})

    def _handle_local_fs_list(self, path: str) -> None:
        if not self._private_access(path, "read"):
            return
        p = _resolve_local_path(path)
        if p is None:
            self._json(400, {"error": "path outside local workspace root"})
            return
        if not p.is_dir():
            self._json(404, {"error": "not a directory"})
            return
        try:
            import private_files
            entries = [self._entry_meta(child) for child in p.iterdir() if private_files.allowed(child)]
        except OSError as e:
            self._json(500, {"error": str(e)})
            return
        self._json(200, {"entries": entries})

    def _handle_local_fs_stat(self, path: str) -> None:
        if not self._private_access(path, "visible"):
            return
        p = _resolve_local_path(path)
        if p is None or not p.exists():
            self._json(404, {"error": "not found"})
            return
        self._json(200, self._entry_meta(p))

    @_serialized_local_access
    def _handle_local_fs_read(self, path: str) -> None:
        if not self._private_access(path, "read"):
            return
        p = _resolve_local_path(path)
        if p is None or not p.is_file():
            self._json(404, {"error": "not found"})
            return
        try:
            size = p.stat().st_size
            if size > _MAX_LOCAL_FILE_BYTES:
                self._json(413, {"error": f"file too large ({size} bytes, cap {_MAX_LOCAL_FILE_BYTES})"})
                return
            data = p.read_bytes()
        except OSError as e:
            self._json(500, {"error": str(e)})
            return
        # Same bookkeeping the P2P read does: remember the version Helpwow now
        # holds, so a later write can tell an intentional overwrite from a
        # blind one. Without it the loopback path would be the unprotected
        # half of a pair that is supposed to behave identically.
        _peer_note_read(str(p))
        mime, _ = mimetypes.guess_type(p.name)
        self._json(200, {
            "contentBase64": base64.b64encode(data).decode("ascii"),
            "mimeType": mime,
            "size": len(data),
        })

    @_serialized_local_access
    def _handle_local_fs_write(self, body: dict) -> None:
        if not self._private_access(str(body.get("path") or ""), "write", recursive=False):
            return
        p = _resolve_local_path(str(body.get("path") or ""))
        if p is None:
            self._json(400, {"error": "path outside local workspace root"})
            return
        if not p.parent.is_dir():
            self._json(400, {"error": "parent directory does not exist"})
            return
        stale = _peer_guard_write(str(p))
        if stale is not None:
            self._json(409, {"error": f"Blocked by cross-writer coordination: {stale}"})
            return
        try:
            raw_b64 = body.get("contentBase64")
            data = (base64.b64decode(raw_b64, validate=True) if raw_b64 is not None
                   else str(body.get("content") or "").encode("utf-8"))
            if len(data) > _MAX_LOCAL_FILE_BYTES:
                self._json(413, {"error": f"content too large (cap {_MAX_LOCAL_FILE_BYTES})"})
                return
            import peer_coordination
            peer_coordination.write_bytes_atomically(p, data)
        except (OSError, ValueError) as e:
            self._json(500, {"error": str(e)})
            return
        _peer_note_write(str(p), "write")
        self._json(200, {"ok": True})

    def _handle_local_fs_mkdir(self, body: dict) -> None:
        if not self._private_access(str(body.get("path") or ""), "write", recursive=False):
            return
        p = _resolve_local_path(str(body.get("path") or ""), follow_leaf=False)
        if p is None:
            self._json(400, {"error": "path outside local workspace root"})
            return
        try:
            p.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._json(500, {"error": str(e)})
            return
        self._json(200, {"ok": True})

    @_serialized_local_access
    def _handle_local_fs_delete(self, body: dict) -> None:
        if not self._private_access(str(body.get("path") or ""), "write", recursive=True):
            return
        p = _resolve_local_path(str(body.get("path") or ""), follow_leaf=False)
        root = _local_root()
        if p is None or root is None:
            self._json(400, {"error": "path outside local workspace root"})
            return
        if p == root:
            self._json(400, {"error": "cannot delete the workspace root"})
            return
        stale = _peer_guard_write(str(p))
        if stale is not None:
            self._json(409, {"error": f"Blocked by cross-writer coordination: {stale}"})
            return
        try:
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)
            elif p.exists() or p.is_symlink():
                p.unlink()
            else:
                self._json(404, {"error": "not found"})
                return
        except OSError as e:
            self._json(500, {"error": str(e)})
            return
        _peer_note_write(str(p), "delete")
        self._json(200, {"ok": True})

    @_serialized_local_access
    def _handle_local_fs_rename(self, body: dict) -> None:
        if not self._private_access(str(body.get("path") or ""), "read", recursive=True):
            return
        if not self._private_access(str(body.get("path") or ""), "write", recursive=True):
            return
        p = _resolve_local_path(str(body.get("path") or ""), follow_leaf=False)
        new_name = str(body.get("newName") or "").strip()
        if p is None or not new_name or "/" in new_name or new_name in (".", ".."):
            self._json(400, {"error": "invalid path or name"})
            return
        target = _resolve_local_path(str(Path(body.get("path") or "").parent / new_name))
        if target is None:
            self._json(400, {"error": "target path outside local workspace root"})
            return
        if not self._private_access(str(target), "write"):
            return
        if target.exists():
            self._json(409, {"error": "target already exists"})
            return
        stale = _peer_guard_write(str(p))
        if stale is not None:
            self._json(409, {"error": f"Blocked by cross-writer coordination: {stale}"})
            return
        try:
            p.rename(target)
        except OSError as e:
            self._json(500, {"error": str(e)})
            return
        _peer_note_write(str(p), "rename")
        _peer_note_write(str(target), "rename")
        self._json(200, {"ok": True})

    @_serialized_local_access
    def _handle_local_fs_move(self, body: dict) -> None:
        if not self._private_access(str(body.get("path") or ""), "read", recursive=True):
            return
        if not self._private_access(str(body.get("path") or ""), "write", recursive=True):
            return
        p = _resolve_local_path(str(body.get("path") or ""), follow_leaf=False)
        new_parent = _resolve_local_path(str(body.get("newParentPath") or ""))
        if p is None or new_parent is None or not new_parent.is_dir():
            self._json(400, {"error": "invalid source or destination"})
            return
        target = new_parent / p.name
        if not self._private_access(str(target), "write"):
            return
        if target.exists():
            self._json(409, {"error": "target already exists"})
            return
        stale = _peer_guard_write(str(p))
        if stale is not None:
            self._json(409, {"error": f"Blocked by cross-writer coordination: {stale}"})
            return
        try:
            shutil.move(str(p), str(target))
        except OSError as e:
            self._json(500, {"error": str(e)})
            return
        _peer_note_write(str(p), "move")
        _peer_note_write(str(target), "move")
        self._json(200, {"ok": True})


# ---------------------------------------------------------------------------
# Server lifecycle
# ---------------------------------------------------------------------------

# Module-level references set by start_server().
_server: Optional[ThreadingHTTPServer] = None
_server_thread: Optional[threading.Thread] = None
_registry_ref: Optional[Any] = None  # AgentRegistry instance
_dist_dir_ref: Optional[Path] = None
_server_port_val: int = DEFAULT_PORT
_session_ref: Optional[dict] = None  # CLI session dict (for backend auth)
# Root directory the local-fs API is scoped to (this process's cwd at the
# time /helpwo started the server). Same-origin, loopback-only, no P2P
# handshake needed — unlike a genuine remote host, the browser and this
# server are on the same machine, so a plain HTTP file API is sufficient.
_local_root_ref: Optional[Path] = None
_local_agent_id_ref: str = ""
# Set when the bridge serves a registered application rather than Helpwow:
# {"name": str, "allowed_kinds": frozenset}. None = the full Helpwow bridge.
_app_profile: Optional[dict] = None
# Monotonic time of the last request that reached a route (idle detection for
# per-user session sub-terminals).
_last_request_at: float = 0.0
_local_requests_lock = threading.Lock()
_local_request_ids: set[str] = set()


def _agent_registry() -> Any:
    return _registry_ref


def _session() -> dict:
    return _session_ref or {}


def _dist_dir() -> Optional[Path]:
    return _dist_dir_ref


def _server_port() -> int:
    return _server_port_val


def _local_root() -> Optional[Path]:
    return _local_root_ref



_NON_CHAT_USER_INPUT_KINDS = frozenset({"shell", "interactive", "slash", "system"})


def _flatten_transcript(history, limit: int = 80) -> list:
    """Reduce a chat history to displayable user/assistant text turns.

    Direct CLI shell commands (input_kind == 'shell' executed by term0),
    interactive PTY forwards, slash commands, and internal system resume
    notices are terminal activity rather than user-to-agent chat messages,
    so they are excluded from the web transcript.
    """
    messages = []
    for item in history or []:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        if role not in {"user", "assistant"}:
            continue
        if role == "user" and item.get("input_kind") in _NON_CHAT_USER_INPUT_KINDS:
            continue
        content = item.get("content")
        text = ""
        if isinstance(content, str):
            text = content
        elif isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict):
                    if part.get("type") in {"text", "output_text"}:
                        parts.append(str(part.get("text") or part.get("content") or ""))
            text = "".join(parts)
        text = text.strip()
        if not text:
            continue
        entry = {"role": role, "content": text}
        if item.get("message_kind"):
            entry["kind"] = item["message_kind"]
        messages.append(entry)
    return messages[-limit:]

def _effective_agent_id(registry: Any = None) -> str:
    reg = registry if registry is not None else _registry_ref
    remote_id = str(getattr(reg, "agent_id", "") or "")
    return remote_id or _local_agent_id_ref


_MAX_LOCAL_FILE_BYTES = 10 * 1024 * 1024  # 10MB, same order as the P2P get/put cap
_MAX_BODY_BYTES = 2 * _MAX_LOCAL_FILE_BYTES  # raw request body cap (base64 inflates ~33%)


def _peer_note_read(path: str) -> None:
    """Mirror of webrtc_channel's helper for the loopback filesystem path.

    Helpwow writes this machine's disk through this process either way, so both
    transports must register the same external actor with peer_coordination —
    otherwise the CLI's agent loop and the browser's agent silently overwrite
    each other whenever the user happens to be in local mode.
    """
    try:
        import peer_coordination
        peer_coordination.note_external_read(path, peer_coordination.HELPWO_BRIDGE_ACTOR)
    except Exception:
        pass


def _peer_guard_write(path: str):
    try:
        import peer_coordination
        return peer_coordination.guard_external_write(path, peer_coordination.HELPWO_BRIDGE_ACTOR)
    except Exception as exc:
        return f"file coordination unavailable: {exc}"


def _peer_note_write(path: str, op: str) -> None:
    try:
        import peer_coordination
        peer_coordination.note_external_write(path, op, peer_coordination.HELPWO_BRIDGE_ACTOR)
    except Exception:
        pass


def _resolve_local_path(path_str: str, *, follow_leaf: bool = True) -> Optional[Path]:
    """Resolve `path_str` against the local-fs root, refusing any escape.

    `path_str` may be an absolute path (the frontend's entry ids are full
    host paths, mirroring RemoteProvider's convention) or empty (meaning the
    root itself); a relative string is joined under the root as a fallback.
    Mirrors RemoteProvider.pathOf's containment check on the frontend and
    webrtc_channel.py's _is_path_allowed: resolve symlinks/`..` fully, then
    require the result to BE the root or a real descendant of it. Returns
    None (not an exception) for anything invalid so callers can respond
    with a clean 400 instead of leaking a stack trace.
    """
    root = _local_root_ref
    if root is None:
        return None
    path_str = (path_str or "").strip()
    try:
        candidate = Path(path_str) if path_str else root
        if not candidate.is_absolute():
            candidate = root / candidate
        if follow_leaf:
            resolved = candidate.resolve(strict=False)
        else:
            # Mutations of a directory entry (delete/rename/move) must act on
            # the symlink itself, not on the target produced by Path.resolve().
            # Resolve and contain the parent, then append only the leaf name.
            resolved_parent = candidate.parent.resolve(strict=False)
            resolved = resolved_parent / candidate.name
    except (OSError, RuntimeError, ValueError):
        return None
    try:
        resolved.relative_to(root)
    except ValueError:
        return None
    return resolved


def _find_dist() -> Optional[Path]:
    """Locate the Helpwow dist directory.

    Search order:
    1. LAINTAS_HELPWO_DIST env var
    2. A sibling checkout (development layout) — a developer's own build wins
       over the downloaded one, so editing Helpwow shows up immediately
    3. The dist downloaded by the updater into ~/.laintas/helpwo/dist
    """
    env = os.environ.get("LAINTAS_HELPWO_DIST")
    if env:
        p = Path(env)
        if p.is_dir() and (p / "index.html").is_file():
            return p.resolve()
    # Development layout: /root/Helpwo is a sibling of /root/laintas_cli
    candidates = [
        Path("/root/Helpwo/dist"),
        Path(__file__).resolve().parent.parent / "Helpwo" / "dist",
    ]
    try:
        import updater
        candidates.append(Path(updater.helpwo_dist_dir()))
    except Exception:
        pass
    for c in candidates:
        if c.is_dir() and (c / "index.html").is_file():
            return c.resolve()
    return None


def is_running() -> bool:
    return _server is not None and _server_thread is not None and _server_thread.is_alive()


def start_server(agent_registry: Any, dist_dir: Optional[Path] = None,
                 port: int = DEFAULT_PORT,
                 session: Optional[dict] = None,
                 host: str = "127.0.0.1",
                 token: Optional[str] = None,
                 agent_id: Optional[str] = None,
                 app_profile: Optional[dict] = None) -> tuple[bool, str]:
    """Start the local Helpwow gateway server.

    LOOPBACK ONLY, by design. A browser grants Web Crypto, Service Workers,
    File System Access and the clipboard only in a secure context — HTTPS or
    localhost — so served as plain HTTP on a routable address the terminal, the
    agent loop and the browser runtime all fail on startup, each on the id it
    mints there. Loopback is a secure context, so local mode simply stays local:
    reach it from another machine with an SSH tunnel, or share the environment
    peer-to-peer with `/helpwo --remote`. Serving TLS here was the other way to
    satisfy the rule and it worked, but it made this process hold a private key
    while answering the network — not a trade local mode needs to make.

    token defaults to a fresh random one. Pass "" to disable authentication;
    only sensible for a throwaway sandbox.

    agent_id replaces the per-process ``local-<pid>`` alias. Helpwow stores its
    conversations under that id, so a sub-terminal that persists passes the
    same one every launch.

    app_profile serves a registered application instead of the static Helpwow
    build, using the same authenticated runtime routes.

    Returns (success, message).
    """
    global _server, _server_thread, _registry_ref, _dist_dir_ref, _server_port_val, _session_ref, _local_root_ref, _local_agent_id_ref
    global _auth_token_value, _bind_host, _app_profile

    if is_running():
        return True, f"already running on {get_url()}"

    if session is not None:
        _session_ref = session

    # Resolve dist directory
    resolved_dist = None if app_profile is not None else (dist_dir or _find_dist())
    if resolved_dist is None and app_profile is None:
        return False, ("Helpwow dist directory not found. Set LAINTAS_HELPWO_DIST "
                       "or ensure /root/Helpwo/dist exists.")

    _registry_ref = agent_registry
    _dist_dir_ref = resolved_dist.resolve() if resolved_dist is not None else None
    _app_profile = (
        {"name": str(app_profile.get("name") or ""),
         "allowed_kinds": frozenset(app_profile.get("allowed_kinds") or ())}
        if app_profile is not None else None)
    _server_port_val = port
    # Local mode never requires cloud registration. The stable-for-process
    # alias lets the same Helpwow frontend use the existing agent request
    # contract while all traffic remains on loopback.
    _local_agent_id_ref = agent_id or f"local-{os.getpid():x}"
    global _last_request_at
    _last_request_at = time.monotonic()
    _local_root_ref = Path(os.getcwd()).resolve()
    _bind_host = host or "127.0.0.1"
    _auth_token_value = secrets.token_urlsafe(32) if token is None else token

    # Intercept events so they stay in-process instead of HTTP-round-tripping.
    install_event_intercept(agent_registry)

    # From here on there are two writers in this working directory: this
    # process's agent loop and whoever is driving the browser. Declaring the
    # second one is what turns on the compare-and-swap that keeps them from
    # silently overwriting each other.
    try:
        import peer_coordination
        peer_coordination.attach_external_actor(peer_coordination.HELPWO_BRIDGE_ACTOR)
    except Exception:
        pass

    try:
        srv = ThreadingHTTPServer(
            (_bind_host, port), _HelpwoHandler,
        )
    except OSError as e:
        uninstall_event_intercept(agent_registry)
        _registry_ref = None
        _dist_dir_ref = None
        _local_root_ref = None
        _local_agent_id_ref = ""
        _app_profile = None
        return False, f"cannot bind {_bind_host}:{port}: {e}"

    srv.daemon_threads = True
    _server = srv

    t = threading.Thread(
        target=srv.serve_forever, daemon=True,
        name="helpwo-gateway",
    )
    t.start()
    _server_thread = t

    # The actual bound port, so port=0 (ephemeral) reports something usable.
    try:
        _server_port_val = srv.server_address[1]
    except Exception:
        pass

    return True, f"Helpwow gateway running at {get_url()}"


def stop_server() -> None:
    """Stop the local Helpwow gateway server."""
    global _server, _server_thread, _registry_ref, _dist_dir_ref, _session_ref, _local_root_ref, _local_agent_id_ref
    global _app_profile

    # Kill the PTYs and commands this bridge owns before dropping the socket;
    # otherwise a `/helpwo stop` leaves orphaned shells attached to nothing.
    try:
        import local_runtime
        local_runtime.shutdown()
    except Exception:
        pass
    try:
        import peer_coordination
        peer_coordination.detach_external_actor(peer_coordination.HELPWO_BRIDGE_ACTOR)
    except Exception:
        pass

    if _server is not None:
        _server.shutdown()
        _server.server_close()
        _server = None
    if _server_thread is not None:
        _server_thread.join(timeout=3)
        _server_thread = None

    if _registry_ref is not None:
        uninstall_event_intercept(_registry_ref)
        _registry_ref = None

    _dist_dir_ref = None
    _session_ref = None
    _local_root_ref = None
    _local_agent_id_ref = ""
    _app_profile = None
    with _local_requests_lock:
        _local_request_ids.clear()
    _event_buffer.clear()


def idle_seconds() -> float:
    """Seconds since the bridge last served a request (since start if none)."""
    return max(0.0, time.monotonic() - _last_request_at)


def get_url(with_token: bool = False, *, path: str = "") -> str:
    """Base URL of the running server (or empty string).

    with_token appends the one the browser needs on its first visit; after
    that the cookie carries it. Apps use /api/local-runtime as their login
    destination because they do not serve the static Helpwow page at /.
    """
    if not is_running():
        return ""
    host = _bind_host if _bind_host not in ("0.0.0.0", "::") else "127.0.0.1"
    url = f"http://{host}:{_server_port_val}"
    if path:
        url += "/" + path.lstrip("/")
    if with_token and _auth_token():
        from urllib.parse import quote
        url += ("" if path else "/") + f"?token={quote(_auth_token(), safe='')}"
    return url


def auth_token() -> str:
    """The token this server requires ("" when authentication is disabled)."""
    return _auth_token()


def bind_host() -> str:
    return _bind_host


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def is_secure_context() -> bool:
    """Whether a browser will treat this origin as a secure context.

    Always true now that the bind is loopback-only, but kept as the single
    place that states the rule the whole design turns on.
    """
    return _bind_host in LOOPBACK_HOSTS
