"""Project as an extension: the registry, the scanner, the registration.

Project is a user-facing map -- registry, dependency graph, and a
directory scanner that drafts both. The properties tested here are the
ones the design rests on: a scan produces a draft and never the
registry, dependency edges carry their direction and their cycle flags,
and the command is an ordinary extension registration like ai-pow's.
"""
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import extension_manager
from tests.extension_packages import RecordingConsole, bind_context

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extensions" / "project"


def _load_package():
    name = "laintas_extension_project_test"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(
        name, EXTENSION / "main.py",
        submodule_search_locations=[str(EXTENSION)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


MAIN = _load_package()
STORE = importlib.import_module(f"{MAIN.__name__}.store")
SCAN = importlib.import_module(f"{MAIN.__name__}.scan")
GRAPH = importlib.import_module(f"{MAIN.__name__}.graph")


class HomeCase(unittest.TestCase):
    """A throwaway LAINTAS_HOME so the store writes nowhere real."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="laintas-project-")
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(os.path.realpath(self.tmp.name))
        patcher = mock.patch.dict(os.environ,
                                  {"LAINTAS_HOME": str(self.home)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def registry_file(self) -> Path:
        return self.home / "project" / "projects.json"

    def add(self, registry, name):
        path = self.home / name
        path.mkdir(parents=True, exist_ok=True)
        return STORE.add_project(registry, name, str(path))


class StoreTests(HomeCase):
    def test_registry_layout_and_draft_are_account_specific(self):
        import extension_runtime
        import paths
        STORE.save_draft({"legacy": True})
        ctx = extension_runtime.ExtensionContext(
            "project", RecordingConsole(), None, str(self.home), mock.Mock())
        self.addCleanup(MAIN.teardown)
        with mock.patch.object(paths, "LAINTAS_HOME", self.home / "account-a"):
            MAIN.setup(ctx)
            self.assertIsNone(STORE.load_draft())
            registry = STORE.load_registry()
            self.add(registry, "private")
            STORE.save_registry(registry)
            STORE.save_layout({"private": {}})
            STORE.save_draft({"account": "a"})
            MAIN.teardown()
        with mock.patch.object(paths, "LAINTAS_HOME", self.home / "account-b"):
            MAIN.setup(ctx)
            self.assertEqual(STORE.load_registry()["projects"], [])
            self.assertEqual(STORE.load_layout(), {})
            self.assertIsNone(STORE.load_draft())
            MAIN.teardown()
        with mock.patch.object(paths, "LAINTAS_HOME", self.home / "account-a"):
            MAIN.setup(ctx)
            self.assertIn("private", STORE.load_layout())
            self.assertEqual(STORE.load_draft(), {"account": "a"})
            self.assertEqual(STORE.load_registry()["projects"][0]["name"], "private")
            MAIN.teardown()
        self.assertEqual(STORE.load_draft(), {"legacy": True})

    def test_add_show_set_remove_round_trip(self):
        registry = STORE.load_registry()
        alpha = self.add(registry, "alpha")
        beta = self.add(registry, "beta")
        STORE.set_field(registry, "alpha", "goal", "Ship the map")
        STORE.set_field(registry, "ALPHA", "next", "Draw the graph")
        STORE.set_field(registry, "alpha", "status", "paused")
        STORE.add_edge(registry, "alpha", "beta", "uses its API")
        STORE.save_registry(registry)

        loaded = STORE.load_registry()
        found = STORE.find_project(loaded, "Alpha")
        self.assertEqual(found["id"], alpha["id"])
        self.assertEqual(found["goal"], "Ship the map")
        self.assertEqual(found["next"], "Draw the graph")
        self.assertEqual(found["status"], "paused")
        self.assertEqual(
            [p["name"] for p in STORE.dependencies(loaded, alpha["id"])],
            ["beta"])
        self.assertEqual(
            [p["name"] for p in STORE.dependents(loaded, beta["id"])],
            ["alpha"])

        removed, edge_count = STORE.remove_project(loaded, "beta")
        self.assertEqual(removed["id"], beta["id"])
        self.assertEqual(edge_count, 1)
        self.assertEqual(loaded["edges"], [])
        self.assertIsNone(STORE.find_project(loaded, "beta"))

    def test_duplicate_name_and_bad_status_are_refused(self):
        registry = STORE.load_registry()
        self.add(registry, "alpha")
        with self.assertRaises(ValueError):
            self.add(registry, "Alpha")
        with self.assertRaises(ValueError):
            STORE.set_field(registry, "alpha", "status", "blocked")
        with self.assertRaises(ValueError):
            STORE.set_field(registry, "alpha", "owner", "me")

    def test_link_unlink_and_cycle_flag(self):
        registry = STORE.load_registry()
        for name in ("a", "b", "c"):
            self.add(registry, name)
        STORE.add_edge(registry, "a", "b")
        STORE.add_edge(registry, "b", "c")
        self.assertTrue(all(not e["cyclic"] for e in registry["edges"]))
        closing, created = STORE.add_edge(registry, "c", "a")
        self.assertTrue(created)
        self.assertTrue(closing["cyclic"])
        # Every edge on the cycle is flagged, not just the closing one.
        self.assertTrue(all(e["cyclic"] for e in registry["edges"]))
        again, created = STORE.add_edge(registry, "c", "a")
        self.assertFalse(created)
        self.assertIs(again, closing)
        self.assertTrue(STORE.remove_edge(registry, "c", "a"))
        self.assertTrue(all(not e["cyclic"] for e in registry["edges"]))
        self.assertFalse(STORE.remove_edge(registry, "c", "a"))

    def test_layout_is_view_state_not_registry(self):
        registry = STORE.load_registry()
        alpha = self.add(registry, "alpha")
        STORE.save_registry(registry)
        STORE.set_position(alpha["id"], 120, 45)
        self.assertEqual(STORE.load_layout(),
                         {alpha["id"]: {"x": 120.0, "y": 45.0}})
        raw = self.registry_file().read_text(encoding="utf-8")
        self.assertNotIn('"x"', raw)
        STORE.clear_layout()
        self.assertEqual(STORE.load_layout(), {})


class ScannerTests(HomeCase):
    def build_tree(self) -> Path:
        root = self.home / "tree"
        a = root / "a"
        b = root / "b"
        a.mkdir(parents=True)
        b.mkdir(parents=True)
        (a / "package.json").write_text(json.dumps({
            "name": "a",
            "dependencies": {"b": "file:../b"},
        }), encoding="utf-8")
        (a / ".gitmodules").write_text(
            '[submodule "b"]\n\tpath = ../b\n\turl = ../b\n',
            encoding="utf-8")
        (b / "package.json").write_text(
            json.dumps({"name": "b", "description": "The base library"}),
            encoding="utf-8")
        junk = root / "node_modules" / "junk"
        junk.mkdir(parents=True)
        (junk / "package.json").write_text(
            json.dumps({"name": "junk"}), encoding="utf-8")
        hidden = root / ".hidden" / "x"
        hidden.mkdir(parents=True)
        (hidden / "package.json").write_text(
            json.dumps({"name": "x"}), encoding="utf-8")
        return root

    def test_scoped_names_duplicate_checkouts_and_complete_path_segments(self):
        root = self.home / "tree"
        for folder, name in (("foo", "@a/pkg"), ("foobar", "@b/pkg"),
                             ("bar", "client"), ("copy", "client")):
            path = root / folder
            path.mkdir(parents=True)
            data = {"name": name}
            if folder == "bar":
                data["dependencies"] = {"pkg": "file:../foobar"}
            (path / "package.json").write_text(json.dumps(data))
        draft = SCAN.run_scan(root, {})
        self.assertEqual([e["to_name"] for e in draft["edges"]], ["@b/pkg"])
        STORE.save_draft(draft)
        self.assertEqual(STORE.apply_draft()["projects_added"], 4)
        names = {p["name"] for p in STORE.load_registry()["projects"]}
        self.assertEqual(names, {"@a/pkg", "@b/pkg", "client", "client (2)"})

    def test_scan_previews_collisions_and_updates_edge_labels_before_apply(self):
        root = self.build_tree()
        registry = STORE.load_registry()
        self.add(registry, "b")
        STORE.save_registry(registry)
        bind_context(MAIN, cwd=str(root))
        self.addCleanup(MAIN.teardown)
        MAIN.handle(["/project", "scan", str(root)])
        draft = STORE.load_draft()
        self.assertEqual(draft["edges"][0]["to_name"], "b (2)")
        self.assertEqual(len(STORE.load_registry()["projects"]), 1)
        project = STORE.draft_accept_project(str(root / "b"))
        self.assertEqual(project["name"], "b (2)")
        self.assertEqual(STORE.apply_draft()["edges_added"], 1)

    def test_scan_drafts_projects_and_evidence_edges(self):
        root = self.build_tree()
        draft = SCAN.run_scan(root, {})
        names = {p["name"] for p in draft["projects"]}
        self.assertEqual(names, {"a", "b"})
        self.assertEqual(len(draft["edges"]), 1)
        edge = draft["edges"][0]
        self.assertEqual(edge["from_name"], "a")
        self.assertEqual(edge["to_name"], "b")
        self.assertTrue(edge["evidence"])
        self.assertTrue(all(edge["evidence"]))
        # The scanner alone writes nothing at all.
        self.assertFalse((self.home / "project").exists())

    def test_scan_command_writes_only_the_draft(self):
        root = self.build_tree()
        ctx = bind_context(MAIN, cwd=str(root))
        MAIN.handle(["/project", "scan", str(root)])
        self.assertIn("Scanned", ctx.console.text)
        self.assertIn("candidate dependencies", ctx.console.text)
        draft = STORE.load_draft()
        self.assertIsNotNone(draft)
        self.assertEqual({p["name"] for p in draft["projects"]}, {"a", "b"})
        self.assertFalse(self.registry_file().exists())

    def test_scan_without_a_path_defaults_to_the_cwd(self):
        root = self.build_tree()
        ctx = bind_context(MAIN, cwd=str(root))
        with mock.patch.object(MAIN, "_cwd", return_value=str(root)):
            MAIN.handle(["/project", "scan"])
        draft = STORE.load_draft()
        self.assertIsNotNone(draft)
        self.assertEqual(draft["root"], os.path.realpath(str(root)))
        self.assertIn("Scanned", ctx.console.text)

    def test_scan_apply_registers_the_draft(self):
        root = self.build_tree()
        bind_context(MAIN, cwd=str(root))
        MAIN.handle(["/project", "scan", str(root)])
        MAIN.handle(["/project", "scan", "apply"])
        registry = STORE.load_registry()
        self.assertEqual({p["name"] for p in registry["projects"]},
                         {"a", "b"})
        self.assertEqual(len(registry["edges"]), 1)
        self.assertIsNone(STORE.load_draft())


class GraphStateTests(HomeCase):
    def test_state_carries_projects_edges_and_layout(self):
        registry = STORE.load_registry()
        alpha = self.add(registry, "alpha")
        self.add(registry, "beta")
        STORE.add_edge(registry, "alpha", "beta")
        STORE.save_registry(registry)
        STORE.set_position(alpha["id"], 10, 20)
        state = GRAPH.build_state()
        self.assertEqual({p["name"] for p in state["projects"]},
                         {"alpha", "beta"})
        self.assertEqual(len(state["edges"]), 1)
        self.assertEqual(state["layout"],
                         {alpha["id"]: {"x": 10.0, "y": 20.0}})
        self.assertIsNone(state["draft"])


class _FakeCtx:
    def __init__(self):
        self.commands = {}
        self.console = RecordingConsole()

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = (handler, kwargs)


class RegistrationTests(unittest.TestCase):
    def test_manifest_is_valid(self):
        manifest = extension_manager.read_manifest(EXTENSION)
        self.assertEqual(
            extension_manager.validate_manifest(manifest, "project"), [])
        self.assertEqual(manifest["name"], "project")
        self.assertNotIn("observe", manifest["capabilities"])

    def test_sources_are_english(self):
        for path in EXTENSION.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".json"} \
                    and "__pycache__" not in path.parts:
                self.assertNotRegex(path.read_text(encoding="utf-8"),
                                    "[\\u4e00-\\u9fff]", str(path))

    def test_setup_registers_the_project_command(self):
        ctx = _FakeCtx()
        MAIN.setup(ctx)
        self.addCleanup(MAIN.teardown)
        self.assertIn("project", ctx.commands)
        _handler, kwargs = ctx.commands["project"]
        subcommands = {name for name, _desc in kwargs["subcommands"]}
        self.assertTrue(
            {"list", "add", "show", "set", "remove", "link", "unlink",
             "scan", "graph", "help"} <= subcommands)
        rules = {sub: cap for sub, cap, _usage in kwargs["arg_rules"]}
        self.assertEqual(rules["scan"], 2)
        self.assertEqual(rules["add"], 3)
        self.assertEqual(rules["show"], 2)


if __name__ == "__main__":
    unittest.main()
