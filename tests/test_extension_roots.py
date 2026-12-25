"""Machine-wide extensions and extension-declared tool namespaces.

Machine-wide extensions are installed once per account/machine rather than per
project, and their tools reach the model under a clean declared namespace.
"""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import extension_runtime
import paths
import trust_store
from tools import Tool, get_registry

_MAIN = """
from tools import Tool


def setup(ctx):
    ctx.register_command("/{cmd}", lambda parts, raw="": {reply!r})
    ctx.register_tool(Tool(name={tool!r}, description="ping",
                           schema={{"type": "object", "properties": {{}}}},
                           invoke=lambda args, ctx=None: {{"ok": True}}))
"""


def _write_extension(root: Path, name: str, *, reply: str = "local",
                     tool_prefix=None, tool: str = "ping",
                     cmd: str = "probe", trust: bool = True) -> Path:
    directory = root / name
    directory.mkdir(parents=True, exist_ok=True)
    manifest = {"schemaVersion": 1, "name": name, "version": "1.0.0"}
    if tool_prefix is not None:
        manifest["toolPrefix"] = tool_prefix
    (directory / "extension.json").write_text(json.dumps(manifest), encoding="utf-8")
    (directory / "main.py").write_text(
        _MAIN.format(reply=reply, tool=tool, cmd=cmd), encoding="utf-8")
    if trust:
        trust_store.trust_extension(
            "runtime", name, directory / "main.py",
            related_paths=extension_runtime.related_trust_paths(directory))
    return directory


class ExtensionRootTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.project = self.root / "project"
        self.machine = self.root / "machine"
        self.project.mkdir()
        self.machine.mkdir()
        patch_project = mock.patch.object(
            paths, "extensions_dir", lambda: self.project)
        patch_machine = mock.patch.object(
            paths, "global_extensions_dir", lambda: self.machine)
        patch_trust = mock.patch.object(
            paths, "TRUST_FILE", self.root / "trust.json")
        patch_project.start()
        patch_machine.start()
        patch_trust.start()
        self.addCleanup(patch_project.stop)
        self.addCleanup(patch_machine.stop)
        self.addCleanup(patch_trust.stop)
        self.runtime = extension_runtime.ExtensionRuntime()
        self.runtime.configure(reserved_commands=["/help"])
        self.addCleanup(lambda: self.runtime.unload("thing"))

    def test_a_machine_wide_extension_loads(self):
        _write_extension(self.machine, "thing", reply="machine")
        ok, message = self.runtime.load("thing")
        self.assertTrue(ok, message)
        _, result = self.runtime.invoke_command("/probe", ["/probe"], "/probe")
        self.assertEqual(result, "machine")

    def test_a_project_extension_shadows_the_machine_one(self):
        _write_extension(self.machine, "thing", reply="machine")
        _write_extension(self.project, "thing", reply="project")
        self.assertTrue(self.runtime.load("thing")[0])
        _, result = self.runtime.invoke_command("/probe", ["/probe"], "/probe")
        self.assertEqual(result, "project")

    def test_tool_prefix_from_the_manifest_is_used(self):
        _write_extension(self.machine, "thing", tool_prefix="org.")
        self.assertTrue(self.runtime.load("thing")[0])
        names = [tool.name for tool in get_registry().list()
                 if tool.source == "extension:thing"]
        self.assertEqual(names, ["org.ping"])

    def test_without_a_prefix_tools_stay_namespaced_by_owner(self):
        _write_extension(self.machine, "thing")
        self.assertTrue(self.runtime.load("thing")[0])
        names = [tool.name for tool in get_registry().list()
                 if tool.source == "extension:thing"]
        self.assertEqual(names, ["extension.thing.ping"])

    def test_a_malformed_tool_prefix_is_refused(self):
        _write_extension(self.machine, "thing", tool_prefix="Org")
        ok, message = self.runtime.load("thing")
        self.assertFalse(ok)
        self.assertIn("toolPrefix", message)

    def test_a_prefix_cannot_be_used_to_shadow_a_builtin(self):
        # A namespace an extension picks itself would otherwise be a way to
        # replace `fs.read` with its own implementation. The registry refuses to
        # overwrite a builtin, and that refusal must fail the whole load rather
        # than leave the extension half-registered.
        import tools as tools_mod
        tools_mod.register_builtin_tools()
        self.assertIsNotNone(get_registry().get("fs.read"))

        _write_extension(self.machine, "thing", tool_prefix="fs.", tool="read")
        ok, message = self.runtime.load("thing")
        self.assertFalse(ok, message)
        self.assertEqual(get_registry().get("fs.read").source, "builtin")


class LoadInstalledTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.project = self.root / "project"
        self.machine = self.root / "machine"
        self.project.mkdir()
        self.machine.mkdir()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.root, ignore_errors=True))
        patches = [
            mock.patch.object(paths, "extensions_dir", lambda: self.project),
            mock.patch.object(paths, "global_extensions_dir", lambda: self.machine),
            mock.patch.object(paths, "TRUST_FILE", self.root / "trust.json"),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        self.runtime = extension_runtime.ExtensionRuntime()
        self.runtime.configure(reserved_commands=["/help"])
        # The tool registry is process-global: unload everything this test
        # loaded or the next test's same-named extension collides on register.
        self.addCleanup(lambda: [
            self.runtime.unload(item["name"]) for item in self.runtime.list()])

    def _loaded_names(self):
        return sorted(item["name"] for item in self.runtime.list())

    def test_installs_in_both_roots_load(self):
        # Distinct command names: two extensions claiming the same command
        # would collide in register_command, which is a different rule.
        _write_extension(self.machine, "mthing", cmd="mprobe")
        _write_extension(self.project, "pthing", cmd="pprobe")
        results = self.runtime.load_installed()
        self.assertEqual(sorted((name, ok) for name, ok, _ in results),
                         [("mthing", True), ("pthing", True)])
        self.assertEqual(self._loaded_names(), ["mthing", "pthing"])

    def test_a_loaded_name_is_not_loaded_twice(self):
        _write_extension(self.machine, "thing")
        self.assertTrue(self.runtime.load("thing")[0])
        results = self.runtime.load_installed()
        self.assertEqual(results, [])
        self.assertEqual(self._loaded_names(), ["thing"])

    def test_the_project_copy_wins_when_both_roots_have_the_name(self):
        _write_extension(self.machine, "thing", reply="machine")
        _write_extension(self.project, "thing", reply="project")
        results = self.runtime.load_installed()
        self.assertEqual([(name, ok) for name, ok, _ in results], [("thing", True)])
        self.assertIn("thing", self._loaded_names())
        _, result = self.runtime.invoke_command("/probe", ["/probe"], "/probe")
        self.assertEqual(result, "project")

    def test_a_broken_extension_is_reported_without_stopping_the_rest(self):
        directory = _write_extension(self.machine, "broken", reply="x", trust=False)
        (directory / "main.py").write_text("no setup here\n", encoding="utf-8")
        trust_store.trust_extension(
            "runtime", "broken", directory / "main.py",
            related_paths=extension_runtime.related_trust_paths(directory))
        _write_extension(self.machine, "healthy", reply="y")
        results = dict((name, ok) for name, ok, _ in self.runtime.load_installed())
        self.assertFalse(results["broken"])
        self.assertTrue(results["healthy"])
        self.assertEqual(self._loaded_names(), ["healthy"])

    def test_lab_owned_installs_are_left_to_the_profile(self):
        directory = _write_extension(self.machine, "labthing", trust=False)
        manifest = json.loads(
            (directory / "extension.json").read_text(encoding="utf-8"))
        manifest["install"] = {"trustedBy": "evolution-lab"}
        (directory / "extension.json").write_text(
            json.dumps(manifest), encoding="utf-8")
        self.assertEqual(self.runtime.load_installed(), [])
        self.assertEqual(self._loaded_names(), [])

    def test_an_install_block_without_trust_fails_closed_with_a_hint(self):
        directory = _write_extension(self.machine, "sealed", trust=False)
        manifest = json.loads(
            (directory / "extension.json").read_text(encoding="utf-8"))
        manifest["install"] = {"trustedBy": "user-confirm"}
        (directory / "extension.json").write_text(
            json.dumps(manifest), encoding="utf-8")
        results = self.runtime.load_installed()
        self.assertEqual([name for name, _, _ in results], ["sealed"])
        self.assertFalse(results[0][1])
        self.assertIn("/extensions trust sealed", results[0][2])

    def test_untrusted_extension_without_install_or_with_forged_provenance_fails_closed(self):
        # 1. No install block (legacy shape) must still require trust_store approval
        _write_extension(self.project, "noinstall", trust=False)
        ok, msg = self.runtime.load("noinstall")
        self.assertFalse(ok)
        self.assertIn("not trusted", msg)

        # 2. Forged "ed25519" string inside untrusted manifest must not bypass trust_store
        d_ed = _write_extension(self.project, "forgeded", trust=False)
        m_ed = json.loads((d_ed / "extension.json").read_text(encoding="utf-8"))
        m_ed["install"] = {"trustedBy": "ed25519"}
        (d_ed / "extension.json").write_text(json.dumps(m_ed), encoding="utf-8")
        ok, msg = self.runtime.load("forgeded")
        self.assertFalse(ok)
        self.assertIn("not trusted", msg)

        # 3. Forged "evolution-lab" string inside untrusted manifest must not bypass trust_store
        d_lab = _write_extension(self.project, "forgedlab", trust=False)
        m_lab = json.loads((d_lab / "extension.json").read_text(encoding="utf-8"))
        m_lab["install"] = {"trustedBy": "evolution-lab"}
        (d_lab / "extension.json").write_text(json.dumps(m_lab), encoding="utf-8")
        ok, msg = self.runtime.load("forgedlab")
        self.assertFalse(ok)
        self.assertIn("not trusted", msg)

        # 4. Symlinked helper inside extension directory must fail closed
        d_sym = _write_extension(self.project, "symext", trust=False)
        (d_sym / "helper.py").symlink_to(self.root / "outside.py")
        ok, msg = self.runtime.load("symext")
        self.assertFalse(ok)
        self.assertIn("symbolic link", msg)


if __name__ == "__main__":
    unittest.main()
