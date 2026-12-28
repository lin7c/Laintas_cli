"""Full end-to-end integration tests wiring laintas-cli directly to Endloom.

Starts a real Endloom relay + two isolated Endloom nodes (node-a, node-b), then proves:
1. Cross-node `terminal_link.Service` adoption/accept/commit/assign/release over Endloom
   mesh (zero SSH port forwarding), including deny-by-default ACL enforcement.
2. `EndloomTerminalBackend` + `agent_loop` registration with VM seat/user management:
   single-owner stationing, scoped read-only guest seats, TTL expiry, and drop-in
   SubTerminalSession PTY compatibility across nodes.
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest
from unittest import mock

import agent_loop as r
import endloom_bridge
import terminal_backend
import terminal_link as link


ENDLOOM_BIN = Path("/root/endloom/bin/endloom")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for(fn, timeout: float = 10.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    last_err = None
    while time.monotonic() < deadline:
        try:
            val = fn()
            if val:
                return val
        except Exception as exc:
            last_err = exc
        time.sleep(interval)
    raise AssertionError(f"Condition timed out after {timeout}s (last_err={last_err})")


class _MinimalLinkAdapter:
    def __init__(self):
        self.terminals = set()
        self.starts = 0
        self.cancelled = []
        self.messages = []

    def manager_exists(self, _aid): return True
    def has_terminal(self, name): return name in self.terminals
    def has_child_terminals(self): return bool(self.terminals)
    def idle(self): return True
    def inventory(self): return [{"id": "primary", "primary": True, "tools": ["fs.read"]}]
    def import_child(self, invite, _rows): self.terminals.add(invite["alias"])
    def remove_child(self, child): self.terminals.discard(child["alias"])
    def enter_child(self, _invite): pass
    def leave_child(self): pass
    def notice(self, value): self.messages.append(value)

    def start_job(self, _relation, job_id, _payload):
        self.starts += 1
        return {"ok": True, "job_id": job_id}

    def jobs(self, _relation): return []
    def cancel_job(self, relation, job): self.cancelled.append((relation, job))
    def cancel_owned(self, relation): self.cancelled.append(relation)
    def sync(self, _child, _result): pass
    def offline(self, _child): pass
    def admitted(self, *_args): pass
    def deploy(self, _aid): return {}
    def close(self): pass


@unittest.skipUnless(ENDLOOM_BIN.is_file(), "Endloom binary not built at /root/endloom/bin/endloom")
class EndloomIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="endloom-laintas-test-")
        self.tmp = Path(self._tmp.name)
        self.procs: list[subprocess.Popen] = []

        relay_port = _free_port()
        self.relay_token = "integration-secret"
        self.relay_url = f"ws://127.0.0.1:{relay_port}/ws"

        self._spawn([
            str(ENDLOOM_BIN), "relay",
            "--listen", f"127.0.0.1:{relay_port}",
            "--token", self.relay_token,
        ])
        _wait_for(lambda: self._port_open(relay_port), timeout=6.0)

        self.sock_a = str(self.tmp / "node-a.sock")
        self.sock_b = str(self.tmp / "node-b.sock")

        self._spawn([
            str(ENDLOOM_BIN), "node", "up",
            "--name", "node-a",
            "--relay", self.relay_url,
            "--token", self.relay_token,
            "--account", "acct-laintas",
            "--state-dir", str(self.tmp / "state-a"),
            "--sock", self.sock_a,
        ])
        self._spawn([
            str(ENDLOOM_BIN), "node", "up",
            "--name", "node-b",
            "--relay", self.relay_url,
            "--token", self.relay_token,
            "--account", "acct-laintas",
            "--state-dir", str(self.tmp / "state-b"),
            "--sock", self.sock_b,
        ])

        self.cli_a = endloom_bridge.EndloomClient(self.sock_a)
        self.cli_b = endloom_bridge.EndloomClient(self.sock_b)
        _wait_for(lambda: self.cli_a.available() and self.cli_a.status().get("connected") and len(self.cli_a.peers()) >= 2)
        _wait_for(lambda: self.cli_b.available() and self.cli_b.status().get("connected") and len(self.cli_b.peers()) >= 2)

    def tearDown(self):
        r.close_all_agents()
        r.close_all_terminals()
        for p in reversed(self.procs):
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=2)
        self._tmp.cleanup()

    def _spawn(self, argv: list[str]) -> subprocess.Popen:
        p = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        return p

    @staticmethod
    def _port_open(port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            return s.connect_ex(("127.0.0.1", port)) == 0

    def test_terminal_link_over_endloom_mesh_replaces_ssh_tunnels(self):
        """Two laintas-cli terminal_link.Services adopt, assign, and release over Endloom mesh."""
        root_a = self.tmp / "cli-a"
        root_b = self.tmp / "cli-b"
        adapter_a = _MinimalLinkAdapter()
        adapter_b = _MinimalLinkAdapter()

        svc_a = None
        svc_b = None
        bridge_a = None
        bridge_b = None
        try:
            t_a = link.LocalTransport(root_a, "inst-a", "user-42", lambda *args: svc_a.dispatch(*args))
            t_b = link.LocalTransport(root_b, "inst-b", "user-42", lambda *args: svc_b.dispatch(*args))
            svc_a = link.Service(adapter_a, t_a, "user-42")
            svc_b = link.Service(adapter_b, t_b, "user-42")
            svc_a.start()
            svc_b.start()

            bridge_a = endloom_bridge.attach_endloom_mesh(svc_a, self.cli_a)
            bridge_b = endloom_bridge.attach_endloom_mesh(svc_b, self.cli_b)
            self.assertEqual(bridge_a.remote_ref, "remote:node-a")
            self.assertEqual(bridge_b.remote_ref, "remote:node-b")

            # Deny-by-default ACL must block adoption before explicit grant.
            with self.assertRaises(link.LinkError) as ctx:
                svc_a.adopt("remote:node-b", "gpu-worker", "primary")
            self.assertIn("ACL denied", str(ctx.exception))
            svc_a.release("gpu-worker")

            # Explicitly allow bidirectional link traffic between node-a and node-b.
            self.cli_b.acl_allow("node-a", "node-b", actions=["link"])
            self.cli_a.acl_allow("node-b", "node-a", actions=["link"])

            invite_id = svc_a.adopt("remote:node-b", "gpu-worker", "primary")
            self.assertIn(invite_id, svc_b.invitations)

            # Worker explicitly accepts -> commits back to controller over Endloom mesh.
            svc_b.accept(invite_id)
            self.assertIn("gpu-worker", svc_a.children)
            self.assertIsNotNone(svc_b.parent)
            self.assertEqual(svc_b.parent["parent"], "remote:node-a")

            # Dispatch delegated task + verify idempotent deduplication.
            child = svc_a.children["gpu-worker"]
            req_payload = {
                "id": child["id"],
                "token": child["token"],
                "job_id": "a" * 32,
                "agent": "primary",
                "task": "analyze repo on remote node",
                "tools": ["fs.read"],
            }
            res1 = svc_a.transport.call("remote:node-b", "assign", req_payload)
            res2 = svc_a.transport.call("remote:node-b", "assign", req_payload)
            self.assertEqual(res1["job_id"], "a" * 32)
            self.assertEqual(res2["job_id"], "a" * 32)
            self.assertEqual(adapter_b.starts, 1)

            # Clean release over mesh.
            svc_a.release("gpu-worker")
            self.assertNotIn("gpu-worker", svc_a.children)
            self.assertIsNone(svc_b.parent)
        finally:
            if bridge_a:
                bridge_a.close()
            if bridge_b:
                bridge_b.close()
            if svc_a:
                svc_a.close()
            if svc_b:
                svc_b.close()

    def test_endloom_backend_seat_stationing_and_agent_loop_registration(self):
        """EndloomTerminalBackend aligns VM seats with laintas-cli stationing + pool guests."""
        self.cli_b.acl_allow("node-a", "node-b/*", actions=["rpc", "pty", "tcp"])
        backend = terminal_backend.EndloomTerminalBackend(self.cli_a)

        # 1. Spawn a remote isolated environment on node-b with an exclusive owner seat.
        owner_sess = backend.spawn_terminal(terminal_backend.TerminalSpawnSpec(
            name="gpu-dev",
            principal="agent-primary",
            role="owner",
            driver="native",
            node="node-b",
            destroy_env_on_close=True,
        ))
        try:
            # Register directly into laintas-cli's agent_loop terminal registry!
            r.close_all_agents()
            r.close_all_terminals()
            root_term = unittest.mock.Mock(command="bash", full_output="")
            root_term.is_alive.return_value = True
            r.register_terminal(root_term, "bash", 0, name="term0")
            reg_name = r.register_terminal(
                owner_sess, owner_sess.command, 1, name="gpu-dev", parent_terminal="term0"
            )
            term_info = r.get_terminal(reg_name)
            self.assertEqual(term_info.name, "gpu-dev")
            self.assertTrue(term_info.session.is_alive())

            # 2. Enforces single-owner invariant: a second owner seat on the same VM must fail.
            with self.assertRaises(endloom_bridge.EndloomError):
                self.cli_a.create_seat("gpu-dev", "agent-intruder", role="owner", node="node-b")

            # 3. Spawn a scoped read-only guest seat (aligns with pool/subagent) with 2s TTL.
            guest_sess = backend.spawn_guest_seat(
                "gpu-dev", "agent-scout", access="ro", ttl_seconds=2, node="node-b"
            )
            self.assertEqual(guest_sess.seat_info["role"], "guest")
            self.assertEqual(guest_sess.seat_info["access"], "ro")

            # 4. Run real shell commands through both seats over the mesh.
            owner_sess.send_keys("echo OWNER_OK_$ENDLOOM_SEAT_PRINCIPAL\n")
            _wait_for(lambda: "OWNER_OK_agent-primary" in (owner_sess.read_output(timeout=0.1) or owner_sess.full_output))

            guest_sess.send_keys("echo GUEST_OK_$ENDLOOM_SEAT_ACCESS\n")
            _wait_for(lambda: "GUEST_OK_ro" in (guest_sess.read_output(timeout=0.1) or guest_sess.full_output))

            # Verify SubTerminalSession-compatible output_total / output_from properties.
            self.assertGreater(owner_sess.output_total, 0)
            self.assertIn("OWNER_OK_agent-primary", owner_sess.output_from(0))

            # 5. Guest seat TTL automatically expires and is reaped while owner stays alive.
            _wait_for(lambda: len(self.cli_a.list_seats("gpu-dev", node="node-b")) == 1, timeout=5.0)
            self.assertTrue(owner_sess.is_alive())
        finally:
            owner_sess.close()
            r.close_all_terminals()

    def test_laintas_relay_credential_isolation(self):
        """Laintas Capability JWTs are only ever minted for exact official relay/endloom.laintas.com URLs."""
        self.assertTrue(endloom_bridge.is_official_laintas_relay_url("wss://relay.laintas.com/ws"))
        self.assertTrue(endloom_bridge.is_official_laintas_relay_url("wss://us.relay.laintas.com/ws"))
        self.assertTrue(endloom_bridge.is_official_laintas_relay_url("wss://endloom.laintas.com/ws"))
        self.assertTrue(endloom_bridge.is_official_laintas_relay_url("wss://eu.endloom.laintas.com/ws"))
        for bad in (
            "ws://relay.laintas.com/ws",
            "ws://endloom.laintas.com/ws",
            "wss://relay.laintas.com:8443/ws",
            "wss://endloom.laintas.com:8443/ws",
            "wss://evil@endloom.laintas.com/ws",
            "wss://endloom.laintas.com.evil.com/ws",
            "ws://127.0.0.1:7780/ws",
        ):
            self.assertFalse(endloom_bridge.is_official_laintas_relay_url(bad), bad)
            with self.assertRaises(endloom_bridge.EndloomError):
                endloom_bridge.mint_laintas_relay_capability("sess-tok", bad)

    def test_cli_cmd_term_endloom_persist_restore_and_terminate(self):
        """Full /term --endloom lifecycle: create -> UTF-8 I/O -> serialize -> restart restore -> /terminate cleanup."""
        import laintas_cli
        import terminal_persistence as tp

        self.cli_b.acl_allow("node-a", "node-b/*", actions=["rpc", "pty", "tcp"])
        r.close_all_agents()
        r.close_all_terminals()
        root_term = mock.Mock(command="bash", full_output="")
        root_term.is_alive.return_value = True
        r.register_terminal(root_term, "bash", 0, name="term0")
        r.register_agent("primary", role="primary")

        with mock.patch.dict(os.environ, {"ENDLOOM_SOCK": self.sock_a}):
            laintas_cli._cmd_term(
                ["/term", "gpu-box", "--endloom", "--on", "node-b", "--driver", "native"],
                None,
                root_term,
            )
            term = r.get_terminal("gpu-box")
            self.assertIsNotNone(term)
            self.assertEqual(term.kind, tp.KIND_ENDLOOM)
            self.assertEqual(term.endloom_node, "node-b")
            self.assertEqual(term.endloom_driver, "native")

            # Verify UTF-8 + is_alive() never drops unread chunks (synced from 791391e).
            term.session.send_keys('echo "中文_ENDLOOM_OK"\n')
            _wait_for(lambda: term.session.is_alive() and "中文_ENDLOOM_OK" in term.session.full_output)
            # Calling is_alive() before read_output() must preserve buffered chunks.
            term.session.send_keys('echo "AFTER_ALIVE_CHECK"\n')
            _wait_for(lambda: term.session.is_alive() and "AFTER_ALIVE_CHECK" in term.session.full_output)
            drained = term.session.read_output(timeout=0.1)
            self.assertIn("AFTER_ALIVE_CHECK", drained + term.session.full_output)

            # Serialize for persistence across CLI restarts.
            rec = tp.serialize_terminal(term)
            self.assertIsNotNone(rec)
            self.assertEqual(rec["kind"], tp.KIND_ENDLOOM)
            self.assertEqual(rec["endloom_node"], "node-b")
            self.assertEqual(rec["endloom_env"], "gpu-box")

            # Simulate clean CLI shutdown (forget_persisted=False): revokes seat, keeps env!
            r.unregister_terminal("gpu-box", forget_persisted=False)
            self.assertIsNone(r.get_terminal("gpu-box"))
            self.assertIn("gpu-box", [e["name"] for e in self.cli_a.list_envs(node="node-b")])

            # Simulate CLI restart restore: re-attaches a fresh owner seat to the surviving env!
            restored = laintas_cli._create_restored_terminal_session(rec)
            r.register_terminal(
                restored, rec["command"], 0, name="gpu-box", parent_terminal="term0",
                kind=tp.KIND_ENDLOOM, endloom_node="node-b", endloom_env="gpu-box",
            )
            restored.send_keys("echo RESTORED_OK\n")
            _wait_for(lambda: "RESTORED_OK" in (restored.read_output(timeout=0.1) or restored.full_output))

            # Simulate explicit user /terminate (forget_persisted=True): destroys remote Endloom env!
            r.unregister_terminal("gpu-box", forget_persisted=True)
            self.assertNotIn("gpu-box", [e["name"] for e in self.cli_a.list_envs(node="node-b")])

            # Shorthand syntax: /term node-b/quick-box -> auto remote Endloom terminal!
            laintas_cli._cmd_term(["/term", "node-b/quick-box", "--driver", "native"], None, root_term)
            qt = r.get_terminal("quick-box")
            self.assertIsNotNone(qt)
            self.assertEqual(qt.kind, tp.KIND_ENDLOOM)
            self.assertEqual(qt.endloom_node, "node-b")
            r.unregister_terminal("quick-box", forget_persisted=True)
            self.assertNotIn("quick-box", [e["name"] for e in self.cli_a.list_envs(node="node-b")])

    def test_tools_and_app_bridge_endloom_integration(self):
        """terminal.create, terminal.list, agent.station (backend=endloom), and app_host_bridge work end-to-end."""
        import app_host_bridge
        import tools

        self.cli_b.acl_allow("node-a", "node-b/*", actions=["rpc", "pty", "tcp"])
        r.close_all_agents()
        r.close_all_terminals()
        root_term = mock.Mock(command="bash", full_output="")
        root_term.is_alive.return_value = True
        r.register_terminal(root_term, "bash", 0, name="term0")
        r.register_agent("primary", role="primary")
        r.register_agent("worker-1", parent_id="primary", role="pool")

        ctx = tools.ToolCtx(
            agent_id="worker-1",
            depth=0,
            cwd=str(self.tmp),
            deps=mock.Mock(),
            get_agent=r.get_agent,
            get_terminal=r.get_terminal,
            get_all_terminals=r.get_all_terminals,
            register_terminal=r.register_terminal,
            unregister_terminal=r.unregister_terminal,
            station_agent=r.station_agent,
        )

        with mock.patch.dict(os.environ, {
            "ENDLOOM_SOCK": self.sock_a,
            "LAINTAS_TERMINAL_BACKEND": "endloom",
        }):
            # 1. Tool: terminal.create on remote node-b
            created = tools._bi_terminal_create(
                {"name": "tool-vm", "endloom": True, "endloom_node": "node-b"}, ctx
            )
            self.assertTrue(created["ok"], created)
            self.assertEqual(created["kind"], "endloom")
            self.assertEqual(created["endloom_node"], "node-b")

            # 2. Tool: terminal.list displays [endloom: node-b/tool-vm ...]
            listed = tools._bi_terminal_list({}, ctx)
            self.assertTrue(listed["ok"], listed)
            self.assertIn("[endloom: node-b/tool-vm (native,owner)]", listed["result"])

            # 3. Tool: agent.station transparently provisions an Endloom owner seat for worker-1
            stationed = tools._bi_agent_station({"name": "worker-seat"}, ctx)
            self.assertTrue(stationed["ok"], stationed)
            wt = r.get_terminal("worker-seat")
            self.assertIsNotNone(wt)
            self.assertEqual(wt.kind, "endloom")
            self.assertEqual(wt.stationed_agent_id, "worker-1")
            self.assertEqual(wt.session.seat_info["principal"], "worker-1")

            # 4. Bridge API: create_host_terminal(kind="endloom")
            status, payload = app_host_bridge.create_host_terminal({
                "name": "bridge-vm",
                "kind": "endloom",
                "node": "node-b",
            })
            self.assertEqual(status, 200, payload)
            self.assertEqual(payload["terminal"]["kind"], "endloom")
            self.assertEqual(payload["terminal"]["endloom_node"], "node-b")

            # Clean up all created terminals & remote envs
            for tname in ("tool-vm", "worker-seat", "bridge-vm"):
                r.unregister_terminal(tname, forget_persisted=True)
            self.assertEqual(self.cli_a.list_envs(node="node-b"), [])

    def test_register_device_refuses_self_hosted_relay(self):
        """laintas-cli auto-registration must never send Laintas creds to self-hosted relays."""
        import endloom_bridge as eb
        with self.assertRaises(eb.EndloomError):
            eb.register_endloom_device_from_laintas(
                "sess-token-secret",
                "wss://selfhosted.example.com/ws",
            )


if __name__ == "__main__":
    unittest.main()
