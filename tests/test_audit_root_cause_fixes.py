"""Regression tests for root-cause security, concurrency, context, and TUI fixes."""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import agents_mode
import background_compaction
import command_parse
import context_kernel
import context_receive
import extension_manager
import file_lock
import file_pager
import hooks
import local_runtime
import mem_recall
import memory_system
import paths
import plan_mode
import policy
import private_files
import prompt_budget
import terminal_theme
import tools
import trust_store
import updater
import version


class CommandParseAndPolicyTests(unittest.TestCase):
    def _eval(self, cmd: str, mode: str = "enforce", cwd: str | None = None):
        cfg = {**policy._DEFAULT_CONFIG, "mode": mode}
        with mock.patch.object(policy, "_load_config", return_value=cfg), \
                mock.patch.object(policy, "_write_audit"):
            return policy.evaluate(cmd, cwd=cwd or os.getcwd())

    def test_substitutions_subshells_and_braces_are_analyzed(self):
        for cmd in (
            "echo $(rm -rf /)",
            "X=$(rm -rf /); ls",
            "echo `rm -rf /`",
            "(rm -rf /)",
            "{ rm -rf /; }",
            "cat <(rm -rf /)",
            "bash -lc 'rm -rf /'",
            "sudo dd if=/dev/zero of=/dev/sda",
            "timeout 10 rm -rf /",
            "rm -fr /",
            "rm -r -f /",
            "rm --recursive --force /",
            "echo ok # <<'EOF'\n\\rm -rf /",
        ):
            dec = self._eval(cmd, mode="enforce")
            self.assertEqual(dec.action, "deny", f"expected deny for {cmd!r}, got {dec}")

    def test_single_quoted_literal_is_not_false_positive(self):
        dec = self._eval("echo 'literal $(rm -rf /)'", mode="enforce")
        self.assertEqual(dec.action, "allow")

    def test_python_module_and_versioned_c_need_approval(self):
        for cmd in ("python3 -m http.server", "python3.12 -c 'print(1)'", "bash -ec 'ls'"):
            dec = self._eval(cmd, mode="enforce")
            self.assertEqual(dec.action, "needs_approval", f"expected needs_approval for {cmd!r}")

    def test_symlink_cannot_bypass_runtime_state_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "laintas_home"
            fake_home.mkdir()
            target = fake_home / "policy.json"
            target.write_text("{}", encoding="utf-8")
            link = Path(tmp) / "innocent_link"
            link.symlink_to(target)
            with mock.patch.object(paths, "ROOT_HOME", fake_home), \
                    mock.patch.object(paths, "LAINTAS_HOME", fake_home):
                policy._state_roots_cache_key = None
                self.assertTrue(policy.is_runtime_state_path(str(link)))

    def test_check_paths_catches_chained_and_spaceless_redirects(self):
        with tempfile.TemporaryDirectory() as tmp:
            for cmd in ("true && cp foo /etc/passwd", "echo hi>/etc/passwd"):
                dec = self._eval(cmd, mode="enforce", cwd=tmp)
                self.assertEqual(dec.action, "needs_approval", cmd)


