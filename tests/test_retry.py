"""Tests for /retry: revert the last turn and re-run it.

Covers the three brief modes (correction / no correction / --drop), the
argument grammar, the git revert helper (checkpoint restore plus the
retry trash for files the turn provably created), the turn-record
bookkeeping the REPL relies on, and the agent-loop snapshot fix that a
read-only first tool batch must not consume the turn's one checkpoint.
"""
import io
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from rich.console import Console
from rich.markdown import Markdown

import agent_loop
import laintas_cli
import paths
from retry_files import TurnFiles
import snapshot
import tools


@contextmanager
def _chdir(path):
    previous = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


def _record(**overrides):
    record = {
        "original_input": "rewrite the parser in place",
        "launched_input": "rewrite the parser in place",
        "history_len": 0,
        "snapshot_sha": None,
        "snapshot_pending": False,
        "run_id": "run-1",
        "run_ids": ["run-1"],
        "agent_state_copy": None,
        "attempt": 1,
        "via_retry": False,
        "started_at": 0.0,
    }
    record.update(overrides)
    return record


class ParseRetryArgsTests(unittest.TestCase):
    def test_empty_means_no_correction(self):
        self.assertEqual((False, ""), laintas_cli._parse_retry_args(""))
        self.assertEqual((False, ""), laintas_cli._parse_retry_args("   "))

    def test_plain_text_is_the_correction(self):
        self.assertEqual(
            (False, "use a separate module instead"),
            laintas_cli._parse_retry_args("use a separate module instead"))

    def test_leading_drop_flag_is_consumed(self):
        self.assertEqual(
            (True, "a different task entirely"),
            laintas_cli._parse_retry_args("--drop a different task entirely"))
        self.assertEqual((True, ""), laintas_cli._parse_retry_args("--drop"))
        self.assertEqual(
            (True, "spaced prompt"),
            laintas_cli._parse_retry_args("  --drop   spaced prompt  "))

    def test_drop_prefix_inside_a_word_is_not_a_flag(self):
        self.assertEqual(
            (False, "--droplet is fine"),
            laintas_cli._parse_retry_args("--droplet is fine"))

    def test_drop_without_a_prompt_is_a_usage_error(self):
        with self.assertRaises(laintas_cli.SlashCommandUsageError):
            laintas_cli._cmd_retry("--drop", {}, mock.Mock())


class BuildRetryBriefTests(unittest.TestCase):
    def _summary(self, **overrides):
        summary = {"restored": True, "trace_restored": False,
                   "attempted": True, "trashed": ["new_file.py"],
                   "kept_unknown": ["scratch.txt"]}
        summary.update(overrides)
        return summary

    def test_correction_mode_labels_wrong_and_correct_prompts(self):
        brief = laintas_cli._build_retry_brief(
            _record(), "write it as a separate module", False,
            self._summary(), "Tools used: fs.write")
        self.assertIn('<retry attempt="2">', brief)
        self.assertIn(
            "<wrong_prompt>\nrewrite the parser in place\n</wrong_prompt>",
            brief)
        self.assertIn(
            "<correct_prompt>\nwrite it as a separate module\n</correct_prompt>",
            brief)
        self.assertIn("<wrong_attempt>\nTools used: fs.write\n</wrong_attempt>",
                      brief)
        self.assertIn("Do not repeat the wrong attempt's approach", brief)
        self.assertIn("reverted to the checkpoint", brief)
        self.assertIn("moved to the retry trash: new_file.py", brief)
        self.assertIn("left in place and untrusted: scratch.txt", brief)
        self.assertTrue(brief.endswith("</retry>"))

    def test_no_correction_labels_only_the_approach_wrong(self):
        brief = laintas_cli._build_retry_brief(
            _record(), "", False, self._summary(trashed=[], kept_unknown=[]),
            "Tools used: fs.read")
        self.assertNotIn("<wrong_prompt>", brief)
        self.assertNotIn("<correct_prompt>", brief)
        self.assertNotIn("rewrite the parser in place", brief)
        self.assertIn("<wrong_attempt>", brief)
        self.assertIn("choose a different approach", brief)

    def test_drop_mode_never_shows_the_original_prompt(self):
        brief = laintas_cli._build_retry_brief(
            _record(), "an unrelated new task", True,
            self._summary(trashed=[], kept_unknown=[]), "")
        self.assertNotIn("<wrong_prompt>", brief)
        self.assertNotIn("<correct_prompt>", brief)
        self.assertNotIn("rewrite the parser in place", brief)
        self.assertIn("discarded the previous turn's prompt", brief)

    def test_attempt_number_advances_from_the_record(self):
        brief = laintas_cli._build_retry_brief(
            _record(attempt=3), "", False, {}, "")
        self.assertIn('<retry attempt="4">', brief)


