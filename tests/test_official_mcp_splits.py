"""Tests for official MCP splits: messages, search, shared storage, and optional built-ins."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import backend_profiles
import edge_mcp
import laintas_cli
import mcp_client as mc
import official_messages
import shared_storage
import startup_mail
import storage_mcp_bridge
import web_search as ws


def _sc(data):
    return {
        "content": [{"type": "text", "text": json.dumps(data)}],
        "structuredContent": data,
        "isError": False,
    }


def _err(text):
    return {"content": [{"type": "text", "text": text}], "isError": True}


class EdgeMcpHelperTests(unittest.TestCase):
    def test_endpoints_include_sqlite_and_all_official_services(self):
        for name in ("storage", "sqlite", "bot", "messages", "search", "compute", "relay", "media", "vault"):
            self.assertEqual(edge_mcp.OFFICIAL_MCP_ENDPOINTS[name], f"https://mcp.laintas.com/{name}")

    def test_unpack_tool_result_handles_structured_json_and_errors(self):
        ok, payload, err = edge_mcp.unpack_tool_result(_sc({"count": 2}), "demo")
        self.assertTrue(ok)
        self.assertEqual(payload, {"count": 2})
        self.assertEqual(err, "")

        ok, payload, err = edge_mcp.unpack_tool_result(
            {"content": [{"type": "text", "text": '{"a": 1}'}], "isError": False}, "demo"
        )
        self.assertTrue(ok)
        self.assertEqual(payload, {"a": 1})

        ok, _payload, err = edge_mcp.unpack_tool_result(_err("boom"), "demo")
        self.assertFalse(ok)
        self.assertEqual(err, "boom")

        ok, _payload, err = edge_mcp.unpack_tool_result("bad", "demo")
        self.assertFalse(ok)
        self.assertIn("malformed", err)

    def test_is_official_laintas_origin_is_fail_closed(self):
        self.assertTrue(edge_mcp.is_official_laintas_origin("https://laintas.com"))
        self.assertTrue(edge_mcp.is_official_laintas_origin("https://helpwow.laintas.com"))
        self.assertFalse(edge_mcp.is_official_laintas_origin("http://laintas.com"))
        self.assertFalse(edge_mcp.is_official_laintas_origin("https://user:pw@laintas.com"))
        self.assertFalse(edge_mcp.is_official_laintas_origin("https://laintas.com:8443"))
        self.assertFalse(edge_mcp.is_official_laintas_origin("https://laintas.com.evil.com"))
        self.assertFalse(edge_mcp.is_official_laintas_origin("https://selfhosted.example.com"))
        self.assertFalse(edge_mcp.is_official_laintas_origin(""))

    def test_client_for_session_caches_by_token_and_timeout(self):
        edge_mcp._CLIENT_CACHE.clear()
        self.addCleanup(edge_mcp._CLIENT_CACHE.clear)
        self.assertIsNone(edge_mcp.client_for_session({}))
        c1 = edge_mcp.client_for_session({"token": "tok-a"}, timeout=30.0)
        c2 = edge_mcp.client_for_session({"token": "tok-a"}, timeout=30.0)
        c3 = edge_mcp.client_for_session({"token": "tok-b"}, timeout=30.0)
        self.assertIs(c1, c2)
        self.assertIsNot(c1, c3)


class OfficialMessagesMcpSplitTests(unittest.TestCase):
    def setUp(self):
        startup_mail.clear()
        self.addCleanup(startup_mail.clear)
        saved_remote = dict(official_messages._remote)
        self.addCleanup(lambda: official_messages._remote.update(saved_remote))
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        for attr, fname in (("CACHE_FILE", "messages.json"), ("PENDING_DELETES_FILE", "deleted.json")):
            p = mock.patch.object(official_messages, attr, Path(self._dir.name) / fname)
            p.start()
            self.addCleanup(p.stop)

    def test_fetch_and_delete_route_through_messages_mcp_for_official_session(self):
        fake = mock.Mock()
        fake.call_tool.side_effect = [
            _sc({"messages": [{"id": "o:1", "slug": "news", "title": "Hi", "body": "Body", "digest": "d1"}]}),
            _sc({"deleted": 1}),
        ]
        session = {"token": "cli_tok", "cookies": {"__Secure-laintas-v2.session_token": "c"}}
        with mock.patch.object(edge_mcp, "client_for_session", return_value=fake), \
                mock.patch("requests.get", side_effect=AssertionError("HTTP get should not run")), \
                mock.patch("requests.post", side_effect=AssertionError("HTTP post should not run")):
            msgs = official_messages.fetch(session, "https://laintas.com", lang="en")
            self.assertEqual(len(msgs), 1)
            self.assertEqual(msgs[0]["slug"], "news")
            self.assertTrue(official_messages._delete_on_site(session, "https://laintas.com", "o:1"))
        self.assertEqual(fake.call_tool.call_args_list[0].args, ("messages", "messages_list", {"lang": "en", "limit": 50}))
        self.assertEqual(fake.call_tool.call_args_list[1].args, ("messages", "messages_delete", {"id": "o:1"}))

    def test_custom_backend_never_uses_official_messages_mcp(self):
        session = {"token": "cli_tok", "headers": {"Authorization": "Bearer x"}}
        with mock.patch.object(edge_mcp, "client_for_session", side_effect=AssertionError("MCP must not run")), \
                mock.patch("requests.get", return_value=mock.Mock(status_code=200, json=lambda: {"messages": []})):
            self.assertEqual(official_messages.fetch(session, "https://custom.example.com"), [])

    def test_send_note_uses_mcp_and_falls_back_only_on_unknown_tool(self):
        session = {"token": "cli_tok", "cookies": {"__Secure-laintas-v2.session_token": "c"}}

        # Happy path over MCP.
        fake_ok = mock.Mock()
        fake_ok.call_tool.return_value = _sc({"ok": True, "id": "s:7"})
        with mock.patch.object(edge_mcp, "client_for_session", return_value=fake_ok), \
                mock.patch("requests.post", side_effect=AssertionError("HTTP fallback not needed")):
            sent, msg = official_messages.send_note(session, "https://laintas.com", title="T", body="B")
        self.assertTrue(sent)
        self.assertIn("Sent", msg)

        # Pre-deploy gateway returning "Unknown tool: messages_send" falls back to HTTP.
        fake_old = mock.Mock()
        fake_old.call_tool.return_value = _err("Unknown tool: messages_send")
        with mock.patch.object(edge_mcp, "client_for_session", return_value=fake_old), \
                mock.patch("requests.post", return_value=mock.Mock(status_code=200)) as post:
            sent, _msg = official_messages.send_note(session, "https://laintas.com", title="T", body="B")
        self.assertTrue(sent)
        post.assert_called_once()

        # Real error does not fall back to HTTP.
        fake_err = mock.Mock()
        fake_err.call_tool.return_value = _err("rate limit exceeded")
        with mock.patch.object(edge_mcp, "client_for_session", return_value=fake_err), \
                mock.patch("requests.post", side_effect=AssertionError("Must not retry real error")):
            sent, msg = official_messages.send_note(session, "https://laintas.com", title="T", body="B")
        self.assertFalse(sent)
        self.assertIn("rate limit", msg)


class SearchMcpSplitTests(unittest.TestCase):
    def test_laintas_gateway_engine_uses_search_mcp_and_never_double_bills(self):
        fake = mock.Mock()
        fake.call_tool.return_value = _sc({
            "results": [{"title": "Alpha", "url": "https://a.example", "snippet": "Hello"}],
        })
        with mock.patch.object(ws, "_gateway_session", return_value=("https://laintas.com", {}, {})), \
                mock.patch.object(ws, "_gateway_session_token", return_value="cli_tok"), \
                mock.patch.object(edge_mcp, "client_for_session", return_value=fake), \
                mock.patch.object(ws.requests, "post", side_effect=AssertionError("Must not call /api/agent/search")):
            results, err_type, msg = ws._search_laintas_gateway("test query", 5, timelimit="w")
        self.assertIsNone(err_type, msg)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["title"], "Alpha")
        fake.call_tool.assert_called_once_with(
            "search", "web_search", {"query": "test query", "limit": 5, "time_range": "week"}
        )

        # Disabling search MCP in /mcp disables the laintas_gateway fallback cleanly.
        with mock.patch.object(ws, "_search_mcp_enabled", return_value=False), \
                mock.patch.object(ws, "_gateway_session", return_value=("https://laintas.com", {}, {})), \
                mock.patch.object(edge_mcp, "client_for_session", side_effect=AssertionError("Must not call MCP when disabled")):
            self.assertIn("Search MCP is disabled", ws._gateway_available())
            results, err_type, msg = ws._search_laintas_gateway("test query", 5)
            self.assertEqual(results, [])
            self.assertEqual(err_type, ws.SearchErrorType.API_ERROR)
            self.assertIn("Search MCP is disabled", msg)
            out = ws.search("test query", engines=["laintas_gateway"])
            self.assertFalse(out["ok"])
            self.assertTrue(any("Search MCP is disabled" in e["message"] for e in out["errors"]))

        # Error from MCP must NOT fall back to /api/agent/search (prevents double billing).
        fake_fail = mock.Mock()
        fake_fail.call_tool.return_value = _err("HTTP 402 insufficient_credits")
        with mock.patch.object(ws, "_gateway_session", return_value=("https://laintas.com", {}, {})), \
                mock.patch.object(ws, "_gateway_session_token", return_value="cli_tok"), \
                mock.patch.object(edge_mcp, "client_for_session", return_value=fake_fail), \
                mock.patch.object(ws.requests, "post", side_effect=AssertionError("Must not double-bill")):
            results, err_type, msg = ws._search_laintas_gateway("test query", 5)
        self.assertEqual(results, [])
        self.assertEqual(err_type, ws.SearchErrorType.API_ERROR)
        self.assertIn("balance", msg.lower())


class SharedStorageMcpSplitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.profile = backend_profiles.BackendProfile("official", "official", "https://laintas.com")
        self.session = {"token": "cli_tok", "userId": "u1"}

    def test_official_shared_storage_routes_core_ops_through_storage_mcp_bridge(self):
        fake_client = mock.Mock()
        fake_client.call_tool.side_effect = [
            _sc({"used_bytes": 100, "limit_bytes": 1000, "remaining_bytes": 900}),
            _sc({"entries": [{"path": "docs/a.txt", "size": 10, "modified": "2026-12-17T00:00:00Z"}], "truncated": False}),
            _sc({"path": "docs", "type": "folder"}),
            _sc({"from": "docs/a.txt", "to": "docs/b.txt", "objects": 1}),
            _sc({"deleted": "docs/b.txt", "existed": True}),
        ]
        bridge = storage_mcp_bridge.StorageMcpBridge(client=fake_client)
        storage = shared_storage.SharedStorage(self.profile, self.session, mcp_bridge=bridge)
        with mock.patch.object(shared_storage.requests, "request", side_effect=AssertionError("No HTTP gateway call")):
            u = storage.usage()
            self.assertEqual((u.used_bytes, u.max_bytes, u.free_bytes), (100, 1000, 900))
            entries = storage.list("docs")
            self.assertEqual([e.path for e in entries], ["docs/a.txt"])
            storage.mkdir("docs")
            storage.move("docs/a.txt", "docs/b.txt")
            self.assertEqual(storage.remove("docs/b.txt"), 1)

    def test_delete_distinguishes_queued_confirmed_and_missing_counts(self):
        client = mock.Mock()
        client.call_tool.side_effect = [
            _sc({"queued": True, "deleted": "docs/"}),
            _sc({"deleted": 3}), _sc({"deleted": 0}), _sc({"deleted": "docs/"})]
        bridge = storage_mcp_bridge.StorageMcpBridge(client=client)
        storage = shared_storage.SharedStorage(self.profile, self.session, mcp_bridge=bridge)
        self.assertIsNone(storage.remove("docs"))
        self.assertEqual(storage.remove("docs"), 3)
        self.assertEqual(storage.remove("docs"), 0)
        with self.assertRaises(shared_storage.SharedStorageError):
            storage.remove("docs")

    def test_shared_rm_reports_pending_without_a_count(self):
        client = mock.Mock()
        client.list.return_value = []
        client.remove.return_value = None
        with mock.patch.object(laintas_cli, "_shared_storage_client", return_value=client), \
                mock.patch.object(laintas_cli.console, "print") as display:
            laintas_cli._cmd_shared(["/shared", "rm", "docs"], self.session)
        client.remove.assert_called_once_with("docs")
        self.assertIn("Deletion queued", display.call_args.args[0])
        self.assertNotIn("objects", display.call_args.args[0])

    def test_bridge_errors_surface_as_shared_storage_error(self):
        fake_client = mock.Mock()
        fake_client.call_tool.return_value = _err("quota exceeded")
        bridge = storage_mcp_bridge.StorageMcpBridge(client=fake_client)
        storage = shared_storage.SharedStorage(self.profile, self.session, mcp_bridge=bridge)
        with self.assertRaises(shared_storage.SharedStorageError) as ctx:
            storage.usage()
        self.assertIn("quota exceeded", str(ctx.exception))

    def test_custom_backend_does_not_attach_official_mcp_bridge(self):
        custom = backend_profiles.BackendProfile("local", "local", "http://127.0.0.1:8080")
        storage = shared_storage.SharedStorage(custom, self.session)
        self.assertIsNone(storage._mcp_bridge)


class OptionalBuiltinMcpTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = Path(self._tmp.name) / "mcp.json"
        self.config_path.write_text(json.dumps({"servers": {}}), encoding="utf-8")
        patcher = mock.patch.object(mc, "CONFIG_PATH", self.config_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mgr = mc.MCPManager()

    def test_optional_builtins_are_registered_disabled_by_default_and_toggleable(self):
        builtins = mc.BUILTIN_SERVERS()
        self.assertTrue(builtins["media"]["enabled"])
        vault = builtins["vault"]
        self.assertTrue(vault["enabled"])
        self.assertEqual(vault["auth"], "laintas-capability")
        self.assertEqual(vault["url"], edge_mcp.OFFICIAL_MCP_ENDPOINTS["vault"])
        self.assertIn("vault_request_status", vault["enabled_tools"])
        self.assertNotIn("vault_list_envelopes", vault["enabled_tools"])
        self.assertTrue(builtins["storage"]["enabled"])
        self.assertTrue(builtins["search"]["enabled"])
        self.assertEqual(builtins["search"]["local_adapter"], "web_search:register_mcp_fallback")
        ok_search, msg_search = self.mgr.connect("search")
        self.assertTrue(ok_search)
        self.assertIn("web.search", msg_search)
        for name in ("messages", "sqlite", "bot", "compute"):
            self.assertIn(name, builtins)
            self.assertFalse(builtins[name]["enabled"])
            self.assertEqual(builtins[name]["url"], f"https://mcp.laintas.com/{name}")
            self.assertEqual(builtins[name]["auth"], "laintas-capability")
            self.assertTrue(builtins[name]["builtin"])

        # Enabling sqlite writes an override-only entry and cannot be removed.
        ok, _msg, _stale = self.mgr.set_server_enabled("sqlite", True)
        self.assertTrue(ok)
        self.assertTrue(mc.MCPManager.load_config()["servers"]["sqlite"]["enabled"])
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["servers"]["sqlite"], {"enabled": True})
        rem_ok, rem_msg, _ = self.mgr.remove_server("sqlite")
        self.assertFalse(rem_ok)
        self.assertIn("built-in", rem_msg)

    def test_startup_mcp_notice_ignores_disabled_optional_builtins(self):
        startup_mail.clear()
        self.addCleanup(startup_mail.clear)
        laintas_cli._post_startup_mcp_notice([
            ("media", True, "connected (2 tools)"),
            ("storage", True, "connected (9 tools)"),
            ("messages", False, "disabled"),
            ("sqlite", False, "disabled"),
        ])
        item = startup_mail.get("startup:mcp")
        self.assertIsNotNone(item)
        self.assertEqual(item.title, "MCP connected: media, storage")
        self.assertNotIn("sqlite", item.body)
        self.assertNotIn("messages", item.body)


if __name__ == "__main__":
    unittest.main()
