"""Bundled com /app: manifest, host roster reuse, sessions, and portraits."""
from __future__ import annotations

import importlib.util
import json
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app_host
import app_host_bridge
import helpwo_server


def _load_com_server():
    path = app_host.bundled_manifest_dir() / "com" / "server.py"
    spec = importlib.util.spec_from_file_location("com_server", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _agent(aid, title, role="deployed", terminal="term0", status="idle", description=""):
    return SimpleNamespace(
        id=aid, name=aid, status=status, role=role,
        profile=SimpleNamespace(title=title, description=description, specialist_role=None),
        home_terminal=terminal, stationed_terminal=terminal,
        active_assignment=object() if status in {"queued", "running", "thinking", "waiting"} else None,
    )


def _term(name, parent=None, stationed=None, cwd=None, alive=True, kind="shell"):
    return SimpleNamespace(
        name=name, command="bash", parent_terminal=parent,
        stationed_agent_id=stationed, last_cwd=cwd, kind=kind,
        session=SimpleNamespace(is_alive=lambda: alive, full_output="prompt$ ls\nREADME\n"),
    )


class ComManifestTests(unittest.TestCase):
    def test_bundled_manifest_is_a_web_app_and_does_not_invent_a_team(self):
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
        self.assertFalse(manifest.terminals)
        self.assertFalse(manifest.agents)
        self.assertTrue(app_host.is_trusted(manifest))
        text = json.dumps(data) + manifest.prompt + manifest.description
        for forbidden in ("Muse", "Grok Bot", "Grok", "muse", "operator", "explorer", "Conductor"):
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

    def test_header_has_a_labeled_settings_control(self):
        html = (app_host.bundled_manifest_dir() / "com" / "static" / "index.html").read_text(encoding="utf-8")
        js = (app_host.bundled_manifest_dir() / "com" / "static" / "app.js").read_text(encoding="utf-8")
        css = (app_host.bundled_manifest_dir() / "com" / "static" / "app.css").read_text(encoding="utf-8")
        self.assertIn('id="settings-trigger"', html)
        self.assertIn("Settings", html)
        self.assertIn('aria-controls="settings-panel"', html)
        # Theme is inside Settings, not a standalone sun/gear in the header.
        self.assertNotIn("theme-toggle", html)
        self.assertNotIn("dark-mode", html)
        self.assertNotIn("night-mode", html)
        self.assertIn("Change portrait", js)
        self.assertIn("agentLabel", js)
        self.assertIn("positionPanel", js)
        self.assertIn("Edit settings", js)
        self.assertNotIn('id="term-input-form"', html)
        self.assertIn('id="term-grid"', html)
        self.assertIn('id="term-stage"', html)
        self.assertIn('id="jump-latest"', html)
        self.assertIn('id="thread-scroll"', html)
        self.assertIn('name="term-kind"', html)
        self.assertIn("Talk to", js)
        self.assertIn("workTerminals", js)
        self.assertIn("document.contains", js)
        self.assertIn("expandTerminal", js)
        self.assertIn("jumpToLatest", js)
        self.assertIn("placeApprovalRow", js)
        self.assertIn("is-mine", js)
        self.assertIn("Show more", js)
        self.assertIn("You approved", js)
        self.assertIn("seqReady", js)
        self.assertIn("is-mine", css)
        self.assertIn("approval-toggle", css)

    def test_preset_portraits_are_sliced_raster_art(self):
        presets = json.loads(
            (app_host.bundled_manifest_dir() / "com" / "static" / "avatars" / "presets.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(len(presets["styles"]), 8)
        self.assertEqual(presets["states"], ["idle", "working", "success"])
        for style in presets["styles"]:
            for state in presets["states"]:
                path = app_host.bundled_manifest_dir() / "com" / "static" / "avatars" / style / f"{state}.png"
                self.assertTrue(path.is_file(), path)
                self.assertGreater(path.stat().st_size, 1000)
                self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        # The hand-drawn SVG set must not still be the shipped default.
        for legacy in ("ink", "bloom", "cedar", "tide", "ember", "glen"):
            self.assertFalse(
                (app_host.bundled_manifest_dir() / "com" / "static" / "avatars" / legacy).exists(),
                legacy)


class ComLaunchEnvTests(unittest.TestCase):
    def test_spawn_sets_cli_root_python_and_host_bridge(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw) / "home"
            home.mkdir()
            log = Path(raw) / "app.log"
            published = {
                "url": "http://127.0.0.1:59999",
                "token": "host-token",
                "agent_id": "primary",
            }
            with mock.patch("paths.LAINTAS_HOME", str(home)):
                app_host.state_root().mkdir(parents=True)
                (app_host.state_root() / "host-bridge.json").write_text(
                    json.dumps(published), encoding="utf-8")
                proc = app_host.spawn_app_process(
                    'printf "%s\\n%s\\n%s\\n%s\\n" "$LAINTAS_CLI_ROOT" "$LAINTAS_PYTHON" '
                    '"$LAINTAS_HOST_BRIDGE_URL" "$LAINTAS_HOST_BRIDGE_AGENT_ID"',
                    cwd=raw, env_extra={"LAINTAS_APP_NAME": "com"}, log_path=log)
            self.assertEqual(proc.wait(timeout=5), 0)
            lines = log.read_text(encoding="utf-8").strip().splitlines()
            self.assertGreaterEqual(len(lines), 4, lines)
            self.assertEqual(Path(lines[0]).resolve(), Path(app_host.__file__).resolve().parent)
            self.assertEqual(lines[1], __import__("sys").executable)
            self.assertEqual(lines[2], published["url"])
            self.assertEqual(lines[3], "primary")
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

    def test_bindings_live_under_app_state_and_defaults_follow_host_agents(self):
        self.assertEqual(self.com.default_style_for("primary"), "char-1")
        self.assertEqual(self.com.default_style_for("scout"), "char-2")
        self.assertEqual(self.com.default_style_for("foreman"), "char-3")
        record = self.com.assign_style("scout", "char-6")
        self.assertEqual(record["source"], "preset")
        self.assertEqual(record["style"], "char-6")
        self.assertTrue(record["states"]["success"].endswith("char-6/success"))
        saved = json.loads(self.com.avatar_file().read_text(encoding="utf-8"))
        self.assertEqual(saved["agents"]["scout"]["style"], "char-6")
        expected = Path(self.home.name) / "app-state" / "com"
        self.assertTrue(str(self.com.avatar_file()).startswith(str(expected)))

        self.assertEqual(self.com.present_status("scout", "running", True), "working")
        self.assertEqual(self.com.present_status("scout", "idle", False), "success")
        self.com._complete_until["scout"] = 0
        self.assertEqual(self.com.present_status("scout", "idle", False), "idle")
        # Existing AgentInfo statuses: thinking/running/queued/waiting are Working;
        # done latches Complete; error/aborted return to Idle without Complete.
        self.assertEqual(self.com.present_status("primary", "thinking", False), "working")
        self.assertEqual(self.com.present_status("primary", "waiting", False), "working")
        self.assertEqual(self.com.present_status("primary", "done", False), "success")
        self.com._complete_until.pop("primary", None)
        self.com._working_since.pop("primary", None)
        self.assertEqual(self.com.present_status("primary", "thinking", False), "working")
        self.assertEqual(self.com.present_status("primary", "error", False), "working")
        self.com._working_since["primary"] = 0
        self.assertEqual(self.com.present_status("primary", "error", False), "idle")


class HostBridgeTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.addCleanup(app_host_bridge.stop)
        self._paths = mock.patch("paths.LAINTAS_HOME", Path(self.home.name))
        self._paths.start()
        self.addCleanup(self._paths.stop)
        app_host_bridge.stop()

    def test_roster_includes_default_agents_and_term0(self):
        agents = [
            _agent("primary", "Primary", role="primary", terminal="term0"),
            _agent("scout", "Code Specialist", role="pool", terminal=None, description="Works on existing codebases"),
            _agent("foreman", "Foreman", role="pool", terminal=None),
            _agent("reviewer", "Reviewer", role="deployed", terminal="review", status="running"),
        ]
        terminals = [
            _term("term0", stationed="primary", cwd="/work"),
            _term("review", parent="term0", stationed="reviewer"),
            _term("com", parent="term0"),
        ]
        info = app_host_bridge.start(token="tok", port=0)
        auth = {"Authorization": "token tok"}
        with mock.patch("agent_loop.get_all_agents", return_value=agents), \
                mock.patch("agent_loop.get_all_terminals", return_value=terminals), \
                mock.patch("agent_loop.agent_deployment_terminal",
                           side_effect=lambda agent: agent.stationed_terminal):
            roster = json.load(urlopen(Request(info["url"] + "/api/local-roster", headers=auth), timeout=2))
        self.assertEqual(roster["source"], "host")
        self.assertEqual([item["id"] for item in roster["agents"]],
                         ["primary", "scout", "foreman", "reviewer"])
        names = {item["name"] for item in roster["terminals"]}
        self.assertEqual(names, {"term0", "review", "com"})
        self.assertTrue(roster["agents"][3]["busy"])

    def test_parent_roster_hides_nested_proxy_agents(self):
        agents = [
            _agent("primary", "Primary", role="primary", terminal="term0"),
            _agent("scout", "Code Specialist", role="pool", terminal=None),
            _agent("notes/primary", "Primary", role="primary", terminal="notes"),
        ]
        agents[-1].remote_terminal = "notes"
        agents[-1].remote_agent = "primary"
        terminals = [
            _term("term0", stationed="primary", cwd="/work"),
            _term("notes", parent="term0", kind="nested_cli"),
            _term("com", parent="term0", kind="app"),
        ]
        info = app_host_bridge.start(token="tok-nested", port=0)
        auth = {"Authorization": "token tok-nested"}
        with mock.patch("agent_loop.get_all_agents", return_value=agents), \
                mock.patch("agent_loop.get_all_terminals", return_value=terminals), \
                mock.patch("agent_loop.agent_deployment_terminal",
                           side_effect=lambda agent: agent.stationed_terminal):
            roster = json.load(urlopen(Request(info["url"] + "/api/local-roster", headers=auth), timeout=2))
        self.assertEqual([item["id"] for item in roster["agents"]], ["primary", "scout"])
        self.assertNotIn("notes/primary", [item["id"] for item in roster["agents"]])
        self.assertEqual({item["name"] for item in roster["terminals"]}, {"term0", "notes", "com"})

    def test_send_keys_types_into_a_shell_and_rejects_app_terminals(self):
        sent = []
        shell = _term("notes", kind="shell")
        shell.session.send_keys = sent.append
        app = _term("com", kind="app")
        with mock.patch("agent_loop.get_terminal", side_effect=lambda name: {"notes": shell, "com": app}.get(name)):
            status, body = app_host_bridge.send_host_terminal_input({"name": "notes", "text": "echo hi"})
            self.assertEqual(status, 200)
            self.assertEqual(sent, ["echo hi\n"])
            status, body = app_host_bridge.send_host_terminal_input({"name": "com", "text": "echo hi"})
            self.assertEqual(status, 400)
            self.assertIn("application", body["error"])
            sent.clear()
            status, body = app_host_bridge.send_host_terminal_input({"name": "notes", "keys": "ls"})
            self.assertEqual(status, 200)
            self.assertEqual(sent, ["ls"])

    def test_snapshot_reads_existing_output_without_a_query(self):
        term = _term("term0", stationed="primary")
        info = app_host_bridge.start(token="snap-tok", port=0)
        with mock.patch("agent_loop.get_terminal", return_value=term):
            body = json.load(urlopen(Request(
                info["url"] + "/api/local-terminal-snapshot?name=term0",
                headers={"Authorization": "token snap-tok"},
            ), timeout=2))
        self.assertIn("README", body["output"])
        self.assertEqual(body["name"], "term0")

    def test_ensure_state_on_the_parent_publishes_the_host_bridge(self):
        class AgentRegistry:
            def __init__(self):
                self.agent_id = "primary"
                self._push_events = lambda events, req_id=None: None
                self._handle_chat = lambda *a, **k: None

        def launch():
            agent_registry = AgentRegistry()  # noqa: F841 — found via the stack
            return app_host.ensure_state("com", self.home.name + "/work", True)

        directory, state = launch()
        self.assertTrue(state.get("host_bridge_url"))
        self.assertTrue(state.get("host_bridge_token"))
        self.assertEqual(state.get("host_bridge_agent_id"), "primary")
        published = app_host_bridge.load_published()
        self.assertEqual(published["url"], state["host_bridge_url"])
        self.assertTrue(directory.is_dir())


class ComServerSessionTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.work = tempfile.TemporaryDirectory()
        self.addCleanup(self.work.cleanup)
        self.prev = {
            key: os.environ.get(key)
            for key in (
                "LAINTAS_HOME", "LAINTAS_APP_BRIDGE_URL", "LAINTAS_APP_TOKEN",
                "LAINTAS_APP_AGENT_ID", "LAINTAS_HOST_BRIDGE_URL",
                "LAINTAS_HOST_BRIDGE_TOKEN", "LAINTAS_HOST_BRIDGE_AGENT_ID",
            )
        }
        os.environ["LAINTAS_HOME"] = self.home.name
        self._cwd = os.getcwd()
        os.chdir(self.work.name)
        self.addCleanup(os.chdir, self._cwd)
        self.addCleanup(self._restore)
        self.com = _load_com_server()

    def _restore(self):
        for key, value in self.prev.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    def test_sessions_view_always_includes_host_and_open_uses_session_kinds(self):
        os.environ["LAINTAS_HOST_BRIDGE_URL"] = "http://127.0.0.1:1"
        os.environ["LAINTAS_HOST_BRIDGE_TOKEN"] = "h"
        os.environ["LAINTAS_HOST_BRIDGE_AGENT_ID"] = "primary"
        os.environ["LAINTAS_APP_BRIDGE_URL"] = "http://127.0.0.1:2"
        os.environ["LAINTAS_APP_TOKEN"] = "a"
        os.environ["LAINTAS_APP_AGENT_ID"] = "local-com"

        def fake_kind(kind, payload=None, timeout=90.0):
            if kind == "session-list":
                return 200, {"sessions": [{"user": "alice", "alive": True}], "max": 8}
            if kind == "session-open":
                self.assertEqual(payload, {"user": "bob"})
                return 200, {"user": "bob", "url": "http://127.0.0.1:3",
                             "token": "bob-token", "agentId": "local-com-bob",
                             "persistent": True}
            return 500, {"error": kind}

        with mock.patch.object(self.com, "call_session_kind", side_effect=fake_kind):
            view = self.com.list_sessions_view()
            self.assertEqual(view["current"], "host")
            self.assertEqual(view["sessions"][0]["id"], "host")
            self.assertEqual(view["sessions"][1]["id"], "alice")
            status, opened = self.com.open_user_session("bob")
        self.assertEqual(status, 200)
        self.assertEqual(opened["current"], "bob")
        self.assertEqual(self.com.current_session_id(), "bob")

    def test_member_session_is_a_subset_of_host_agents(self):
        status, opened = self.com.open_member_session("primary-only", ["primary"])
        self.assertEqual(status, 200)
        self.assertEqual(opened["agent_ids"], ["primary"])
        self.assertEqual(self.com.current_session_id(), "primary-only")
        handler = self.com.Handler.__new__(self.com.Handler)
        roster = handler._decorate_roster({
            "app": "host",
            "agents": [
                {"id": "primary", "status": "idle", "busy": False},
                {"id": "scout", "status": "idle", "busy": False},
                {"id": "foreman", "status": "idle", "busy": False},
            ],
            "terminals": [
                {"name": "term0", "stationed_agent_id": "primary"},
                {"name": "com", "stationed_agent_id": None},
            ],
        })
        self.assertEqual([item["id"] for item in roster["agents"]], ["primary"])
        self.assertEqual({item["name"] for item in roster["terminals"]}, {"term0"})
        self.assertEqual(roster["chat_agent_id"], "primary")

    def test_decorate_hides_nested_identities_and_app_terminals(self):
        handler = self.com.Handler.__new__(self.com.Handler)
        roster = handler._decorate_roster({
            "app": "host",
            "agents": [
                {"id": "primary", "status": "idle", "busy": False},
                {"id": "scout", "status": "idle", "busy": False},
                {"id": "notes/primary", "status": "idle", "busy": False, "remote_terminal": "notes"},
            ],
            "terminals": [
                {"name": "term0", "stationed_agent_id": "primary", "kind": "shell"},
                {"name": "notes", "stationed_agent_id": None, "kind": "nested_cli"},
                {"name": "com", "stationed_agent_id": None, "kind": "app"},
            ],
        })
        self.assertEqual([item["id"] for item in roster["agents"]], ["primary", "scout"])
        self.assertEqual({item["name"] for item in roster["terminals"]}, {"term0", "notes"})
        self.assertEqual(roster["chat_agent_id"], "primary")

    def test_talk_to_sets_the_session_chat_target(self):
        status, opened = self.com.open_member_session("duo", ["primary", "scout"])
        self.assertEqual(status, 200)
        status, body = self.com.set_talk_target("scout")
        self.assertEqual(status, 200)
        self.assertEqual(body["chat_agent_id"], "scout")
        self.assertEqual(self.com.chat_agent_id(), "scout")
        status, body = self.com.set_talk_target("notes/primary")
        self.assertEqual(status, 400)
        status, body = self.com.set_talk_target("foreman")
        self.assertEqual(status, 400)


class ComHttpTests(unittest.TestCase):
    def setUp(self):
        self.com = _load_com_server()
        self.home = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        os.environ["LAINTAS_HOME"] = self.home.name
        self.host = app_host_bridge.start(token="host-tok", port=0)
        self.addCleanup(app_host_bridge.stop)
        os.environ["LAINTAS_HOST_BRIDGE_URL"] = self.host["url"]
        os.environ["LAINTAS_HOST_BRIDGE_TOKEN"] = "host-tok"
        os.environ["LAINTAS_HOST_BRIDGE_AGENT_ID"] = "primary"
        agents = [
            _agent("primary", "Primary", role="primary", terminal="term0"),
            _agent("scout", "Code Specialist", role="pool", terminal=None),
            _agent("foreman", "Foreman", role="pool", terminal=None),
        ]
        terminals = [_term("term0", stationed="primary"), _term("shell-2", parent="term0")]
        self.patches = [
            mock.patch("agent_loop.get_all_agents", return_value=agents),
            mock.patch("agent_loop.get_all_terminals", return_value=terminals),
            mock.patch("agent_loop.agent_deployment_terminal",
                       side_effect=lambda agent: agent.stationed_terminal),
            mock.patch("agent_loop.get_agent", return_value=SimpleNamespace(chat_history=[])),
            mock.patch("agent_loop.get_terminal",
                       side_effect=lambda name: next((t for t in terminals if t.name == name), None)),
        ]
        for patch in self.patches:
            patch.start()
            self.addCleanup(patch.stop)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        # Bind the com handler on an ephemeral port without fighting 8787.
        original_port = self.com.PORT
        self.com.PORT = self.port
        self.addCleanup(lambda: setattr(self.com, "PORT", original_port))
        self.httpd = self.com.ThreadingHTTPServer(("127.0.0.1", self.port), self.com.Handler)
        thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.httpd.shutdown)
        self.base = f"http://127.0.0.1:{self.port}"

    def test_roster_endpoint_returns_host_defaults_and_real_terminals(self):
        roster = json.load(urlopen(self.base + "/api/roster", timeout=2))
        self.assertEqual([item["id"] for item in roster["agents"]],
                         ["primary", "scout", "foreman"])
        self.assertEqual(roster["agents"][0]["avatar"]["style"], "char-1")
        self.assertEqual(roster["agents"][1]["avatar"]["style"], "char-2")
        self.assertEqual(roster["agents"][2]["avatar"]["style"], "char-3")
        self.assertEqual({item["name"] for item in roster["terminals"]}, {"term0", "shell-2"})
        self.assertEqual(roster["session"], "host")
        sessions = json.load(urlopen(self.base + "/api/sessions", timeout=2))
        self.assertEqual(sessions["sessions"][0]["id"], "host")
        self.assertTrue(sessions["host_configured"])
        snap = json.load(urlopen(self.base + "/api/terminals/term0/snapshot", timeout=2))
        self.assertIn("README", snap.get("output") or snap.get("data") or "")
        boot = json.load(urlopen(self.base + "/api/bootstrap", timeout=2))
        self.assertTrue(boot["host_bridge_configured"])


if __name__ == "__main__":
    unittest.main()


class HostBridgeHireTests(unittest.TestCase):
    def test_hire_rejects_invalid_names(self):
        import app_host_bridge
        status, body = app_host_bridge.hire_host_agent({"name": "bad name"})
        self.assertEqual(status, 400)
        self.assertIn("name", body["error"].lower())

    def test_term_rejects_reserved_name(self):
        import app_host_bridge
        status, body = app_host_bridge.create_host_terminal({"name": "term0"})
        self.assertEqual(status, 400)

    def test_refresh_host_session_copies_loaded_login(self):
        import app_host_bridge
        import types
        registry = types.SimpleNamespace(_session=None)
        session = {"userId": "abc", "cookies": {"__Secure-laintas-v2.session_token": "x"}}
        fake = types.SimpleNamespace(load_session=lambda: session)
        with mock.patch.dict("sys.modules", {"laintas_cli": fake}):
            loaded = app_host_bridge.refresh_host_session(registry)
        self.assertEqual(loaded["userId"], "abc")
        self.assertEqual(registry._session["userId"], "abc")


    def test_hire_options_include_general_defaults(self):
        import app_host_bridge
        options = app_host_bridge.list_hire_options()
        self.assertIn("roles", options)
        self.assertIn("tools", options)
        self.assertIn("models", options)
        self.assertIn("terminals", options)
        self.assertEqual(options["defaults"]["tools"], "snapshot")
        self.assertEqual(options["defaults"]["model"], "")
        self.assertEqual(options["defaults"]["terminal"], "")
        general = next(role for role in options["roles"] if not role["id"])
        self.assertEqual(general["title"], "General Agent")
        self.assertEqual(general["tool_mode_default"], "snapshot")

    def test_hire_rejects_unknown_tool_policy(self):
        import app_host_bridge
        status, body = app_host_bridge.hire_host_agent({"name": "ok-name", "tools": "mystery"})
        self.assertEqual(status, 400)
        self.assertIn("tools", body["error"].lower())


    def test_update_agent_requires_id(self):
        import app_host_bridge
        status, body = app_host_bridge.update_host_agent({"name": "x"})
        self.assertEqual(status, 400)
        self.assertIn("id", body["error"].lower())

    def test_station_requires_target(self):
        import app_host_bridge
        status, body = app_host_bridge.station_host_agent({"id": "willow"})
        self.assertEqual(status, 400)
        self.assertIn("terminal", body["error"].lower())

    def test_set_host_mode_requires_name(self):
        import app_host_bridge
        status, body = app_host_bridge.set_host_mode({})
        self.assertEqual(status, 400)

    def test_com_supports_ssh_and_ssh_cli_terminals_in_ui_and_roster(self):
        com = _load_com_server()
        handler = com.Handler.__new__(com.Handler)
        roster = handler._decorate_roster({
            "app": "host",
            "agents": [
                {"id": "primary", "status": "idle", "busy": False},
                {"id": "prod/primary", "status": "idle", "busy": False, "remote_terminal": "prod"},
            ],
            "terminals": [
                {"name": "term0", "stationed_agent_id": "primary", "kind": "shell"},
                {"name": "jump", "stationed_agent_id": None, "kind": "ssh", "ssh_target": "ops@jump.local", "ssh_port": 2222},
                {"name": "prod", "stationed_agent_id": "prod/primary", "kind": "ssh_cli", "ssh_target": "ops@prod.local", "ssh_remote_cli": "laintas-cli"},
                {"name": "com", "stationed_agent_id": None, "kind": "app"},
            ],
        })
        self.assertEqual([a["id"] for a in roster["agents"]], ["primary"])
        terms = {t["name"]: t for t in roster["terminals"]}
        self.assertEqual(set(terms), {"term0", "jump", "prod"})
        self.assertEqual(terms["jump"]["ssh_target"], "ops@jump.local")
        self.assertEqual(terms["prod"]["kind"], "ssh_cli")
        self.assertEqual(terms["prod"]["ssh_remote_cli"], "laintas-cli")

        static_dir = Path(__file__).resolve().parent.parent / "bundled_apps" / "com" / "static"
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        js = (static_dir / "app.js").read_text(encoding="utf-8")
        for token in ('value="ssh"', 'value="ssh_cli"', 'id="term-ssh-target"', 'id="term-ssh-port"', 'id="term-ssh-identity"', 'id="term-ssh-remote-cli"'):
            self.assertIn(token, html)
        for token in ('"SSH·CLI"', '"Remote SSH CLI"', "payload.ssh_target", "payload.ssh_remote_cli"):
            self.assertIn(token, js)

    def test_flatten_transcript_excludes_term0_shell_and_non_chat_inputs(self):
        history = [
            {"role": "user", "content": "ls -la", "input_kind": "shell"},
            {"role": "shell", "content": "README.md", "returncode": 0},
            {"role": "user", "content": "fix the bug", "input_kind": "prompt"},
            {"role": "assistant", "content": "Done."},
            {"role": "user", "content": "y", "input_kind": "interactive"},
            {"role": "user", "content": "/mode", "input_kind": "slash"},
            {"role": "user", "content": "[System: breakpoint-resume]", "input_kind": "system"},
            {"role": "user", "content": "legacy turn without input_kind"},
        ]
        flattened = helpwo_server._flatten_transcript(history)
        self.assertEqual(
            [(item["role"], item["content"]) for item in flattened],
            [
                ("user", "fix the bug"),
                ("assistant", "Done."),
                ("user", "legacy turn without input_kind"),
            ],
        )

    def test_com_ui_fixes_copy_bridge_hover_jitter_dark_bubble_and_approval_anchor(self):
        static_dir = Path(__file__).resolve().parent.parent / "bundled_apps" / "com" / "static"
        css = (static_dir / "app.css").read_text(encoding="utf-8")
        js = (static_dir / "app.js").read_text(encoding="utf-8")
        pkg = json.loads((static_dir.parent / "app.json").read_text(encoding="utf-8"))

        # Dark mode user bubble uses dark ink on light bubble background.
        self.assertIn("--user-bubble-ink: #1c1917;", css)
        self.assertIn("color: var(--user-bubble-ink);", css)
        # Copy button uses continuous hover bridge instead of a dead 8px gap.
        self.assertNotIn("right: calc(100% + 8px);", css)
        self.assertNotIn("left: calc(100% + 8px);", css)
        self.assertIn("right: 100%;", css)
        self.assertIn("padding: 2px 8px 6px 0;", css)
        # Preview terminal hover no longer shifts vertically.
        self.assertNotIn("transform: translateY(-1px);", css)
        # Preview terminal cards update in place and approvals anchor by text.
        self.assertIn("existingCards", js)
        self.assertIn("anchorText", js)
        self.assertIn("transcriptReloadGen", js)
        # Package declares minimum CLI version with host terminal input support.
        self.assertEqual(pkg.get("minCliVersion"), "2.4.0")

    def test_helpwo_server_routes_terminal_snapshot_and_input(self):
        src = (Path(__file__).resolve().parent.parent / "helpwo_server.py").read_text(encoding="utf-8")
        self.assertIn('if path == "/api/local-terminal-snapshot":', src)
        self.assertIn('if path == "/api/local-terminal-input":', src)

    def test_com_http_talk_to_terminal_input_and_health_capabilities(self):
        com = _load_com_server()
        sent = []
        shell = _term("term0", stationed="primary")
        shell.session.send_keys = sent.append
        with tempfile.TemporaryDirectory() as home_dir:
            prev_home = os.environ.get("LAINTAS_HOME")
            os.environ["LAINTAS_HOME"] = home_dir
            host = app_host_bridge.start(token="tok-http", port=0)
            os.environ["LAINTAS_HOST_BRIDGE_URL"] = host["url"]
            os.environ["LAINTAS_HOST_BRIDGE_TOKEN"] = "tok-http"
            os.environ["LAINTAS_HOST_BRIDGE_AGENT_ID"] = "primary"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            httpd = com.ReusableThreadingHTTPServer(("127.0.0.1", port), com.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            try:
                base = f"http://127.0.0.1:{port}"
                health = json.load(urlopen(base + "/api/health", timeout=2))
                self.assertIn("talk_to", health.get("capabilities") or [])
                self.assertIn("terminal_input", health.get("capabilities") or [])

                req_talk = Request(
                    base + "/api/talk-to",
                    data=json.dumps({"agent_id": "scout"}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                talk_resp = json.load(urlopen(req_talk, timeout=2))
                self.assertTrue(talk_resp["ok"])
                self.assertEqual(talk_resp["chat_agent_id"], "scout")

                with mock.patch("agent_loop.get_terminal", return_value=shell):
                    req_keys = Request(
                        base + "/api/terminals/input",
                        data=json.dumps({"name": "term0", "keys": "a"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    keys_resp = json.load(urlopen(req_keys, timeout=2))
                self.assertTrue(keys_resp["ok"])
                self.assertEqual(sent, ["a"])

                req_shutdown = Request(
                    base + "/api/control/shutdown",
                    data=b"{}",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with self.assertRaises(HTTPError) as ctx:
                    urlopen(req_shutdown, timeout=2)
                self.assertEqual(ctx.exception.code, 403)
            finally:
                httpd.shutdown()
                httpd.server_close()
                app_host_bridge.stop()
                if prev_home is None:
                    os.environ.pop("LAINTAS_HOME", None)
                else:
                    os.environ["LAINTAS_HOME"] = prev_home

    def test_local_echo_for_noecho_shell_pty_shows_typing_backspace_and_enter(self):
        import pty as _pty
        import termios as _termios

        master_fd, slave_fd = _pty.openpty()
        try:
            attrs = _termios.tcgetattr(slave_fd)
            attrs[3] &= ~_termios.ECHO
            _termios.tcsetattr(slave_fd, _termios.TCSANOW, attrs)

            chunks = []

            class FakeNoEchoShell:
                def __init__(self, fd):
                    self.master_fd = fd
                    self.command_lock = threading.RLock()
                    self.output_lock = threading.RLock()

                def is_alive(self):
                    return True

                def send_keys(self, data):
                    os.write(self.master_fd, data.encode("utf-8"))

                def read_output(self, timeout=0):
                    return ""

                def _record_output(self, data: bytes):
                    chunks.append(data.decode("utf-8", "replace"))

                @property
                def full_output(self):
                    return "".join(chunks)

            sess = FakeNoEchoShell(master_fd)
            term = SimpleNamespace(name="sh-echo", kind="shell", session=sess)
            with mock.patch("agent_loop.get_terminal", return_value=term):
                status, res = app_host_bridge.send_host_terminal_input({"name": "sh-echo", "keys": "lsx"})
                self.assertEqual(status, 200)
                self.assertEqual(res.get("output"), "$ lsx")

                status, res = app_host_bridge.send_host_terminal_input({"name": "sh-echo", "keys": "\x7f"})
                self.assertEqual(status, 200)
                self.assertEqual(res.get("output"), "$ ls")

                status, res = app_host_bridge.send_host_terminal_input({"name": "sh-echo", "keys": "\n"})
                self.assertEqual(status, 200)
                self.assertEqual(res.get("output"), "$ ls\n")
                self.assertEqual(sess.full_output, "$ ls\n")
        finally:
            os.close(master_fd)
            os.close(slave_fd)

    def test_com_polish_no_flicker_dark_session_create_and_terminal_cursor(self):
        static_dir = Path(__file__).resolve().parent.parent / "bundled_apps" / "com" / "static"
        css = (static_dir / "app.css").read_text(encoding="utf-8")
        js = (static_dir / "app.js").read_text(encoding="utf-8")

        self.assertIn(".msg.no-anim", css)
        self.assertIn('html[data-theme="dark"] .session-new-row button[type="submit"]', css)
        self.assertIn('html[data-theme="dark"] .session-new input', css)
        self.assertIn('html[data-theme="dark"] #session-edit-save', css)
        self.assertIn(".term-frame-live:focus .term-output::after", css)

        self.assertIn("transcriptSignature", js)
        self.assertIn("domTranscriptSignature", js)
        self.assertIn("normalizeSnapshotText", js)
        self.assertNotIn('img.classList.add("is-swapping")', js)