class TurnRecordTests(unittest.TestCase):
    def tearDown(self):
        for attr in ("_retry_turn_record", "_retry_attempt_count"):
            if hasattr(laintas_cli.handle_meta_command, attr):
                delattr(laintas_cli.handle_meta_command, attr)

    def test_history_len_excludes_this_turns_user_entry(self):
        chat = [{"role": "user", "content": "earlier"},
                {"role": "assistant", "content": "earlier reply"},
                {"role": "user", "content": "do the thing"}]
        record = laintas_cli._begin_retry_turn_record(
            "do the thing", {"objective": "x"}, chat)
        self.assertEqual(record["history_len"], 2)
        self.assertEqual(record["original_input"], "do the thing")
        self.assertIs(
            laintas_cli.handle_meta_command._retry_turn_record, record)

    def test_state_copy_is_a_snapshot_not_a_reference(self):
        state = {"objective": "before", "nested": {"n": 1}}
        record = laintas_cli._begin_retry_turn_record("task", state, [])
        state["nested"]["n"] = 99
        self.assertEqual(
            record["agent_state_copy"]["nested"]["n"], 1)

    def test_finish_fills_run_and_checkpoint_from_state(self):
        record = laintas_cli._begin_retry_turn_record("task", {}, [])
        laintas_cli._finish_retry_turn_record(
            record, {"_run_id": "run-9", "_snapshot_sha": "abc123",
                     "_snapshot_pending": False})
        self.assertEqual(record["run_id"], "run-9")
        self.assertEqual(record["run_ids"], ["run-9"])
        self.assertEqual(record["snapshot_sha"], "abc123")
        self.assertFalse(record["snapshot_pending"])


