"""Laintas Storage agent tools, backed by the Storage MCP service.

The cloud folder's agent face used to be a set of built-in tools in
tools.py that called the gateway's /api/storage/* endpoints directly
through shared_storage.SharedStorage. Those tools are gone: every
operation here goes through the official Storage MCP endpoint
(https://mcp.laintas.com/storage) via edge_mcp.EdgeMcpClient, so the CLI
carries no storage-specific gateway code of its own.

What this module adds on top of the raw MCP tools is the local half the
MCP service deliberately does not do:

* Byte movement. The MCP service only mints short-lived presigned URLs;
  the actual upload/download happens here, straight between this machine
  and object storage. The URLs are local variables: they never appear in
  a tool result, so they never enter the model context.
* The old list shape. storage_list is a flat paginated listing; the
  agent has always seen one folder level at a time, aggregated by
  shared_storage.index_folder. The bridge pages through the flat list
  and re-aggregates locally, so the visible shape is unchanged.
* The old safety hooks. private_files checks run under the new tool
  names (private_files.check_tool understands mcp.storage.*), downloads
  pass the same file-write policy gate fs.write answers to, and delete
  keeps its ask-every-time approval, in every policy mode.

Approvals cannot arrive through ToolCtx: the registry strips deps and
session from non-builtin tools before invoking them. The host therefore
injects an approval provider (see set_approval_provider), the same
pattern mcp_client uses for the session loader. A per-call ctx.deps
channel, when one is present, still wins over the injected provider.
With neither available, delete fails closed, exactly as the built-in
tool did.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

import requests

import private_files
import shared_storage
from tools import Tool, ToolCtx

MAX_FILE_BYTES = 100 * 1024 * 1024  # the storage service's upload cap
TRANSFER_TIMEOUT = 600


class StorageBridgeError(Exception):
    """Any storage failure worth showing the model verbatim."""


# ── Host-injected approval channel ────────────────────────────────────

_APPROVAL_PROVIDER: Optional[Callable[[str, str, str, str], bool]] = None


def set_approval_provider(provider) -> None:
    """Inject the host's approval channel.

    The provider is called as provider(kind, title, body, reason) with
    kind "delete" or "write" and returns True only when the user
    approved. laintas_cli wires this to its module-level
    request_file_delete_approval / request_file_write_approval.
    """
    global _APPROVAL_PROVIDER
    _APPROVAL_PROVIDER = provider


def _approval(ctx: ToolCtx, kind: str):
    """Resolve an approval callable for one call, or None.

    A deps channel on the call context wins; the injected provider is
    the fallback for registry-stripped contexts.
    """
    attr = f"request_file_{kind}_approval"
    fn = getattr(ctx.deps, attr, None) if ctx.deps is not None else None
    if callable(fn):
        return fn
    if _APPROVAL_PROVIDER is not None:
        provider = _APPROVAL_PROVIDER

        def ask(title: str, body: str, reason: str) -> bool:
            return bool(provider(kind, title, body, reason))

        return ask
    return None


# ── MCP client access ─────────────────────────────────────────────────

_CLIENT_CACHE: dict = {}


def _default_client():
    """An EdgeMcpClient for the signed-in session, cached per token."""
    import edge_mcp
    import mcp_client

    session = mcp_client.current_cli_session()
    token = str(session.get("token") or "")
    if not token:
        raise StorageBridgeError("Not signed in - run /login first.")
    cached = _CLIENT_CACHE.get("client")
    if cached is not None and _CLIENT_CACHE.get("token") == token:
        return cached
    client = edge_mcp.EdgeMcpClient(session_token=token, timeout=120.0)
    _CLIENT_CACHE["client"] = client
    _CLIENT_CACHE["token"] = token
    return client


def _result_payload(result: Any, tool: str) -> dict:
    """Unpack one EdgeMcpClient.call_tool result into a plain dict."""
    if not isinstance(result, dict):
        raise StorageBridgeError(f"Storage MCP returned a malformed result for {tool}")
    blocks = result.get("content") or []
    texts = [str(b.get("text") or "") for b in blocks if isinstance(b, dict)]
    if result.get("isError"):
        raise StorageBridgeError(texts[0] if texts else f"{tool} failed")
    structured = result.get("structuredContent")
    if isinstance(structured, dict):
        return structured
    for text in texts:
        try:
            import json

            parsed = json.loads(text)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return {"text": texts[0] if texts else ""}


# ── Byte transfer (module-level so tests can substitute the network) ──

def _download_to_file(url: str, local_path: str) -> int:
    """Stream a presigned GET to local_path via a .part sibling."""
    parent = os.path.dirname(os.path.abspath(local_path))
    os.makedirs(parent, exist_ok=True)
    written = 0
    try:
        with requests.get(url, stream=True, timeout=TRANSFER_TIMEOUT) as resp:
            if not resp.ok:
                raise StorageBridgeError(
                    f"Download failed (HTTP {resp.status_code})")
            tmp = f"{local_path}.part"
            with open(tmp, "wb") as handle:
                for chunk in resp.iter_content(chunk_size=256 * 1024):
                    handle.write(chunk)
                    written += len(chunk)
            os.replace(tmp, local_path)
    except StorageBridgeError:
        raise
    except (OSError, requests.RequestException) as exc:
        raise StorageBridgeError(f"Download failed: {exc}") from exc
    return written


def _upload_from_file(url: str, local_path: str, headers: dict) -> None:
    """PUT one local file to a presigned URL, bytes only."""
    try:
        with open(local_path, "rb") as handle:
            resp = requests.put(url, data=handle, headers=headers,
                                timeout=TRANSFER_TIMEOUT)
    except (OSError, requests.RequestException) as exc:
        raise StorageBridgeError(f"Upload of {local_path} failed: {exc}") from exc
    if not resp.ok:
        raise StorageBridgeError(
            f"Upload of {local_path} rejected by storage (HTTP {resp.status_code})")


# ── The bridge ────────────────────────────────────────────────────────

class StorageMcpBridge:
    """Storage operations over MCP, plus the local byte-moving half."""

    def __init__(self, client=None):
        # `client` is anything with EdgeMcpClient's call_tool shape;
        # tests inject a fake, production builds one from the session.
        self._client = client

    def call(self, tool: str, arguments: Optional[dict] = None) -> dict:
        client = self._client if self._client is not None else _default_client()
        try:
            result = client.call_tool("storage", tool, arguments or {})
        except StorageBridgeError:
            raise
        except Exception as exc:
            raise StorageBridgeError(f"Storage MCP call {tool} failed: {exc}") from exc
        return _result_payload(result, tool)

    # ── queries ──

    def usage(self) -> dict:
        data = self.call("storage_usage")
        used = int(data.get("used_bytes") or 0)
        limit = int(data.get("limit_bytes") or 0)
        return {
            # The MCP quota names no tier; "" = unknown, never a guess.
            "tier": "",
            "used_bytes": used,
            "product_used_bytes": int(data.get("product_used_bytes") or 0),
            "free_bytes": int(data.get("remaining_bytes") or 0),
            "max_bytes": limit,
            "overage_bytes": max(0, used - limit),
            "max_file_bytes": MAX_FILE_BYTES,
            "read_only": bool(data.get("read_only")),
            "unified": bool(data.get("unified", True)),
        }

    def list_entries(self, prefix: str) -> list:
        """Page through the flat MCP listing into Entry objects."""
        entries: list = []
        cursor = None
        while True:
            args: dict = {"prefix": prefix, "limit": 500}
            if cursor:
                args["cursor"] = cursor
            page = self.call("storage_list", args)
            for item in page.get("entries") or []:
                raw = str(item.get("path") or "")
                is_marker = raw.endswith("/")
                clean = raw.strip("/")
                if not clean:
                    continue
                entries.append(shared_storage.Entry(
                    path=clean,
                    name=os.path.basename(clean),
                    type="folder" if is_marker else "file",
                    size=int(item.get("size") or 0),
                    modified=str(item.get("modified") or ""),
                ))
            if not page.get("truncated"):
                break
            cursor = page.get("cursor")
            if not cursor:
                break
        return entries

    def read_text(self, path: str) -> dict:
        data = self.call("storage_read_text", {"path": path})
        return {
            "path": data.get("path", path),
            "size": data.get("size", 0),
            "etag": data.get("etag"),
            "content": data.get("content", ""),
        }

    # ── mutations ──

    def write_text(self, path: str, content: str, content_type: str = "") -> dict:
        args: dict = {"path": path, "content": content}
        if content_type:
            args["content_type"] = content_type
        data = self.call("storage_write_text", args)
        return {"path": data.get("path", path), "size": data.get("size", 0),
                "etag": data.get("etag")}

    def mkdir(self, path: str) -> dict:
        data = self.call("storage_mkdir", {"path": path})
        return {"path": data.get("path", path), "created": True}

    def move(self, src: str, dest: str) -> dict:
        data = self.call("storage_move", {"from": src, "to": dest})
        return {"from": data.get("from", src), "to": data.get("to", dest),
                "objects": data.get("objects")}

    def delete(self, path: str) -> dict:
        data = self.call("storage_delete", {"path": path, "recursive": True})
        out: dict = {"path": path, "deleted": data.get("deleted", path)}
        for key in ("existed", "freed_bytes", "queued"):
            if key in data:
                out[key] = data[key]
        return out

    def fetch_to(self, remote: str, target: str) -> int:
        data = self.call("storage_get_download_url", {"path": remote})
        url = str(data.get("download_url") or "")
        if not url:
            raise StorageBridgeError("Storage MCP returned no download URL")
        return _download_to_file(url, target)

    def send_from(self, local: str, remote: str) -> int:
        size = os.path.getsize(local)
        content_type = shared_storage._guess_type(local)
        data = self.call("storage_get_upload_url", {
            "path": remote, "size": size, "content_type": content_type})
        url = str(data.get("upload_url") or "")
        hold_id = str(data.get("hold_id") or "")
        if not url or not hold_id:
            raise StorageBridgeError("Storage MCP returned no upload URL")
        headers = data.get("headers") or {
            "Content-Type": content_type, "Content-Length": str(size)}
        _upload_from_file(url, local, headers)
        self.call("storage_confirm_upload", {"hold_id": hold_id})
        return size


# ── Tool wiring ───────────────────────────────────────────────────────

def _private_check(name: str, params: dict, ctx: ToolCtx) -> Optional[dict]:
    """private_files guard, mirroring private_files.guard for builtins."""
    try:
        private_files.check_tool(name, params or {}, getattr(ctx, "cwd", None))
    except private_files.PrivateFileError as error:
        return {"ok": False, "error": str(error), "status": "private_file_denied"}
    return None


def _run(work) -> dict:
    try:
        return work()
    except StorageBridgeError as exc:
        return {"ok": False, "error": str(exc)}
    except shared_storage.SharedStorageError as exc:
        return {"ok": False, "error": str(exc)}


def build_tools(bridge: Optional[StorageMcpBridge] = None) -> list:
    """Build the mcp.storage.* tool set over one bridge instance."""
    bridge = bridge if bridge is not None else StorageMcpBridge()

    def _usage(params, ctx):
        return _run(lambda: {"ok": True, "result": bridge.usage()})

    def _list(params, ctx):
        prefix = str(params.get("path") or "").strip()
        recursive = bool(params.get("recursive"))

        def work():
            clean = shared_storage.clean_remote_path(prefix) if prefix else ""
            raw = bridge.list_entries(clean)
            entries = raw if recursive else shared_storage.index_folder(raw, clean)
            rows = []
            for e in entries:
                row = {"path": e.path, "name": e.name, "type": e.type,
                       "size": e.size, "modified": e.modified}
                if e.type == "folder" and getattr(e, "item_count", 0):
                    row["item_count"] = e.item_count
                rows.append(row)
            return {"ok": True, "result": {
                "path": clean, "recursive": recursive, "entries": rows}}

        return _run(work)

    def _get(params, ctx):
        denied = _private_check("mcp.storage.get", params, ctx)
        if denied is not None:
            return denied
        remote = str(params.get("path") or "").strip()
        if not remote:
            return {"ok": False, "error": "missing 'path' - the remote file to download"}
        local = str(params.get("local_path") or "").strip()

        def work():
            import tools as _tools

            clean = shared_storage.clean_remote_path(remote)
            target = local or os.path.basename(clean)
            if not os.path.isabs(target):
                target = os.path.join(ctx.cwd or os.getcwd(), target)
            if os.path.isdir(target):
                target = os.path.join(target, os.path.basename(clean))
            # A download is a local write, so it answers to the same
            # boundary fs.write does. The registry strips ctx.deps for
            # non-builtin tools, so rebuild an approval-capable context
            # from the injected provider when deps did not survive.
            eff_ctx = ctx
            if getattr(ctx, "deps", None) is None and _APPROVAL_PROVIDER is not None:
                import types

                eff_ctx = ToolCtx(
                    agent_id=ctx.agent_id, cwd=ctx.cwd, depth=ctx.depth,
                    deps=types.SimpleNamespace(
                        request_file_write_approval=_approval(ctx, "write")))
            blocked = _tools._check_file_write_policy(
                os.path.abspath(target), eff_ctx,
                f"download from Laintas Storage: {clean}")
            if blocked is not None:
                return blocked
            written = bridge.fetch_to(clean, target)
            return {"ok": True, "result": {
                "path": clean, "local_path": target, "bytes": written}}

        return _run(work)

    def _put(params, ctx):
        denied = _private_check("mcp.storage.put", params, ctx)
        if denied is not None:
            return denied
        local = str(params.get("local_path") or "").strip()
        if not local:
            return {"ok": False, "error": "missing 'local_path' - the file to upload"}
        if not os.path.isabs(local):
            local = os.path.join(ctx.cwd or os.getcwd(), local)
        if not os.path.isfile(local):
            return {"ok": False, "error": f"not a file: {local}"}
        remote = str(params.get("path") or "").strip() or os.path.basename(local)

        def work():
            clean = shared_storage.clean_remote_path(remote)
            written = bridge.send_from(local, clean)
            return {"ok": True, "result": {
                "path": clean, "local_path": local, "bytes": written}}

        return _run(work)

    def _mkdir(params, ctx):
        path = str(params.get("path") or "").strip()
        if not path:
            return {"ok": False, "error": "missing 'path'"}
        return _run(lambda: {"ok": True, "result": bridge.mkdir(
            shared_storage.clean_remote_path(path))})

    def _move(params, ctx):
        src = str(params.get("from") or params.get("source") or "").strip()
        dest = str(params.get("to") or params.get("dest") or "").strip()
        if not src or not dest:
            return {"ok": False, "error": "both 'from' and 'to' are required"}

        def work():
            a = shared_storage.clean_remote_path(src)
            b = shared_storage.clean_remote_path(dest)
            return {"ok": True, "result": bridge.move(a, b)}

        return _run(work)

    def _delete(params, ctx):
        path = str(params.get("path") or "").strip()
        if not path:
            return {"ok": False, "error": "missing 'path'"}

        def work():
            clean = shared_storage.clean_remote_path(path)
            approve_fn = _approval(ctx, "delete")
            if approve_fn is None:
                return {"ok": False, "error": (
                    "Deleting from shared storage requires approval but no "
                    "approval channel is available")}
            try:
                approved = approve_fn(
                    f"Laintas Storage: {clean}",
                    f"DELETE from shared cloud storage\n{clean}",
                    "shared storage deletion is permanent and shared with Helpwow")
            except Exception:
                approved = False
            if not approved:
                return {"ok": False, "error": f"User denied deletion of {clean}"}
            return {"ok": True, "result": bridge.delete(clean)}

        return _run(work)

    def _read_text(params, ctx):
        path = str(params.get("path") or "").strip()
        if not path:
            return {"ok": False, "error": "missing 'path'"}
        return _run(lambda: {"ok": True, "result": bridge.read_text(
            shared_storage.clean_remote_path(path))})

    def _write_text(params, ctx):
        path = str(params.get("path") or "").strip()
        if not path:
            return {"ok": False, "error": "missing 'path'"}
        if "content" not in params:
            return {"ok": False, "error": "missing 'content'"}
        return _run(lambda: {"ok": True, "result": bridge.write_text(
            shared_storage.clean_remote_path(path),
            str(params.get("content") or ""),
            str(params.get("content_type") or ""))})

    specs = [
        ("mcp.storage.usage",
         "How full the account's Laintas Storage is: bytes used, free "
         "allowance and limit for the unified storage pool shared with "
         "Helpwow. Check this before uploading anything large.",
         {"type": "object", "properties": {}},
         _usage),
        ("mcp.storage.list",
         "List one folder level in Laintas Storage - the same cloud folder "
         "Helpwow mounts as \"Laintas Storage\" and the user manages with "
         "/shared. Omit 'path' for the top level, pass 'path' to browse "
         "inside a folder (or recursive=true for a flat listing). This is "
         "remote storage, not this machine: use fs.ls for local files.",
         {"type": "object",
          "properties": {
              "path": {"type": "string",
                       "description": "Remote folder, e.g. 'reports/2026'. Root when omitted."},
              "recursive": {"type": "boolean",
                            "description": "Set true to return every nested file flat instead of indexing by folder."},
          }},
         _list),
        ("mcp.storage.get",
         "Download one file from Laintas Storage to this machine. Writes "
         "to 'local_path' (a directory keeps the remote name), or to the "
         "remote file's name in the working directory. The download link "
         "is used internally and never shown.",
         {"type": "object",
          "properties": {
              "path": {"type": "string", "description": "Remote file path."},
              "local_path": {"type": "string",
                             "description": "Where to write it locally. Optional."},
          },
          "required": ["path"]},
         _get),
        ("mcp.storage.put",
         "Upload one local file to Laintas Storage, where the user and "
         "their Helpwow sessions can open it. 'path' is the remote "
         "destination (defaults to the file's own name). The upload link "
         "is used internally and never shown.",
         {"type": "object",
          "properties": {
              "local_path": {"type": "string", "description": "Local file to upload."},
              "path": {"type": "string",
                       "description": "Remote destination path. Optional."},
          },
          "required": ["local_path"]},
         _put),
        ("mcp.storage.mkdir",
         "Create a folder in Laintas Storage.",
         {"type": "object",
          "properties": {
              "path": {"type": "string", "description": "Remote folder to create."},
          },
          "required": ["path"]},
         _mkdir),
        ("mcp.storage.move",
         "Move or rename a file or folder inside Laintas Storage.",
         {"type": "object",
          "properties": {
              "from": {"type": "string", "description": "Current remote path."},
              "to": {"type": "string", "description": "New remote path."},
          },
          "required": ["from", "to"]},
         _move),
        ("mcp.storage.delete",
         "Delete a file or folder from Laintas Storage. Always asks the "
         "user first, in every policy mode: this store is shared with "
         "Helpwow and nothing here is covered by the local checkpoint.",
         {"type": "object",
          "properties": {
              "path": {"type": "string", "description": "Remote path to delete."},
          },
          "required": ["path"]},
         _delete),
        ("mcp.storage.read_text",
         "Read a UTF-8 text file (up to 100 KB) from Laintas Storage "
         "directly, without downloading it to this machine.",
         {"type": "object",
          "properties": {
              "path": {"type": "string", "description": "Remote text file path."},
          },
          "required": ["path"]},
         _read_text),
        ("mcp.storage.write_text",
         "Write or overwrite a UTF-8 text file (up to 100 KB) in Laintas "
         "Storage directly, without uploading from this machine.",
         {"type": "object",
          "properties": {
              "path": {"type": "string", "description": "Remote text file path."},
              "content": {"type": "string", "description": "The full file content."},
              "content_type": {"type": "string",
                               "description": "Optional MIME type."},
          },
          "required": ["path", "content"]},
         _write_text),
    ]
    return [
        Tool(name=name, description=desc, schema=schema, invoke=invoke,
             source="mcp:storage", trust_level="trusted-extension")
        for name, desc, schema, invoke in specs
    ]


def register_tools(server_config: Optional[dict] = None) -> list:
    """mcp_client local_adapter entry point for the storage server.

    Returns the tools the manager should register. The bridge talks to
    the MCP service lazily, per call, so registering needs no session
    and never fails at startup: a signed-out user gets a clean
    "not signed in" tool error instead of a missing toolset.
    """
    return build_tools()
