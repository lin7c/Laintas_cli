"""MCP client manager for laintas_cli — Phase 3c.

Bridges the async `mcp` Python SDK to laintas's synchronous Tool registry.

Architecture
------------
                 main thread (REPL / agent loop)
                       │  sync calls
                       ▼
                 MCPManager._submit(coro)
                       │  run_coroutine_threadsafe
                       ▼
             dedicated background asyncio loop thread
                       │
                  ┌────┴────┐
                  ▼         ▼
              MCPServer  MCPServer ...    (one per configured server,
              stdio_client + ClientSession  kept open via AsyncExitStack)

Each configured MCP server runs as a child subprocess (npx / uvx /
custom) speaking JSON-RPC over stdio. On connect we initialize, list
tools, and register each tool with the global ToolRegistry tagged
`source="mcp:<server>"`. Tool invocations are submitted back into the
loop and the result is awaited synchronously by the caller (with a
configurable per-call timeout).

If the `mcp` package isn't installed, this module still imports cleanly
— every operation returns a friendly "MCP SDK not installed" error so
the CLI keeps working without it.

Config file: ~/.laintas/mcp.json
{
  "servers": {
    "filesystem": {
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
      "env": {},
      "cwd": null,
      "enabled": true,
      "call_timeout": 30
    },
    "some-remote": {
      "transport": "http",
      "url": "https://example.com/mcp",
      "enabled_tools": ["only_this_one"],
      "defaults": {"only_this_one": {"model": "pinned-by-user"}},
      "call_timeout": 90
    }
  }
}

A server entry is either a stdio subprocess (`command`/`args`/`env`) or a
remote Streamable HTTP endpoint (`transport: "http"` + `url`). Both kinds
accept `enabled_tools` (allowlist, wins) / `disabled_tools` (denylist) to
filter which of the server's tools get registered, and `defaults`:
per-tool argument defaults that fill in only what the caller omitted.

First-party servers in BUILTIN_SERVERS() are registered in code, never
written into the user config; the config file may only carry an
override-only entry ({"enabled": false}) to switch one off. A complete
user definition with the same name retains its identity and trust checks.
Rename it in mcp.json to restore the official service under that name.

A built-in entry may instead declare `local_adapter`:
"<module>:<function>" naming a first-party adapter whose function
returns the Tool objects to register for that server. This exists for
official services whose raw MCP tools need a local half (for example
byte movement the service deliberately keeps off the wire). The hook is
honoured only for built-in entries: _normalize_server_entry strips it
from user config, so a config file can never aim it at arbitrary code.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import json
import os
import re
import threading
import time
import traceback
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from tools import Tool, ToolCtx, get_registry


# ── Lazy MCP SDK import — never let it block module import ──────────────
try:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    MCP_AVAILABLE = True
    MCP_IMPORT_ERROR: Optional[str] = None
except Exception as _e:
    ClientSession = None       # type: ignore
    StdioServerParameters = None  # type: ignore
    stdio_client = None        # type: ignore
    MCP_AVAILABLE = False
    MCP_IMPORT_ERROR = f"{type(_e).__name__}: {_e}"

# Streamable HTTP transport (for `transport: "http"` server entries) rides
# on the same SDK plus httpx; both stay optional so a stdio-only install
# keeps importing cleanly.
try:
    from mcp.client.streamable_http import streamable_http_client
except Exception:
    streamable_http_client = None  # type: ignore
try:
    import httpx
except Exception:
    httpx = None  # type: ignore


import json_store
import paths
import trust_store

CONFIG_PATH = paths.account_path("MCP_FILE")
# Per tool call. MCP servers front real work — a database query, a page scrape,
# a remote API — and 30s cut off the slow-but-fine ones as if they had hung,
# with nothing to show for the wait. Per-server `call_timeout` in mcp.json still
# overrides this (clamped to 300s), so a known-fast server can tighten it.
DEFAULT_CALL_TIMEOUT = 120.0
CONNECT_TIMEOUT = 15.0          # seconds — per server initialize
LIST_TOOLS_TIMEOUT = 10.0
ALLOWED_CAPABILITIES = {
    "fs.read", "fs.write", "process.exec", "network", "browser.mutate",
    "agent.control", "core.other",
}


# ── Laintas session access (for `auth: "laintas-session"` entries) ───
# The CLI's session lives in the account's session.json and is normally
# read by laintas_cli.load_session(); the manager cannot import that
# module (it imports this one), so the entry point may inject its loader
# via set_session_provider(). The fallback below reads the same file
# through paths, with the same account guard load_session() applies.

_SESSION_PROVIDER = None


def set_session_provider(provider) -> None:
    """Inject the host's session loader (callable returning a dict)."""
    global _SESSION_PROVIDER
    _SESSION_PROVIDER = provider


def _load_cli_session() -> dict:
    try:
        path = paths.account_path("SESSION_FILE")
    except Exception:
        path = paths.SESSION_FILE
    if not path.is_file() or not paths.ensure_private_file(path):
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    if (paths.ACCOUNT_USER_ID
            and str(value.get("userId") or "") != paths.ACCOUNT_USER_ID):
        return {}
    return value


def current_cli_session() -> dict:
    if _SESSION_PROVIDER is not None:
        try:
            value = _SESSION_PROVIDER()
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}
    return _load_cli_session()


def _backend_profile():
    """Resolve the active backend profile exactly like tools.py does."""
    import backend_profiles
    backend_url = os.environ.get("LAINTAS_BACKEND", "https://laintas.com")
    try:
        profile = backend_profiles.resolve(backend_url)
    except ValueError:
        profile = backend_profiles.BackendProfile(
            "safe-fallback", "official", "https://laintas.com")
    return backend_profiles, profile


