"""End-to-end tests for unified Vault TUI, local upgrades, and cloud sync interop."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

import laintas_cli
import password_vault as pv
import vault_cloud_sync as vcs
import vault_tui


class FakeCloudServer:
    """In-memory /api/vault HTTP simulator matching laintas/server/vault.js."""

    def __init__(self, expected_owner: str, expected_token: str):
        self.expected_owner = expected_owner
        self.expected_token = expected_token
        self.objects: dict[str, dict] = {}
        self._etag = 0

    def _next_etag(self) -> str:
        self._etag += 1
        return f'"{self._etag}"'

    def request(self, method: str, url: str, *, headers=None, json=None,
                timeout=None, allow_redirects=False):
        assert allow_redirects is False
        hdrs = {k.lower(): v for k, v in (headers or {}).items()}
        if hdrs.get("x-vault-client") != "laintas-cli":
            return self._resp(403, {"error": "forbidden"})
        if hdrs.get("x-session-token") != self.expected_token:
            return self._resp(401, {"error": "unauthorized"})
        if hdrs.get("x-vault-owner") != self.expected_owner:
            return self._resp(403, {"error": "wrong_owner"})

        path = url.split("/api/vault", 1)[1]
        if method == "GET" and (path == "" or path.startswith("?")):
            items = [{"id": k, "version": v["version"]} for k, v in self.objects.items()]
            out = {"items": items}
            if "with_root=1" in path:
                out["root"] = self.objects.get("root")
            if "with_headers=1" in path:
                out["headers"] = {k: v for k, v in self.objects.items() if k != "root"}
            return self._resp(200, out)

        if method == "POST" and path == "/batch":
            ids = (json or {}).get("ids") or []
            return self._resp(200, {"items": {i: self.objects[i] for i in ids if i in self.objects}})

        item_id = path.lstrip("/")
        if method == "GET":
            obj = self.objects.get(item_id)
            return self._resp(200, obj) if obj else self._resp(404, {"error": "not_found"})

        if method == "PUT":
            prev = self.objects.get(item_id)
            if_match = hdrs.get("if-match")
            if_none = hdrs.get("if-none-match")
            if if_match:
                if not prev or prev["version"] != if_match:
                    return self._resp(409, {"error": "vault_conflict"})
            elif if_none == "*":
                if prev is not None:
                    return self._resp(409, {"error": "vault_conflict"})
            else:
                return self._resp(428, {"error": "precondition"})
            if item_id != "root":
                root = self.objects.get("root")
                if not root or hdrs.get("x-vault-root") != root["version"]:
                    return self._resp(403, {"error": "stale_root"})
            ver = self._next_etag()
            self.objects[item_id] = {**(json or {}), "version": ver}
            return self._resp(200, {"version": ver})

        return self._resp(405, {"error": "method_not_allowed"})

    @staticmethod
    def _resp(status: int, body: dict):
        class _R:
            def __init__(self, code, data):
                self.status_code = code
                self._data = data
            def json(self):
                return self._data
        return _R(status, body)


class LocalVaultUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = pv.PasswordVault(os.path.join(self.tmp.name, "vault"))
        self.addCleanup(self.vault.lock)

    def test_pin_mode_notes_stars_trash_and_autolock(self):
        self.assertEqual(pv.normalize_digits("１２３４５６"), "123456")
        self.assertTrue(pv.is_valid_pin("123456"))
        self.assertFalse(pv.is_valid_pin("12345a"))

        self.vault.create("246810")
        self.assertEqual(self.vault.lock_mode(), "pin")

        nid = self.vault.add_entry("Recovery codes", [], kind="note", notes="code-1\ncode-2", tags="2fa")
        lid = self.vault.add_entry("GitHub", ["https://github.com"], "octo", "gh-secret", star=True)
        self.assertTrue(self.vault.toggle_star(nid))
        self.assertEqual(self.vault.get_secret(nid), {"kind": "note", "notes": "code-1\ncode-2"})

        self.assertTrue(self.vault.trash_entry(lid))
        active_ids = {e["id"] for e in self.vault.list_entries()}
        self.assertEqual(active_ids, {nid})
        all_ids = {e["id"] for e in self.vault.list_entries(include_trashed=True)}
        self.assertEqual(all_ids, {nid, lid})

        self.assertTrue(self.vault.restore_entry(lid))
        self.assertEqual({e["id"] for e in self.vault.list_entries()}, {nid, lid})

        self.vault.set_autolock_seconds(0)
        self.assertEqual(self.vault.autolock_seconds, 0)
        self.assertTrue(self.vault.is_unlocked())

        # Legacy passphrase detection still works
        self.vault.change_passphrase("long-legacy-passphrase")
        self.assertEqual(self.vault.lock_mode(), "passphrase")


class CloudSyncAndCrossLangInteropTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_three_way_cloud_sync_push_pull_trash_and_conflict(self):
        server = FakeCloudServer("user_alice", "tok_alice")
        v1 = pv.PasswordVault(os.path.join(self.tmp.name, "v1"))
        self.addCleanup(v1.lock)
        v1.create("111111")
        v1.add_entry("GitHub", ["https://github.com"], "alice", "pw-1", notes="work")
        v1.add_entry("OpenAI Key", ["https://api.openai.com"], kind="secret", secret="sk-test-1")
        v1.add_entry("SSH Note", [], kind="note", notes="fingerprint")

        # First sync without confirm_pin asks for confirmation when creating remote vault
        with self.assertRaises(vcs.CloudVaultError) as ctx:
            vcs.sync_with_cloud(v1, owner="user_alice", session_token="tok_alice",
                                pin="654321", requester=server.request)
        self.assertEqual(ctx.exception.code, "confirm_pin")

        # Probe before creation reports exists=False
        p0 = vcs.probe_cloud_vault("user_alice", "tok_alice", "https://laintas.com/api/vault", requester=server.request)
        self.assertTrue(p0["ok"])
        self.assertFalse(p0["exists"])

        res1 = vcs.sync_with_cloud(v1, owner="user_alice", session_token="tok_alice",
                                   pin="654321", confirm_pin="654321", requester=server.request)
        self.assertTrue(res1["created_remote"])
        self.assertEqual(res1["pushed"], 3)
        self.assertEqual(res1["total_remote"], 3)

        # Probe & verify_cloud_pin after creation
        p1 = vcs.probe_cloud_vault("user_alice", "tok_alice", "https://laintas.com/api/vault", requester=server.request)
        self.assertTrue(p1["ok"])
        self.assertTrue(p1["exists"])
        self.assertEqual(p1["item_count"], 3)
        ok_pin, _ = vcs.verify_cloud_pin("user_alice", "tok_alice", "654321", "https://laintas.com/api/vault", requester=server.request)
        self.assertTrue(ok_pin)
        bad_pin, bad_msg = vcs.verify_cloud_pin("user_alice", "tok_alice", "999999", "https://laintas.com/api/vault", requester=server.request)
        self.assertFalse(bad_pin)
        self.assertIn("Incorrect", bad_msg)

        # Second device pulls all 3 items cleanly
        v2 = pv.PasswordVault(os.path.join(self.tmp.name, "v2"))
        self.addCleanup(v2.lock)
        v2.create("222222")
        res2 = vcs.sync_with_cloud(v2, owner="user_alice", session_token="tok_alice",
                                   pin="654321", requester=server.request)
        self.assertFalse(res2["created_remote"])
        self.assertEqual(res2["pulled"], 3)
        self.assertEqual(res2["pushed"], 0)
        names = {e["description"] for e in v2.list_entries()}
        self.assertEqual(names, {"GitHub", "OpenAI Key", "SSH Note"})

        # Both devices edit GitHub differently -> conflict stops overwrite
        e1 = next(e for e in v1.list_entries() if e["description"] == "GitHub")
        e2 = next(e for e in v2.list_entries() if e["description"] == "GitHub")
        v1.update_entry(e1["id"], password="pw-from-v1")
        vcs.sync_with_cloud(v1, owner="user_alice", session_token="tok_alice",
                            pin="654321", requester=server.request)
        v2.update_entry(e2["id"], password="pw-from-v2")
        with self.assertRaises(vcs.CloudVaultError) as conflict_ctx:
            vcs.sync_with_cloud(v2, owner="user_alice", session_token="tok_alice",
                                pin="654321", requester=server.request)
        self.assertEqual(conflict_ctx.exception.code, "conflict")

    def test_cross_language_wire_interop_with_laintas_vault_js_sdk(self):
        sdk_path = Path("/root/laintas-vault/src/sdk.js")
        if not sdk_path.is_file():
            self.skipTest("laintas-vault repo not present")

        # 1. Python exports backup -> Node sdk.js imports it; Node exports backup -> Python imports it.
        local_entries = [
            {"kind": "login", "description": "GitHub", "origins": ["https://github.com"],
             "username": "octo", "password": "pw!", "notes": "hello", "policy": "approve", "star": True},
            {"kind": "secret", "description": "API Key", "origins": ["https://api.example.com"],
             "secret": "tok_abc", "notes": "", "policy": "manual"},
            {"kind": "note", "description": "Safe Note", "origins": [], "notes": "top secret"},
        ]
        py_backup = vcs.export_laintas_backup(local_entries, "135790")

        # 2. Also wrap root + encrypt an item in Python and open with JS openVault()!
        server = FakeCloudServer("alice", "tok")
        v = pv.PasswordVault(os.path.join(self.tmp.name, "interop"))
        self.addCleanup(v.lock)
        v.create("135790")
        v.add_entry("GitHub", ["https://github.com"], "octo", "pw!", notes="hello", star=True)
        vcs.sync_with_cloud(v, owner="alice", session_token="tok",
                            pin="135790", confirm_pin="135790", requester=server.request)

        script = """
