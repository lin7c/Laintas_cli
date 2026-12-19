"""Regression tests for the /debug record and its three readers.

Each case pins a defect found in the 2026-12-19 /debug audit: diagnostic
events written to a buffer /debug never read, a browser silently capped at
50 entries, tool calls recorded without arguments and never displayed,
error/exit information reduced to a bare boolean, /debug clear ignoring
extra words, and get_debug_logs handing out the live list.
"""
import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rich.console import Console

import agent_loop
import laintas_cli
import resource_ui
from agent_loop import DebugEntry


class _Capture:
    def __enter__(self):
        self.buffer = io.StringIO()
        self._old = laintas_cli.console
        laintas_cli.console = Console(file=self.buffer, force_terminal=False, width=200)
        return self

    def __exit__(self, *exc):
        laintas_cli.console = self._old

    @property
    def text(self):
        return self.buffer.getvalue()


def _entry(**kw):
    base = dict(timestamp="2026-12-19 10:00:00", loop=3, user_input="do it",
                current_path="/project", reply="done")
    base.update(kw)
    return DebugEntry(**base)


class DebugEntryShapeTests(unittest.TestCase):
    def test_new_fields_default_empty_and_tool_log_not_shared(self):
        a, b = _entry(), _entry()
        self.assertEqual(a.loop_exit_reason, "")
        self.assertEqual(a.error_detail, "")
        self.assertEqual(a.agent_id, "")
        a.tool_calls_log.append({"name": "fs.read"})
        self.assertEqual(b.tool_calls_log, [])

    def test_get_debug_logs_returns_snapshot_copy(self):
        agent_loop.clear_debug_logs()
        try:
            agent_loop.add_debug_log(_entry())
            snapshot = agent_loop.get_debug_logs()
            snapshot.clear()
            self.assertEqual(len(agent_loop.get_debug_logs()), 1)
        finally:
            agent_loop.clear_debug_logs()


class DebugCommandTests(unittest.TestCase):
    def test_export_filters_nested_secrets_and_clear_removes_diagnostics(self):
        agent_loop.clear_debug_logs()
        self.addCleanup(agent_loop.clear_debug_logs)
        agent_loop._diag("previous event", credentials=[{"access_token": "test-alpha"}],
                         metadata={"public": "visible", "password": "test-bravo"})
        agent_loop.add_debug_log(_entry(
            tool_calls_log=[{"arguments": '{"api_key": "test-charlie"}',
                             "result": "{'token': 'test-delta'}"}],
            response_raw={"headers": {"Authorization": "Basic test-echo"}}))
        with tempfile.TemporaryDirectory() as td, _Capture():
            target = Path(td) / "debug.txt"
            args = ["/debug", "1", str(target)]
            laintas_cli._cmd_debug(args)
            filtered = target.read_text()
            self.assertIn("visible", filtered)
            self.assertIn("[REDACTED]", filtered)
            laintas_cli._cmd_debug(args + ["--raw"])
            raw = target.read_text()
            for key in ("alpha", "bravo", "charlie", "delta", "echo"):
                self.assertNotIn("test-" + key, filtered)
                self.assertIn("test-" + key, raw)
            laintas_cli._cmd_debug(["/debug", "clear"])
            self.assertEqual(agent_loop.get_diag_logs(), [])
            agent_loop.add_debug_log(_entry(reply="fresh"))
            laintas_cli._cmd_debug(args + ["--raw"])
            self.assertIn("fresh", target.read_text())
            self.assertNotIn("previous event", target.read_text())

    def test_clear_rejects_extra_arguments(self):
        with _Capture() as out, \
                mock.patch.object(laintas_cli, "clear_debug_logs") as clear:
            laintas_cli._cmd_debug(["/debug", "clear", "junk"])
        clear.assert_not_called()
        self.assertIn("takes no further arguments", out.text)

    def test_clear_without_extra_arguments_clears(self):
        with _Capture(), \
                mock.patch.object(laintas_cli, "clear_debug_logs") as clear:
            laintas_cli._cmd_debug(["/debug", "clear"])
        clear.assert_called_once_with()

    def test_export_carries_header_tool_log_error_and_diagnostics(self):
        entry = _entry(
            error=True, error_detail="provider exploded",
            billing={"costCents": 150, "balanceCents": 900},
            exec_command="ls", exec_stdout="x" * 3000, exec_returncode=0,
            tool_calls_log=[{"name": "fs.read", "ok": True, "returncode": 0,
                             "via": "registry", "arguments": '{"path": "a.py"}',
                             "result": "file body"}],
        )
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "out.txt"
            with _Capture(), \
                    mock.patch.object(laintas_cli, "get_debug_logs",
                                      return_value=[entry]), \
                    mock.patch.object(laintas_cli, "get_diag_logs",
                                      return_value=[{"ts": "10:00:01.000",
                                                     "msg": "sample_diag",
                                                     "ctx": {"k": "v"}}]):
                laintas_cli._cmd_debug(["/debug", "1", str(target)])
            text = target.read_text(encoding="utf-8")
        self.assertIn("debug export", text)
        self.assertIn("Total billed: $1.50", text)
        self.assertIn("[Tool Log]", text)
        self.assertIn("fs.read", text)
        self.assertIn("provider exploded", text)
        self.assertIn("[Diagnostics]", text)
        self.assertIn("sample_diag", text)
        self.assertIn("…[truncated]", text)
        self.assertLess(len(text), 6000)


