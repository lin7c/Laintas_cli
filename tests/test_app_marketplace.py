import hashlib
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import paths
paths.configure_account("")
import app_host
import app_marketplace


def _response(payload, raw=None):
    encoded = raw if raw is not None else json.dumps(payload).encode("utf-8")

    class Response:
        headers = {"Content-Length": str(len(encoded))}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, _size):
            yield encoded

    return Response()


class AppMarketplaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name) / "home"
        self.work = Path(self.tmp.name) / "work"
        self.home.mkdir()
        self.work.mkdir()
        os.environ["LAINTAS_HOME"] = str(self.home)
        import paths
        paths.configure_account = getattr(paths, "configure_account", lambda *_a, **_k: None)
        # app_host reads paths.LAINTAS_HOME at call time via _home().
        self._home_patch = mock.patch.object(app_host, "_home", return_value=self.home)
        self._home_patch.start()

    def tearDown(self):
        self._home_patch.stop()
        self.tmp.cleanup()

    def _package_dir(self, root, name="notes", version="1.0.0"):
        directory = Path(root) / name
        directory.mkdir(parents=True)
        (directory / "server.py").write_text("print('ok')\n", encoding="utf-8")
        (directory / "static").mkdir()
        (directory / "static" / "index.html").write_text("<html></html>", encoding="utf-8")
        manifest = {
            "schemaVersion": 1,
            "name": name,
            "version": version,
            "entrypoint": "server.py",
            "description": "A sample hosted application",
            "command": '"$LAINTAS_PYTHON" "$LAINTAS_APP_ROOT/server.py"',
            "app_url": "http://127.0.0.1:8787",
            "persistence": "workspace",
            "prompt": "Host the notes application.",
        }
        (directory / "app.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        return directory

    def test_available_lists_official_apps_and_skips_community_when_missing(self):
        official = {"apps": [{
            "id": "laintas/com", "name": "com",
            "version": "0.1.0",
            "description": "A web workspace over the existing CLI team",
            "url": "https://cli.laintas.com/applications/official/com-0.1.0.lapp",
            "sha256": "a" * 64,
        }]}
        with mock.patch("requests.get", side_effect=[
            _response(official),
            RuntimeError("no community registry"),
        ]) as request:
            entries = app_marketplace.AppMarketplace().list_available()
        self.assertEqual([entry["id"] for entry in entries], ["laintas/com"])
        self.assertEqual(entries[0]["source"], "official")
        self.assertEqual(request.call_count, 2)

    def test_available_source_filter_avoids_unneeded_registry(self):
        official = {"apps": [{
            "id": "laintas/com", "name": "com", "version": "0.1.0",
            "description": "Workspace",
        }]}
        with mock.patch("requests.get", return_value=_response(official)) as request:
            entries = app_marketplace.AppMarketplace().list_available(
                source="official", query="WORK")
        self.assertEqual([entry["id"] for entry in entries], ["laintas/com"])
        self.assertEqual(request.call_count, 1)
        self.assertTrue(request.call_args.args[0].endswith(
            "applications/official-registry.json")
            or "official-registry.json" in request.call_args.args[0])

    def test_registry_download_is_bounded(self):
        response = _response({"apps": []})
        response.headers = {"Content-Length": str(
            app_marketplace.MAX_REGISTRY_BYTES + 1)}
        with mock.patch("requests.get", return_value=response):
            with self.assertRaisesRegex(RuntimeError, "1 MB limit"):
                app_marketplace._fetch_registry_json("https://example.invalid")

    def test_publication_archive_is_reproducible_and_drops_install_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._package_dir(tmp)
            package = json.loads((root / "app.json").read_text())
            package["install"] = {"trustedBy": "should-not-ship"}
            (root / "app.json").write_text(json.dumps(package), encoding="utf-8")
            first, second = Path(tmp) / "first.lapp", Path(tmp) / "second.lapp"
            app_marketplace.create_publication_archive(root, first)
            app_marketplace.create_publication_archive(root, second)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            with zipfile.ZipFile(first) as archive:
                manifest = json.loads(archive.read("app.json"))
            self.assertNotIn("install", manifest)

    def test_safe_extract_rejects_path_traversal_and_oversize(self):
        with tempfile.TemporaryDirectory() as tmp:
            stream = Path(tmp) / "bad.lapp"
            with zipfile.ZipFile(stream, "w") as archive:
                archive.writestr("../escape.py", "x")
            with self.assertRaisesRegex(RuntimeError, "Unsafe archive path"):
                app_marketplace._safe_extract_zip(
                    stream.read_bytes(), Path(tmp) / "out")
            large = Path(tmp) / "large.lapp"
            with zipfile.ZipFile(large, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("app.json", b"x" * (app_marketplace.MAX_UNPACKED_BYTES + 1))
            with self.assertRaisesRegex(RuntimeError, "unpacked size"):
                app_marketplace._safe_extract_zip(
                    large.read_bytes(), Path(tmp) / "out2")

    def test_install_from_archive_writes_user_manifest_and_does_not_trust(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = self._package_dir(tmp)
            archive = Path(tmp) / "notes-1.0.0.lapp"
            app_marketplace.create_publication_archive(source, archive)
            result = app_marketplace.AppMarketplace().install(str(archive))
        self.assertTrue(result.ok, result.message)
        self.assertIn("/app trust notes", result.message)
        package = app_marketplace.package_root("notes")
        self.assertTrue((package / "server.py").is_file())
        self.assertTrue((package / "static" / "index.html").is_file())
        self.assertNotIn("bundled_apps", (package / "app.json").read_text())
        manifest_path = app_host.user_manifest_dir() / "notes.json"
        payload = json.loads(manifest_path.read_text())
        self.assertEqual(payload["name"], "notes")
        self.assertIn("$LAINTAS_APP_ROOT", payload["command"])
        self.assertNotIn("bundled_apps", payload["command"])
        self.assertNotIn("LAINTAS_CLI_ROOT", payload["command"])
        self.assertNotIn("schemaVersion", payload)
        self.assertNotIn("version", payload)
        self.assertNotIn("entrypoint", payload)
        self.assertNotIn("install", payload)
        manifest, reason = app_host.parse_manifest(payload, str(manifest_path), "user")
        self.assertIsNotNone(manifest, reason)
        self.assertFalse(app_host.is_trusted(manifest))
        app_host.trust(manifest)
        self.assertTrue(app_host.is_trusted(manifest))

    def test_install_refuses_to_replace_without_force(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = self._package_dir(tmp, version="1.0.0")
            result = app_marketplace.AppMarketplace().install(str(source))
            self.assertTrue(result.ok, result.message)
            again = app_marketplace.AppMarketplace().install(str(source))
            self.assertFalse(again.ok)
            self.assertIn("--force", again.message)

    def test_official_install_verifies_sha256_and_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = self._package_dir(tmp, name="com", version="0.1.0")
            archive = Path(tmp) / "com-0.1.0.lapp"
            app_marketplace.create_publication_archive(source, archive)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            registry = {"apps": [{
                "id": "laintas/com", "name": "com", "version": "0.1.0",
                "url": "https://cli.laintas.com/applications/official/com-0.1.0.lapp",
                "sha256": digest,
            }]}
            data = archive.read_bytes()

            def fake_get(url, *args, **kwargs):
                if url.endswith("official-registry.json"):
                    return _response(registry)
                return _response(None, raw=data)

            with mock.patch("requests.get", side_effect=fake_get):
                result = app_marketplace.AppMarketplace().install("laintas/com")
            self.assertTrue(result.ok, result.message)
            self.assertEqual(result.name, "com")
            self.assertFalse(app_host.is_trusted(app_host.parse_manifest(
                json.loads((app_host.user_manifest_dir() / "com.json").read_text()),
                str(app_host.user_manifest_dir() / "com.json"), "user")[0]))

            with mock.patch("requests.get", side_effect=fake_get):
                bad_registry = {"apps": [{
                    "id": "laintas/com", "name": "com", "version": "0.1.0",
                    "url": "https://cli.laintas.com/applications/official/com-0.1.0.lapp",
                    "sha256": "0" * 64,
                }]}
                def bad_get(url, *args, **kwargs):
                    if url.endswith("official-registry.json"):
                        return _response(bad_registry)
                    return _response(None, raw=data)
                with mock.patch("requests.get", side_effect=bad_get):
                    failed = app_marketplace.AppMarketplace().install(
                        "laintas/com", force=True)
                self.assertFalse(failed.ok)
                self.assertIn("SHA-256", failed.message)

    def test_remove_deletes_package_and_user_manifest_but_not_a_handwritten_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = self._package_dir(tmp)
            self.assertTrue(app_marketplace.AppMarketplace().install(str(source)).ok)
        ok, message = app_marketplace.AppMarketplace().uninstall("notes")
        self.assertTrue(ok, message)
        self.assertFalse(app_marketplace.package_root("notes").exists())
        self.assertFalse((app_host.user_manifest_dir() / "notes.json").exists())

        app_host._ensure_private_dir(app_host.user_manifest_dir())
        (app_host.user_manifest_dir() / "hand.json").write_text(
            json.dumps({"name": "hand", "description": "manual"}), encoding="utf-8")
        ok, message = app_marketplace.AppMarketplace().uninstall("hand")
        self.assertFalse(ok)
        self.assertIn("user manifest", message)
        self.assertTrue((app_host.user_manifest_dir() / "hand.json").exists())

    def test_community_identifier_is_refused_until_a_registry_exists(self):
        result = app_marketplace.AppMarketplace().install("@alice/notes")
        self.assertFalse(result.ok)
        self.assertIn("not published yet", result.message)

    def test_staged_official_package_does_not_depend_on_cli_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            bundled = Path(tmp) / "bundled_apps"
            files = bundled / "demo"
            files.mkdir(parents=True)
            (files / "server.py").write_text("print('demo')\n", encoding="utf-8")
            (bundled / "demo.json").write_text(json.dumps({
                "name": "demo",
                "description": "Bundled demo",
                "command": '"$LAINTAS_PYTHON" "$LAINTAS_CLI_ROOT/bundled_apps/demo/server.py"',
                "prompt": "Host demo.",
            }), encoding="utf-8")
            (files / "app.json").write_text(json.dumps({
                "schemaVersion": 1,
                "name": "demo",
                "version": "0.1.0",
                "entrypoint": "server.py",
                "description": "Bundled demo",
                "command": '"$LAINTAS_PYTHON" "$LAINTAS_APP_ROOT/server.py"',
                "prompt": "Host demo.",
            }), encoding="utf-8")
            staging = app_marketplace.stage_official_app("demo", bundled)
            try:
                package = json.loads((staging / "app.json").read_text())
                self.assertIn("$LAINTAS_APP_ROOT", package["command"])
                self.assertNotIn("LAINTAS_CLI_ROOT", package["command"])
                self.assertNotIn("bundled_apps", package["command"])
                archive = Path(tmp) / "demo.lapp"
                app_marketplace.create_publication_archive(staging, archive)
                result = app_marketplace.AppMarketplace().install(str(archive))
                self.assertTrue(result.ok, result.message)
                installed = json.loads(
                    (app_host.user_manifest_dir() / "demo.json").read_text())
                self.assertIn("$LAINTAS_APP_ROOT", installed["command"])
            finally:
                shutil_rm = staging.parent
                import shutil
                shutil.rmtree(shutil_rm, ignore_errors=True)

    def test_spawn_sets_app_root_for_an_installed_package(self):
        package = app_marketplace.package_root("notes")
        package.mkdir(parents=True)
        (package / "marker.txt").write_text("ok", encoding="utf-8")
        log = self.home / "app.log"
        proc = app_host.spawn_app_process(
            'printf "%s" "$LAINTAS_APP_ROOT"', cwd=str(self.work),
            env_extra={"LAINTAS_APP_NAME": "notes"}, log_path=log)
        proc.wait(timeout=3)
        self.assertEqual(log.read_text(), str(package.resolve()))


if __name__ == "__main__":
    unittest.main()