def _laintas_session_headers(url: str) -> dict:
    """Auth headers for an `auth: "laintas-session"` HTTP server.

    Fail-closed, mirroring backend_profiles.request_auth: credentials are
    produced only when the resolved profile sends Laintas credentials at
    all, and they are attached only to URLs under that profile's own base
    URL -- an overridden or third-party URL receives nothing.
    """
    backend_profiles, profile = _backend_profile()
    if not profile.sends_laintas_credentials:
        return {}
    base = profile.base_url.rstrip("/")
    if url.rstrip("/") != base and not url.startswith(base + "/"):
        return {}
    session = current_cli_session()
    headers, cookies = backend_profiles.request_auth(profile, session)
    headers = {k: v for k, v in dict(headers).items() if k != "Content-Type"}
    if "Authorization" not in headers:
        token = str(session.get("token") or "").strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
    if cookies:
        headers["Cookie"] = "; ".join(
            f"{k}={v}" for k, v in dict(cookies).items())
    return headers


#: Config snapshot of the connect_all_enabled() batch currently running
#: on this context, if any. connect() reads it instead of re-loading the
#: config file twice per server; a context variable (not an argument) so
#: the many existing connect(name, cfg) call sites -- and the tests that
#: stub them -- keep their exact shape, and asyncio.to_thread carries it
#: into the concurrent connects.
_CONNECT_CFG: contextvars.ContextVar = contextvars.ContextVar(
    "laintas_mcp_connect_cfg", default=None)


# ── Capability-token access (for `auth: "laintas-capability"`) ─────
# Official mcp.laintas.com endpoints take short-lived capability JWTs,
# minted from the CLI session by edge_mcp.EdgeMcpClient. The httpx auth
# flow below asks that client for a token on every request, so a
# long-lived MCP connection keeps working across token expiry: the
# client caches until shortly before expiry and re-mints after it.

def _capability_auth_flow_class():
    """Build the httpx.Auth subclass lazily (httpx may be missing)."""
    if httpx is None:
        return None

    class _CapabilityAuth(httpx.Auth):
        def __init__(self, session_token: str):
            import edge_mcp
            # Reuse the process-wide cached client for this session when
            # one exists, so its minted token (and refresh state) is shared
            # with every other official-MCP caller instead of duplicated.
            self._edge = (edge_mcp.client_for_session({"token": session_token})
                          or edge_mcp.EdgeMcpClient(session_token=session_token))

        async def async_auth_flow(self, request):
            import edge_mcp
            if not edge_mcp.is_official_mcp_url(str(request.url)):
                raise RuntimeError(
                    "refusing to send capability token to non-official URL")
            edge = self._edge
            with edge._cap_lock:
                cached = (edge._cap_token
                          if edge._cap_token and time.time() < edge._cap_expires_at - 60
                          else None)
            if cached:
                token = cached
            else:
                token = await asyncio.to_thread(edge.get_capability_token)
            request.headers["Authorization"] = f"Bearer {token}"
            response = yield request
            if response.status_code == 401:
                token = await asyncio.to_thread(
                    edge.get_capability_token, True)
                request.headers["Authorization"] = f"Bearer {token}"
                yield request

    return _CapabilityAuth


def _laintas_capability_client(url: str):
    """An httpx.AsyncClient carrying capability auth for one MCP URL.

    Fail-closed, mirroring edge_mcp's own invariant: capability tokens
    are minted only for the strict official origin
    (https://mcp.laintas.com, no userinfo, no explicit port), and only
    when the CLI is signed in. Anything else raises instead of sending
    a request without credentials.
    """
    import edge_mcp
    if not edge_mcp.is_official_mcp_url(url):
        raise RuntimeError(
            "laintas-capability auth is only for https://mcp.laintas.com URLs")
    session = current_cli_session()
    token = str(session.get("token") or "").strip()
    if not token:
        raise RuntimeError("not signed in (no Laintas session token)")
    auth_cls = _capability_auth_flow_class()
    if auth_cls is None:
        raise RuntimeError("httpx unavailable for capability auth")
    return httpx.AsyncClient(
        auth=auth_cls(token),
        timeout=httpx.Timeout(300.0),
        follow_redirects=False,
    )


# ── Built-in first-party servers ─────────────────────────────────────

MEDIA_MCP_URL_ENV = "LAINTAS_MEDIA_MCP_URL"
MEDIA_MCP_URL = "https://mcp.laintas.com/media"

BUILTIN_SERVER_NOTES: dict[str, str] = {
    "media": "Official Laintas image & video generation (mcp.media.generate_image, generate_video).",
    "storage": "Official Laintas cloud storage — backs /shared, /handoff sync, /extensions publish, and mcp.storage.* tools.",
    "messages": "Official Laintas inbox MCP tools (mcp.messages.*) for the AI agent. L> inbox sync works independently.",
    "search": "Official Laintas Search MCP — integrated fallback tier (laintas_gateway) in web.search (runs only after free engines fail).",
    "sqlite": "Official Laintas SQLite Cloud MCP (hosted & synced databases, SQL queries, snapshots).",
    "bot": "Official Helpwow Cloud Desktop MCP (start/stop container, Kernel RPC, VNC tickets).",
    "compute": "Official Laintas Compute MCP (home-GPU devices & traffic availability).",
}


def is_server_enabled(name: str) -> bool:
    """Return True iff *name* exists in the merged MCP config and is enabled."""
    cfg = MCPManager.load_config().get("servers", {})
    entry = cfg.get(name)
    if not isinstance(entry, dict):
        return False
    if name in BUILTIN_SERVERS() and not entry.get("builtin"):
        # A custom namesake cannot opt the user into a first-party service.
        return False
    return bool(entry.get("enabled", True))


