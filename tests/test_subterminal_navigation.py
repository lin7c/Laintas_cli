import contextlib
import io
import os
import pty
import select
import shlex
import signal
import subprocess
import sys
import tempfile
import termios
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from rich.console import Console

import laintas_cli as cli
from terminal_preview import TerminalPreview


class PreviewTests(unittest.TestCase):
    def test_repaints_replace_old_screen_and_preserve_literal_brackets(self):
        preview = TerminalPreview()
        text = "old\r\nprogress 10%\r\x1b[2Kprogress 100% [ok]"
        self.assertEqual(preview.render(text), "old\nprogress 100% [ok]")
        text += '\x1b[2J\x1b[H\u65b0\u754c\u9762\x1b]777;LAINTAS_DETACH\x07'
        self.assertEqual(preview.render(text), '\u65b0\u754c\u9762')

    def test_partial_escape_and_cursor_updates_are_incremental(self):
        preview = TerminalPreview()
        preview.render("before\x1b[")
        self.assertEqual(preview.render("before\x1b[2K\rafter"), "after")
        self.assertEqual(preview.render("fresh"), "fresh")

    def test_live_screen_is_bounded(self):
        preview = TerminalPreview()
        result = preview.render("\r\n".join(str(i) for i in range(500)), rows=10)
        self.assertEqual(result.splitlines(), [str(i) for i in range(490, 500)])


class NavigationTests(unittest.TestCase):
    def test_create_action_is_available_without_any_terminal(self):
        with mock.patch.object(cli.resource_ui, "ResourceBrowser") as browser, \
                mock.patch.object(cli, "get_all_terminals", return_value=[]):
            browser.return_value.run.return_value = cli.resource_ui.UIOutcome("cancel")
            cli.show_terminal_manager()
        action = next(a for a in browser.call_args.kwargs["actions"] if a.name == "new")
        self.assertEqual(action.key, "n")
        self.assertTrue(action.allow_empty)

    def test_new_terminal_returns_to_browser_and_avoids_existing_names(self):
        with mock.patch.object(cli, "_show_terminal_manager_once", side_effect=["new", None]), \
                mock.patch.object(cli, "get_terminal", side_effect=lambda n: object() if n == "term1" else None), \
                mock.patch.object(cli, "_cmd_term") as create:
            cli.show_terminal_manager(None, "registry")
        create.assert_called_once_with(["/term", "term2"], "registry", None)

    def test_nested_creation_keeps_parent_and_depth(self):
        import terminal_link
        registry = SimpleNamespace(terminal_meta={"name": "outer"}, depth=2, agent_id=None)
        service = mock.Mock()
        service.prepare_created.return_value = ("term-test", {"id": "test-invitation"})
        registered = SimpleNamespace()
        with mock.patch.object(cli, "_REPL_PROCESS_DEPTH", 2), \
                mock.patch.object(cli, "get_terminal", side_effect=[None, registered]), \
                mock.patch.object(cli, "get_current_agent", return_value=SimpleNamespace(id="primary")), \
                mock.patch.object(terminal_link, "get_service", return_value=service), \
                mock.patch.object(cli, "SubTerminalSession") as session, \
                mock.patch.object(cli, "register_terminal") as register, \
                mock.patch.object(cli.time, "sleep"), \
                mock.patch.object(cli, "console", Console(file=io.StringIO())):
            cli._cmd_term(["/term", "inner"], registry, None)
        command = shlex.split(session.call_args.args[0])
        self.assertEqual(command[command.index("--depth") + 1], "3")
        self.assertEqual(command[command.index("--parent-terminal") + 1], "outer")
        self.assertFalse(session.call_args.kwargs["use_tmux"])
        self.assertEqual(register.call_args.kwargs["parent_terminal"], "term0")
        service.prepare_created.assert_called_once_with("inner", "primary")
        self.assertEqual(registered.link_creation_id, "test-invitation")
        self.assertIn("LAINTAS_TERM_INVITE", session.call_args.args[0])

    def test_status_displays_child_identity_without_changing_shell_routing(self):
        agent = SimpleNamespace(name="primary", id="primary", base_model="")
        with mock.patch.object(cli, "_LOCAL_TERMINAL_NAME", "child"), \
                mock.patch.object(cli, "get_current_agent", return_value=agent), \
                mock.patch.object(cli, "_terminal_agents", SimpleNamespace(configured=False)), \
                mock.patch.object(cli, "agent_deployment_terminal", return_value="term0"), \
                mock.patch.object(cli, "get_terminal", return_value=None) as lookup, \
                mock.patch.object(cli, "get_selected_model", return_value="model"), \
                mock.patch.object(cli, "get_runtime_config", return_value=False), \
                mock.patch.object(cli, "_update_status_cache") as update:
            cli._sync_status_context()
        lookup.assert_called_once_with("term0")
        self.assertEqual(update.call_args.kwargs["terminal"], "child")


