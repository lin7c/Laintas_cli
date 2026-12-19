"""Tests for first-class SSH remote sub-terminals (Plan A & Plan B)."""
from __future__ import annotations

import json
import os
import shlex
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import agent_loop as r
import app_host_bridge
import laintas_cli as cli
import paths
import terminal_link
import terminal_link_runtime as tlr
import terminal_persistence as tp
import tools as tools_mod


def _make_fake_ssh_bin(directory: Path) -> Path:
    """Create an executable fake `ssh` script that records its argv and runs bash."""
    script = directory / "ssh"
    script.write_text(
        "#!/bin/sh\n"
        "echo \"SSH_ARGV:$*\"\n"
        "exec /bin/bash\n",
        encoding="utf-8",
    )
    script.chmod(stat.S_IRWXU)
    return script


class SshValidationAndCommandTests(unittest.TestCase):
    def test_tool_releases_invite_and_child_when_startup_raises(self):
        for step in ("start", "read_output", "register"):
            with self.subTest(step=step), mock.patch("shutil.which", return_value="ssh"), \
                    mock.patch.object(terminal_link, "check_terminal_creation"), \
                    mock.patch.object(terminal_link, "get_service") as get_service, \
                    mock.patch.object(tp, "prepare_ssh_cli_launch", return_value={
                        "command": "unused", "invitation": {"id": "id"}}), \
                    mock.patch.object(tp, "deliver_ssh_bootstrap"):
                sub = mock.Mock()
                register = mock.Mock()
                action = register if step == "register" else getattr(sub, step)
                action.side_effect = OSError("failed")
                ctx = tools_mod.ToolCtx(cwd=os.getcwd(), state={}, depth=0,
                    agent_id="primary", deps=mock.Mock(SubTerminalSession=mock.Mock(return_value=sub)),
                    register_terminal=register)
                result = tools_mod._bi_terminal_create(
                    {"name": "demo", "ssh": "host", "ssh_cli": True}, ctx)
                self.assertFalse(result["ok"])
                sub.close.assert_called_once()
                get_service.return_value.release.assert_called_once_with("demo")

    def test_validate_ssh_target_rejects_option_and_shell_injection(self):
        for good in ("prod", "root@10.0.0.5", "deploy@web-01.example.com", "u@[::1]"):
            self.assertEqual(tp.validate_ssh_target(good), good)
        for bad in (
            "",
            "-oProxyCommand=id",
            "user@-badhost",
            "user@host; rm -rf /",
            "user@host $(whoami)",
            "host with spaces",
            "@host",
            "user@",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                tp.validate_ssh_target(bad)

    def test_validate_port_and_identity_and_build_command(self):
        self.assertEqual(tp.validate_ssh_port("2222"), 2222)
        self.assertIsNone(tp.validate_ssh_port(None))
        for bad_port in (0, 65536, -1, "abc", True):
            with self.assertRaises(ValueError):
                tp.validate_ssh_port(bad_port)
        with tempfile.NamedTemporaryFile() as keyf:
            cmd = tp.build_ssh_command(
                "ops@prod.example.com", port=2222, identity=keyf.name,
                must_exist_identity=True)
            tokens = shlex.split(cmd)
            self.assertEqual(tokens[0], "exec")
            self.assertEqual(tokens[1], "ssh")
            self.assertIn("-tt", tokens)
            self.assertIn("ServerAliveInterval=30", tokens)
            self.assertEqual(tokens[tokens.index("-p") + 1], "2222")
            self.assertEqual(tokens[tokens.index("-i") + 1], keyf.name)
            self.assertEqual(tokens[-2:], ["--", "ops@prod.example.com"])
        with self.assertRaises(ValueError):
            tp.validate_ssh_identity("/nonexistent/id_ed25519", must_exist=True)
        with self.assertRaises(ValueError):
            tp.validate_ssh_identity("-bad")

    def test_infer_kind_and_ssh_target(self):
        self.assertEqual(tp.infer_kind("ssh:ops@prod"), tp.KIND_SSH)
        self.assertEqual(tp.infer_ssh_target("ssh:ops@prod"), "ops@prod")
        self.assertEqual(tp.infer_kind("ssh-cli:ops@prod"), tp.KIND_SSH_CLI)
        self.assertEqual(tp.infer_ssh_target("ssh-cli:ops@prod"), "ops@prod")

    def test_validate_ssh_remote_cli_and_build_ssh_cli_command(self):
        self.assertEqual(tp.validate_ssh_remote_cli(None), "laintas-cli")
        self.assertEqual(tp.validate_ssh_remote_cli(""), "laintas-cli")
        self.assertEqual(tp.validate_ssh_remote_cli("/usr/local/bin/laintas-cli"), "/usr/local/bin/laintas-cli")
        self.assertEqual(
            tp.validate_ssh_remote_cli("python3 /opt/laintas/cli_entry.py"),
            "python3 /opt/laintas/cli_entry.py",
        )
        for bad in (
            "-bad",
            "laintas-cli; rm -rf /",
            "laintas-cli $(id)",
            "laintas-cli | cat",
            "laintas-cli\necho hi",
        ):
            with self.assertRaises(ValueError, msg=f"Should reject {bad!r}"):
                tp.validate_ssh_remote_cli(bad)

        cmd = tp.build_ssh_cli_command(
            "ops@prod.example.com",
            terminal_name="prod",
            parent_terminal="term0",
            depth=1,
            instance_id="term-abc123",
            invitation={"id": "0" * 32, "token": "a" * 64, "source": "local:ctrl-1"},
            worker_secret="b" * 64,
            parent_peer={"ref": "local:ctrl-1", "port": 44001, "secret": "c" * 64, "user_id": "u1"},
            local_worker_port=43001,
            remote_worker_port=45001,
            remote_ctrl_port=44001,
            ctrl_port=42001,
            port=2222,
            remote_cli="python3 /opt/laintas/cli_entry.py",
        )
        tokens = shlex.split(cmd)
        self.assertEqual(tokens[0], "exec")
        self.assertEqual(tokens[1], "ssh")
        self.assertIn("-tt", tokens)
        self.assertIn("ExitOnForwardFailure=yes", tokens)
        self.assertEqual(tokens[tokens.index("-L") + 1], "127.0.0.1:43001:127.0.0.1:45001")
        self.assertEqual(tokens[tokens.index("-R") + 1], "127.0.0.1:44001:127.0.0.1:42001")
        self.assertEqual(tokens[tokens.index("-p") + 1], "2222")
        self.assertEqual(tokens[-3], "--")
        self.assertEqual(tokens[-2], "ops@prod.example.com")
        remote_payload = tokens[-1]
        self.assertTrue(remote_payload.startswith("sh -c "))
        self.assertIn("LAINTAS_TERM_LISTEN_PORT=45001", remote_payload)
        for value in ("a" * 64, "b" * 64, "c" * 64):
            self.assertNotIn(value, cmd)
        self.assertIn("stty -echo", remote_payload)
        self.assertIn("read -r", remote_payload)
        self.assertIn("exec python3 /opt/laintas/cli_entry.py --depth 1 --terminal-name prod --parent-terminal term0", remote_payload)


class SshSubTerminalEndToEndTests(unittest.TestCase):
    def setUp(self):
        r.close_all_agents()
        r.close_all_terminals()
        self._tmp = tempfile.TemporaryDirectory(prefix="laintas-ssh-test-")
        self.tmp_dir = Path(self._tmp.name)
        self.bin_dir = self.tmp_dir / "bin"
        self.bin_dir.mkdir()
        _make_fake_ssh_bin(self.bin_dir)
        self.key_file = self.tmp_dir / "id_test"
        self.key_file.write_text("dummy-key\n", encoding="utf-8")

        self._orig_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{self.bin_dir}:{self._orig_path}"

        self._orig_term_dir = tp.TERMINALS_DIR
        self._orig_persist = r.terminal_persistence_enabled()
        tp.TERMINALS_DIR = self.tmp_dir / "terminals"
        r.set_terminal_persistence_enabled(True)

        self.term0 = cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)
        self.term0.start()
        r.register_terminal(self.term0, "/bin/bash", 0, name="term0")
        r.register_agent("primary", role="primary")
        r.station_agent("primary", "term0")

    def tearDown(self):
        r.close_all_agents()
        r.close_all_terminals()
        r.set_terminal_persistence_enabled(self._orig_persist)
        tp.TERMINALS_DIR = self._orig_term_dir
        os.environ["PATH"] = self._orig_path
        self._tmp.cleanup()

    def test_cli_term_ssh_create_interact_persist_and_restore(self):
        with mock.patch.object(cli, "console"):
            cli._cmd_term([
                "/term", "prod", "--ssh", "ops@prod.example.com",
                "-p", "2222", "-i", str(self.key_file),
            ], None, None)

        info = r.get_terminal("prod")
        self.assertIsNotNone(info)
        self.assertEqual(info.kind, "ssh")
        self.assertEqual(info.ssh_target, "ops@prod.example.com")
        self.assertEqual(info.ssh_port, 2222)
        self.assertEqual(info.ssh_identity, str(self.key_file))
        self.assertEqual(info.command, "ssh:ops@prod.example.com")

        # Verify fake ssh received exact options and serves an interactive shell
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and "SSH_ARGV:" not in info.session.full_output:
            info.session.read_output(timeout=0.05)
        self.assertIn("-p 2222", info.session.full_output)
        self.assertIn("-- ops@prod.example.com", info.session.full_output)

        info.session.send_keys("echo REMOTE_SHELL_ALIVE\n")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and "REMOTE_SHELL_ALIVE" not in info.session.full_output:
            info.session.read_output(timeout=0.05)
        self.assertIn("REMOTE_SHELL_ALIVE", info.session.full_output)

        # Verify persisted record and full restore across process restart
        records = tp.load_all()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["kind"], "ssh")
        self.assertEqual(records[0]["ssh_target"], "ops@prod.example.com")
        self.assertEqual(records[0]["ssh_port"], 2222)

        r.close_all_terminals()
        term0_new = cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)
        term0_new.start()
        r.register_terminal(term0_new, "/bin/bash", 0, name="term0")
        restored = r.restore_persisted_terminals(
            lambda rec: cli._create_restored_terminal_session(rec, None))
        self.assertEqual(restored, ["prod"])
        restored_info = r.get_terminal("prod")
        self.assertEqual(restored_info.kind, "ssh")
        self.assertEqual(restored_info.ssh_target, "ops@prod.example.com")
        self.assertEqual(restored_info.ssh_port, 2222)
        self.assertTrue(restored_info.session.is_alive())

    def test_cli_term_ssh_rejects_conflicting_or_bad_flags(self):
        with mock.patch.object(cli, "console") as con:
            cli._cmd_term(["/term", "bad1", "--ssh", "ops@host", "--shell"], None, None)
            self.assertIsNone(r.get_terminal("bad1"))
            cli._cmd_term(["/term", "bad2", "--ssh", "-oProxyCommand=id"], None, None)
            self.assertIsNone(r.get_terminal("bad2"))
            cli._cmd_term(["/term", "bad3", "--port", "22"], None, None)
            self.assertIsNone(r.get_terminal("bad3"))
            self.assertTrue(con.print.called)

    def test_tool_terminal_create_and_list_ssh(self):
        deps = mock.Mock(SubTerminalSession=cli.SubTerminalSession)
        ctx = tools_mod.ToolCtx(
            cwd=os.getcwd(), state={}, depth=0, agent_id="primary",
            deps=deps,
            get_terminal=r.get_terminal,
            get_all_terminals=r.get_all_terminals,
            register_terminal=r.register_terminal,
            unregister_terminal=r.unregister_terminal,
            get_agent=r.get_agent,
        )
        res = tools_mod._bi_terminal_create(
            {"name": "box1", "ssh": "dev@box1.internal", "ssh_port": 2200}, ctx)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "ssh")
        self.assertEqual(res["ssh_target"], "dev@box1.internal")

        listed = tools_mod._bi_terminal_list({}, ctx)
        self.assertTrue(listed["ok"])
        self.assertIn("[ssh: dev@box1.internal]", listed["result"])

        bad = tools_mod._bi_terminal_create({"name": "box2", "ssh": "-oBad=1"}, ctx)
        self.assertFalse(bad["ok"])

    def test_app_host_bridge_creates_lists_and_types_into_ssh_terminal(self):
        status, body = app_host_bridge.create_host_terminal({
            "name": "staging",
            "kind": "ssh",
            "ssh_target": "ubuntu@staging.local",
            "ssh_port": 2222,
        })
        self.assertEqual(status, 200, body)
        self.assertEqual(body["terminal"]["kind"], "ssh")
        self.assertEqual(body["terminal"]["ssh_target"], "ubuntu@staging.local")

        roster = app_host_bridge._roster_payload()
        row = next(t for t in roster["terminals"] if t["name"] == "staging")
        self.assertEqual(row["kind"], "ssh")
        self.assertEqual(row["ssh_target"], "ubuntu@staging.local")
        self.assertEqual(row["ssh_port"], 2222)

        in_status, in_body = app_host_bridge.send_host_terminal_input(
            {"name": "staging", "text": "echo BRIDGE_SSH_OK"})
        self.assertEqual(in_status, 200, in_body)
        term = r.get_terminal("staging")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and "BRIDGE_SSH_OK" not in term.session.full_output:
            term.session.read_output(timeout=0.05)
        self.assertIn("BRIDGE_SSH_OK", term.session.full_output)


