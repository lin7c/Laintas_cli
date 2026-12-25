"""End-to-end tests for /active TUI, Local + /vault integration, and Cloud /api/keys sync."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from prompt_toolkit.data_structures import Point
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.mouse_events import MouseButton, MouseEvent, MouseEventType
from prompt_toolkit.output import DummyOutput

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import active_cloud_sync as acs
import active_tui
import model_route as mr
import password_vault as pv
import paths


class FakeHostedKeysServer:
    """In-memory /api/keys HTTP simulator matching laintas/server/hosted-keys.js."""

    def __init__(self, expected_owner: str, expected_token: str):
        self.expected_owner = expected_owner
        self.expected_token = expected_token
        self.activated = False
        self.sources: dict[str, dict] = {}
        self._seq = 0

    def _next_id(self) -> str:
        self._seq += 1
        return f"00000000-0000-4000-8000-{self._seq:012d}"

    def request(
        self,
        method: str,
        url: str,
        *,
        headers=None,
        json=None,
        timeout=None,
        allow_redirects=False,
    ):
        assert allow_redirects is False
        hdrs = {k.lower(): v for k, v in (headers or {}).items()}
        if hdrs.get("x-session-token") != self.expected_token:
            return self._resp(401, {"error": "Unauthorized"})
        if hdrs.get("x-account-owner") != self.expected_owner:
            return self._resp(403, {"error": "Account changed"})

        path = url.split("/api/keys", 1)[1]
        if method == "GET" and path == "":
            return self._resp(200, {
                "activated": self.activated,
                "sources": list(self.sources.values()),
                "limits": {"sources": 10, "models": 200},
                "routing_mode": "explicit",
                "catalog": {"capabilities": [{"id": "chat", "name": {"en": "Chat", "zh": "对话"}}]},
            })

        if method == "PUT" and path == "/settings":
            self.activated = bool((json or {}).get("activated"))
            return self._resp(200, {"activated": self.activated})

        if method == "POST" and path == "/sources":
            body = json or {}
            slug = body.get("slug") or "ds"
            if any(s["slug"] == slug for s in self.sources.values()):
                return self._resp(409, {"error": "Duplicate slug"})
            sid = self._next_id()
            src = {
                "id": sid,
                "slug": slug,
                "label": body.get("label") or slug,
                "base_url": body.get("base_url") or "",
                "protocol": "openai",
                "key_hint": "…" + str(body.get("api_key") or "")[-4:],
                "sealed": "v1:aes256gcm:fake-sealed-ciphertext-blob",
                "models": [
                    {"id": "deepseek-chat", "context_window": 128000, "caps": ["chat"], "basis": "catalog", "enabled": True},
                    {"id": "deepseek-reasoner", "context_window": 128000, "caps": ["chat"], "basis": "catalog", "enabled": True},
                ],
                "status": "active",
                "last_error": None,
                "last_checked_at": "2026-12-25T12:00:00Z",
            }
            self.sources[sid] = src
            return self._resp(201, {"source": src})

        if path.startswith("/sources/"):
            rest = path[len("/sources/"):]
            if rest.endswith("/check") and method == "POST":
                sid = rest[:-len("/check")]
                src = self.sources.get(sid)
                if not src:
                    return self._resp(404, {"error": "Key not found"})
                if not any(m["id"] == "deepseek-v4" for m in src["models"]):
                    src["models"].append({
                        "id": "deepseek-v4", "context_window": 200000,
                        "caps": ["chat", "vision"], "basis": "pattern", "enabled": True,
                    })
                    return self._resp(200, {"ok": True, "added": 1, "source": src})
                return self._resp(200, {"ok": True, "added": 0, "source": src})

            sid = rest
            src = self.sources.get(sid)
            if not src:
                return self._resp(404, {"error": "Key not found"})
            if method == "PATCH":
                body = json or {}
                for field in ("label", "status", "models", "base_url"):
                    if field in body:
                        src[field] = body[field]
                if "api_key" in body:
                    src["key_hint"] = "…" + str(body["api_key"])[-4:]
                    src["status"] = "active"
                    src["last_error"] = None
                return self._resp(200, {"source": src})
            if method == "DELETE":
                del self.sources[sid]
                return self._resp(200, {"success": True})

        return self._resp(404, {"error": "Not found"})

    @staticmethod
    def _resp(status: int, body: dict):
        class _R:
            def __init__(self, code, data):
                self.status_code = code
                self._data = data
            def json(self):
                return self._data
        return _R(status, body)


class _LiveLocalProvider(BaseHTTPRequestHandler):
    models_payload = [{"id": "deepseek-chat", "context_length": 128000}]

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer sk-vault-secret-9999":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"invalid key"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"data": type(self).models_payload}).encode())


class LocalVaultIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        home = Path(self.tmp.name)
        mr._READ_CACHE.clear()
        mr.clear_vault_session_cache()
        self.patches = [
            mock.patch.object(paths, "MODEL_PROVIDERS_FILE", home / "model_providers.json"),
            mock.patch.object(paths, "MODEL_KEYS_FILE", home / "model_keys.json"),
            mock.patch.object(mr.terminal_preferences, "get", return_value=""),
            mock.patch("policy.get_config", return_value={}),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.vault = pv.PasswordVault(str(home / "vault"))
        self.addCleanup(self.vault.lock)
        self.addCleanup(mr.clear_vault_session_cache)

    def test_save_key_in_vault_leaves_zero_plaintext_in_key_files(self):
        self.vault.create("135790")
        cred_id = mr.save_key_to_vault(
            self.vault, "DeepSeek", "https://api.deepseek.com/v1", "sk-vault-secret-9999"
        )
        src = mr.save_local_source(
            "deepseek",
            label="DeepSeek",
            preset="deepseek",
            base_url="https://api.deepseek.com/v1",
            models=[{"id": "deepseek-chat", "context_window": 128000, "caps": ["chat"], "enabled": True}],
            vault_cred_id=cred_id,
            key_hint="9999",
        )
        self.assertEqual(src.auth, f"vault:{cred_id}")
        self.assertNotIn("sk-vault-secret-9999", paths.MODEL_PROVIDERS_FILE.read_text())
        self.assertNotIn("sk-vault-secret-9999", paths.MODEL_KEYS_FILE.read_text())

        # Resolve works while cached in session memory
        mr.set_local_activated(True)
        route, note = mr.resolve("local/deepseek/deepseek-chat", interactive_vault=False)
        self.assertEqual(note, "")
        self.assertIsNotNone(route)
        self.assertEqual(mr.api_key(route), "sk-vault-secret-9999")

        # Clearing Vault session cache (as happens on /vault lock) blocks non-interactive resolve
        mr.clear_vault_session_cache()
        route2, note2 = mr.resolve("local/deepseek/deepseek-chat", interactive_vault=False)
        self.assertIsNone(route2)
        self.assertIn("locked /vault", note2)

    def test_migrate_local_file_key_into_vault_and_prioritized_listing(self):
        self.vault.create("246810")
        self.vault.add_entry("Other Key", ["https://other.example.com"], kind="secret", secret="sk-other")

        mr.save_local_source(
            "deepseek",
            label="DeepSeek",
            preset="deepseek",
            base_url="https://api.deepseek.com/v1",
            models=[{"id": "deepseek-chat", "context_window": 0, "caps": ["chat"], "enabled": True}],
            key="sk-local-file-1234",
        )
        self.assertIn("sk-local-file-1234", paths.MODEL_KEYS_FILE.read_text())

        ok, msg = mr.migrate_local_key_to_vault("deepseek", self.vault)
        self.assertTrue(ok, msg)
        self.assertNotIn("sk-local-file-1234", paths.MODEL_KEYS_FILE.read_text())
        updated = mr.get_local_source("deepseek")
        self.assertTrue(updated.auth.startswith("vault:cred_"))

        # Origin-matched Vault key is sorted first for DeepSeek's base URL
        listed = mr.list_vault_api_keys(self.vault, base_url="https://api.deepseek.com/v1")
        self.assertEqual(len(listed), 2)
        self.assertIn("DeepSeek", listed[0]["description"])

    def test_check_and_sync_local_source_preserves_person_caps_and_adds_new_models(self):
        _LiveLocalProvider.models_payload = [
            {"id": "deepseek-chat", "context_length": 128000},
            {"id": "deepseek-vl-2", "context_length": 64000},
        ]
        server = ThreadingHTTPServer(("127.0.0.1", 0), _LiveLocalProvider)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        base = f"http://127.0.0.1:{server.server_address[1]}/v1"

        mr.save_local_source(
            "local-ds",
            label="Local DS",
            preset="custom",
            base_url=base,
            models=[{
                "id": "deepseek-chat", "context_window": 128000,
                "caps": ["chat", "vision"], "basis": "person", "enabled": True,
            }],
            key="sk-vault-secret-9999",
        )
        res = mr.check_and_sync_local_source("local-ds")
        self.assertTrue(res["ok"])
        self.assertEqual(res["added"], 1)
        models = {m["id"]: m for m in res["source"].models}
        # Existing user-edited caps preserved
        self.assertEqual(models["deepseek-chat"]["caps"], ["chat", "vision"])
        self.assertEqual(models["deepseek-chat"]["basis"], "person")
        # Newly discovered model classified automatically
        self.assertIn("vision", models["deepseek-vl-2"]["caps"])


class CloudActiveSyncTests(unittest.TestCase):
    def test_full_cloud_hosted_keys_crud_and_errors(self):
        srv = FakeHostedKeysServer("user_1", "tok_1")
        client = acs.CloudActiveClient("user_1", "tok_1", requester=srv.request)

        ov0 = client.get_overview()
        self.assertFalse(ov0["activated"])
        self.assertEqual(ov0["sources"], [])

        created = client.create_source(
            label="DeepSeek", base_url="https://api.deepseek.com/v1",
            api_key="sk-live-abcdef1234", slug="deepseek",
        )
        sid = created["source"]["id"]
        self.assertEqual(created["source"]["key_hint"], "…1234")
        self.assertEqual(len(created["source"]["models"]), 2)

        # Master activation switch
        client.set_activated(True)
        ov1 = client.get_overview()
        self.assertTrue(ov1["activated"])

        # Check & sync adds new model
        chk = client.check_source(sid)
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["added"], 1)

        # Patch label & status
        upd = client.update_source(sid, label="My DeepSeek", status="disabled")
        self.assertEqual(upd["source"]["label"], "My DeepSeek")
        self.assertEqual(upd["source"]["status"], "disabled")

        # Duplicate slug -> structured conflict error
        with self.assertRaises(acs.CloudActiveError) as ctx:
            client.create_source(
                label="DeepSeek 2", base_url="https://api.deepseek.com/v1",
                api_key="sk-live-9999999999", slug="deepseek",
            )
        self.assertEqual(ctx.exception.code, "conflict")

        # Delete
        deleted = client.delete_source(sid)
        self.assertTrue(deleted["success"])
        self.assertEqual(client.get_overview()["sources"], [])

    def test_cloud_client_refuses_redirects_and_bad_session(self):
        srv = FakeHostedKeysServer("user_1", "tok_1")
        bad = acs.CloudActiveClient("user_1", "wrong_tok", requester=srv.request)
        with self.assertRaises(acs.CloudActiveError) as ctx:
            bad.get_overview()
        self.assertEqual(ctx.exception.code, "session")

        def _redirect_req(*_a, **_kw):
            return FakeHostedKeysServer._resp(302, {})

        redir = acs.CloudActiveClient("user_1", "tok_1", requester=_redirect_req)
        with self.assertRaises(acs.CloudActiveError) as rctx:
            redir.get_overview()
        self.assertIn("Redirect refused", str(rctx.exception))


class ActiveTuiInteractionTests(unittest.TestCase):
    def setUp(self):
        self.sample_local = {
            "mode": "local",
            "activated": False,
            "limits": {"sources": 10, "models": 200},
            "sources": [
                {
                    "id": "deepseek",
                    "slug": "deepseek",
                    "label": "DeepSeek",
                    "base_url": "https://api.deepseek.com/v1",
                    "auth": "vault:cred_aabbccddeeff",
                    "status": "active",
                    "models": [
                        {"id": "deepseek-chat", "context_window": 128000, "caps": ["chat"], "basis": "default", "enabled": True},
                        {"id": "deepseek-reasoner", "context_window": 128000, "caps": ["chat"], "basis": "default", "enabled": False},
                    ],
                },
            ],
        }
        self.sample_cloud = {
            "mode": "cloud",
            "activated": True,
            "limits": {"sources": 10, "models": 200},
            "sources": [
                {
                    "id": "uuid-1",
                    "slug": "openrouter",
                    "label": "OpenRouter",
                    "base_url": "https://openrouter.ai/api/v1",
                    "key_hint": "…9876",
                    "sealed": "v1:aes256gcm:sealed-preview-data",
                    "status": "active",
                    "models": [
                        {"id": "anthropic/claude-sonnet-4", "context_window": 200000, "caps": ["chat", "vision"], "basis": "catalog", "enabled": True},
                    ],
                },
            ],
        }

    def test_empty_board_quick_add_digit_and_master_switch_guard(self):
        empty_local = {"mode": "local", "activated": False, "limits": {"sources": 10, "models": 200}, "sources": []}
        tui = active_tui.ActiveTUI(
            initial_mode="local",
            local_data=empty_local,
            cloud_profile={"signed_in": False, "official_backend": True},
        )
        # Pressing Space when 0 providers does not exit — shows error toast; then '1' quick-adds deepseek
        with create_pipe_input() as pipe:
            pipe.send_text(" 1")
            action, payload = tui.run_once(input=pipe, output=DummyOutput())
        self.assertEqual(action, "add_provider")
        self.assertEqual(payload, "deepseek")
        self.assertTrue(tui.toast_err)

    def test_tree_navigation_search_master_toggle_and_use_model(self):
        tui = active_tui.ActiveTUI(
            initial_mode="local",
            local_data=self.sample_local,
            cloud_profile={"signed_in": False, "official_backend": True},
        )
        # Press Space -> toggles master switch to True
        with create_pipe_input() as pipe:
            pipe.send_text(" ")
            action, payload = tui.run_once(input=pipe, output=DummyOutput())
        self.assertEqual(action, "toggle_master")
        self.assertTrue(payload)

        # Navigate down to deepseek-chat and press 'u' -> use_model
        tui2 = active_tui.ActiveTUI(
            initial_mode="local",
            local_data=self.sample_local,
            cloud_profile={"signed_in": False, "official_backend": True},
        )
        with create_pipe_input() as pipe:
            pipe.send_text("ju")
            action, payload = tui2.run_once(input=pipe, output=DummyOutput())
        self.assertEqual(action, "use_model")
        self.assertEqual(payload["model"]["id"], "deepseek-chat")

    def test_dual_mode_tab_to_cloud_signin_gate_and_cloud_board(self):
        # Signed-out Cloud gate -> Tab switches to Cloud, Enter requests cloud_login
        tui = active_tui.ActiveTUI(
            initial_mode="local",
            local_data=self.sample_local,
            cloud_profile={"signed_in": False, "official_backend": True},
        )
        with create_pipe_input() as pipe:
            pipe.send_text("\t\r")
            action, _ = tui.run_once(input=pipe, output=DummyOutput())
        self.assertEqual(tui.mode, "cloud")
        self.assertEqual(action, "cloud_login")

        # Signed-in Cloud board renders sealed ciphertext & key/<slug>/<model>
        tui_cloud = active_tui.ActiveTUI(
            initial_mode="cloud",
            local_data=self.sample_local,
            cloud_profile={"signed_in": True, "official_backend": True, "display_name": "alice@example.com"},
            cloud_data=self.sample_cloud,
        )
        detail_text = "".join(f[1] for f in tui_cloud._render_detail_pane())
        self.assertIn("key/openrouter/", detail_text)
        self.assertIn("AES-256-GCM", detail_text)

        # Mouse click on header "Local" tab switches mode
        click_up = MouseEvent(Point(0, 0), MouseEventType.MOUSE_UP, MouseButton.LEFT, frozenset())
        hdr = tui_cloud._render_header()
        local_tab = next(f for f in hdr if "Local" in f[1])
        self.assertEqual(len(local_tab), 3)
        local_tab[2](click_up)
        self.assertEqual(tui_cloud.mode, "local")

    def test_handle_command_rejects_arguments_to_prevent_secret_leakage(self):
        ok = active_tui.handle_command(["add", "openai", "sk-secret"])
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()