class PTYOwnershipTests(unittest.TestCase):
    def test_back_detaches_twice_while_background_scanner_is_running(self):
        # A real child PTY, including a marker split across separate reads.
        program = """import os, tty, time
tty.setraw(0)
os.write(1,b'READY')
while True:
    b=os.read(0,1)
    if b == b'B':
        os.write(1,b'\\x1b]777;LAINTAS_')
        time.sleep(.04)
        os.write(1,b'DETACH\\x07')
"""
        session = cli.InteractiveSession(
            f"{shlex.quote(sys.executable)} -u -c {shlex.quote(program)}")
        session.start()
        self.addCleanup(session.close)
        deadline = time.monotonic() + 3
        while "READY" not in session.full_output and time.monotonic() < deadline:
            session.read_output(.02)
        self.assertIn("READY", session.full_output)
        stop = threading.Event()

        def scan():
            while not stop.wait(.001):
                session.read_output(0)

        scanner = threading.Thread(target=scan)
        scanner.start()
        try:
            for _ in range(2):
                sent = False
                deadline = time.monotonic() + 3

                def read_bytes(timeout):
                    nonlocal sent
                    if not sent:
                        sent = True
                        return b"B"
                    if time.monotonic() >= deadline:
                        self.fail("detach marker was lost")
                    time.sleep(.01)
                    return None

                output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
                with mock.patch.object(cli.terminal_arbiter, "hold", return_value=
                                       contextlib.nullcontext(SimpleNamespace(read_bytes=read_bytes))), \
                        mock.patch.object(cli.sys, "stdout", output), \
                        mock.patch.object(cli, "console", Console(file=output)):
                    cli.enter_session(session, "child")
                    output.flush()
                    captured = output.buffer.getvalue().decode()
                self.assertIn("LAINTAS_DETACH", session.raw_output, captured)
                self.assertTrue(session.is_alive())
            self.assertEqual(session.raw_output.count("LAINTAS_DETACH"), 2)
        finally:
            stop.set()
            scanner.join(timeout=2)
            self.assertFalse(scanner.is_alive())
            session.close()
            self.assertFalse(session.is_alive())

    def test_shell_session_echoes_typed_input_before_enter(self):
        for label, make_session in (
            ("term0", lambda: cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)),
            ("shell_subterminal", lambda: cli.SubTerminalSession("/bin/bash", use_tmux=False)),
        ):
            with self.subTest(label=label):
                session = make_session()
                session.start()
                self.addCleanup(session.close)
                deadline = time.monotonic() + 3
                while not session.full_output and time.monotonic() < deadline:
                    session.read_output(0.05)

                output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
                stage = {"step": 0, "saw_echo": False, "deadline": time.monotonic() + 6}

                def read_bytes(timeout):
                    raw = output.buffer.getvalue().decode("utf-8", "replace")
                    if stage["step"] == 0:
                        stage["step"] = 1
                        return b"echo VISIBLE_BEFORE_ENTER"
                    if stage["step"] == 1:
                        if "echo VISIBLE_BEFORE_ENTER" in raw:
                            stage["saw_echo"] = True
                            stage["step"] = 2
                            return b"\r"
                    elif stage["step"] == 2:
                        if "\nVISIBLE_BEFORE_ENTER" in raw or "\rVISIBLE_BEFORE_ENTER" in raw:
                            stage["step"] = 3
                            return b"\x1d"
                    if time.monotonic() >= stage["deadline"]:
                        return b"\x1d"
                    time.sleep(0.02)
                    return None

                with mock.patch.object(cli.terminal_arbiter, "hold", return_value=
                                       contextlib.nullcontext(SimpleNamespace(read_bytes=read_bytes))), \
                        mock.patch.object(cli.sys, "stdout", output), \
                        mock.patch.object(cli, "console", Console(file=output)):
                    cli.enter_session(session, label)
                    output.flush()
                    captured = output.buffer.getvalue().decode("utf-8", "replace")

                self.assertTrue(
                    stage["saw_echo"],
                    f"Typed command was not echoed before Enter ({label}): {captured!r}",
                )
                self.assertIn("VISIBLE_BEFORE_ENTER", captured)
                self.assertTrue(session.is_alive())
                if "\x1b[?2004h" in captured:
                    self.assertIn("\x1b[?2004l", captured)
                session.close()

    def test_canonical_password_prompt_receives_clean_input_and_reports_exit(self):
        # Canonical no-echo prompt (like ssh/sudo password prompts): entering
        # must not inject Ctrl+L into stdin, must keep the secret un-echoed,
        # must show the waiting prompt, and must report process exit cleanly.
        session = cli.InteractiveSession(
            'bash -c \'read -r -s -p "Secret Password: " pw; printf "\\nLEN=%d RAW=%s\\n" "${#pw}" "$pw"\'',
            timeout=10,
            stream_output=False,
        )
        session.start()
        self.addCleanup(session.close)
        deadline = time.monotonic() + 3
        while "Secret Password:" not in session.full_output and time.monotonic() < deadline:
            session.read_output(0.05)
        self.assertIn("Secret Password:", session.full_output)

        output = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
        sent = {"done": False, "deadline": time.monotonic() + 5}

        def read_bytes(timeout):
            if not sent["done"]:
                sent["done"] = True
                return b"s3cr3t\r"
            if time.monotonic() >= sent["deadline"]:
                return b"\x1d"
            time.sleep(0.02)
            return None

        with mock.patch.object(cli.terminal_arbiter, "hold", return_value=
                               contextlib.nullcontext(SimpleNamespace(read_bytes=read_bytes))), \
                mock.patch.object(cli.sys, "stdout", output), \
                mock.patch.object(cli, "console", Console(file=output)):
            cli.enter_session(session, "ssh-auth")
            output.flush()
            captured = output.buffer.getvalue().decode("utf-8", "replace")

        self.assertIn("Secret Password:", captured)
        self.assertIn("LEN=6 RAW=s3cr3t", captured)
        # Secret must only appear in the script's explicit RAW=... echo, not before it.
        before_result = captured.split("LEN=6", 1)[0]
        self.assertNotIn("s3cr3t", before_result)
        self.assertIn("Sub-terminal exited", captured)
        self.assertFalse(session.is_alive())