def BUILTIN_SERVERS() -> dict:
    """First-party MCP servers registered by the CLI itself.

    `media` is the Laintas media generation service, exposed only through
    its two generation tools: its chat tool would nest a language model
    inside the CLI's own language loop, and its model listing is a
    client-side concern, so neither is registered here.

    The canonical entry is the unified MCP gateway
    (https://mcp.laintas.com/media) with capability-token auth, the same
    shape as every other official endpoint. LAINTAS_MEDIA_MCP_URL can
    still point the entry elsewhere (a local stub, the legacy
    laintas.com/mcp/media origin); a non-gateway URL falls back to
    session-token auth, which is what those origins accept.
    """
    override = os.environ.get(MEDIA_MCP_URL_ENV, "").strip()
    if override:
        media_url = override.rstrip("/")
        try:
            import edge_mcp
            media_auth = ("laintas-capability"
                          if edge_mcp.is_official_mcp_url(media_url)
                          else "laintas-session")
        except Exception:
            media_auth = "laintas-session"
    else:
        media_url = MEDIA_MCP_URL
        media_auth = "laintas-capability"
    return {
        "media": {
            "transport": "http",
            "url": media_url,
            "auth": media_auth,
            "enabled": True,
            "call_timeout": 90.0,
            "capabilities": ["network"],
            "enabled_tools": ["generate_image", "generate_video"],
            "builtin": True,
        },
        "storage": {
            # The storage service's raw MCP tools only mint presigned
            # URLs and list flat pages; the agent-facing tools need a
            # local half (byte movement, folder aggregation, private
            # file checks, delete approval). storage_mcp_bridge is that
            # half: it speaks to this same endpoint through
            # edge_mcp.EdgeMcpClient and registers mcp.storage.* tools.
            "transport": "http",
            "url": "https://mcp.laintas.com/storage",
            "auth": "laintas-capability",
            "enabled": True,
            "call_timeout": 120.0,
            "capabilities": ["network", "fs.read", "fs.write"],
            "local_adapter": "storage_mcp_bridge:register_tools",
            "builtin": True,
        },
        # Only request a user action and inspect receipts. The local /password vault
        # never hands its contents or PIN to a model or to the MCP gateway.
        "vault": {
            "transport": "http",
            "url": "https://mcp.laintas.com/vault",
            "auth": "laintas-capability",
            "enabled": True,
            "call_timeout": 20.0,
            "capabilities": ["network"],
            "enabled_tools": ["vault_status", "vault_request_access", "vault_request_save",
                              "vault_request_file", "vault_request_status", "vault_list_grants",
                              "vault_revoke_grant"],
            "builtin": True,
        },
        # Optional official MCP services on https://mcp.laintas.com.
        # Kept disabled by default so unused tool schemas do not spend
        # prompt context or startup latency; enable any of them with
        # `/mcp enable <name>` + `/mcp connect <name>`.
        "messages": {
            "transport": "http",
            "url": "https://mcp.laintas.com/messages",
            "auth": "laintas-capability",
            "enabled": False,
            "call_timeout": 30.0,
            "capabilities": ["network"],
            "builtin": True,
        },
        "search": {
            # Integrated into built-in web.search as the metered laintas_gateway
            # fallback tier (runs only after free engines fail). Registered via
            # local_adapter returning [] so no duplicate paid-first tool schema
            # is exposed to the model, while /mcp cleanly shows and toggles it.
            "transport": "http",
            "url": "https://mcp.laintas.com/search",
            "auth": "laintas-capability",
            "enabled": True,
            "call_timeout": 45.0,
            "capabilities": ["network"],
            "local_adapter": "web_search:register_mcp_fallback",
            "integrated_in": "web.search (laintas_gateway fallback)",
            "builtin": True,
        },
        "sqlite": {
            "transport": "http",
            "url": "https://mcp.laintas.com/sqlite",
            "auth": "laintas-capability",
            "enabled": False,
            "call_timeout": 60.0,
            "capabilities": ["network"],
            "builtin": True,
        },
        "bot": {
            "transport": "http",
            "url": "https://mcp.laintas.com/bot",
            "auth": "laintas-capability",
            "enabled": False,
            "call_timeout": 90.0,
            "capabilities": ["network"],
            "builtin": True,
        },
        "compute": {
            "transport": "http",
            "url": "https://mcp.laintas.com/compute",
            "auth": "laintas-capability",
            "enabled": False,
            "call_timeout": 30.0,
            "capabilities": ["network"],
            "builtin": True,
        },
    }


# ── Generic per-server tool filtering / argument defaults ────────────

def _tool_allowed(config: dict, tool_name: str) -> bool:
    """Whether one of a server's tools may be registered.

    `enabled_tools` is an allowlist and wins when present and non-empty;
    `disabled_tools` is a denylist consulted otherwise.
    """
    enabled = config.get("enabled_tools")
    if isinstance(enabled, list) and enabled:
        return tool_name in enabled
    disabled = config.get("disabled_tools")
    if isinstance(disabled, list):
        return tool_name not in disabled
    return True


def _merge_tool_defaults(config: dict, tool_name: str, params) -> dict:
    """Fill a tool call's arguments from the server's configured defaults.

    Caller-supplied arguments always win; defaults only fill gaps.
    """
    merged: dict = {}
    defaults = config.get("defaults")
    if isinstance(defaults, dict):
        per_tool = defaults.get(tool_name)
        if isinstance(per_tool, dict):
            merged.update(per_tool)
    merged.update(params or {})
    return merged


def _builtin_override(raw) -> bool:
    return isinstance(raw, dict) and set(raw) <= {"enabled"}