class DebugBrowserTests(unittest.TestCase):
    def _capture_browser(self):
        patcher = mock.patch.object(laintas_cli.resource_ui, "ResourceBrowser")
        browser_cls = patcher.start()
        self.addCleanup(patcher.stop)
        browser_cls.return_value.run.return_value = resource_ui.UIOutcome("cancel")
        return browser_cls

    def test_browser_not_capped_at_50_and_diag_entries_visible(self):
        browser_cls = self._capture_browser()
        entries = [_entry(loop=i) for i in range(60)]
        with mock.patch.object(laintas_cli, "get_debug_logs",
                               return_value=entries), \
                mock.patch.object(laintas_cli, "get_diag_logs",
                                  return_value=[{"ts": "10:00:01.000",
                                                 "msg": "sample_diag",
                                                 "ctx": {}}]):
            laintas_cli.show_debug_browser_interactive()
            kwargs = browser_cls.call_args.kwargs
            rows = kwargs["load_items"]()
        self.assertEqual(len(rows), 61)
        self.assertEqual(rows[-1].badge, "DIAG")
        self.assertIn("sample_diag", rows[-1].title)

    def test_browser_detail_shows_tool_log_and_prompt_state(self):
        browser_cls = self._capture_browser()
        entry = _entry(
            agent_id="agent-1", session_id="sess-123456", model="m-x",
            loop_exit_reason="completed",
            request_body={"message": "hi", "promptPreview": "pp",
                          "promptDigest": "abc", "promptChurn": 2,
                          "promptChurnCauses": ["skill"], "history": []},
            tool_calls_log=[{"name": "fs.read", "ok": True, "returncode": 0,
                             "via": "registry", "arguments": '{"path": "a.py"}',
                             "result": "file body"}],
        )
        with mock.patch.object(laintas_cli, "get_debug_logs",
                               return_value=[entry]), \
                mock.patch.object(laintas_cli, "get_diag_logs", return_value=[]):
            laintas_cli.show_debug_browser_interactive()
            kwargs = browser_cls.call_args.kwargs
            detail = kwargs["load_detail"](kwargs["load_items"]()[0])
        rendered = "\n".join(line.text for line in detail.lines)
        for expected in ("agent-1", "completed", "abc", "TOOL LOG",
                         "fs.read", '{"path": "a.py"}', "file body"):
            self.assertIn(expected, rendered)


if __name__ == "__main__":
    unittest.main()
