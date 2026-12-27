"""Official Laintas Cloudflare Edge MCP client for Laintas CLI.

Mints short-lived Ed25519 Capability JWTs from `POST /api/tokens/capability`
using the CLI session token and speaks Streamable HTTP MCP (JSON-RPC 2.0)
directly to `https://mcp.laintas.com/{storage,vault,bot,messages,search,compute,relay}`.

Security invariant: Capability JWTs are ONLY ever attached when the target URL
strictly matches `https://mcp.laintas.com` (no userinfo, no port spoofing,
no redirects). Third-party MCP URLs never receive Laintas credentials.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
import uuid
from typing import Any, Optional

import requests

OFFICIAL_MCP_ORIGIN = "https://mcp.laintas.com"
DEFAULT_ACCOUNTS_BASE = "https://accounts.laintas.com"

OFFICIAL_MCP_ENDPOINTS: dict[str, str] = {
    "storage": f"{OFFICIAL_MCP_ORIGIN}/storage",
    "sqlite": f"{OFFICIAL_MCP_ORIGIN}/sqlite",
    "bot": f"{OFFICIAL_MCP_ORIGIN}/bot",
    "messages": f"{OFFICIAL_MCP_ORIGIN}/messages",
    "search": f"{OFFICIAL_MCP_ORIGIN}/search",
    "compute": f"{OFFICIAL_MCP_ORIGIN}/compute",
    "relay": f"{OFFICIAL_MCP_ORIGIN}/relay",
    "media": f"{OFFICIAL_MCP_ORIGIN}/media",
    "vault": f"{OFFICIAL_MCP_ORIGIN}/vault",
    "showcase": f"{OFFICIAL_MCP_ORIGIN}/showcase",
}


def is_official_laintas_origin(base_url: str) -> bool:
    """True only when *base_url* itself has an exact official Laintas HTTPS origin."""
    raw = str(base_url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlsplit(raw)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            return False
        origin = f"{parsed.scheme}://{parsed.netloc}"
        import backend_profiles
        return origin in backend_profiles.OFFICIAL_ORIGINS
    except Exception:
        return False


def unpack_tool_result(result: Any, tool: str = "") -> tuple[bool, dict, str]:
    """Unpack one EdgeMcpClient.call_tool result into ``(ok, payload, error)``."""
    if not isinstance(result, dict):
        return False, {}, f"MCP returned a malformed result for {tool or 'tool'}"
    blocks = result.get("content") or []
    texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict)]
    structured = result.get("structuredContent")
    payload: dict = structured if isinstance(structured, dict) else {}
    if not payload:
        for text in texts:
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            if isinstance(parsed, dict):
                payload = parsed
                break
    if result.get("isError"):
        err = ""
        if isinstance(payload.get("error"), dict):
            err = str(payload["error"].get("message") or payload["error"].get("code") or "")
        elif payload.get("error"):
            err = str(payload.get("error"))
        if not err:
            err = texts[0] if texts else f"{tool or 'tool'} failed"
        return False, payload, err
    if not payload and texts:
        payload = {"text": texts[0]}
    return True, payload, ""


def is_official_mcp_url(raw_url: str) -> bool:
    """Strictly verify target URL is https://mcp.laintas.com with no userinfo/port."""
    try:
        parsed = urllib.parse.urlsplit(str(raw_url or ""))
        return (
            parsed.scheme == "https"
            and parsed.hostname == "mcp.laintas.com"
            and parsed.port is None
            and parsed.username is None
            and parsed.password is None
        )
    except Exception:
        return False


