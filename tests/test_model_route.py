"""Local activation (`model_route.py`), explicit `local/<slug>/<model>` routing, and `/model` integration.

The direct route reuses the gateway stream parser, so the end-to-end test drives
the real `_call_backend_stream_impl` against a local OpenAI-compatible server
and checks what the provider received as well as what the CLI made of the
answer.
"""

import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import laintas_cli
import model_route
import paths


class _FakeProvider(BaseHTTPRequestHandler):
    received: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer sk-test-1234567890":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"bad key"}}')
            return
        body = json.dumps({"data": [{"id": "m-small"},
                                    {"id": "m-big", "context_length": 200000}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length))
        type(self).received.append({
            "path": self.path,
            "headers": dict(self.headers),
            "body": request,
        })
        if request.get("model") == "m-small" and "reasoning_effort" in request:
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"Unsupported parameter: reasoning_effort"}}')
            return
        events = [
            {"model": "m-big", "choices": [{"delta": {"content": "Checking."}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1",
              "function": {"name": "fs_read", "arguments": '{"path":'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0,
              "function": {"arguments": '"a.txt"}'}}]}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 9,
                                      "prompt_tokens_details": {"cached_tokens": 100}}},
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in events:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


class ModelRouteTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        home = Path(self.tmp.name)
        model_route._READ_CACHE.clear()
        model_route.clear_vault_session_cache()
        self.patches = [
            mock.patch.object(paths, "MODEL_PROVIDERS_FILE", home / "model_providers.json"),
            mock.patch.object(paths, "MODEL_KEYS_FILE", home / "model_keys.json"),
            mock.patch.object(model_route.terminal_preferences, "set_value"),
            mock.patch.object(model_route.terminal_preferences, "delete"),
        ]
        for patcher in self.patches:
            patcher.start()
        self.policy = {}
        policy_patch = mock.patch("policy.get_config", side_effect=lambda: self.policy)
        policy_patch.start()
        self.patches.append(policy_patch)

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        model_route._READ_CACHE.clear()
        model_route.clear_vault_session_cache()
        self.tmp.cleanup()

    def _select(self, name):
        return mock.patch.dict(os.environ, {model_route.ENV_OVERRIDE: name})

    # ── storage, master switch, and explicit local/<slug>/<model> ─────────

    def test_default_route_is_the_backend(self):
        with mock.patch.object(model_route.terminal_preferences, "get", return_value=""):
            self.assertEqual(model_route.selected_name(), "laintas")
            self.assertEqual(model_route.resolve(), (None, ""))
            self.assertFalse(model_route.is_local_activated())

    def test_key_is_kept_out_of_the_route_list(self):
        model_route.save_route("ds", "custom", "https://api.deepseek.com/v1", "deepseek-chat", key="sk-secret-abcdef")
        self.assertNotIn("sk-secret", paths.MODEL_PROVIDERS_FILE.read_text())
        self.assertIn("sk-secret", paths.MODEL_KEYS_FILE.read_text())
        self.assertEqual(paths.MODEL_KEYS_FILE.stat().st_mode & 0o777, 0o600)
        route = model_route.get_route("ds")
        self.assertEqual(route.base_url, "https://api.deepseek.com/v1")
        self.assertEqual(model_route.key_preview(route), "sk-…cdef")

    def test_reserved_and_plaintext_urls_are_refused(self):
        for name in ("laintas", "add", "list", "local", "cloud"):
            with self.assertRaises(ValueError):
                model_route.save_route(name, "openai", "", "m", key="k")
        with self.assertRaises(ValueError):
            model_route.save_route("x", "custom", "http://example.com/v1", "m", key="k")
        model_route.save_route("local-srv", "custom", "http://127.0.0.1:8000/v1", "m", key="k")

    def test_env_key_reference(self):
        model_route.save_route("oa", "openai", "", "gpt-x", key_env="MY_OA_KEY")
        route = model_route.get_route("oa")
        with mock.patch.dict(os.environ, {"MY_OA_KEY": "sk-from-env"}):
            self.assertEqual(model_route.api_key(route), "sk-from-env")
        self.assertEqual(model_route.key_preview(route), "$MY_OA_KEY")

    def test_remove_drops_key(self):
        model_route.save_route("ds", "custom", "https://api.deepseek.com/v1", "m", key="sk-secret-abcdef")
        with mock.patch.object(model_route.terminal_preferences, "get", return_value="ds"):
            self.assertTrue(model_route.remove_route("ds"))
        self.assertNotIn("sk-secret", paths.MODEL_KEYS_FILE.read_text())
        model_route.terminal_preferences.delete.assert_called_with(model_route.PREF_KEY)

    def test_local_activation_switch_controls_visibility_and_resolution(self):
        model_route.save_local_source(
            "ds",
            label="DeepSeek",
            preset="deepseek",
            base_url="https://api.deepseek.com/v1",
            models=[
                {"id": "deepseek-chat", "context_window": 128000, "caps": ["chat"], "enabled": True},
                {"id": "deepseek-embed", "context_window": 0, "caps": ["embedding"], "enabled": True},
                {"id": "deepseek-off", "context_window": 0, "caps": ["chat"], "enabled": False},
            ],
            key="sk-secret-abcdef",
        )
        # Master switch starts OFF -> hidden from /model and refused on resolve
        self.assertFalse(model_route.is_local_activated())
        self.assertEqual(model_route.list_active_local_models(), [])
        route, note = model_route.resolve("local/ds/deepseek-chat")
        self.assertIsNone(route)
        self.assertIn("switched off", note)

        # Turn ON -> only enabled chat model is exposed as local/ds/deepseek-chat
        model_route.set_local_activated(True)
        listed = model_route.list_active_local_models()
        self.assertEqual([m["id"] for m in listed], ["local/ds/deepseek-chat"])
        self.assertEqual(listed[0]["provider"], "local-keys")
        self.assertIn("Activated · Local", listed[0]["supply"])

        route, note = model_route.resolve("local/ds/deepseek-chat")
        self.assertEqual(note, "")
        self.assertEqual(route.model, "deepseek-chat")
        self.assertEqual(route.context_window, 128000)

        # Disabled model is refused
        route, note = model_route.resolve("local/ds/deepseek-off")
        self.assertIsNone(route)
        self.assertIn("disabled", note)

        # Disabled provider hides models and refuses resolve
        model_route.update_local_source("ds", status="disabled")
        self.assertEqual(model_route.list_active_local_models(), [])
        route, note = model_route.resolve("local/ds/deepseek-chat")
        self.assertIsNone(route)
        self.assertIn("disabled", note)

    def test_unusable_selection_is_reported_not_silently_rerouted(self):
        with self._select("gone"):
            route, note = model_route.resolve()
        self.assertIsNone(route)
        self.assertIn("not configured", note)

    # ── policy ─────────────────────────────────────────────────────────────

    def test_policy_can_forbid_direct_routes(self):
        model_route.save_route("ds", "custom", "https://api.deepseek.com/v1", "m", key="sk-secret-abcdef")
        model_route.set_local_activated(True)
        self.policy = {"directModel": "deny", "_org_policy": True}
        route, note = model_route.resolve("local/ds/m")
        self.assertIsNone(route)
        self.assertIn("organisation policy", note)

    def test_policy_host_allowlist(self):
        model_route.save_route("ds", "custom", "https://api.deepseek.com/v1", "m", key="sk-secret-abcdef")
        route = model_route.get_route("ds")
        self.assertIn("does not allow", model_route.policy_refusal(
            route, {"directModelHosts": ["api.openai.com"]}))
        self.assertEqual(model_route.policy_refusal(
            route, {"directModelHosts": ["*.deepseek.com"]}), "")

    # ── wire ───────────────────────────────────────────────────────────────

    def test_build_request_translates_gateway_payload(self):
        route = model_route.save_route("oa", "openai", "", "gpt-x", key="sk-test-1234567890")
        url, body, headers = model_route.build_request(route, {
            "systemPrompt": "SYS", "maxTokens": 500, "model": "priority",
            "provider": "ark", "injectToolGuide": True, "source": "cli",
            "messages": [{"role": "user", "content": "hi", "_ts": 1}],
            "tools": [{"type": "function", "function": {"name": "t"}}],
        })
        self.assertEqual(url, "https://api.openai.com/v1/chat/completions")
        self.assertEqual(body["model"], "gpt-x")
        self.assertEqual(body["messages"][0], {"role": "system", "content": "SYS"})
        self.assertEqual(body["messages"][1], {"role": "user", "content": "hi"})
        self.assertEqual(body["max_completion_tokens"], 500)
        self.assertNotIn("provider", body)
        self.assertNotIn("source", body)
        self.assertEqual(headers["Authorization"], "Bearer sk-test-1234567890")
        self.assertNotIn("Cookie", headers)

    def test_end_to_end_stream_through_explicit_local_activated_model(self):
        _FakeProvider.received = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeProvider)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}/v1"
        try:
            self.assertEqual(model_route.fetch_models(base, "sk-test-1234567890"),
                             ["m-big", "m-small"])
            with self.assertRaises(RuntimeError):
                model_route.fetch_models(base, "wrong")
            models = model_route.verify_local_provider(base, "sk-test-1234567890")
            model_route.save_local_source("my-local", label="LocalSrv", preset="custom",
                                          base_url=base, models=models, key="sk-test-1234567890")
            model_route.set_local_activated(True)
            session = {"headers": {"Authorization": "Bearer laintas-session"},
                       "cookies": {"sid": "laintas-cookie"}}
            with mock.patch.object(laintas_cli.usage_tracker, "record") as record:
                result = laintas_cli._call_backend_stream_impl(
                    session, "read a.txt", "SYS", "/tmp",
                    model_override="local/my-local/m-big",
                    messages=[{"role": "user", "content": "read a.txt"}],
                    tools_enabled=False)
        finally:
            server.shutdown()
            server.server_close()

        sent = _FakeProvider.received[0]
        self.assertEqual(sent["path"], "/v1/chat/completions")
        self.assertEqual(sent["headers"]["Authorization"], "Bearer sk-test-1234567890")
        self.assertNotIn("Cookie", sent["headers"])
        self.assertNotIn("laintas-session", json.dumps(sent))
        self.assertEqual(sent["body"]["model"], "m-big")

        self.assertFalse(result.get("error"), result)
        calls = result.get("tool_calls") or []
        self.assertEqual(len(calls), 1, result)
        billing = result.get("_billing") or {}
        self.assertEqual(billing.get("promptTokens"), 120)
        self.assertEqual(billing.get("billingDomain"), "direct")
        self.assertFalse(record.call_args.kwargs["official"])
        self.assertEqual(result["_budget"]["contextWindow"], 200000)

    # ── thinking gear and context window ──────────────────────────────────

    def test_gear_maps_to_reasoning_effort(self):
        route = model_route.save_route("oa", "openai", "", "gpt-x", key="sk-test-1234567890")
        def effort(gear, r=route):
            return model_route.build_request(r, {"reasoningEffort": gear})[1].get("reasoning_effort")
        self.assertEqual(effort("max"), "high")
        self.assertEqual(effort("none"), "minimal")
        self.assertIsNone(effort("auto"))
        model_route.mark_reasoning_unsupported("oa", "gpt-x")
        self.assertIsNone(effort("high", model_route.get_route("oa")))

    def test_window_is_per_model_and_user_settable(self):
        model_route.save_route("or", "custom", "https://openrouter.ai/api/v1", "a", key="k", windows={"a": 200000, "b": 0})
        self.assertEqual(model_route.get_route("or").context_window, 200000)
        model_route.set_route_model("or", "b")
        self.assertEqual(model_route.get_route("or").context_window, 0)
        model_route.set_route_model("or", "", 64000)
        self.assertEqual(model_route.get_route("or").context_window, 64000)

    def test_live_model_strips_local_prefix_for_status(self):
        import agent_loop
        with mock.patch.object(laintas_cli, "get_selected_model", return_value="local/or/vendor/model-x"):
            self.assertEqual(agent_loop._live_status_model(), "vendor/model-x")
        self.assertEqual(laintas_cli._model_display_name("local/or/vendor/model-x"), "vendor/model-x")

    def _serve(self):
        _FakeProvider.received = []
        server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeProvider)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/v1"

    def test_refused_reasoning_is_dropped_and_remembered(self):
        base = self._serve()
        catalog = model_route.fetch_catalog(base, "sk-test-1234567890")
        self.assertEqual(catalog, {"m-small": 0, "m-big": 200000})
        model_route.save_route("srv", "custom", base, "m-small",
                               key="sk-test-1234567890", windows=catalog)
        model_route.set_local_activated(True)
        with mock.patch.object(laintas_cli, "get_runtime_config",
                               side_effect=lambda k: "high" if k == "reasoning_effort" else 0), \
                mock.patch.object(laintas_cli.usage_tracker, "record"):
            result = laintas_cli._call_backend_stream_impl(
                {}, "hi", "SYS", "/tmp",
                model_override="local/srv/m-small",
                tools_enabled=False)
        self.assertFalse(result.get("error"), result)
        sent = [r["body"] for r in _FakeProvider.received]
        self.assertEqual(len(sent), 2)
        self.assertEqual(sent[0]["reasoning_effort"], "high")
        self.assertNotIn("reasoning_effort", sent[1])
        self.assertTrue(model_route.get_route("srv").reasoning_unsupported)

    def test_blocked_route_refuses_the_turn(self):
        model_route.save_route("ds", "custom", "https://api.deepseek.com/v1", "m", key="sk-secret-abcdef")
        model_route.set_local_activated(True)
        self.policy = {"directModel": "deny"}
        with mock.patch.object(laintas_cli.requests, "post") as post:
            result = laintas_cli._call_backend_stream_impl(
                {}, "hi", "SYS", "/tmp",
                model_override="local/ds/m",
                tools_enabled=False)
        post.assert_not_called()
        self.assertTrue(result["error"])
        self.assertEqual(result["error_code"], "model_route")

    # ── /model cleanup: parasitic route|add|remove are gone, /active owns BYOK ─

    def _model_command(self, *, fetched=None, fetch_error=None, current_override="glm-5.3"):
        store = {}
        prefs = model_route.terminal_preferences
        terminal = mock.Mock(stationed_agent_id="primary", model_override=current_override,
                             provider_override="")
        stack = [
            mock.patch.object(prefs, "get", side_effect=lambda k, d=None: store.get(k, d)),
            mock.patch.object(prefs, "set_value", side_effect=store.__setitem__),
            mock.patch.object(prefs, "delete", side_effect=lambda k: store.pop(k, None)),
            mock.patch.object(laintas_cli, "get_current_agent", return_value=None),
            mock.patch.object(laintas_cli, "get_terminal",
                              side_effect=lambda n: terminal if n == "term0" else None),
            mock.patch.object(laintas_cli, "set_terminal_model_selection"),
            mock.patch.object(laintas_cli, "set_model_selection"),
            mock.patch.object(laintas_cli, "_update_status_cache"),
            mock.patch.object(laintas_cli, "_rprompt_refill_model_cache"),
            mock.patch.object(laintas_cli, "run_cancellable_blocking",
                              side_effect=fetch_error,
                              return_value=(fetched or [], "test")),
        ]
        for patcher in stack:
            patcher.start()
            self.patches.append(patcher)
        return store

    def _run_model(self, *args):
        laintas_cli._cmd_model(["/model", *args], " ".join(args), {})

    def test_parasitic_model_byok_subcommands_are_removed(self):
        model_spec = next(s for s in laintas_cli.COMMAND_SPECS if s.name == "/model")
        for removed in ("route", "add", "remove"):
            self.assertNotIn(removed, model_spec.subcommands)
            self.assertNotIn(("/model", removed), laintas_cli._SLASH_ARG_RULES)
        self.assertFalse(hasattr(laintas_cli, "_cmd_model_route"))
        self.assertFalse(hasattr(laintas_cli, "_model_route_add"))

        # /active is registered as a private zero-arg command
        active_spec = next(s for s in laintas_cli.COMMAND_SPECS if s.name == "/active")
        self.assertIn("/activate", active_spec.aliases)
        self.assertIn(("/active",), laintas_cli._SLASH_ARG_RULES)
        self.assertTrue(laintas_cli._is_private_command("/active"))
        self.assertTrue(laintas_cli._is_private_command("/activate"))
        self.assertTrue(laintas_cli._is_private_command("/vault"))

    def test_picker_lists_local_activated_models_only_when_switch_is_on(self):
        model_route.save_local_source(
            "ds", label="DeepSeek", preset="deepseek",
            base_url="https://api.deepseek.com/v1",
            models=[{"id": "deepseek-chat", "context_window": 128000, "caps": ["chat"], "enabled": True}],
            key="sk-secret-abcdef",
        )
        # Switch OFF: only auto + backend model appear
        self._model_command(fetched=[{"id": "kimi-k2.7-code", "provider": ""}])
        seen_off = {}
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "select_dialog",
                                  side_effect=lambda labels, **kw: (seen_off.setdefault("labels", labels), None)[1]):
            self._run_model()
        self.assertEqual(len(seen_off["labels"]), 2)

        # Switch ON: local/ds/deepseek-chat appears with Activated · Local tag & stripped display name
        model_route.set_local_activated(True)
        self._model_command(
            fetched=[{"id": "kimi-k2.7-code", "provider": ""}],
            current_override="local/ds/deepseek-chat",
        )
        seen_on = {}

        def pick(labels, **kwargs):
            seen_on["labels"], seen_on["index"] = labels, kwargs.get("selected_index")
            return labels[-1]

        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "select_dialog", side_effect=pick):
            self._run_model()
        self.assertEqual(len(seen_on["labels"]), 3)
        self.assertIn("deepseek-chat", seen_on["labels"][2][0])
        self.assertNotIn("local/ds/", seen_on["labels"][2][0])
        self.assertIn("Activated · Local", seen_on["labels"][2][1])
        self.assertEqual(seen_on["index"], 2)
        laintas_cli.set_terminal_model_selection.assert_called_with(
            "term0", "local/ds/deepseek-chat", "local-keys")

    def test_picker_offers_local_activated_models_when_backend_fails_offline(self):
        model_route.save_local_source(
            "ds", label="DeepSeek", preset="deepseek",
            base_url="https://api.deepseek.com/v1",
            models=[{"id": "deepseek-chat", "context_window": 0, "caps": ["chat"], "enabled": True}],
            key="sk-secret-abcdef",
        )
        model_route.set_local_activated(True)
        self._model_command(fetch_error=RuntimeError("offline"))
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "select_dialog",
                                  side_effect=lambda labels, **_: labels[-1]):
            self._run_model()
        laintas_cli.set_terminal_model_selection.assert_called_with(
            "term0", "local/ds/deepseek-chat", "local-keys")


if __name__ == "__main__":
    unittest.main()
