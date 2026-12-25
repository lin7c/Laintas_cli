"""Interactive ResourceBrowser TUIs for /tools, /web, /app, and /extensions.

All four managers build on :class:`resource_ui.ResourceBrowser` so they share
the CLI's terminal_arbiter ownership, theme tokens, responsive split layout,
and `/` live search (both in the left list and inside the right detail pane).
Long-running operations (web engine probes, marketplace fetches) run on daemon
threads so the UI opens instantly and stays responsive.
"""

from __future__ import annotations

import json
import os
import threading
import time
from typing import Any, Callable, Optional

import resource_ui
import symbols

# Last marketplace catalog fetched in this process, per browser kind. A
# market view reopens with these entries instantly and refreshes behind
# them, instead of starting from an empty list on every open.
_MARKET_CATALOG_CACHE: dict[str, list] = {}


def _append_section(
    lines: list,
    title: str,
    content: str,
    *,
    style: str = "class:detail",
) -> None:
    if lines:
        lines.append(resource_ui.UILine(""))
    lines.append(resource_ui.UILine(title, "class:detail.heading"))
    for raw in (content or "(none)").splitlines() or [""]:
        lines.append(resource_ui.UILine(raw, style))


# ── 1. /tools — Tool Browser TUI ─────────────────────────────────────────────

def _tool_badge(source: str) -> tuple[str, int]:
    src = str(source or "")
    if src == "builtin":
        return "BUILTIN", 0
    if src.startswith("mcp:"):
        return "MCP", 1
    if src.startswith("skill:"):
        return "SKILL", 2
    if src.startswith("ext:") or src.startswith("extension:"):
        return "EXT", 3
    return "TOOL", 4


