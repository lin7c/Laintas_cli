"""Tests for the Tier-1 ResourceBrowser TUIs: /tools, /web, /app, and /extensions."""

import threading
import time
import types
import unittest
from unittest import mock

import app_host
import laintas_cli
import resource_tuis
import tools


class ToolsTuiTests(unittest.TestCase):
    def _make_registry(self):
        reg = tools.ToolRegistry()
        reg.register(tools.Tool(
            name="fs.read",
            description="Read a local file",
            schema={
                "type": "object",
                "required": ["path"],
                "properties": {"path": {"type": "string", "description": "File path to read"}},
            },
            invoke=lambda p, c: {"ok": True},
            source="builtin",
            capabilities=frozenset({"fs.read"}),
        ))
        reg.register(tools.Tool(
            name="mcp.storage.list",
            description="List cloud files",
            schema={"type": "object", "properties": {"prefix": {"type": "string"}}},
            invoke=lambda p, c: {"ok": True},
            source="mcp:storage",
            capabilities=frozenset({"network"}),
        ))
        reg.register(tools.Tool(
            name="skill.demo.ping",
            description="Ping a service",
            schema={"type": "object", "properties": {}},
            invoke=lambda p, c: {"ok": True},
            source="skill:demo",
            capabilities=frozenset({"core.other"}),
        ))
        return reg

    def test_bare_tools_opens_tui_on_tty_and_table_without_tty(self):
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "show_tools_browser") as show:
            laintas_cli._cmd_tools()
        show.assert_called_once()

        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=False), \
                mock.patch.object(laintas_cli, "show_tools_browser") as show, \
                mock.patch.object(laintas_cli.console, "print") as out:
            laintas_cli._cmd_tools()
        show.assert_not_called()
        self.assertTrue(out.called)

    def test_tools_browser_lists_searches_inspects_and_runs(self):
        reg = self._make_registry()
        browser = resource_tuis.build_tools_browser(registry=reg)
        items = list(browser.load_items())
        self.assertEqual([i.key for i in items], ["fs.read", "mcp.storage.list", "skill.demo.ping"])
        self.assertEqual([i.badge for i in items], ["BUILTIN", "MCP", "SKILL"])

        # '/' search matches by parameter name and capability.
        self.assertTrue(browser.searchable)
        browser.items = items
        browser._list_query = "prefix"
        browser._filter(reset=True)
        self.assertEqual([i.key for i in browser.filtered], ["mcp.storage.list"])

        detail = browser.load_detail(items[0])
        text = "\n".join(line.text for line in detail.lines)
        self.assertIn("File path to read", text)
        self.assertIn("JSON SCHEMA", text)
        self.assertIn("/      search tools", text)

        actions = {a.name: a for a in browser.actions}
        self.assertEqual(actions["run"].key, "enter")
        res = actions["run"].handler(items[1])
        self.assertTrue(res.close)
        self.assertEqual(res.value, "mcp.storage.list")