def _make_dual_tunnel_fake_ssh(directory: Path, remote_home: Path) -> Path:
    """Create a fake `ssh` that establishes REAL -L and -R loopback TCP tunnels
    and executes the remote command with an isolated LAINTAS_HOME (no shared disk).
    """
    script = directory / "ssh"
    code = f"""#!{sys.executable}
import os
import signal
import socket
import subprocess
import sys
import threading

args = sys.argv[1:]
forwards_L = []
forwards_R = []
i = 0
remote_cmd = None
while i < len(args):
    tok = args[i]
    if tok == "--":
        # Next token is target, remaining is remote command
        if i + 2 < len(args):
            remote_cmd = args[i + 2]
        break
    if tok in ("-o", "-p", "-i"):
        i += 2
        continue
    if tok == "-L":
        forwards_L.append(args[i + 1])
        i += 2
        continue
    if tok == "-R":
        forwards_R.append(args[i + 1])
        i += 2
        continue
    i += 1

stop_ev = threading.Event()
servers = []

def _pipe(src, dst):
    try:
        while True:
            data = src.recv(4096)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass

def _start_forwarder(spec):
    # Format: 127.0.0.1:listen_port:127.0.0.1:dest_port
    parts = spec.split(":")
    listen_host, listen_port, dest_host, dest_port = parts[0], int(parts[1]), parts[2], int(parts[3])
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((listen_host, listen_port))
    srv.listen(32)
    srv.settimeout(0.2)
    servers.append(srv)

    def _accept_loop():
        while not stop_ev.is_set():
            try:
                cli_sock, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            def _handle(c):
                try:
                    up = socket.create_connection((dest_host, dest_port), timeout=5.0)
                except OSError:
                    c.close()
                    return
                t1 = threading.Thread(target=_pipe, args=(c, up), daemon=True)
                t2 = threading.Thread(target=_pipe, args=(up, c), daemon=True)
                t1.start()
                t2.start()
                t1.join()
                t2.join()
                for s in (c, up):
                    try:
                        s.close()
                    except OSError:
                        pass
            threading.Thread(target=_handle, args=(cli_sock,), daemon=True).start()

    threading.Thread(target=_accept_loop, daemon=True).start()

for spec in forwards_L + forwards_R:
    _start_forwarder(spec)

env = dict(os.environ)
env["LAINTAS_HOME"] = {str(remote_home)!r}
proc = subprocess.Popen(remote_cmd or "/bin/sh", shell=True, env=env)

def _shutdown(_signum, _frame):
    stop_ev.set()
    try:
        proc.terminate()
    except OSError:
        pass

signal.signal(signal.SIGTERM, _shutdown)
signal.signal(signal.SIGHUP, _shutdown)
signal.signal(signal.SIGINT, _shutdown)

try:
    rc = proc.wait()
finally:
    stop_ev.set()
    for srv in servers:
        try:
            srv.close()
        except OSError:
            pass
sys.exit(rc)
"""
    script.write_text(code, encoding="utf-8")
    script.chmod(stat.S_IRWXU)
    return script