def build_tools_browser(
    *,
    registry=None,
    initial_key: str = "",
    input=None,
    output=None,
) -> resource_ui.ResourceBrowser:
    """Build the searchable two-pane /tools browser."""
    import tools as tools_mod

    reg = registry if registry is not None else tools_mod.get_registry()

    def load_items() -> list[resource_ui.UIItem]:
        all_tools = reg.list()
        ordered = sorted(
            all_tools,
            key=lambda t: (_tool_badge(t.source)[1], str(t.source), str(t.name)),
        )
        items: list[resource_ui.UIItem] = []
        for tool in ordered:
            badge, _rank = _tool_badge(tool.source)
            desc = (tool.description or "(no description)").strip().splitlines()[0]
            props = (
                list((tool.schema or {}).get("properties", {}).keys())
                if isinstance(tool.schema, dict)
                else []
            )
            caps = " ".join(sorted(tool.capabilities or ()))
            items.append(resource_ui.UIItem(
                key=tool.name,
                title=tool.name,
                subtitle=desc,
                badge=badge,
                status=str(tool.source or "builtin"),
                status_style=("class:accent" if badge == "MCP"
                              else "class:success" if badge == "SKILL"
                              else "class:muted"),
                payload=tool,
                search_text=f"{tool.name} {tool.source} {tool.description} {caps} {' '.join(props)}",
            ))
        return items

    def load_detail(item: resource_ui.UIItem) -> resource_ui.UIDetail:
        tool = reg.get(item.key) or item.payload
        lines: list[resource_ui.UILine] = []
        caps = ", ".join(sorted(tool.capabilities or ())) or "(none)"
        _append_section(
            lines,
            "OVERVIEW",
            f"Name:         {tool.name}\n"
            f"Source:       {tool.source}\n"
            f"Trust level:  {tool.trust_level}\n"
            f"Capabilities: {caps}",
        )
        _append_section(lines, "DESCRIPTION", tool.description or "(no description)")

        schema = tool.schema if isinstance(tool.schema, dict) else {}
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        required = set(schema.get("required") or [])
        if props:
            param_lines = []
            for pname, pspec in props.items():
                if not isinstance(pspec, dict):
                    pspec = {}
                ptype = pspec.get("type") or pspec.get("anyOf") or "any"
                req_tag = "required" if pname in required else "optional"
                pdesc = str(pspec.get("description") or "").strip()
                param_lines.append(
                    f"{pname} ({ptype}, {req_tag})"
                    + (f"\n  {pdesc}" if pdesc else "")
                )
            _append_section(lines, f"PARAMETERS · {len(props)}", "\n".join(param_lines))
        else:
            _append_section(lines, "PARAMETERS · 0", "(no parameters)")

        _append_section(
            lines,
            "JSON SCHEMA",
            json.dumps(schema, ensure_ascii=False, indent=2, default=str),
        )
        _append_section(
            lines,
            "KEYS",
            "/      search tools by name, source, capability, or parameter\n"
            "Enter  invoke this tool via /tool\n"
            "r      refresh registered tools\n"
            "Tab    switch focus between list and schema",
        )
        return resource_ui.UIDetail(
            title=tool.name,
            subtitle=f"{tool.source}  {symbols.BULLET}  {tool.trust_level}",
            lines=lines,
            kind="text",
        )

    def run_tool(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None:
            return resource_ui.UIActionResult()
        return resource_ui.UIActionResult(close=True, value=item.key)

    return resource_ui.ResourceBrowser(
        title="Tools",
        load_items=load_items,
        load_detail=load_detail,
        actions=[
            resource_ui.UIAction("enter", "run", "Run", run_tool),
        ],
        primary_action="run",
        primary_label="Run",
        searchable=True,
        initial_key=initial_key,
        presentation="operations",
        pane_labels=("TOOLS", "SCHEMA & METADATA"),
        empty_message="No tools registered.",
        input=input,
        output=output,
    )


# ── 2. /web — Web Search & Fetch Diagnostics TUI ─────────────────────────────

_WEB_PROBE_QUERY = "python urllib parse documentation"


def build_web_browser(
    *,
    ws_module=None,
    cookie_module=None,
    get_config: Optional[Callable[[str], Any]] = None,
    initial_key: str = "",
    input=None,
    output=None,
) -> resource_ui.ResourceBrowser:
    """Build the interactive /web diagnostics, probe, and cookie-jar TUI."""
    if ws_module is None:
        import web_search as ws_module
    if cookie_module is None:
        try:
            import cookie_store as cookie_module
        except ImportError:
            cookie_module = None
    if get_config is None:
        from agent_loop import get_runtime_config as get_config

    lock = threading.RLock()
    probe_results: dict[str, dict] = {}
    probing: set[str] = set()
    armed_clear = {"at": 0.0}

    def _run_probe_worker(engine_names: list[str]) -> None:
        for name in engine_names:
            started = time.time()
            try:
                out = ws_module.search(_WEB_PROBE_QUERY, max_results=5, engines=[name])
                elapsed = time.time() - started
                if out.get("ok"):
                    hits = out.get("result") or []
                    with_snip = sum(1 for r in hits if r.get("snippet"))
                    verdict = "degraded" if (hits and with_snip == 0) else "ok"
                    rec = {
                        "verdict": verdict,
                        "hits": len(hits),
                        "snippets": with_snip,
                        "elapsed": elapsed,
                        "sample": [
                            f"{r.get('title', '')[:70]}\n  {r.get('url', '')[:90]}"
                            for r in hits[:3]
                        ],
                        "error": (
                            "results have no snippets — parser may be stale"
                            if verdict == "degraded" else ""
                        ),
                    }
                else:
                    reasons = "; ".join(
                        str(e.get("message") or e.get("error") or "")
                        for e in (out.get("errors") or [])
                    )
                    rec = {
                        "verdict": "fail",
                        "hits": 0,
                        "snippets": 0,
                        "elapsed": elapsed,
                        "sample": [],
                        "error": reasons or str(out.get("error") or "search failed"),
                    }
            except Exception as exc:
                rec = {
                    "verdict": "fail",
                    "hits": 0,
                    "snippets": 0,
                    "elapsed": time.time() - started,
                    "sample": [],
                    "error": f"{type(exc).__name__}: {exc}",
                }
            with lock:
                probe_results[name] = rec
                probing.discard(name)

    def _start_probes(names: list[str]) -> list[str]:
        queued: list[str] = []
        with lock:
            for name in names:
                if name not in probing:
                    probing.add(name)
                    queued.append(name)
        if queued:
            threading.Thread(
                target=_run_probe_worker,
                args=(queued,),
                daemon=True,
                name="laintas-web-probe",
            ).start()
        return queued

    def load_items() -> list[resource_ui.UIItem]:
        entries, _errors = ws_module.load_engine_registry()
        chain, _warnings = ws_module.resolve_chain(None)
        health = {h["engine"]: h for h in ws_module.engine_health()}
        proxy_url = str(get_config("search_proxy") or "")
        proxy_mode = str(get_config("search_proxy_mode") or "auto")
        fetch_render = str(get_config("fetch_render") or "auto")

        items: list[resource_ui.UIItem] = [
            resource_ui.UIItem(
                key="__overview__",
                title="Web Search & Fetch",
                subtitle=f"chain: {' → '.join(chain[:4])}{'…' if len(chain) > 4 else ''} · proxy: {proxy_mode}",
                badge="WEB",
                status=f"{len(chain)} in chain",
                status_style="class:accent",
                payload={"kind": "overview"},
                search_text=f"overview status proxy fetch render {proxy_url} {fetch_render}",
            )
        ]

        ordered_names = list(chain) + [n for n in sorted(entries) if n not in chain]
        with lock:
            snap_probes = dict(probe_results)
            snap_probing = set(probing)

        for name in ordered_names:
            spec = entries.get(name) or {}
            meta = health.get(name, {})
            cost = str(spec.get("cost") or meta.get("cost") or "free")
            badge = "FREE" if cost == "free" else "METERED"
            probe = snap_probes.get(name)
            if name in snap_probing:
                status, status_style = "testing…", "class:warning"
            elif probe is not None:
                v = probe["verdict"]
                status = f"{v} ({probe['elapsed']:.1f}s)"
                status_style = (
                    "class:success" if v == "ok"
                    else "class:warning" if v == "degraded"
                    else "class:error"
                )
            elif meta.get("usable"):
                status, status_style = "ready", "class:success"
            else:
                status, status_style = "unavailable", "class:muted"

            desc = str(meta.get("reason") or spec.get("describe") or "")
            if probe is not None and probe["verdict"] != "fail":
                desc = f"{probe['hits']} hits · {probe['snippets']}/{probe['hits']} snippets"
            elif probe is not None and probe.get("error"):
                desc = probe["error"][:90]

            items.append(resource_ui.UIItem(
                key=f"engine:{name}",
                title=name,
                subtitle=desc,
                badge=badge,
                status=status,
                status_style=status_style,
                payload={"kind": "engine", "name": name},
                search_text=f"{name} {cost} {spec.get('kind', '')} {desc}",
            ))

        if cookie_module is not None:
            jar_on = bool(cookie_module.enabled())
            stats = cookie_module.stats() if jar_on else {"total": 0, "usable": 0}
            c_status = f"on ({stats['usable']}/{stats['total']})" if jar_on else "off"
            items.append(resource_ui.UIItem(
                key="__cookies__",
                title="Clearance Cookies",
                subtitle="Anti-bot challenge clearance jar (values never shown)",
                badge="JAR",
                status=c_status,
                status_style="class:success" if jar_on else "class:muted",
                payload={"kind": "cookies"},
                search_text="cookies clearance jar cloudflare captcha domains",
            ))
        return items

    def load_detail(item: resource_ui.UIItem) -> resource_ui.UIDetail:
        kind = (item.payload or {}).get("kind")
        lines: list[resource_ui.UILine] = []

        if kind == "overview":
            chain, warnings = ws_module.resolve_chain(None)
            entries, errors = ws_module.load_engine_registry()
            _append_section(
                lines,
                "SEARCH CHAIN",
                f"Configured:   {get_config('search_engine')}\n"
                f"Active chain: {' → '.join(chain) or '(none)'}\n"
                f"Registered:   {len(entries)} engine(s)",
            )
            _append_section(
                lines,
                "PROXY & FETCH",
                f"Proxy URL:    {get_config('search_proxy') or '(direct)'}\n"
                f"Proxy mode:   {get_config('search_proxy_mode')}\n"
                f"Fetch render: {get_config('fetch_render')}\n"
                f"Live unlock:  {get_config('fetch_unlock')}\n"
                f"Wayback:      {get_config('fetch_wayback')}",
            )
            if warnings or errors:
                _append_section(
                    lines,
                    "WARNINGS & ERRORS",
                    "\n".join(list(warnings) + list(errors)),
                    style="class:warning",
                )
        elif kind == "cookies":
            if cookie_module is None or not cookie_module.enabled():
                _append_section(
                    lines,
                    "COOKIE JAR",
                    "Status: off\nEnable with: /config search_cookie_enabled true",
                )
            else:
                stats = cookie_module.stats()
                summary = cookie_module.summary()
                _append_section(
                    lines,
                    "COOKIE JAR",
                    f"Status:       on\n"
                    f"Current exit: {stats.get('egress', 'unknown')}\n"
                    f"Stored:       {stats.get('usable', 0)} usable / {stats.get('total', 0)} total\n"
                    "Cookie values are never displayed.",
                )
                domain_text = (
                    "\n".join(f"{domain:<36s} {count} cookie(s)" for domain, count in summary)
                    if summary else "(no clearance cookies stored)"
                )
                _append_section(lines, f"DOMAINS · {len(summary)}", domain_text)
        else:
            name = str((item.payload or {}).get("name") or "")
            entries, _errors = ws_module.load_engine_registry()
            chain, _warnings = ws_module.resolve_chain(None)
            health = {h["engine"]: h for h in ws_module.engine_health()}
            spec = entries.get(name) or {}
            meta = health.get(name, {})
            in_chain = f"yes (#{chain.index(name) + 1})" if name in chain else "no"
            _append_section(
                lines,
                "ENGINE",
                f"Name:        {name}\n"
                f"Kind:        {spec.get('kind', 'builtin')}\n"
                f"Cost:        {spec.get('cost', meta.get('cost', 'free'))}\n"
                f"In chain:    {in_chain}\n"
                f"Usable:      {'yes' if meta.get('usable') else 'no'}\n"
                + (f"Reason:      {meta.get('reason')}\n" if meta.get("reason") else "")
                + f"Description: {spec.get('describe') or '(none)'}",
            )
            with lock:
                is_testing = name in probing
                probe = probe_results.get(name)
            if is_testing:
                _append_section(
                    lines,
                    "LIVE PROBE",
                    f"Running probe query {_WEB_PROBE_QUERY!r}…",
                    style="class:warning",
                )
            elif probe is not None:
                p_style = (
                    "class:success" if probe["verdict"] == "ok"
                    else "class:warning" if probe["verdict"] == "degraded"
                    else "class:error"
                )
                body = (
                    f"Verdict:  {probe['verdict']} ({probe['elapsed']:.1f}s)\n"
                    f"Hits:     {probe['hits']}  ·  Snippets: {probe['snippets']}/{probe['hits']}"
                )
                if probe.get("error"):
                    body += f"\nDetail:   {probe['error']}"
                if probe.get("sample"):
                    body += "\n\nSample results:\n" + "\n\n".join(probe["sample"])
                _append_section(lines, "LIVE PROBE", body, style=p_style)
            else:
                _append_section(
                    lines,
                    "LIVE PROBE",
                    "Not tested yet — press t (or Enter) to probe this engine.",
                )

        _append_section(
            lines,
            "KEYS",
            "/          search engines or diagnostics\n"
            "t / Enter  probe selected engine (or all engines from overview)\n"
            "a          probe every engine in the active chain\n"
            "c          clear stored clearance cookies (press twice to confirm)\n"
            "i          write starter ~/.laintas/search_engines.json\n"
            "r          refresh status",
        )
        return resource_ui.UIDetail(
            title=item.title,
            subtitle=item.status,
            lines=lines,
            kind="text",
        )

    def _primary_label(item: Optional[resource_ui.UIItem]) -> str:
        kind = ((item.payload or {}).get("kind") if item is not None else "") or ""
        if kind == "overview":
            return "Test all"
        if kind == "cookies":
            return "Details"
        return "Test"

    def probe_selected(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None:
            return resource_ui.UIActionResult()
        kind = (item.payload or {}).get("kind")
        if kind == "engine":
            name = str((item.payload or {}).get("name") or "")
            queued = _start_probes([name])
            return resource_ui.UIActionResult(
                message=(f"Probing '{name}'…" if queued else f"Already probing '{name}'…"),
                message_style="class:warning",
                refresh=True,
            )
        if kind == "overview":
            return probe_all(item)
        return resource_ui.UIActionResult(
            message="Cookie jar selected — press c to clear stored cookies.",
            message_style="class:muted",
        )

    def probe_all(_item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        chain, _warnings = ws_module.resolve_chain(None)
        queued = _start_probes(list(chain))
        return resource_ui.UIActionResult(
            message=(
                f"Probing {len(queued)} engine(s) in the background…"
                if queued else "Probe already running…"
            ),
            message_style="class:warning",
            refresh=True,
        )

    def clear_cookies(_item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if cookie_module is None:
            return resource_ui.UIActionResult(
                message="cookie_store unavailable.", message_style="class:error")
        if not cookie_module.enabled():
            return resource_ui.UIActionResult(
                message="Cookie jar is off (enable with /config search_cookie_enabled true).",
                message_style="class:muted",
            )
        stats = cookie_module.stats()
        if int(stats.get("total", 0) or 0) == 0:
            return resource_ui.UIActionResult(
                message="No clearance cookies stored.",
                message_style="class:muted",
            )
        now = time.monotonic()
        if now - armed_clear["at"] > 4.0:
            armed_clear["at"] = now
            return resource_ui.UIActionResult(
                message="Press c again within 4s to clear all stored clearance cookies.",
                message_style="class:warning",
            )
        armed_clear["at"] = 0.0
        removed = cookie_module.clear("")
        ws_module.clear_cookie_jar(persistent=False)
        return resource_ui.UIActionResult(
            message=f"Cleared {removed} clearance cookie(s).",
            message_style="class:success",
            refresh=True,
        )

    def init_engines(_item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        written, path = ws_module.write_engine_template()
        return resource_ui.UIActionResult(
            message=(f"Wrote starter engine file: {path}" if written
                     else f"Already exists: {path}"),
            message_style="class:success" if written else "class:warning",
            refresh=True,
        )

    def refresh_view(_item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        return resource_ui.UIActionResult(message="Refreshed.", refresh=True)

    return resource_ui.ResourceBrowser(
        title="Web Search & Fetch",
        load_items=load_items,
        load_detail=load_detail,
        actions=[
            resource_ui.UIAction("t", "test", "Test", probe_selected),
            resource_ui.UIAction("a", "test_all", "Test all", probe_all, allow_empty=True),
            resource_ui.UIAction("c", "clear_cookies", "Clear cookies", clear_cookies, "class:warning", True),
            resource_ui.UIAction("i", "init", "Init engines", init_engines, allow_empty=True),
            resource_ui.UIAction("r", "refresh", "Refresh", refresh_view, allow_empty=True),
        ],
        primary_action="test",
        primary_label=_primary_label,
        searchable=True,
        refresh_interval=0.5,
        initial_key=initial_key,
        presentation="operations",
        pane_labels=("ENGINES & WEB", "DIAGNOSTICS"),
        empty_message="No search engines available.",
        input=input,
        output=output,
    )


# ── 3. /app — Applications & Marketplace TUI ─────────────────────────────────

def build_app_browser(
    *,
    cwd: str = "",
    get_terminal: Callable[[str], Any],
    get_log_text: Callable[[str], str],
    stop_app: Callable[[str], bool],
    app_launches: Optional[dict] = None,
    marketplace_loader: Optional[Callable[[], list[dict]]] = None,
    load_marketplace: bool = True,
    async_stop: bool = True,
    initial_key: str = "",
    input=None,
    output=None,
) -> resource_ui.ResourceBrowser:
    """Build the interactive /app manager + marketplace TUI."""
    import app_host
    import app_marketplace

    work_dir = cwd or os.getcwd()
    launches = app_launches if app_launches is not None else {}
    lock = threading.RLock()
    market_state: dict[str, Any] = {"entries": [], "loading": False, "error": ""}
    market_hint = "Run /app market to browse the application catalog."
    stopping: set[str] = set()
    armed_remove = {"key": "", "at": 0.0}

    def _fetch_marketplace() -> None:
        try:
            if marketplace_loader is not None:
                entries = list(marketplace_loader() or [])
            else:
                entries = list(app_marketplace.AppMarketplace().list_available(source="all") or [])
            with lock:
                market_state["entries"] = entries
                market_state["error"] = ""
                _MARKET_CATALOG_CACHE["apps"] = list(entries)
        except Exception as exc:
            with lock:
                market_state["error"] = str(exc)
        finally:
            with lock:
                market_state["loading"] = False

    def _start_market_load() -> None:
        with lock:
            if market_state["loading"]:
                return
            market_state["loading"] = True
        threading.Thread(
            target=_fetch_marketplace, daemon=True, name="laintas-app-market"
        ).start()

    if load_marketplace:
        cached = _MARKET_CATALOG_CACHE.get("apps")
        if cached:
            market_state["entries"] = list(cached)
        _start_market_load()

    def _is_running(name: str) -> bool:
        term = get_terminal(name)
        return bool(
            term is not None
            and app_host.is_app_terminal(term, name)
            and term.session is not None
            and term.session.is_alive()
        )

    def _app_runtime(name: str) -> dict:
        launch = launches.get(name) or {}
        if not launch.get("state_dir"):
            return {}
        try:
            rt = app_host.read_runtime(launch["state_dir"]) or {}
            if launch.get("launch_id") and rt.get("launch_id") != launch.get("launch_id"):
                return {}
            return rt
        except Exception:
            return {}

    def _app_web_url(m) -> str:
        rt = _app_runtime(m.name)
        return str(rt.get("app_url") or getattr(m, "app_url", "") or "")

    def _app_state(m) -> str:
        name = m.name
        with lock:
            if name in stopping:
                return "stopping"
        if _is_running(name):
            launch = launches.get(name) or {}
            if launch.get("state_dir"):
                rt = _app_runtime(name)
                if not rt.get("status"):
                    return "starting"
            return "running"
        if not app_host.is_trusted(m):
            return "untrusted"
        return "stopped"

    def load_items() -> list[resource_ui.UIItem]:
        manifests, _problems = app_host.discover_manifests(work_dir)
        items: list[resource_ui.UIItem] = []
        installed_names = set(manifests.keys())

        ordered = sorted(
            manifests.values(),
            key=lambda m: (0 if _is_running(m.name) else 1, m.name),
        )
        for m in ordered:
            state = _app_state(m)
            badge = str(m.scope or "user").upper()
            if state == "running":
                status, status_style = "running", "class:success"
            elif state == "starting":
                status, status_style = "starting…", "class:warning"
            elif state == "stopping":
                status, status_style = "stopping…", "class:warning"
            elif state == "untrusted":
                status, status_style = "untrusted", "class:warning"
            else:
                status, status_style = "stopped", "class:muted"
            items.append(resource_ui.UIItem(
                key=m.name,
                title=m.name,
                subtitle=str(m.description or m.command or ""),
                badge=badge,
                status=status,
                status_style=status_style,
                payload={
                    "kind": "installed",
                    "name": m.name,
                    "state": state,
                    "scope": m.scope,
                    "source": str(m.source),
                    "app_url": _app_web_url(m),
                },
                search_text=f"{m.name} {m.scope} {status} {m.description} {m.command}",
            ))

        with lock:
            m_entries = list(market_state["entries"])
        for entry in m_entries:
            ename = str(entry.get("name") or "")
            eid = str(entry.get("id") or ename)
            if not eid or ename in installed_names:
                continue
            src = str(entry.get("source") or "official")
            badge = "MARKET" if src == "official" else "COMM"
            items.append(resource_ui.UIItem(
                key=f"market:{eid}",
                title=eid,
                subtitle=f"v{entry.get('version', '?')} · {entry.get('description', '')}",
                badge=badge,
                status="available",
                status_style="class:accent",
                payload={"kind": "market", "entry": entry},
                search_text=f"{eid} {ename} {src} available {entry.get('description', '')}",
            ))
        if load_marketplace and not m_entries:
            with lock:
                m_loading = market_state["loading"]
                m_error = market_state["error"]
            if m_loading:
                items.append(resource_ui.UIItem(
                    key="market:loading",
                    title="Loading marketplace catalog…",
                    subtitle="Fetching the official and community catalog",
                    badge="MARKET",
                    status="loading",
                    status_style="class:warning",
                    payload={"kind": "market-loading"},
                    search_text="loading marketplace catalog",
                ))
            elif m_error:
                items.append(resource_ui.UIItem(
                    key="market:error",
                    title="Marketplace unavailable",
                    subtitle=m_error,
                    badge="MARKET",
                    status="unavailable",
                    status_style="class:error",
                    payload={"kind": "market-error"},
                    search_text="marketplace unavailable error",
                ))
        return items

    def load_detail(item: resource_ui.UIItem) -> resource_ui.UIDetail:
        payload = item.payload or {}
        lines: list[resource_ui.UILine] = []
        if payload.get("kind") in ("market-loading", "market-error"):
            if payload.get("kind") == "market-loading":
                _append_section(lines, "MARKETPLACE", "Loading catalog in the background…", style="class:muted")
            else:
                with lock:
                    m_error = market_state["error"]
                _append_section(lines, "MARKETPLACE", f"Catalog unavailable: {m_error}\nPress Enter to retry.", style="class:warning")
            return resource_ui.UIDetail(
                title=item.title,
                subtitle=f"{item.status}  {symbols.BULLET}  {item.badge.lower()}",
                lines=lines,
                kind="text",
            )
        if payload.get("kind") == "market":
            entry = payload.get("entry") or {}
            _append_section(
                lines,
                "MARKETPLACE APPLICATION",
                f"ID:          {entry.get('id', '?')}\n"
                f"Name:        {entry.get('name', '?')}\n"
                f"Version:     {entry.get('version', '?')}\n"
                f"Source:      {entry.get('source', 'official')}\n"
                f"Description: {entry.get('description') or '(none)'}",
            )
            _append_section(
                lines,
                "TRUST NOTE",
                "Installing unpacks the package without granting trust.\n"
                "Press Enter to install, then review and trust before starting.",
                style="class:warning",
            )
        else:
            name = str(payload.get("name") or item.key)
            manifests, _problems = app_host.discover_manifests(work_dir)
            m = manifests.get(name)
            if m is None:
                _append_section(lines, "APPLICATION", "Manifest is no longer present.")
            else:
                state = _app_state(m)
                running = state in {"running", "starting"}
                trusted = app_host.is_trusted(m)
                url_line = ""
                if running:
                    rt = _app_runtime(name)
                    app_url = rt.get("app_url") or rt.get("url") or getattr(m, "app_url", "") or ""
                    if app_url:
                        url_line = f"\nURL:          {app_url}"
                _append_section(
                    lines,
                    "OVERVIEW",
                    f"Name:         {m.name}\n"
                    f"Scope:        {m.scope} ({m.source})\n"
                    f"Trusted:      {'yes' if trusted else 'no — press Enter or t to review & trust'}\n"
                    f"State:        {state}{url_line}\n"
                    f"Persistence:  {m.persistence}\n"
                    f"Command:      {m.command or '(none)'}\n"
                    f"Description:  {m.description or '(none)'}",
                )
                if running or launches.get(name):
                    _append_section(lines, "RECENT LOG", get_log_text(name))
                _append_section(
                    lines,
                    "MANIFEST",
                    json.dumps(m.raw, ensure_ascii=False, indent=2),
                )

        with lock:
            m_err = market_state["error"]
            m_loading = market_state["loading"]
        if not load_marketplace:
            _append_section(lines, "MARKETPLACE", f"The catalog is not loaded in this view.\n{market_hint}", style="class:muted")
        elif m_loading:
            _append_section(lines, "MARKETPLACE", "Loading catalog in the background…", style="class:muted")
        elif m_err:
            _append_section(lines, "MARKETPLACE", f"Catalog unavailable: {m_err}", style="class:warning")

        _append_section(
            lines,
            "KEYS",
            "/      search applications\n"
            "Enter  start stopped app, open running app, trust untrusted, or install market app\n"
            "x      stop running app (in background)\n"
            "t      review & trust installed app\n"
            "d      remove market-installed app (press twice to confirm)\n"
            "r      refresh manifests & marketplace" if load_marketplace else "r      refresh manifests",
        )
        return resource_ui.UIDetail(
            title=item.title,
            subtitle=f"{item.status}  {symbols.BULLET}  {item.badge.lower()}",
            lines=lines,
            kind="text",
        )

    def _primary_label(item: Optional[resource_ui.UIItem]) -> str:
        if item is None:
            return "Start"
        payload = item.payload or {}
        if payload.get("kind") == "market-loading":
            return "Loading…"
        if payload.get("kind") == "market-error":
            return "Retry"
        if payload.get("kind") == "market":
            return "Install"
        state = payload.get("state") or ""
        if state == "stopping":
            return "Stopping…"
        if state == "starting":
            return "Starting…"
        if state == "running":
            return "Show URL" if payload.get("app_url") else "Open"
        if state == "untrusted":
            return "Trust"
        return "Start"

    def primary_act(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None:
            return resource_ui.UIActionResult()
        payload = item.payload or {}
        if payload.get("kind") == "market":
            eid = str((payload.get("entry") or {}).get("id") or "")
            return resource_ui.UIActionResult(close=True, value=("install", eid))
        if payload.get("kind") == "market-loading":
            return resource_ui.UIActionResult(
                message="The marketplace catalog is still loading…",
                message_style="class:muted")
        if payload.get("kind") == "market-error":
            _start_market_load()
            return resource_ui.UIActionResult(
                message="Retrying the marketplace catalog…",
                message_style="class:muted", refresh=True)
        name = str(payload.get("name") or item.key)
        manifests, _problems = app_host.discover_manifests(work_dir)
        m = manifests.get(name)
        if m is None:
            return resource_ui.UIActionResult(
                message=f"Application '{name}' not found.", message_style="class:error", refresh=True)
        state = _app_state(m)
        if state == "stopping":
            return resource_ui.UIActionResult(
                message=f"'{name}' is stopping…", message_style="class:warning")
        if state == "starting":
            return resource_ui.UIActionResult(
                message=f"'{name}' is still starting — press x to stop.", message_style="class:warning")
        if state == "running":
            web_url = _app_web_url(m)
            if web_url:
                return resource_ui.UIActionResult(
                    message=f"'{name}' is running at {web_url} — press x to stop.",
                    message_style="class:success",
                )
            return resource_ui.UIActionResult(close=True, value=("enter", name))
        if state == "untrusted":
            return resource_ui.UIActionResult(close=True, value=("trust", name))
        return resource_ui.UIActionResult(close=True, value=("start", name))

    def _stop_worker(name: str) -> None:
        try:
            stop_app(name)
        except Exception:
            pass
        finally:
            with lock:
                stopping.discard(name)

    def stop_selected(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None or (item.payload or {}).get("kind") != "installed":
            return resource_ui.UIActionResult(
                message="Select an installed app to stop.", message_style="class:muted")
        name = str((item.payload or {}).get("name") or item.key)
        with lock:
            if name in stopping:
                return resource_ui.UIActionResult(
                    message=f"'{name}' is already stopping…", message_style="class:warning")
            if not _is_running(name):
                return resource_ui.UIActionResult(
                    message=f"'{name}' is not running.", message_style="class:muted")
            stopping.add(name)
        if async_stop:
            threading.Thread(
                target=_stop_worker, args=(name,), daemon=True,
                name=f"laintas-app-stop-{name}",
            ).start()
            return resource_ui.UIActionResult(
                message=f"Stopping '{name}'…",
                message_style="class:warning",
                refresh=True,
            )
        _stop_worker(name)
        return resource_ui.UIActionResult(
            message=f"Stopped '{name}'.",
            message_style="class:warning",
            refresh=True,
        )

    def trust_selected(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None or (item.payload or {}).get("kind") != "installed":
            return resource_ui.UIActionResult(
                message="Install the app first (press Enter) before trusting it.",
                message_style="class:muted",
            )
        name = str((item.payload or {}).get("name") or item.key)
        manifests, _problems = app_host.discover_manifests(work_dir)
        m = manifests.get(name)
        if m is not None and m.scope == "bundled":
            return resource_ui.UIActionResult(
                message=f"'{name}' is a bundled app and is already trusted.",
                message_style="class:muted",
            )
        return resource_ui.UIActionResult(close=True, value=("trust", name))

    def remove_selected(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None or (item.payload or {}).get("kind") != "installed":
            return resource_ui.UIActionResult(
                message="Select a market-installed app to remove.", message_style="class:muted")
        name = str((item.payload or {}).get("name") or item.key)
        manifests, _problems = app_host.discover_manifests(work_dir)
        m = manifests.get(name)
        if m is None:
            return resource_ui.UIActionResult(
                message=f"Application '{name}' not found.", message_style="class:error", refresh=True)
        if m.scope == "bundled":
            return resource_ui.UIActionResult(
                message=f"'{name}' is a bundled app and cannot be removed.",
                message_style="class:warning",
            )
        if m.scope == "project":
            return resource_ui.UIActionResult(
                message=f"'{name}' is a project app ({m.source}); remove its manifest manually.",
                message_style="class:warning",
            )
        pkg_manifest = app_marketplace.package_root(name) / "app.json"
        if not pkg_manifest.is_file():
            return resource_ui.UIActionResult(
                message=f"'{name}' is a manual user manifest ({m.source}), not a marketplace package.",
                message_style="class:warning",
            )
        with lock:
            is_stopping = name in stopping
        if is_stopping or _is_running(name):
            return resource_ui.UIActionResult(
                message=f"Stop '{name}' (press x) before removing it.",
                message_style="class:warning",
            )
        now = time.monotonic()
        if armed_remove["key"] != name or now - armed_remove["at"] > 4.0:
            armed_remove.update(key=name, at=now)
            return resource_ui.UIActionResult(
                message=f"Press d again within 4s to remove '{name}'.",
                message_style="class:warning",
            )
        armed_remove.update(key="", at=0.0)
        removed, msg = app_marketplace.AppMarketplace().uninstall(name)
        return resource_ui.UIActionResult(
            message=msg,
            message_style="class:success" if removed else "class:warning",
            refresh=True,
        )

    def refresh_all(_item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if load_marketplace:
            _start_market_load()
            return resource_ui.UIActionResult(
                message="Refreshing applications & marketplace…", refresh=True)
        return resource_ui.UIActionResult(
            message="Refreshing applications…", refresh=True)

    return resource_ui.ResourceBrowser(
        title="Applications",
        load_items=load_items,
        load_detail=load_detail,
        actions=[
            resource_ui.UIAction("enter", "primary", "Start / Open / Install", primary_act),
            resource_ui.UIAction("x", "stop", "Stop", stop_selected, "class:warning"),
            resource_ui.UIAction("t", "trust", "Trust", trust_selected),
            resource_ui.UIAction("d", "remove", "Remove", remove_selected, "class:error"),
            resource_ui.UIAction("r", "refresh", "Refresh", refresh_all, allow_empty=True),
        ],
        primary_action="primary",
        primary_label=_primary_label,
        searchable=True,
        refresh_interval=0.5,
        initial_key=initial_key,
        presentation="operations",
        pane_labels=("APPLICATIONS", "STATUS & LOGS"),
        empty_message="No applications found.",
        input=input,
        output=output,
    )


# ── 4. /extensions — Extensions & Marketplace TUI ────────────────────────────

def build_extensions_browser(
    *,
    mgr,
    observer_health: Optional[Callable[[], dict]] = None,
    load_marketplace: bool = True,
    initial_key: str = "",
    input=None,
    output=None,
) -> resource_ui.ResourceBrowser:
    """Build the interactive /extensions manager + marketplace TUI."""
    lock = threading.RLock()
    market_state: dict[str, Any] = {"entries": [], "loading": False, "error": ""}
    market_hint = "Run /extensions market to browse official and community extensions."
    armed_remove = {"key": "", "at": 0.0}

    def _fetch_marketplace() -> None:
        try:
            entries = list(mgr.list_available(source="all") or [])
            with lock:
                market_state["entries"] = entries
                market_state["error"] = ""
                _MARKET_CATALOG_CACHE["extensions"] = list(entries)
        except Exception as exc:
            with lock:
                market_state["error"] = str(exc)
        finally:
            with lock:
                market_state["loading"] = False

    def _start_market_load() -> None:
        with lock:
            if market_state["loading"]:
                return
            market_state["loading"] = True
        threading.Thread(
            target=_fetch_marketplace, daemon=True, name="laintas-ext-market"
        ).start()

    if load_marketplace:
        cached = _MARKET_CATALOG_CACHE.get("extensions")
        if cached:
            market_state["entries"] = list(cached)
        _start_market_load()

    def load_items() -> list[resource_ui.UIItem]:
        installed = list(mgr.list_installed() or [])
        health_map = (observer_health() if callable(observer_health) else {}) or {}
        installed_names = {str(e.get("name") or "") for e in installed}
        items: list[resource_ui.UIItem] = []

        for entry in sorted(installed, key=lambda e: (0 if e.get("trusted") else 1, str(e.get("name") or ""))):
            name = str(entry.get("name") or "")
            source = str(entry.get("source") or "local")
            badge = (
                "OFFICIAL" if source == "official"
                else "COMM" if source == "community"
                else "LOCAL"
            )
            h = health_map.get(name) or {}
            if h.get("errors"):
                status, status_style = f"errors ({h['errors']})", "class:error"
            elif entry.get("trusted"):
                status, status_style = "trusted", "class:success"
            else:
                status, status_style = "untrusted", "class:warning"
            subtitle = f"v{entry.get('version', '?')} · {entry.get('scope', '')} · {entry.get('description', '')}"
            items.append(resource_ui.UIItem(
                key=name,
                title=name,
                subtitle=subtitle,
                badge=badge,
                status=status,
                status_style=status_style,
                payload={"kind": "installed", "entry": entry},
                search_text=f"{name} {source} {entry.get('scope', '')} {status} {entry.get('description', '')}",
            ))

        with lock:
            m_entries = list(market_state["entries"])
        for entry in m_entries:
            eid = str(entry.get("id") or "")
            ename = str(entry.get("name") or eid)
            if not eid or ename in installed_names or eid in installed_names:
                continue
            src = str(entry.get("source") or "official")
            badge = "MARKET" if src == "official" else "COMM"
            items.append(resource_ui.UIItem(
                key=f"market:{eid}",
                title=eid,
                subtitle=f"v{entry.get('version', '?')} · {entry.get('description', '')}",
                badge=badge,
                status="available",
                status_style="class:accent",
                payload={"kind": "market", "entry": entry},
                search_text=f"{eid} {ename} {src} available {entry.get('description', '')}",
            ))
        if load_marketplace and not m_entries:
            with lock:
                m_loading = market_state["loading"]
                m_error = market_state["error"]
            if m_loading:
                items.append(resource_ui.UIItem(
                    key="market:loading",
                    title="Loading marketplace catalog…",
                    subtitle="Fetching the official and community catalog",
                    badge="MARKET",
                    status="loading",
                    status_style="class:warning",
                    payload={"kind": "market-loading"},
                    search_text="loading marketplace catalog",
                ))
            elif m_error:
                items.append(resource_ui.UIItem(
                    key="market:error",
                    title="Marketplace unavailable",
                    subtitle=m_error,
                    badge="MARKET",
                    status="unavailable",
                    status_style="class:error",
                    payload={"kind": "market-error"},
                    search_text="marketplace unavailable error",
                ))
        return items

    def load_detail(item: resource_ui.UIItem) -> resource_ui.UIDetail:
        payload = item.payload or {}
        lines: list[resource_ui.UILine] = []
        if payload.get("kind") in ("market-loading", "market-error"):
            if payload.get("kind") == "market-loading":
                _append_section(lines, "MARKETPLACE", "Loading catalog in the background…", style="class:muted")
            else:
                with lock:
                    m_error = market_state["error"]
                _append_section(lines, "MARKETPLACE", f"Catalog unavailable: {m_error}\nPress Enter to retry.", style="class:warning")
            return resource_ui.UIDetail(
                title=item.title,
                subtitle=f"{item.status}  {symbols.BULLET}  {item.badge.lower()}",
                lines=lines,
                kind="text",
            )
        if payload.get("kind") == "market":
            entry = payload.get("entry") or {}
            src = str(entry.get("source") or "official")
            _append_section(
                lines,
                "MARKETPLACE EXTENSION",
                f"ID:          {entry.get('id', '?')}\n"
                f"Name:        {entry.get('name', '?')}\n"
                f"Version:     {entry.get('version', '?')}\n"
                f"Source:      {src}\n"
                f"Description: {entry.get('description') or '(none)'}",
            )
            if src == "community":
                _append_section(
                    lines,
                    "SECURITY NOTICE",
                    "Community extensions are user-published and unreviewed.\n"
                    "Installation runs a fresh deterministic + AI source scan and still requires trust approval.\n"
                    "Press Enter to install.",
                    style="class:warning",
                )
            else:
                _append_section(
                    lines,
                    "INSTALL",
                    "Press Enter to install this official extension, then review and trust it.",
                    style="class:muted",
                )
        else:
            entry = payload.get("entry") or {}
            name = str(entry.get("name") or item.key)
            _append_section(
                lines,
                "OVERVIEW",
                f"Name:        {name}\n"
                f"Version:     {entry.get('version', '?')}\n"
                f"Scope:       {entry.get('scope', '?')}\n"
                f"Source:      {entry.get('source', 'local')}\n"
                f"Trusted:     {'yes (press u to untrust)' if entry.get('trusted') else 'no — press Enter to review & trust'}\n"
                f"Description: {entry.get('description') or '(none)'}",
            )
            health_map = (observer_health() if callable(observer_health) else {}) or {}
            h = health_map.get(name) or {}
            if h.get("errors") or h.get("slow"):
                _append_section(
                    lines,
                    "OBSERVER HEALTH",
                    f"Errors: {h.get('errors', 0)} (last: {h.get('last_error', '')})\n"
                    f"Slow calls: {h.get('slow', 0)} (max: {h.get('max_ms', 0):.0f} ms)",
                    style="class:warning",
                )
            try:
                facts = mgr.disclosure(name)
            except Exception:
                facts = None
            if isinstance(facts, dict):
                caps = ", ".join(facts.get("capabilities") or []) or "(none)"
                ns = str(facts.get("tool_namespace") or "(none)")
                skills_raw = facts.get("skills") or []
                skill_names = ", ".join(
                    str(s.get("name") if isinstance(s, dict) else s)
                    for s in skills_raw
                    if (s.get("name") if isinstance(s, dict) else s)
                ) or "(none)"
                pub = str(facts.get("publisher") or "(local)")
                path = str(facts.get("path") or "")
                files_cnt = facts.get("files")
                path_line = f"\nPath:        {path}" + (f" ({files_cnt} files)" if files_cnt is not None else "") if path else ""
                _append_section(
                    lines,
                    "CAPABILITIES & SURFACE",
                    f"Publisher:   {pub}\n"
                    f"Tools:       {ns}*\n"
                    f"Skills:      {skill_names}\n"
                    f"Declares:    {caps}{path_line}",
                )

        with lock:
            m_err = market_state["error"]
            m_loading = market_state["loading"]
        if not load_marketplace:
            _append_section(lines, "MARKETPLACE", f"The catalog is not loaded in this view.\n{market_hint}", style="class:muted")
        elif m_loading:
            _append_section(lines, "MARKETPLACE", "Loading catalog in the background…", style="class:muted")
        elif m_err:
            _append_section(lines, "MARKETPLACE", f"Catalog unavailable: {m_err}", style="class:warning")

        _append_section(
            lines,
            "KEYS",
            "/      search " + ("installed & marketplace extensions" if load_marketplace else "installed extensions") + "\n"
            "Enter  " + ("install marketplace extension, or review & trust installed extension" if load_marketplace else "review & trust installed extension") + "\n"
            "u      untrust a trusted extension\n"
            "d      uninstall extension (press twice to confirm)\n"
            "r      refresh " + ("list & marketplace" if load_marketplace else "list"),
        )
        return resource_ui.UIDetail(
            title=item.title,
            subtitle=f"{item.status}  {symbols.BULLET}  {item.badge.lower()}",
            lines=lines,
            kind="text",
        )

    def _primary_label(item: Optional[resource_ui.UIItem]) -> str:
        if item is None:
            return "Trust"
        payload = item.payload or {}
        if payload.get("kind") == "market-loading":
            return "Loading…"
        if payload.get("kind") == "market-error":
            return "Retry"
        if payload.get("kind") == "market":
            return "Install"
        entry = payload.get("entry") or {}
        return "Review" if entry.get("trusted") else "Trust"

    def primary_act(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None:
            return resource_ui.UIActionResult()
        payload = item.payload or {}
        if payload.get("kind") == "market":
            eid = str((payload.get("entry") or {}).get("id") or "")
            return resource_ui.UIActionResult(close=True, value=("install", eid))
        if payload.get("kind") == "market-loading":
            return resource_ui.UIActionResult(
                message="The marketplace catalog is still loading…",
                message_style="class:muted")
        if payload.get("kind") == "market-error":
            _start_market_load()
            return resource_ui.UIActionResult(
                message="Retrying the marketplace catalog…",
                message_style="class:muted", refresh=True)
        name = str((payload.get("entry") or {}).get("name") or item.key)
        return resource_ui.UIActionResult(close=True, value=("trust", name))

    def untrust_selected(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None or (item.payload or {}).get("kind") != "installed":
            return resource_ui.UIActionResult(
                message="Select an installed extension to untrust.",
                message_style="class:muted",
            )
        entry = (item.payload or {}).get("entry") or {}
        name = str(entry.get("name") or item.key)
        if not entry.get("trusted"):
            return resource_ui.UIActionResult(
                message=f"'{name}' is not trusted.",
                message_style="class:muted",
            )
        ok, msg = mgr.untrust(name)
        return resource_ui.UIActionResult(
            message=msg,
            message_style="class:warning" if ok else "class:error",
            refresh=True,
        )

    def remove_selected(item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if item is None or (item.payload or {}).get("kind") != "installed":
            return resource_ui.UIActionResult(
                message="Select an installed extension to remove.", message_style="class:muted")
        name = str((item.payload or {}).get("entry", {}).get("name") or item.key)
        now = time.monotonic()
        if armed_remove["key"] != name or now - armed_remove["at"] > 4.0:
            armed_remove.update(key=name, at=now)
            return resource_ui.UIActionResult(
                message=f"Press d again within 4s to remove '{name}'.",
                message_style="class:warning",
            )
        armed_remove.update(key="", at=0.0)
        removed = mgr.uninstall(name)
        return resource_ui.UIActionResult(
            message=(f"Removed '{name}'." if removed else f"Extension '{name}' not found."),
            message_style="class:success" if removed else "class:warning",
            refresh=True,
        )

    def refresh_all(_item: Optional[resource_ui.UIItem]) -> resource_ui.UIActionResult:
        if load_marketplace:
            _start_market_load()
            return resource_ui.UIActionResult(
                message="Refreshing extensions & marketplace…", refresh=True)
        return resource_ui.UIActionResult(
            message="Refreshing installed extensions…", refresh=True)

    return resource_ui.ResourceBrowser(
        title="Extensions",
        load_items=load_items,
        load_detail=load_detail,
        actions=[
            resource_ui.UIAction("enter", "primary", "Install / Trust", primary_act),
            resource_ui.UIAction("u", "untrust", "Untrust", untrust_selected, "class:warning"),
            resource_ui.UIAction("d", "remove", "Remove", remove_selected, "class:error"),
            resource_ui.UIAction("r", "refresh", "Refresh", refresh_all, allow_empty=True),
        ],
        primary_action="primary",
        primary_label=_primary_label,
        searchable=True,
        refresh_interval=0.5,
        initial_key=initial_key,
        presentation="operations",
        pane_labels=("EXTENSIONS", "DETAILS & SECURITY"),
        empty_message="No extensions installed.",
        input=input,
        output=output,
    )
