"""The cloud-folder tools after the MCP cutover.

The agent face of Laintas Storage is no longer a set of built-in
storage.* tools calling the gateway directly: it is the mcp.storage.*
tool set from storage_mcp_bridge, speaking to the official Storage MCP
service through an EdgeMcpClient-shaped client, with the byte movement
happening locally. These tests stand a fake MCP client (and fake
presigned transfers) in for the network and pin the behaviours the
built-in tools had: the folder-indexed list shape, the write gate on
downloads, private-file checks, and delete always asking first.

The classes after StorageBridgeToolTests pin three other tools that had
the same shape of problem (a REPL command with no way in from a tool
call): account.usage, diag.tool_failures and work.status.
"""

import json
import os
import tempfile
import types
import unittest
from unittest import mock

import agent_loop
import context_router
import private_files as pf
import storage_mcp_bridge
import tools


def _sc(data):
    return {"content": [{"type": "text", "text": json.dumps(data)}],
            "structuredContent": data, "isError": False}


def _err(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


class _FakeMcpClient:
    """In-memory stand-in for the Storage MCP service (via EdgeMcpClient)."""

    def __init__(self):
        self.files = {}    # path -> bytes
        self.markers = set()
        self.calls = []

    # EdgeMcpClient shape
    def call_tool(self, service, tool, arguments=None):
        assert service == "storage"
        args = arguments or {}
        self.calls.append((tool, dict(args)))
        handler = getattr(self, f"_t_{tool}", None)
        if handler is None:
            return _err(f"Unknown tool: {tool}")
        return handler(args)

    def _t_storage_usage(self, args):
        return _sc({"used_bytes": 1024, "product_used_bytes": 900,
                    "limit_bytes": 6 * 1024 * 1024,
                    "remaining_bytes": 5 * 1024 * 1024,
                    "read_only": False, "unified": True})

    def _t_storage_list(self, args):
        prefix = (args.get("prefix") or "").strip("/")
        base = f"{prefix}/" if prefix else ""
        entries = []
        for marker in sorted(self.markers):
            if marker.startswith(base):
                entries.append({"path": marker + "/", "size": 0,
                                "etag": '"m"', "modified": "2026-11-28T01:00:00Z"})
        for path, data in sorted(self.files.items()):
            if path.startswith(base):
                entries.append({"path": path, "size": len(data),
                                "etag": '"f"', "modified": "2026-11-28T02:00:00Z"})
        return _sc({"prefix": prefix, "entries": entries,
                    "truncated": False, "cursor": None})

    def _t_storage_read_text(self, args):
        path = args["path"]
        if path not in self.files:
            return _err("File not found")
        return _sc({"path": path, "size": len(self.files[path]),
                    "etag": '"f"', "content": self.files[path].decode()})

    def _t_storage_write_text(self, args):
        data = str(args.get("content") or "").encode()
        self.files[args["path"]] = data
        return _sc({"path": args["path"], "size": len(data), "etag": '"f"'})

    def _t_storage_delete(self, args):
        path = args["path"]
        existed = path in self.files or path in self.markers
        self.files.pop(path, None)
        self.markers.discard(path)
        if args.get("recursive"):
            for key in [k for k in self.files if k.startswith(path + "/")]:
                del self.files[key]
            for key in [k for k in self.markers if k.startswith(path + "/")]:
                self.markers.discard(key)
        return _sc({"deleted": path, "existed": existed})

    def _t_storage_get_upload_url(self, args):
        return _sc({"path": args["path"],
                    "upload_url": f"https://presign.invalid/put/{args['path']}",
                    "method": "PUT",
                    "headers": {"Content-Type": args.get("content_type") or "application/octet-stream",
                                "Content-Length": str(args["size"])},
                    "expires_in": 300,
                    "hold_id": "123e4567-e89b-12d3-a456-426614174000",
                    "quota": {}})

    def _t_storage_confirm_upload(self, args):
        return _sc({"confirmed": args["hold_id"]})

    def _t_storage_get_download_url(self, args):
        if args["path"] not in self.files:
            return _err("File not found")
        return _sc({"path": args["path"], "size": len(self.files[args["path"]]),
                    "download_url": f"https://presign.invalid/get/{args['path']}",
                    "expires_in": 300})

    def _t_storage_mkdir(self, args):
        path = args["path"]
        if path in self.markers or path in self.files:
            return _err("Already exists")
        self.markers.add(path)
        return _sc({"path": path, "type": "folder"})

    def _t_storage_move(self, args):
        src, dest = args["from"], args["to"]
        moved = 0
        if src in self.files:
            self.files[dest] = self.files.pop(src)
            moved = 1
        if src in self.markers:
            self.markers.discard(src)
            self.markers.add(dest)
            moved += 1
        for key in [k for k in self.files if k.startswith(src + "/")]:
            self.files[dest + key[len(src):]] = self.files.pop(key)
            moved += 1
        if not moved:
            return _err("Not found")
        return _sc({"from": src, "to": dest, "objects": moved})


class StorageBridgeToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools.register_builtin_tools()
        cls.registry = tools.get_registry()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = _FakeMcpClient()
        self.bridge = storage_mcp_bridge.StorageMcpBridge(client=self.fake)
        self.toolset = {t.name: t for t in storage_mcp_bridge.build_tools(self.bridge)}
        for tool in self.toolset.values():
            self.registry.register(tool, overwrite=True)
        self.addCleanup(storage_mcp_bridge.set_approval_provider, None)
        storage_mcp_bridge.set_approval_provider(None)

        # Presigned transfers never leave the process: uploads land in
        # the fake store, downloads are served back out of it.
        fake = self.fake

        def fake_upload(url, local_path, headers):
            remote = url.split("/put/", 1)[1]
            with open(local_path, "rb") as handle:
                fake.files[remote] = handle.read()

        def fake_download(url, local_path):
            remote = url.split("/get/", 1)[1]
            data = fake.files[remote]
            os.makedirs(os.path.dirname(os.path.abspath(local_path)), exist_ok=True)
            with open(local_path, "wb") as handle:
                handle.write(data)
            return len(data)

        up = mock.patch.object(storage_mcp_bridge, "_upload_from_file", fake_upload)
        down = mock.patch.object(storage_mcp_bridge, "_download_to_file", fake_download)
        up.start(); down.start()
        self.addCleanup(up.stop); self.addCleanup(down.stop)

    def ctx(self, deps=None):
        return tools.ToolCtx(cwd=self.tmp.name, session={"userId": "u1"}, deps=deps)

    def call(self, name, deps=None, **params):
        return self.registry.invoke(name, params, self.ctx(deps))

    def invoke(self, name, deps=None, **params):
        """Direct invoke (full ctx, no registry stripping)."""
        return self.toolset[name].invoke(params, self.ctx(deps))

    # ---- the old built-ins are gone ----

    def test_old_builtin_storage_tools_are_not_registered(self):
        for name in ("storage.usage", "storage.list", "storage.get",
                     "storage.put", "storage.mkdir", "storage.move",
                     "storage.delete"):
            self.assertIsNone(self.registry.get(name), name)
        for symbol in ("_bi_storage_usage", "_bi_storage_list", "_bi_storage_get",
                       "_bi_storage_put", "_bi_storage_mkdir", "_bi_storage_move",
                       "_bi_storage_delete", "_storage_client", "_storage_call"):
            self.assertFalse(hasattr(tools, symbol), symbol)

    def test_bridge_tools_are_registered_with_mcp_source(self):
        for name, tool in self.toolset.items():
            self.assertTrue(name.startswith("mcp.storage."), name)
            self.assertEqual(tool.source, "mcp:storage")
            self.assertEqual(tool.trust_level, "trusted-extension")

    # ---- reading ----

    def test_usage_reports_the_allowance(self):
        out = self.call("mcp.storage.usage")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"]["used_bytes"], 1024)
        self.assertEqual(out["result"]["max_bytes"], 6 * 1024 * 1024)
        self.assertEqual(out["result"]["free_bytes"], 5 * 1024 * 1024)

    def test_list_indexes_by_folder_by_default_and_supports_recursive(self):
        self.fake.files = {
            "helpwo-workspaces/bot-1/.backup/manifest.json": b"x" * 100,
            "helpwo-workspaces/cloud/notes.md": b"x" * 200,
            "reports/2026/q4.md": b"x" * 50,
            "readme.txt": b"x" * 12,
        }
        root = self.call("mcp.storage.list")
        self.assertTrue(root["ok"], root)
        self.assertEqual([e["name"] for e in root["result"]["entries"]],
                         ["helpwo-workspaces", "reports", "readme.txt"])
        ws = root["result"]["entries"][0]
        self.assertEqual(ws["type"], "folder")
        self.assertEqual(ws["item_count"], 2)
        self.assertEqual(ws["size"], 300)

        sub = self.call("mcp.storage.list", path="helpwo-workspaces")
        self.assertTrue(sub["ok"], sub)
        self.assertEqual([(e["name"], e["type"], e.get("item_count")) for e in sub["result"]["entries"]],
                         [("bot-1", "folder", 1), ("cloud", "folder", 1)])

        flat = self.call("mcp.storage.list", recursive=True)
        self.assertTrue(flat["ok"], flat)
        self.assertEqual(len(flat["result"]["entries"]), 4)

    def test_read_and_write_text_roundtrip(self):
        out = self.call("mcp.storage.write_text", path="notes/a.md", content="hello")
        self.assertTrue(out["ok"], out)
        out = self.call("mcp.storage.read_text", path="notes/a.md")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"]["content"], "hello")

    # ---- downloads ----

    def _writable(self):
        return types.SimpleNamespace(
            request_file_write_approval=lambda *_a: True,
            request_file_delete_approval=lambda *_a: True)

    def test_get_defaults_to_the_remote_name_in_the_working_directory(self):
        self.fake.files["reports/a.md"] = b"downloaded"
        out = self.invoke("mcp.storage.get", deps=self._writable(), path="reports/a.md")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"]["local_path"],
                         os.path.join(self.tmp.name, "a.md"))
        with open(out["result"]["local_path"], "rb") as handle:
            self.assertEqual(handle.read(), b"downloaded")
        self.assertNotIn("presign.invalid", json.dumps(out))

    def test_get_into_a_directory_keeps_the_remote_name(self):
        self.fake.files["reports/a.md"] = b"downloaded"
        target = os.path.join(self.tmp.name, "inbox")
        os.makedirs(target)
        out = self.invoke("mcp.storage.get", deps=self._writable(),
                          path="reports/a.md", local_path=target)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"]["local_path"], os.path.join(target, "a.md"))

    def test_a_download_obeys_the_same_write_gate_as_fs_write(self):
        """Bytes arriving over the network still land as a local file."""
        self.fake.files["reports/a.md"] = b"downloaded"
        storage_mcp_bridge.set_approval_provider(lambda *_a: False)
        decision = types.SimpleNamespace(
            action="needs_approval", reason="test write gate", rule="test")
        with mock.patch.object(tools._policy_mod, "evaluate_file_write",
                               return_value=decision):
            out = self.invoke("mcp.storage.get", path="reports/a.md")
        self.assertFalse(out["ok"])
        self.assertEqual([c for c in self.fake.calls if c[0] == "storage_get_download_url"], [])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "a.md")))

    # ---- uploads ----

    def test_put_uploads_and_defaults_the_remote_name(self):
        local = os.path.join(self.tmp.name, "summary.md")
        with open(local, "w", encoding="utf-8") as handle:
            handle.write("hello")
        out = self.invoke("mcp.storage.put", local_path="summary.md")
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"]["path"], "summary.md")
        self.assertEqual(out["result"]["bytes"], 5)
        self.assertEqual(self.fake.files["summary.md"], b"hello")
        called = [c[0] for c in self.fake.calls]
        self.assertLess(called.index("storage_get_upload_url"),
                        called.index("storage_confirm_upload"))
        self.assertNotIn("presign.invalid", json.dumps(out))

    def test_put_refuses_a_path_that_is_not_a_file(self):
        out = self.invoke("mcp.storage.put", local_path="nope.md")
        self.assertFalse(out["ok"])
        self.assertIn("not a file", out["error"])

    def test_a_bad_remote_path_never_reaches_the_network(self):
        out = self.invoke("mcp.storage.list", path="../etc")
        self.assertFalse(out["ok"])
        self.assertEqual(self.fake.calls, [])

    # ---- mkdir / move ----

    def test_mkdir_and_move(self):
        out = self.invoke("mcp.storage.mkdir", path="reports/2026")
        self.assertTrue(out["ok"], out)
        out = self.invoke("mcp.storage.mkdir", path="reports/2026")
        self.assertFalse(out["ok"])
        self.fake.files["reports/2026/q4.md"] = b"data"
        out = self.invoke("mcp.storage.move",
                          **{"from": "reports/2026", "to": "reports/2027"})
        self.assertTrue(out["ok"], out)
        self.assertIn("reports/2027/q4.md", self.fake.files)
        self.assertIn("reports/2027", self.fake.markers)

    # ---- deleting: always asked, in every mode ----

    def test_delete_without_an_approval_channel_is_refused(self):
        out = self.invoke("mcp.storage.delete", path="reports/a.md")
        self.assertFalse(out["ok"])
        self.assertIn("approval", out["error"])
        self.assertEqual([c for c in self.fake.calls if c[0] == "storage_delete"], [])

    def test_delete_honours_a_denial(self):
        deps = types.SimpleNamespace(
            request_file_delete_approval=lambda *_a: False)
        out = self.invoke("mcp.storage.delete", deps=deps, path="reports/a.md")
        self.assertFalse(out["ok"])
        self.assertIn("denied", out["error"])
        self.assertEqual([c for c in self.fake.calls if c[0] == "storage_delete"], [])

    def test_delete_runs_once_approved(self):
        self.fake.files["reports/a.md"] = b"x"
        asked = []

        def approve(path, preview, reason):
            asked.append((path, preview, reason))
            return True

        deps = types.SimpleNamespace(request_file_delete_approval=approve)
        out = self.invoke("mcp.storage.delete", deps=deps, path="reports/a.md")
        self.assertTrue(out["ok"], out)
        self.assertNotIn("reports/a.md", self.fake.files)
        self.assertTrue(asked, "the user was never asked")

    def test_delete_can_be_approved_through_the_injected_provider(self):
        """Registry-stripped contexts lose deps; the provider is the channel."""
        self.fake.files["reports/a.md"] = b"x"
        storage_mcp_bridge.set_approval_provider(
            lambda kind, *_a: kind == "delete")
        out = self.call("mcp.storage.delete", path="reports/a.md")
        self.assertTrue(out["ok"], out)
        self.assertNotIn("reports/a.md", self.fake.files)

    # ---- labeling, routing, private files ----

    def test_transfers_are_labeled_for_the_local_side_they_touch(self):
        self.assertIn("fs.write", tools.infer_capabilities("mcp.storage.get"))
        self.assertIn("fs.read", tools.infer_capabilities("mcp.storage.put"))
        self.assertIn("network", tools.infer_capabilities("mcp.storage.list"))
        self.assertEqual(tools.infer_capabilities("mcp.storage.get"),
                         tools.infer_capabilities("storage.get"))
        self.assertEqual(tools.infer_capabilities("mcp.storage.put"),
                         tools.infer_capabilities("storage.put"))

    def test_a_storage_request_routes_the_storage_tools(self):
        catalog = self.registry.list()
        for query in ("upload the report to cloud storage",
                      "how much space is left in my cloud folder"):
            routed = context_router.select_tool_names(query, catalog)
            self.assertTrue(
                any(name.startswith("mcp.storage.") for name in routed),
                f"no storage tool routed for {query!r}: {sorted(routed)}")

    def test_private_files_checks_cover_the_new_names(self):
        from pathlib import Path

        with tempfile.TemporaryDirectory() as root:
            secret = os.path.join(root, "token.txt")
            with open(secret, "w", encoding="utf-8") as handle:
                handle.write("x")
            with mock.patch.object(pf, "store_path",
                                   lambda: Path(root) / "policy.json"):
                pf.set_rule(root, noRead=True, noWrite=True)
                with self.assertRaises(pf.PrivateFileError):
                    pf.check_tool("mcp.storage.put",
                                  {"local_path": secret, "path": "remote.txt"}, root)
                with self.assertRaises(pf.PrivateFileError):
                    pf.check_tool("mcp.storage.get",
                                  {"path": "remote.txt",
                                   "local_path": os.path.join(root, "out.txt")}, root)


class AccountUsageToolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools.register_builtin_tools()

    def test_local_only_needs_no_network(self):
        registry = tools.get_registry()
        with mock.patch("requests.get",
                        side_effect=AssertionError("must not call out")):
            out = registry.invoke("account.usage", {"local_only": True},
                                  tools.ToolCtx(session={}))
        self.assertTrue(out["ok"], out)
        self.assertIn("session", out["result"]["local"])
        self.assertEqual(out["result"]["days"], 30)

    def test_the_window_is_bounded(self):
        registry = tools.get_registry()
        out = registry.invoke("account.usage", {"days": 900, "local_only": True},
                              tools.ToolCtx(session={}))
        self.assertEqual(out["result"]["days"], 90)


class DiagToolFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tools.register_builtin_tools()

    def test_it_reports_another_agent_failure(self):
        rows = [
            {"tool": "shell.exec", "display_name": "shell", "agent_id": "child-1",
             "terminal": "term0", "command": "pytest -q", "error": "exit 1",
             "elapsed_seconds": 3.2, "output_tail": "1 failed\ncollected 2"},
            {"tool": "fs.read", "display_name": "read", "agent_id": "primary",
             "terminal": "term0", "command": "missing.py", "error": "no such file",
             "elapsed_seconds": 0.0, "output_tail": ""},
        ]
        with mock.patch.object(agent_loop, "get_recent_tool_failures",
                               side_effect=lambda **kw: [
                                   r for r in rows
                                   if not kw.get("agent_id")
                                   or r["agent_id"] == kw["agent_id"]]):
            out = tools.get_registry().invoke(
                "diag.tool_failures", {"agent_id": "child-1"}, tools.ToolCtx())
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["result"]["count"], 1)
        self.assertEqual(out["result"]["failures"][0]["error"], "exit 1")


