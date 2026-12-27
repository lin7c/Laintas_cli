"""Bundled official extension seeding and the `account` extension primitive."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import extension_manager
import extension_runtime
import paths
import trust_store


class AccountPrimitiveTests(unittest.TestCase):
    def _load(self, capabilities, callback):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name) / "acct"
        directory.mkdir()
        (directory / "extension.json").write_text(json.dumps({
            "schemaVersion": 2, "name": "acct", "version": "1.0.0", "entrypoint": "main.py",
            "capabilities": capabilities}))
        (directory / "main.py").write_text("CTX = None\ndef setup(ctx):\n    global CTX\n    CTX = ctx\n")
        runtime = extension_runtime.ExtensionRuntime()
        runtime.configure(account_callback=callback)
        trust_patcher = mock.patch.object(paths, "TRUST_FILE", Path(tmp.name) / "trust.json")
        trust_patcher.start()
        self.addCleanup(trust_patcher.stop)
        trust_store.trust_extension(
            "runtime", "acct", directory / "main.py",
            related_paths=extension_runtime.related_trust_paths(directory))
        patcher = mock.patch.object(extension_runtime, "_extension_roots", return_value=[Path(tmp.name)])
        patcher.start()
        self.addCleanup(patcher.stop)
        loaded, message = runtime.load("acct")
        self.assertTrue(loaded, message)
        return runtime.loaded_module("acct").CTX

    def test_without_the_capability_nothing_is_called(self):
        callback = mock.Mock()
        ctx = self._load(["fs.read"], callback)
        out = ctx.laintas.request("GET", "/api/chat/sample")
        self.assertFalse(out["ok"])
        self.assertIn("account", out["error"])
        callback.assert_not_called()

    def test_only_api_paths_and_a_post_says_what_it_does(self):
        callback = mock.Mock(return_value={"ok": True, "status": 200, "data": {}, "error": ""})
        ctx = self._load(["account"], callback)
        for path in ("https://evil.example/api/x", "/api/../admin", "/v1/models", "api/x"):
            self.assertFalse(ctx.laintas.request("GET", path)["ok"], path)
        self.assertFalse(ctx.laintas.request("DELETE", "/api/x")["ok"])
        self.assertIn("purpose", ctx.laintas.request("POST", "/api/x", {})["error"])
        callback.assert_not_called()
        self.assertTrue(ctx.laintas.request("POST", "/api/x", {"a": 1}, purpose="Do a thing")["ok"])
        callback.assert_called_once_with(owner="acct", method="POST", path="/api/x", body={"a": 1},
                                         purpose="Do a thing")


class BundledTests(unittest.TestCase):
    """Bundled extensions ship with the CLI and seed by default, yet remain removable extensions."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "extensions"
        patcher = mock.patch.object(extension_manager.paths, "global_extensions_dir", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)
        roots = mock.patch.object(extension_runtime, "_extension_roots", return_value=[self.home])
        roots.start()
        self.addCleanup(roots.stop)

    def load(self, name: str = "ssh"):
        runtime = extension_runtime.ExtensionRuntime()
        return runtime, runtime.load(name)

    def test_seeded_copy_loads_without_a_trust_prompt(self):
        self.assertEqual(extension_manager.seed_bundled(), ["project", "ai-acc", "ssh"])
        self.assertEqual(json.loads((self.home / "ssh" / "extension.json").read_text())["install"]["trustedBy"],
                         "bundled")
        _runtime, (loaded, message) = self.load("ssh")
        self.assertTrue(loaded, message)
        self.assertEqual(extension_manager.seed_bundled(), [])

    def test_an_edited_copy_is_not_trusted_as_bundled(self):
        extension_manager.seed_bundled()
        with open(self.home / "ssh" / "main.py", "a", encoding="utf-8") as f:
            f.write("\n# edited\n")
        _runtime, (loaded, message) = self.load("ssh")
        self.assertFalse(loaded)
        self.assertIn("not trusted", message)

    def test_removal_is_remembered_until_installed_again(self):
        extension_manager.seed_bundled()
        manager = extension_manager.ExtensionManager(runtime=None, console=mock.Mock())
        self.assertTrue(manager.uninstall("ssh"))
        self.assertEqual(extension_manager.seed_bundled(), [])
        self.assertFalse((self.home / "ssh").exists())
        extension_manager._set_bundled_declined("ssh", False)
        self.assertEqual(extension_manager.seed_bundled(), ["ssh"])

    def test_an_older_seeded_copy_is_refreshed_and_a_users_own_is_not(self):
        extension_manager.seed_bundled()
        manifest = self.home / "ssh" / "extension.json"
        old = json.loads(manifest.read_text())
        manifest.write_text(json.dumps({**old, "version": "0.0.1"}))
        self.assertEqual(extension_manager.seed_bundled(), ["ssh"])
        mine = {**old, "version": "0.0.1", "install": {"trustedBy": "ed25519"}}
        manifest.write_text(json.dumps(mine))
        self.assertEqual(extension_manager.seed_bundled(), [])
        self.assertEqual(json.loads(manifest.read_text())["version"], "0.0.1")


if __name__ == "__main__":
    unittest.main()
