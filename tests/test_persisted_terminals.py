"""Sub-terminals persist across a process-like registry reset and restore."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import agent_loop
import agent_persistence
import terminal_persistence


class _Session:
    def __init__(self, command="bash", cwd=None):
        self.command = command
        self._alive = True
        self._laintas_last_cwd = cwd
        self.closed = False

    def is_alive(self):
        return self._alive

    def close(self):
        self._alive = False
        self.closed = True


class TerminalPersistenceTests(unittest.TestCase):
    def setUp(self):
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)
        self._term_dir = mock.patch.object(
            terminal_persistence, "TERMINALS_DIR", self._dir)
        self._agents_dir = mock.patch.object(
            agent_persistence, "AGENTS_DIR", self._dir / "agents")
        self._term_dir.start()
        self._agents_dir.start()
        (self._dir / "agents").mkdir()
        agent_loop.set_terminal_persistence_enabled(True)

    def tearDown(self):
        agent_loop.set_terminal_persistence_enabled(False)
        self._term_dir.stop()
        self._agents_dir.stop()
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        self._tmp.cleanup()

    def _root(self):
        session = _Session()
        agent_loop.register_terminal(session, "bash", 0, name="term0")
        primary = agent_loop.register_agent(name="primary", role="primary")
        return session, primary

    def test_serialize_skips_term0_and_ephemeral(self):
        self._root()
        dev = _Session()
        agent_loop.register_terminal(dev, "bash", 0, name="dev",
                                     parent_terminal="term0")
        tmp = _Session()
        agent_loop.register_terminal(
            tmp, "bash", 0, name="tmp", parent_terminal="term0",
            persistent=False)
        records = []
        for info in agent_loop.get_all_terminals():
            record = terminal_persistence.serialize_terminal(info)
            if record:
                records.append(record["name"])
        self.assertEqual(records, ["dev"])

    def test_user_close_forgets_but_shutdown_keeps_record(self):
        self._root()
        agent_loop.register_terminal(
            _Session(), "bash", 0, name="dev", parent_terminal="term0")
        agent_loop.save_persisted_terminals()
        self.assertEqual(
            [r["name"] for r in terminal_persistence.load_all()], ["dev"])

        agent_loop.unregister_terminal("dev")  # user close
        self.assertEqual(terminal_persistence.load_all(), [])

        agent_loop.register_terminal(
            _Session(), "bash", 0, name="labs", parent_terminal="term0")
        agent_loop.save_persisted_terminals()
        agent_loop.close_all_terminals()  # process teardown
        self.assertEqual(
            [r["name"] for r in terminal_persistence.load_all()], ["labs"])
        self.assertIsNone(agent_loop.get_terminal("labs"))

    def test_restore_rebuilds_tree_parent_first(self):
        self._root()
        agent_loop.register_terminal(
            _Session(), "bash", 0, name="mid", parent_terminal="term0")
        agent_loop.register_terminal(
            _Session(), "bash", 0, name="leaf", parent_terminal="mid")
        info = agent_loop.get_terminal("leaf")
        info.last_cwd = "/tmp"
        info.dialog_agent_id = "primary"
        agent_loop.save_persisted_terminals()

        saved = {r["name"]: r for r in terminal_persistence.load_all()}
        self.assertEqual(saved["leaf"]["parent_terminal"], "mid")
        self.assertEqual(saved["leaf"]["last_cwd"], "/tmp")

        # Simulate a new process: drop the live registry, keep term0.
        agent_loop.set_terminal_persistence_enabled(False)
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        agent_loop.set_terminal_persistence_enabled(True)
        self._root()
        created = []

        def factory(record):
            created.append(record["name"])
            return _Session(command=record.get("command") or "bash",
                            cwd=record.get("last_cwd"))

        restored = agent_loop.restore_persisted_terminals(factory)
        self.assertEqual(created, ["mid", "leaf"])
        self.assertEqual(sorted(restored), ["leaf", "mid"])
        leaf = agent_loop.get_terminal("leaf")
        self.assertEqual(leaf.parent_terminal, "mid")
        self.assertEqual(leaf.last_cwd, "/tmp")
        self.assertEqual(leaf.dialog_agent_id, "primary")
        self.assertTrue(leaf.session.is_alive())

    def test_employee_home_and_station_reattach_after_terminal_restore(self):
        self._root()
        agent_loop.register_terminal(
            _Session(), "bash", 0, name="dev", parent_terminal="term0")
        alice = agent_loop.register_agent(
            name="alice", role="pool", parent_id="primary")
        alice.state["_persisted_employee"] = True
        alice.home_terminal = "dev"
        self.assertTrue(agent_loop.station_agent("alice", "dev"))
        agent_persistence.save_agent_state(alice)
        agent_loop.save_persisted_terminals()

        # New process: employees restore before terminals exist.
        agent_loop.set_terminal_persistence_enabled(False)
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        agent_loop.set_terminal_persistence_enabled(True)
        self._root()
        restored_ids = agent_loop.restore_persisted_employees("primary")
        self.assertIn("alice", restored_ids)
        alice = agent_loop.get_agent("alice")
        self.assertEqual(alice.state.get("_pending_home_terminal"), "dev")
        self.assertEqual(alice.state.get("_pending_station_terminal"), "dev")
        # Home was reparented because dev is not live yet.
        self.assertNotEqual(alice.home_terminal, "dev")
        self.assertIsNone(agent_loop.agent_deployment_terminal(alice))

        agent_loop.restore_persisted_terminals(
            lambda record: _Session(command="bash"))
        alice = agent_loop.get_agent("alice")
        self.assertEqual(alice.home_terminal, "dev")
        self.assertEqual(agent_loop.agent_deployment_terminal(alice), "dev")
        self.assertEqual(agent_loop.get_terminal("dev").stationed_agent_id, "alice")
        self.assertNotIn("_pending_home_terminal", alice.state)
        self.assertNotIn("_pending_station_terminal", alice.state)

    def test_infer_kinds(self):
        self.assertEqual(terminal_persistence.infer_kind("bash"), "shell")
        self.assertEqual(terminal_persistence.infer_kind("laintas-cli"), "nested_cli")
        self.assertEqual(
            terminal_persistence.infer_kind("laintas-cli app:studio"), "app")
        self.assertEqual(
            terminal_persistence.infer_app_name("laintas-cli app:studio"),
            "studio")