def _normalize_server_entry(cfg: dict) -> Optional[dict]:
    """Validate one raw server entry (stdio or http); None drops it."""
    if not isinstance(cfg, dict):
        return None
    caps = cfg.get("capabilities", ["core.other"])
    if (not isinstance(caps, list)
            or not all(isinstance(cap, str) and cap in ALLOWED_CAPABILITIES
                       for cap in caps)):
        return None
    normalized = dict(cfg)
    # local_adapter names code to import and run; only built-in entries
    # (which never pass through here) may declare one.
    for key in ("builtin", "local_adapter", "integrated_in"):
        normalized.pop(key, None)
    normalized["capabilities"] = caps
    try:
        normalized["call_timeout"] = max(
            1.0, min(float(cfg.get("call_timeout", DEFAULT_CALL_TIMEOUT)), 300.0))
    except (TypeError, ValueError):
        normalized["call_timeout"] = DEFAULT_CALL_TIMEOUT
    for key in ("enabled_tools", "disabled_tools"):
        value = cfg.get(key)
        if value is not None:
            if (not isinstance(value, list)
                    or not all(isinstance(v, str) for v in value)):
                return None
            normalized[key] = list(value)
    defaults = cfg.get("defaults")
    if defaults is not None:
        if (not isinstance(defaults, dict)
                or not all(isinstance(k, str) and isinstance(v, dict)
                           for k, v in defaults.items())):
            return None
        normalized["defaults"] = defaults
    if cfg.get("transport") == "http":
        url = cfg.get("url")
        if (not isinstance(url, str)
                or not url.strip().startswith(("http://", "https://"))):
            return None
        auth = cfg.get("auth")
        if auth not in (None, "", "laintas-session", "laintas-capability"):
            return None
        normalized["transport"] = "http"
        normalized["url"] = url.strip()
        normalized["auth"] = auth or ""
        return normalized
    command = cfg.get("command")
    args = cfg.get("args", [])
    env = cfg.get("env", {})
    if (not isinstance(command, str) or not command.strip()
            or not isinstance(args, list)
            or not all(isinstance(v, str) for v in args)
            or not isinstance(env, dict)
            or not all(isinstance(k, str) and isinstance(v, (str, int, float, bool))
                       for k, v in env.items())):
        return None
    normalized["command"] = command.strip()
    normalized["args"] = args
    normalized["env"] = env
    return normalized


# ── Per-server state ───────────────────────────────────────────────────

@dataclass
class MCPServer:
    name: str
    config: dict
    status: str = "down"               # down / connecting / up / error
    last_error: Optional[str] = None
    tools: list = field(default_factory=list)   # mcp.types.Tool list
    _session: Any = None               # ClientSession when up
    _exit_stack: Any = None            # AsyncExitStack when up
    _owner_task: Any = None            # Dedicated asyncio.Task owning the stack
    _close_event: Any = None           # Signals _owner_task to exit cleanly

    def call_timeout(self) -> float:
        try:
            return float(self.config.get("call_timeout") or DEFAULT_CALL_TIMEOUT)
        except (TypeError, ValueError):
            return DEFAULT_CALL_TIMEOUT


# ── Manager ────────────────────────────────────────────────────────────

