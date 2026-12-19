"""A stream that dies mid-answer must become a truncated turn, not a lost one.

Reasoning turns stream for a long time before the transport gives up — the read
timeout, a key whose upstream cuts long thinking streams, a dropped connection.
Everything received was paid for; throwing it away is the most expensive and
least useful possible outcome.
"""

import unittest
from unittest import mock

import backend_profiles
import laintas_cli
import requests


def _sse(*events):
    """Render events as SSE lines the way the gateway does."""
    import json
    out = []
    for e in events:
        out.append("data: " + json.dumps(e))
    return out


class _FakeResponse:
    """Streams the given lines, then raises `boom` if one was supplied."""

    def __init__(self, lines, boom=None):
        self.status_code = 200
        self.headers = {}
        self._lines = lines
        self._boom = boom

    def iter_lines(self, *a, **kw):
        for line in self._lines:
            yield line
        if self._boom is not None:
            raise self._boom

    def close(self):
        pass


def _run(lines, boom=None):
    profile = backend_profiles.BackendProfile(
        "custom", "custom", "https://ai.example.com")
    with mock.patch.object(laintas_cli, "get_backend_profile", return_value=profile), \
            mock.patch.object(laintas_cli.requests, "post",
                              return_value=_FakeResponse(lines, boom)), \
            mock.patch.object(laintas_cli, "get_selected_model", return_value=""), \
            mock.patch.object(laintas_cli, "get_selected_provider", return_value=""):
        return laintas_cli.call_backend_stream(
            {}, "hello", "system", "/tmp", tools_enabled=False)


class ReasoningGearFrameTests(unittest.TestCase):
    def test_gear_frame_reaches_on_chunk_and_not_the_reply(self):
        profile = backend_profiles.BackendProfile(
            "custom", "custom", "https://ai.example.com")
        chunks = []
        lines = _sse(
            {"_reasoning": {"requested": "max", "effective": "max",
                            "upstream": "ark-coding"}},
            {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]},
        )
        with mock.patch.object(laintas_cli, "get_backend_profile", return_value=profile), \
                mock.patch.object(laintas_cli.requests, "post",
                                  return_value=_FakeResponse(lines)), \
                mock.patch.object(laintas_cli, "get_selected_model", return_value=""), \
                mock.patch.object(laintas_cli, "get_selected_provider", return_value=""):
            result = laintas_cli.call_backend_stream(
                {}, "hello", "system", "/tmp", tools_enabled=False,
                on_chunk=lambda field, value: chunks.append((field, value)))

        self.assertIn(("gear", "max"), chunks)
        self.assertEqual(result["reply"], "ok")