def _make_remote_worker_script(directory: Path, repo_root: Path) -> Path:
    """Create a real standalone remote laintas-cli worker process that links back
    over the SSH reverse tunnel without sharing any files with the controller."""
    script = directory / "remote_worker.py"
    code = f"""import os
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, {str(repo_root)!r})
import paths
home = Path(os.environ["LAINTAS_HOME"])
home.mkdir(parents=True, exist_ok=True)
paths.ROOT_HOME = home
paths.LAINTAS_HOME = home
paths.ACCOUNT_USER_ID = "ssh-test-user"
if os.environ.get("LAINTAS_INSTANCE_ID"):
    paths.PROCESS_INSTANCE_ID = os.environ["LAINTAS_INSTANCE_ID"]

import agent_loop as r
import terminal_link
import terminal_link_runtime as tlr

class _DummySession:
    def is_alive(self):
        return True
    def close(self):
        pass

r.set_terminal_persistence_enabled(False)
r.register_terminal(_DummySession(), "/bin/bash", 0, name="term0")
r.register_agent("primary", role="primary")
r.station_agent("primary", "term0")

def _fake_run_agent_loop(_deps, task, _session, _state, chat_history, **_kwargs):
    reply = "REMOTE_TASK_DONE:" + str(task)
    chat_history.append({{"role": "assistant", "content": reply}})
    return {{"success": True, "reply": reply}}

r.run_agent_loop = _fake_run_agent_loop

stop = False
def _on_sig(_signum, _frame):
    global stop
    stop = True

signal.signal(signal.SIGTERM, _on_sig)
signal.signal(signal.SIGHUP, _on_sig)
signal.signal(signal.SIGINT, _on_sig)

svc = tlr.start_service(r, {{}}, lambda: object(), lambda _msg: None)
print("REMOTE_WORKER_READY", flush=True)
while not stop and not svc.stop.is_set():
    time.sleep(0.05)
terminal_link.stop_service()
"""
    script.write_text(code, encoding="utf-8")
    script.chmod(stat.S_IRWXU)
    return script


