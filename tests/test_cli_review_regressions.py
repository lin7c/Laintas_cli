"""Regression checks for turn isolation, MCP lifecycle and delivery semantics."""
import json
import threading
from unittest.mock import Mock, patch

import agent_loop
import auto_pilot
import laintas_cli as cli
import mcp_client as mc
import official_messages
from workflow_host import project


def test_cancelled_plan_does_not_escape_to_next_turn(monkeypatch):
    cfg = {"auto_pilot_enabled": True, "auto_pilot_auto_execute": True}
    get = cli.get_runtime_config
    save = auto_pilot.set_pending_plan

    def interrupt_after_plan(plan):
        save(plan)
        if plan:
            cli.get_user_interrupt_event().set()

    monkeypatch.setattr(cli, "get_runtime_config", lambda k: cfg[k] if k in cfg else get(k))
    monkeypatch.setattr(cli, "_start_bg_input_reader", Mock())
    monkeypatch.setattr(cli, "_stop_bg_input_reader", Mock())
    monkeypatch.setattr(cli, "get_current_agent", lambda: None)
    monkeypatch.setattr(auto_pilot, "classify_task", Mock(return_value=auto_pilot.PARALLEL_HINT))
    monkeypatch.setattr(auto_pilot, "decompose_task", Mock(return_value=["a", "b"]))
    monkeypatch.setattr(auto_pilot, "set_pending_plan", interrupt_after_plan)
    with patch.object(cli, "run_agent_loop") as run:
        try:
            result = cli._run_agent_loop_with_interrupt(Mock(), "old task", {}, {}, [])
            assert result["exit_reason"] == "interrupted"
            run.assert_not_called()
            assert auto_pilot.get_pending_plan() is None
        finally:
            save(None)
            cli.get_user_interrupt_event().clear()


def test_forced_tier_does_not_poison_automatic_budget(monkeypatch):
    monkeypatch.setattr(agent_loop, "compaction_budget",
                        lambda _: dict(window=4096, output=1024, reserved=3072))
    state = {}
    assert agent_loop.resolve_prompt_tier(state) == "minimal"
    assert agent_loop.resolve_prompt_tier(state, custom_template=True) == "full"
    assert agent_loop.resolve_prompt_tier(state) == "minimal"


def test_lite_includes_explicit_instructions(monkeypatch):
    from test_intent_loop import IntentLoopTestCase
    import mode_manager
    case = IntentLoopTestCase()
    case.setUp()
    try:
        case.working_turns = 0
        monkeypatch.setattr(agent_loop, "_startup_prompt_append", "EXPLICIT_LITE_INSTRUCTION")
        monkeypatch.setattr(mode_manager, "_session_mode", "lite")
        case.run_loop("short question")
        assert any("EXPLICIT_LITE_INSTRUCTION" in p for p in case.prompts())
    finally:
        case.tearDown()
        case.doCleanups()


def test_messages_timeout_must_not_post_again():
    client = Mock()
    client.call_tool.side_effect = TimeoutError
    with patch.object(official_messages, "_mcp_client", return_value=client), \
            patch("requests.post") as post:
        ok, message = official_messages.send_note(
            {"token": "test", "headers": {"Authorization": "Bearer test"}}, "https://laintas.com", title="T", body="B")
        assert not ok and "inbox" in message
        post.assert_not_called()


def test_messages_truncated_page_never_replaces_cache():
    client = Mock()
    session = {"token": "test"}
    rows = [{"slug": str(i)} for i in range(51)]
    with patch.object(official_messages, "_mcp_client", return_value=client), \
            patch("edge_mcp.unpack_tool_result", return_value=(
                True, {"messages": rows[:50], "total": 51}, "")), \
            patch("requests.get") as get:
        get.return_value.status_code = 200
        get.return_value.json.return_value = {"messages": rows}
        assert official_messages.fetch(session, "https://laintas.com") == rows
        assert get.call_args.kwargs["headers"] == {"Authorization": "Bearer test"}
        assert official_messages._site_auth(session, "https://custom.example.com") is None
        get.side_effect = TimeoutError
        assert official_messages.fetch(session, "https://laintas.com") is None


def test_model_endpoint_retains_query(monkeypatch):
    monkeypatch.setenv("WORKFLOW_MODEL", "test")
    monkeypatch.setenv("WORKFLOW_MODEL_URL", "https://example.test/chat?v=a%20b&v=c#ignored")
    with patch("http.client.HTTPSConnection") as conn:
        response = conn.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"choices":[{"message":{"content":"{}"}}]}'
        project._chat([], None, None)
        assert conn.return_value.request.call_args.args[1] == "/chat?v=a%20b&v=c"


