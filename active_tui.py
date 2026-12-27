"""active_tui: Full-screen dual-mode Activation TUI for Laintas CLI (/active).

Mirrors both Laintas's Activation page (`laintas.com/activate`) and the CLI's
unified `/vault` TUI (`vault_tui.py`):

  * Dual-mode header switcher (`Tab` or click):
      - **Local**  — Direct provider keys on this machine (`local/<slug>/<model>`).
                     Integrates directly with `/vault` (store keys encrypted in
                     `vault.bin`, pick existing API keys from `/vault`, or
                     migrate plaintext `model_keys.json` keys into `/vault`),
                     plus `$ENV_VAR` and local `0600` file fallback.
      - **Cloud**  — Laintas Cloud Activation (`https://laintas.com/api/keys`,
                     `key/<slug>/<model>` across all Laintas products, sealed
                     with AES-256-GCM by the Laintas gateway). Also supports
                     picking an API key from `/vault` when adding/replacing.
  * Master activation switch (`Space` / `t` or click):
      - OFF: activated models stay hidden from `/model` and are never used.
      - ON:  enabled models appear in `/model` for explicit selection without
             altering default Laintas routing.
  * Provider/Model split board (`ProviderBoard.jsx` shape):
      - Left rail: collapsible provider tree with status dots, model counts,
        live `/` search, and per-provider "Show all" toggle.
      - Right pane: contextual Quick-add presets (when empty), Provider detail
        (check & sync, toggle, add model, edit/replace key, batch models,
        move to /vault, remove), or Model detail (use in terminal, toggle,
        context window, capability editor).
  * Security: runs on direct `/dev/tty` via `password_vault_ui._private_terminal`
    so keys never touch stdout, REPL history, terminal mirrors, or model tools.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Optional

from prompt_toolkit.application import Application
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.containers import ConditionalContainer
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth

import active_cloud_sync as acs
import model_route as mr
import password_vault as pv
import password_vault_ui as pui
import terminal_theme
import vault_tui

_MODEL_LIMIT = 10

_USAGE = (
    "/active takes no arguments — API keys must never be typed as command text. "
    "Everything happens inside the local Activation TUI (Local & Cloud modes)."
)

_BASIS_LABELS = {
    "person": "Set by you",
    "catalog": "Matched Laintas catalog",
    "known": "Known model table",
    "pattern": "Naming rule",
    "provider": "Provider metadata",
    "override": "Platform rule",
    "default": "Default (chat)",
}


def _trunc(text: str, width: int) -> str:
    if width <= 0:
        return ""
    s = str(text or "").replace("\r", " ").replace("\n", " ")
    if get_cwidth(s) <= width:
        return s
    out = []
    used = 0
    limit = max(0, width - 1)
    for ch in s:
        w = max(0, get_cwidth(ch))
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + "…"


def _pad(text: str, width: int) -> str:
    s = _trunc(text, width)
    gap = width - get_cwidth(s)
    return s + (" " * max(0, gap))


def _on_click(callback):
    def _handler(mouse_event: MouseEvent):
        if mouse_event.event_type == MouseEventType.MOUSE_UP:
            callback()
            return None
        return NotImplemented
    return _handler


def _on_row_mouse(on_click=None, on_scroll=None):
    def _handler(mouse_event: MouseEvent):
        if mouse_event.event_type == MouseEventType.SCROLL_UP and on_scroll is not None:
            on_scroll(-1)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN and on_scroll is not None:
            on_scroll(1)
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_UP and on_click is not None:
            on_click()
            return None
        return NotImplemented
    return _handler


def _theme_style() -> Style:
    """Prompt_toolkit Style aligned with active terminal_theme & vault_tui."""
    mode = terminal_theme.active()
    if mode == "mono":
        return Style.from_dict({
            "header": "reverse bold",
            "header.emblem": "bold underline",
            "header.brand": "reverse bold",
            "header.tab": "reverse",
            "header.tab.active": "bold underline",
            "switch.on": "reverse bold",
            "switch.off": "",
            "subbar": "",
            "search": "underline",
            "pane.title": "bold underline",
            "row": "",
            "row.selected": "reverse bold",
            "row.muted": "",
            "dot.good": "bold",
            "dot.bad": "bold underline",
            "dot.off": "",
            "badge": "bold",
            "badge.good": "bold",
            "badge.bad": "reverse bold",
            "badge.off": "",
            "detail.heading": "bold underline",
            "detail.label": "bold",
            "detail.code": "reverse",
            "card.title": "bold",
            "card.sub": "",
            "toast.ok": "bold",
            "toast.err": "reverse bold",
            "footer": "",
            "footer.key": "bold",
            "hint.key": "bold",
            "btn": "reverse",
            "btn.primary": "reverse bold",
            "btn.danger": "reverse bold",
            "border": "",
        })
    p = terminal_theme.palette(mode)
    is_light = (mode == "light")
    bg_header = p.get("plate_bg") or ("#eef2f6" if is_light else "#161b22")
    bg_sel = p.get("selected_bg") or ("#dbeafe" if is_light else "#1f3a5f")
    bg_pill = p.get("selected_bg") or ("#e2e8f0" if is_light else "#21262d")
    bg_code = p.get("tool_bg") or ("#f1f5f9" if is_light else "#0d1117")
    fg = p.get("body") or p.get("plate_fg") or ("#1f2328" if is_light else "#e6edf3")
    muted = p.get("muted") or ("#57606a" if is_light else "#8b949e")
    accent = p.get("accent") or ("#0969da" if is_light else "#58a6ff")
    ok = p.get("success") or ("#1a7f37" if is_light else "#3fb950")
    warn = p.get("warning") or ("#9a6700" if is_light else "#d29922")
    err = p.get("error") or ("#cf222e" if is_light else "#f85149")
    border = p.get("rule") or p.get("faint") or ("#d0d7de" if is_light else "#30363d")
    return Style.from_dict({
        "header": f"bg:{bg_header} {fg}",
        "header.emblem": f"bg:{accent} #ffffff bold",
        "header.brand": f"bg:{bg_header} bold {fg}",
        "header.tab": f"bg:{bg_header} {muted}",
        "header.tab.active": f"bg:{accent} #ffffff bold",
        "switch.on": f"bg:{ok} #ffffff bold",
        "switch.off": f"bg:{bg_pill} {muted}",
        "subbar": f"{muted}",
        "search": f"bold {accent}",
        "pane.title": f"bold {muted}",
        "row": f"{fg}",
        "row.selected": f"bg:{bg_sel} bold {fg}",
        "row.muted": f"{muted}",
        "dot.good": f"bold {ok}",
        "dot.bad": f"bold {err}",
        "dot.off": f"{muted}",
        "badge": f"bg:{bg_pill} {accent}",
        "badge.good": f"bg:{bg_pill} bold {ok}",
        "badge.bad": f"bg:{bg_pill} bold {err}",
        "badge.off": f"bg:{bg_pill} {muted}",
        "detail.heading": f"bold {accent}",
        "detail.label": f"{muted}",
        "detail.code": f"bg:{bg_code} bold {fg}",
        "card.title": f"bold {fg}",
        "card.sub": f"{muted}",
        "toast.ok": f"bold {ok}",
        "toast.err": f"bold {err}",
        "footer": f"bg:{bg_header} {muted}",
        "footer.key": f"bg:{bg_header} bold {fg}",
        "hint.key": f"bold {fg}",
        "btn": f"bg:{bg_pill} {fg}",
        "btn.primary": f"bg:{accent} #ffffff bold",
        "btn.danger": f"bg:{bg_pill} bold {err}",
        "border": f"{border}",
    })


def _monogram(source: dict) -> str:
    label = str(source.get("label") or source.get("slug") or "?").strip()
    return (label[:1] or "?").upper()


def _cap_name(cap_id: str, catalog: Optional[dict] = None) -> str:
    if isinstance(catalog, dict):
        for row in catalog.get("capabilities") or []:
            if isinstance(row, dict) and row.get("id") == cap_id:
                name = row.get("name")
                if isinstance(name, dict):
                    return str(name.get("en") or name.get("zh") or cap_id)
                if name:
                    return str(name)
    return mr.CAP_LABELS.get(cap_id, cap_id)


def _model_prefix(mode: str, source: dict) -> str:
    slug = str(source.get("slug") or source.get("id") or "")
    return f"local/{slug}/" if mode == "local" else f"key/{slug}/"


# ── Main Dual-Mode Activation TUI ───────────────────────────────────────

class ActiveTUI:
    """Full-screen Local / Cloud Activation board matching ActivatePage.jsx."""

    def __init__(
        self,
        *,
        initial_mode: str = "local",
        local_data: Optional[dict] = None,
        cloud_profile: Optional[dict] = None,
        cloud_data: Optional[dict] = None,
        cloud_error: str = "",
        feedback: str = "",
        feedback_err: bool = False,
        selected_source_id: str = "",
        selected_model_id: str = "",
    ):
        self.mode: str = "cloud" if initial_mode == "cloud" else "local"
        self.local_data: dict = local_data if local_data is not None else mr.get_local_overview()
        self.cloud_profile: dict = (
            cloud_profile if cloud_profile is not None else acs.resolve_cli_cloud_profile()
        )
        self.cloud_data: Optional[dict] = cloud_data
        self.cloud_error: str = cloud_error

        self.sel_idx: int = 0
        self.selected_source_id: str = selected_source_id
        self.selected_model_id: str = selected_model_id
        self.fold_overrides: dict[str, bool] = {}
        self.show_all_map: dict[str, bool] = {}

        self.search_mode: bool = False
        self.search_query: str = ""

        self.toast: str = feedback
        self.toast_err: bool = feedback_err
        self._toast_until: float = time.monotonic() + 6.0 if feedback else 0.0
        self.app: Optional[Application] = None

        self._sync_selection_index()

    # ── Data helpers ──────────────────────────────────────────────────

    def _active_data(self) -> Optional[dict]:
        return self.local_data if self.mode == "local" else self.cloud_data

    def _sources(self) -> list[dict]:
        data = self._active_data()
        return list((data or {}).get("sources") or [])

    def _is_activated(self) -> bool:
        data = self._active_data()
        return bool((data or {}).get("activated"))

    def _source_limit(self) -> int:
        data = self._active_data()
        limits = (data or {}).get("limits") or {}
        return int(limits.get("sources") or 10)

    def _catalog(self) -> Optional[dict]:
        data = self._active_data()
        return (data or {}).get("catalog")

    def _is_cloud_gate(self) -> bool:
        if self.mode != "cloud":
            return False
        if not self.cloud_profile.get("signed_in"):
            return True
        if self.cloud_data is None:
            return True
        return False

    def _set_toast(self, msg: str, *, error: bool = False) -> None:
        self.toast = msg
        self.toast_err = error
        self._toast_until = time.monotonic() + 6.0

    def _has_active_toast(self) -> bool:
        return bool(self.toast and time.monotonic() < self._toast_until)

    def _invalidate(self) -> None:
        if self.app is not None:
            self.app.invalidate()

    def _exit_action(self, action: str, payload: Any = None) -> None:
        if self.app is not None and self.app.is_running:
            self.app.exit(result=(action, payload))

    def _tree_rows(self) -> list[dict]:
        """Flat navigable rows for the left provider/model tree."""
        sources = self._sources()
        q = self.search_query.strip().lower()
        searching = bool(q)
        rows: list[dict] = []

        # Default expanded provider: the currently focused source (or first source)
        default_expanded_id = self.selected_source_id or (sources[0]["id"] if sources else "")

        for src in sources:
            sid = str(src.get("id") or src.get("slug") or "")
            models = list(src.get("models") or [])
            matches = (
                [m for m in models if q in str(m.get("id") or "").lower()]
                if searching else models
            )
            if searching and not matches and q not in str(src.get("label") or "").lower():
                continue
            expanded = searching or self.fold_overrides.get(sid, sid == default_expanded_id)
            rows.append({
                "kind": "source",
                "source_id": sid,
                "source": src,
                "expanded": expanded,
                "model_count": len(models),
            })
            if expanded:
                show_all = bool(self.show_all_map.get(sid))
                visible = matches if (searching or show_all) else matches[:_MODEL_LIMIT]
                for m in visible:
                    rows.append({
                        "kind": "model",
                        "source_id": sid,
                        "source": src,
                        "model_id": str(m.get("id") or ""),
                        "model": m,
                    })
                if not searching and len(matches) > _MODEL_LIMIT:
                    rows.append({
                        "kind": "more",
                        "source_id": sid,
                        "source": src,
                        "show_all": show_all,
                        "total": len(matches),
                    })
        return rows

    def _sync_selection_index(self) -> None:
        rows = self._tree_rows()
        if not rows:
            self.sel_idx = 0
            return
        if self.selected_source_id and self.selected_model_id:
            for idx, r in enumerate(rows):
                if (r["kind"] == "model"
                        and r["source_id"] == self.selected_source_id
                        and r["model_id"] == self.selected_model_id):
                    self.sel_idx = idx
                    return
        if self.selected_source_id:
            for idx, r in enumerate(rows):
                if r["kind"] == "source" and r["source_id"] == self.selected_source_id:
                    self.sel_idx = idx
                    return
        self.sel_idx = max(0, min(self.sel_idx, len(rows) - 1))
        self._remember_current_row(rows[self.sel_idx])

    def _remember_current_row(self, row: Optional[dict]) -> None:
        if not row:
            self.selected_source_id = ""
            self.selected_model_id = ""
            return
        self.selected_source_id = row["source_id"]
        self.selected_model_id = row.get("model_id", "") if row["kind"] == "model" else ""

    def _current_row(self) -> Optional[dict]:
        rows = self._tree_rows()
        if not rows:
            return None
        if self.sel_idx >= len(rows):
            self.sel_idx = len(rows) - 1
        if self.sel_idx < 0:
            self.sel_idx = 0
        return rows[self.sel_idx]

    # ── Navigation & actions ──────────────────────────────────────────

    def _switch_mode(self, target: str) -> None:
        if target not in ("local", "cloud") or target == self.mode:
            return
        self.mode = target
        self.search_mode = False
        self.search_query = ""
        self.selected_source_id = ""
        self.selected_model_id = ""
        self.sel_idx = 0
        if target == "cloud" and self.cloud_profile.get("signed_in") and self.cloud_data is None:
            self._exit_action("switch_cloud")
            return
        self._sync_selection_index()
        self._invalidate()

    def _move_tree(self, delta: int) -> None:
        rows = self._tree_rows()
        if not rows:
            return
        self.sel_idx = (self.sel_idx + delta) % len(rows)
        self._remember_current_row(rows[self.sel_idx])
        self._invalidate()

    def _select_row_index(self, idx: int) -> None:
        rows = self._tree_rows()
        if not (0 <= idx < len(rows)):
            return
        row = rows[idx]
        if row["kind"] == "more":
            sid = row["source_id"]
            self.show_all_map[sid] = not self.show_all_map.get(sid, False)
            self._sync_selection_index()
            self._invalidate()
            return
        self.sel_idx = idx
        self._remember_current_row(row)
        self._invalidate()

    def _toggle_fold(self, source_id: str, *, force: Optional[bool] = None) -> None:
        sources = self._sources()
        default_expanded_id = self.selected_source_id or (sources[0]["id"] if sources else "")
        cur = self.fold_overrides.get(source_id, source_id == default_expanded_id)
        self.fold_overrides[source_id] = (not cur) if force is None else bool(force)
        self._sync_selection_index()
        self._invalidate()

    def _do_toggle_master(self) -> None:
        if self._is_cloud_gate():
            return
        cur = self._is_activated()
        active_count = sum(1 for s in self._sources() if s.get("status") == "active")
        if not cur and active_count == 0:
            self._set_toast("Add and enable at least one provider before turning activation ON.", error=True)
            self._invalidate()
            return
        self._exit_action("toggle_master", not cur)

    def _do_activate_row(self) -> None:
        if self._is_cloud_gate():
            if not self.cloud_profile.get("signed_in"):
                if self.cloud_profile.get("official_backend"):
                    self._exit_action("cloud_login")
                else:
                    self._set_toast("Cloud Activation requires the official Laintas backend (laintas.com).", error=True)
                    self._invalidate()
            else:
                self._exit_action("refresh")
            return
        row = self._current_row()
        if row is None:
            self._exit_action("add_provider", "deepseek")
            return
        if row["kind"] == "more":
            sid = row["source_id"]
            self.show_all_map[sid] = not self.show_all_map.get(sid, False)
            self._sync_selection_index()
            self._invalidate()
        elif row["kind"] == "source":
            self._toggle_fold(row["source_id"])
        elif row["kind"] == "model":
            self._exit_action("use_model", {"source": row["source"], "model": row["model"]})

    # ── Renderers ─────────────────────────────────────────────────────

    def _render_header(self) -> list[tuple]:
        try:
            cols = self.app.output.get_size().columns if self.app else 80
        except Exception:
            cols = 80

        is_local = (self.mode == "local")
        cloud_dot = "●" if self.cloud_profile.get("signed_in") else "○"
        frags: list[tuple] = [
            ("class:header", " "),
            ("class:header.emblem", " L "),
            ("class:header.brand", " Active "),
            (
                "class:header.tab.active" if is_local else "class:header.tab",
                " ● Local " if is_local else " ○ Local ",
                _on_click(lambda: self._switch_mode("local")),
            ),
            ("class:header", " "),
            (
                "class:header.tab.active" if not is_local else "class:header.tab",
                f" {cloud_dot} Cloud ",
                _on_click(lambda: self._switch_mode("cloud")),
            ),
        ]

        if not self._is_cloud_gate():
            on = self._is_activated()
            sw_lbl = " ● Activated: ON " if on else " ○ Activated: OFF "
            sw_cls = "class:switch.on" if on else "class:switch.off"
            used = sum(get_cwidth(f[1]) for f in frags)
            gap = max(1, cols - used - get_cwidth(sw_lbl) - 1)
            frags.append(("class:header", " " * gap))
            frags.append((sw_cls, sw_lbl, _on_click(self._do_toggle_master)))
            frags.append(("class:header", " "))
        else:
            used = sum(get_cwidth(f[1]) for f in frags)
            gap = max(1, cols - used)
            frags.append(("class:header", " " * gap))
        return frags

    def _render_subbar(self) -> list[tuple]:
        if self._is_cloud_gate():
            return [
                ("class:subbar", " Cloud Activation (laintas.com/activate)  ·  "),
                ("class:btn", " Tab Local mode ", _on_click(lambda: self._switch_mode("local"))),
                ("class:subbar", "  "),
                ("class:btn", " g Guide ", _on_click(lambda: self._exit_action("guide"))),
            ]

        frags: list[tuple] = [
            ("", " "),
            ("class:btn.primary", " + Provider (a) ", _on_click(lambda: self._exit_action("add_provider", "deepseek"))),
            ("", " "),
            ("class:btn", " + Model (m) ", _on_click(lambda: self._trigger_add_model())),
            ("", " "),
            ("class:btn", " ↻ Refresh (r) ", _on_click(lambda: self._exit_action("refresh"))),
            ("", " "),
            ("class:btn", " ? Guide (g) ", _on_click(lambda: self._exit_action("guide"))),
        ]
        if self.mode == "local":
            frags.extend([
                ("", " "),
                ("class:btn", " 🔐 /vault (V) ", _on_click(lambda: self._exit_action("open_vault"))),
            ])
        if self.search_mode:
            frags.append(("class:search", f"   / {self.search_query}▏"))
        elif self.search_query:
            frags.append((
                "class:search",
                f"   / {self.search_query}",
                _on_click(lambda: (setattr(self, "search_mode", True), self._invalidate())),
            ))
        else:
            frags.append((
                "class:subbar",
                "   / Search models",
                _on_click(lambda: (setattr(self, "search_mode", True), self._invalidate())),
            ))
        return frags

    def _trigger_add_model(self) -> None:
        sources = self._sources()
        if not sources:
            self._set_toast("Add a provider first, then add a model.", error=True)
            self._invalidate()
            return
        row = self._current_row()
        target = row["source"] if row else sources[0]
        self._exit_action("add_model", target)

    def _render_cloud_gate(self) -> list[tuple]:
        try:
            sz = self.app.output.get_size() if self.app else None
            cols, rows = (sz.columns, sz.rows) if sz else (80, 20)
        except Exception:
            cols, rows = 80, 20

        lines: list[list[tuple]] = []
        lines.append([
            ("class:header.emblem", " L "),
            ("", "  "),
            ("class:card.title", "L A I N T A S   C L O U D   A C T I V A T E"),
        ])
        lines.append([])

        if not self.cloud_profile.get("signed_in"):
            if not self.cloud_profile.get("official_backend"):
                lines.append([("class:card.title", "Cloud Activation requires official laintas.com backend")])
                lines.append([("class:card.sub", "Switch to Local mode (Tab) to manage direct provider keys offline.")])
                lines.append([])
                lines.append([
                    ("class:btn.primary", " Switch to Local mode (Tab) ", _on_click(lambda: self._switch_mode("local"))),
                ])
            else:
                lines.append([("class:card.title", "My cloud model keys (laintas.com/activate)")])
                lines.append([("class:card.sub", "Sign in to seal provider API keys on the Laintas gateway (AES-256-GCM)")])
                lines.append([("class:card.sub", "and select them across all Laintas products as key/<slug>/<model>.")])
                lines.append([])
                lines.append([
                    ("class:btn.primary", " Sign in with Laintas (Enter) ", _on_click(lambda: self._exit_action("cloud_login"))),
                    ("", "   "),
                    ("class:btn", " Use Local mode (Tab) ", _on_click(lambda: self._switch_mode("local"))),
                ])
        else:
            acct = self.cloud_profile.get("display_name") or self.cloud_profile.get("user_id") or ""
            lines.append([("class:card.title", f"Could not load Cloud Activation ({acct})")])
            lines.append([("class:toast.err", f"✕  {self.cloud_error or 'Network error'}")])
            lines.append([])
            lines.append([
                ("class:btn.primary", " Retry (Enter / r) ", _on_click(lambda: self._exit_action("refresh"))),
                ("", "   "),
                ("class:btn", " Switch to Local (Tab) ", _on_click(lambda: self._switch_mode("local"))),
            ])

        top_pad = max(1, (rows - 4 - len(lines)) // 2)
        out: list[tuple] = [("", "\n" * top_pad)]
        for row_frags in lines:
            row_w = sum(get_cwidth(f[1]) for f in row_frags)
            left_pad = max(0, (cols - row_w) // 2)
            if left_pad:
                out.append(("", " " * left_pad))
            out.extend(row_frags)
            out.append(("", "\n"))
        return out

    def _render_tree_pane(self) -> list[tuple]:
        try:
            sz = self.app.output.get_size() if self.app else None
            total_cols = sz.columns if sz else 80
            vis_rows = max(6, (sz.rows - 6) if sz else 16)
        except Exception:
            total_cols, vis_rows = 80, 16
        pane_w = max(24, int(total_cols * 0.40))

        sources = self._sources()
        limit = self._source_limit()
        scroll_only = _on_row_mouse(on_scroll=self._move_tree)
        title_mode = "LOCAL PROVIDERS" if self.mode == "local" else "CLOUD PROVIDERS"
        out: list[tuple] = [
            ("class:pane.title", f" {title_mode} ({len(sources)}/{limit})\n", scroll_only),
        ]

        rows = self._tree_rows()
        if not rows:
            if self.search_query:
                out.append(("class:row.muted", "\n  No matching models.\n"))
            else:
                out.append(("class:row.muted", "\n  No providers yet.\n  Press 'a' or pick a preset →\n"))
            return out

        start = max(0, min(self.sel_idx - vis_rows // 2, max(0, len(rows) - vis_rows)))
        for idx in range(start, min(len(rows), start + vis_rows)):
            r = rows[idx]
            sel = (idx == self.sel_idx)
            row_mouse = _on_row_mouse(
                on_click=lambda i=idx: self._select_row_index(i),
                on_scroll=self._move_tree,
            )
            if r["kind"] == "source":
                src = r["source"]
                sid = r["source_id"]
                status = src.get("status")
                chev = "▾" if r["expanded"] else "▸"
                mono = _monogram(src)
                count_s = f"{r['model_count']}"
                dot_ch = "●" if status in ("active", "invalid") else "○"
                dot_cls = (
                    "class:row.selected" if sel else
                    ("class:dot.good" if status == "active" else
                     ("class:dot.bad" if status == "invalid" else "class:dot.off"))
                )
                cls = "class:row.selected" if sel else "class:row"
                name_room = max(6, pane_w - len(count_s) - 11)
                name = _trunc(str(src.get("label") or sid), name_room)
                chev_click = _on_click(lambda s=sid: self._toggle_fold(s))
                prefix = f" {'▸' if sel else ' '}"
                out.append((cls, prefix, row_mouse))
                out.append((cls, f"{chev} ", chev_click))
                left_txt = f"[{mono}] {name}"
                gap = max(1, pane_w - get_cwidth(prefix) - 2 - get_cwidth(left_txt) - 2 - len(count_s) - 1)
                out.append((cls, left_txt + (" " * gap), row_mouse))
                out.append((dot_cls, dot_ch + " ", row_mouse))
                out.append(("class:row.selected" if sel else "class:row.muted", count_s + " \n", row_mouse))
            elif r["kind"] == "model":
                m = r["model"]
                m_on = m.get("enabled") is not False
                cls = "class:row.selected" if sel else ("class:row" if m_on else "class:row.muted")
                tag = "" if m_on else " [off]"
                room = max(6, pane_w - len(tag) - 6)
                mid = _trunc(str(m.get("id") or ""), room)
                line = _pad(f"    {'▸' if sel else '·'} {mid}{tag}", pane_w)
                out.append((cls, line + "\n", row_mouse))
            else:
                lbl = "Show less" if r["show_all"] else f"Show all ({r['total']})"
                cls = "class:row.selected" if sel else "class:badge"
                out.append((cls, _pad(f"      ↳ {lbl}", pane_w) + "\n", row_mouse))
        return out

    def _render_detail_pane(self) -> list[tuple]:
        sources = self._sources()
        if not sources:
            return self._render_empty_detail()
        row = self._current_row()
        if row is None:
            return self._render_empty_detail()
        if row["kind"] == "model":
            return self._render_model_detail(row["source"], row["model"])
        return self._render_source_detail(row["source"])

    def _render_empty_detail(self) -> list[tuple]:
        is_local = (self.mode == "local")
        subtitle = (
            "Add a key (stored encrypted in /vault or local file), flip Activated ON,\n"
            "  and select local/<slug>/<model> in /model — calls go straight from this machine."
            if is_local else
            "Add a key (sealed AES-256-GCM by Laintas gateway), flip Activated ON,\n"
            "  and select key/<slug>/<model> across every Laintas product ($0 billed)."
        )
        out: list[tuple] = [
            ("class:pane.title", " QUICK ADD PROVIDER\n\n"),
            ("class:card.title", "  Pick a provider to add your first key\n"),
            ("class:row.muted", f"  {subtitle}\n\n"),
        ]
        quick = [mr.PRESETS[pid] for pid in mr.QUICK_PRESET_IDS if pid in mr.PRESETS]
        quick.append(mr.PRESETS["custom"])
        for idx, preset in enumerate(quick, 1):
            host = mr.host_of(preset.base_url) or "Any OpenAI-compatible URL"
            out.append(("class:row", "  "))
            out.append((
                "class:btn",
                f" {idx}  + {preset.label} ",
                _on_click(lambda pid=preset.id: self._exit_action("add_provider", pid)),
            ))
            out.append(("class:row.muted", f"   {host}\n"))
        return out

    def _render_source_detail(self, src: dict) -> list[tuple]:
        status = str(src.get("status") or "active")
        on = (status == "active")
        invalid = (status == "invalid")
        models = list(src.get("models") or [])
        enabled_count = sum(1 for m in models if m.get("enabled") is not False)
        prefix = _model_prefix(self.mode, src)
        host = mr.host_of(str(src.get("base_url") or ""))

        pill_txt = " Active " if on else (" Rejected " if invalid else " Off ")
        pill_cls = "class:badge.good" if on else ("class:badge.bad" if invalid else "class:badge.off")

        out: list[tuple] = [
            ("class:pane.title", " PROVIDER DETAIL\n"),
            ("class:card.title", f" [{_monogram(src)}] {src.get('label') or src.get('slug')}  "),
            (pill_cls, pill_txt),
            ("", "\n"),
            ("class:row.muted", f" {host} · "),
            ("class:detail.code", f" {prefix}… "),
            ("class:row.muted", f" · {enabled_count}/{len(models)} models enabled\n\n"),
        ]

        if src.get("last_error"):
            out.append(("class:toast.err", f" ✕ {src['last_error']}\n\n"))

        out.append(("class:detail.heading", " KEY & SECURITY\n"))
        out.append(("class:detail.label", " Base URL    "))
        out.append(("class:row", f"{src.get('base_url') or ''}\n"))

        can_move_vault = False
        if self.mode == "local":
            loc_src = mr.get_local_source(str(src.get("slug") or ""))
            auth_txt = mr.source_auth_summary(loc_src) if loc_src else str(src.get("auth") or "stored")
            can_move_vault = bool(loc_src and loc_src.auth == "stored")
            out.append(("class:detail.label", " Key storage "))
            out.append(("class:row", f"{auth_txt}\n"))
            if loc_src:
                refusal = mr.policy_refusal_for_source(loc_src)
                if refusal:
                    out.append(("class:toast.err", f" Policy      Blocked: {refusal}\n"))
        else:
            hint = src.get("key_hint") or "sealed"
            out.append(("class:detail.label", " Key hint    "))
            out.append(("class:row", f"{hint}  (AES-256-GCM sealed by gateway)\n"))
            sealed = str(src.get("sealed") or "")
            if sealed:
                out.append(("class:detail.label", " Ciphertext  "))
                out.append(("class:row.muted", f"{_trunc(sealed, 44)}\n"))

        if src.get("last_checked_at"):
            out.append(("class:detail.label", " Checked     "))
            out.append(("class:row.muted", f"{src['last_checked_at']}\n"))

        out.append(("", "\n"))
        out.append(("class:detail.heading", " ACTIONS\n "))
        out.append((
            "class:btn.primary",
            " c Check & sync ",
            _on_click(lambda s=src: self._exit_action("check_source", s)),
        ))
        out.append(("", " "))
        out.append((
            "class:btn",
            " e Disable " if on else " e Enable ",
            _on_click(lambda s=src: self._exit_action("toggle_source", s)),
        ))
        out.append(("", " "))
        out.append((
            "class:btn",
            " m + Model ",
            _on_click(lambda s=src: self._exit_action("add_model", s)),
        ))
        out.append(("", "\n\n "))
        out.append((
            "class:btn",
            " k Edit / Key ",
            _on_click(lambda s=src: self._exit_action("edit_source", s)),
        ))
        out.append(("", " "))
        out.append((
            "class:btn",
            " b Batch models ",
            _on_click(lambda s=src: self._exit_action("batch_models", s)),
        ))
        if can_move_vault:
            out.append(("", " "))
            out.append((
                "class:btn.primary",
                " v Move to /vault ",
                _on_click(lambda s=src: self._exit_action("move_to_vault", s)),
            ))
        out.append(("", " "))
        out.append((
            "class:btn.danger",
            " d Remove ",
            _on_click(lambda s=src: self._exit_action("delete_source", s)),
        ))
        out.append(("", "\n\n"))

        if not self._is_activated():
            out.append(("class:row.muted", " Tip: press Space (or click top-right switch) to turn Activated ON\n"))
            out.append(("class:row.muted", " so enabled models appear in /model for explicit selection.\n"))
        else:
            out.append(("class:row.muted", " Expand this provider (→ or Enter) to inspect or select individual models.\n"))
        return out

    def _render_model_detail(self, src: dict, model: dict) -> list[tuple]:
        mid = str(model.get("id") or "")
        full_id = _model_prefix(self.mode, src) + mid
        m_on = model.get("enabled") is not False
        caps = list(model.get("caps") or [])
        win = int(model.get("context_window") or 0)
        win_txt = f"{mr.format_context_window(win)} ({win:,} tokens)" if win > 0 else "Not declared"
        basis = _BASIS_LABELS.get(str(model.get("basis") or ""), "")

        out: list[tuple] = [
            ("class:pane.title", " MODEL DETAIL\n"),
            ("class:card.title", f" {mid}  "),
            ("class:badge.good" if m_on else "class:badge.off", " Enabled " if m_on else " Off "),
            ("", "\n "),
            ("class:detail.code", f" {full_id} "),
            ("", "\n\n"),
            ("class:detail.label", " Provider        "),
            ("class:row", f"{src.get('label') or src.get('slug')}\n"),
            ("class:detail.label", " Context window  "),
            ("class:row", f"{win_txt}\n"),
            ("class:detail.label", " Capabilities    "),
        ]
        if caps:
            for c in caps:
                out.append(("class:badge", f" {_cap_name(c, self._catalog())} "))
                out.append(("", " "))
            out.append(("", "\n"))
        else:
            out.append(("class:row.muted", "Not used\n"))
        if basis:
            out.append(("class:detail.label", " Classified by   "))
            out.append(("class:row.muted", f"{basis}\n"))

        out.append(("", "\n"))
        out.append(("class:detail.heading", " ACTIONS\n "))
        if "chat" in caps:
            out.append((
                "class:btn.primary",
                " u Use in terminal ",
                _on_click(lambda s=src, m=model: self._exit_action("use_model", {"source": s, "model": m})),
            ))
            out.append(("", " "))
        out.append((
            "class:btn",
            " e Disable " if m_on else " e Enable ",
            _on_click(lambda s=src, m=model: self._exit_action("toggle_model", {"source": s, "model": m})),
        ))
        out.append(("", " "))
        out.append((
            "class:btn",
            " w Window ",
            _on_click(lambda s=src, m=model: self._exit_action("edit_window", {"source": s, "model": m})),
        ))
        out.append(("", " "))
        out.append((
            "class:btn",
            " p Capabilities ",
            _on_click(lambda s=src, m=model: self._exit_action("edit_caps", {"source": s, "model": m})),
        ))
        out.append(("", "\n\n "))
        out.append((
            "class:btn",
            " ← Back to provider ",
            _on_click(lambda sid=str(src.get("id") or src.get("slug") or ""): self._jump_to_source(sid)),
        ))
        out.append(("", "\n"))
        return out

    def _jump_to_source(self, source_id: str) -> None:
        self.selected_source_id = source_id
        self.selected_model_id = ""
        self._sync_selection_index()
        self._invalidate()

    def _render_toast_bar(self) -> list[tuple]:
        if not self._has_active_toast():
            return []
        cls = "class:toast.err" if self.toast_err else "class:toast.ok"
        prefix = " ✕ " if self.toast_err else " ✓ "
        return [(cls, prefix + self.toast, _on_click(lambda: (setattr(self, "toast", ""), self._invalidate())))]

    def _render_footer(self) -> list[tuple]:
        if self.search_mode:
            return [
                ("class:footer.key", " Type"), ("class:footer", " filter models  "),
                ("class:footer.key", "Enter"), ("class:footer", " done  "),
                ("class:footer.key", "Esc"), ("class:footer", " clear search"),
            ]
        if self._is_cloud_gate():
            return [
                ("class:footer.key", " Enter"), ("class:footer", " sign in / retry  "),
                ("class:footer.key", "Tab"), ("class:footer", " switch Local/Cloud  "),
                ("class:footer.key", "g"), ("class:footer", " guide  "),
                ("class:footer.key", "q/Esc"), ("class:footer", " close"),
            ]
        return [
            ("class:footer.key", " ↑↓"), ("class:footer", " nav  "),
            ("class:footer.key", "←→"), ("class:footer", " fold  "),
            ("class:footer.key", "Tab"), ("class:footer", " Local/Cloud  "),
            ("class:footer.key", "Space"), ("class:footer", " toggle Active  "),
            ("class:footer.key", "a"), ("class:footer", " +provider  "),
            ("class:footer.key", "/"), ("class:footer", " search  "),
            ("class:footer.key", "q/Esc"), ("class:footer", " close"),
        ]

    # ── Run loop ──────────────────────────────────────────────────────

    def run_once(self, *, input=None, output=None) -> tuple[str, Any]:
        kb = KeyBindings()

        @kb.add("escape", eager=True)
        def _esc(event):
            if self.search_mode:
                self.search_mode = False
                self.search_query = ""
                self._sync_selection_index()
                self._invalidate()
                return
            if self.search_query:
                self.search_query = ""
                self._sync_selection_index()
                self._invalidate()
                return
            self._exit_action("quit")

        @kb.add("c-c")
        def _ctrl_c(event):
            self._exit_action("quit")

        @kb.add("tab")
        def _tab(event):
            if self.search_mode:
                return
            self._switch_mode("cloud" if self.mode == "local" else "local")

        @kb.add("up")
        @kb.add("k")
        def _up(event):
            if self.search_mode and event.data == "k":
                self.search_query += "k"
                self._sync_selection_index()
                self._invalidate()
                return
            if event.data == "k" and not self._is_cloud_gate():
                # 'k' on source detail edits/replaces key; use up arrow to move up if desired
                row = self._current_row()
                if row and row["kind"] == "source":
                    self._exit_action("edit_source", row["source"])
                    return
            if not self._is_cloud_gate():
                self._move_tree(-1)

        @kb.add("down")
        @kb.add("j")
        def _down(event):
            if self.search_mode and event.data == "j":
                self.search_query += "j"
                self._sync_selection_index()
                self._invalidate()
                return
            if not self._is_cloud_gate():
                self._move_tree(1)

        @kb.add("left")
        def _left(event):
            if self.search_mode or self._is_cloud_gate():
                return
            row = self._current_row()
            if not row:
                return
            if row["kind"] == "model":
                self._jump_to_source(row["source_id"])
            elif row["kind"] == "source" and row.get("expanded"):
                self._toggle_fold(row["source_id"], force=False)

        @kb.add("right")
        def _right(event):
            if self.search_mode or self._is_cloud_gate():
                return
            row = self._current_row()
            if row and row["kind"] == "source" and not row.get("expanded"):
                self._toggle_fold(row["source_id"], force=True)

        @kb.add("enter")
        @kb.add("c-m")
        def _enter(event):
            if self.search_mode:
                self.search_mode = False
                self._invalidate()
                return
            self._do_activate_row()

        @kb.add(" ")
        def _space(event):
            if self.search_mode:
                self.search_query += " "
                self._sync_selection_index()
                self._invalidate()
                return
            self._do_toggle_master()

        @kb.add("/")
        def _start_search(event):
            if not self._is_cloud_gate():
                self.search_mode = True
                self._invalidate()

        @kb.add("backspace")
        @kb.add("c-h")
        def _bs(event):
            if self.search_mode:
                self.search_query = self.search_query[:-1]
                self._sync_selection_index()
                self._invalidate()

        def _shortcut_or_search(ch: str, fn: Callable[[], None]):
            @kb.add(ch)
            def _handler(event):
                if self.search_mode:
                    self.search_query += ch
                    self._sync_selection_index()
                    self._invalidate()
                    return
                fn()

        _shortcut_or_search("q", lambda: self._exit_action("quit"))
        _shortcut_or_search("t", self._do_toggle_master)
        _shortcut_or_search("g", lambda: self._exit_action("guide"))
        _shortcut_or_search("r", lambda: self._exit_action("refresh"))
        _shortcut_or_search("V", lambda: self._exit_action("open_vault") if self.mode == "local" else None)

        def _act_add():
            if not self._is_cloud_gate():
                self._exit_action("add_provider", "deepseek")

        def _act_add_model():
            if not self._is_cloud_gate():
                self._trigger_add_model()

        def _act_check():
            row = self._current_row()
            if row and not self._is_cloud_gate():
                self._exit_action("check_source", row["source"])

        def _act_toggle():
            row = self._current_row()
            if not row or self._is_cloud_gate():
                return
            if row["kind"] == "model":
                self._exit_action("toggle_model", {"source": row["source"], "model": row["model"]})
            elif row["kind"] == "source":
                self._exit_action("toggle_source", row["source"])

        def _act_delete():
            row = self._current_row()
            if row and row["kind"] == "source" and not self._is_cloud_gate():
                self._exit_action("delete_source", row["source"])

        def _act_batch():
            row = self._current_row()
            if row and not self._is_cloud_gate():
                self._exit_action("batch_models", row["source"])

        def _act_move_vault():
            row = self._current_row()
            if row and self.mode == "local" and not self._is_cloud_gate():
                src = row["source"]
                loc = mr.get_local_source(str(src.get("slug") or ""))
                if loc and loc.auth == "stored":
                    self._exit_action("move_to_vault", src)

        def _act_use_model():
            row = self._current_row()
            if row and row["kind"] == "model" and not self._is_cloud_gate():
                self._exit_action("use_model", {"source": row["source"], "model": row["model"]})

        def _act_edit_window():
            row = self._current_row()
            if row and row["kind"] == "model" and not self._is_cloud_gate():
                self._exit_action("edit_window", {"source": row["source"], "model": row["model"]})

        def _act_edit_caps():
            row = self._current_row()
            if row and row["kind"] == "model" and not self._is_cloud_gate():
                self._exit_action("edit_caps", {"source": row["source"], "model": row["model"]})

        _shortcut_or_search("a", _act_add)
        _shortcut_or_search("m", _act_add_model)
        _shortcut_or_search("c", _act_check)
        _shortcut_or_search("e", _act_toggle)
        _shortcut_or_search("d", _act_delete)
        _shortcut_or_search("b", _act_batch)
        _shortcut_or_search("v", _act_move_vault)
        _shortcut_or_search("u", _act_use_model)
        _shortcut_or_search("w", _act_edit_window)
        _shortcut_or_search("p", _act_edit_caps)

        # Quick-add digit keys 1..8 when empty
        quick_ids = [*mr.QUICK_PRESET_IDS, "custom"]
        for i, pid in enumerate(quick_ids, 1):
            def _make_quick(preset_id=pid):
                def _go():
                    if not self._is_cloud_gate() and not self._sources():
                        self._exit_action("add_provider", preset_id)
                return _go
            _shortcut_or_search(str(i), _make_quick())

        @kb.add("<any>")
        def _any_char(event):
            if not self.search_mode:
                return
            data = event.data or ""
            if data and not any(ord(c) < 32 or ord(c) == 127 for c in data):
                self.search_query += data
                self._sync_selection_index()
                self._invalidate()

        is_gate = Condition(self._is_cloud_gate)
        has_toast = Condition(self._has_active_toast)

        board_body = VSplit([
            Window(content=FormattedTextControl(self._render_tree_pane),
                   width=Dimension(weight=40, min=24)),
            Window(width=1, char="│", style="class:border"),
            Window(content=FormattedTextControl(self._render_detail_pane),
                   width=Dimension(weight=60, min=28)),
        ])
        gate_body = Window(content=FormattedTextControl(self._render_cloud_gate))

        root = HSplit([
            Window(height=1, content=FormattedTextControl(self._render_header), style="class:header"),
            Window(height=1, content=FormattedTextControl(self._render_subbar)),
            Window(height=1, char="─", style="class:border"),
            ConditionalContainer(gate_body, filter=is_gate),
            ConditionalContainer(board_body, filter=~is_gate),
            ConditionalContainer(
                Window(height=1, content=FormattedTextControl(self._render_toast_bar)),
                filter=has_toast,
            ),
            Window(height=1, content=FormattedTextControl(self._render_footer), style="class:footer"),
        ])

        def _build(inp, out):
            return Application(
                layout=Layout(root),
                key_bindings=kb,
                style=_theme_style(),
                full_screen=True,
                mouse_support=True,
                input=inp,
                output=out,
            )

        if input is not None and output is not None:
            self.app = _build(input, output)
            return self.app.run()
        with pui._private_terminal() as (reader, out):
            self.app = _build(reader, out)
            return self.app.run()


# ── Vault Integration Helpers ───────────────────────────────────────────

def _unlock_or_create_vault(heading: str = "Unlock Laintas Vault") -> Optional[pv.PasswordVault]:
    """Unlock an existing local /vault (or set up a new 6-digit PIN if none exists)."""
    vault = pv.PasswordVault()
    if vault.exists():
        is_legacy = vault.lock_mode() != "pin"
        secret = vault_tui.run_pin_gate(
            mode="unlock",
            heading=heading,
            subtitle="Enter your 6-digit /vault PIN (or Tab for legacy password).",
            allow_passphrase_toggle=is_legacy,
            legacy_hint=is_legacy,
            verify_fn=vault.unlock,
        )
        if not secret or not vault.is_unlocked():
            vault.lock()
            return None
        return vault

    pin = vault_tui.run_pin_gate(
        mode="setup",
        heading="Create Local /vault (6-digit PIN)",
        subtitle="Encrypts your API keys locally in vault.bin (compatible with /vault).",
    )
    if not pin:
        return None
    try:
        vault.create(pin)
        return vault
    except pv.VaultExists:
        if vault.unlock(pin):
            return vault
        vault.lock()
        return None
    except pv.VaultError:
        vault.lock()
        return None


def _pick_key_from_vault(*, base_url: str = "") -> tuple[Optional[str], Optional[str], str]:
    """Pick an existing API key from /vault. Returns (cred_id, raw_key, error_msg)."""
    vault = pv.PasswordVault()
    if not vault.exists():
        return None, None, "No local /vault exists yet — open /vault to add keys or enter a key directly."
    vault = _unlock_or_create_vault("Unlock /vault to pick API key")
    if vault is None:
        return None, None, "Vault unlock cancelled."
    try:
        entries = mr.list_vault_api_keys(vault, base_url=base_url)
        if not entries:
            return None, None, "No API key / secret entries found in /vault."
        rows = []
        for e in entries:
            origins = ", ".join(e.get("origins") or []) or "no origin"
            rows.append((str(e["description"]), f"{origins} · {e['id']}"))
        try:
            chosen = pui._select_dialog(
                rows,
                title="Pick API key from /vault",
                full_screen=True,
                search=True,
                hint="↑↓ navigate · / search · Enter select · Esc cancel",
            )
        except Exception:
            for idx, r in enumerate(rows, 1):
                print(f"  {idx}. {r[0]} — {r[1]}")
            raw = pui._ask("Entry number (empty cancels): ")
            chosen = rows[int(raw) - 1] if raw and raw.isdigit() and 1 <= int(raw) <= len(rows) else None
        if chosen is None:
            return None, None, "Cancelled."
        idx = rows.index(chosen)
        cred_id = str(entries[idx]["id"])
        sec = vault.get_secret(cred_id)
        val = str(sec.get("secret") or sec.get("password") or "").strip()
        sec.clear()
        if not val:
            return None, None, "Selected /vault entry has an empty secret."
        mr.cache_vault_key(cred_id, val)
        return cred_id, val, ""
    except pv.VaultError as exc:
        return None, None, f"Vault error: {exc}"
    finally:
        vault.lock()


def _detect_key_env_vars() -> list[tuple[str, str]]:
    out = []
    for k in sorted(os.environ):
        up = k.upper()
        if ("API_KEY" in up or up.endswith("_KEY")) and os.environ.get(k, "").strip():
            out.append((f"${k}", "environment variable (key stays out of disk)"))
    return out


# ── Modal Flows ─────────────────────────────────────────────────────────

def _choose_preset(initial_preset: str = "") -> Optional[mr.Preset]:
    if initial_preset and initial_preset in mr.PRESETS and initial_preset != "_pick":
        return mr.PRESETS[initial_preset]
    group_titles = {"popular": "Popular", "cn": "China", "global": "Global", "custom": "Custom"}
    rows = [
        (p.label, f"[{group_titles.get(p.group, p.group)}] {p.base_url or 'Any OpenAI-compatible URL'}")
        for p in mr.PROVIDER_PRESETS
    ]
    try:
        chosen = pui._select_dialog(
            rows,
            title="Add Provider — Choose Preset",
            full_screen=True,
            search=True,
            hint="↑↓ navigate · type to filter · Enter select · Esc cancel",
        )
    except Exception:
        for i, r in enumerate(rows, 1):
            print(f"  {i}. {r[0]} — {r[1]}")
        raw = pui._ask("Provider number: ")
        chosen = rows[int(raw) - 1] if raw and raw.isdigit() and 1 <= int(raw) <= len(rows) else None
    if chosen is None:
        return None
    return mr.PROVIDER_PRESETS[rows.index(chosen)]


def _prompt_key_source(mode: str, preset: mr.Preset) -> tuple[str, str, str, str]:
    """Ask user how to supply the API key.

    Returns ``(kind, raw_key, key_env, vault_cred_id)`` where ``kind`` is one of:
    ``"direct"``, ``"vault"``, ``"env"``, or ``"cancel"``.
    """
    options = [
        ("Paste API key (hidden)", f"Direct /dev/tty input ({preset.hint})"),
        ("Pick key from /vault", "Use an encrypted API key already saved in Laintas Vault"),
    ]
    if mode == "local":
        options.append(("Environment variable ($VAR)", "Read key from an env var without storing it"))
    try:
        chosen = pui._select_dialog(
            options,
            title=f"{preset.label} — API Key Source",
            full_screen=True,
            hint="↑↓ choose · Enter select · Esc cancel",
        )
    except Exception:
        chosen = options[0]
    if chosen is None:
        return "cancel", "", "", ""

    choice = chosen[0]
    if choice.startswith("Pick key"):
        cred_id, raw_key, err = _pick_key_from_vault(base_url=preset.base_url)
        if err or not raw_key:
            return f"error:{err or 'Cancelled.'}", "", "", ""
        return "vault", raw_key, "", cred_id or ""

    if choice.startswith("Environment"):
        env_rows = _detect_key_env_vars() + [("Enter custom variable name…", "e.g. OPENAI_API_KEY")]
        try:
            picked = pui._select_dialog(
                env_rows,
                title="Choose API Key Environment Variable",
                full_screen=True,
                search=True,
            )
        except Exception:
            picked = env_rows[-1]
        if picked is None:
            return "cancel", "", "", ""
        if picked[0].startswith("$"):
            var_name = picked[0][1:]
        else:
            raw = pui._ask("Environment variable name (without $): ")
            if not raw or not raw.strip():
                return "cancel", "", "", ""
            var_name = raw.strip().lstrip("$")
        probe = os.environ.get(var_name, "").strip()
        if not probe:
            return f"error:${var_name} is unset or empty.", "", "", ""
        return "env", probe, var_name, ""

    raw_key = pui._secret(f"{preset.label} API Key (hidden, {preset.hint}; Esc cancels): ")
    if raw_key is None or not raw_key.strip():
        return "cancel", "", "", ""
    return "direct", raw_key.strip(), "", ""


def _add_provider_modal(
    mode: str,
    initial_preset: str,
    cloud_client: Optional[acs.CloudActiveClient],
) -> tuple[str, bool, str]:
    """Add & live-verify a provider in Local or Cloud mode.

    Returns ``(message, is_error, new_source_id)``.
    """
    preset = _choose_preset(initial_preset if initial_preset != "deepseek" else "_pick")
    if preset is None:
        return "Cancelled.", False, ""

    # Customize Base URL / label when Custom (or optionally for any preset)
    label = preset.label if preset.id != "custom" else ""
    base_url = preset.base_url
    test_model = preset.test_model

    if preset.id == "custom":
        raw_label = pui._ask("Display name (e.g. My Relay): ")
        if not raw_label or not raw_label.strip():
            return "Cancelled.", False, ""
        label = raw_label.strip()
        raw_url = pui._ask("Base URL (up to /v1, https or localhost): ")
        if not raw_url or not raw_url.strip():
            return "Cancelled.", False, ""
        base_url = raw_url.strip()
        raw_test = pui._ask("Test model (optional, Enter to skip): ")
        if raw_test is None:
            return "Cancelled.", False, ""
        test_model = raw_test.strip()

    try:
        base_url = mr.normalize_url(base_url)
    except ValueError as exc:
        return str(exc), True, ""

    key_kind, probe_key, key_env, vault_cred_id = _prompt_key_source(mode, preset)
    if key_kind == "cancel":
        return "Cancelled.", False, ""
    if key_kind.startswith("error:"):
        return key_kind[6:], True, ""

    # Auto-detect provider hint if key prefix looks like another preset
    hint_id = mr.detect_provider_hint(probe_key)
    if hint_id and hint_id != preset.id and preset.id != "custom" and hint_id in mr.PRESETS:
        hint_p = mr.PRESETS[hint_id]
        if pui._confirm(f"Key prefix looks like {hint_p.label}. Switch provider to {hint_p.label}?", default_no=False):
            preset = hint_p
            label = preset.label
            base_url = preset.base_url
            test_model = preset.test_model

    # ── Cloud mode: seal & verify on laintas.com/api/keys ─────────────
    if mode == "cloud":
        if cloud_client is None:
            return "Not signed in to Laintas Cloud.", True, ""
        slug = mr.derive_slug(label)
        try:
            res = cloud_client.create_source(
                label=label,
                base_url=base_url,
                api_key=probe_key,
                slug=slug,
                test_model=test_model,
            )
            src = res.get("source") or {}
            sid = str(src.get("id") or "")
            count = len(src.get("models") or [])
            return f"Verified & sealed '{label}' in Cloud ({count} model(s) discovered).", False, sid
        except acs.CloudActiveError as exc:
            return f"Cloud verification failed: {exc}", True, ""

    # ── Local mode: verify live directly, then save (Vault / env / file) ──
    try:
        models = mr.verify_local_provider(base_url, probe_key, test_model=test_model)
    except Exception as exc:
        return f"Provider verification failed: {exc} (nothing saved)", True, ""

    slug = preset.id if (preset.id != "custom" and mr.get_local_source(preset.id) is None) else mr.derive_slug(label)
    while mr.get_local_source(slug) is not None:
        slug = mr.derive_slug(f"{label}-{os.urandom(2).hex()}")

    save_key = ""
    if key_kind == "direct":
        # Offer /vault encrypted storage (recommended) vs local 0600 file
        store_rows = [
            ("Encrypt in Laintas Vault (/vault)  [Recommended]", "Stored in AES-256-GCM vault.bin; syncable with vault.laintas.com"),
            ("Local key file (model_keys.json, 0600)", "No Vault PIN needed; stored locally with 0600 permissions"),
        ]
        try:
            chosen_store = pui._select_dialog(
                store_rows,
                title=f"Where should '{label}' API key be stored?",
                full_screen=True,
                hint="↑↓ choose · Enter confirm · Esc cancel",
            )
        except Exception:
            chosen_store = store_rows[1]
        if chosen_store is None:
            return "Cancelled; nothing saved.", False, ""
        if chosen_store[0].startswith("Encrypt in"):
            vault = _unlock_or_create_vault(f"Unlock /vault to store {label} key")
            if vault is None:
                return "Vault unlock cancelled; nothing saved.", False, ""
            try:
                vault_cred_id = mr.save_key_to_vault(vault, label, base_url, probe_key)
            except pv.VaultError as exc:
                return f"Could not save key to /vault: {exc}", True, ""
            finally:
                vault.lock()
        else:
            save_key = probe_key

    try:
        src = mr.save_local_source(
            slug,
            label=label,
            preset=preset.id,
            base_url=base_url,
            models=models,
            key=save_key,
            key_env=key_env,
            vault_cred_id=vault_cred_id,
            key_hint=probe_key[-4:] if len(probe_key) >= 4 else "",
        )
    except (OSError, ValueError) as exc:
        return f"Save failed: {exc}", True, ""

    where = "/vault" if vault_cred_id else (f"${key_env}" if key_env else "local file")
    return f"Verified & added '{src.label}' ({len(src.models)} model(s), key in {where}).", False, src.slug


def _add_model_modal(
    mode: str,
    source: dict,
    cloud_client: Optional[acs.CloudActiveClient],
) -> tuple[str, bool, str]:
    raw_id = pui._ask(f"Model ID to add to '{source.get('label')}' (e.g. deepseek-v3): ")
    if not raw_id or not raw_id.strip():
        return "Cancelled.", False, ""
    mid = raw_id.strip()
    if not mr.is_valid_model_id(mid):
        return "Invalid model ID format.", True, ""
    existing = list(source.get("models") or [])
    if any(m.get("id") == mid for m in existing):
        return f"Model '{mid}' is already listed.", True, ""
    if len(existing) >= mr.MAX_LOCAL_MODELS:
        return f"At most {mr.MAX_LOCAL_MODELS} models per provider.", True, ""

    cap_choices = [(mr.CAP_LABELS.get(c, c), c) for c in ("chat", *mr.STANDALONE)]
    try:
        picked = pui._select_dialog(
            cap_choices,
            title=f"Primary capability for {mid}",
            full_screen=True,
        )
        cap = picked[1] if picked else "chat"
    except Exception:
        cap = "chat"

    entry = {
        "id": mid,
        "context_window": 0,
        "caps": [cap],
        "basis": "person",
        "enabled": True,
    }
    next_models = [entry, *existing]
    try:
        if mode == "cloud":
            assert cloud_client is not None
            cloud_client.update_source(str(source["id"]), models=next_models)
        else:
            mr.update_local_source(str(source["slug"]), models=next_models)
        return f"Added model '{mid}'.", False, mid
    except Exception as exc:
        return f"Could not add model: {exc}", True, ""


def _edit_source_modal(
    mode: str,
    source: dict,
    cloud_client: Optional[acs.CloudActiveClient],
) -> tuple[str, bool]:
    label = str(source.get("label") or "")
    base_url = str(source.get("base_url") or "")
    rows = [
        ("Rename display label", label),
        ("Replace API key (hidden input)", "Verifies live before replacing"),
        ("Replace API key from /vault", "Pick an encrypted secret from Laintas Vault"),
        ("Change Base URL + replace API key", base_url),
    ]
    if mode == "local":
        rows.append(("Use environment variable ($VAR)", "Switch key to an environment variable"))
    try:
        chosen = pui._select_dialog(
            rows,
            title=f"Edit Provider — {label}",
            full_screen=True,
            hint="↑↓ choose · Enter select · Esc cancel",
        )
    except Exception:
        return "Cancelled.", False
    if chosen is None:
        return "Cancelled.", False
    act = chosen[0]

    if act.startswith("Rename"):
        new_label = pui._ask(f"New display name [{label}]: ")
        if not new_label or not new_label.strip() or new_label.strip() == label:
            return "Unchanged.", False
        try:
            if mode == "cloud":
                assert cloud_client is not None
                cloud_client.update_source(str(source["id"]), label=new_label.strip())
            else:
                mr.update_local_source(str(source["slug"]), label=new_label.strip())
            return f"Renamed to '{new_label.strip()}'.", False
        except Exception as exc:
            return str(exc), True

    if act.startswith("Use environment"):
        raw_var = pui._ask("Environment variable name (without $): ")
        if not raw_var or not raw_var.strip():
            return "Cancelled.", False
        var = raw_var.strip().lstrip("$")
        probe = os.environ.get(var, "").strip()
        if not probe:
            return f"${var} is unset or empty.", True
        try:
            mr.verify_local_provider(base_url, probe)
            mr.update_local_source(str(source["slug"]), key_env=var, status="active", last_error="")
            return f"Switched '{label}' to ${var} and verified.", False
        except Exception as exc:
            return f"Verification failed: {exc}", True

    new_url = base_url
    if act.startswith("Change Base URL"):
        raw_url = pui._ask(f"New Base URL [{base_url}]: ")
        if not raw_url or not raw_url.strip():
            return "Cancelled.", False
        try:
            new_url = mr.normalize_url(raw_url.strip())
        except ValueError as exc:
            return str(exc), True

    vault_cred_id = ""
    if "from /vault" in act:
        cid, new_key, err = _pick_key_from_vault(base_url=new_url)
        if err or not new_key:
            return err or "Cancelled.", bool(err and err != "Cancelled.")
        vault_cred_id = cid or ""
    else:
        new_key = pui._secret("New API key (hidden; Esc cancels): ")
        if not new_key or not new_key.strip():
            return "Cancelled.", False
        new_key = new_key.strip()

    try:
        if mode == "cloud":
            assert cloud_client is not None
            kwargs: dict[str, Any] = {"api_key": new_key}
            if new_url != base_url:
                kwargs["base_url"] = new_url
            cloud_client.update_source(str(source["id"]), **kwargs)
            return "Verified & replaced Cloud API key.", False
        mr.verify_local_provider(new_url, new_key)
        if vault_cred_id:
            mr.update_local_source(
                str(source["slug"]),
                base_url=new_url,
                vault_cred_id=vault_cred_id,
                key_hint=new_key[-4:] if len(new_key) >= 4 else "",
                status="active",
                last_error="",
            )
        else:
            mr.update_local_source(
                str(source["slug"]),
                base_url=new_url,
                key=new_key,
                status="active",
                last_error="",
            )
        return "Verified & replaced local API key.", False
    except Exception as exc:
        return f"Key replacement failed: {exc}", True


def _edit_caps_modal(
    mode: str,
    source: dict,
    model: dict,
    cloud_client: Optional[acs.CloudActiveClient],
    catalog: Optional[dict] = None,
) -> tuple[str, bool]:
    cur_caps = list(model.get("caps") or [])
    primary_rows = [
        (_cap_name("chat", catalog), "chat"),
        *[(_cap_name(c, catalog), c) for c in mr.STANDALONE],
        ("Not used (hide from all lists)", "none"),
    ]
    cur_main = next((c for c in cur_caps if c in mr.STANDALONE), ("chat" if "chat" in cur_caps else "none"))
    sel_idx = next((i for i, r in enumerate(primary_rows) if r[1] == cur_main), 0)
    try:
        chosen = pui._select_dialog(
            primary_rows,
            title=f"Primary capability — {model['id']}",
            full_screen=True,
            selected_index=sel_idx,
        )
    except Exception:
        return "Cancelled.", False
    if chosen is None:
        return "Cancelled.", False
    main = chosen[1]

    if main == "none":
        next_caps: list[str] = []
    elif main != "chat":
        next_caps = [main]
    else:
        inputs = set(c for c in cur_caps if c in mr.CHAT_INPUTS)
        while True:
            in_rows = [
                (f"[{'x' if c in inputs else ' '}] {_cap_name(c, catalog)}", c)
                for c in mr.CHAT_INPUTS
            ]
            in_rows.append(("Save capabilities", "_save"))
            try:
                pick = pui._select_dialog(
                    in_rows,
                    title=f"Chat multimodal inputs — {model['id']}",
                    full_screen=True,
                    selected_index=len(in_rows) - 1,
                    hint="Enter toggle input or Save · Esc cancel",
                )
            except Exception:
                return "Cancelled.", False
            if pick is None:
                return "Cancelled.", False
            if pick[1] == "_save":
                break
            c = pick[1]
            if c in inputs:
                inputs.remove(c)
            else:
                inputs.add(c)
        next_caps = ["chat", *[c for c in mr.CHAT_INPUTS if c in inputs]]

    next_models = [
        ({**m, "caps": next_caps, "basis": "person"} if m["id"] == model["id"] else m)
        for m in (source.get("models") or [])
    ]
    try:
        if mode == "cloud":
            assert cloud_client is not None
            cloud_client.update_source(str(source["id"]), models=next_models)
        else:
            mr.update_local_source(str(source["slug"]), models=next_models)
        return f"Updated capabilities for '{model['id']}'.", False
    except Exception as exc:
        return f"Could not update capabilities: {exc}", True


def _edit_window_modal(
    mode: str,
    source: dict,
    model: dict,
    cloud_client: Optional[acs.CloudActiveClient],
) -> tuple[str, bool]:
    cur = int(model.get("context_window") or 0)
    raw = pui._ask(f"Context window in tokens for {model['id']} [{cur}] (0 = undeclared): ")
    if raw is None or not raw.strip():
        return "Unchanged.", False
    try:
        val = int(raw.strip().replace(",", "").replace("_", ""))
        if val < 0 or val > 10_000_000:
            raise ValueError()
    except ValueError:
        return "Context window must be an integer between 0 and 10,000,000.", True

    next_models = [
        ({**m, "context_window": val} if m["id"] == model["id"] else m)
        for m in (source.get("models") or [])
    ]
    try:
        if mode == "cloud":
            assert cloud_client is not None
            cloud_client.update_source(str(source["id"]), models=next_models)
        else:
            mr.update_local_source(str(source["slug"]), models=next_models)
        return f"Context window saved ({mr.format_context_window(val) or 'undeclared'}).", False
    except Exception as exc:
        return f"Could not save context window: {exc}", True


def _batch_models_modal(
    mode: str,
    source: dict,
    cloud_client: Optional[acs.CloudActiveClient],
) -> tuple[str, bool]:
    models = list(source.get("models") or [])
    if not models:
        return "This provider has no models yet.", False
    rows = [
        ("Enable all models", f"Turn ON all {len(models)} model(s)"),
        ("Disable all models", f"Turn OFF all {len(models)} model(s)"),
    ]
    try:
        chosen = pui._select_dialog(
            rows,
            title=f"Batch Models — {source.get('label')}",
            full_screen=True,
        )
    except Exception:
        return "Cancelled.", False
    if chosen is None:
        return "Cancelled.", False
    enable = chosen[0].startswith("Enable")
    next_models = [{**m, "enabled": enable} for m in models]
    try:
        if mode == "cloud":
            assert cloud_client is not None
            cloud_client.update_source(str(source["id"]), models=next_models)
        else:
            mr.update_local_source(str(source["slug"]), models=next_models)
        return f"{'Enabled' if enable else 'Disabled'} all {len(models)} model(s).", False
    except Exception as exc:
        return f"Batch update failed: {exc}", True


def _migrate_to_vault_modal(source: dict) -> tuple[str, bool]:
    slug = str(source.get("slug") or "")
    vault = _unlock_or_create_vault(f"Unlock /vault to encrypt '{source.get('label')}' key")
    if vault is None:
        return "Vault unlock cancelled.", False
    try:
        ok, msg = mr.migrate_local_key_to_vault(slug, vault)
        return msg, not ok
    except pv.VaultError as exc:
        return f"Vault migration failed: {exc}", True
    finally:
        vault.lock()


def _guide_modal() -> None:
    lines = [
        ("Master activation switch (Space / t)",
         "OFF (default): your keys stay hidden from /model and are never used. "
         "ON: enabled models appear in /model for explicit selection."),
        ("Explicit selection only",
         "Your keys run ONLY when you explicitly select local/<slug>/<model> "
         "(Local) or key/<slug>/<model> (Cloud) in /model — never altering "
         "default Laintas auto-routing or quotas."),
        ("Local mode + /vault",
         "Direct from this machine to the provider (offline/unmetered). Store "
         "API keys encrypted inside /vault (vault.bin, 6-digit PIN, syncable "
         "with vault.laintas.com), via $ENV_VAR, or local 0600 file."),
        ("Cloud mode (laintas.com/activate)",
         "Sealed with AES-256-GCM by the Laintas gateway and available across "
         "CLI, Helpwow, and web chat as key/<slug>/<model> ($0 billed)."),
    ]
    try:
        pui._select_dialog(
            lines,
            title="How Activation Works (/active)",
            full_screen=True,
            hint="↑↓ read · Enter / Esc close",
        )
    except Exception:
        pass


# ── Top-level Interactive Loop ──────────────────────────────────────────

def run_active_tui(
    *,
    initial_mode: str = "local",
    apply_model_cb: Optional[Callable[[str, str], None]] = None,
    cloud_client_factory: Optional[Callable[[], tuple[Optional[acs.CloudActiveClient], dict]]] = None,
) -> None:
    """Run the dual-mode `/active` TUI lifecycle."""
    mode = "cloud" if initial_mode == "cloud" else "local"
    feedback = ""
    feedback_err = False
    selected_source_id = ""
    selected_model_id = ""

    factory = cloud_client_factory or acs.make_client_from_cli_session
    cloud_client, cloud_profile = factory()
    cloud_data: Optional[dict] = None
    cloud_error = ""

    def _reload_cloud() -> None:
        nonlocal cloud_client, cloud_profile, cloud_data, cloud_error
        cloud_client, cloud_profile = factory()
        if not cloud_profile.get("signed_in") or cloud_client is None:
            cloud_data = None
            cloud_error = ""
            return
        try:
            cloud_data = cloud_client.get_overview()
            cloud_error = ""
        except acs.CloudActiveError as exc:
            cloud_data = None
            cloud_error = str(exc)

    if mode == "cloud":
        _reload_cloud()

    while True:
        local_data = mr.get_local_overview()
        tui = ActiveTUI(
            initial_mode=mode,
            local_data=local_data,
            cloud_profile=cloud_profile,
            cloud_data=cloud_data,
            cloud_error=cloud_error,
            feedback=feedback,
            feedback_err=feedback_err,
            selected_source_id=selected_source_id,
            selected_model_id=selected_model_id,
        )
        action, payload = tui.run_once()
        mode = tui.mode
        selected_source_id = tui.selected_source_id
        selected_model_id = tui.selected_model_id
        feedback = ""
        feedback_err = False

        if action == "quit":
            break

        if action == "switch_cloud":
            mode = "cloud"
            _reload_cloud()
            continue

        if action == "refresh":
            if mode == "cloud":
                _reload_cloud()
                feedback = cloud_error or "Refreshed Cloud Activation."
                feedback_err = bool(cloud_error)
            else:
                feedback = "Refreshed local providers."
            continue

        if action == "cloud_login":
            ok_login, login_msg = acs.trigger_cli_browser_login()
            feedback = login_msg
            feedback_err = not ok_login
            if ok_login:
                _reload_cloud()
            continue

        if action == "guide":
            _guide_modal()
            continue

        if action == "open_vault":
            vault = pv.PasswordVault()
            try:
                vault_tui.run_vault_tui(vault)
            finally:
                vault.lock()
            feedback = "Returned from /vault."
            continue

        if action == "toggle_master":
            want = bool(payload)
            try:
                if mode == "cloud":
                    assert cloud_client is not None
                    cloud_client.set_activated(want)
                    _reload_cloud()
                    feedback = (
                        "Cloud Activation ON — your key/<slug>/<model> models are now selectable in /model."
                        if want else
                        "Cloud Activation OFF — your cloud keys are hidden from /model."
                    )
                else:
                    mr.set_local_activated(want)
                    feedback = (
                        "Local Activation ON — your local/<slug>/<model> models are now selectable in /model."
                        if want else
                        "Local Activation OFF — your local keys are hidden from /model."
                    )
            except Exception as exc:
                feedback = f"Toggle failed: {exc}"
                feedback_err = True
            continue

        if action == "add_provider":
            feedback, feedback_err, new_id = _add_provider_modal(
                mode, str(payload or "deepseek"), cloud_client
            )
            if not feedback_err and new_id:
                selected_source_id = new_id
                selected_model_id = ""
                if mode == "cloud":
                    _reload_cloud()
            continue

        if action == "add_model" and isinstance(payload, dict):
            feedback, feedback_err, new_mid = _add_model_modal(mode, payload, cloud_client)
            if not feedback_err and new_mid:
                selected_source_id = str(payload.get("id") or payload.get("slug") or "")
                selected_model_id = new_mid
                if mode == "cloud":
                    _reload_cloud()
            continue

        if action == "check_source" and isinstance(payload, dict):
            try:
                if mode == "cloud":
                    assert cloud_client is not None
                    res = cloud_client.check_source(str(payload["id"]))
                    _reload_cloud()
                    if not res.get("ok"):
                        err = (res.get("source") or {}).get("last_error") or "Provider rejected this key."
                        feedback, feedback_err = str(err), True
                    else:
                        added = int(res.get("added") or 0)
                        feedback = (
                            f"Healthy; synced {added} new model(s)."
                            if added > 0 else "Healthy; model list is up to date."
                        )
                else:
                    slug = str(payload["slug"])
                    src_obj = mr.get_local_source(slug)
                    key_override = ""
                    if src_obj and src_obj.auth.startswith(mr.VAULT_AUTH_PREFIX):
                        key_override = mr.source_api_key(src_obj, interactive=True)
                    res = mr.check_and_sync_local_source(slug, key_override=key_override)
                    if not res.get("ok"):
                        feedback, feedback_err = f"Check failed: {res.get('error')}", True
                    else:
                        added = int(res.get("added") or 0)
                        feedback = (
                            f"Healthy; synced {added} new model(s)."
                            if added > 0 else "Healthy; model list is up to date."
                        )
            except Exception as exc:
                feedback, feedback_err = f"Check failed: {exc}", True
            continue

        if action == "toggle_source" and isinstance(payload, dict):
            next_status = "disabled" if payload.get("status") == "active" else "active"
            try:
                if mode == "cloud":
                    assert cloud_client is not None
                    cloud_client.update_source(str(payload["id"]), status=next_status)
                    _reload_cloud()
                else:
                    mr.update_local_source(str(payload["slug"]), status=next_status)
                feedback = f"{'Enabled' if next_status == 'active' else 'Disabled'} {payload.get('label')}."
            except Exception as exc:
                feedback, feedback_err = f"Update failed: {exc}", True
            continue

        if action == "edit_source" and isinstance(payload, dict):
            feedback, feedback_err = _edit_source_modal(mode, payload, cloud_client)
            if not feedback_err and mode == "cloud":
                _reload_cloud()
            continue

        if action == "batch_models" and isinstance(payload, dict):
            feedback, feedback_err = _batch_models_modal(mode, payload, cloud_client)
            if not feedback_err and mode == "cloud":
                _reload_cloud()
            continue

        if action == "move_to_vault" and isinstance(payload, dict):
            feedback, feedback_err = _migrate_to_vault_modal(payload)
            continue

        if action == "delete_source" and isinstance(payload, dict):
            lbl = str(payload.get("label") or payload.get("slug") or "this provider")
            if not pui._confirm(f"Delete provider '{lbl}' and discard its key?"):
                feedback = "Not deleted."
                continue
            try:
                if mode == "cloud":
                    assert cloud_client is not None
                    cloud_client.delete_source(str(payload["id"]))
                    _reload_cloud()
                else:
                    mr.remove_route(str(payload["slug"]))
                selected_source_id = ""
                selected_model_id = ""
                feedback = f"Removed provider '{lbl}'."
            except Exception as exc:
                feedback, feedback_err = f"Delete failed: {exc}", True
            continue

        if action == "toggle_model" and isinstance(payload, dict):
            src = payload["source"]
            mdl = payload["model"]
            want_on = (mdl.get("enabled") is False)
            next_models = [
                ({**m, "enabled": want_on} if m["id"] == mdl["id"] else m)
                for m in (src.get("models") or [])
            ]
            try:
                if mode == "cloud":
                    assert cloud_client is not None
                    cloud_client.update_source(str(src["id"]), models=next_models)
                    _reload_cloud()
                else:
                    mr.update_local_source(str(src["slug"]), models=next_models)
                feedback = f"{'Enabled' if want_on else 'Disabled'} {mdl['id']}."
            except Exception as exc:
                feedback, feedback_err = f"Update failed: {exc}", True
            continue

        if action == "edit_window" and isinstance(payload, dict):
            feedback, feedback_err = _edit_window_modal(
                mode, payload["source"], payload["model"], cloud_client
            )
            if not feedback_err and mode == "cloud":
                _reload_cloud()
            continue

        if action == "edit_caps" and isinstance(payload, dict):
            cat = (cloud_data or {}).get("catalog") if mode == "cloud" else None
            feedback, feedback_err = _edit_caps_modal(
                mode, payload["source"], payload["model"], cloud_client, catalog=cat
            )
            if not feedback_err and mode == "cloud":
                _reload_cloud()
            continue

        if action == "use_model" and isinstance(payload, dict):
            src = payload["source"]
            mdl = payload["model"]
            if "chat" not in (mdl.get("caps") or []):
                feedback, feedback_err = "Only models with Chat capability can be selected for terminal chat.", True
                continue
            if src.get("status") != "active" or mdl.get("enabled") is False:
                feedback, feedback_err = "Enable this provider and model first.", True
                continue
            if mode == "local":
                loc = mr.get_local_source(str(src.get("slug") or ""))
                if loc:
                    refusal = mr.policy_refusal_for_source(loc)
                    if refusal:
                        feedback, feedback_err = f"Blocked by policy: {refusal}", True
                        continue
            # Auto-enable activation master switch if user explicitly selects a model to use
            cur_on = bool((cloud_data or {}).get("activated")) if mode == "cloud" else mr.is_local_activated()
            if not cur_on:
                try:
                    if mode == "cloud":
                        assert cloud_client is not None
                        cloud_client.set_activated(True)
                        _reload_cloud()
                    else:
                        mr.set_local_activated(True)
                except Exception as exc:
                    feedback, feedback_err = f"Could not enable activation switch: {exc}", True
                    continue
            full_id = _model_prefix(mode, src) + str(mdl["id"])
            provider_tag = "local-keys" if mode == "local" else "my-keys"
            if apply_model_cb is not None:
                apply_model_cb(full_id, provider_tag)
                print(f"Active model set to: {full_id}")
                break
            feedback = f"Selected {full_id}."
            continue


def handle_command(
    parts: list,
    *,
    apply_model_cb: Optional[Callable[[str, str], None]] = None,
) -> bool:
    """Entry point for the `/active` slash command."""
    if parts:
        print(_USAGE)
        return False
    if not pui._local_tty():
        print(
            "/active requires the local interactive terminal (/dev/tty). "
            "Remote or mirrored entry is disabled by design."
        )
        return False
    try:
        run_active_tui(apply_model_cb=apply_model_cb)
    except (OSError, pv.VaultError):
        print("Activation UI unavailable; secure terminal or storage failed.")
        return False
    return True