class WebTuiTests(unittest.TestCase):
    def _fake_ws(self):
        ws = mock.Mock()
        ws.load_engine_registry.return_value = (
            {
                "tavily": {"name": "tavily", "kind": "builtin", "cost": "free", "describe": "Tavily free"},
                "laintas_gateway": {"name": "laintas_gateway", "kind": "builtin", "cost": "metered", "describe": "Laintas MCP"},
            },
            [],
        )
        ws.resolve_chain.return_value = (["tavily", "laintas_gateway"], [])
        ws.engine_health.return_value = [
            {"engine": "tavily", "cost": "free", "usable": True, "reason": ""},
            {"engine": "laintas_gateway", "cost": "metered", "usable": False, "reason": "not signed in"},
        ]
        ws.search.return_value = {
            "ok": True,
            "result": [{"title": "Python Docs", "url": "https://docs.python.org", "snippet": "urllib parse"}],
        }
        ws.write_engine_template.return_value = (True, "/tmp/search_engines.json")
        return ws

    def _fake_cookie(self):
        cs = mock.Mock()
        cs.enabled.return_value = True
        cs.stats.return_value = {"egress": "direct", "usable": 2, "total": 2}
        cs.summary.return_value = [("example.com", 2)]
        cs.clear.return_value = 2
        return cs

    def test_web_dispatch_opens_tui_for_bare_web_but_keeps_status_and_search_query(self):
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "show_web_browser") as show:
            laintas_cli._cmd_web(["/web"])
        show.assert_called_once()

        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "_web_status") as status, \
                mock.patch.object(laintas_cli, "show_web_browser") as show:
            laintas_cli._cmd_web(["/web", "status"])
        status.assert_called_once()
        show.assert_not_called()

        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "_web_try") as try_fn, \
                mock.patch.object(laintas_cli, "show_web_browser") as show:
            laintas_cli._cmd_web(["/search", "python", "asyncio"])
        try_fn.assert_called_once()
        show.assert_not_called()

    def test_web_browser_probes_async_searches_and_double_taps_cookie_clear(self):
        ws = self._fake_ws()
        cs = self._fake_cookie()
        cfg = {
            "search_engine": "auto",
            "search_proxy": "",
            "search_proxy_mode": "auto",
            "fetch_render": "auto",
            "fetch_unlock": True,
            "fetch_wayback": True,
        }
        browser = resource_tuis.build_web_browser(
            ws_module=ws, cookie_module=cs, get_config=cfg.get)
        items = list(browser.load_items())
        by_key = {i.key: i for i in items}
        self.assertIn("__overview__", by_key)
        self.assertEqual(by_key["engine:tavily"].badge, "FREE")
        self.assertEqual(by_key["engine:laintas_gateway"].badge, "METERED")
        self.assertIn("__cookies__", by_key)

        # Dynamic Enter label matches selected row.
        browser.items = items
        browser.filtered = items
        browser.selected = items.index(by_key["__overview__"])
        self.assertEqual(browser._current_primary_label(), "Test all")
        browser.selected = items.index(by_key["engine:tavily"])
        self.assertEqual(browser._current_primary_label(), "Test")
        browser.selected = items.index(by_key["__cookies__"])
        self.assertEqual(browser._current_primary_label(), "Details")

        # Probe tavily asynchronously and verify result lands.
        actions = {a.name: a for a in browser.actions}
        res = actions["test"].handler(by_key["engine:tavily"])
        self.assertTrue(res.refresh)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            cur = {i.key: i for i in browser.load_items()}["engine:tavily"]
            if cur.status.startswith("ok"):
                break
            time.sleep(0.02)
        cur = {i.key: i for i in browser.load_items()}["engine:tavily"]
        self.assertTrue(cur.status.startswith("ok"), cur.status)

        # Cookie clear refuses before arming when empty, and requires double tap when populated.
        cs.stats.return_value = {"egress": "direct", "usable": 0, "total": 0}
        r0 = actions["clear_cookies"].handler(by_key["__cookies__"])
        self.assertIn("No clearance cookies", r0.message)
        cs.stats.return_value = {"egress": "direct", "usable": 2, "total": 2}
        r1 = actions["clear_cookies"].handler(by_key["__cookies__"])
        self.assertIn("Press c again", r1.message)
        cs.clear.assert_not_called()
        r2 = actions["clear_cookies"].handler(by_key["__cookies__"])
        self.assertIn("Cleared 2", r2.message)
        cs.clear.assert_called_once_with("")

        # Init template works.
        r_init = actions["init"].handler(by_key["__overview__"])
        self.assertIn("search_engines.json", r_init.message)