import { importVaultBackup, exportVaultBackup, openVault } from '/root/laintas-vault/src/sdk.js';
const payload = JSON.parse(process.argv[1]);
const imported = await importVaultBackup(payload.pyBackup, '135790');
const reexported = await exportVaultBackup(imported, '246801');
const objs = payload.objects;
const req = async (id = '', method = 'GET', body) => {
  if (!id) return { items: Object.entries(objs).map(([k, v]) => ({ id: k, version: v.version })) };
  if (id === 'batch' && method === 'POST') {
    const items = {};
    for (const k of body.ids) items[k] = objs[k];
    return { items };
  }
  return objs[id];
};
const cloud = await openVault('alice', '135790', { request: req });
const rows = await cloud.list();
console.log(JSON.stringify({ importedCount: imported.length, rows, reexported }));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", script,
             json.dumps({"pyBackup": py_backup, "objects": server.objects})],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["importedCount"], 3)
        self.assertEqual(len(data["rows"]), 1)
        self.assertEqual(data["rows"][0]["title"], "GitHub")
        self.assertEqual(data["rows"][0]["secret"], "pw!")
        self.assertEqual(data["rows"][0]["username"], "octo")

        # Decrypt JS-exported backup back in Python
        py_reimported = vcs.import_laintas_backup(data["reexported"], "246801")
        self.assertEqual(len(py_reimported), 3)
        self.assertEqual({e["description"] for e in py_reimported}, {"GitHub", "API Key", "Safe Note"})


class VaultTuiInteractionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.vault = pv.PasswordVault(os.path.join(self.tmp.name, "tui-vault"))
        self.addCleanup(self.vault.lock)

    def test_pin_gate_setup_and_unlock_and_legacy_tab_toggle(self):
        # 2-step setup with mismatch retry
        with create_pipe_input() as pipe:
            pipe.send_text("123456")   # first PIN
            pipe.send_text("000000")   # mismatch -> stays on confirm
            pipe.send_text("123456")   # matching confirm
            pin = vault_tui.run_pin_gate(mode="setup", input=pipe, output=DummyOutput())
        self.assertEqual(pin, "123456")

        # Create vault with legacy passphrase, unlock via Tab toggle
        self.vault.create("my-legacy-secret")
        self.vault.lock()
        with create_pipe_input() as pipe:
            pipe.send_text("\tmy-legacy-secret\r")
            result = vault_tui.run_pin_gate(
                mode="unlock",
                allow_passphrase_toggle=True,
                verify_fn=self.vault.unlock,
                input=pipe,
                output=DummyOutput(),
            )
        self.assertEqual(result, "my-legacy-secret")
        self.assertTrue(self.vault.is_unlocked())

    def test_three_tab_tui_navigation_star_trash_and_lock(self):
        self.vault.create("135790")
        eid = self.vault.add_entry("GitHub", ["https://github.com"], "octo", "pw")
        self.vault.add_entry("API Key", [], kind="secret", secret="sk-1")

        tui = vault_tui.VaultTUI(self.vault)
        with create_pipe_input() as pipe:
            # Star first entry, toggle reveal on & off, switch tabs 2 -> 3 -> 1, then Lock
            pipe.send_text("svv231l")
            action, _ = tui.run_once(input=pipe, output=DummyOutput())
        self.assertEqual(action, "lock")
        self.assertIsNone(tui.revealed_secret)
        starred = [e for e in self.vault.list_entries() if e.get("star")]
        self.assertEqual(len(starred), 1)
        self.assertIn(eid, {e["id"] for e in self.vault.list_entries()})

    def test_mouse_click_and_scroll_interactions(self):
        from prompt_toolkit.data_structures import Point
        from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType

        self.vault.create("135790")
        self.vault.add_entry("First Site", ["https://a.example.com"], "u1", "p1")
        self.vault.add_entry("Second Key", [], kind="secret", secret="sk-2")

        tui = vault_tui.VaultTUI(self.vault)
        tui._reload_entries()
        click_up = MouseEvent(Point(0, 0), MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset())
        scroll_down = MouseEvent(Point(0, 0), MouseEventType.SCROLL_DOWN, MouseButton.NONE, frozenset())

        # Click header tab "2 Requests" -> switches tab
        hdr = tui._render_header()
        req_frag = next(f for f in hdr if "2 Requests" in f[1])
        self.assertEqual(len(req_frag), 3)
        req_frag[2](click_up)
        self.assertEqual(tui.tab, "requests")

        # Click header tab "3 Security" -> click Auto-lock row cycles timeout
        set_frag = next(f for f in tui._render_header() if "3 Security" in f[1])
        set_frag[2](click_up)
        self.assertEqual(tui.tab, "settings")
        before_lock = self.vault.autolock_seconds
        auto_frag = next(f for f in tui._render_settings_tab() if "Auto-lock" in f[1])
        auto_frag[2](click_up)
        self.assertNotEqual(self.vault.autolock_seconds, before_lock)

        # Click back to "1 Credentials"
        cred_frag = next(f for f in tui._render_header() if "1 Credentials" in f[1])
        cred_frag[2](click_up)
        self.assertEqual(tui.tab, "credentials")

        # Scroll down on list pane changes selected entry; click selects directly
        first_id = tui.selected_id
        list_frags = tui._render_list_pane()
        row_frags = [f for f in list_frags if len(f) == 3 and ("First Site" in f[1] or "Second Key" in f[1])]
        self.assertEqual(len(row_frags), 2)
        row_frags[0][2](scroll_down)
        self.assertNotEqual(tui.selected_id, first_id)

        # Click Reveal button and Star button in detail pane
        detail_frags = tui._render_detail_pane()
        reveal_btn = next(f for f in detail_frags if "Reveal" in f[1] and len(f) == 3)
        reveal_btn[2](click_up)
        self.assertEqual(tui.revealed_id, tui.selected_id)
        star_btn = next(f for f in tui._render_detail_pane() if "Star" in f[1] and len(f) == 3)
        star_btn[2](click_up)
        self.assertTrue(any(e.get("star") for e in self.vault.list_entries()))

        # Click "Keys" filter pill in subbar
        tui.toast = ""
        keys_pill = next(f for f in tui._render_subbar() if "Keys" in f[1] and len(f) == 3)
        keys_pill[2](click_up)
        self.assertEqual(len(tui.entries), 1)
        self.assertEqual(tui.entries[0]["kind"], "secret")

    def test_dual_mode_gate_tab_cloud_login_and_live_sync(self):
        # Verify brand line uses crisp L badge (no plain diamond '◈')
        src = Path(vault_tui.__file__).read_text(encoding="utf-8")
        self.assertNotIn("◈", src)
        brand = "".join(t for _, t in vault_tui._brand_line())
        self.assertIn("L", brand)
        self.assertIn("L A I N T A S", brand)

        # 1. Tab switches from Local Vault to Cloud Vault -> signed-out Enter requests cloud_login
        signed_out = {
            "signed_in": False,
            "official_backend": True,
            "user_id": "",
            "token": "",
            "api_url": "https://laintas.com/api/vault",
            "display_name": "",
        }
        with create_pipe_input() as pipe:
            pipe.send_text("\t\r")
            kind, val = vault_tui.run_vault_gate(
                local_exists=False,
                cloud_profile=signed_out,
                input=pipe,
                output=DummyOutput(),
            )
        self.assertEqual((kind, val), ("cloud_login", None))

        # 2. Signed-in Cloud tab with existing cloud vault -> 6-digit PIN unlocks cloud
        signed_in = {
            "signed_in": True,
            "official_backend": True,
            "user_id": "user_cloud",
            "token": "tok_cloud",
            "api_url": "https://laintas.com/api/vault",
            "display_name": "alice@laintas.com",
        }
        with create_pipe_input() as pipe:
            pipe.send_text("\t654321")
            kind2, val2 = vault_tui.run_vault_gate(
                local_exists=True,
                cloud_profile=signed_in,
                cloud_probe_fn=lambda: {"ok": True, "exists": True, "item_count": 4, "error": "", "code": ""},
                cloud_verify_fn=lambda p: (p == "654321", ""),
                input=pipe,
                output=DummyOutput(),
            )
        self.assertEqual((kind2, val2), ("cloud_unlock", "654321"))

        # 3. Signed-in Cloud tab with NO cloud vault yet -> 2-step 6-digit PIN creation
        with create_pipe_input() as pipe:
            pipe.send_text("246810246810")
            kind3, val3 = vault_tui.run_vault_gate(
                local_exists=False,
                cloud_profile=signed_in,
                initial_mode="cloud",
                cloud_probe_fn=lambda: {"ok": True, "exists": False, "item_count": 0, "error": "", "code": ""},
                input=pipe,
                output=DummyOutput(),
            )
        self.assertEqual((kind3, val3), ("cloud_create", "246810"))

        # 4. Unlocked Cloud-linked VaultTUI shows Cloud badge, Sync button, and auto-syncs on star
        self.vault.create("654321")
        self.vault.add_entry("Cloud Item", ["https://cloud.example.com"], "u", "p")
        sync_calls = []
        tui = vault_tui.VaultTUI(
            self.vault,
            cloud_mode=True,
            cloud_account="alice@laintas.com",
            on_auto_sync=lambda: (sync_calls.append(1) or True, ""),
        )
        tui._reload_entries()
        hdr_text = "".join(f[1] for f in tui._render_header())
        self.assertIn("Cloud", hdr_text)
        self.assertIn("Sync", hdr_text)
        # Unlocked TUI with active unlock toast MUST still render filter pills immediately
        tui_with_toast = vault_tui.VaultTUI(self.vault, feedback="Local vault unlocked.")
        sub_text = "".join(f[1] for f in tui_with_toast._render_subbar())
        self.assertIn("All", sub_text)
        self.assertIn("Starred", sub_text)
        toast_text = "".join(f[1] for f in tui_with_toast._render_toast_bar())
        self.assertIn("Local vault unlocked", toast_text)

        tui._do_star()
        self.assertEqual(len(sync_calls), 1)
        self.assertIn("Synced with vault.laintas.com", tui.toast)

    def test_vault_command_shares_private_command_guards(self):
        self.assertTrue(laintas_cli._is_password_command("/vault"))
        self.assertTrue(laintas_cli._is_password_command("/vault arg"))
        self.assertTrue(laintas_cli._is_password_command("/password"))
        self.assertTrue(laintas_cli._is_private_command("/vault 123456"))
        with tempfile.TemporaryDirectory() as tmp:
            hist_file = Path(tmp) / "history"
            hist = laintas_cli._PrivateCommandHistory(str(hist_file))
            hist.append_string("/vault 123456")
            hist.append_string("/password secret")
            hist.append_string("normal message")
            saved = hist_file.read_text(encoding="utf-8")
            self.assertNotIn("123456", saved)
            self.assertNotIn("secret", saved)
            self.assertIn("normal message", saved)


if __name__ == "__main__":
    unittest.main()
