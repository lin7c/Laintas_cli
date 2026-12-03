"""The official bundled /app is com; studio is no longer shipped as a builtin."""
from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent_loop as runtime
import agent_persistence
import app_host
import cli_args
import laintas_cli
import updater


class StudioAppTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        for target, attr, value in (
            (runtime, "_agent_registry", {}),
            (runtime, "_terminal_registry", {}),
            (agent_persistence, "AGENTS_DIR", Path(directory.name) / "agents"),
        ):
            patch = mock.patch.object(target, attr, value)
            patch.start()
            self.addCleanup(patch.stop)
        (Path(directory.name) / "agents").mkdir()
        self.root_shell = mock.Mock(command="bash", full_output="")
        self.root_shell.is_alive.return_value = True
        runtime.register_terminal(self.root_shell, "bash", 0, name="term0")
        self.primary = runtime.register_agent(name="primary", role="primary")
        self.primary.home_terminal = "term0"
        self.shell = mock.Mock(command="bash", full_output="")
        self.shell.is_alive.return_value = True

    def test_studio_is_not_a_shipped_builtin(self):
        path = app_host.bundled_manifest_dir() / "studio.json"
        self.assertFalse(path.exists())
        manifests, problems = app_host.discover_manifests(tempfile.gettempdir())
        self.assertNotIn("studio", manifests, problems)
        self.assertIn("com", manifests, problems)
        self.assertEqual(manifests["com"].scope, "builtin")
        self.assertTrue(app_host.is_trusted(manifests["com"]))
        self.assertEqual(
            app_host.WITHDRAWN_BUNDLED_APPS, frozenset({"studio"}))

    def test_leftover_bundled_studio_is_not_listed(self):
        bundled = Path(tempfile.mkdtemp()) / "bundled_apps"
        bundled.mkdir()
        real_com = Path(app_host.__file__).resolve().parent / "bundled_apps" / "com.json"
        (bundled / "com.json").write_text(real_com.read_text(encoding="utf-8"), encoding="utf-8")
        (bundled / "studio.json").write_text(
            '{"name": "studio", "description": "leftover", '
            '"persistence": "workspace"}',
            encoding="utf-8",
        )
        with mock.patch.object(app_host, "bundled_manifest_dir", return_value=bundled):
            manifests, problems = app_host.discover_manifests(tempfile.gettempdir())
        self.assertNotIn("studio", manifests, problems)
        self.assertIn("com", manifests)

    def test_configure_runtime_stations_specialists_on_named_terminals(self):
        data = {
            "name": "workspace",
            "description": "Test workspace",
            "persistence": "workspace",
            "prompt": "You coordinate the workspace.",
            "terminals": [
                {"name": "work", "command": "bash", "cwd": "."},
                {"name": "explore", "command": "bash", "cwd": "."},
            ],
            "agents": [
                {
                    "name": "operator",
                    "parent": "primary",
                    "terminal": "work",
                    "title": "Operator",
                    "prompt": "Do concrete work.",
                    "tools": ["*"],
                },
                {
                    "name": "explorer",
                    "parent": "primary",
                    "terminal": "explore",
                    "profile": "explorer",
                    "title": "Explorer",
                    "prompt": "Investigate the workspace.",
                    "tools": ["*"],
                },
            ],
            "agent": {
                "title": "Workspace conductor",
                "prompt": "Coordinate the roster.",
                "tools": ["*"],
            },
        }
        manifest, error = app_host.parse_manifest(
            data, "workspace.json", scope="project")
        self.assertEqual(error, "", error)
        rollback = app_host.configure_runtime(
            manifest, runtime, lambda spec: self.shell)
        self.addCleanup(rollback)
        self.assertIsNotNone(runtime.get_terminal("work"))
        self.assertIsNotNone(runtime.get_terminal("explore"))
        operator = runtime.get_agent("operator")
        explorer = runtime.get_agent("explorer")
        self.assertEqual(operator.parent_id, "primary")
        self.assertEqual(explorer.parent_id, "primary")
        self.assertEqual(runtime.agent_deployment_terminal(operator), "work")
        self.assertEqual(runtime.agent_deployment_terminal(explorer), "explore")
        self.assertEqual(runtime.get_terminal("work").stationed_agent_id, "operator")
        self.assertEqual(runtime.get_terminal("explore").stationed_agent_id, "explorer")
        self.assertEqual(self.primary.profile.title, "Workspace conductor")
        self.assertNotEqual(operator.id, "work")
        self.assertNotEqual(explorer.id, "explore")

    def test_launch_app_flag_is_parsed(self):
        args = cli_args.build_parser().parse_args(["--launch-app", "com"])
        self.assertEqual(args.launch_app, "com")
        self.assertTrue(hasattr(laintas_cli, "_launch_app_from_flag"))
        self.assertTrue(hasattr(laintas_cli, "_open_app_cockpit"))
        self.assertTrue(hasattr(laintas_cli, "_create_restored_terminal_session"))

    def test_source_update_removes_leftover_bundled_studio(self):
        root = Path(tempfile.mkdtemp())
        leftover = root / "bundled_apps" / "studio.json"
        leftover.parent.mkdir(parents=True)
        leftover.write_text('{"name": "studio"}', encoding="utf-8")
        notes = []
        updater.remove_withdrawn_bundled_apps(str(root), notes.append)
        self.assertFalse(leftover.exists())
        self.assertTrue(any("studio.json" in line for line in notes))
