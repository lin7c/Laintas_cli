"""Regression tests for multi-terminal management and remote terminal fixes."""
from __future__ import annotations

import json
import os
import signal
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import account_store
import agent_loop as r
import child_registry
import helpwo_server
import json_store
import laintas_cli as cli
import local_runtime
import station_service
import terminal_link as link
import terminal_link_runtime as tlr
import terminal_persistence as tp
import tools as tools_mod


def _pid_alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", "r") as fh:
            data = fh.read()
        state = data[data.rindex(")") + 2:].split()[0]
        return state != "Z"
    except OSError:
        return False


def _ws_client_frame(payload: bytes, opcode: int = 0x2, *, fin: bool = True) -> bytes:
    mask = b"\x12\x34\x56\x78"
    header = bytearray([(0x80 if fin else 0x00) | opcode])
    n = len(payload)
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header += n.to_bytes(2, "big")
    else:
        header.append(0x80 | 127)
        header += n.to_bytes(8, "big")
    masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return bytes(header) + mask + masked


def _ws_read_server_frame(sock: socket.socket):
    def read_exact(n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                return b""
            buf += chunk
        return bytes(buf)

    head = read_exact(2)
    if len(head) < 2:
        return None
    opcode = head[0] & 0x0F
    length = head[1] & 0x7F
    if length == 126:
        length = int.from_bytes(read_exact(2), "big")
    elif length == 127:
        length = int.from_bytes(read_exact(8), "big")
    payload = read_exact(length) if length else b""
    return opcode, payload


class LinkedTerminalLifecycleTests(unittest.TestCase):
    def setUp(self):
        r.close_all_agents()
        r.close_all_terminals()
        self.term0 = cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)
        self.term0.start()
        r.register_terminal(self.term0, "/bin/bash", 0, name="term0")
        r.register_agent("primary", role="primary")
        r.station_agent("primary", "term0")
        self._tmp = tempfile.TemporaryDirectory(prefix="laintas-link-fix-")
        self.adapter = tlr.Adapter(r, {"userId": "u1"}, lambda: None, lambda _m: None)
        self.transport = link.LocalTransport(
            Path(self._tmp.name), "ctrl", "u1", lambda *a: self.svc.dispatch(*a))
        self.svc = link.Service(self.adapter, self.transport, "u1")
        link._service = self.svc
        self.transport.start()

    def tearDown(self):
        link.stop_service()
        r.close_all_agents()
        r.close_all_terminals()
        self._tmp.cleanup()

    def _attach_local_child(self, name: str, cmd: str = "sleep 60"):
        sub = cli.SubTerminalSession(cmd, use_tmux=False)
        sub.start()
        time.sleep(0.1)
        _inst, inv = self.svc.prepare_created(name, "primary")
        r.register_terminal(
            sub, "laintas-cli", 0, name=name, parent_terminal="term0",
            kind="nested_cli", link_creation_id=inv["id"])
        self.adapter.import_child(inv, [{"id": "primary", "primary": True, "tools": ["fs.read"]}])
        self.svc.children[name] = inv
        self.svc.pending.pop(inv["id"], None)
        return sub, inv

    def test_slash_terminate_stops_locally_created_linked_subterminal_in_one_step(self):
        sub, _inv = self._attach_local_child("foo")
        pid = sub._pty.pid
        with mock.patch.object(cli, "console"):
            cli._cmd_terminate(["/terminate", "foo"])
        self.assertIsNone(r.get_terminal("foo"))
        self.assertNotIn("foo", self.svc.children)
        self.assertFalse(_pid_alive(pid))

    def test_unregister_and_tool_terminate_close_underlying_pty_without_leak(self):
        sub, _inv = self._attach_local_child("bar")
        pid = sub._pty.pid
        ctx = tools_mod.ToolCtx(
            cwd=os.getcwd(), state={}, depth=0, agent_id="primary",
            get_terminal=r.get_terminal, unregister_terminal=r.unregister_terminal)
        res = tools_mod._bi_terminal_terminate({"name": "bar"}, ctx)
        self.assertTrue(res["ok"])
        self.assertIsNone(r.get_terminal("bar"))
        self.assertFalse(_pid_alive(pid))

        # Direct unregister_terminal (e.g., /t UI or shutdown) also closes underlying PTY.
        sub2, _inv2 = self._attach_local_child("baz")
        pid2 = sub2._pty.pid
        self.assertTrue(r.unregister_terminal("baz"))
        self.assertFalse(_pid_alive(pid2))

    def test_station_close_terminal_stops_locally_created_linked_subterminal(self):
        sub, _inv = self._attach_local_child("stchild")
        pid = sub._pty.pid
        term = r.get_terminal("stchild")
        svc = station_service.service_for(r)
        impact = svc.terminal_impact("stchild")
        res = svc.close_terminal(
            "stchild", "primary",
            expected_created_at=term.created_at, expected_impact=impact)
        self.assertTrue(res.ok, res.message)
        self.assertIsNone(r.get_terminal("stchild"))
        self.assertFalse(_pid_alive(pid))

    def test_external_adopted_terminal_is_released_without_local_kill(self):
        inv = {"id": "ext1", "alias": "ext", "owner": "primary", "target": "local:other", "token": "t" * 64}
        self.adapter.import_child(inv, [{"id": "primary", "primary": True, "tools": ["fs.read"]}])
        self.svc.children["ext"] = inv
        ctx = tools_mod.ToolCtx(
            cwd=os.getcwd(), state={}, depth=0, agent_id="primary",
            get_terminal=r.get_terminal, unregister_terminal=r.unregister_terminal)
        with mock.patch.object(self.svc, "release", wraps=self.svc.release) as rel:
            res = tools_mod._bi_terminal_terminate({"name": "ext"}, ctx)
        self.assertTrue(res["ok"])
        self.assertIn("Released", res["result"])
        rel.assert_called_once_with("ext")
        self.assertIsNone(r.get_terminal("ext"))

    def test_linked_terminal_exposes_underlying_output_and_liveness(self):
        sub, _inv = self._attach_local_child("echochild", cmd="echo LINKED_VISIBLE_OK; sleep 30")
        deadline = time.monotonic() + 3.0
        term = r.get_terminal("echochild")
        while time.monotonic() < deadline and "LINKED_VISIBLE_OK" not in term.session.full_output:
            term.session.read_output(timeout=0.05)
        self.assertIn("LINKED_VISIBLE_OK", term.session.full_output)
        self.assertGreater(term.session.output_total, 0)
        self.assertTrue(term.session.is_alive())
        sub.close()
        self.assertFalse(term.session.is_alive())