class CLINavigationTests(unittest.TestCase):
    def test_create_enter_back_and_reenter_real_cli(self):
        import pyte
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="laintas-navigation-") as directory:
            master, slave = pty.openpty()
            termios.tcsetwinsize(slave, (42, 160))
            env = {**os.environ, "LAINTAS_HOME": directory + "/home",
                   "LAINTAS_BACKEND": "http://127.0.0.1:1", "TERM": "xterm-256color",
                   "LAINTAS_TERMINAL_ID": "navigation-test", "PYTHONDONTWRITEBYTECODE": "1"}
            env.pop("TMUX", None)
            process = subprocess.Popen(
                [sys.executable, str(repo / "laintas_cli.py"), "--depth", "1",
                 "--terminal-name", "outer"], cwd=directory, env=env,
                stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            os.close(slave)
            screen = pyte.Screen(160, 42)
            stream = pyte.ByteStream(screen)
            transcript = bytearray()

            def wait_for(text, timeout=20):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    ready, _, _ = select.select([master], [], [], .1)
                    if ready:
                        try:
                            data = os.read(master, 65536)
                        except OSError:
                            break
                        stream.feed(data)
                        transcript.extend(data)
                        if b"\x1b[6n" in data:
                            os.write(master, b"\x1b[1;1R")
                    if text in "\n".join(screen.display):
                        return
                    if process.poll() is not None:
                        break
                self.fail(f"Missing {text!r}:\n" + "\n".join(screen.display)
                          + "\nRecent raw output:\n" + repr(bytes(transcript[-16000:])))

            try:
                wait_for("primary@outer")
                os.write(master, b"/t\r")
                wait_for("New terminal")
                os.write(master, b"n")
                wait_for("term1")
                wait_for("New terminal")
                # The reopened list starts at the current terminal.
                os.write(master, b"\x1b[Be")
                wait_for("primary@term1")
                os.write(master, b"/back\r")
                wait_for("Returned to outer")
                wait_for("primary@outer")
                os.write(master, b"/t\r")
                wait_for("New terminal")
                os.write(master, b"\x1b[Be")
                wait_for("primary@term1")
                os.write(master, b"/back\r")
                wait_for("Returned to outer")
                wait_for("primary@outer")
            finally:
                process.send_signal(signal.SIGTERM) if process.poll() is None else None
                deadline = time.monotonic() + 10
                while process.poll() is None and time.monotonic() < deadline:
                    ready, _, _ = select.select([master], [], [], .1)
                    if ready:
                        try:
                            os.read(master, 65536)
                        except OSError:
                            break
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                os.close(master)

    def test_enter_term0_and_shell_subterminal_echo_before_enter_real_cli(self):
        import pyte
        repo = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="laintas-echo-nav-") as directory:
            master, slave = pty.openpty()
            termios.tcsetwinsize(slave, (42, 160))
            env = {**os.environ, "LAINTAS_HOME": directory + "/home",
                   "LAINTAS_BACKEND": "http://127.0.0.1:1", "TERM": "xterm-256color",
                   "LAINTAS_TERMINAL_ID": "echo-nav-test", "PYTHONDONTWRITEBYTECODE": "1"}
            env.pop("TMUX", None)
            process = subprocess.Popen(
                [sys.executable, str(repo / "laintas_cli.py"), "--depth", "1",
                 "--terminal-name", "outer"], cwd=directory, env=env,
                stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
            os.close(slave)
            screen = pyte.Screen(160, 42)
            stream = pyte.ByteStream(screen)
            transcript = bytearray()

            def wait_for(text, timeout=20):
                deadline = time.monotonic() + timeout
                while time.monotonic() < deadline:
                    ready, _, _ = select.select([master], [], [], .1)
                    if ready:
                        try:
                            data = os.read(master, 65536)
                        except OSError:
                            break
                        stream.feed(data)
                        transcript.extend(data)
                        if b"\x1b[6n" in data:
                            os.write(master, b"\x1b[1;1R")
                    if text in "\n".join(screen.display):
                        return
                    if process.poll() is not None:
                        break
                self.fail(f"Missing {text!r}:\n" + "\n".join(screen.display)
                          + "\nRecent raw output:\n" + repr(bytes(transcript[-16000:])))

            try:
                wait_for("primary@outer")

                # 1. Enter term0 via /t before any direct command has ever run.
                prompt_tag = os.path.basename(directory)
                os.write(master, b"/t\r")
                wait_for("New terminal")
                os.write(master, b"e")
                # Ctrl+L now triggers an immediate clean bash prompt redraw.
                wait_for(prompt_tag)
                # Type without Enter: the typed text MUST appear on screen.
                os.write(master, b"echo TERM0_ECHO_OK")
                wait_for("echo TERM0_ECHO_OK", timeout=5)
                os.write(master, b"\r")
                wait_for("TERM0_ECHO_OK", timeout=5)
                os.write(master, b"\x1d")
                wait_for("Detached. Returned to outer")
                wait_for("primary@outer")

                # 2. Create a --shell sub-terminal, enter via /t, type before Enter, then exit.
                os.write(master, b"/t sh1 --shell\r")
                wait_for("Created shell terminal sh1")
                os.write(master, b"/t\r")
                wait_for("TERMINALS  1/2")
                os.write(master, b"\x1b[B")
                wait_for("TERMINALS  2/2")
                os.write(master, b"e")
                # Wait until the browser exits and sh1's live bash prompt is on screen.
                deadline = time.monotonic() + 10
                while time.monotonic() < deadline:
                    ready, _, _ = select.select([master], [], [], 0.1)
                    if ready:
                        data = os.read(master, 65536)
                        stream.feed(data)
                        transcript.extend(data)
                    joined = "\n".join(screen.display)
                    if "TERMINALS  2/2" not in joined and prompt_tag in joined:
                        break
                os.write(master, b"echo SUBSHELL_ECHO_OK")
                wait_for("echo SUBSHELL_ECHO_OK", timeout=5)
                os.write(master, b"\r")
                wait_for("SUBSHELL_ECHO_OK", timeout=5)
                os.write(master, b"exit\r")
                wait_for("Sub-terminal exited. Returned to outer")
                wait_for("primary@outer")
            finally:
                process.send_signal(signal.SIGTERM) if process.poll() is None else None
                deadline = time.monotonic() + 10
                while process.poll() is None and time.monotonic() < deadline:
                    ready, _, _ = select.select([master], [], [], .1)
                    if ready:
                        try:
                            os.read(master, 65536)
                        except OSError:
                            break
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
                os.close(master)


if __name__ == "__main__":
    unittest.main()
