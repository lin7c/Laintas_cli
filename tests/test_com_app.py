"""Bundled com /app: manifest, discovery, launch env, roster, and avatars."""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app_host
import helpwo_server


def _load_com_server():
    path = app_host.bundled_manifest_dir() / "com" / "server.py"
    spec = importlib.util.spec_from_file_location("com_server", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ComManifestTests(unittest.TestCase):
    def test_bundled_manifest_is_a_web_app_and_is_trusted(self):
        path = app_host.bundled_manifest_dir() / "com.json"
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        manifest, error = app_host.parse_manifest(data, str(path), scope="builtin")
        self.assertEqual(error, "", error)
        self.assertEqual(manifest.name, "com")
        self.assertEqual(manifest.persistence, app_host.PERSISTENCE_WORKSPACE)
        self.assertTrue(manifest.command)
        self.assertTrue(manifest.app_url.startswith("http://127.0.0.1:"))
        self.assertIn("LAINTAS_CLI_ROOT", manifest.command)
        self.assertEqual({spec["name"] for spec in manifest.terminals}, {"work", "explore"})
        self.assertEqual({spec["name"] for spec in manifest.agents}, {"operator", "explorer"})
        self.assertTrue(app_host.is_trusted(manifest))
        text = json.dumps(data) + manifest.prompt + manifest.description
        for forbidden in ("Muse", "Grok Bot", "Grok", "muse"):
            self.assertNotIn(forbidden, text)

    def test_discover_lists_builtin_com(self):
        manifests, problems = app_host.discover_manifests(tempfile.gettempdir())
        self.assertIn("com", manifests, problems)
        self.assertEqual(manifests["com"].scope, "builtin")
        self.assertTrue(manifests["com"].command)
        self.assertTrue(manifests["com"].app_url)

    def test_shipped_copy_is_english_only(self):
        root = app_host.bundled_manifest_dir() / "com"
        for path in [app_host.bundled_manifest_dir() / "com.json", *root.rglob("*")]:
            if not path.is_file():
                continue
            if path.suffix.lower() not in {".py", ".js", ".css", ".html", ".json", ".md", ".svg"}:
                continue
            text = path.read_text(encoding="utf-8")
            self.assertFalse(
                any("\u4e00" <= char <= "\u9fff" for char in text),
                f"Chinese characters found in {path}",
            )
            for forbidden in ("Muse", "Grok Bot"):
                self.assertNotIn(forbidden, text)

    def test_preset_avatars_exist_without_labels(self):
        presets = json.loads(
            (app_host.bundled_manifest_dir() / "com" / "static" / "avatars" / "presets.json")
            .read_text(encoding="utf-8"))
        for style in presets["styles"]:
            for state in presets["states"]:
                path = app_host.bundled_manifest_dir() / "com" / "static" / "avatars" / style / f"{state}.svg"
                self.assertTrue(path.is_file(), path)
                svg = path.read_text(encoding="utf-8")
                self.assertNotIn("Idle", svg)
                self.assertNotIn("Working", svg)
                self.assertNotIn("Complete", svg)


class ComLaunchEnvTests(unittest.TestCase):
    def test_spawn_sets_cli_root_and_python(self):
        with tempfile.TemporaryDirectory() as raw:
            log = Path(raw) / "app.log"
            proc = app_host.spawn_app_process(
                'printf "%s\\n%s\\n" "$LAINTAS_CLI_ROOT" "$LAINTAS_PYTHON"',
                cwd=raw, env_extra={"LAINTAS_APP_NAME": "com"}, log_path=log)
            self.assertEqual(proc.wait(timeout=5), 0)
            lines = log.read_text(encoding="utf-8").strip().splitlines()
            self.assertGreaterEqual(len(lines), 2, lines)
            self.assertEqual(Path(lines[0]).resolve(), Path(app_host.__file__).resolve().parent)
            self.assertEqual(lines[1], __import__("sys").executable)
            self.assertTrue((Path(lines[0]) / "bundled_apps" / "com" / "server.py").is_file())


class ComAvatarStateTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.prev_home = os.environ.get("LAINTAS_HOME")
        os.environ["LAINTAS_HOME"] = self.home.name
        self.addCleanup(self._restore_home)
        self._cwd = os.getcwd()
        os.chdir(self.work.name)
        self.addCleanup(os.chdir, self._cwd)
        self.com = _load_com_server()

    def _restore_home(self):
        if self.prev_home is None:
            os.environ.pop("LAINTAS_HOME", None)
        else:
            os.environ["LAINTAS_HOME"] = self.prev_home

    def test_bindings_live_under_app_state_and_complete_is_brief(self):
        record = self.com.assign_style("operator", "bloom")
        self.assertEqual(record["source"], "preset")
        self.assertEqual(record["style"], "bloom")
        self.assertTrue(record["states"]["success"].endswith("bloom/success"))
        saved = json.loads(self.com.avatar_file().read_text(encoding="utf-8"))
        self.assertEqual(saved["agents"]["operator"]["style"], "bloom")
        expected = Path(self.home.name) / "app-state" / "com"
        self.assertTrue(str(self.com.avatar_file()).startswith(str(expected)))

        self.assertEqual(self.com.present_status("operator", "running", True), "working")
        self.assertEqual(self.com.present_status("operator", "idle", False), "success")
        self.com._complete_until["operator"] = 0
        self.assertEqual(self.com.present_status("operator", "idle", False), "idle")


class ComRosterBridgeTests(unittest.TestCase):
    def setUp(self):
        self.registry = SimpleNamespace(
            agent_id="", agent_name="com", parent_remote_id=None,
            terminal_meta=None, app_mode=None, close=lambda: None,
            _push_events=lambda events, req_id=None: None,
        )
        self._cwd = os.getcwd()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(os.chdir, self._cwd)
        self.addCleanup(helpwo_server.stop_server)
        os.chdir(self._tmp.name)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        ok, msg = helpwo_server.start_server(
            self.registry, port=port, session={}, token="tok",
            agent_id="local-com-test",
            app_profile={"name": "com", "allowed_kinds": app_host.APP_ALLOWED_KINDS})
        self.assertTrue(ok, msg)
        self.base = f"http://127.0.0.1:{port}"
        self.auth = {"Authorization": "token tok"}

    def test_roster_and_transcript_require_the_token(self):
        for path in ("/api/local-roster", "/api/local-transcript"):
            with self.assertRaises(HTTPError) as refused:
                urlopen(self.base + path, timeout=2)
            self.assertEqual(refused.exception.code, 403)

    def test_roster_lists_agents_and_terminals(self):
        agents = [
            SimpleNamespace(
                id="primary", name="primary", status="idle", role="primary",
                profile=SimpleNamespace(title="Conductor", description="Coordinates", specialist_role=None),
                home_terminal="term0", stationed_terminal="term0",
                active_assignment=None,
            ),
            SimpleNamespace(
                id="operator", name="operator", status="running", role="deployed",
                profile=SimpleNamespace(title="Operator", description="Does the work", specialist_role=None),
                home_terminal="work", stationed_terminal="work",
                active_assignment=object(),
            ),
        ]
        terminals = [
            SimpleNamespace(
                name="term0", command="bash", parent_terminal=None,
                stationed_agent_id="primary", last_cwd=None, kind="shell",
                session=SimpleNamespace(is_alive=lambda: True),
            ),
            SimpleNamespace(
                name="work", command="bash", parent_terminal="term0",
                stationed_agent_id="operator", last_cwd="/tmp", kind="shell",
                session=SimpleNamespace(is_alive=lambda: True),
            ),
        ]
        with mock.patch("agent_loop.get_all_agents", return_value=agents), \
                mock.patch("agent_loop.get_all_terminals", return_value=terminals), \
                mock.patch("agent_loop.agent_deployment_terminal",
                           side_effect=lambda agent: agent.stationed_terminal), \
                mock.patch("agent_loop.get_agent", return_value=SimpleNamespace(chat_history=[])):
            roster = json.load(urlopen(Request(self.base + "/api/local-roster", headers=self.auth), timeout=2))
        self.assertEqual(roster["app"], "com")
        self.assertEqual([item["id"] for item in roster["agents"]], ["primary", "operator"])
        self.assertTrue(roster["agents"][1]["busy"])
        self.assertEqual(roster["agents"][1]["deployment_terminal"], "work")
        names = {item["name"] for item in roster["terminals"]}
        self.assertIn("work", names)
        self.assertNotIn("term0", names)

    def test_transcript_flattens_chat_history(self):
        history = [
            {"role": "user", "content": "Hello team"},
            {"role": "assistant", "content": "I will route that.", "message_kind": "final"},
            {"role": "assistant", "content": [{"type": "text", "text": "Done."}]},
            {"role": "tool", "content": "should be skipped"},
        ]
        with mock.patch("agent_loop.get_agent", return_value=SimpleNamespace(chat_history=history)):
            payload = json.load(urlopen(
                Request(self.base + "/api/local-transcript", headers=self.auth), timeout=2))
        self.assertEqual([item["role"] for item in payload["messages"]],
                         ["user", "assistant", "assistant"])
        self.assertEqual(payload["messages"][0]["content"], "Hello team")
        self.assertEqual(payload["messages"][2]["content"], "Done.")


if __name__ == "__main__":
    unittest.main()