class ProcessGroupAndTerm0ProtectionTests(unittest.TestCase):
    def tearDown(self):
        r.close_all_agents()
        r.close_all_terminals()

    def test_interactive_session_close_kills_descendants_and_unregisters(self):
        with tempfile.TemporaryDirectory(prefix="laintas-pg-") as tmp:
            pidfile = Path(tmp) / "child.pid"
            sess = cli.SubTerminalSession(
                f"trap '' HUP; sleep 60 & echo $! > {pidfile}; wait", use_tmux=False)
            sess.start()
            leader_pid = sess._pty.pid
            deadline = time.monotonic() + 3.0
            child_pid = None
            while time.monotonic() < deadline:
                if pidfile.exists() and pidfile.read_text().strip().isdigit():
                    child_pid = int(pidfile.read_text().strip())
                    break
                time.sleep(0.05)
            self.assertIsNotNone(child_pid)
            self.assertTrue(_pid_alive(child_pid))
            sess.close()
            time.sleep(0.1)
            self.assertFalse(_pid_alive(leader_pid))
            self.assertFalse(_pid_alive(child_pid))
            self.assertNotIn(leader_pid, child_registry.owned())

    def test_trigger_scanner_never_unregisters_term0_or_destroys_children(self):
        r.close_all_agents()
        r.close_all_terminals()
        old_interval = r.get_runtime_config("trigger_scan_interval")
        r.set_runtime_config("trigger_scan_interval", 0.05)
        try:
            term0 = cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)
            term0.start()
            r.register_terminal(term0, "/bin/bash", 0, name="term0")
            worker = cli.SubTerminalSession("sleep 30", use_tmux=False)
            worker.start()
            r.register_terminal(worker, "sleep 30", 0, name="keepalive", parent_terminal="term0")

            term0.send_keys("exit\n")
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and term0.is_alive():
                time.sleep(0.05)
            time.sleep(0.25)  # allow multiple trigger scanner sweeps

            self.assertIsNotNone(r.get_terminal("term0"))
            self.assertIsNotNone(r.get_terminal("keepalive"))
            self.assertTrue(worker.is_alive())
        finally:
            r.set_runtime_config("trigger_scan_interval", old_interval)
            r.close_all_terminals()