def test_user_servers_never_inherit_builtin_trust(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    path.write_text(json.dumps({"servers": {"demo": {
        "command": "demo", "builtin": True, "local_adapter": "invalid:factory"}}}))
    monkeypatch.setattr(mc, "CONFIG_PATH", path)
    monkeypatch.setattr(mc, "MCP_AVAILABLE", True)
    mgr = mc.MCPManager()
    cfg = mgr.load_config()["servers"]["demo"]
    assert not cfg.get("builtin") and not cfg.get("local_adapter")
    with patch.object(mc.trust_store, "extension_status", return_value={"trusted": False}):
        for connect in (mgr.connect, mgr.connect_async):
            assert "not trusted" in connect("demo")[1]


def test_bad_mcp_file_preserved(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    monkeypatch.setattr(mc, "CONFIG_PATH", path)
    for damaged in ('{"servers":{},}', '{"servers":[]}', 'null', '{"unexpected":1}'):
        path.write_text(damaged)
        assert not mc.MCPManager().set_server_enabled("storage", False)[0]
        assert path.read_text() == damaged


def test_same_name_user_server_survives_toggle(tmp_path, monkeypatch):
    path = tmp_path / "mcp.json"
    monkeypatch.setattr(mc, "CONFIG_PATH", path)
    custom = {"command": "demo", "args": ["custom"]}
    path.write_text(json.dumps({"servers": {"storage": custom}}))
    mgr = mc.MCPManager()
    assert mgr.load_config()["servers"]["storage"]["command"] == "demo"
    assert mgr.set_server_enabled("storage", False)[0]
    assert mgr.load_raw_config()["servers"]["storage"] == dict(custom, enabled=False)


def test_disabled_during_adapter_connection(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "CONFIG_PATH", tmp_path / "mcp.json")
    mgr = mc.MCPManager()
    started, release = threading.Event(), threading.Event()

    def blocked(_):
        started.set()
        release.wait(3)
        return [Mock()]

    with patch("storage_mcp_bridge.register_tools", blocked), patch.object(mc, "get_registry") as registry:
        worker = threading.Thread(target=mgr.connect, args=("storage",))
        worker.start()
        try:
            assert started.wait(2)
            assert mgr.set_server_enabled("storage", False)[0]
        finally:
            release.set()
            worker.join(3)
        assert mgr.servers["storage"].status == "down"
        registry.return_value.register.assert_not_called()


def test_manager_available_without_sdk():
    with patch.object(mc, "MCP_AVAILABLE", False), patch.object(cli.sys.stdin, "isatty", return_value=True), \
            patch.object(cli, "show_mcp_manager") as show:
        cli._cmd_mcp(["/mcp"])
        show.assert_called_once()


def test_execute_loads_storage_and_media_then_unregisters(tmp_path, monkeypatch):
    import tools
    from types import SimpleNamespace

    monkeypatch.setattr(mc, "CONFIG_PATH", tmp_path / "mcp.json")
    monkeypatch.setattr(mc, "MCP_AVAILABLE", True)
    mgr = mc.MCPManager()
    monkeypatch.setattr(mc, "get_manager", lambda: mgr)
    monkeypatch.setattr(cli, "get_loop_deps", lambda: None)

    async def list_media(srv):
        assert srv.name == "media"
        srv.tools = [SimpleNamespace(name="generate_image", description="test", inputSchema={})]

    def observe(*args, **kwargs):
        names = {t.name for t in tools.get_registry().list()}
        assert {"mcp.storage.list", "mcp.media.generate_image"} <= names
        return {"success": True}

    monkeypatch.setattr(mgr, "_connect_async", list_media)
    monkeypatch.setattr(cli, "run_agent_loop", observe)
    assert cli.run_execute_mode("check", {}, 0) == 0
    assert not mgr._thread.is_alive()
    assert not any(t.source in {"mcp:media", "mcp:storage"} for t in tools.get_registry().list())


def test_disabled_remote_connection_can_be_replaced_immediately(tmp_path, monkeypatch):
    import asyncio

    monkeypatch.setattr(mc, "CONFIG_PATH", tmp_path / "mcp.json")
    monkeypatch.setattr(mc, "MCP_AVAILABLE", True)
    started, retired = threading.Event(), threading.Event()
    mgr = mc.MCPManager()

    async def waiting(srv):
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            retired.set()

    async def replacement(srv):
        srv.tools = []

    monkeypatch.setattr(mgr, "_connect_async", waiting)
    worker = threading.Thread(target=mgr.connect, args=("media",))
    worker.start()
    try:
        assert started.wait(3)
        assert mgr.set_server_enabled("media", False)[0]
        assert retired.wait(3)
        assert mgr.servers["media"].status == "down"
        monkeypatch.setattr(mgr, "_connect_async", replacement)
        assert mgr.set_server_enabled("media", True)[0]
        assert mgr.connect("media")[0]
        worker.join(3)
        assert not worker.is_alive()
        assert mgr.servers["media"].status == "up"
    finally:
        mgr.shutdown()
        worker.join(3)


def test_zero_budget_without_tokenizer(monkeypatch):
    import tokenizer
    import prompt_budget
    monkeypatch.setattr(tokenizer, "_encoder_for_model", lambda model: None)
    clipped = prompt_budget.fit_text("hello", 0, "truncate", tokenizer.count_tokens)
    assert tokenizer.count_tokens(clipped) == 0
    assert tokenizer.count_tokens("a") == 1


def test_com_rejects_input_and_reads_for_inactive_sessions():
    from test_com_app import _load_com_server
    com = _load_com_server()
    with patch.object(com, "_bridge_request", return_value=(200, {})) as bridge:
        assert com.send_terminal_input({"name": "term0", "session": "other", "keys": "a"})[0] == 409
        assert com.read_snapshot("term0", "other")[0] == 409
        bridge.assert_not_called()
        assert com.send_terminal_input({"name": "term0", "keys": "a"})[0] == 200
        assert bridge.call_args.kwargs["session_id"] == com.current_session_id()