class WorkStatusToolTests(unittest.TestCase):
    """`/work status` had no tool: an agent could not read its own objective."""

    @classmethod
    def setUpClass(cls):
        tools.register_builtin_tools()

    def test_no_active_work_is_an_answer_not_an_error(self):
        import workgraph
        with mock.patch.object(workgraph, "get_active_work", return_value=None):
            out = tools.get_registry().invoke(
                "work.status", {}, tools.ToolCtx(cwd=os.getcwd()))
        self.assertTrue(out["ok"], out)
        self.assertFalse(out["result"]["active"])

    def test_it_reports_progress_against_the_objective(self):
        import workgraph
        work = {"id": "w1", "objective": "ship the fix", "status": "executing",
                "current_revision": 3, "approved_revision": 2,
                "workflow_template": "", "workflow_phase": "implementation"}
        steps = [{"title": "a", "status": "completed"},
                 {"title": "b", "status": "pending"}]
        with mock.patch.object(workgraph, "get_active_work", return_value=work), \
                mock.patch.object(workgraph, "list_steps", return_value=steps):
            out = tools.get_registry().invoke(
                "work.status", {}, tools.ToolCtx(cwd=os.getcwd()))
        self.assertEqual(out["result"]["objective"], "ship the fix")
        self.assertEqual((out["result"]["steps_done"], out["result"]["steps_total"]),
                         (1, 2))


class BackendProfileHelperTests(unittest.TestCase):
    """The storage tools call a helper that a mail-removal commit had deleted.

    They raised NameError on every invocation for as long as that lasted,
    and nothing failed until a user asked for the data.
    """

    def test_the_helper_exists(self):
        backend_profiles, profile = tools._resolve_backend_profile()
        self.assertTrue(profile.base_url)
        self.assertTrue(hasattr(backend_profiles, "request_auth"))

    def test_media_tools_are_not_builtin_anymore(self):
        # Media generation moved to the built-in media MCP server
        # (mcp_client); the language-only builtin registry must not
        # carry media tools of its own.
        tools.register_builtin_tools()
        names = {tool.name for tool in tools.get_registry().list()}
        self.assertNotIn("media.generate_image", names)
        self.assertNotIn("media.generate_video", names)


if __name__ == "__main__":
    unittest.main()