class OutputCursorSnapshotAndPersistenceTests(unittest.TestCase):
    def tearDown(self):
        r.close_all_agents()
        r.close_all_terminals()

    def test_terminal_read_survives_ring_buffer_eviction_over_512kb(self):
        r.close_all_terminals()
        term0 = cli.InteractiveSession("/bin/bash", timeout=0, stream_output=False, persistent=True)
        term0.start()
        r.register_terminal(term0, "/bin/bash", 0, name="term0")
        sub = cli.SubTerminalSession("bash", use_tmux=False)
        sub.start()
        r.register_terminal(sub, "bash", 0, name="noisy", parent_terminal="term0")

        sub.send_keys("python3 -c 'for i in range(600): print(f\"FILL_{i:04d}_\" + \"X\"*1000)'\n")
        deadline = time.monotonic() + 8.0
        while time.monotonic() < deadline:
            sub.read_output(timeout=0.05)
            if sub._pty._output_dropped > 0 and "FILL_0599_" in sub.raw_output:
                break
        for _ in range(10):
            if not sub.read_output(timeout=0.05):
                break
        self.assertGreater(sub._pty._output_dropped, 0)

        ctx = tools_mod.ToolCtx(
            cwd=os.getcwd(), state={}, depth=0, agent_id="primary",
            get_terminal=r.get_terminal)
        first = tools_mod._bi_terminal_read({"name": "noisy"}, ctx)
        self.assertTrue(first["ok"])

        sub.send_keys("python3 -c 'for i in range(16): print(f\"POST_EVICT_{i:02d}_\" + \"Y\"*1000)'\n")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            sub.read_output(timeout=0.05)
            if "POST_EVICT_15_" in sub.raw_output:
                break
        second = tools_mod._bi_terminal_read({"name": "noisy"}, ctx)
        self.assertTrue(second["ok"])
        self.assertIn("POST_EVICT_15_", second["new_output"])

    def test_terminals_snapshot_keeps_updating_after_buffer_lines_cap(self):
        r.close_all_terminals()
        old_cap = r.get_runtime_config("terminal_buffer_lines")
        r.set_runtime_config("terminal_buffer_lines", 50)
        try:
            t0 = mock.Mock(command="bash", full_output="")
            t0.is_alive.return_value = True
            r.register_terminal(t0, "bash", 0, name="term0")

            sub = mock.Mock(command="tail -f app.log")
            sub.is_alive.return_value = True
            sub.full_output = "\n".join(f"line-{i}" for i in range(60))
            r.register_terminal(sub, "tail -f app.log", 0, name="logs", parent_terminal="term0")

            state = {}
            snap1 = r.get_terminals_snapshot(state)
            self.assertIn("line-59", snap1)
            self.assertEqual(r.get_terminals_snapshot(state), "")

            sub.full_output += "\n" + "\n".join(f"FRESH_ERR_{i}" for i in range(10))
            snap2 = r.get_terminals_snapshot(state)
            self.assertIn("FRESH_ERR_9", snap2)
        finally:
            r.set_runtime_config("terminal_buffer_lines", old_cap)

    def test_rename_persists_children_and_restore_preserves_custom_shell_command(self):
        r.close_all_terminals()
        orig_dir = tp.TERMINALS_DIR
        orig_enabled = r.terminal_persistence_enabled()
        with tempfile.TemporaryDirectory(prefix="laintas-persist-fix-") as tmp:
            tp.TERMINALS_DIR = Path(tmp)
            r.set_terminal_persistence_enabled(True)
            try:
                t0 = mock.Mock(command="bash", full_output=""); t0.is_alive.return_value = True
                p1 = mock.Mock(command="bash", full_output=""); p1.is_alive.return_value = True
                c1 = mock.Mock(command="bash", full_output=""); c1.is_alive.return_value = True
                r.register_terminal(t0, "bash", 0, name="term0")
                r.register_terminal(p1, "bash", 0, name="parentA", parent_terminal="term0")
                r.register_terminal(c1, "bash", 0, name="childA", parent_terminal="parentA")
                self.assertTrue(r.rename_terminal("parentA", "parentB"))

                on_disk = {rec["name"]: rec for rec in tp.load_all()}
                self.assertEqual(on_disk["childA"]["parent_terminal"], "parentB")

                restored = cli._create_restored_terminal_session({
                    "name": "custom_worker",
                    "kind": "shell",
                    "command": "echo RESTORED_CUSTOM_OK; pwd; sleep 3",
                    "last_cwd": tmp,
                })
                try:
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline and "RESTORED_CUSTOM_OK" not in restored.full_output:
                        restored.read_output(timeout=0.05)
                    self.assertIn("RESTORED_CUSTOM_OK", restored.full_output)
                    self.assertIn(os.path.realpath(tmp), restored.full_output)
                finally:
                    restored.close()
            finally:
                r.set_terminal_persistence_enabled(orig_enabled)
                tp.TERMINALS_DIR = orig_dir

    def test_tool_terminal_create_rejects_invalid_names(self):
        ctx = tools_mod.ToolCtx(
            cwd=os.getcwd(), state={}, depth=0, agent_id="primary",
            deps=mock.Mock(), get_terminal=r.get_terminal,
            register_terminal=r.register_terminal)
        for bad in ("bad name", "a/b", "term0", "TERM0"):
            res = tools_mod._bi_terminal_create({"name": bad}, ctx)
            self.assertFalse(res["ok"], f"Expected failure for {bad!r}")