class AppTuiTests(unittest.TestCase):
    def _manifest(self, name, scope="user", app_url=""):
        return types.SimpleNamespace(
            name=name,
            scope=scope,
            source=f"/tmp/{name}.json",
            description=f"{name} description",
            command=f"run-{name}",
            persistence="none",
            app_url=app_url,
            raw={"name": name, "command": f"run-{name}"},
        )

    def test_bare_app_opens_manager_on_tty_and_table_without_tty(self):
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "show_app_manager") as show:
            laintas_cli._cmd_app(["/app"], mock.Mock())
        show.assert_called_once()

        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=False), \
                mock.patch.object(laintas_cli, "show_app_manager") as show, \
                mock.patch.object(laintas_cli.console, "print"):
            laintas_cli._cmd_app(["/app"], mock.Mock())
        show.assert_not_called()

    def test_app_browser_dynamic_enter_async_stop_and_remove_guards(self):
        m_bundled = self._manifest("com", scope="bundled")
        m_web = self._manifest("dashboard", scope="user", app_url="http://127.0.0.1:4100")
        m_user = self._manifest("notes", scope="user")
        manifests = {"com": m_bundled, "dashboard": m_web, "notes": m_user}
        market = [
            {"id": "laintas/com", "name": "com", "version": "0.2.2", "source": "official", "description": "dup"},
            {"id": "laintas/board", "name": "board", "version": "0.1.0", "source": "official", "description": "Kanban"},
        ]
        running_set = {"dashboard"}
        stopped = []

        def fake_get_terminal(name):
            if name in running_set:
                return types.SimpleNamespace(
                    name=name,
                    command=app_host.terminal_command(name),
                    session=types.SimpleNamespace(is_alive=lambda: True),
                )
            return None

        def fake_stop(name):
            stopped.append(name)
            running_set.discard(name)
            return True

        with mock.patch.object(app_host, "discover_manifests", return_value=(manifests, [])), \
                mock.patch.object(app_host, "is_trusted", side_effect=lambda m: m.name in {"com", "dashboard"}):
            browser = resource_tuis.build_app_browser(
                cwd="/tmp",
                get_terminal=fake_get_terminal,
                get_log_text=lambda n: f"log for {n}",
                stop_app=fake_stop,
                marketplace_loader=lambda: market,
                load_marketplace=True,
                async_stop=True,
            )
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                keys = [i.key for i in browser.load_items()]
                if "market:laintas/board" in keys:
                    break
                time.sleep(0.02)

            items = list(browser.load_items())
            by_key = {i.key: i for i in items}
            self.assertIn("com", by_key)
            self.assertIn("dashboard", by_key)
            self.assertIn("notes", by_key)
            self.assertIn("market:laintas/board", by_key)
            self.assertNotIn("market:laintas/com", by_key)
            self.assertEqual(by_key["notes"].status, "untrusted")
            self.assertEqual(by_key["dashboard"].status, "running")

            # Verify dynamic Enter footer labels match each row's exact behavior.
            browser.items = items
            browser.filtered = items
            browser.selected = items.index(by_key["com"])
            self.assertEqual(browser._current_primary_label(), "Start")
            browser.selected = items.index(by_key["dashboard"])
            self.assertEqual(browser._current_primary_label(), "Show URL")
            browser.selected = items.index(by_key["notes"])
            self.assertEqual(browser._current_primary_label(), "Trust")
            browser.selected = items.index(by_key["market:laintas/board"])
            self.assertEqual(browser._current_primary_label(), "Install")

            actions = {a.name: a for a in browser.actions}
            # Enter on untrusted app opens trust review.
            res_untrusted = actions["primary"].handler(by_key["notes"])
            self.assertTrue(res_untrusted.close)
            self.assertEqual(res_untrusted.value, ("trust", "notes"))

            # Enter on stopped trusted app starts it.
            res_start = actions["primary"].handler(by_key["com"])
            self.assertTrue(res_start.close)
            self.assertEqual(res_start.value, ("start", "com"))

            # Enter on running web app shows URL and does NOT stop it.
            res_web = actions["primary"].handler(by_key["dashboard"])
            self.assertFalse(res_web.close)
            self.assertIn("http://127.0.0.1:4100", res_web.message)
            self.assertIn("dashboard", running_set)

            # Enter on running interactive app enters its sub-terminal instead of stopping it.
            running_set.add("com")
            items_running = list(browser.load_items())
            by_key_running = {i.key: i for i in items_running}
            browser.items = items_running
            browser.filtered = items_running
            browser.selected = items_running.index(by_key_running["com"])
            self.assertEqual(browser._current_primary_label(), "Open")
            res_open = actions["primary"].handler(by_key_running["com"])
            self.assertTrue(res_open.close)
            self.assertEqual(res_open.value, ("enter", "com"))
            self.assertIn("com", running_set)

            # Dedicated x stops asynchronously without blocking.
            res_stop = actions["stop"].handler(by_key_running["com"])
            self.assertIn("Stopping 'com'", res_stop.message)
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline and "com" in running_set:
                time.sleep(0.01)
            self.assertNotIn("com", running_set)
            self.assertIn("com", stopped)

            # Bundled app remove is refused immediately without arming.
            res_rem_bundled = actions["remove"].handler(by_key["com"])
            self.assertIn("bundled app", res_rem_bundled.message)
            self.assertNotIn("Press d again", res_rem_bundled.message)

            # Bundled app trust is a no-op; user app trust closes with ("trust", "notes").
            self.assertFalse(actions["trust"].handler(by_key["com"]).close)
            res_trust = actions["trust"].handler(by_key["notes"])
            self.assertTrue(res_trust.close)
            self.assertEqual(res_trust.value, ("trust", "notes"))

            # Marketplace item closes with ("install", "laintas/board").
            res_inst = actions["primary"].handler(by_key["market:laintas/board"])
            self.assertTrue(res_inst.close)
            self.assertEqual(res_inst.value, ("install", "laintas/board"))

    def test_app_browser_local_mode_never_fetches_marketplace(self):
        resource_tuis._MARKET_CATALOG_CACHE.clear()
        m_user = self._manifest("notes", scope="user")
        loader = mock.Mock(return_value=[])
        with mock.patch.object(app_host, "discover_manifests", return_value=({"notes": m_user}, [])), \
                mock.patch.object(app_host, "is_trusted", return_value=True):
            browser = resource_tuis.build_app_browser(
                cwd="/tmp",
                get_terminal=lambda n: None,
                get_log_text=lambda n: "",
                stop_app=lambda n: True,
                marketplace_loader=loader,
                load_marketplace=False,
            )
            items = list(browser.load_items())
            self.assertEqual([i.key for i in items], ["notes"])
            loader.assert_not_called()
            detail = "\n".join(line.text for line in browser.load_detail(items[0]).lines)
            self.assertIn("/app market", detail)

    def test_app_browser_market_mode_shows_loading_row(self):
        resource_tuis._MARKET_CATALOG_CACHE.clear()
        gate = threading.Event()

        def _blocked():
            gate.wait(5)
            return []

        with mock.patch.object(app_host, "discover_manifests", return_value=({}, [])):
            browser = resource_tuis.build_app_browser(
                cwd="/tmp",
                get_terminal=lambda n: None,
                get_log_text=lambda n: "",
                stop_app=lambda n: True,
                marketplace_loader=_blocked,
                load_marketplace=True,
            )
            try:
                keys = [i.key for i in browser.load_items()]
                self.assertIn("market:loading", keys)
            finally:
                gate.set()

    def test_app_market_subcommand_opens_market_browser_on_tty(self):
        with mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "show_app_manager") as show:
            laintas_cli._cmd_app(["/app", "market"], mock.Mock())
        show.assert_called_once()
        self.assertTrue(show.call_args.kwargs.get("market"))