class StreamSalvageTests(unittest.TestCase):
    def test_context_receipt_is_requested_and_captured_out_of_band(self):
        profile = backend_profiles.BackendProfile(
            "custom", "custom", "https://ai.example.com")
        capture = {}
        lines = _sse(
            {"_context": {
                "verified": True, "effective_system_prompt": "final system",
                "messages": [{"role": "system", "content": "final system"}],
                "tools": [],
            }},
            {"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]},
        )
        with mock.patch.object(laintas_cli, "get_backend_profile", return_value=profile), \
                mock.patch.object(laintas_cli.requests, "post",
                                  return_value=_FakeResponse(lines)) as post, \
                mock.patch.object(laintas_cli, "get_selected_model", return_value=""), \
                mock.patch.object(laintas_cli, "get_selected_provider", return_value=""):
            result = laintas_cli.call_backend_stream(
                {}, "hello", "local system", "/tmp", tools_enabled=False,
                context_capture=capture)

        self.assertEqual(result["reply"], "ok")
        self.assertTrue(post.call_args.kwargs["json"]["contextReceipt"])
        self.assertEqual(capture["client_payload"]["systemPrompt"], "local system")
        self.assertEqual(
            capture["gateway_receipt"]["effective_system_prompt"], "final system")

    def test_timeout_after_content_keeps_the_partial_answer(self):
        lines = _sse(
            {"choices": [{"delta": {"content": "I checked the first module and "}}]},
            {"choices": [{"delta": {"content": "found one leak in the reader"}}]},
        )
        result = _run(lines, boom=requests.Timeout("read timed out"))

        self.assertFalse(result["error"])
        self.assertFalse(result["done"])
        self.assertTrue(result["_truncated"])
        self.assertEqual(result["_truncation_kind"], "stream_timeout")
        self.assertIn("found one leak in the reader", result["reply"])

    def test_timeout_before_any_content_is_still_an_error(self):
        result = _run([], boom=requests.Timeout("read timed out"))

        self.assertTrue(result["error"])
        self.assertTrue(result["done"])
        self.assertNotIn("_truncated", result)

    def test_half_written_tool_call_is_dropped_not_executed(self):
        lines = _sse(
            {"choices": [{"delta": {"content": "writing the file now"}}]},
            {"choices": [{"delta": {"tool_calls": [{
                "index": 0, "id": "call_1", "type": "function",
                "function": {"name": "fs.write",
                             "arguments": '{"path": "/etc/hosts", "content": "half'},
            }]}}]},
        )
        result = _run(lines, boom=requests.ConnectionError("connection reset"))

        self.assertTrue(result["_truncated"])
        self.assertEqual(result["tool_calls"], [])   # never run a half-written write
        self.assertIn("writing the file now", result["reply"])

    def test_upstream_error_after_content_is_marked_truncated(self):
        """The gateway streamed content, then reported the upstream died. That
        partial must not pass as a finished answer."""
        lines = _sse(
            {"choices": [{"delta": {"content": "Here is the first half"}}]},
            {"error": "Upstream ended the response early",
             "details": "The model provider closed the stream."},
        )
        result = _run(lines)

        self.assertFalse(result["error"])
        self.assertTrue(result["_truncated"])
        self.assertEqual(result["_truncation_kind"], "stream_dropped")
        self.assertIn("Here is the first half", result["reply"])
        self.assertIn("closed the stream", result["_truncation_detail"])


class StreamPreviewRenderingTests(unittest.TestCase):
    def test_stream_preview_filters_blank_lines_handles_tabs_and_keeps_off_hint(self):
        import agent_loop
        import laintas_cli
        from io import StringIO
        from rich.console import Console

        # Verify /stream command arg validation
        out = StringIO()
        with mock.patch.object(laintas_cli, "console", Console(file=out, force_terminal=False)), \
                mock.patch.object(laintas_cli.terminal_preferences, "set_ui_preference"):
            laintas_cli.handle_meta_command("/stream one extra", mock.Mock(), {})
            self.assertIn("Usage: /stream", out.getvalue())

        captured_renderables = []

        def fake_call_stream_live(console, wrapper, call_fn):
            res = call_fn()
            captured_renderables.append(wrapper.__rich__())
            return res

        def make_deps(backend_fn):
            from rich.markdown import Markdown
            return agent_loop.LoopDeps(
                read_file=lambda _p: None,
                append_file=lambda _p, _c: None,
                write_file=lambda _p, _c: None,
                strip_ansi=lambda s: s,
                generate_prompt=lambda: "sys",
                call_backend=backend_fn,
                SubTerminalSession=mock.Mock,
                display_command_output=lambda *a, **k: None,
                display_sub_terminal_preview=lambda *a, **k: None,
                display_file_diff=lambda *a, **k: None,
                console=Console(file=StringIO(), width=60, force_terminal=False),
                Markdown=Markdown,
            )

        orig_preview = agent_loop.get_runtime_config("stream_preview")
        try:
            # 1) mode='one': trailing blank lines must NOT blank out the single preview row;
            #    tabs must be expanded/cropped with no_wrap=True.
            agent_loop.set_runtime_config("stream_preview", "one")
            captured_renderables.clear()

            def fake_backend_one(*args, on_chunk=None, **kwargs):
                if on_chunk:
                    on_chunk("reply", "alpha\tbeta\n\n   \n")
                return {"reply": "alpha\tbeta\n\n   \n", "done": True}

            deps = make_deps(fake_backend_one)
            with mock.patch.object(agent_loop, "_call_stream_live", side_effect=fake_call_stream_live), \
                    mock.patch.object(agent_loop.append_input, "current", return_value=None):
                agent_loop.run_agent_loop(
                    deps, "hi", {}, {}, [], events_cb=lambda _ev: None,
                )
            self.assertTrue(captured_renderables)
            preview_text = captured_renderables[0].renderables[1]
            self.assertIn("alpha", preview_text.plain)
            self.assertNotIn("\t", preview_text.plain)
            self.assertTrue(preview_text.no_wrap)

            # 2) mode='off': slow-thinking hint is still rendered when present.
            agent_loop.set_runtime_config("stream_preview", "off")
            captured_renderables.clear()

            def fake_backend_off(*args, on_chunk=None, **kwargs):
                return {"reply": "", "done": True}

            deps = make_deps(fake_backend_off)
            with mock.patch.object(agent_loop, "_call_stream_live", side_effect=fake_call_stream_live), \
                    mock.patch.object(agent_loop, "_slow_thinking_hint", return_value="Still thinking on high gear…"), \
                    mock.patch.object(agent_loop.append_input, "current", return_value=None):
                agent_loop.run_agent_loop(
                    deps, "hi", {}, {}, [], events_cb=lambda _ev: None,
                )
            self.assertTrue(captured_renderables)
            self.assertEqual(len(captured_renderables[0].renderables), 2)
            self.assertIn("Still thinking", captured_renderables[0].renderables[1].plain)
        finally:
            agent_loop.set_runtime_config("stream_preview", orig_preview)


if __name__ == "__main__":
    unittest.main()