class RemoteAndLocalRuntimeTests(unittest.TestCase):
    def tearDown(self):
        local_runtime.shutdown()

    def test_local_terminal_single_close_master_fd_and_fragmented_ws_reassembly(self):
        with tempfile.TemporaryDirectory(prefix="laintas-ws-fix-") as tmp:
            term, resumed, err = local_runtime.open_terminal("ws-fix-1", tmp, 80, 24)
            self.assertIsNotNone(term)
            self.assertFalse(resumed)
            self.assertEqual(err, "")
            s_srv, s_cli = socket.socketpair()
            t = threading.Thread(target=local_runtime.serve_terminal, args=(term, s_srv, False), daemon=True)
            t.start()
            try:
                s_cli.settimeout(3.0)
                op, payload = _ws_read_server_frame(s_cli)
                self.assertEqual(op, 0x1)
                self.assertEqual(json.loads(payload.decode())["t"], "open")

                # Send a fragmented RFC 6455 binary command with an interleaved ping!
                s_cli.sendall(_ws_client_frame(b"echo FRAG_", opcode=0x2, fin=False))
                s_cli.sendall(_ws_client_frame(b"ping-mid", opcode=0x9, fin=True))
                s_cli.sendall(_ws_client_frame(b"REASSEMBLED_OK\n", opcode=0x0, fin=True))

                collected = b""
                saw_pong = False
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline and (b"FRAG_REASSEMBLED_OK" not in collected or not saw_pong):
                    op, payload = _ws_read_server_frame(s_cli)
                    if op == 0xA and payload == b"ping-mid":
                        saw_pong = True
                    elif op == 0x2:
                        collected += payload
                self.assertTrue(saw_pong)
                self.assertIn(b"FRAG_REASSEMBLED_OK", collected)

                # Verify master_fd is closed AT MOST ONCE across terminate() + _finish().
                target_fd = term.master_fd
                closed_fds = []
                orig_close = os.close

                def tracking_close(fd):
                    if fd == target_fd:
                        closed_fds.append(fd)
                    return orig_close(fd)

                with mock.patch("os.close", side_effect=tracking_close):
                    s_cli.sendall(_ws_client_frame(json.dumps({"t": "terminate"}).encode(), opcode=0x1))
                    t.join(timeout=3.0)
                    term._reader.join(timeout=3.0)
                self.assertEqual(len(closed_fds), 1, f"Expected single close, got {closed_fds}")
            finally:
                s_srv.close()
                s_cli.close()

    def test_terminal_link_same_process_handshake_throttle_cache_and_parallel_close(self):
        class MinAdapter:
            def __init__(self): self.terms = set()
            def manager_exists(self, _): return True
            def has_terminal(self, n): return n in self.terms
            def has_child_terminals(self): return bool(self.terms)
            def idle(self): return True
            def inventory(self): return [{"id": "primary", "primary": True, "tools": ["fs.read"]}]
            def import_child(self, inv, _): self.terms.add(inv["alias"])
            def remove_child(self, ch): self.terms.discard(ch["alias"])
            def enter_child(self, _): pass
            def leave_child(self): pass
            def notice(self, _): pass
            def jobs(self, _): return []
            def cancel_owned(self, _): pass
            def sync(self, *_): pass
            def offline(self, *_): pass
            def close(self): pass

        with tempfile.TemporaryDirectory(prefix="laintas-link-perf-") as tmp:
            root = Path(tmp)
            writes = [0]
            orig_save = json_store.save_json_atomic

            def counting_save(*a, **kw):
                writes[0] += 1
                return orig_save(*a, **kw)

            with mock.patch.object(json_store, "save_json_atomic", side_effect=counting_save):
                t_ctrl = link.LocalTransport(root, "ctrl", "u1", lambda *a: s_ctrl.dispatch(*a))
                s_ctrl = link.Service(MinAdapter(), t_ctrl, "u1")
                t_work = link.LocalTransport(root, "work", "u1", lambda *a: s_work.dispatch(*a))
                s_work = link.Service(MinAdapter(), t_work, "u1")
                # Lazy poller: not allocated until needed.
                self.assertIsNone(s_ctrl._poller)
                s_ctrl.start()
                s_work.start()
                try:
                    # Previously deadlocked in-process because adopt() held account_store._runtime_lock across HTTP!
                    inv = s_ctrl.adopt("local:work", "w1", "primary")
                    self.assertTrue(inv)
                    res = s_work.accept(inv)
                    self.assertEqual(res["alias"], "w1")

                    # Disk publish is throttled to PUBLISH_INTERVAL (5s), not 1s!
                    w0 = writes[0]
                    time.sleep(2.2)
                    self.assertEqual(writes[0] - w0, 0, "Idle publish should not rewrite disk every second")

                    # Parallel fast shutdown with 2 hung peers finishes well under 4s (not 16s).
                    hung_socks = []
                    for idx in range(2):
                        hs = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        hs.bind(("127.0.0.1", 0))
                        hs.listen(5)
                        hung_socks.append(hs)
                        ep = root / "terminal-endpoints" / f"hung{idx}.json"
                        orig_save(ep, {
                            "ref": f"local:hung{idx}", "pid": os.getpid(), "user_id": "u1",
                            "port": hs.getsockname()[1], "secret": "a" * 64, "updated": time.time(),
                        }, mode=0o600)
                        s_ctrl.children[f"h{idx}"] = {
                            "id": f"id{idx}", "token": "b" * 64, "alias": f"h{idx}",
                            "target": f"local:hung{idx}", "owner": "primary",
                        }
                    t0 = time.monotonic()
                    s_ctrl.close()
                    elapsed = time.monotonic() - t0
                    for hs in hung_socks:
                        hs.close()
                    self.assertLess(elapsed, 4.5, f"Parallel close took too long: {elapsed:.2f}s")
                finally:
                    s_work.close()

    def test_agent_registry_term_new_checks_level_and_no_term_rpc_mismatch(self):
        reg = cli.AgentRegistry()
        reg.register({"userId": "u1"})
        pushed = []
        reg._push_final = lambda req_id, status, msg, meta=None: pushed.append((req_id, status, msg))
        try:
            with mock.patch.object(link, "_service", mock.Mock(parent={"id": "ctrl"})):
                reg._handle_term_new("req-1", {"name": "child1"})
            self.assertEqual(pushed[-1][1], "fail")
            self.assertIn("third terminal level", pushed[-1][2])
        finally:
            reg.unregister()

    def test_handle_chat_rejects_nested_proxy_and_handles_missing_primary(self):
        r.close_all_agents()
        proxy = r.register_agent("notes/primary", depth=1, role="deployed")
        proxy.remote_terminal = "notes"
        proxy.remote_agent = "primary"
        reg = cli.AgentRegistry()
        reg.register({"userId": "u1"})
        pushed = []
        reg._push_final = lambda req_id, status, msg, meta=None: pushed.append((req_id, status, msg))
        try:
            reg._handle_chat("r-proxy", {"message": "hi", "agent_id": "notes/primary"}, None, lambda: [])
            self.assertEqual(pushed[-1][1], "fail")
            self.assertIn("CLI terminal", pushed[-1][2])

            with mock.patch.object(cli, "get_agent", return_value=None), \
                    mock.patch.object(cli, "run_agent_loop",
                                      return_value={"success": True, "msg": "fallback-ok"}) as loop, \
                    mock.patch.object(cli, "console"):
                reg._handle_chat("r-miss", {"message": "hello"}, lambda: {}, lambda: [])
            self.assertEqual(loop.call_args.kwargs["original_input"], "hello")
            self.assertEqual(pushed[-1][1], "success")
        finally:
            reg.unregister()
            r.close_all_agents()

    def test_create_host_terminal_invalid_kind_does_not_leak_pending_invite(self):
        import app_host_bridge
        svc = mock.Mock()
        svc.parent = None
        svc.prepare_created.return_value = ("inst-1", {"id": "inv-1"})
        with mock.patch.object(link, "_service", svc), \
                mock.patch.object(link, "get_service", return_value=svc):
            status, body = app_host_bridge.create_host_terminal({"name": "demo", "kind": "bogus"})
        self.assertEqual(status, 400)
        svc.prepare_created.assert_not_called()

    def test_send_host_terminal_input_enforces_limit_lock_busy_and_literal_backslashes(self):
        import app_host_bridge
        import term_attach

        # Length limit
        status, body = app_host_bridge.send_host_terminal_input(
            {"name": "notes", "text": "x" * (app_host_bridge.MAX_TERMINAL_INPUT_CHARS + 1)})
        self.assertEqual(status, 400)

        # term0 busy guard
        busy_term = mock.Mock(kind="shell", session=mock.Mock(is_alive=lambda: True, send_keys=mock.Mock()))
        with mock.patch.object(r, "get_terminal", return_value=busy_term), \
                mock.patch.object(term_attach, "is_busy", return_value=True), \
                mock.patch.object(term_attach, "busy_message", return_value="term0 busy"):
            status, body = app_host_bridge.send_host_terminal_input({"name": "term0", "text": "ls"})
        self.assertEqual(status, 409)
        self.assertIn("busy", body["error"])

        # Literal backslashes preserved via master_fd write under command_lock
        r_fd, w_fd = os.pipe()
        try:
            lock_used = []

            class _Lock:
                def __enter__(self): lock_used.append("enter")
                def __exit__(self, *_): lock_used.append("exit")

            sess = mock.Mock(
                is_alive=lambda: True, send_keys=mock.Mock(),
                master_fd=w_fd, command_lock=_Lock(), underlying=None)
            term = mock.Mock(kind="shell", session=sess)
            with mock.patch.object(r, "get_terminal", return_value=term):
                status, _ = app_host_bridge.send_host_terminal_input(
                    {"name": "notes", "text": r'echo "a\nb"'})
            self.assertEqual(status, 200)
            self.assertEqual(lock_used, ["enter", "exit"])
            written = os.read(r_fd, 4096)
            self.assertEqual(written, b'echo "a\\nb"\r')
        finally:
            os.close(r_fd)
            os.close(w_fd)

    def test_cmd_term_explicit_cli_fails_without_link_while_default_falls_back(self):
        with mock.patch.object(link, "_service", None), \
                mock.patch.object(cli, "get_terminal", return_value=None), \
                mock.patch.object(cli, "SubTerminalSession") as sub_cls, \
                mock.patch.object(cli, "register_terminal") as reg_fn, \
                mock.patch.object(cli.console, "print") as printed:
            cli._cmd_term(["/term", "wantcli", "--cli"], None, None)
            sub_cls.assert_not_called()
            self.assertIn("--shell", str(printed.call_args))

            cli._cmd_term(["/term", "fallback"], None, None)
            sub_cls.assert_called_once_with(cli.DEFAULT_SHELL, use_tmux=False)
            reg_fn.assert_called_once()

    def test_running_app_status_line_caches_manifest_lookup_and_com_talk_uses_state_dir(self):
        import app_host
        import importlib.util
        cli._APP_STATUS_CACHE.update(at=0.0, urls={})
        fake_term = mock.Mock(kind="app", name="demo", app_name="demo",
                              session=mock.Mock(is_alive=lambda: True))
        fake_manifest = mock.Mock(app_url="http://127.0.0.1:9999")
        with mock.patch.object(cli, "_APP_LAUNCHES", {}), \
                mock.patch.object(cli, "get_all_terminals", return_value=[fake_term]), \
                mock.patch.object(app_host, "discover_manifests",
                                  return_value=({"demo": fake_manifest}, [])) as disc:
            line1 = cli._running_app_status_line()
            line2 = cli._running_app_status_line()
        self.assertIn("http://127.0.0.1:9999", line1)
        self.assertEqual(line1, line2)
        self.assertEqual(disc.call_count, 1)

        path = app_host.bundled_manifest_dir() / "com" / "server.py"
        spec = importlib.util.spec_from_file_location("com_server_audit", path)
        com_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(com_mod)
        self.assertEqual(com_mod.talk_targets_file().parent, com_mod.state_dir())


if __name__ == "__main__":
    unittest.main()
