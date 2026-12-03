"""Hired-employee persistence: restore on boot, pool listing, /fire."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rich.console import Console

import agent_loop
import agent_persistence
import laintas_cli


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


class RestorableIdsTests(unittest.TestCase):
    def test_skips_primary_and_subagents(self):
        records = [
            {"id": "primary", "role": "primary"},
            {"id": "conv-alias", "role": "primary"},
            {"id": "tmp", "role": "subagent"},
            {"id": "alice", "role": "pool"},
            {"id": "bob", "role": "deployed"},
        ]
        with mock.patch.object(
                agent_persistence, "list_persisted_agents", return_value=records):
            self.assertEqual(
                agent_persistence.restorable_employee_ids(),
                frozenset({"alice", "bob"}))


class RestorePersistedEmployeesTests(unittest.TestCase):
    def setUp(self):
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        self._tmp = tempfile.TemporaryDirectory()
        self._dir = Path(self._tmp.name)
        self._agents_dir = mock.patch.object(
            agent_persistence, "AGENTS_DIR", self._dir)
        self._agents_dir.start()

    def tearDown(self):
        self._agents_dir.stop()
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        self._tmp.cleanup()

    def _session(self):
        session = mock.Mock()
        session.is_alive.return_value = True
        return session

    def test_hired_employee_returns_after_registry_reset(self):
        agent_loop.register_agent(name="primary", role="primary")
        alice = agent_loop.register_agent(
            name="alice", role="pool", parent_id="primary")
        alice.state["_persisted_employee"] = True
        alice.profile.title = "Reviewer"
        alice.profile.prompt = "review carefully"
        alice.home_terminal = "term0"
        alice.deployment_terminal = "worker"
        alice.stationed_terminal = "worker"
        alice.role = "deployed"
        alice.base_model = "model-x"
        self.assertTrue(agent_persistence.save_agent_state(alice))

        agent_loop.close_all_agents()
        self.assertIsNone(agent_loop.get_agent("alice"))

        primary = agent_loop.register_agent(name="primary", role="primary")
        restored = agent_loop.restore_persisted_employees(primary.id)
        self.assertEqual(restored, ["alice"])
        live = agent_loop.get_agent("alice")
        self.assertIsNotNone(live)
        self.assertEqual(live.parent_id, "primary")
        self.assertEqual(live.profile.title, "Reviewer")
        self.assertEqual(live.profile.prompt, "review carefully")
        self.assertEqual(live.base_model, "model-x")
        self.assertTrue(live.state.get("_persisted_employee"))
        # Stale shell leases are not re-granted; the home terminal is gone
        # in this fresh process, so membership falls back to the root scope.
        self.assertIsNone(agent_loop.agent_deployment_terminal(live))
        self.assertEqual(live.role, "pool")
        self.assertEqual(live.home_terminal, "term0")

    def test_already_registered_ids_are_left_alone(self):
        agent_loop.register_agent(name="primary", role="primary")
        scout = agent_loop.register_agent(
            name="scout", role="pool", parent_id="primary")
        scout.profile.prompt = "in-process prompt"
        scout.state["_persisted_employee"] = True
        # A disk copy exists but must not replace the live object.
        disk = agent_loop.register_agent(name="scratch", role="pool")
        disk.id = "scout"  # not how register works; save a scout file another way
        agent_loop.unregister_agent("scratch", delete_persisted=True)
        payload = {
            "id": "scout",
            "name": "scout",
            "role": "pool",
            "parent_id": "primary",
            "state": {"_persisted_employee": True},
            "profile": {"title": "from-disk", "prompt": "from disk"},
            "chat_history": [],
        }
        agent_persistence.save_agent_state  # keep import used
        (self._dir / "scout.json").write_text(
            __import__("json").dumps({
                "schema_version": 2,
                "id": "scout",
                "name": "scout",
                "role": "pool",
                "parent_id": "primary",
                "state": {"_persisted_employee": True},
                "profile": {"title": "from-disk", "prompt": "from disk"},
                "chat_history": [],
            })
        )
        restored = agent_loop.restore_persisted_employees("primary")
        self.assertEqual(restored, [])
        self.assertIs(agent_loop.get_agent("scout"), scout)
        self.assertEqual(scout.profile.prompt, "in-process prompt")

    def test_parent_is_restored_before_child(self):
        agent_loop.register_agent(name="primary", role="primary")
        lead = agent_loop.register_agent(
            name="lead", role="pool", parent_id="primary")
        lead.state["_persisted_employee"] = True
        helper = agent_loop.register_agent(
            name="helper", role="pool", parent_id="lead")
        helper.state["_persisted_employee"] = True
        self.assertTrue(agent_persistence.save_agent_state(lead))
        self.assertTrue(agent_persistence.save_agent_state(helper))
        agent_loop.close_all_agents()
        primary = agent_loop.register_agent(name="primary", role="primary")
        restored = agent_loop.restore_persisted_employees(primary.id)
        self.assertEqual(set(restored), {"lead", "helper"})
        self.assertEqual(agent_loop.get_agent("lead").parent_id, "primary")
        self.assertEqual(agent_loop.get_agent("helper").parent_id, "lead")
        self.assertIn("helper", agent_loop.get_agent("lead").child_ids)


class PoolListingTests(unittest.TestCase):
    def setUp(self):
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()

    def tearDown(self):
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()

    def test_hired_employee_with_home_terminal_is_in_the_pool(self):
        session = mock.Mock()
        session.is_alive.return_value = True
        agent_loop.register_terminal(session, "/bin/sh", 0, name="term0")
        agent_loop.register_agent(name="primary", role="primary")
        hired = agent_loop.register_agent(
            name="alice", role="pool", parent_id="primary")
        hired.home_terminal = "term0"
        hired.state["_persisted_employee"] = True
        pool_ids = [a.id for a in agent_loop.get_pool_agents()]
        self.assertIn("alice", pool_ids)
        # Once stationed, they leave the undeployed pool.
        worker = mock.Mock()
        worker.is_alive.return_value = True
        agent_loop.register_terminal(
            worker, "/bin/sh", 0, name="worker", parent_terminal="term0")
        self.assertTrue(agent_loop.station_agent("alice", "worker"))
        self.assertNotIn("alice", [a.id for a in agent_loop.get_pool_agents()])


class FireCommandTests(unittest.TestCase):
    def setUp(self):
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        self._tmp = tempfile.TemporaryDirectory()
        self._agents_dir = mock.patch.object(
            agent_persistence, "AGENTS_DIR", Path(self._tmp.name))
        self._agents_dir.start()
        agent_loop.register_agent(name="primary", role="primary")
        agent_loop.set_current_agent_id("primary")

    def tearDown(self):
        self._agents_dir.stop()
        agent_loop.close_all_terminals()
        agent_loop.close_all_agents()
        self._tmp.cleanup()

    def test_fire_removes_hired_agent_and_its_file(self):
        alice = agent_loop.register_agent(
            name="alice", role="pool", parent_id="primary")
        alice.state["_persisted_employee"] = True
        self.assertTrue(agent_persistence.save_agent_state(alice))
        self.assertTrue((Path(self._tmp.name) / "alice.json").exists())
        with _Capture() as cap:
            laintas_cli._cmd_fire(["/fire", "alice"], {}, None)
        self.assertIsNone(agent_loop.get_agent("alice"))
        self.assertFalse((Path(self._tmp.name) / "alice.json").exists())
        self.assertIn("Fired", cap.text)
        self.assertIsNotNone(agent_loop.get_agent("primary"))

    def test_fire_refuses_primary(self):
        with _Capture() as cap:
            laintas_cli._cmd_fire(["/fire", "primary"], {}, None)
        self.assertIsNotNone(agent_loop.get_agent("primary"))
        self.assertIn("cannot be removed", cap.text)

    def test_fire_refuses_a_working_agent(self):
        alice = agent_loop.register_agent(
            name="alice", role="pool", parent_id="primary")
        alice.state["_persisted_employee"] = True
        alice.status = "running"
        with _Capture() as cap:
            laintas_cli._cmd_fire(["/fire", "alice"], {}, None)
        self.assertIs(agent_loop.get_agent("alice"), alice)
        self.assertIn("is working", cap.text)


if __name__ == "__main__":
    unittest.main()
