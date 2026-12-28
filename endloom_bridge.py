"""Endloom mesh client & terminal_link remote transport bridge for laintas-cli.

Zero third-party dependencies (Python stdlib only). Talks to a local `endloom`
daemon over Unix domain socket or loopback HTTP so laintas-cli remains pure
Python while delegating VM/sandbox isolation, seat/user management, real PTYs,
and Tailscale-style encrypted mesh networking to Endloom.
"""
from __future__ import annotations

import base64
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import socket
import threading
import time
import urllib.parse
from typing import Any, Optional


class EndloomError(RuntimeError):
    """Raised when an Endloom daemon request fails."""


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 30.0):
        super().__init__("endloom", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


class EndloomClient:
    """Thin stdlib client for a local Endloom daemon (`endloom node up`)."""

    def __init__(self, socket_path: Optional[str] = None, *,
                 base_url: Optional[str] = None,
                 auth_token: Optional[str] = None,
                 timeout: float = 30.0):
        self.base_url = (base_url or os.environ.get("ENDLOOM_HTTP_URL") or "").rstrip("/")
        self.socket_path = (
            socket_path
            or os.environ.get("ENDLOOM_SOCK")
            or os.path.expanduser("~/.endloom/endloom.sock")
        )
        self.auth_token = auth_token or os.environ.get("ENDLOOM_HTTP_TOKEN") or ""
        self.timeout = timeout

    def _open_conn(self, timeout: float) -> http.client.HTTPConnection:
        if self.base_url:
            parsed = urllib.parse.urlparse(self.base_url)
            host = parsed.hostname or "127.0.0.1"
            if parsed.scheme == "https":
                return http.client.HTTPSConnection(host, parsed.port or 443, timeout=timeout)
            return http.client.HTTPConnection(host, parsed.port or 80, timeout=timeout)
        return _UnixHTTPConnection(self.socket_path, timeout=timeout)

    def _raw_request(self, method: str, path: str, body: Optional[dict] = None,
                     *, timeout: Optional[float] = None) -> tuple[int, dict[str, Any]]:
        req_timeout = self.timeout if timeout is None else timeout
        headers: dict[str, str] = {}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        raw = None
        if body is not None:
            raw = json.dumps(body, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"

        conn = self._open_conn(req_timeout)

        try:
            conn.request(method, path, body=raw, headers=headers)
            resp = conn.getresponse()
            data = resp.read()
            status = resp.status
        except OSError as exc:
            raise EndloomError(
                f"Cannot reach Endloom daemon ({self.base_url or self.socket_path}): {exc}"
            ) from exc
        finally:
            conn.close()

        try:
            parsed_body = json.loads(data.decode("utf-8"))
        except Exception as exc:
            raise EndloomError(
                f"Invalid JSON from Endloom daemon (HTTP {status}): {data[:200]!r}"
            ) from exc
        if not isinstance(parsed_body, dict):
            raise EndloomError(f"Unexpected Endloom payload: {parsed_body!r}")
        return status, parsed_body

    def _request(self, method: str, path: str, body: Optional[dict] = None,
                 *, timeout: Optional[float] = None) -> dict[str, Any]:
        status, parsed_body = self._raw_request(method, path, body, timeout=timeout)
        if not parsed_body.get("ok"):
            raise EndloomError(str(parsed_body.get("error") or f"HTTP {status}"))
        return parsed_body

    @staticmethod
    def _node_q(node: Optional[str], extra: Optional[dict[str, Any]] = None) -> str:
        params: dict[str, str] = {}
        if node:
            params["node"] = node
        if extra:
            for k, v in extra.items():
                if v is not None and v != "":
                    params[k] = str(v)
        return ("?" + urllib.parse.urlencode(params)) if params else ""

    def available(self) -> bool:
        try:
            self.status()
            return True
        except EndloomError:
            return False

    def status(self) -> dict[str, Any]:
        return self._request("GET", "/status", timeout=5.0)

    def peers(self) -> list[dict[str, Any]]:
        return list(self._request("GET", "/peers", timeout=5.0).get("peers") or [])

    def create_env(self, name: str, *, driver: str = "native", image: str = "",
                   workdir: str = "", labels: Optional[dict[str, str]] = None,
                   node: Optional[str] = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"name": name, "driver": driver}
        if image:
            payload["image"] = image
        if workdir:
            payload["workdir"] = workdir
        if labels:
            payload["labels"] = labels
        return self._request("POST", "/envs" + self._node_q(node), payload)["env"]

    def list_envs(self, *, node: Optional[str] = None) -> list[dict[str, Any]]:
        return list(self._request("GET", "/envs" + self._node_q(node)).get("envs") or [])

    def destroy_env(self, env_name: str, *, node: Optional[str] = None) -> None:
        self._request("DELETE", f"/envs/{urllib.parse.quote(env_name, safe='')}" + self._node_q(node))

    def create_seat(self, env_name: str, principal: str, *, role: str = "owner",
                    access: str = "", command: str = "", ttl_seconds: int = 0,
                    cols: int = 120, rows: int = 36, node: Optional[str] = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "principal": principal,
            "role": role,
            "cols": cols,
            "rows": rows,
        }
        if access:
            payload["access"] = access
        if command:
            payload["command"] = command
        if ttl_seconds > 0:
            payload["ttl_seconds"] = ttl_seconds
        path = f"/envs/{urllib.parse.quote(env_name, safe='')}/seats" + self._node_q(node)
        return self._request("POST", path, payload)["seat"]

    def list_seats(self, env_name: str, *, node: Optional[str] = None) -> list[dict[str, Any]]:
        path = f"/envs/{urllib.parse.quote(env_name, safe='')}/seats" + self._node_q(node)
        return list(self._request("GET", path).get("seats") or [])

    def revoke_seat(self, env_name: str, seat_id: str, *, node: Optional[str] = None) -> None:
        path = (
            f"/envs/{urllib.parse.quote(env_name, safe='')}/seats/"
            f"{urllib.parse.quote(seat_id, safe='')}" + self._node_q(node)
        )
        self._request("DELETE", path)

    def seat_write(self, env_name: str, seat_ref: str, data: str | bytes,
                   *, node: Optional[str] = None) -> None:
        path = (
            f"/envs/{urllib.parse.quote(env_name, safe='')}/seats/"
            f"{urllib.parse.quote(seat_ref, safe='')}/write" + self._node_q(node)
        )
        if isinstance(data, bytes):
            payload = {"data_b64": base64.b64encode(data).decode("ascii")}
        else:
            payload = {"data": data}
        self._request("POST", path, payload)

    def seat_output(self, env_name: str, seat_ref: str, *, offset: int = 0,
                    node: Optional[str] = None) -> dict[str, Any]:
        path = (
            f"/envs/{urllib.parse.quote(env_name, safe='')}/seats/"
            f"{urllib.parse.quote(seat_ref, safe='')}/output"
            + self._node_q(node, {"offset": offset})
        )
        return self._request("GET", path)

    def seat_resize(self, env_name: str, seat_ref: str, cols: int, rows: int,
                    *, node: Optional[str] = None) -> None:
        path = (
            f"/envs/{urllib.parse.quote(env_name, safe='')}/seats/"
            f"{urllib.parse.quote(seat_ref, safe='')}/resize" + self._node_q(node)
        )
        self._request("POST", path, {"cols": cols, "rows": rows})

    def acl_allow(self, src: str, dst: str = "*", *, actions: Optional[list[str]] = None,
                  ports: Optional[list[int]] = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"src": src, "dst": dst, "actions": actions or ["*"]}
        if ports:
            payload["ports"] = ports
        return self._request("POST", "/acl", payload)["rule"]

    def create_tunnel(self, env_name: str, remote_port: int, *, local_port: int = 0,
                      node: Optional[str] = None) -> dict[str, Any]:
        return self._request("POST", "/tunnels", {
            "target_node": node or "",
            "env_name": env_name,
            "remote_port": remote_port,
            "local_port": local_port,
        })["tunnel"]

    def close_tunnel(self, tunnel_id: str) -> None:
        self._request("DELETE", f"/tunnels/{urllib.parse.quote(tunnel_id, safe='')}")

    def register_link_hook(self, url: str, secret: str, local_ref: str, account_id: str = "") -> str:
        res = self._request("POST", "/link/hook", {
            "url": url,
            "secret": secret,
            "local_ref": local_ref,
            "account_id": account_id,
        })
        return str(res.get("remote_ref") or "")

    def unregister_link_hook(self) -> None:
        self._request("DELETE", "/link/hook")

    def link_call(self, target_node: str, user_id: str, op: str, payload: dict[str, Any],
                  *, timeout: float = 15.0) -> dict[str, Any]:
        try:
            _status, body = self._raw_request("POST", "/link/call", {
                "target_node": target_node,
                "user_id": user_id,
                "op": op,
                "payload": payload,
            }, timeout=timeout)
            return body
        except EndloomError as exc:
            return {"ok": False, "error": str(exc)}


class EndloomSeatSession:
    """Drop-in replacement for laintas-cli's SubTerminalSession backed by an Endloom VM seat."""

    def __init__(self, client: EndloomClient, env_name: str, seat_id: str, *,
                 node: Optional[str] = None, command: str = "",
                 seat_info: Optional[dict[str, Any]] = None,
                 destroy_on_close: bool = False):
        self.client = client
        self.env_name = env_name
        self.seat_id = seat_id
        self.node = node
        self.seat_info = dict(seat_info or {})
        self.command = command or f"endloom:{(node + '/') if node else ''}{env_name}/{seat_id}"
        self.destroy_on_close = destroy_on_close
        self.command_lock = threading.RLock()
        self._offset = 0
        self._accumulated_bytes = bytearray()
        self._pending_chunks: list[bytes] = []
        self._alive = True
        self._returncode = -1
        self._closed = False

    def start(self) -> None:
        self.read_output(timeout=0.05)

    def send_keys(self, text: str) -> None:
        if self._closed:
            return
        self.client.seat_write(self.env_name, self.seat_id, text, node=self.node)

    def _ingest_response(self, res: dict[str, Any]) -> bytes:
        self._alive = bool(res.get("alive", False))
        self._returncode = int(res.get("exit_code", -1))
        b64 = res.get("output_b64")
        if isinstance(b64, str) and b64:
            chunk_bytes = base64.b64decode(b64)
        else:
            chunk_bytes = str(res.get("output") or "").encode("utf-8")
        total = int(res.get("total", self._offset))
        if total > self._offset:
            self._offset = total
        if chunk_bytes:
            self._accumulated_bytes.extend(chunk_bytes)
            if len(self._accumulated_bytes) > 256 * 1024:
                del self._accumulated_bytes[:-256 * 1024]
        return chunk_bytes

    def read_output(self, timeout: float = 0.2) -> str:
        if self._closed:
            return ""
        if self._pending_chunks:
            merged = b"".join(self._pending_chunks)
            self._pending_chunks.clear()
            return merged.decode("utf-8", errors="replace")
        deadline = time.monotonic() + max(0.0, float(timeout))
        while True:
            try:
                res = self.client.seat_output(
                    self.env_name, self.seat_id, offset=self._offset, node=self.node
                )
            except EndloomError:
                self._alive = False
                return ""
            chunk_bytes = self._ingest_response(res)
            if chunk_bytes:
                return chunk_bytes.decode("utf-8", errors="replace")
            if not self._alive or time.monotonic() >= deadline:
                return ""
            time.sleep(min(0.03, max(0.0, deadline - time.monotonic())))

    def resize(self, cols: int, rows: int) -> None:
        if not self._closed:
            self.client.seat_resize(self.env_name, self.seat_id, cols, rows, node=self.node)

    def is_alive(self) -> bool:
        if self._closed:
            return False
        try:
            res = self.client.seat_output(
                self.env_name, self.seat_id, offset=self._offset, node=self.node
            )
            chunk_bytes = self._ingest_response(res)
            if chunk_bytes:
                self._pending_chunks.append(chunk_bytes)
            return self._alive
        except EndloomError:
            self._alive = False
            return False

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._alive = False
        try:
            self.client.revoke_seat(self.env_name, self.seat_id, node=self.node)
        except EndloomError:
            pass
        if self.destroy_on_close:
            try:
                self.client.destroy_env(self.env_name, node=self.node)
            except EndloomError:
                pass

    @property
    def full_output(self) -> str:
        return self._accumulated_bytes.decode("utf-8", errors="replace")

    @property
    def raw_output(self) -> str:
        return self._accumulated_bytes.decode("utf-8", errors="replace")

    @property
    def output_total(self) -> int:
        return self._offset

    def output_from(self, offset: int) -> str:
        dropped = max(0, self._offset - len(self._accumulated_bytes))
        if offset <= dropped:
            return self._accumulated_bytes.decode("utf-8", errors="replace")
        rel = offset - dropped
        if rel >= len(self._accumulated_bytes):
            return ""
        return self._accumulated_bytes[rel:].decode("utf-8", errors="replace")

    @property
    def returncode(self) -> int:
        return self._returncode


class EndloomLinkBridge:
    """Wires terminal_link.Service's `remote:` transport directly onto Endloom's mesh.

    Eliminates fragile `ssh -L/-R` port-forwarding tunnels while preserving 100% of
    terminal_link's explicit offer/accept/commit/lease/incarnation safety invariants.
    """

    def __init__(self, service, client: EndloomClient):
        self.service = service
        self.client = client
        self.secret = secrets.token_hex(32)
        self.remote_ref = ""
        self._server: Optional[ThreadingHTTPServer] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> str:
        bridge = self

        class _HookHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_POST(self):
                try:
                    auth = self.headers.get("Authorization", "")
                    if not hmac.compare_digest(auth, "Bearer " + bridge.secret):
                        raise PermissionError("Unauthorized Endloom link hook call")
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length)
                    msg = json.loads(raw.decode("utf-8"))
                    reply = bridge.service.dispatch(
                        str(msg.get("source") or ""),
                        str(msg.get("user_id") or ""),
                        str(msg.get("op") or ""),
                        msg.get("payload") if isinstance(msg.get("payload"), dict) else {},
                    )
                except Exception as exc:
                    reply = {"ok": False, "error": str(exc)}
                body = json.dumps(reply, separators=(",", ":")).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except OSError:
                    pass

        class _Server(ThreadingHTTPServer):
            daemon_threads = True

        self._server = _Server(("127.0.0.1", 0), _HookHandler)
        port = self._server.server_port
        self._thread = threading.Thread(
            target=self._server.serve_forever, name="endloom-link-hook", daemon=True
        )
        self._thread.start()

        callback_url = f"http://127.0.0.1:{port}/link"
        self.remote_ref = self.client.register_link_hook(
            callback_url,
            self.secret,
            getattr(self.service.transport, "ref", ""),
            getattr(self.service, "user_id", ""),
        )

        # Attach onto terminal_link.LocalTransport's native remote hooks.
        self.service.transport.remote_source = lambda: self.remote_ref
        self.service.transport.remote_call = self._remote_call
        return self.remote_ref

    def _remote_call(self, target: str, op: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self.client.link_call(
            target,
            getattr(self.service, "user_id", ""),
            op,
            payload,
        )

    def close(self) -> None:
        try:
            self.client.unregister_link_hook()
        except EndloomError:
            pass
        if getattr(self.service, "transport", None) is not None:
            if getattr(self.service.transport, "remote_call", None) == self._remote_call:
                self.service.transport.remote_call = None
                self.service.transport.remote_source = None
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(2.0)
            self._thread = None


def attach_endloom_mesh(service, client: Optional[EndloomClient] = None) -> EndloomLinkBridge:
    """Attach an active terminal_link.Service to the local Endloom mesh daemon."""
    cli = client or EndloomClient()
    bridge = EndloomLinkBridge(service, cli)
    bridge.start()
    return bridge


OFFICIAL_ENDLOOM_DOMAIN = "endloom.laintas.com"
OFFICIAL_ENDLOOM_RELAY_URL = "wss://endloom.laintas.com/ws"


def is_official_laintas_relay_url(relay_url: str) -> bool:
    """Strictly verify a relay URL belongs to official Laintas HTTPS/WSS hosts.

    Mirrors edge_mcp.py's credential-isolation invariant: Laintas Capability JWTs
    must NEVER be transmitted to third-party or self-hosted relay servers.
    """
    try:
        parsed = urllib.parse.urlsplit(str(relay_url or "").strip())
        if parsed.scheme not in ("wss", "https") or not parsed.hostname:
            return False
        if parsed.username or parsed.password or parsed.port is not None:
            return False
        host = parsed.hostname.lower()
        return (
            host == "relay.laintas.com"
            or host.endswith(".relay.laintas.com")
            or host == "endloom.laintas.com"
            or host.endswith(".endloom.laintas.com")
        )
    except Exception:
        return False


def ensure_endloom_daemon(
    client: Optional[EndloomClient] = None,
    *,
    binary: Optional[str] = None,
    relay_url: str = "",
    relay_token: str = "",
    session_token: str = "",
    node_name: str = "",
    timeout: float = 5.0,
) -> EndloomClient:
    """Return a connected EndloomClient, auto-starting the local daemon if needed.

    When connecting to official ``endloom.laintas.com`` without an explicit
    ``relay_token``, if an already-authenticated ``laintas-cli`` *session_token*
    is provided, automatically registers this machine via ``/api/devices/register``
    using a short-lived Laintas Capability JWT so the user never signs in twice.
    """
    cli = client or EndloomClient()
    if cli.available():
        return cli
    import shutil
    import subprocess
    exe = binary or os.environ.get("ENDLOOM_BIN") or shutil.which("endloom")
    if not exe:
        candidate = "/root/endloom/bin/endloom"
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            exe = candidate
    if not exe:
        raise EndloomError("Endloom daemon is not running and 'endloom' binary was not found in PATH")
    effective_token = relay_token
    if not effective_token and session_token and relay_url and is_official_laintas_relay_url(relay_url):
        effective_token = register_endloom_device_from_laintas(
            session_token, relay_url, node_name=node_name
        )
    argv = [exe, "up", "--sock", cli.socket_path]
    if node_name:
        argv += ["--name", node_name]
    if relay_url:
        argv += ["--relay", relay_url]
    if effective_token:
        argv += ["--token", effective_token]
    subprocess.run(argv, capture_output=True, text=True, timeout=max(5.0, timeout), check=False)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cli.available():
            return cli
        time.sleep(0.08)
    raise EndloomError(f"Failed to start local Endloom daemon at {cli.socket_path}")


def register_endloom_device_from_laintas(
    session_token: str,
    relay_url: str = OFFICIAL_ENDLOOM_RELAY_URL,
    *,
    node_name: str = "",
    accounts_base: str = "https://accounts.laintas.com",
    timeout: float = 10.0,
) -> str:
    """Exchange an already-verified Laintas CLI session for a node-bound Endloom device key.

    Strictly refuses non-official relay URLs so Laintas credentials never leave
    official Laintas infrastructure.
    """
    if not is_official_laintas_relay_url(relay_url):
        raise EndloomError(
            f"Refusing to register Laintas credentials on non-official relay URL: {relay_url!r}"
        )
    cap_jwt = mint_laintas_relay_capability(
        session_token, relay_url, accounts_base=accounts_base, timeout=timeout
    )
    parsed = urllib.parse.urlsplit(relay_url.strip())
    conn = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=timeout)
    try:
        payload = json.dumps({
            "node_name": node_name or socket.gethostname(),
            "source": "laintas-cli",
        }).encode("utf-8")
        conn.request(
            "POST",
            "/api/devices/register",
            body=payload,
            headers={
                "Authorization": f"Bearer {cap_jwt}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status >= 300:
            raise EndloomError(f"Failed to register Endloom device (HTTP {resp.status})")
        data = json.loads(raw.decode("utf-8"))
        token = str(data.get("token") or "")
        if not token:
            raise EndloomError("Device registration response missing token")
        return token
    except OSError as exc:
        raise EndloomError(f"Cannot reach Endloom relay for device registration: {exc}") from exc
    finally:
        conn.close()


def mint_laintas_relay_capability(
    session_token: str,
    relay_url: str,
    *,
    accounts_base: str = "https://accounts.laintas.com",
    timeout: float = 10.0,
) -> str:
    """Mint a short-lived Ed25519 Laintas Capability JWT scoped for official Endloom/Relay.

    Refuses to mint/attach credentials unless *relay_url* strictly matches an official
    Laintas relay origin (never leaks Laintas tokens to self-hosted/third-party relays).
    """
    if not is_official_laintas_relay_url(relay_url):
        raise EndloomError(
            f"Refusing to attach Laintas Capability JWT to non-official relay URL: {relay_url!r}"
        )
    if not session_token:
        raise EndloomError("Missing Laintas session token")
    parsed = urllib.parse.urlsplit(accounts_base.rstrip("/"))
    if parsed.scheme != "https" or not parsed.hostname:
        raise EndloomError("accounts_base must be an HTTPS Laintas accounts origin")
    conn = http.client.HTTPSConnection(parsed.hostname, parsed.port or 443, timeout=timeout)
    try:
        body = json.dumps({"audiences": ["endloom.laintas.com", "relay.laintas.com"]}).encode("utf-8")
        conn.request(
            "POST",
            "/api/tokens/capability",
            body=body,
            headers={
                "X-Session-Token": session_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status >= 300:
            raise EndloomError(f"Failed to mint Laintas relay capability token (HTTP {resp.status})")
        data = json.loads(raw.decode("utf-8"))
        token = str(data.get("token") or "")
        if not token:
            raise EndloomError("Capability token response missing token")
        return token
    except OSError as exc:
        raise EndloomError(f"Cannot reach Laintas accounts service: {exc}") from exc
    finally:
        conn.close()
