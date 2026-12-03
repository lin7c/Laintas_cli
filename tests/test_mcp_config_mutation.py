"""Config lifecycle for /mcp remove / disable / enable.

Before these commands existed the only way to retire an MCP server was
hand-editing mcp.json, so registrations for dead projects lingered and
reported "not trusted" on every start. The manager-level mutations work
on the raw document (unknown fields survive), and because trust is
granted against the hash of the whole file, each mutation reports which
other servers' approvals it just staled.
"""
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

from rich.console import Console

import mcp_client as mc
import paths
import trust_store


def _config():
    return {
        "servers": {
            "demo": {
                "command": "echo",
                "args": ["hi"],
                "capabilities": ["network"],
                "enabled": True,
            },
            "other": {
                "command": "echo",
                "args": ["yo"],
                "capabilities": ["network"],
                "enabled": True,
                "future_field": {"keep": 1},
            },
        },
        "top_level_extra": [1, 2, 3],
    }


class MCPConfigMutationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.config_path = root / "mcp.json"
        self.config_path.write_text(json.dumps(_config()), encoding="utf-8")
        self.trust_path = root / "trust.json"
        self._patches = [
            mock.patch.object(mc, "CONFIG_PATH", self.config_path),
            mock.patch.object(paths, "TRUST_FILE", self.trust_path),
        ]
        for patcher in self._patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.mgr = mc.MCPManager()

    def _read(self):
        return json.loads(self.config_path.read_text(encoding="utf-8"))

    def _trust_both(self):
        for name in ("demo", "other"):
            trust_store.trust_extension("mcp", name, self.config_path)

    def test_remove_deletes_only_that_entry(self):
        ok, _msg, _stale = self.mgr.remove_server("demo")
        self.assertTrue(ok)
        data = self._read()
        self.assertNotIn("demo", data["servers"])
        self.assertIn("other", data["servers"])
        self.assertEqual(data["servers"]["other"]["future_field"], {"keep": 1})
        self.assertEqual(data["top_level_extra"], [1, 2, 3])

    def test_remove_unknown_server_fails_without_touching_file(self):
        before = self.config_path.read_text(encoding="utf-8")
        ok, _msg, _stale = self.mgr.remove_server("nope")
        self.assertFalse(ok)
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), before)

    def test_remove_revokes_its_own_trust(self):
        self._trust_both()
        self.mgr.remove_server("demo")
        entry = trust_store._load().get("extensions", {}).get("mcp:demo")
        self.assertIsNone(entry)

    def test_disable_and_enable_flip_the_raw_flag(self):
        ok, _msg, _stale = self.mgr.set_server_enabled("demo", False)
        self.assertTrue(ok)
        self.assertFalse(self._read()["servers"]["demo"]["enabled"])
        ok, _msg, _stale = self.mgr.set_server_enabled("demo", True)
        self.assertTrue(ok)
        self.assertTrue(self._read()["servers"]["demo"]["enabled"])

    def test_disable_is_idempotent_and_does_not_rewrite(self):
        self.mgr.set_server_enabled("demo", False)
        before = self.config_path.read_text(encoding="utf-8")
        ok, msg, stale = self.mgr.set_server_enabled("demo", False)
        self.assertTrue(ok)
        self.assertIn("already disabled", msg)
        self.assertEqual(stale, [])
        self.assertEqual(self.config_path.read_text(encoding="utf-8"), before)

    def test_edit_stales_other_servers_trust(self):
        self._trust_both()
        self.assertEqual(sorted(self.mgr.trusted_server_names()),
                         ["demo", "other"])
        _ok, _msg, stale = self.mgr.set_server_enabled("demo", False)
        self.assertEqual(stale, ["other"])
        status = trust_store.extension_status("mcp", "other", self.config_path)
        self.assertFalse(status["trusted"])


class MCPCommandDispatchTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.config_path = root / "mcp.json"
        self.config_path.write_text(json.dumps(_config()), encoding="utf-8")
        self.trust_path = root / "trust.json"
        self._patches = [
            mock.patch.object(mc, "CONFIG_PATH", self.config_path),
            mock.patch.object(paths, "TRUST_FILE", self.trust_path),
        ]
        for patcher in self._patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        import laintas_cli
        self.cli = laintas_cli
        self._real_console = laintas_cli.console
        self.addCleanup(setattr, laintas_cli, "console", self._real_console)
        self.output = io.StringIO()
        laintas_cli.console = Console(file=self.output, force_terminal=False)

    def test_cmd_disable_updates_config(self):
        self.cli._cmd_mcp(["/mcp", "disable", "demo"])
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertFalse(data["servers"]["demo"]["enabled"])
        self.assertIn("disabled", self.output.getvalue())

    def test_cmd_remove_with_yes_updates_config(self):
        self.cli._cmd_mcp(["/mcp", "remove", "demo", "--yes"])
        data = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertNotIn("demo", data["servers"])
        self.assertIn("removed", self.output.getvalue())

    def test_cmd_unknown_server_reports_error(self):
        self.cli._cmd_mcp(["/mcp", "disable", "nope"])
        self.assertIn("Unknown MCP server", self.output.getvalue())

    def test_parse_rules_accept_new_subcommands(self):
        for text in ("/mcp remove demo", "/mcp remove demo --yes",
                     "/mcp disable demo", "/mcp enable demo"):
            action, _raw, _parts = self.cli._parse_slash_command(text)
            self.assertEqual(action, "/mcp", text)


if __name__ == "__main__":
    unittest.main()
