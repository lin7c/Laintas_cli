"""Tests for the /mcp TUI, silent background startup loading, and disabled-MCP command guards."""

import io
import json
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from rich.console import Console

import backend_profiles
import laintas_cli
import mcp_client as mc
import paths
import shared_storage
import startup_mail
import tools
import trust_store


class McpTuiTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.config_path = root / "mcp.json"
        self.trust_path = root / "trust.json"
        self.config_path.write_text(
            json.dumps({
                "servers": {
                    "local_demo": {
                        "command": "echo",
                        "args": ["hi"],
                        "capabilities": ["network"],
                        "enabled": True,
                    },
                }
            }),
            encoding="utf-8",
        )
        self.mgr = mc.MCPManager()
        patches = [
            mock.patch.object(mc, "CONFIG_PATH", self.config_path),
            mock.patch.object(paths, "TRUST_FILE", self.trust_path),
            mock.patch.object(mc, "get_manager", return_value=self.mgr),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_bare_mcp_opens_manager_on_tty_and_falls_back_to_list_without_tty(self):
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "show_mcp_manager") as open_tui:
            laintas_cli._cmd_mcp(["/mcp"])
        open_tui.assert_called_once_with()

        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=False), \
                mock.patch.object(laintas_cli, "show_mcp_manager") as open_tui, \
                mock.patch.object(laintas_cli.console, "print") as out:
            laintas_cli._cmd_mcp(["/mcp"])
        open_tui.assert_not_called()
        self.assertTrue(out.called)

    def test_browser_lists_official_and_user_servers_with_details_and_actions(self):
        self.mgr.servers["storage"] = mc.MCPServer(
            name="storage",
            config=mc.BUILTIN_SERVERS()["storage"],
            status="up",
            tools=[type("T", (), {"name": "storage_list"})()],
        )
        self.mgr.servers["media"] = mc.MCPServer(
            name="media",
            config=mc.BUILTIN_SERVERS()["media"],
            status="connecting",
        )
        browser = laintas_cli._build_mcp_manager_browser()
        items = list(browser.load_items())
        by_key = {item.key: item for item in items}

        self.assertEqual(by_key["storage"].badge, "OFFICIAL")
        self.assertEqual(by_key["storage"].status, "connected")
        self.assertEqual(by_key["media"].status, "connecting…")
        self.assertEqual(by_key["sqlite"].status, "disabled")
        self.assertEqual(by_key["local_demo"].badge, "STDIO")
        self.assertEqual(by_key["local_demo"].status, "untrusted")

        detail = browser.load_detail(by_key["storage"])
        text = "\n".join(line.text for line in detail.lines)
        self.assertIn("Built-in official", text)
        self.assertIn("/shared", text)
        self.assertIn("/          search servers & tools", text)

        # Verify '/' search filters by server name, role, and registered tool names.
        self.assertTrue(browser.searchable)
        browser.items = items
        browser._list_query = "sqlite"
        browser._filter(reset=True)
        self.assertEqual([i.key for i in browser.filtered], ["sqlite"])
        browser._list_query = "cloud storage"
        browser._filter(reset=True)
        self.assertIn("storage", [i.key for i in browser.filtered])

        # Dynamic Enter label reflects enabled/disabled state.
        browser.items = items
        browser.filtered = items
        browser.selected = items.index(by_key["storage"])
        self.assertEqual(browser._current_primary_label(), "Disable")
        browser.selected = items.index(by_key["sqlite"])
        self.assertEqual(browser._current_primary_label(), "Enable")

        # Connect on disabled server asks to enable; disconnect on offline server is polite.
        actions = {a.name: a for a in browser.actions}
        res_conn_dis = actions["connect"].handler(by_key["sqlite"])
        self.assertIn("disabled", res_conn_dis.message)
        res_disc_off = actions["disconnect"].handler(by_key["sqlite"])
        self.assertIn("not connected", res_disc_off.message)

        # Toggle sqlite on -> persists enabled=True and launches async connect.
        with mock.patch.object(self.mgr, "connect_async", return_value=(True, "connecting 'sqlite'…")) as conn:
            res = actions["toggle"].handler(by_key["sqlite"])
        self.assertTrue(res.refresh)
        self.assertTrue(mc.is_server_enabled("sqlite"))
        conn.assert_called_once_with("sqlite")

        # Trust on built-in refuses politely without closing; on user server closes with value.
        res_builtin = actions["trust"].handler(by_key["storage"])
        self.assertFalse(res_builtin.close)
        self.assertIn("built-in", res_builtin.message)

        res_user = actions["trust"].handler(by_key["local_demo"])
        self.assertTrue(res_user.close)
        self.assertEqual(res_user.value, "local_demo")

        # Remove built-in is refused; user server requires double press.
        res_rem_builtin = actions["remove"].handler(by_key["storage"])
        self.assertIn("cannot be removed", res_rem_builtin.message)

        res_arm = actions["remove"].handler(by_key["local_demo"])
        self.assertIn("Press d again", res_arm.message)
        self.assertIn("local_demo", mc.MCPManager.load_raw_config()["servers"])
        res_confirm = actions["remove"].handler(by_key["local_demo"])
        self.assertTrue(res_confirm.refresh)
        self.assertNotIn("local_demo", mc.MCPManager.load_raw_config()["servers"])


class BackgroundStartupTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = Path(self._tmp.name) / "mcp.json"
        self.config_path.write_text(json.dumps({"servers": {}}), encoding="utf-8")
        self.mgr = mc.MCPManager()
        self.addCleanup(self.mgr.shutdown)
        startup_mail.clear()
        self.addCleanup(startup_mail.clear)
        patches = [
            mock.patch.object(mc, "CONFIG_PATH", self.config_path),
            mock.patch.object(mc, "get_manager", return_value=self.mgr),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_start_background_connect_does_not_block_and_orders_local_adapter_first(self):
        gate = threading.Event()
        order = []

        def fake_connect(name, sc=None):
            order.append(name)
            if name == "media":
                gate.wait(timeout=2.0)
            return True, "connected (1 tools)"

        completed = []
        done_event = threading.Event()

        def on_done(results):
            completed.extend(results)
            done_event.set()

        with mock.patch.object(self.mgr, "connect", side_effect=fake_connect):
            t0 = time.monotonic()
            self.mgr.start_background_connect(on_complete=on_done)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 0.3)
            gate.set()
            self.assertTrue(done_event.wait(timeout=2.0))

        self.assertEqual(set(order[:2]), {"search", "storage"})
        self.assertCountEqual(order[2:], ["media", "vault"])
        self.assertTrue(any(n == "storage" and ok for n, ok, _ in completed))
        self.assertTrue(any(n == "search" and ok for n, ok, _ in completed))

    def test_shutdown_suppresses_background_completion_callback(self):
        started = threading.Event()
        release = threading.Event()
        called = []

        def slow_connect(name, sc=None):
            started.set()
            release.wait(timeout=2.0)
            return True, "connected"

        with mock.patch.object(self.mgr, "connect", side_effect=slow_connect):
            self.mgr.start_background_connect(on_complete=lambda r: called.append(r))
            self.assertTrue(started.wait(timeout=2.0))
            self.mgr.shutdown()
            release.set()
            self.assertTrue(self.mgr.wait_startup(timeout=2.0))

        self.assertEqual(called, [])

    def test_connect_async_deduplicates_rapid_double_calls(self):
        gate = threading.Event()
        calls = []

        def slow_connect(name, sc=None):
            calls.append(name)
            gate.wait(timeout=2.0)
            return True, "connected (2 tools)"

        with mock.patch.object(self.mgr, "connect", side_effect=slow_connect):
            ok1, msg1 = self.mgr.connect_async("media")
            ok2, msg2 = self.mgr.connect_async("media")
            self.assertTrue(ok1)
            self.assertTrue(ok2)
            self.assertIn("already connecting", msg2)
            gate.set()
            time.sleep(0.05)

        self.assertEqual(len(calls), 1)


class DisabledMcpCommandHintsTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = Path(self._tmp.name) / "mcp.json"
        self.config_path.write_text(json.dumps({"servers": {}}), encoding="utf-8")
        self.mgr = mc.MCPManager()
        patches = [
            mock.patch.object(mc, "CONFIG_PATH", self.config_path),
            mock.patch.object(mc, "get_manager", return_value=self.mgr),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_shared_and_share_alias_warn_when_storage_mcp_is_disabled(self):
        self.mgr.set_server_enabled("storage", False)
        official = backend_profiles.BackendProfile("official", "official", "https://laintas.com")
        session = {"userId": "u1", "token": "tok"}
        with mock.patch.object(laintas_cli, "get_backend_profile", return_value=official):
            with self.assertRaises(shared_storage.SharedStorageError) as ctx:
                laintas_cli._shared_storage_client(session)
        self.assertIn("Storage MCP is disabled", str(ctx.exception))
        self.assertIn("/mcp", str(ctx.exception))

        # /share alias reaches _cmd_shared and prints the actionable hint.
        buf = io.StringIO()
        old_console = laintas_cli.console
        laintas_cli.console = Console(file=buf, force_terminal=False)
        try:
            with mock.patch.object(laintas_cli, "get_backend_profile", return_value=official):
                laintas_cli.handle_meta_command("/share list", mock.Mock(agent_id=None), session)
        finally:
            laintas_cli.console = old_console
        self.assertIn("Storage MCP is disabled", buf.getvalue())
        self.assertIn("/mcp enable storage", buf.getvalue())

    def test_custom_backend_shared_is_not_blocked_by_official_storage_mcp_flag(self):
        self.mgr.set_server_enabled("storage", False)
        custom = backend_profiles.BackendProfile("local", "local", "http://127.0.0.1:8080")
        with mock.patch.object(laintas_cli, "get_backend_profile", return_value=custom):
            client = laintas_cli._shared_storage_client({"userId": "u1"})
        self.assertIsInstance(client, shared_storage.SharedStorage)

    def test_missing_mcp_tool_hint_explains_disabled_connecting_and_offline(self):
        # Optional built-in sqlite is disabled by default.
        hint_disabled = laintas_cli._mcp_missing_tool_hint("mcp.sqlite.list_databases")
        self.assertIn("disabled", hint_disabled)
        self.assertIn("/mcp enable sqlite", hint_disabled)

        # Enabled server currently connecting in background.
        self.mgr.servers["media"] = mc.MCPServer(
            name="media", config=mc.BUILTIN_SERVERS()["media"], status="connecting")
        hint_connecting = laintas_cli._mcp_missing_tool_hint("mcp.media.generate_image")
        self.assertIn("still connecting", hint_connecting)

        # Enabled server in error state.
        self.mgr.servers["media"] = mc.MCPServer(
            name="media", config=mc.BUILTIN_SERVERS()["media"],
            status="error", last_error="HTTP 401")
        hint_error = laintas_cli._mcp_missing_tool_hint("mcp.media.generate_image")
        self.assertIn("not connected", hint_error)
        self.assertIn("HTTP 401", hint_error)
        self.assertIn("/mcp connect media", hint_error)


if __name__ == "__main__":
    unittest.main()