class EdgeMcpClient:
    """Lightweight Streamable HTTP MCP client with auto-refreshing Capability JWT."""

    def __init__(
        self,
        session_token: str,
        accounts_base: str = DEFAULT_ACCOUNTS_BASE,
        timeout: float = 30.0,
        http_session: requests.Session | None = None,
    ) -> None:
        self._session_token = session_token
        self._accounts_base = accounts_base.rstrip("/")
        self._timeout = timeout
        self._http = http_session or requests.Session()
        self._cap_lock = threading.Lock()
        self._cap_token: str = ""
        self._cap_expires_at: float = 0.0

    def get_capability_token(self, force_refresh: bool = False) -> str:
        # The lock is held across the mint request on purpose: without it,
        # concurrent callers that all find the cache stale race to mint one
        # token each. The cache test runs again inside the lock, so the
        # losers reuse the winner's token instead of minting their own.
        with self._cap_lock:
            return self._get_capability_token_locked(force_refresh)

    def _get_capability_token_locked(self, force_refresh: bool = False) -> str:
        now = time.time()
        if not force_refresh and self._cap_token and now < self._cap_expires_at - 60:
            return self._cap_token
        if not self._session_token:
            raise RuntimeError("Missing Laintas session token")
        resp = self._http.post(
            f"{self._accounts_base}/api/tokens/capability",
            headers={
                "X-Session-Token": self._session_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            json={"audiences": ["mcp.laintas.com", "storage.laintas.com", "relay.laintas.com"]},
            timeout=min(self._timeout, 10.0),
            allow_redirects=False,
        )
        if not resp.ok:
            raise RuntimeError(f"Failed to mint capability token (HTTP {resp.status_code})")
        data = resp.json()
        token = str(data.get("token") or "")
        if not token:
            raise RuntimeError("Capability token response missing token")
        ttl = max(60, int(data.get("expires_in") or 600))
        self._cap_token = token
        self._cap_expires_at = now + ttl
        return token

    def _rpc(self, url: str, method: str, params: dict[str, Any] | None = None, retried: bool = False) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "MCP-Protocol-Version": "2025-11-25",
        }
        official = is_official_mcp_url(url)
        if official:
            headers["Authorization"] = f"Bearer {self.get_capability_token(force_refresh=retried)}"

        req_id = str(uuid.uuid4())
        resp = self._http.post(
            url,
            headers=headers,
            json={"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}},
            timeout=self._timeout,
            allow_redirects=False,
        )
        if resp.status_code == 401 and official and not retried:
            return self._rpc(url, method, params=params, retried=True)
        if not resp.ok:
            raise RuntimeError(f"MCP {method} HTTP {resp.status_code}: {resp.text[:200]}")
        body = resp.json()
        if "error" in body:
            raise RuntimeError(f"MCP RPC error: {json.dumps(body['error'])}")
        return body.get("result") or {}

    def list_tools(self, service_or_url: str) -> list[dict[str, Any]]:
        url = OFFICIAL_MCP_ENDPOINTS.get(service_or_url, service_or_url)
        result = self._rpc(url, "tools/list", {})
        return list(result.get("tools") or [])

    def call_tool(self, service_or_url: str, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        url = OFFICIAL_MCP_ENDPOINTS.get(service_or_url, service_or_url)
        return self._rpc(url, "tools/call", {"name": tool_name, "arguments": arguments or {}})


_CLIENT_LOCK = threading.RLock()
_CLIENT_CACHE: dict[tuple[str, float], EdgeMcpClient] = {}


def client_for_session(
    session: Optional[dict],
    *,
    timeout: float = 30.0,
) -> Optional[EdgeMcpClient]:
    """Return a cached EdgeMcpClient for a signed-in Laintas session, or None."""
    token = str((session or {}).get("token") or "").strip()
    if not token:
        return None
    key = (token, float(timeout))
    with _CLIENT_LOCK:
        cached = _CLIENT_CACHE.get(key)
        if cached is not None:
            return cached
        # Keep the cache bounded if sessions rotate inside a long-lived process.
        if len(_CLIENT_CACHE) >= 8:
            _CLIENT_CACHE.clear()
        client = EdgeMcpClient(session_token=token, timeout=float(timeout))
        _CLIENT_CACHE[key] = client
        return client