class SshCliDualTunnelEndToEndTests(unittest.TestCase):
    def setUp(self):
        terminal_link.stop_service()
        r.close_all_agents()
        r.close_all_terminals()

        self._tmp = tempfile.TemporaryDirectory(prefix="laintas-ssh-cli-test-")
        self.tmp_dir = Path(self._tmp.name)
        self.ctrl_home = self.tmp_dir / "ctrl_home"
        self.remote_home = self.tmp_dir / "remote_home"
        self.ctrl_home.mkdir()
        self.remote_home.mkdir()
        self.bin_dir = self.tmp_dir / "bin"
        self.bin_dir.mkdir()

        repo_root = Path(__file__).resolve().parent.parent
        _make_dual_tunnel_fake_ssh(self.bin_dir, self.remote_home)
        self.worker_script = _make_remote_worker_script(self.tmp_dir, repo_root)
        self.remote_cli_cmd = f"{sys.executable} {self.worker_script}"

        self._orig_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{self.bin_dir}:{self._orig_path}"

        self._orig_root_home = paths.ROOT_HOME
        self._orig_laintas_home = paths.LAINTAS_HOME
        self._orig_account_uid = paths.ACCOUNT_USER_ID
        self._orig_proc_id = paths.PROCESS_INSTANCE_ID
        self._orig_term_dir = tp.TERMINALS_DIR
        self._orig_persist = r.terminal_persistence_enabled()

        paths.ROOT_HOME = self.ctrl_home
        paths.LAINTAS_HOME = self.ctrl_home
        paths.ACCOUNT_USER_ID = "ssh-test-user"
        paths.PROCESS_INSTANCE_ID = "ctrl-ssh-test-1"
        tp.TERMINALS_DIR = self.ctrl_home / "terminals"
        r.set_terminal_persistence_enabled(True)

        self.term0 = cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)
        self.term0.start()
        r.register_terminal(self.term0, "/bin/bash", 0, name="term0")
        r.register_agent("primary", role="primary")
        r.station_agent("primary", "term0")

        self.service = tlr.start_service(r, {}, lambda: object(), lambda _msg: None)

    def tearDown(self):
        try:
            terminal_link.stop_service()
        finally:
            r.close_all_agents()
            r.close_all_terminals()
            r.set_terminal_persistence_enabled(self._orig_persist)
            tp.TERMINALS_DIR = self._orig_term_dir
            paths.ROOT_HOME = self._orig_root_home
            paths.LAINTAS_HOME = self._orig_laintas_home
            paths.ACCOUNT_USER_ID = self._orig_account_uid
            paths.PROCESS_INSTANCE_ID = self._orig_proc_id
            os.environ["PATH"] = self._orig_path
            self._tmp.cleanup()

    def _wait_linked(self, alias: str, timeout: float = 8.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if alias in self.service.children and r.get_agent(f"{alias}/primary") is not None:
                return
            time.sleep(0.05)
        term = r.get_terminal(alias)
        out = term.session.full_output if term and term.session else ""
        self.fail(f"Remote SSH CLI '{alias}' did not link within {timeout}s. Output:\n{out}")

    def test_cli_ssh_cli_dual_tunnel_link_assign_persist_restore_and_terminate(self):
        with mock.patch.object(cli, "console"):
            cli._cmd_term([
                "/term", "prod", "--ssh", "ops@remote.example.com", "--cli",
                "--remote-cli", self.remote_cli_cmd,
            ], None, None)

        info = r.get_terminal("prod")
        self.assertIsNotNone(info)
        self.assertEqual(info.kind, "ssh_cli")
        self.assertEqual(info.ssh_target, "ops@remote.example.com")
        self.assertEqual(info.ssh_remote_cli, self.remote_cli_cmd)
        self.assertEqual(info.command, "ssh-cli:ops@remote.example.com")

        # 1. Remote worker links back over -R tunnel with ZERO shared endpoint files!
        self._wait_linked("prod")
        info = r.get_terminal("prod")
        self.assertIsInstance(info.session, tlr.LinkedTerminal)
        self.assertIsNotNone(info.session.underlying)
        child_ref = self.service.children["prod"]["target"]
        worker_file = self.service.transport.root / (child_ref[6:] + ".json")
        self.assertFalse(worker_file.exists(), "Worker endpoint must NOT exist in controller filesystem")
        self.assertIn(child_ref, self.service.transport._direct_peers)
        peer = self.service.transport.record(child_ref)
        self.assertNotEqual(peer["local_secret"], self.service.transport.secret)
        for secret in (peer["secret"], peer["local_secret"], self.service.transport.secret):
            self.assertNotIn(secret, info.session.underlying.command)
            self.assertNotIn(secret, info.session.underlying.full_output)

        # 2. Controller polls remote status over -L tunnel
        self.service.tick()
        self.assertTrue(info.session.online)

        # 3. Controller delegates a task to remote worker over -L tunnel and harvests result
        from types import SimpleNamespace
        remote_primary = r.get_agent("prod/primary")
        self.assertIsNotNone(remote_primary)
        req = SimpleNamespace(
            owner_id="primary",
            session_id="sess-ssh-1",
            run_id="run-ssh-1",
            request_id="req-ssh-1",
            task="check cluster health",
        )
        self.service.assign(remote_primary, req, [])
        deadline = time.monotonic() + 6.0
        while time.monotonic() < deadline and not remote_primary.assignment_history:
            self.service.tick()
            time.sleep(0.05)
        self.assertTrue(remote_primary.assignment_history, "Expected remote delegated job to complete")
        self.assertEqual(
            remote_primary.assignment_history[-1]["result"],
            "REMOTE_TASK_DONE:check cluster health",
        )

        # 4. Persistence record preserves kind=ssh_cli and ssh_remote_cli
        records = tp.load_all()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["kind"], "ssh_cli")
        self.assertEqual(records[0]["ssh_target"], "ops@remote.example.com")
        self.assertEqual(records[0]["ssh_remote_cli"], self.remote_cli_cmd)

        # 5. /terminate releases the remote link, cleans direct peer, and kills ssh child
        ssh_proc = info.session.underlying
        with mock.patch.object(cli, "console"):
            cli._cmd_terminate(["/terminate", "prod"])
        self.assertIsNone(r.get_terminal("prod"))
        self.assertNotIn("prod", self.service.children)
        self.assertNotIn(child_ref, self.service.transport._direct_peers)
        self.assertFalse(ssh_proc.is_alive())

        # 6. Restore persisted ssh_cli terminal and verify automatic relink
        tp.save_all(records)
        restored = r.restore_persisted_terminals(
            lambda rec: cli._create_restored_terminal_session(rec, None))
        self.assertEqual(restored, ["prod"])
        self._wait_linked("prod")
        self.assertEqual(r.get_terminal("prod").kind, "ssh_cli")
        self.service.release("prod")
        r.unregister_terminal("prod")

    def test_cli_ssh_cli_alias_and_flag_validation(self):
        with mock.patch.object(cli, "console") as con:
            cli._cmd_term(["/term", "bad1", "--ssh-cli", "ops@host", "--shell"], None, None)
            self.assertIsNone(r.get_terminal("bad1"))
            cli._cmd_term(["/term", "bad2", "--ssh", "ops@host", "--ssh-cli", "ops@host"], None, None)
            self.assertIsNone(r.get_terminal("bad2"))
            cli._cmd_term(["/term", "bad3", "--ssh", "ops@host", "--remote-cli", "laintas-cli"], None, None)
            self.assertIsNone(r.get_terminal("bad3"))
            self.assertTrue(con.print.called)

            cli._cmd_term([
                "/term", "prod2", "--ssh-cli", "ops@remote2.example.com",
                "--remote-cli", self.remote_cli_cmd,
            ], None, None)
        self._wait_linked("prod2")
        self.assertEqual(r.get_terminal("prod2").kind, "ssh_cli")
        self.service.release("prod2")
        r.unregister_terminal("prod2")

    def test_tool_and_bridge_create_ssh_cli_over_dual_tunnel(self):
        deps = mock.Mock(SubTerminalSession=cli.SubTerminalSession)
        ctx = tools_mod.ToolCtx(
            cwd=os.getcwd(), state={}, depth=0, agent_id="primary",
            deps=deps,
            get_terminal=r.get_terminal,
            get_all_terminals=r.get_all_terminals,
            register_terminal=r.register_terminal,
            unregister_terminal=r.unregister_terminal,
            get_agent=r.get_agent,
        )
        res = tools_mod._bi_terminal_create(
            {
                "name": "tcli",
                "ssh": "ops@tool.example.com",
                "ssh_cli": True,
                "ssh_remote_cli": self.remote_cli_cmd,
            },
            ctx,
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "ssh_cli")
        self._wait_linked("tcli")
        listed = tools_mod._bi_terminal_list({}, ctx)
        self.assertIn("[ssh-cli: ops@tool.example.com]", listed["result"])
        self.service.release("tcli")
        r.unregister_terminal("tcli")

        status, body = app_host_bridge.create_host_terminal({
            "name": "bcli",
            "kind": "ssh_cli",
            "ssh_target": "ops@bridge.example.com",
            "ssh_remote_cli": self.remote_cli_cmd,
        })
        self.assertEqual(status, 200, body)
        self.assertEqual(body["terminal"]["kind"], "ssh_cli")
        self.assertEqual(body["terminal"]["ssh_remote_cli"], self.remote_cli_cmd)
        self._wait_linked("bcli")
        roster = app_host_bridge._roster_payload()
        row = next(t for t in roster["terminals"] if t["name"] == "bcli")
        self.assertEqual(row["kind"], "ssh_cli")
        self.assertEqual(row["ssh_remote_cli"], self.remote_cli_cmd)
        self.service.release("bcli")
        r.unregister_terminal("bcli")


if __name__ == "__main__":
    unittest.main()
