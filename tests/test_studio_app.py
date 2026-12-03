"""Bundled studio /app: manifest, discovery, topology, and launch entry."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent_loop as runtime
import agent_persistence
import app_host
import cli_args
import laintas_cli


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

    def test_bundled_manifest_parses_and_is_trusted(self):
        path = app_host.bundled_manifest_dir() / "studio.json"
        self.assertTrue(path.is_file())
        import json
        data = json.loads(path.read_text())
        manifest, error = app_host.parse_manifest(data, str(path), scope="builtin")
        self.assertEqual(error, "", error)
        self.assertEqual(manifest.name, "studio")
        self.assertEqual(manifest.persistence, app_host.PERSISTENCE_WORKSPACE)
        self.assertEqual(len(manifest.terminals), 2)
        self.assertEqual({spec["name"] for spec in manifest.terminals},
                         {"work", "explore"})
        self.assertEqual({spec["name"] for spec in manifest.agents},
                         {"operator", "explorer"})
        self.assertTrue(app_host.is_trusted(manifest))

    def test_discover_lists_builtin_studio(self):
        manifests, problems = app_host.discover_manifests(tempfile.gettempdir())
        self.assertIn("studio", manifests, problems)
        self.assertEqual(manifests["studio"].scope, "builtin")
        self.assertTrue(app_host.is_trusted(manifests["studio"]))

    def test_configure_runtime_stations_specialists_on_named_terminals(self):
        manifests, _ = app_host.discover_manifests(tempfile.gettempdir())
        manifest = manifests["studio"]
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
        self.assertEqual(self.primary.profile.title, "Studio conductor")
        # Agent identity is not collapsed into the terminal name.
        self.assertNotEqual(operator.id, "work")
        self.assertNotEqual(explorer.id, "explore")

    def test_launch_app_flag_is_parsed(self):
        args = cli_args.build_parser().parse_args(["--launch-app", "studio"])
        self.assertEqual(args.launch_app, "studio")
        self.assertTrue(hasattr(laintas_cli, "_launch_app_from_flag"))
        self.assertTrue(hasattr(laintas_cli, "_open_app_cockpit"))
        self.assertTrue(hasattr(laintas_cli, "_create_restored_terminal_session"))
