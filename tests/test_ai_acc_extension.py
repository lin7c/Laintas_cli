"""AI-acc as an extension: the registration, the vendored engine, the runs.

AI-acc used to be a standalone tool that called laintas-cli from the
outside (`-e` subprocess, its own account selection). As an extension
the direction reverses: the engine is vendored in, and the default
backend is the host itself -- ctx.backend on the session's current
model. The properties tested here are the ones that reversal rests
on: the manifest is valid, the vendored engine matches the standalone
source when a checkout is available, the laintas-cli backend is
refused inside the CLI, and both remaining run paths (offline
docstring, host model) produce a real site.
"""
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import extension_manager
import extension_runtime
from tests.extension_packages import (RecordingConsole,
                                      extension_module, extension_package)

ROOT = Path(__file__).resolve().parents[1]
EXTENSION = ROOT / "extensions" / "ai-acc"

MAIN = extension_package("ai-acc")
ENGINE = extension_module("ai-acc", "engine")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=str(cwd), check=True,
                          capture_output=True, text=True).stdout


def make_repo(path: Path) -> str:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q")
    git(path, "config", "user.email", "test@example.invalid")
    git(path, "config", "user.name", "Test")
    git(path, "config", "core.hooksPath", "/dev/null")
    (path / "sample.py").write_text(
        '"""Sample module."""\n\n\n'
        "def add(a, b):\n"
        '    """Add two numbers."""\n'
        "    return a + b\n", encoding="utf-8")
    git(path, "add", "sample.py")
    git(path, "commit", "-q", "-m", "add sample")
    return os.path.realpath(str(path))


class ManifestTests(unittest.TestCase):
    def test_manifest_is_valid_and_matches_directory(self):
        manifest = json.loads((EXTENSION / "extension.json").read_text())
        self.assertEqual(extension_manager.validate_manifest(
            manifest, "ai-acc"), [])

    def test_extension_files_have_no_chinese_characters(self):
        for path in EXTENSION.rglob("*"):
            if path.is_file() and path.suffix in {".py", ".json", ".md"} \
                    and "__pycache__" not in path.parts:
                self.assertNotRegex(path.read_text(encoding="utf-8"),
                                    "[\\u4e00-\\u9fff]", str(path))

    def test_vendor_matches_independent_source_when_available(self):
        candidates = [ROOT.parent / "ai-acc" / "ai_acc.py",
                      Path.home() / "workspace" / "ai-acc" / "ai_acc.py"]
        source = next((c for c in candidates if c.is_file()), None)
        if source is None:
            self.skipTest("no standalone ai-acc checkout available")
        self.assertEqual(source.read_bytes(),
                         (EXTENSION / "engine.py").read_bytes())


class PackagingTests(unittest.TestCase):
    """Both newer official extensions ship every way an official
    extension can ship: in the CLI package (bundled, seeded by default)
    and in the official registry build (.lext)."""

    def test_bundled_and_official_and_shipped(self):
        import extension_runtime
        from scripts import build_official_extensions
        self.assertIn("ai-acc", extension_runtime.BUNDLED_EXTENSIONS)
        self.assertIn("project", extension_runtime.BUNDLED_EXTENSIONS)
        self.assertIn("ai-acc", build_official_extensions.OFFICIAL_NAMES)
        self.assertIn("project", build_official_extensions.OFFICIAL_NAMES)
        manifest = json.loads((ROOT / "package_manifest.json").read_text())
        self.assertIn("extensions/ai-acc", manifest["data_dirs"])
        self.assertIn("extensions/project", manifest["data_dirs"])


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="laintas-ai-acc-")
        self.addCleanup(self.tmp.cleanup)
        self.repo = make_repo(Path(self.tmp.name) / "repo")
        self.console = RecordingConsole()
        self.backend = extension_runtime.BackendGateway()
        ctx = extension_runtime.ExtensionContext(
            "ai-acc", self.console, self.backend, self.repo, mock.Mock())
        MAIN.setup(ctx)
        self.addCleanup(MAIN.teardown)

    def site(self) -> Path:
        return Path(self.repo) / "ai-acc-site"

    def annotations(self) -> list:
        return json.loads((self.site() / "annotations.json").read_text())

    def test_docstring_run_produces_a_site_offline(self):
        MAIN.handle(["acc", "run", self.repo, "--backend", "docstring"])
        self.assertTrue((self.site() / "index.html").is_file())
        entries = self.annotations()
        self.assertTrue(entries)
        self.assertTrue(all(e["backend"] == "docstring" for e in entries))
        self.assertIn("files=1", self.console.text)

    def test_host_run_uses_the_session_backend(self):
        reply = json.dumps({"title": "Adds numbers",
                            "annotation": "Returns the sum of its inputs.",
                            "key_point": ""})
        self.backend._callback = lambda message, system_prompt="", **kw: {
            "reply": reply}
        MAIN.handle(["acc", "run", self.repo])
        entries = self.annotations()
        self.assertTrue(entries)
        self.assertTrue(all(e["backend"] == "host" for e in entries))
        self.assertEqual(entries[0]["title"], "Adds numbers")

    def test_laintas_cli_backend_is_refused_inside_the_cli(self):
        MAIN.handle(["acc", "run", self.repo, "--backend", "laintas-cli"])
        self.assertIn("already in it", self.console.text)
        self.assertFalse(self.site().exists())

    def test_status_before_and_after_a_run(self):
        MAIN.handle(["acc", "status", self.repo])
        self.assertIn("No AI-acc run yet", self.console.text)
        MAIN.handle(["acc", "run", self.repo, "--backend", "docstring"])
        self.console.lines.clear()
        MAIN.handle(["acc", "status", self.repo])
        self.assertIn("blocks annotated", self.console.text)

    def test_dry_run_makes_no_annotations(self):
        MAIN.handle(["acc", "run", self.repo, "--dry-run"])
        self.assertIn("dry-run finished", self.console.text)
        self.assertFalse((self.site() / "annotations.json").exists())


if __name__ == "__main__":
    unittest.main()