class RevertTurnChangesTests(unittest.TestCase):
    """The git revert helper, exercised against a real temporary repo."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = str(Path(self._tmp.name).resolve())
        for args in (("init", "-q", "-b", "main"),
                     ("config", "user.email", "t@example.com"),
                     ("config", "user.name", "t"),
                     ("config", "commit.gpgsign", "false")):
            snapshot._git(self.repo, *args)
        (Path(self.repo) / "kept.txt").write_text("one\n")
        snapshot._git(self.repo, "add", "kept.txt")
        snapshot._git(self.repo, "commit", "-q", "-m", "base")
        # The checkpoint store and the retry trash must live outside the
        # repo, or they show up as untracked files inside it.
        self._store_dir = tempfile.TemporaryDirectory()
        self._store = mock.patch.object(
            snapshot, "_store_path",
            return_value=Path(self._store_dir.name) / "checkpoints.json")
        self._store.start()
        self._home_dir = tempfile.TemporaryDirectory()
        self._home = mock.patch.object(
            paths, "LAINTAS_HOME", Path(self._home_dir.name))
        self._home.start()
        self.checkpoint = snapshot.create(self.repo, "task start")
        self.assertIsNotNone(self.checkpoint)

    def tearDown(self):
        self._home.stop()
        self._store.stop()
        self._home_dir.cleanup()
        self._store_dir.cleanup()
        self._tmp.cleanup()

    def write(self, files, name, text):
        def invoke(tool, arguments, ctx):
            (Path(ctx.cwd) / arguments["path"]).write_text(text)
            return {"ok": True}
        files.invoke(invoke, "fs.write", {"path": name}, tools.ToolCtx(cwd=self.repo), ())

    def test_restore_trashes_created_and_keeps_unknown(self):
        files = TurnFiles(self.repo)
        self.write(files, "kept.txt", "two")
        self.write(files, "kept.txt", "three")
        self.write(files, "agent_new.txt", "from the turn")
        unknown = Path(self.repo) / "unknown.txt"
        unknown.write_text("staged")
        snapshot._git(self.repo, "add", "unknown.txt")
        unknown.write_text("unstaged")
        moved, trash = files.restore(self.checkpoint["sha"], "run-1")
        self.assertEqual((Path(self.repo) / "kept.txt").read_text(), "one\n")
        self.assertEqual(unknown.read_text(), "unstaged")
        self.assertEqual(snapshot._git(self.repo, "show", ":unknown.txt")[1], "staged")
        self.assertFalse((Path(self.repo) / "agent_new.txt").exists())
        self.assertEqual(moved, ["agent_new.txt"])
        self.assertEqual((trash / "files/agent_new.txt").read_text(), "from the turn")
        self.assertEqual((trash / "modified/kept.txt").read_text(), "three")
        manifest = json.loads((trash / "manifest.json").read_text())
        self.assertEqual(manifest["run_id"], "run-1")
        self.assertEqual(manifest["moved"], moved)

    def test_failed_restore_reports_not_ok_and_moves_nothing(self):
        files = TurnFiles(self.repo)
        self.write(files, "new.txt", "turn")
        with self.assertRaisesRegex(ValueError, "checkpoint"):
            files.restore("0" * 40, "run-1")
        self.assertEqual((Path(self.repo) / "new.txt").read_text(), "turn")

    def test_manifest_is_preserved_in_distinct_trash_directories(self):
        dirs = []
        for value in ("first", "second"):
            files = TurnFiles(self.repo)
            self.write(files, "manifest.json", value)
            _, folder = files.restore(None, value)
            dirs.append(folder)
        self.assertNotEqual(*dirs)
        for folder, value in zip(dirs, ("first", "second")):
            self.assertEqual((folder / "files/manifest.json").read_text(), value)
            self.assertEqual(json.loads((folder / "manifest.json").read_text())["run_id"], value)

    def test_later_edit_stops_entire_restore(self):
        files = TurnFiles(self.repo)
        self.write(files, "created", "turn")
        self.write(files, "kept.txt", "turn")
        target = Path(self.repo) / "kept.txt"
        target.write_text("user")
        with self.assertRaisesRegex(ValueError, "changed"):
            files.restore(None, "run")
        self.assertEqual(target.read_text(), "user")
        self.assertTrue((Path(self.repo) / "created").is_file())

    def test_replaced_symlink_is_preserved(self):
        files = TurnFiles(self.repo)
        self.write(files, "new", "one\n")
        target = Path(self.repo) / "new"
        target.unlink()
        target.symlink_to("kept.txt")
        with self.assertRaisesRegex(ValueError, "symbolic"):
            files.restore(None, "run")
        self.assertTrue(target.is_symlink())
        self.assertEqual(target.read_text(), "one\n")

    def test_deleted_binary_restored_with_permissions_and_coordination(self):
        with tempfile.TemporaryDirectory() as folder:
            files = TurnFiles(folder)
            target = Path(folder) / "data"
            target.write_bytes(b"\xff\x00")
            target.chmod(0o600)
            def delete(*args):
                target.unlink()
                return {"ok": True}
            files.invoke(delete, "fs.delete", {"path": "data"}, tools.ToolCtx(cwd=folder), ())
            with mock.patch("peer_coordination.get_coord") as get_coord:
                files.restore(None, "run")
                get_coord.return_value.note_write.assert_called_once_with(str(target.resolve()))
            self.assertEqual(target.read_bytes(), b"\xff\x00")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_failed_write_never_trashes_directory(self):
        files = TurnFiles(self.repo)
        folder = Path(self.repo) / "user"
        folder.mkdir()
        (folder / "keep").write_text("safe")
        result = files.invoke(lambda _, args, ctx: tools._bi_fs_write(args, ctx),
                              "fs.write", {"path": "user", "content": "x"},
                              tools.ToolCtx(cwd=self.repo), ())
        self.assertFalse(result["ok"])
        self.assertEqual(files.restore(None, "run"), ([], None))
        self.assertEqual((folder / "keep").read_text(), "safe")

    def test_real_turn_round_trip_retries_only_in_original_session(self):
        import agent_persistence
        from types import SimpleNamespace
        agent_loop.reset_runtime_config()
        self.addCleanup(agent_loop.reset_runtime_config)
        for key, value in (("auto_snapshot", True), ("loop_delay", 0),
                           ("use_message_thread", False)):
            agent_loop.set_runtime_config(key, value)
        deps = _deps([
            {"reply": "writing", "tool_calls": [{"name": "fs.write",
             "arguments": {"path": "kept.txt", "content": "two"}}],
             "finish_reason": "tool_calls", "done": False, "error": False},
            {"reply": "done", "tool_calls": [], "finish_reason": "stop",
             "done": True, "error": False}])
        meta = laintas_cli.handle_meta_command
        chat = [{"role": "user", "content": "task"}]
        state = {"_session_id": "session-a"}
        with _chdir(self.repo), mock.patch.dict(vars(meta), _current_live_session=None,
                _last_deps=deps, _last_chat_history=chat, _last_session={}), \
                mock.patch.object(agent_persistence, "AGENTS_DIR", paths.LAINTAS_HOME / "agents"), \
                mock.patch.object(laintas_cli, "_run_agent_loop_with_interrupt",
                                  side_effect=agent_loop.run_agent_loop) as run, \
                mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "_blocking_approval_prompt", return_value="no") as approve:
            Path(".laintas").mkdir(exist_ok=True)
            record = laintas_cli._begin_retry_turn_record("task", state, chat)
            with mock.patch.object(tools, "_check_file_write_policy", return_value=None):
                response = laintas_cli._run_recorded_turn(
                    record, deps, "task", {}, state, chat, events_cb=lambda _: None, max_loops_override=2)
            saved = response["state"]
            self.assertTrue(record["run_id"])
            self.assertTrue(record["snapshot_sha"])
            self.assertEqual(record["snapshot_sha"], saved["_snapshot_sha"])
            self.assertTrue(agent_persistence.save_agent_state(
                SimpleNamespace(id="probe", name="probe", state=saved)))
            self.assertEqual(agent_persistence.load_agent_state("probe")["state"]["_run_id"],
                             record["run_id"])
            meta._last_agent_state = laintas_cli.prepare_state_for_repl(saved)
            laintas_cli._seal_retry_history(record, chat)
            end = list(chat)
            meta._last_agent_state["_session_id"] = "session-b"
            laintas_cli._cmd_retry("", {}, mock.Mock())
            meta._last_agent_state["_session_id"] = "session-a"
            with mock.patch.object(laintas_cli, "get_current_agent_id", return_value="other"):
                laintas_cli._cmd_retry("", {}, mock.Mock())
            chat.append({"role": "user", "content": "later"})
            laintas_cli._cmd_retry("", {}, mock.Mock())
            chat.pop()
            chat[0]["content"] = "different"
            laintas_cli._cmd_retry("", {}, mock.Mock())
            chat[0]["content"] = "task"
            with mock.patch.object(meta, "_current_live_session", {"session_id": "other"}):
                laintas_cli._cmd_retry("", {}, mock.Mock())
            approve.assert_not_called()
            laintas_cli._cmd_retry("", {}, mock.Mock())
            approve.assert_called_once()
            def switch_during_approval(*args, **kwargs):
                meta._last_agent_state["_session_id"] = "session-b"
                return "yes"
            approve.side_effect = switch_during_approval
            laintas_cli._cmd_retry("", {}, mock.Mock())
            approve.side_effect = None
            meta._last_agent_state["_session_id"] = "session-a"
            self.assertEqual(chat, end)
            self.assertEqual(Path("kept.txt").read_text(), "two")
            self.assertEqual(run.call_count, 1)

            def rerun(deps, prompt, session, state, history, **kwargs):
                self.assertEqual(Path("kept.txt").read_text(), "one\n")
                self.assertEqual(len(history), 1)
                self.assertEqual(state["_retry_of_run_id"], record["run_id"])
                return {"state": dict(state, _run_id="next", _snapshot_sha="new"), "msg": "second"}
            run.side_effect = rerun
            approve.return_value = "yes"
            laintas_cli._cmd_retry("correction", {}, mock.Mock())
            self.assertEqual(run.call_count, 2)
            self.assertEqual(meta._retry_turn_record["run_id"], "next")
            self.assertEqual(meta._retry_turn_record["snapshot_sha"], "new")


def _deps(payloads):
    responses = iter(payloads)

    def _call_backend(**_kwargs):
        return dict(next(responses))

    return agent_loop.LoopDeps(
        read_file=lambda path: None,
        append_file=lambda path, content: None,
        write_file=lambda path, content: None,
        strip_ansi=lambda text: text,
        generate_prompt=lambda: "You are a test agent.",
        call_backend=_call_backend,
        SubTerminalSession=mock.Mock,
        display_command_output=lambda *args, **kwargs: None,
        display_sub_terminal_preview=lambda *args, **kwargs: None,
        display_file_diff=lambda *args, **kwargs: None,
        console=Console(file=io.StringIO(), force_terminal=False),
        Markdown=Markdown,
    )


class SnapshotTriggerTests(unittest.TestCase):
    """A read-only first batch must not consume the turn's checkpoint."""

    def setUp(self):
        agent_loop.reset_runtime_config()
        agent_loop.set_runtime_config("auto_snapshot", True)
        agent_loop.set_runtime_config("loop_delay", 0)
        agent_loop.set_runtime_config("use_message_thread", False)

    def tearDown(self):
        agent_loop.reset_runtime_config()

    def test_snapshot_waits_for_the_first_mutating_batch(self):
        deps = _deps([
            {"reply": "reading", "tool_calls": [{
                "name": "fs.read",
                "arguments": {"path": "result.txt"}}],
             "finish_reason": "tool_calls", "done": False, "error": False},
            {"reply": "writing", "tool_calls": [{
                "name": "fs.write",
                "arguments": {"path": "result.txt", "content": "ok"}}],
             "finish_reason": "tool_calls", "done": False, "error": False},
            {"reply": "done", "tool_calls": [], "finish_reason": "stop",
             "done": True, "error": False},
        ])
        order = []

        def _invoke(name, *_args, **_kwargs):
            order.append(name)
            return {"ok": True, "result": "ok"}

        with tempfile.TemporaryDirectory() as tmp, _chdir(tmp), \
                mock.patch("snapshot.create", side_effect=lambda *_a: (
                    order.append("snapshot") or {"sha": "abc"})) as create, \
                mock.patch.object(tools.get_registry(), "invoke",
                                  side_effect=_invoke):
            Path(".laintas").mkdir()
            agent_loop.run_agent_loop(
                deps, "read then write", {}, {}, [],
                events_cb=lambda _events: None, max_loops_override=3)

        create.assert_called_once()
        self.assertEqual(order, ["fs.read", "snapshot", "fs.write"])


if __name__ == "__main__":
    unittest.main()
