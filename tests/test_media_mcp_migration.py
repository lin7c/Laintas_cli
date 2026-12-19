"""Media generation moved from builtin tools to the built-in media MCP server.

The CLI core is language-only: no builtin media tools, no media model
axes, no media entries in the runtime config. Media generation arrives
as generic MCP tools from a first-party server registered in code
(mcp_client.BUILTIN_SERVERS), filtered to its two generation tools.
"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import agent_loop as loop
import laintas_cli as cli
import mcp_client as mc
import terminal_preferences as prefs
import tools


def _write_config(path: Path, servers: dict) -> None:
    path.write_text(json.dumps({"servers": servers}), encoding="utf-8")


class HttpEntryParsingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = Path(self._tmp.name) / "mcp.json"
        patcher = mock.patch.object(mc, "CONFIG_PATH", self.config_path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_http_entry_parses_with_filter_and_defaults(self):
        _write_config(self.config_path, {
            "remote": {
                "transport": "http",
                "url": "https://example.test/mcp",
                "auth": "laintas-session",
                "enabled_tools": ["generate_image"],
                "disabled_tools": ["chat"],
                "defaults": {"generate_image": {"model": "img-a"}},
                "call_timeout": 45,
                "capabilities": ["network"],
                "enabled": True,
            },
        })
        servers = mc.MCPManager.load_config()["servers"]
        entry = servers["remote"]
        self.assertEqual(entry["transport"], "http")
        self.assertEqual(entry["url"], "https://example.test/mcp")
        self.assertEqual(entry["auth"], "laintas-session")
        self.assertEqual(entry["enabled_tools"], ["generate_image"])
        self.assertEqual(entry["defaults"], {"generate_image": {"model": "img-a"}})
        self.assertEqual(entry["call_timeout"], 45.0)

    def test_http_entry_without_url_is_dropped(self):
        _write_config(self.config_path, {
            "broken": {"transport": "http", "capabilities": ["network"]},
        })
        servers = mc.MCPManager.load_config()["servers"]
        self.assertNotIn("broken", servers)

    def test_stdio_entry_still_parses(self):
        _write_config(self.config_path, {
            "demo": {"command": "echo", "args": ["hi"],
                     "capabilities": ["network"], "enabled": True},
        })
        servers = mc.MCPManager.load_config()["servers"]
        self.assertEqual(servers["demo"]["command"], "echo")


class BuiltinMediaTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.config_path = Path(self._tmp.name) / "mcp.json"
        _write_config(self.config_path, {})
        patcher = mock.patch.object(mc, "CONFIG_PATH", self.config_path)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.mgr = mc.MCPManager()

    def test_builtin_media_entry_shape(self):
        entry = mc.BUILTIN_SERVERS()["media"]
        self.assertEqual(entry["transport"], "http")
        self.assertEqual(entry["url"], "https://mcp.laintas.com/media")
        self.assertEqual(entry["auth"], "laintas-capability")
        self.assertEqual(entry["call_timeout"], 90.0)
        self.assertIn("network", entry["capabilities"])
        self.assertTrue(entry["builtin"])

    def test_builtin_media_url_override_falls_back_to_session_auth(self):
        with mock.patch.dict("os.environ",
                             {mc.MEDIA_MCP_URL_ENV: "https://laintas.com/mcp/media"}):
            entry = mc.BUILTIN_SERVERS()["media"]
        self.assertEqual(entry["url"], "https://laintas.com/mcp/media")
        self.assertEqual(entry["auth"], "laintas-session")

    def test_builtin_media_url_override_to_gateway_keeps_capability(self):
        with mock.patch.dict("os.environ",
                             {mc.MEDIA_MCP_URL_ENV: "https://mcp.laintas.com/media"}):
            entry = mc.BUILTIN_SERVERS()["media"]
        self.assertEqual(entry["auth"], "laintas-capability")

    def test_capability_client_rejects_non_official_url(self):
        with self.assertRaises(RuntimeError):
            mc._laintas_capability_client("https://example.test/media")

    def test_capability_client_requires_signin(self):
        with mock.patch.object(mc, "current_cli_session", return_value={}):
            with self.assertRaises(RuntimeError):
                mc._laintas_capability_client("https://mcp.laintas.com/media")

    def test_builtin_media_opens_only_the_two_generation_tools(self):
        entry = mc.MCPManager.load_config()["servers"]["media"]
        self.assertEqual(entry["enabled_tools"],
                         ["generate_image", "generate_video"])
        self.assertNotIn("chat", entry["enabled_tools"])
        self.assertNotIn("list_models", entry["enabled_tools"])

    def test_disable_writes_override_only_entry(self):
        ok, _msg, _stale = self.mgr.set_server_enabled("media", False)
        self.assertTrue(ok)
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(raw["servers"]["media"], {"enabled": False})
        merged = mc.MCPManager.load_config()["servers"]["media"]
        self.assertFalse(merged["enabled"])
        # The definition still comes from the builtin entry.
        self.assertEqual(merged["transport"], "http")

    def test_builtin_cannot_be_removed(self):
        ok, msg, _stale = self.mgr.remove_server("media")
        self.assertFalse(ok)
        self.assertIn("built-in", msg)
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn("media", raw["servers"])

    def test_enable_restores_and_disable_is_idempotent(self):
        self.mgr.set_server_enabled("media", False)
        before = self.config_path.read_text(encoding="utf-8")
        ok, msg, stale = self.mgr.set_server_enabled("media", False)
        self.assertTrue(ok)
        self.assertIn("already disabled", msg)
        self.assertEqual(stale, [])
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), before)
        ok, _msg, _stale = self.mgr.set_server_enabled("media", True)
        self.assertTrue(ok)
        merged = mc.MCPManager.load_config()["servers"]["media"]
        self.assertTrue(merged["enabled"])


class ToolFilterAndDefaultsTests(unittest.TestCase):
    def test_allowlist_wins_over_denylist(self):
        config = {"enabled_tools": ["a"], "disabled_tools": ["a", "b"]}
        self.assertTrue(mc._tool_allowed(config, "a"))
        self.assertFalse(mc._tool_allowed(config, "b"))
        self.assertFalse(mc._tool_allowed(config, "c"))

    def test_denylist_only(self):
        config = {"disabled_tools": ["b"]}
        self.assertTrue(mc._tool_allowed(config, "a"))
        self.assertFalse(mc._tool_allowed(config, "b"))

    def test_no_filter_allows_everything(self):
        self.assertTrue(mc._tool_allowed({}, "anything"))
        self.assertTrue(mc._tool_allowed({"enabled_tools": []}, "anything"))

    def test_defaults_fill_gaps_but_caller_wins(self):
        config = {"defaults": {"generate_image": {"model": "img-a", "size": "1x1"}}}
        merged = mc._merge_tool_defaults(
            config, "generate_image", {"prompt": "cat", "model": "img-b"})
        self.assertEqual(merged["model"], "img-b")
        self.assertEqual(merged["size"], "1x1")
        self.assertEqual(merged["prompt"], "cat")

    def test_defaults_for_other_tool_do_not_leak(self):
        config = {"defaults": {"generate_video": {"model": "vid-a"}}}
        merged = mc._merge_tool_defaults(config, "generate_image", {"prompt": "x"})
        self.assertNotIn("model", merged)


class NoMediaInCoreTests(unittest.TestCase):
    def test_builtin_registry_has_no_media_tools(self):
        tools.register_builtin_tools()
        names = {tool.name for tool in tools.get_registry().list()}
        self.assertNotIn("media.generate_image", names)
        self.assertNotIn("media.generate_video", names)

    def test_agent_loop_has_no_media_axes(self):
        for key in ("image_enabled", "image_model", "video_enabled", "video_model"):
            self.assertNotIn(key, loop._DEFAULT_CONFIG)
        for attr in ("media_generation_enabled", "media_model_override",
                     "disabled_media_tool_names", "MEDIA_TOOL_BY_KIND"):
            self.assertFalse(hasattr(loop, attr), attr)

    def test_cli_has_no_media_model_dispatch(self):
        self.assertFalse(hasattr(cli, "_cmd_model_media"))
        self.assertFalse(hasattr(cli, "fetch_media_models"))
        import inspect
        self.assertNotIn("_cmd_model_media", inspect.getsource(cli._cmd_model))

    def test_terminal_preferences_drop_media_keys(self):
        for key in ("image_enabled", "image_model", "video_enabled", "video_model"):
            self.assertNotIn(key, prefs.PERSISTED_UI_KEYS)


if __name__ == "__main__":
    unittest.main()