class MCPManager:
    """Owns a single background asyncio loop and one MCPServer per config entry."""

    def __init__(self):
        self.servers: dict[str, MCPServer] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._loop_ready = threading.Event()
        self._lock = threading.RLock()
        self._shutting_down = False
        self._startup_done = threading.Event()
        self._startup_done.set()
        self._connect_inflight: dict[str, Any] = {}

    def is_connecting(self, name: Optional[str] = None) -> bool:
        with self._lock:
            if name is not None:
                if name in self._connect_inflight:
                    return True
                srv = self.servers.get(name)
                return bool(srv is not None and srv.status == "connecting")
            return bool(self._connect_inflight) or any(
                srv.status == "connecting" for srv in self.servers.values())

    def wait_startup(self, timeout: Optional[float] = None) -> bool:
        return self._startup_done.wait(timeout=timeout)

    # ── Loop lifecycle ────────────────────────────────────────────────
    def _ensure_loop(self) -> bool:
        if not MCP_AVAILABLE:
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        self._loop_ready.clear()
        self._thread = threading.Thread(target=self._run_loop, daemon=True,
                                         name="laintas-mcp-loop")
        self._thread.start()
        self._loop_ready.wait(timeout=2.0)
        return self._loop is not None

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop_ready.set()
        try:
            self._loop.run_forever()
        finally:
            try:
                loop = self._loop
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()
            except Exception:
                pass

    def _submit(self, coro, timeout: float):
        """Run a coroutine on the manager's loop, block until result or timeout."""
        if self._loop is None:
            raise RuntimeError("MCP loop not started")
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        try:
            return fut.result(timeout=timeout)
        except TimeoutError:
            fut.cancel()
            raise

    def shutdown(self):
        """Disconnect every server then stop the loop. Best-effort, idempotent."""
        with self._lock:
            self._shutting_down = True
        if self._loop is None:
            self._disconnect_many(list(self.servers), timeout=1.0)
            return
        # Schedule disconnects, wait briefly, then stop the loop.
        self._disconnect_many(list(self.servers), timeout=3.0)
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread and self._thread is not threading.current_thread():
                self._thread.join(timeout=2.0)
        except Exception:
            pass

    # ── Config ────────────────────────────────────────────────────────
    @staticmethod
    def load_config() -> dict:
        servers: dict = {}
        raw_servers: dict = {}
        if CONFIG_PATH.is_file() and paths.ensure_private_file(CONFIG_PATH):
            try:
                with CONFIG_PATH.open("r", encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict) and isinstance(data.get("servers"), dict):
                raw_servers = data["servers"]
                for name, cfg in raw_servers.items():
                    if (not isinstance(name, str)
                            or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", name)
                            or not isinstance(cfg, dict)):
                        continue
                    normalized = _normalize_server_entry(cfg)
                    if normalized is not None:
                        servers[name] = normalized
        # Preserve existing custom definitions. Only an enabled-only entry
        # may override a first-party default.
        for name, entry in BUILTIN_SERVERS().items():
            if name in raw_servers and not _builtin_override(raw_servers[name]):
                continue
            merged = dict(entry)
            raw = raw_servers.get(name)
            if isinstance(raw, dict) and "enabled" in raw:
                merged["enabled"] = bool(raw["enabled"])
            servers[name] = merged
        return {"servers": servers}

    @staticmethod
    def write_template_config() -> tuple[bool, str]:
        if CONFIG_PATH.exists():
            return False, f"already exists: {CONFIG_PATH}"
        template = {
            "servers": {
                "filesystem_example": {
                    "command": "npx",
                    "args": ["-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
                    "env": {},
                    "enabled": False,
                    "call_timeout": 30,
                    "capabilities": ["fs.read", "fs.write"],
                }
            }
        }
        try:
            CONFIG_PATH.write_text(json.dumps(template, indent=2), encoding="utf-8")
            try:
                CONFIG_PATH.chmod(0o600)
            except OSError:
                pass
            return True, str(CONFIG_PATH)
        except OSError as e:
            return False, str(e)

    # ── Config mutation (raw) ────────────────────────────────────
    # load_config() normalizes and silently drops entries it cannot
    # validate; edits must work on the raw document so unknown fields and
    # not-yet-valid entries survive a remove/enable/disable untouched.
    @staticmethod
    def load_raw_config() -> dict:
        if not paths.ensure_private_file(CONFIG_PATH):
            raise ValueError("MCP configuration is not a private file")
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            if CONFIG_PATH.is_symlink():
                raise ValueError("Broken MCP configuration link")
            return {"servers": {}}
        if not isinstance(data, dict) or not isinstance(data.get("servers"), dict):
            raise ValueError("Expected an MCP configuration with a servers object")
        return data

    @staticmethod
    def save_raw_config(data: dict) -> tuple[bool, str]:
        try:
            json_store.save_json_atomic(CONFIG_PATH, data, newline=True, mode=0o600)
            return True, str(CONFIG_PATH)
        except OSError as e:
            return False, str(e)

    def trusted_server_names(self) -> list[str]:
        """Servers whose current config hash carries a trust approval."""
        names = []
        for name in self.load_config().get("servers", {}):
            status = trust_store.extension_status("mcp", name, CONFIG_PATH)
            if status.get("trusted"):
                names.append(name)
        return names

    def remove_server(self, name: str) -> tuple[bool, str, list[str]]:
        """Delete one server entry from the config file.

        Also disconnects the server and revokes its trust record. Trust is
        granted against the hash of the whole config file, so every other
        previously trusted server goes stale the moment the file changes;
        their names come back in the third element so the caller can warn.
        """
        with self._lock:
            try:
                data = self.load_raw_config()
            except (OSError, ValueError) as exc:
                return False, f"Cannot edit {CONFIG_PATH}: {exc}", []
            servers = data["servers"]
            if name in BUILTIN_SERVERS() and _builtin_override(servers.get(name, {})):
                return False, f"{name} is a built-in server and cannot be removed. Disable it instead.", []
            if name not in servers:
                return False, f"no server '{name}' in config", []
            stale = [n for n in self.trusted_server_names() if n != name]
            del servers[name]
            ok, msg = self.save_raw_config(data)
            if not ok:
                return False, msg, []
            self.disconnect(name)
            trust_store.revoke_extension("mcp", name)
            return True, f"removed '{name}' from {CONFIG_PATH}", stale

    def set_server_enabled(self, name: str, enabled: bool) -> tuple[bool, str, list[str]]:
        """Edit only the switch, preserving user fields even for reserved names."""
        with self._lock:
            try:
                data = self.load_raw_config()
            except (OSError, ValueError) as exc:
                return False, f"Cannot edit {CONFIG_PATH}: {exc}", []
            servers = data["servers"]
            default = BUILTIN_SERVERS().get(name)
            if default is not None:
                servers.setdefault(name, {})
            entry = servers.get(name)
            if not isinstance(entry, dict):
                return False, f"no valid server '{name}' in config", []
            default_enabled = default.get("enabled", True) if default and _builtin_override(entry) else True
            state = "enabled" if enabled else "disabled"
            if bool(entry.get("enabled", default_enabled)) == enabled:
                if not enabled:
                    self.disconnect(name)
                return True, f"'{name}' is already {state}", []
            stale = [n for n in self.trusted_server_names() if n != name]
            entry["enabled"] = enabled
            ok, msg = self.save_raw_config(data)
            if not ok:
                return False, msg, []
            if not enabled:
                self.disconnect(name)
            return True, f"'{name}' {state}", stale

    # ── Connect / Disconnect ─────────────────────────────────────────
    def connect_all_enabled(self) -> list[tuple[str, bool, str]]:
        cfg = self.load_config()
        token = _CONNECT_CFG.set(cfg)
        try:
            return self._connect_all_enabled(cfg)
        finally:
            _CONNECT_CFG.reset(token)

    def _connect_all_enabled(self, cfg: dict) -> list[tuple[str, bool, str]]:
        servers = cfg.get("servers", {})
        # Connect instant local-adapter built-ins (such as storage) before
        # remote HTTP or stdio servers so local tools are ready immediately.
        ordered = sorted(
            servers.items(),
            key=lambda item: (
                0 if item[1].get("local_adapter") else 1 if item[0] == "media" else 2,
                item[0],
            ),
        )
        if not MCP_AVAILABLE:
            # Local-adapter built-ins never touch the SDK; register
            # those even when it is missing, and report the rest as
            # unavailable exactly as before.
            results = []
            for name, sc in ordered:
                if self._shutting_down:
                    break
                if sc.get("builtin") and sc.get("local_adapter"):
                    if not sc.get("enabled", True):
                        results.append((name, False, "disabled"))
                        continue
                    results.append((name, *self.connect(name, sc)))
                else:
                    results.append((name, False,
                                    f"mcp package not installed: {MCP_IMPORT_ERROR}"))
            return results
        results: list = []
        pending: list[tuple[str, dict]] = []
        slots: list[int] = []
        for name, sc in ordered:
            if self._shutting_down:
                break
            if not sc.get("enabled", True):
                results.append((name, False, "disabled"))
                continue
            if sc.get("builtin") and sc.get("local_adapter"):
                # Instant local adapters connect first, in line, so local
                # tools are registered before any network wait begins.
                results.append((name, *self.connect(name, sc)))
                continue
            slots.append(len(results))
            results.append(None)
            pending.append((name, sc))
        if pending:
            outcomes = self._connect_concurrently(pending, cfg)
            for slot, outcome in zip(slots, outcomes):
                results[slot] = outcome
        return results

    def _connect_concurrently(self, pending: list, cfg: dict) -> list:
        """Connect the non-local servers concurrently, keeping order.

        Each connect is blocking (it waits on the manager loop), so the
        gather fans them out with asyncio.to_thread on that loop; results
        are reassembled in `pending` order and a failure becomes that
        server's (False, message) entry instead of sinking the batch.
        """
        if len(pending) <= 1 or not self._ensure_loop():
            return [(name, *self.connect(name, sc))
                    for name, sc in pending]

        async def _gather():
            return await asyncio.gather(
                *(asyncio.to_thread(self.connect, name, sc)
                  for name, sc in pending),
                return_exceptions=True)

        try:
            outcomes = asyncio.run_coroutine_threadsafe(
                _gather(), self._loop).result()
        except Exception:
            return [(name, *self.connect(name, sc))
                    for name, sc in pending]
        results = []
        for (name, _sc), outcome in zip(pending, outcomes):
            if isinstance(outcome, Exception):
                results.append((name, False,
                                f"{type(outcome).__name__}: {outcome}"))
            else:
                ok, msg = outcome
                results.append((name, ok, msg))
        return results

    def start_background_connect(self, on_complete=None) -> threading.Thread:
        """Connect all enabled MCP servers silently on a daemon thread."""
        with self._lock:
            self._shutting_down = False
            self._startup_done.clear()

        def _worker():
            results: list[tuple[str, bool, str]] = []
            try:
                results = self.connect_all_enabled()
            except Exception:
                results = []
            finally:
                self._startup_done.set()
            if callable(on_complete) and not self._shutting_down:
                try:
                    on_complete(results)
                except Exception:
                    pass

        thread = threading.Thread(
            target=_worker, daemon=True, name="laintas-mcp-startup")
        thread.start()
        return thread

    def connect_async(self, name: str, on_complete=None) -> tuple[bool, str]:
        """Start connecting *name* on a background thread without blocking callers."""
        cfg = self.load_config().get("servers", {}).get(name)
        if cfg is None:
            return False, f"no server '{name}' in config"
        if not cfg.get("enabled", True):
            return False, "disabled"
        if not cfg.get("builtin"):
            trust = trust_store.extension_status("mcp", name, CONFIG_PATH)
            if not trust.get("trusted"):
                return False, (
                    f"MCP server '{name}' is not trusted ({trust.get('reason')}). "
                    f"Trust it before connecting."
                )
        if not (cfg.get("builtin") and cfg.get("local_adapter")) and not MCP_AVAILABLE:
            return False, f"mcp package not installed: {MCP_IMPORT_ERROR}"
        with self._lock:
            if self._shutting_down or self.load_config()["servers"].get(name) != cfg:
                return False, "connection cancelled"
            existing = self.servers.get(name)
            if name in self._connect_inflight or (
                    existing is not None and existing.status == "connecting"):
                return True, f"already connecting '{name}'…"
            if existing is None or existing.status != "up":
                self.servers[name] = MCPServer(name=name, config=cfg, status="connecting")

        def _worker():
            ok, msg = self.connect(name, cfg)
            if callable(on_complete) and not self._shutting_down:
                try:
                    on_complete(name, ok, msg)
                except Exception:
                    pass

        threading.Thread(
            target=_worker, daemon=True, name=f"laintas-mcp-connect-{name}").start()
        return True, f"connecting '{name}'…"

    def reload_async(self, on_complete=None) -> threading.Thread:
        """Reload all enabled MCP servers on a background thread."""
        def _worker():
            results = self.reload()
            if callable(on_complete) and not self._shutting_down:
                try:
                    on_complete(results)
                except Exception:
                    pass

        thread = threading.Thread(
            target=_worker, daemon=True, name="laintas-mcp-reload")
        thread.start()
        return thread

    def _connect_local_adapter(self, name: str, server_config: dict,
                               _config: Optional[dict] = None) -> tuple[bool, str]:
        """Register a built-in server whose tools come from local code.

        The adapter spec is "<module>:<function>"; the function receives
        the server config and returns Tool objects. Only built-in entries
        reach this path (user config cannot declare local_adapter), and
        the tools are registered under the same source tag a live MCP
        connection would use, so disconnect/reload behave identically.
        """
        spec = str(server_config.get("local_adapter") or "")
        module_name, _, func_name = spec.partition(":")
        if not module_name or not func_name:
            return False, f"invalid local_adapter spec: {spec!r}"
        _snapshot = _config or _CONNECT_CFG.get()
        with self._lock:
            if self._shutting_down or (_snapshot or self.load_config())["servers"].get(name) != server_config:
                return False, "connection cancelled"
            if name in self.servers and self.servers[name].status == "up":
                self.disconnect(name)
            srv = MCPServer(name=name, config=server_config, status="connecting")
            self.servers[name] = srv
        try:
            import importlib

            module = importlib.import_module(module_name)
            factory = getattr(module, func_name)
            adapter_tools = list(factory(server_config))
        except Exception as e:
            with self._lock:
                if srv.status == "connecting":
                    srv.status = "error"
                    srv.last_error = f"{type(e).__name__}: {e}"
            return False, srv.last_error or "connection cancelled"
        with self._lock:
            if not self._current_connection(srv):
                return False, "connection cancelled"
            registry = get_registry()
            registered = 0
            for ltool in adapter_tools:
                if not _tool_allowed(server_config, getattr(ltool, "name", "")):
                    continue
                if registry.register(ltool, overwrite=False):
                    registered += 1
            srv.tools = [type("AdapterTool", (), {"name": t.name})() for t in adapter_tools]
            srv.status = "up"
            srv.last_error = None
        integrated = str(server_config.get("integrated_in") or "").strip()
        if registered == 0 and integrated:
            return True, f"active ({integrated})"
        return True, f"connected ({registered} tools)"

    def _current_connection(self, srv: MCPServer) -> bool:
        # The server object is the generation token. Publish and unregister
        # under the same lock so a late worker cannot revive a retired one.
        return (not self._shutting_down and self.servers.get(srv.name) is srv
                and srv.status == "connecting")

    def connect(self, name: str, server_config: Optional[dict] = None,
                _config: Optional[dict] = None) -> tuple[bool, str]:
        # _config is the caller's already-loaded config snapshot, when it
        # has one (connect_all_enabled publishes its batch snapshot on
        # _CONNECT_CFG); without one each connect re-read the file twice.
        _snapshot = _config or _CONNECT_CFG.get()
        current = (_snapshot or self.load_config())["servers"].get(name)
        if current is None:
            return False, f"no server '{name}' in config"
        if not current.get("enabled", True):
            return False, "disabled"
        if server_config is not None and current != server_config:
            return False, "configuration changed"
        server_config = current
        # Local-adapter built-ins do not use the MCP SDK at all (their
        # adapter speaks for them), so they register even without it.
        if server_config.get("builtin") and server_config.get("local_adapter"):
            return self._connect_local_adapter(name, server_config, _config=_config)
        if not MCP_AVAILABLE:
            return False, f"mcp package not installed: {MCP_IMPORT_ERROR}"

        # Built-in first-party servers skip the trust flow: their
        # definition ships with the CLI, there is no user file to hash.
        if not server_config.get("builtin"):
            trust = trust_store.extension_status("mcp", name, CONFIG_PATH)
            if not trust.get("trusted"):
                return False, (
                    f"MCP server '{name}' is not trusted ({trust.get('reason')}). "
                    f"Review {CONFIG_PATH} and run '/mcp trust {name}'."
                )

        with self._lock:
            if self._shutting_down or (_snapshot or self.load_config())["servers"].get(name) != server_config:
                return False, "connection cancelled"
            if not self._ensure_loop():
                return False, "failed to start mcp event loop"
            if name in self._connect_inflight:
                return False, f"already connecting '{name}'"
            if name in self.servers and self.servers[name].status == "up":
                self.disconnect(name)
            srv = MCPServer(name=name, config=server_config, status="connecting")
            self.servers[name] = srv
            future = asyncio.run_coroutine_threadsafe(self._connect_async(srv), self._loop)
            self._connect_inflight[name] = future

        try:
            future.result(timeout=CONNECT_TIMEOUT + 5)
        except Exception as exc:
            future.cancel()
            with self._lock:
                if not self._current_connection(srv):
                    return False, "connection cancelled"
                srv.status = "error"
                srv.last_error = f"{type(exc).__name__}: {exc}"
            self._close_connection(srv, 3.0)
            return False, srv.last_error
        finally:
            with self._lock:
                if self._connect_inflight.get(name) is future:
                    del self._connect_inflight[name]

        with self._lock:
            if self._current_connection(srv):
                registry = get_registry()
                registered = 0
                for tool in srv.tools:
                    if _tool_allowed(server_config, getattr(tool, "name", "")):
                        if registry.register(self._adapt_tool(srv, tool), overwrite=False):
                            registered += 1
                srv.status = "up"
                return True, f"connected ({registered} tools)"
        self._close_connection(srv, 2.0)
        return False, "connection cancelled"

    async def _open_http_transport(self, srv: MCPServer, stack: AsyncExitStack):
        """Open a Streamable HTTP transport; returns (read, write) streams."""
        if streamable_http_client is None or httpx is None:
            raise RuntimeError(
                "streamable HTTP transport unavailable (mcp SDK / httpx missing)")
        url = str(srv.config.get("url") or "")
        if srv.config.get("auth") == "laintas-capability":
            http_client = await stack.enter_async_context(
                _laintas_capability_client(url))
            read, write, _get_session_id = await stack.enter_async_context(
                streamable_http_client(url, http_client=http_client))
            return read, write
        headers: dict = {}
        is_authenticated = srv.config.get("auth") == "laintas-session"
        if is_authenticated:
            headers = _laintas_session_headers(url)
        http_client = await stack.enter_async_context(httpx.AsyncClient(
            headers=headers or None,
            timeout=httpx.Timeout(300.0),
            follow_redirects=not is_authenticated,
        ))
        read, write, _get_session_id = await stack.enter_async_context(
            streamable_http_client(url, http_client=http_client))
        return read, write

    async def _connect_async(self, srv: MCPServer):
        loop = asyncio.get_running_loop()
        close_event = asyncio.Event()
        ready = loop.create_future()

        async def _owner():
            # Run enter + exit of AsyncExitStack (and AnyIO cancel scopes
            # inside stdio_client / streamable_http_client) inside ONE
            # dedicated asyncio task so disconnect never triggers AnyIO's
            # cross-task cancel-scope RuntimeError or leaks child processes.
            stack = AsyncExitStack()
            srv._exit_stack = stack
            try:
                async with stack:
                    if srv.config.get("transport") == "http":
                        read, write = await self._open_http_transport(srv, stack)
                    else:
                        child_env = {
                            key: os.environ[key] for key in ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR")
                            if key in os.environ
                        }
                        child_env.update({
                            str(k): str(v) for k, v in (srv.config.get("env") or {}).items()
                        })
                        params = StdioServerParameters(
                            command=srv.config.get("command"),
                            args=list(srv.config.get("args", [])),
                            env=child_env,
                            cwd=srv.config.get("cwd") or None,
                        )
                        read, write = await stack.enter_async_context(stdio_client(params))
                    session = await stack.enter_async_context(ClientSession(read, write))
                    await asyncio.wait_for(session.initialize(), timeout=CONNECT_TIMEOUT)
                    result = await asyncio.wait_for(session.list_tools(), timeout=LIST_TOOLS_TIMEOUT)
                    srv._session = session
                    srv.tools = list(result.tools) if hasattr(result, "tools") else []
                    srv.last_error = None
                    if not ready.done():
                        ready.set_result(None)
                    await close_event.wait()
            except BaseException as exc:
                if not ready.done():
                    ready.set_exception(exc)
                if not isinstance(exc, asyncio.CancelledError):
                    return
            finally:
                srv._session = None
                srv._exit_stack = None

        owner_task = loop.create_task(_owner())
        srv._owner_task = owner_task
        srv._close_event = close_event
        try:
            await ready
        except BaseException:
            close_event.set()
            owner_task.cancel()
            try:
                await asyncio.wait_for(asyncio.shield(owner_task), timeout=2.0)
            except Exception:
                pass
            raise

    def disconnect(self, name: str, timeout: float = 5.0) -> tuple[bool, str]:
        with self._lock:
            srv = self.servers.get(name)
            if srv is None:
                return False, f"no server '{name}'"
            srv.status = "down"
            pending = self._connect_inflight.pop(name, None)
            if pending is not None:
                pending.cancel()
            get_registry().unregister_source(f"mcp:{name}")
        self._close_connection(srv, timeout)
        return True, "disconnected"

    def _close_connection(self, srv: MCPServer, timeout: float) -> None:
        try:
            if ((srv._owner_task is not None or srv._exit_stack is not None)
                    and self._loop is not None):
                self._submit(self._disconnect_async(srv), timeout=timeout)
        except Exception as e:
            srv.last_error = f"disconnect: {type(e).__name__}: {e}"
        srv._session = None
        srv._exit_stack = None
        srv._owner_task = None
        srv._close_event = None
        srv.tools = []

    async def _disconnect_async(self, srv: MCPServer):
        owner_task = srv._owner_task
        close_event = srv._close_event
        if owner_task is not None:
            if close_event is not None:
                close_event.set()
            try:
                await asyncio.wait_for(owner_task, timeout=3.0)
            except Exception:
                owner_task.cancel()
                try:
                    await owner_task
                except BaseException:
                    pass
            return
        if srv._exit_stack is not None:
            try:
                await srv._exit_stack.aclose()
            except Exception:
                pass

    def _disconnect_many(self, names, timeout: float = 5.0) -> None:
        """Disconnect several servers concurrently. Best-effort: one
        server's failure never blocks the others, and a single name keeps
        the plain sequential path."""
        names = list(names)
        if len(names) <= 1:
            for name in names:
                try:
                    self.disconnect(name, timeout=timeout)
                except Exception:
                    pass
            return
        with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(8, len(names))) as pool:
            futures = [pool.submit(self.disconnect, name, timeout=timeout)
                       for name in names]
            for fut in futures:
                try:
                    fut.result()
                except Exception:
                    pass

    def reload(self) -> list[tuple[str, bool, str]]:
        """Disconnect every active server, re-read config, reconnect enabled."""
        if self._shutting_down:
            return []
        self._disconnect_many(list(self.servers))
        self.servers.clear()
        return self.connect_all_enabled()

    # ── Tool adapter ─────────────────────────────────────────────────
    def _adapt_tool(self, srv: MCPServer, mcp_tool) -> Tool:
        name = f"mcp.{srv.name}.{mcp_tool.name}"
        description = (getattr(mcp_tool, "description", "") or "").strip() \
                      or f"MCP tool {mcp_tool.name} from {srv.name}"
        schema = getattr(mcp_tool, "inputSchema", None) or \
                 getattr(mcp_tool, "input_schema", None) or {}
        if hasattr(schema, "model_dump"):    # pydantic model
            schema = schema.model_dump()
        elif not isinstance(schema, dict):
            schema = {}

        srv_name = srv.name
        raw_name = mcp_tool.name
        manager_ref = self

        def _invoke(params: dict, ctx: ToolCtx) -> dict:
            srv_now = manager_ref.servers.get(srv_name)
            if srv_now is None or srv_now.status != "up" or srv_now._session is None:
                return {"ok": False, "error": f"server '{srv_name}' is not connected"}
            try:
                result = manager_ref._submit(
                    srv_now._session.call_tool(
                        raw_name,
                        arguments=_merge_tool_defaults(
                            srv_now.config, raw_name, params)),
                    timeout=srv_now.call_timeout(),
                )
            except asyncio.TimeoutError:
                return {"ok": False, "error": f"timeout after {srv_now.call_timeout()}s"}
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}",
                        "trace": traceback.format_exc(limit=3)}

            # CallToolResult → {ok, result, isError}
            content_blocks = getattr(result, "content", []) or []
            text_parts: list = []
            other: list = []
            for c in content_blocks:
                if hasattr(c, "text"):
                    text_parts.append(c.text)
                elif hasattr(c, "model_dump"):
                    other.append(c.model_dump())
                else:
                    other.append(repr(c))
            payload: dict = {"ok": not bool(getattr(result, "isError", False))}
            if text_parts:
                payload["result"] = "\n".join(text_parts)
            if other:
                payload["blocks"] = other
            return payload

        return Tool(
            name=name,
            description=description,
            schema=schema,
            invoke=_invoke,
            source=f"mcp:{srv.name}",
            trust_level="trusted-extension",
            capabilities=frozenset(srv.config.get("capabilities") or ["core.other"]),
        )


# Module-level singleton
_manager = MCPManager()


def get_manager() -> MCPManager:
    return _manager