class ExtensionsTuiTests(unittest.TestCase):
    def test_extensions_browser_lists_installed_and_market_with_disclosure_untrust_and_remove(self):
        mgr = mock.Mock()
        mgr.list_installed.return_value = [
            {"name": "alpha", "version": "1.0.0", "trusted": True, "scope": "global", "source": "official", "description": "Alpha ext"},
            {"name": "beta", "version": "0.3.0", "trusted": False, "scope": "project", "source": "community", "description": "Beta ext"},
        ]
        mgr.list_available.return_value = [
            {"id": "laintas/alpha", "name": "alpha", "version": "1.0.0", "source": "official", "description": "dup"},
            {"id": "community/gamma", "name": "gamma", "version": "0.1.0", "source": "community", "description": "Gamma tool"},
        ]
        mgr.disclosure.return_value = {
            "name": "alpha",
            "version": "1.0.0",
            "publisher": "laintas",
            "capabilities": ["network"],
            "tool_namespace": "extension.alpha.",
            "skills": [{"name": "alpha-helper", "description": "help"}],
            "path": "/tmp/alpha",
            "files": 3,
        }
        mgr.untrust.return_value = (True, "Untrusted alpha.")
        mgr.uninstall.return_value = True

        browser = resource_tuis.build_extensions_browser(
            mgr=mgr,
            observer_health=lambda: {"alpha": {"errors": 2, "last_error": "boom", "slow": 0, "max_ms": 0}},
            load_marketplace=True,
        )
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if "market:community/gamma" in [i.key for i in browser.load_items()]:
                break
            time.sleep(0.02)

        items = list(browser.load_items())
        by_key = {i.key: i for i in items}
        self.assertEqual(by_key["alpha"].status, "errors (2)")
        self.assertEqual(by_key["beta"].status, "untrusted")
        self.assertIn("market:community/gamma", by_key)
        self.assertNotIn("market:laintas/alpha", by_key)

        # Dynamic Enter labels match each row.
        browser.items = items
        browser.filtered = items
        browser.selected = items.index(by_key["alpha"])
        self.assertEqual(browser._current_primary_label(), "Review")
        browser.selected = items.index(by_key["beta"])
        self.assertEqual(browser._current_primary_label(), "Trust")
        browser.selected = items.index(by_key["market:community/gamma"])
        self.assertEqual(browser._current_primary_label(), "Install")

        # Detail includes real disclosure() fields and observer health.
        detail_alpha = "\n".join(line.text for line in browser.load_detail(by_key["alpha"]).lines)
        self.assertIn("extension.alpha.*", detail_alpha)
        self.assertIn("alpha-helper", detail_alpha)
        self.assertIn("network", detail_alpha)
        self.assertIn("boom", detail_alpha)
        detail_gamma = "\n".join(line.text for line in browser.load_detail(by_key["market:community/gamma"]).lines)
        self.assertIn("unreviewed", detail_gamma)

        # Search filters across installed and marketplace.
        browser.items = items
        browser._list_query = "gamma"
        browser._filter(reset=True)
        self.assertEqual([i.key for i in browser.filtered], ["market:community/gamma"])

        actions = {a.name: a for a in browser.actions}
        res_trust = actions["primary"].handler(by_key["beta"])
        self.assertTrue(res_trust.close)
        self.assertEqual(res_trust.value, ("trust", "beta"))

        res_inst = actions["primary"].handler(by_key["market:community/gamma"])
        self.assertTrue(res_inst.close)
        self.assertEqual(res_inst.value, ("install", "community/gamma"))

        # Untrust works in-place for trusted extensions and guards untrusted ones.
        r_untrust_noop = actions["untrust"].handler(by_key["beta"])
        self.assertIn("not trusted", r_untrust_noop.message)
        r_untrust = actions["untrust"].handler(by_key["alpha"])
        self.assertTrue(r_untrust.refresh)
        mgr.untrust.assert_called_once_with("alpha")

        # Remove requires double tap.
        r1 = actions["remove"].handler(by_key["beta"])
        self.assertIn("Press d again", r1.message)
        mgr.uninstall.assert_not_called()
        r2 = actions["remove"].handler(by_key["beta"])
        self.assertTrue(r2.refresh)
        mgr.uninstall.assert_called_once_with("beta")

    def test_extensions_browser_local_mode_never_fetches_marketplace(self):
        resource_tuis._MARKET_CATALOG_CACHE.clear()
        mgr = mock.Mock()
        mgr.list_installed.return_value = [
            {"name": "alpha", "version": "1.0.0", "trusted": True, "scope": "global", "source": "official", "description": "Alpha ext"},
        ]
        mgr.disclosure.return_value = {}
        browser = resource_tuis.build_extensions_browser(
            mgr=mgr, observer_health=lambda: {}, load_marketplace=False)
        items = list(browser.load_items())
        self.assertEqual([i.key for i in items], ["alpha"])
        mgr.list_available.assert_not_called()
        detail = "\n".join(line.text for line in browser.load_detail(items[0]).lines)
        self.assertIn("/extensions market", detail)

    def test_extensions_browser_market_mode_shows_loading_row(self):
        resource_tuis._MARKET_CATALOG_CACHE.clear()
        gate = threading.Event()
        mgr = mock.Mock()
        mgr.list_installed.return_value = []

        def _blocked(source="all"):
            gate.wait(5)
            return []

        mgr.list_available.side_effect = _blocked
        browser = resource_tuis.build_extensions_browser(
            mgr=mgr, observer_health=lambda: {}, load_marketplace=True)
        try:
            keys = [i.key for i in browser.load_items()]
            self.assertIn("market:loading", keys)
        finally:
            gate.set()

    def test_extensions_market_subcommand_opens_market_browser_on_tty(self):
        import extension_manager
        import extension_runtime
        with mock.patch.object(extension_manager, "ExtensionManager", return_value=mock.Mock()), \
                mock.patch.object(extension_runtime, "get_runtime", return_value=mock.Mock()), \
                mock.patch.object(laintas_cli.sys.stdin, "isatty", return_value=True), \
                mock.patch.object(laintas_cli, "show_extensions_manager") as show:
            laintas_cli._cmd_extensions(["/extensions", "market"], {})
        show.assert_called_once()
        self.assertTrue(show.call_args.kwargs.get("market"))


if __name__ == "__main__":
    unittest.main()