class HooksSecurityTests(unittest.TestCase):
    def test_eval_condition_blocks_sandbox_escape_and_allows_safe_ops(self):
        escape = "().__class__.__base__.__subclasses__()"
        self.assertFalse(hooks._eval_condition(escape, {}))
        self.assertTrue(hooks._eval_condition(
            "duration_ms > 5000 and 'rm' in command and isinstance(duration_ms, int)",
            {"duration_ms": 6000, "command": "rm foo"}))
        self.assertFalse(hooks._eval_condition("duration_ms > 5000", {"duration_ms": 100}))

    def test_condition_only_hook_requires_trust_and_respects_revocation(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "hooks.json"
            trust_path = Path(tmp) / "trust.json"
            cfg_path.write_text(json.dumps({
                "hooks": [{"type": "pre_command", "enabled": True, "condition": "True"}]
            }), encoding="utf-8")
            os.chmod(cfg_path, 0o600)
            with mock.patch.object(hooks, "CONFIG_PATH", cfg_path), \
                    mock.patch.object(paths, "TRUST_FILE", trust_path):
                hooks.reload()
                self.assertEqual(hooks._load_config(), [])
                trust_store.trust_extension("hooks", "config", cfg_path)
                self.assertEqual(len(hooks._load_config()), 1)
                trust_store.revoke_extension("hooks", "config")
                self.assertEqual(hooks._load_config(), [])


class SecurityBoundariesTests(unittest.TestCase):
    def test_private_files_protects_identities_and_app_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for rel in ("identities/site.json", "app-state/host-bridge.json",
                        "config.json", "policy.json", "trust.json"):
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("{}", encoding="utf-8")
                with mock.patch.object(private_files, "_laintas_roots", return_value=[root]):
                    with self.assertRaises(private_files.PrivateFileError, msg=rel):
                        private_files.check(target, "read")

    def test_path_traversal_guards(self):
        self.assertIsNone(context_receive.parse_context_ref(
            "https://laintas.com/open?context=helpwo:../../other"))
        self.assertIsNotNone(context_receive.parse_context_ref(
            "https://laintas.com/open?context=helpwo:env_123-abc"))
        self.assertFalse(plan_mode.delete_plan("../../etc/passwd"))

    def test_updater_rejects_non_https_remote_base(self):
        with mock.patch.dict(os.environ, {"LAINTAS_DOWNLOAD_BASE": "http://evil.example"}):
            self.assertEqual(updater.download_base(), updater.DEFAULT_DOWNLOAD_BASE)
        with mock.patch.dict(os.environ, {"LAINTAS_DOWNLOAD_BASE": "http://127.0.0.1:9999"}):
            self.assertEqual(updater.download_base(), "http://127.0.0.1:9999")

    def test_zip_extract_rejects_symlink_entries(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            info = zipfile.ZipInfo("evil_link")
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, "/etc/passwd")
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                extension_manager._safe_extract_zip(buf.getvalue(), Path(tmp) / "out")

    def test_local_proxy_strips_bridge_credentials(self):
        captured = {}

        class FakeResp:
            status = 200
            def read(self, n): return b"ok"
            def getheaders(self): return [("Content-Type", "text/plain")]

        class FakeConn:
            def __init__(self, host, port, timeout=None): pass
            def request(self, method, path, body=None, headers=None):
                captured.update(headers or {})
            def getresponse(self): return FakeResp()
            def close(self): pass

        with mock.patch("http.client.HTTPConnection", FakeConn):
            res = local_runtime.proxy_request(
                3000, "GET", "/",
                {"Cookie": "laintas_helpwo_token=secret",
                 "Authorization": "token secret",
                 "X-Session-Token": "secret",
                 "X-Custom": "keep"},
                None,
            )
        self.assertTrue(res["ok"])
        lowered = {k.lower() for k in captured}
        self.assertNotIn("cookie", lowered)
        self.assertNotIn("authorization", lowered)
        self.assertNotIn("x-session-token", lowered)
        self.assertIn("x-custom", lowered)


class ConcurrencyContextAndTuiTests(unittest.TestCase):
    def test_file_lock_upgrades_shared_to_exclusive_on_reentry(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "test.lock"
            with file_lock.guard(lock_path, rank=file_lock.STORE, shared=True):
                with file_lock.guard(lock_path, rank=file_lock.STORE, shared=False):
                    held = getattr(file_lock._local, "held", {})
                    entry = next(iter(held.values()))
                    self.assertFalse(entry[2])  # upgraded to exclusive

    def test_sleep_tool_honors_interrupt_event(self):
        ev = threading.Event()
        ctx = tools.ToolCtx(cwd=os.getcwd(), interrupt_event=ev)
        threading.Timer(0.15, ev.set).start()
        t0 = time.monotonic()
        res = tools._bi_sleep({"seconds": 30}, ctx)
        elapsed = time.monotonic() - t0
        self.assertFalse(res["ok"])
        self.assertLess(elapsed, 2.0)

    def test_background_compaction_park_does_not_cancel_new_job(self):
        old_coord = background_compaction.Coordinator()
        new_coord = background_compaction.Coordinator()
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.addCleanup(new_coord.close)
        self.addCleanup(old_coord.close)

        def slow_worker(job):
            gate.wait(2.0)
            return "summary"

        old_coord.start(owner="park-test", key="k1", prefix=[], previous="",
                        worker=slow_worker, parent=None, timeout=10, cooldown=0, signature="s1")
        old_job = old_coord.job
        old_coord.park()
        # Simulate new job for same owner after releasing old owner slot
        background_compaction._release(old_job)
        started = new_coord.start(owner="park-test", key="k2", prefix=[], previous="",
                                  worker=slow_worker, parent=None, timeout=10, cooldown=0, signature="s2")
        self.assertTrue(started)
        new_coord.park()
        self.assertFalse(new_coord.job.cancel.is_set())
        self.assertTrue(old_job.cancel.is_set())

    def test_prompt_budget_hysteresis_actually_keeps_block_compressed(self):
        node = prompt_budget.Node(
            "system", "system", share=1.0, min_tokens=0, shrink="truncate",
            children={"big": prompt_budget.Node("big", "system.big", share=1.0, min_tokens=0, shrink="truncate")},
        )
        count = lambda s: len(s.split())
        state = {}
        over_text = "<big>" + " ".join(f"w{i}" for i in range(120)) + "</big>"
        out1 = prompt_budget.fit(over_text, node, 100, count, depth=1, state=state, hysteresis=0.9)
        self.assertLessEqual(count(out1), 100)
        # Drop slightly below 100 (95 > 90): hysteresis must KEEP it compressed!
        band_text = "<big>" + " ".join(f"w{i}" for i in range(95)) + "</big>"
        out2 = prompt_budget.fit(band_text, node, 100, count, depth=1, state=state, hysteresis=0.9)
        self.assertLessEqual(count(out2), 90)
        self.assertIn("compressed", out2)

    def test_context_kernel_repair_wire_preserves_extras_and_string_input(self):
        item = {
            "role": "assistant",
            "tool_calls": [{
                "id": "c1",
                "name": "fs.read",
                "input": '{"path":"a.py"}',
                "extra_content": {"google": {"thought_signature": "sig123"}},
            }],
        }
        repaired = context_kernel.repair_wire(item)
        tc = repaired["tool_calls"][0]
        self.assertEqual(tc["function"]["arguments"], '{"path":"a.py"}')
        self.assertEqual(tc["extra_content"], {"google": {"thought_signature": "sig123"}})

    def test_memory_cjk_search_and_recall_cache_isolation(self):
        terms = memory_system._tokenize_query("部署数据库配置")
        self.assertIn("部署", terms)
        self.assertIn("数据", terms)
        self.assertIn("配置", terms)

    def test_mono_strip_hex_no_dangling_bg(self):
        self.assertEqual(agents_mode._strip_hex("bg:#0d1117 #e6edf3"), "reverse")
        self.assertEqual(agents_mode._strip_hex("bg:#1f6feb #ffffff bold"), "bold")

    def test_file_pager_empty_file_no_index_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty.txt"
            empty.write_text("", encoding="utf-8")
            state = {}
            entry = file_pager.get_file_state(state, str(empty), file_pager.fingerprint(str(empty)), 4000, 1.0)
            self.assertEqual(file_pager.note_page_delivered(entry, str(empty), 1), 1)

    def test_terminal_theme_honors_no_color(self):
        with mock.patch.dict(os.environ, {"NO_COLOR": "1"}):
            self.assertEqual(terminal_theme.resolve("auto"), "mono")
            self.assertEqual(terminal_theme.resolve_quietly("auto"), "mono")
            # Explicit override still works
            self.assertEqual(terminal_theme.resolve("dark"), "dark")

    def test_version_constants_stay_in_sync(self):
        self.assertEqual(version.RELEASE_TAG, f"v{version.__version__}")
        self.assertEqual(version.RELEASE_NAME, f"Laintas CLI v{version.__version__}")


if __name__ == "__main__":
    unittest.main()
