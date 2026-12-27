"""vault_tui: Vault-style full-screen TUI for Laintas CLI (/vault, /password).

Mirrors the Laintas Vault web application (`vault.laintas.com`):
  1. Opens directly on a centered 6-digit PIN Gate (setup x2 when new, unlock
     on 6th digit when locked, with `Tab` toggle to legacy passphrase mode).
  2. Unlocks into a 3-tab full-screen TUI on direct `/dev/tty` (zero stdout or
     repl_mirror leakage):
       [1] Credentials      — All / Starred / Logins / Keys / Notes / Trash,
                              live search, inline masked/revealed secret card,
                              copy (30s auto-clear), star, add, edit, trash.
       [2] Requests         — Cloud Vault MCP status & grants (refresh/revoke).
       [3] Sync & Security  — 3-way cloud sync with `laintas-vault`, auto-lock
                              timeout, 6-digit PIN change/migration, password
                              generator, CSV import, Laintas Vault JSON backup
                              export/import, local `.bin` backup, and lock now.
"""

from __future__ import annotations

import os
import time
from typing import Any, Optional

from prompt_toolkit.application import Application
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import HSplit, Layout, VSplit, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.layout.dimension import Dimension
from prompt_toolkit.mouse_events import MouseEvent, MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth

import password_vault as pv
import password_vault_ui as pui
import terminal_theme
import vault_cloud_sync as vcs

_FILTERS = (
    ("all", "All"),
    ("star", "★ Starred"),
    ("login", "Logins"),
    ("secret", "Keys"),
    ("note", "Notes"),
    ("trash", "Trash"),
)

_IDLE_CYCLE = (
    (300, "5 min"),
    (900, "15 min"),
    (1800, "30 min"),
    (0, "Lock on close"),
)


def _trunc(text: str, width: int) -> str:
    """Truncate text cleanly to display *width* cells (CJK-aware)."""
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
    """Build a prompt_toolkit fragment mouse handler for left-click release."""
    def _handler(mouse_event: MouseEvent):
        if mouse_event.event_type == MouseEventType.MOUSE_UP:
            callback()
            return None
        return NotImplemented
    return _handler


def _on_row_mouse(on_click=None, on_scroll=None):
    """Build a prompt_toolkit fragment mouse handler for click + scroll wheel."""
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


def _brand_line() -> list[tuple]:
    """Single-line Laintas Vault emblem matching vault.laintas.com (.lv-emblem)."""
    return [
        ("class:header.emblem", " L "),
        ("", "  "),
        ("class:card.title", "L A I N T A S   V A U L T"),
    ]


def _theme_style() -> Style:
    """Build a prompt_toolkit Style aligned with active terminal_theme."""
    mode = terminal_theme.active()
    if mode == "mono":
        return Style.from_dict({
            "header": "reverse bold",
            "header.emblem": "bold underline",
            "header.brand": "reverse bold",
            "header.tab": "reverse",
            "header.tab.active": "bold underline",
            "header.meta": "reverse",
            "gate.tab": "",
            "gate.tab.active": "bold underline",
            "mode.cloud": "reverse bold",
            "mode.local": "",
            "subbar": "",
            "pill": "",
            "pill.active": "reverse bold",
            "search": "underline",
            "pane.title": "bold underline",
            "row": "",
            "row.selected": "reverse bold",
            "row.muted": "",
            "badge": "bold",
            "star": "bold",
            "detail.heading": "bold underline",
            "detail.label": "bold",
            "detail.secret": "reverse",
            "pin.box": "",
            "pin.box.active": "bold reverse",
            "pin.box.err": "bold underline",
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
    bg_secret = p.get("tool_bg") or ("#f1f5f9" if is_light else "#0d1117")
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
        "header.meta": f"bg:{bg_header} {ok}",
        "gate.tab": f"{muted}",
        "gate.tab.active": f"bold underline {accent}",
        "mode.cloud": f"bg:{ok} #ffffff bold",
        "mode.local": f"bg:{bg_pill} {muted}",
        "subbar": f"{muted}",
        "pill": f"bg:{bg_pill} {muted}",
        "pill.active": f"bg:{accent} #ffffff bold",
        "search": f"bold {accent}",
        "pane.title": f"bold {muted}",
        "row": f"{fg}",
        "row.selected": f"bg:{bg_sel} bold {fg}",
        "row.muted": f"{muted}",
        "badge": f"{accent}",
        "star": f"bold {warn}",
        "detail.heading": f"bold {accent}",
        "detail.label": f"{muted}",
        "detail.secret": f"bg:{bg_secret} bold {fg}",
        "pin.box": f"{border}",
        "pin.box.active": f"bold {accent}",
        "pin.box.err": f"bold {err}",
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


def _monogram(entry: dict) -> str:
    origins = entry.get("origins") or []
    src = ""
    if origins:
        src = str(origins[0]).replace("https://", "").replace("http://", "").lstrip("www.")
    if not src:
        src = str(entry.get("description") or "?")
    return (src[:1] or "?").upper()


def _policy_badge(policy: str) -> str:
    if policy == "auto":
        return "L1 Auto"
    if policy == "manual":
        return "L3 Manual"
    return "L2 Ask"


def _idle_label(seconds: int) -> str:
    if seconds <= 0:
        return "Lock on close"
    mins = max(1, seconds // 60)
    return f"{mins} min"


# ── 6-Cell PIN Gate TUI (mirrors laintas-vault/src/PinInput.jsx) ───────

def run_pin_gate(
    *,
    mode: str = "unlock",
    heading: str = "",
    subtitle: str = "",
    allow_passphrase_toggle: bool = False,
    legacy_hint: bool = False,
    verify_fn=None,
    input=None,
    output=None,
) -> Optional[str]:
    """Full-screen centered 6-digit PIN gate on direct /dev/tty.

    Modes:
      - ``unlock``: 6-digit PIN auto-submits on 6th digit; if *verify_fn* is
        provided, verifies inline and resets cells on failure without leaving
        the screen. Optional ``Tab`` switches to legacy passphrase input.
      - ``setup``: 2-step 6-digit PIN creation (Enter PIN -> Confirm PIN).
      - ``single``: One-shot 6-digit PIN prompt (e.g. Cloud Sync / Backup PIN).

    Returns the entered PIN/passphrase string, or ``None`` if cancelled.
    """
    state: dict[str, Any] = {
        "digits": "",
        "first_pin": "",
        "step": "first",          # first | confirm
        "passphrase_mode": False,
        "passphrase": "",
        "error": "",
    }

    app_ref: dict[str, Optional[Application]] = {"app": None}

    def _invalidate() -> None:
        a = app_ref["app"]
        if a is not None:
            a.invalidate()

    def _exit_app(value: Optional[str]) -> None:
        a = app_ref["app"]
        if a is not None and a.is_running:
            a.exit(result=value)

    def _try_submit(value: str) -> None:
        if mode == "setup":
            if state["step"] == "first":
                state["first_pin"] = value
                state["digits"] = ""
                state["step"] = "confirm"
                state["error"] = ""
                _invalidate()
                return
            if value != state["first_pin"]:
                state["digits"] = ""
                state["error"] = "PINs do not match — enter confirmation again (Esc cancels)"
                _invalidate()
                return
            _exit_app(value)
            return

        if verify_fn is not None:
            try:
                ok = bool(verify_fn(value))
            except Exception as exc:
                ok = False
                state["error"] = str(exc)[:80] or "Unlock failed"
            if not ok:
                state["digits"] = ""
                state["passphrase"] = ""
                if not state["error"]:
                    state["error"] = (
                        "Wrong password — try again"
                        if state["passphrase_mode"]
                        else "Wrong 6-digit PIN — try again"
                    )
                _invalidate()
                return
        _exit_app(value)

    def _do_cancel() -> None:
        if mode == "setup" and state["step"] == "confirm":
            state["step"] = "first"
            state["first_pin"] = ""
            state["digits"] = ""
            state["error"] = ""
            _invalidate()
            return
        _exit_app(None)

    def _do_toggle_passphrase() -> None:
        if not allow_passphrase_toggle:
            return
        state["passphrase_mode"] = not state["passphrase_mode"]
        state["digits"] = ""
        state["passphrase"] = ""
        state["error"] = ""
        _invalidate()

    def _do_backspace() -> None:
        state["error"] = ""
        if state["passphrase_mode"]:
            state["passphrase"] = state["passphrase"][:-1]
        else:
            state["digits"] = state["digits"][:-1]
        _invalidate()

    def _do_enter() -> None:
        if state["passphrase_mode"]:
            if not state["passphrase"]:
                state["error"] = "Password cannot be empty"
                _invalidate()
                return
            _try_submit(state["passphrase"])
        elif len(state["digits"]) == pv.PIN_LENGTH:
            _try_submit(state["digits"])

    def _do_push_digit(d: str) -> None:
        if state["passphrase_mode"]:
            return
        state["error"] = ""
        state["digits"] = (state["digits"] + d)[:pv.PIN_LENGTH]
        _invalidate()
        if len(state["digits"]) == pv.PIN_LENGTH:
            _try_submit(state["digits"])

    def _default_heading() -> str:
        if heading:
            if mode == "setup" and state["step"] == "confirm":
                return "Confirm 6-digit PIN"
            return heading
        if mode == "setup":
            return "Set 6-digit unlock PIN" if state["step"] == "first" else "Confirm 6-digit PIN"
        if state["passphrase_mode"]:
            return "Unlock with old vault password"
        return "Unlock Laintas Vault"

    def _default_subtitle() -> str:
        if subtitle:
            if mode == "setup" and state["step"] == "confirm":
                return "Enter the same 6 digits again to confirm."
            return subtitle
        if mode == "setup":
            if state["step"] == "first":
                return "Choose a 6-digit numeric PIN for this local encrypted vault."
            return "Re-enter your 6-digit PIN to confirm."
        if state["passphrase_mode"]:
            return "Enter the password from your older /password vault, then press Enter."
        if legacy_hint:
            return "Older password vault detected — press Tab (or click below) to enter password."
        return "Enter or click your 6-digit PIN to unlock local encrypted credentials."

    def _render() -> list[tuple]:
        cur_app = app_ref["app"]
        try:
            sz = cur_app.output.get_size() if cur_app else None
            cols, rows = (sz.columns, sz.rows) if sz else (80, 24)
        except Exception:
            cols, rows = 80, 24

        lines: list[list[tuple]] = []
        lines.append(_brand_line())
        lines.append([])
        lines.append([("class:card.title", _default_heading())])
        lines.append([("class:card.sub", _default_subtitle())])
        lines.append([])

        if state["passphrase_mode"]:
            masked = "●" * min(len(state["passphrase"]), 28)
            box_w = max(28, min(44, cols - 12))
            inner = (masked + "▏")[:box_w - 2]
            inner_pad = inner + " " * max(0, (box_w - 2) - get_cwidth(inner))
            cls = "class:pin.box.err" if state["error"] else "class:pin.box.active"
            lines.append([(cls, "╭" + "─" * (box_w - 2) + "╮")])
            lines.append([(cls, "│"), ("class:card.title", inner_pad), (cls, "│")])
            lines.append([(cls, "╰" + "─" * (box_w - 2) + "╯")])
        else:
            digits = state["digits"]
            active_idx = min(len(digits), pv.PIN_LENGTH - 1)
            top_row: list[tuple] = []
            mid_row: list[tuple] = []
            bot_row: list[tuple] = []
            for idx in range(pv.PIN_LENGTH):
                if idx > 0:
                    top_row.append(("", " "))
                    mid_row.append(("", " "))
                    bot_row.append(("", " "))
                if state["error"]:
                    cls = "class:pin.box.err"
                elif idx == active_idx:
                    cls = "class:pin.box.active"
                else:
                    cls = "class:pin.box"
                glyph = "●" if idx < len(digits) else ("▏" if idx == active_idx else " ")
                top_row.append((cls, "╭───╮"))
                mid_row.append((cls, f"│ {glyph} │"))
                bot_row.append((cls, "╰───╯"))
            lines.append(top_row)
            lines.append(mid_row)
            lines.append(bot_row)

        lines.append([])
        if state["error"]:
            lines.append([("class:toast.err", f"✕  {state['error']}")])
        elif mode == "setup":
            step_str = "Step 1 of 2" if state["step"] == "first" else "Step 2 of 2"
            lines.append([("class:card.sub", f"{step_str} · Auto-advances on 6th digit")])
        else:
            lines.append([("class:card.sub", "Local /dev/tty only · Zero stdout/history leakage")])

        lines.append([])
        bs_click = _on_click(_do_backspace)
        cancel_click = _on_click(_do_cancel)
        hints: list[tuple] = [
            ("class:hint.key", "0-9"),
            ("class:card.sub", " enter  ·  "),
            ("class:hint.key", "Backspace", bs_click),
            ("class:card.sub", " delete  ·  ", bs_click),
        ]
        if allow_passphrase_toggle:
            tog_click = _on_click(_do_toggle_passphrase)
            toggle_lbl = "6-digit PIN" if state["passphrase_mode"] else "old password"
            hints.extend([
                ("class:hint.key", "Tab", tog_click),
                ("class:card.sub", f" {toggle_lbl}  ·  ", tog_click),
            ])
        if state["passphrase_mode"]:
            ent_click = _on_click(_do_enter)
            hints.extend([
                ("class:hint.key", "Enter", ent_click),
                ("class:card.sub", " unlock  ·  ", ent_click),
            ])
        hints.extend([
            ("class:hint.key", "Esc", cancel_click),
            ("class:card.sub", " cancel", cancel_click),
        ])
        lines.append(hints)

        # Center vertically and horizontally
        top_pad = max(1, (rows - len(lines)) // 2)
        out: list[tuple] = [("", "\n" * top_pad)]
        for row_frags in lines:
            row_w = sum(get_cwidth(f[1]) for f in row_frags)
            left_pad = max(0, (cols - row_w) // 2)
            if left_pad:
                out.append(("", " " * left_pad))
            out.extend(row_frags)
            out.append(("", "\n"))
        return out

    kb = KeyBindings()

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(event):
        _do_cancel()

    @kb.add("tab")
    def _toggle_passphrase(event):
        _do_toggle_passphrase()

    @kb.add("backspace")
    @kb.add("c-h")
    def _backspace(event):
        _do_backspace()

    @kb.add("enter")
    @kb.add("c-m")
    def _enter(event):
        _do_enter()

    @kb.add("<any>")
    def _char(event):
        data = event.data or ""
        if not data or any(ord(c) < 32 or ord(c) == 127 for c in data):
            return
        state["error"] = ""
        if state["passphrase_mode"]:
            state["passphrase"] += data
            _invalidate()
            return
        folded = pv.normalize_digits(data)
        digits = "".join(c for c in folded if c.isdigit())
        if not digits:
            if allow_passphrase_toggle:
                # Typing a non-digit character smoothly switches to old password mode.
                state["passphrase_mode"] = True
                state["passphrase"] = state["digits"] + data
                state["digits"] = ""
                _invalidate()
            return
        state["digits"] = (state["digits"] + digits)[:pv.PIN_LENGTH]
        _invalidate()
        if len(state["digits"]) == pv.PIN_LENGTH:
            _try_submit(state["digits"])

    def _run_with(inp, out):
        application = Application(
            layout=Layout(Window(content=FormattedTextControl(_render))),
            key_bindings=kb,
            style=_theme_style(),
            full_screen=True,
            mouse_support=True,
            input=inp,
            output=out,
        )
        app_ref["app"] = application
        return application.run()

    if input is not None and output is not None:
        return _run_with(input, output)
    with pui._private_terminal() as (reader, out):
        return _run_with(reader, out)


# ── Unified Local / Cloud Vault Gate (aligned with Helpwo & laintas-vault) ──

def run_vault_gate(
    *,
    local_exists: bool,
    local_is_legacy: bool = False,
    local_verify_fn=None,
    cloud_profile: Optional[dict] = None,
    cloud_probe_fn=None,
    cloud_verify_fn=None,
    initial_mode: str = "local",
    banner: str = "",
    banner_error: bool = False,
    input=None,
    output=None,
) -> tuple[str, Optional[str]]:
    """Dual-mode entry gate: Local Vault (offline) <-> Cloud Vault (vault.laintas.com).

    Pressing ``Tab`` or clicking the mode tabs switches between:
      - ``local``: Pure local encrypted vault (6-digit PIN setup/unlock, or
        direct old-password box when an older /password vault is detected).
      - ``cloud``: Cloud Laintas Vault linkage — signs in via Laintas if
        logged out, or unlocks/creates the user's cloud vault with a 6-digit PIN.

    Returns ``(result_kind, secret_value)`` where ``result_kind`` is one of:
      - ``"local_create"``: new 6-digit PIN confirmed for local vault
      - ``"local_unlock"``: local vault verified/unlocked
      - ``"cloud_login"``: user requested Laintas browser sign-in
      - ``"cloud_unlock"``: existing cloud vault PIN verified
      - ``"cloud_create"``: new 6-digit PIN confirmed for first cloud vault
      - ``"cancel"``: user exited the gate
    """
    prof = cloud_profile if isinstance(cloud_profile, dict) else vcs.resolve_cli_cloud_profile()
    state: dict[str, Any] = {
        "mode": "cloud" if initial_mode == "cloud" else "local",
        "digits": "",
        "first_pin": "",
        "step": "first",              # first | confirm
        "passphrase": "",
        "error": banner if banner_error else "",
        "notice": banner if (banner and not banner_error) else "",
        "cloud_probe": None,          # None | {ok, exists, item_count, error, code}
    }
    app_ref: dict[str, Optional[Application]] = {"app": None}

    def _invalidate() -> None:
        a = app_ref["app"]
        if a is not None:
            a.invalidate()

    def _exit_gate(kind: str, val: Optional[str] = None) -> None:
        a = app_ref["app"]
        if a is not None and a.is_running:
            a.exit(result=(kind, val))

    def _probe_cloud(force: bool = False) -> Optional[dict]:
        if not prof.get("signed_in"):
            return None
        if state["cloud_probe"] is None or force:
            if cloud_probe_fn is not None:
                state["cloud_probe"] = cloud_probe_fn()
            else:
                state["cloud_probe"] = vcs.probe_cloud_vault(
                    prof["user_id"], prof["token"], prof["api_url"]
                )
        return state["cloud_probe"]

    if state["mode"] == "cloud" and prof.get("signed_in"):
        _probe_cloud(force=False)

    def _active_input_kind() -> str:
        """Return one of: local_setup | local_pin | local_legacy | cloud_signin | cloud_error | cloud_setup | cloud_pin."""
        if state["mode"] == "local":
            if not local_exists:
                return "local_setup"
            if local_is_legacy:
                return "local_legacy"
            return "local_pin"
        if not prof.get("signed_in"):
            return "cloud_signin"
        probe = _probe_cloud(force=False)
        if not probe or not probe.get("ok"):
            return "cloud_error"
        return "cloud_pin" if probe.get("exists") else "cloud_setup"

    def _switch_mode(target: str) -> None:
        if target not in ("local", "cloud") or state["mode"] == target:
            return
        state["mode"] = target
        state["digits"] = ""
        state["first_pin"] = ""
        state["step"] = "first"
        state["passphrase"] = ""
        state["error"] = ""
        if target == "cloud" and prof.get("signed_in"):
            _probe_cloud(force=False)
        _invalidate()

    def _toggle_mode() -> None:
        _switch_mode("cloud" if state["mode"] == "local" else "local")

    def _retry_cloud_probe() -> None:
        state["error"] = ""
        _probe_cloud(force=True)
        _invalidate()

    def _try_submit(value: str) -> None:
        kind = _active_input_kind()
        if kind in ("local_setup", "cloud_setup"):
            if state["step"] == "first":
                state["first_pin"] = value
                state["digits"] = ""
                state["step"] = "confirm"
                state["error"] = ""
                _invalidate()
                return
            if value != state["first_pin"]:
                state["digits"] = ""
                state["error"] = "PINs do not match — enter confirmation again (Esc goes back)"
                _invalidate()
                return
            _exit_gate("local_create" if kind == "local_setup" else "cloud_create", value)
            return

        if kind in ("local_pin", "local_legacy"):
            if local_verify_fn is not None:
                try:
                    ok = bool(local_verify_fn(value))
                except Exception as exc:
                    ok = False
                    state["error"] = str(exc)[:80] or "Unlock failed"
                if not ok:
                    state["digits"] = ""
                    state["passphrase"] = ""
                    if not state["error"]:
                        state["error"] = (
                            "Wrong password — try again"
                            if kind == "local_legacy"
                            else "Wrong 6-digit PIN — try again"
                        )
                    _invalidate()
                    return
            _exit_gate("local_unlock", value)
            return

        if kind == "cloud_pin":
            if cloud_verify_fn is not None:
                ok, err_msg = cloud_verify_fn(value)
            else:
                ok, err_msg = vcs.verify_cloud_pin(
                    prof["user_id"], prof["token"], value, prof["api_url"]
                )
            if not ok:
                state["digits"] = ""
                state["error"] = err_msg or "Incorrect Cloud Vault 6-digit PIN — try again"
                _invalidate()
                return
            _exit_gate("cloud_unlock", value)

    def _do_cancel() -> None:
        kind = _active_input_kind()
        if kind in ("local_setup", "cloud_setup") and state["step"] == "confirm":
            state["step"] = "first"
            state["first_pin"] = ""
            state["digits"] = ""
            state["error"] = ""
            _invalidate()
            return
        _exit_gate("cancel", None)

    def _do_backspace() -> None:
        kind = _active_input_kind()
        state["error"] = ""
        if kind == "local_legacy":
            state["passphrase"] = state["passphrase"][:-1]
        elif kind in ("local_setup", "local_pin", "cloud_setup", "cloud_pin"):
            state["digits"] = state["digits"][:-1]
        _invalidate()

    def _do_enter() -> None:
        kind = _active_input_kind()
        if kind == "cloud_signin":
            if prof.get("official_backend"):
                _exit_gate("cloud_login", None)
            else:
                state["error"] = "Cloud Vault requires the official Laintas backend (laintas.com)."
                _invalidate()
            return
        if kind == "cloud_error":
            _retry_cloud_probe()
            return
        if kind == "local_legacy":
            if not state["passphrase"]:
                state["error"] = "Password cannot be empty"
                _invalidate()
                return
            _try_submit(state["passphrase"])
            return
        if len(state["digits"]) == pv.PIN_LENGTH:
            _try_submit(state["digits"])

    def _do_push_digit(d: str) -> None:
        kind = _active_input_kind()
        if kind not in ("local_setup", "local_pin", "cloud_setup", "cloud_pin"):
            return
        state["error"] = ""
        state["digits"] = (state["digits"] + d)[:pv.PIN_LENGTH]
        _invalidate()
        if len(state["digits"]) == pv.PIN_LENGTH:
            _try_submit(state["digits"])

    def _render() -> list[tuple]:
        cur_app = app_ref["app"]
        try:
            sz = cur_app.output.get_size() if cur_app else None
            cols, rows = (sz.columns, sz.rows) if sz else (80, 24)
        except Exception:
            cols, rows = 80, 24

        kind = _active_input_kind()
        lines: list[list[tuple]] = []
        lines.append(_brand_line())
        lines.append([])

        # Clean minimalist Local <-> Cloud mode switcher (clickable + Tab)
        is_local = (state["mode"] == "local")
        cloud_dot = "●" if prof.get("signed_in") else "○"
        mode_row: list[tuple] = [
            (
                "class:gate.tab.active" if is_local else "class:gate.tab",
                "● Local Vault" if is_local else "○ Local Vault",
                _on_click(lambda: _switch_mode("local")),
            ),
            ("class:border", "    │    "),
            (
                "class:gate.tab.active" if not is_local else "class:gate.tab",
                f"{cloud_dot} Cloud Vault",
                _on_click(lambda: _switch_mode("cloud")),
            ),
        ]
        lines.append(mode_row)
        lines.append([])

        if kind == "local_setup":
            heading_txt = "Create Local Laintas Vault" if state["step"] == "first" else "Confirm 6-digit PIN"
            sub_txt = (
                "Offline encrypted vault on this device — choose a 6-digit PIN."
                if state["step"] == "first"
                else "Enter the same 6 digits again to confirm."
            )
        elif kind == "local_pin":
            heading_txt = "Unlock Local Laintas Vault"
            sub_txt = "Enter your 6-digit PIN to unlock local credentials."
        elif kind == "local_legacy":
            heading_txt = "Unlock with old vault password"
            sub_txt = "Older /password vault detected — enter your password, then press Enter."
        elif kind == "cloud_signin":
            heading_txt = "Sign in to Cloud Laintas Vault"
            sub_txt = (
                "Connect your Laintas account to unlock and sync with vault.laintas.com."
                if prof.get("official_backend")
                else "Cloud Vault is only available on the official Laintas backend (laintas.com)."
            )
        elif kind == "cloud_error":
            heading_txt = "Cloud Vault unavailable"
            probe_err = (state["cloud_probe"] or {}).get("error") or "Could not reach vault.laintas.com."
            sub_txt = _trunc(probe_err, max(36, cols - 10))
        elif kind == "cloud_setup":
            acct = prof.get("display_name") or "Laintas account"
            heading_txt = "Create Cloud Laintas Vault" if state["step"] == "first" else "Confirm 6-digit PIN"
            sub_txt = (
                f"{acct} · No cloud vault yet — choose a 6-digit PIN."
                if state["step"] == "first"
                else "Enter the same 6 digits again to create your cloud vault."
            )
        else:  # cloud_pin
            acct = prof.get("display_name") or "Laintas account"
            cnt = int((state["cloud_probe"] or {}).get("item_count") or 0)
            heading_txt = "Unlock Cloud Laintas Vault"
            sub_txt = f"{acct} · vault.laintas.com ({cnt} item(s)) — enter 6-digit PIN."

        lines.append([("class:card.title", heading_txt)])
        lines.append([("class:card.sub", sub_txt)])
        lines.append([])

        if kind == "cloud_signin":
            if prof.get("official_backend"):
                lines.append([
                    ("class:btn.primary", "  Sign in with Laintas (Enter)  ", _on_click(_do_enter)),
                ])
            else:
                lines.append([
                    ("class:btn", "  Switch to Local Vault (Tab)  ", _on_click(lambda: _switch_mode("local"))),
                ])
        elif kind == "cloud_error":
            lines.append([
                ("class:btn.primary", "  Retry (r)  ", _on_click(_retry_cloud_probe)),
                ("", "   "),
                ("class:btn", "  Local Vault (Tab)  ", _on_click(lambda: _switch_mode("local"))),
            ])
        elif kind == "local_legacy":
            masked = "●" * min(len(state["passphrase"]), 28)
            box_w = max(28, min(44, cols - 12))
            inner = (masked + "▏")[:box_w - 2]
            inner_pad = inner + " " * max(0, (box_w - 2) - get_cwidth(inner))
            cls = "class:pin.box.err" if state["error"] else "class:pin.box.active"
            lines.append([(cls, "╭" + "─" * (box_w - 2) + "╮")])
            lines.append([(cls, "│"), ("class:card.title", inner_pad), (cls, "│")])
            lines.append([(cls, "╰" + "─" * (box_w - 2) + "╯")])
        else:
            digits = state["digits"]
            active_idx = min(len(digits), pv.PIN_LENGTH - 1)
            top_row: list[tuple] = []
            mid_row: list[tuple] = []
            bot_row: list[tuple] = []
            for idx in range(pv.PIN_LENGTH):
                if idx > 0:
                    top_row.append(("", " "))
                    mid_row.append(("", " "))
                    bot_row.append(("", " "))
                if state["error"]:
                    cls = "class:pin.box.err"
                elif idx == active_idx:
                    cls = "class:pin.box.active"
                else:
                    cls = "class:pin.box"
                glyph = "●" if idx < len(digits) else ("▏" if idx == active_idx else " ")
                top_row.append((cls, "╭───╮"))
                mid_row.append((cls, f"│ {glyph} │"))
                bot_row.append((cls, "╰───╯"))
            lines.append(top_row)
            lines.append(mid_row)
            lines.append(bot_row)

        lines.append([])
        if state["error"]:
            lines.append([("class:toast.err", f"✕  {state['error']}")])
        elif state["notice"]:
            lines.append([("class:toast.ok", f"✓  {state['notice']}")])
        elif kind in ("local_setup", "cloud_setup"):
            step_str = "Step 1 of 2" if state["step"] == "first" else "Step 2 of 2"
            lines.append([("class:card.sub", f"{step_str} · Auto-advances on 6th digit")])
        else:
            lines.append([("class:card.sub", "Local /dev/tty only · Zero plaintext sent to AI or servers")])

        lines.append([])
        tog_click = _on_click(_toggle_mode)
        bs_click = _on_click(_do_backspace)
        ent_click = _on_click(_do_enter)
        cancel_click = _on_click(_do_cancel)
        target_lbl = "Cloud Vault" if is_local else "Local Vault"
        hints: list[tuple] = [
            ("class:hint.key", "Tab", tog_click),
            ("class:card.sub", f" {target_lbl}  ·  ", tog_click),
        ]
        if kind == "local_legacy":
            hints.extend([
                ("class:hint.key", "Enter", ent_click),
                ("class:card.sub", " unlock  ·  ", ent_click),
            ])
        elif kind in ("local_setup", "local_pin", "cloud_setup", "cloud_pin"):
            hints.extend([
                ("class:hint.key", "0-9"),
                ("class:card.sub", " enter  ·  "),
                ("class:hint.key", "Backspace", bs_click),
                ("class:card.sub", " delete  ·  ", bs_click),
            ])
        hints.extend([
            ("class:hint.key", "Esc", cancel_click),
            ("class:card.sub", " cancel", cancel_click),
        ])
        lines.append(hints)

        top_pad = max(1, (rows - len(lines)) // 2)
        out: list[tuple] = [("", "\n" * top_pad)]
        for row_frags in lines:
            row_w = sum(get_cwidth(f[1]) for f in row_frags)
            left_pad = max(0, (cols - row_w) // 2)
            if left_pad:
                out.append(("", " " * left_pad))
            out.extend(row_frags)
            out.append(("", "\n"))
        return out

    kb = KeyBindings()

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _cancel(event):
        _do_cancel()

    @kb.add("tab")
    def _tab(event):
        _toggle_mode()

    @kb.add("backspace")
    @kb.add("c-h")
    def _bs(event):
        _do_backspace()

    @kb.add("enter")
    @kb.add("c-m")
    def _enter(event):
        _do_enter()

    @kb.add("r")
    def _retry_or_char(event):
        kind = _active_input_kind()
        if kind == "cloud_error":
            _retry_cloud_probe()
            return
        if kind == "local_legacy":
            state["error"] = ""
            state["passphrase"] += "r"
            _invalidate()

    @kb.add("<any>")
    def _char(event):
        data = event.data or ""
        if not data or any(ord(c) < 32 or ord(c) == 127 for c in data):
            return
        kind = _active_input_kind()
        state["error"] = ""
        if kind == "local_legacy":
            state["passphrase"] += data
            _invalidate()
            return
        if kind not in ("local_setup", "local_pin", "cloud_setup", "cloud_pin"):
            return
        folded = pv.normalize_digits(data)
        digits = "".join(c for c in folded if c.isdigit())
        if not digits:
            return
        state["digits"] = (state["digits"] + digits)[:pv.PIN_LENGTH]
        _invalidate()
        if len(state["digits"]) == pv.PIN_LENGTH:
            _try_submit(state["digits"])

    def _run_with(inp, out):
        application = Application(
            layout=Layout(Window(content=FormattedTextControl(_render))),
            key_bindings=kb,
            style=_theme_style(),
            full_screen=True,
            mouse_support=True,
            input=inp,
            output=out,
        )
        app_ref["app"] = application
        return application.run()

    if input is not None and output is not None:
        return _run_with(input, output)
    with pui._private_terminal() as (reader, out):
        return _run_with(reader, out)


# ── Main 3-Tab Vault TUI (mirrors laintas-vault/src/Vault.jsx) ─────────

class VaultTUI:
    """Interactive 3-tab Vault TUI running inside a private /dev/tty screen."""

    def __init__(
        self,
        vault: pv.PasswordVault,
        *,
        feedback: str = "",
        initial_tab: str = "credentials",
        initial_filter: str = "all",
        cloud_mode: bool = False,
        cloud_account: str = "",
        on_auto_sync=None,
    ):
        self.vault = vault
        self.tab = initial_tab          # credentials | requests | settings
        self.cloud_mode = bool(cloud_mode)
        self.cloud_account = str(cloud_account or "")
        self.on_auto_sync = on_auto_sync
        self.filter_idx = next(
            (i for i, (k, _) in enumerate(_FILTERS) if k == initial_filter), 0
        )
        self.search_mode = False
        self.search_query = ""
        self.entries: list[dict] = []
        self.selected_idx = 0
        self.selected_id: Optional[str] = None
        self.revealed_id: Optional[str] = None
        self.revealed_secret: Optional[dict] = None
        self.settings_idx = 0
        self.requests_idx = 0
        self.mcp_overview: Optional[dict] = None
        self.toast = feedback
        self.toast_err = False
        self._toast_until = time.monotonic() + 6.0 if feedback else 0.0
        self.app: Optional[Application] = None

    def _set_toast(self, message: str, *, error: bool = False) -> None:
        self.toast = message
        self.toast_err = error
        self._toast_until = time.monotonic() + 6.0

    def _clear_reveal(self) -> None:
        if isinstance(self.revealed_secret, dict):
            self.revealed_secret.clear()
        self.revealed_secret = None
        self.revealed_id = None

    def _reload_entries(self) -> None:
        try:
            all_rows = self.vault.list_entries(include_trashed=True)
        except pv.VaultError:
            all_rows = []
        fkey = _FILTERS[self.filter_idx][0]
        q = self.search_query.strip().lower()
        filtered = []
        for e in all_rows:
            is_trashed = bool(e.get("trashed"))
            if fkey == "trash":
                if not is_trashed:
                    continue
            else:
                if is_trashed:
                    continue
                if fkey == "star" and not e.get("star"):
                    continue
                elif fkey in ("login", "secret", "note") and e.get("kind") != fkey:
                    continue
            if q:
                hay = " ".join([
                    str(e.get("description") or ""),
                    " ".join(e.get("origins") or []),
                    str(e.get("tags") or ""),
                    str(e.get("kind") or ""),
                    str(e.get("id") or ""),
                ]).lower()
                if q not in hay:
                    continue
            filtered.append(e)
        # Starred first, then newest updated
        filtered.sort(
            key=lambda x: (1 if x.get("star") else 0, str(x.get("updated") or "")),
            reverse=True,
        )
        self.entries = filtered
        if not self.entries:
            self.selected_idx = 0
            self.selected_id = None
            self._clear_reveal()
            return
        if self.selected_id:
            for idx, e in enumerate(self.entries):
                if e["id"] == self.selected_id:
                    self.selected_idx = idx
                    break
            else:
                self.selected_idx = min(self.selected_idx, len(self.entries) - 1)
                self.selected_id = self.entries[self.selected_idx]["id"]
                self._clear_reveal()
        else:
            self.selected_idx = min(self.selected_idx, len(self.entries) - 1)
            self.selected_id = self.entries[self.selected_idx]["id"]

    def _current_entry(self) -> Optional[dict]:
        if 0 <= self.selected_idx < len(self.entries):
            return self.entries[self.selected_idx]
        return None

    def _settings_rows(self) -> list[tuple[str, str, str]]:
        autolock = _idle_label(self.vault.autolock_seconds)
        is_pin = self.vault.lock_mode() == "pin"
        pin_title = "Change 6-digit PIN" if is_pin else "Upgrade old vault password to 6-digit PIN"
        pin_sub = (
            "Re-encrypt local vault with a new 6-digit PIN and fresh salt."
            if is_pin
            else "Currently using an older /password text password — upgrade to 6-digit PIN."
        )
        return [
            ("sync", "Sync with Cloud Laintas Vault", "3-way zero-knowledge sync with vault.laintas.com"),
            ("autolock", f"Auto-lock timeout: {autolock}", "Click or press Enter to cycle 5m / 15m / 30m / Lock on close"),
            ("changepin", pin_title, pin_sub),
            ("generate", "Generate strong password", "Create a 20-character password & copy (30s auto-clear)"),
            ("import_csv", "Import passwords from CSV", "Chrome / Firefox / Bitwarden / 1Password CSV"),
            ("export_json", "Export Laintas Vault backup (.json)", "6-digit PIN encrypted backup compatible with vault.laintas.com"),
            ("import_json", "Import Laintas Vault backup (.json)", "Decrypt & merge a backup exported from vault.laintas.com"),
            ("backup_bin", "Local vault.bin backup / restore", "Ciphertext-only copy or merge of local vault.bin"),
            ("lock", "Lock vault now", "Clear in-memory key & clipboard and return to PIN gate"),
        ]

    def _ensure_mcp_loaded(self, force: bool = False) -> dict:
        if self.mcp_overview is None or force:
            self.mcp_overview = vcs.fetch_mcp_vault_overview()
        return self.mcp_overview

    # ── Shared interactive actions (keyboard + mouse) ────────────────

    def _invalidate(self) -> None:
        if self.app is not None:
            self.app.invalidate()

    def _exit_action(self, action: str, payload: Any = None) -> None:
        self._clear_reveal()
        if self.app is not None and self.app.is_running:
            self.app.exit(result=(action, payload))

    def _switch_tab(self, tab: str) -> None:
        self.search_mode = False
        self.tab = tab
        self._clear_reveal()
        if tab == "credentials":
            self._reload_entries()
        elif tab == "requests":
            self._ensure_mcp_loaded(force=False)
        self._invalidate()

    def _select_filter(self, idx: int) -> None:
        self.search_mode = False
        self.filter_idx = idx % len(_FILTERS)
        self.selected_idx = 0
        self._clear_reveal()
        self._reload_entries()
        self._invalidate()

    def _select_entry(self, idx: int) -> None:
        if 0 <= idx < len(self.entries):
            if idx != self.selected_idx:
                self.selected_idx = idx
                self.selected_id = self.entries[idx]["id"]
                self._clear_reveal()
            self._invalidate()

    def _move_list(self, delta: int) -> None:
        if self.tab == "credentials" and self.entries:
            self.selected_idx = (self.selected_idx + delta) % len(self.entries)
            self.selected_id = self.entries[self.selected_idx]["id"]
            self._clear_reveal()
        elif self.tab == "settings":
            rows = self._settings_rows()
            self.settings_idx = (self.settings_idx + delta) % len(rows)
        elif self.tab == "requests":
            grants = (self.mcp_overview or {}).get("grants") or []
            if grants:
                self.requests_idx = (self.requests_idx + delta) % len(grants)
        self._invalidate()

    def _do_toggle_reveal(self) -> None:
        self._toggle_reveal()
        self._invalidate()

    def _maybe_auto_sync(self, ok_msg: str) -> None:
        if not self.cloud_mode or self.on_auto_sync is None:
            self._set_toast(ok_msg)
            return
        sync_ok, sync_msg = self.on_auto_sync()
        if sync_ok:
            self._set_toast(f"{ok_msg} · Synced with vault.laintas.com")
        else:
            self._set_toast(f"{ok_msg} · Cloud sync pending ({sync_msg})", error=True)

    def _do_star(self) -> None:
        e = self._current_entry()
        if e and not e.get("trashed"):
            try:
                starred = self.vault.toggle_star(e["id"])
                self._reload_entries()
                self._maybe_auto_sync("Added to Starred ★" if starred else "Removed star")
            except pv.VaultLocked:
                self._exit_action("lock")
                return
            except pv.VaultError as exc:
                self._set_toast(str(exc), error=True)
            self._invalidate()

    def _do_copy_secret(self) -> None:
        e = self._current_entry()
        if e:
            try:
                sec = self.vault.get_secret(e["id"])
                val = sec.get("password") if sec["kind"] == "login" else (
                    sec.get("secret") if sec["kind"] == "secret" else sec.get("notes", "")
                )
                sec.clear()
                if val and pui._copy_secret_with_autoclear(val):
                    self._set_toast(f"Secret copied (clears in {pui.CLIPBOARD_CLEAR_SECONDS}s).")
                else:
                    self._set_toast("Clipboard tool unavailable (install pbcopy/wl-copy/xclip).", error=True)
            except pv.VaultLocked:
                self._exit_action("lock")
                return
            except pv.VaultError as exc:
                self._set_toast(str(exc), error=True)
            self._invalidate()

    def _do_copy_user(self) -> None:
        e = self._current_entry()
        if e and e["kind"] == "login":
            try:
                sec = self.vault.get_secret(e["id"])
                user = sec.get("username", "")
                sec.clear()
                if user and pui._copy_secret_with_autoclear(user):
                    self._set_toast(f"Username copied (clears in {pui.CLIPBOARD_CLEAR_SECONDS}s).")
                else:
                    self._set_toast("No username or clipboard unavailable.", error=True)
            except pv.VaultLocked:
                self._exit_action("lock")
                return
            except pv.VaultError as exc:
                self._set_toast(str(exc), error=True)
            self._invalidate()

    def _do_trash(self) -> None:
        e = self._current_entry()
        if e and not e.get("trashed"):
            try:
                self.vault.trash_entry(e["id"])
                self._clear_reveal()
                self._reload_entries()
                self._maybe_auto_sync(f"Moved '{e['description']}' to Trash")
            except pv.VaultLocked:
                self._exit_action("lock")
                return
            except pv.VaultError as exc:
                self._set_toast(str(exc), error=True)
            self._invalidate()

    def _do_restore(self) -> None:
        e = self._current_entry()
        if e and e.get("trashed"):
            try:
                self.vault.restore_entry(e["id"])
                self._reload_entries()
                self._maybe_auto_sync(f"Restored '{e['description']}'")
            except pv.VaultLocked:
                self._exit_action("lock")
                return
            except pv.VaultError as exc:
                self._set_toast(str(exc), error=True)
            self._invalidate()

    def _do_refresh_requests(self) -> None:
        self._ensure_mcp_loaded(force=True)
        self._set_toast("Refreshed cloud Vault MCP status.")
        self._invalidate()

    def _do_revoke_request(self) -> None:
        grants = (self.mcp_overview or {}).get("grants") or []
        if 0 <= self.requests_idx < len(grants):
            rid = grants[self.requests_idx].get("request_id") or grants[self.requests_idx].get("id")
            if rid:
                ok, msg = vcs.revoke_mcp_vault_grant(str(rid))
                self._ensure_mcp_loaded(force=True)
                self._set_toast(msg, error=not ok)
                self._invalidate()

    def _do_run_setting(self, idx: Optional[int] = None) -> None:
        rows = self._settings_rows()
        if idx is not None and 0 <= idx < len(rows):
            self.settings_idx = idx
        action_key = rows[self.settings_idx][0]
        if action_key == "autolock":
            cur = self.vault.autolock_seconds
            secs_list = [s for s, _ in _IDLE_CYCLE]
            nxt = secs_list[(secs_list.index(cur) + 1) % len(secs_list)] if cur in secs_list else 900
            self.vault.set_autolock_seconds(nxt)
            self._set_toast(f"Auto-lock set to {_idle_label(nxt)}.")
            self._invalidate()
            return
        self._exit_action(f"setting:{action_key}")

    # ── Renderers ────────────────────────────────────────────────────

    def _render_header(self) -> list[tuple]:
        try:
            cols = self.app.output.get_size().columns if self.app else 80
        except Exception:
            cols = 80
        rem = self.vault.remaining_unlock_seconds()
        lock_txt = f"● {pui._format_countdown(rem)}" if rem > 0 else "● Unlocked"
        tabs = [
            ("credentials", " 1 Credentials "),
            ("requests", " 2 Requests "),
            ("settings", " 3 Security "),
        ]
        frags: list[tuple] = [
            ("class:header", " "),
            ("class:header.emblem", " L "),
            ("class:header.brand", " Vault "),
            (
                "class:mode.cloud" if self.cloud_mode else "class:mode.local",
                " Cloud " if self.cloud_mode else " Local ",
                _on_click(lambda: self._exit_action("setting:sync")),
            ),
            ("class:header", " "),
        ]
        for key, label in tabs:
            cls = "class:header.tab.active" if self.tab == key else "class:header.tab"
            frags.append((cls, label, _on_click(lambda k=key: self._switch_tab(k))))
        sync_lbl = " ↻ Sync "
        right_lbl = f" {lock_txt} "
        used = sum(get_cwidth(f[1]) for f in frags)
        right_w = get_cwidth(sync_lbl) + 1 + get_cwidth(right_lbl)
        if cols - used - right_w >= 1:
            gap = cols - used - right_w
            frags.append(("class:header", " " * gap))
            frags.append(("class:header.tab", sync_lbl, _on_click(lambda: self._exit_action("setting:sync"))))
            frags.append(("class:header", " "))
            frags.append(("class:header.meta", right_lbl, _on_click(lambda: self._exit_action("lock"))))
        else:
            gap = max(1, cols - used - get_cwidth(right_lbl))
            frags.append(("class:header", " " * gap))
            frags.append(("class:header.meta", right_lbl, _on_click(lambda: self._exit_action("lock"))))
        return frags

    def _has_active_toast(self) -> bool:
        return bool(self.toast and time.monotonic() < self._toast_until)

    def _render_toast_bar(self) -> list[tuple]:
        if not self._has_active_toast():
            return []
        cls = "class:toast.err" if self.toast_err else "class:toast.ok"
        prefix = " ✕ " if self.toast_err else " ✓ "
        dismiss = _on_click(lambda: (setattr(self, "toast", ""), self._invalidate()))
        return [(cls, prefix + self.toast, dismiss)]

    def _render_subbar(self) -> list[tuple]:
        if self.tab == "credentials":
            frags: list[tuple] = [("", " ")]
            for idx, (_, label) in enumerate(_FILTERS):
                cls = "class:pill.active" if idx == self.filter_idx else "class:pill"
                frags.append((cls, f" {label} ", _on_click(lambda i=idx: self._select_filter(i))))
                frags.append(("", " "))
            if self.search_mode:
                frags.append(("class:search", f"  / {self.search_query}▏"))
            elif self.search_query:
                frags.append((
                    "class:search",
                    f"  / {self.search_query}",
                    _on_click(lambda: (setattr(self, "search_mode", True), self._invalidate())),
                ))
            else:
                frags.append((
                    "class:subbar",
                    "  / Search",
                    _on_click(lambda: (setattr(self, "search_mode", True), self._clear_reveal(), self._invalidate())),
                ))
                if self.vault.lock_mode() != "pin":
                    frags.append((
                        "class:star",
                        "  · Upgrade to 6-digit PIN",
                        _on_click(lambda: self._switch_tab("settings")),
                    ))
            return frags
        if self.tab == "requests":
            return [
                ("class:subbar", " Cloud Vault MCP (https://mcp.laintas.com/vault)  "),
                ("class:btn", " R Refresh ", _on_click(self._do_refresh_requests)),
                ("class:subbar", "  "),
                ("class:btn.danger", " x Revoke ", _on_click(self._do_revoke_request)),
            ]
        return [("class:subbar", " Local encrypted vault + Cloud Laintas Vault sync & security (click or Enter)")]

    def _render_list_pane(self) -> list[tuple]:
        try:
            sz = self.app.output.get_size() if self.app else None
            total_cols = sz.columns if sz else 80
            rows = max(6, (sz.rows - 5) if sz else 18)
        except Exception:
            total_cols, rows = 80, 18
        pane_w = max(24, int(total_cols * 0.42))
        fkey, flabel = _FILTERS[self.filter_idx]
        scroll_only = _on_row_mouse(on_scroll=self._move_list)
        out: list[tuple] = [
            ("class:pane.title", f" {flabel.upper()} ({len(self.entries)})\n", scroll_only)
        ]
        if not self.entries:
            if fkey == "trash":
                out.append(("class:row.muted", "\n  Trash is empty."))
            else:
                out.append(("class:row.muted", "\n  No matching entries.\n\n  "))
                out.append(("class:btn.primary", " + Add entry (a) ", _on_click(lambda: self._exit_action("add"))))
            return out

        visible_slots = max(1, (rows - 2) // 2)
        start = max(0, min(self.selected_idx - visible_slots // 2,
                           max(0, len(self.entries) - visible_slots)))
        for idx in range(start, min(len(self.entries), start + visible_slots)):
            e = self.entries[idx]
            sel = (idx == self.selected_idx)
            cls = "class:row.selected" if sel else "class:row"
            sub_cls = "class:row.selected" if sel else "class:row.muted"
            mono = _monogram(e)
            star = "★ " if e.get("star") else ""
            kind_lbl = "key" if e["kind"] == "secret" else e["kind"]
            badge = f"[{kind_lbl}]"
            title_room = max(8, pane_w - len(badge) - 9)
            title = _trunc(star + e["description"], title_room)
            line1 = f" {'▸' if sel else ' '} [{mono}] {title}"
            gap = max(1, pane_w - get_cwidth(line1) - len(badge) - 1)
            row_mouse = _on_row_mouse(
                on_click=lambda i=idx: self._select_entry(i),
                on_scroll=self._move_list,
            )
            out.append((cls, line1 + " " * gap, row_mouse))
            out.append(("class:row.selected" if sel else "class:badge", badge + " \n", row_mouse))
            origins = ", ".join(e.get("origins") or []) or (
                "Secure note" if e["kind"] == "note" else "No site"
            )
            line2 = _pad("       " + origins, pane_w)
            out.append((sub_cls, line2 + "\n", row_mouse))
        return out

    def _render_detail_pane(self) -> list[tuple]:
        e = self._current_entry()
        if e is None:
            return [
                ("class:pane.title", " DETAILS\n\n"),
                ("class:row.muted", "  Select a credential on the left, or click below to create one.\n\n  "),
                ("class:btn.primary", " + Add entry (a) ", _on_click(lambda: self._exit_action("add"))),
                ("class:row.muted", "\n\n  All secret values stay encrypted in local vault.bin and are\n"),
                ("class:row.muted", "  never sent to the AI model or terminal mirrors.\n"),
            ]
        kind_lbl = {"login": "Website login", "secret": "API key / Secret", "note": "Secure note"}.get(
            e["kind"], e["kind"]
        )
        policy = _policy_badge(e.get("policy") or pv.DEFAULT_POLICY)
        star_txt = " ★" if e.get("star") else ""
        trashed_txt = " [TRASHED]" if e.get("trashed") else ""
        out: list[tuple] = [
            ("class:pane.title", " DETAILS\n"),
            ("class:card.title", f" {e['description']}{star_txt}{trashed_txt}\n"),
            ("class:row.muted", f" {kind_lbl} · {policy} · {e['id']}\n\n"),
        ]
        if e.get("origins"):
            out.append(("class:detail.label", " Approved sites  "))
            out.append(("class:row", ", ".join(e["origins"]) + "\n"))
        if e.get("tags"):
            out.append(("class:detail.label", " Tags            "))
            out.append(("class:row", str(e["tags"]) + "\n"))
        out.append(("class:detail.label", " Updated         "))
        out.append(("class:row", str(e.get("updated") or "") + "\n\n"))

        is_revealed = (self.revealed_id == e["id"] and isinstance(self.revealed_secret, dict))
        out.append(("class:detail.heading", " SECRET PAYLOAD (LOCAL /dev/tty ONLY)\n"))
        if is_revealed:
            sec = self.revealed_secret
            if sec["kind"] == "login":
                out.append(("class:detail.label", " Username  "))
                out.append(("class:detail.secret", " " + pui._display_value(sec.get("username", "")) + " \n"))
                out.append(("class:detail.label", " Password  "))
                out.append(("class:detail.secret", " " + pui._display_value(sec.get("password", "")) + " \n"))
            elif sec["kind"] == "secret":
                out.append(("class:detail.label", " Secret    \n"))
                for sline in pui._display_value(sec.get("secret", "")).splitlines() or [""]:
                    out.append(("class:detail.secret", "  " + sline + " \n"))
            if sec.get("notes"):
                out.append(("class:detail.label", " Notes     \n"))
                for nline in pui._display_value(sec.get("notes", "")).splitlines():
                    out.append(("class:detail.secret", "  " + nline + " \n"))
            out.append(("class:row.muted", "\n Click Hide or press 'v' · auto-hides when switching entry or locking.\n"))
        else:
            if e["kind"] == "login":
                out.append(("class:detail.label", " Username  "))
                out.append(("class:row.muted", "•••••••• (hidden — click Reveal or press 'v')\n"))
                out.append(("class:detail.label", " Password  "))
                out.append(("class:row.muted", "•••••••••••• (hidden — click Copy or press 'y')\n"))
            elif e["kind"] == "secret":
                out.append(("class:detail.label", " Secret    "))
                out.append(("class:row.muted", "•••••••••••• (hidden — click Reveal or press 'v')\n"))
            else:
                out.append(("class:detail.label", " Note      "))
                out.append(("class:row.muted", "•••••••••••• (encrypted — click Reveal or press 'v')\n"))

        out.append(("", "\n"))
        if e.get("trashed"):
            out.append(("class:detail.heading", " TRASH ACTIONS\n "))
            out.append(("class:btn.primary", " r Restore ", _on_click(self._do_restore)))
            out.append(("", "  "))
            out.append(("class:btn.danger", " x Delete forever ", _on_click(lambda eid=e["id"]: self._exit_action("delete", eid))))
            out.append(("", "\n"))
        else:
            out.append(("class:detail.heading", " ACTIONS\n "))
            out.append(("class:btn.primary", " y Copy ", _on_click(self._do_copy_secret)))
            out.append(("", " "))
            if e["kind"] == "login":
                out.append(("class:btn", " c User ", _on_click(self._do_copy_user)))
                out.append(("", " "))
            out.append(("class:btn", " v Hide " if is_revealed else " v Reveal ", _on_click(self._do_toggle_reveal)))
            out.append(("", " "))
            out.append(("class:btn", " s ☆ Unstar " if e.get("star") else " s ★ Star ", _on_click(self._do_star)))
            out.append(("", "\n\n "))
            out.append(("class:btn", " e Edit ", _on_click(lambda eid=e["id"]: self._exit_action("edit", eid))))
            out.append(("", " "))
            out.append(("class:btn.danger", " d Trash ", _on_click(self._do_trash)))
            out.append(("", " "))
            out.append(("class:btn", " a + New ", _on_click(lambda: self._exit_action("add"))))
            out.append(("", "\n"))
        return out

    def _render_requests_tab(self) -> list[tuple]:
        info = self._ensure_mcp_loaded()
        out: list[tuple] = [
            ("class:detail.heading", " CLOUD VAULT MCP STATUS\n"),
        ]
        if not info.get("connected"):
            out.append(("class:toast.err", f" ○ {info.get('message') or 'Not connected'}\n\n"))
            out.append(("class:row.muted", " Cloud authorization requests are handled at https://vault.laintas.com\n"))
            out.append(("class:row.muted", " Local credentials continue to work offline in [1] Credentials.\n\n "))
            out.append(("class:btn", " R Refresh ", _on_click(self._do_refresh_requests)))
            out.append(("", "\n"))
            return out

        st = info.get("status") or {}
        if isinstance(st, dict):
            init_str = "Initialized" if st.get("initialized") else "Not initialized yet"
            items_cnt = st.get("item_count", "?")
            blobs_cnt = st.get("blob_count", "?")
            out.append(("class:toast.ok", f" ● Connected · {init_str} · {items_cnt} cloud items · {blobs_cnt} files\n"))
            out.append(("class:row.muted", f"   Web Vault: {st.get('vault_url') or 'https://vault.laintas.com'}\n\n"))
        else:
            out.append(("class:toast.ok", " ● Connected to https://mcp.laintas.com/vault\n\n"))

        grants = info.get("grants") or []
        out.append(("class:detail.heading", f" PENDING & APPROVED GRANTS ({len(grants)})\n"))
        if not grants:
            out.append(("class:row.muted", "  No pending or active authorization requests.\n\n "))
            out.append(("class:btn", " R Refresh ", _on_click(self._do_refresh_requests)))
            out.append(("", "\n"))
            return out

        for idx, g in enumerate(grants):
            sel = (idx == self.requests_idx)
            cls = "class:row.selected" if sel else "class:row"
            rid = g.get("request_id") or g.get("id") or "?"
            op = g.get("operation") or g.get("action") or "?"
            origin = g.get("target_origin") or g.get("origin") or "?"
            st_lbl = g.get("state") or g.get("status") or "?"
            row_mouse = _on_row_mouse(
                on_click=lambda i=idx: (setattr(self, "requests_idx", i), self._invalidate()),
                on_scroll=self._move_list,
            )
            out.append((cls, f" {'▸' if sel else ' '} [{st_lbl}] {op} -> {origin}  ({rid})\n", row_mouse))
        out.append(("", "\n "))
        out.append(("class:btn", " R Refresh ", _on_click(self._do_refresh_requests)))
        out.append(("", "  "))
        out.append(("class:btn.danger", " x Revoke selected ", _on_click(self._do_revoke_request)))
        out.append(("", "\n"))
        return out

    def _render_settings_tab(self) -> list[tuple]:
        rows = self._settings_rows()
        scroll_only = _on_row_mouse(on_scroll=self._move_list)
        out: list[tuple] = [
            ("class:detail.heading", " SYNC & SECURITY\n\n", scroll_only),
        ]
        for idx, (_, title, desc) in enumerate(rows):
            sel = (idx == self.settings_idx)
            cls = "class:row.selected" if sel else "class:row"
            sub_cls = "class:row.selected" if sel else "class:row.muted"
            row_mouse = _on_row_mouse(
                on_click=lambda i=idx: self._do_run_setting(i),
                on_scroll=self._move_list,
            )
            out.append((cls, f" {'▸' if sel else ' '} {title}\n", row_mouse))
            out.append((sub_cls, f"     {desc}\n", row_mouse))
        return out

    def _render_footer(self) -> list[tuple]:
        if self.search_mode:
            return [
                ("class:footer.key", " Type"), ("class:footer", " filter · "),
                ("class:footer.key", "Enter", _on_click(lambda: (setattr(self, "search_mode", False), self._invalidate()))),
                ("class:footer", " keep · "),
                ("class:footer.key", "Esc", _on_click(lambda: (setattr(self, "search_mode", False), setattr(self, "search_query", ""), self._reload_entries(), self._invalidate()))),
                ("class:footer", " clear"),
            ]

        def _fbtn(key: str, label: str, cb) -> list[tuple]:
            h = _on_click(cb)
            return [("class:footer.key", f" {key}", h), ("class:footer", f" {label} ·", h)]

        if self.tab == "credentials":
            fkey = _FILTERS[self.filter_idx][0]
            if fkey == "trash":
                return (
                    _fbtn("r", "Restore", self._do_restore)
                    + _fbtn("x", "Delete forever", lambda: self._exit_action("delete", self._current_entry()["id"]) if self._current_entry() else None)
                    + _fbtn("f", "Filter", lambda: self._select_filter(self.filter_idx + 1))
                    + _fbtn("l", "Lock", lambda: self._exit_action("lock"))
                    + [("class:footer.key", " q", _on_click(lambda: self._exit_action("quit"))),
                       ("class:footer", " Quit", _on_click(lambda: self._exit_action("quit")))]
                )
            return (
                _fbtn("a", "Add", lambda: self._exit_action("add"))
                + _fbtn("y", "Copy", self._do_copy_secret)
                + _fbtn("v", "View", self._do_toggle_reveal)
                + _fbtn("s", "Star", self._do_star)
                + _fbtn("e", "Edit", lambda: self._exit_action("edit", self._current_entry()["id"]) if self._current_entry() else None)
                + _fbtn("d", "Trash", self._do_trash)
                + _fbtn("/", "Find", lambda: (setattr(self, "search_mode", True), self._clear_reveal(), self._invalidate()))
                + _fbtn("l", "Lock", lambda: self._exit_action("lock"))
                + [("class:footer.key", " q", _on_click(lambda: self._exit_action("quit"))),
                   ("class:footer", " Quit", _on_click(lambda: self._exit_action("quit")))]
            )
        if self.tab == "requests":
            return (
                _fbtn("R", "Refresh", self._do_refresh_requests)
                + _fbtn("x", "Revoke", self._do_revoke_request)
                + _fbtn("l", "Lock", lambda: self._exit_action("lock"))
                + [("class:footer.key", " q", _on_click(lambda: self._exit_action("quit"))),
                   ("class:footer", " Quit", _on_click(lambda: self._exit_action("quit")))]
            )
        return (
            [("class:footer.key", " ↑↓"), ("class:footer", " Select ·")]
            + _fbtn("Enter", "Run", self._do_run_setting)
            + _fbtn("l", "Lock", lambda: self._exit_action("lock"))
            + [("class:footer.key", " q", _on_click(lambda: self._exit_action("quit"))),
               ("class:footer", " Quit", _on_click(lambda: self._exit_action("quit")))]
        )

    # ── Application execution ────────────────────────────────────────

    def run_once(self, *, input=None, output=None) -> tuple[str, Any]:
        """Run the full-screen UI until a modal action, lock, or quit occurs."""
        self._reload_entries()
        kb = KeyBindings()

        def _exit(event, action: str, payload: Any = None) -> None:
            self._clear_reveal()
            event.app.exit(result=(action, payload))

        @kb.add("c-c")
        def _ctrl_c(event):
            _exit(event, "quit")

        @kb.add("escape", eager=True)
        def _esc(event):
            if self.search_mode:
                self.search_mode = False
                self.search_query = ""
                self._reload_entries()
                event.app.invalidate()
                return
            if self.revealed_id is not None:
                self._clear_reveal()
                event.app.invalidate()
                return
            _exit(event, "quit")

        @kb.add("q")
        def _quit(event):
            if self.search_mode:
                self.search_query += "q"
                self._reload_entries()
                event.app.invalidate()
                return
            _exit(event, "quit")

        @kb.add("1")
        def _tab1(event):
            if self.search_mode:
                self.search_query += "1"
                self._reload_entries()
            else:
                self.tab = "credentials"
                self._clear_reveal()
                self._reload_entries()
            event.app.invalidate()

        @kb.add("2")
        def _tab2(event):
            if self.search_mode:
                self.search_query += "2"
                self._reload_entries()
            else:
                self.tab = "requests"
                self._clear_reveal()
                self._ensure_mcp_loaded(force=False)
            event.app.invalidate()

        @kb.add("3")
        def _tab3(event):
            if self.search_mode:
                self.search_query += "3"
                self._reload_entries()
            else:
                self.tab = "settings"
                self._clear_reveal()
            event.app.invalidate()

        @kb.add("tab")
        def _next_tab(event):
            if self.search_mode:
                return
            order = ("credentials", "requests", "settings")
            self.tab = order[(order.index(self.tab) + 1) % len(order)]
            self._clear_reveal()
            if self.tab == "requests":
                self._ensure_mcp_loaded(force=False)
            event.app.invalidate()

        @kb.add("up")
        @kb.add("k")
        def _up(event):
            if self.search_mode and event.data == "k":
                self.search_query += "k"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials" and self.entries:
                self.selected_idx = (self.selected_idx - 1) % len(self.entries)
                self.selected_id = self.entries[self.selected_idx]["id"]
                self._clear_reveal()
            elif self.tab == "settings":
                rows = self._settings_rows()
                self.settings_idx = (self.settings_idx - 1) % len(rows)
            elif self.tab == "requests":
                grants = (self.mcp_overview or {}).get("grants") or []
                if grants:
                    self.requests_idx = (self.requests_idx - 1) % len(grants)
            event.app.invalidate()

        @kb.add("down")
        @kb.add("j")
        def _down(event):
            if self.search_mode and event.data == "j":
                self.search_query += "j"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials" and self.entries:
                self.selected_idx = (self.selected_idx + 1) % len(self.entries)
                self.selected_id = self.entries[self.selected_idx]["id"]
                self._clear_reveal()
            elif self.tab == "settings":
                rows = self._settings_rows()
                self.settings_idx = (self.settings_idx + 1) % len(rows)
            elif self.tab == "requests":
                grants = (self.mcp_overview or {}).get("grants") or []
                if grants:
                    self.requests_idx = (self.requests_idx + 1) % len(grants)
            event.app.invalidate()

        @kb.add("/")
        def _start_search(event):
            if self.tab == "credentials":
                self.search_mode = True
                self._clear_reveal()
                event.app.invalidate()

        @kb.add("backspace")
        @kb.add("c-h")
        def _bs(event):
            if self.search_mode:
                self.search_query = self.search_query[:-1]
                self._reload_entries()
                event.app.invalidate()

        @kb.add("enter")
        @kb.add("c-m")
        def _enter(event):
            if self.search_mode:
                self.search_mode = False
                event.app.invalidate()
                return
            if self.tab == "settings":
                rows = self._settings_rows()
                action_key = rows[self.settings_idx][0]
                if action_key == "autolock":
                    cur = self.vault.autolock_seconds
                    secs_list = [s for s, _ in _IDLE_CYCLE]
                    nxt = secs_list[(secs_list.index(cur) + 1) % len(secs_list)] if cur in secs_list else 900
                    self.vault.set_autolock_seconds(nxt)
                    self._set_toast(f"Auto-lock set to {_idle_label(nxt)}.")
                    event.app.invalidate()
                    return
                _exit(event, f"setting:{action_key}")
            elif self.tab == "credentials":
                # Enter toggles inline secret reveal
                self._toggle_reveal()
                event.app.invalidate()

        @kb.add("f")
        def _cycle_filter(event):
            if self.search_mode:
                self.search_query += "f"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                self.filter_idx = (self.filter_idx + 1) % len(_FILTERS)
                self.selected_idx = 0
                self._clear_reveal()
                self._reload_entries()
                event.app.invalidate()

        @kb.add("v")
        def _reveal(event):
            if self.search_mode:
                self.search_query += "v"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                self._toggle_reveal()
                event.app.invalidate()

        @kb.add("s")
        def _star(event):
            if self.search_mode:
                self.search_query += "s"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                self._do_star()

        @kb.add("y")
        def _copy_secret(event):
            if self.search_mode:
                self.search_query += "y"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                e = self._current_entry()
                if e:
                    try:
                        sec = self.vault.get_secret(e["id"])
                        val = sec.get("password") if sec["kind"] == "login" else (
                            sec.get("secret") if sec["kind"] == "secret" else sec.get("notes", "")
                        )
                        sec.clear()
                        if val and pui._copy_secret_with_autoclear(val):
                            self._set_toast(f"Secret copied (clears in {pui.CLIPBOARD_CLEAR_SECONDS}s).")
                        else:
                            self._set_toast("Clipboard tool unavailable (install pbcopy/wl-copy/xclip).", error=True)
                    except pv.VaultLocked:
                        _exit(event, "lock")
                    except pv.VaultError as exc:
                        self._set_toast(str(exc), error=True)
                    event.app.invalidate()

        @kb.add("c")
        def _copy_user(event):
            if self.search_mode:
                self.search_query += "c"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                e = self._current_entry()
                if e and e["kind"] == "login":
                    try:
                        sec = self.vault.get_secret(e["id"])
                        user = sec.get("username", "")
                        sec.clear()
                        if user and pui._copy_secret_with_autoclear(user):
                            self._set_toast(f"Username copied (clears in {pui.CLIPBOARD_CLEAR_SECONDS}s).")
                        else:
                            self._set_toast("No username or clipboard unavailable.", error=True)
                    except pv.VaultLocked:
                        _exit(event, "lock")
                    except pv.VaultError as exc:
                        self._set_toast(str(exc), error=True)
                    event.app.invalidate()

        @kb.add("a")
        def _add(event):
            if self.search_mode:
                self.search_query += "a"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                _exit(event, "add")

        @kb.add("e")
        def _edit(event):
            if self.search_mode:
                self.search_query += "e"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                e = self._current_entry()
                if e and not e.get("trashed"):
                    _exit(event, "edit", e["id"])

        @kb.add("d")
        def _trash(event):
            if self.search_mode:
                self.search_query += "d"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                self._do_trash()

        @kb.add("r")
        def _restore(event):
            if self.search_mode:
                self.search_query += "r"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                self._do_restore()

        @kb.add("R")
        def _refresh_requests(event):
            if self.search_mode:
                self.search_query += "R"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "requests":
                self._ensure_mcp_loaded(force=True)
                self._set_toast("Refreshed cloud Vault MCP status.")
                event.app.invalidate()

        @kb.add("x")
        def _perm_delete_or_revoke(event):
            if self.search_mode:
                self.search_query += "x"
                self._reload_entries()
                event.app.invalidate()
                return
            if self.tab == "credentials":
                e = self._current_entry()
                if e and e.get("trashed"):
                    _exit(event, "delete", e["id"])
            elif self.tab == "requests":
                grants = (self.mcp_overview or {}).get("grants") or []
                if 0 <= self.requests_idx < len(grants):
                    rid = grants[self.requests_idx].get("request_id") or grants[self.requests_idx].get("id")
                    if rid:
                        ok, msg = vcs.revoke_mcp_vault_grant(str(rid))
                        self._ensure_mcp_loaded(force=True)
                        self._set_toast(msg, error=not ok)
                        event.app.invalidate()

        @kb.add("S")
        def _quick_sync(event):
            if self.search_mode:
                self.search_query += "S"
                self._reload_entries()
                event.app.invalidate()
                return
            _exit(event, "setting:sync")

        @kb.add("l")
        def _lock(event):
            if self.search_mode:
                self.search_query += "l"
                self._reload_entries()
                event.app.invalidate()
                return
            _exit(event, "lock")

        @kb.add("<any>")
        def _search_char(event):
            if not self.search_mode:
                return
            data = event.data or ""
            if data and not any(ord(c) < 32 or ord(c) == 127 for c in data):
                self.search_query += data
                self._reload_entries()
                event.app.invalidate()

        def _body_content():
            if self.tab == "requests":
                return self._render_requests_tab()
            if self.tab == "settings":
                return self._render_settings_tab()
            return self._render_detail_pane()

        def _layout_root():
            from prompt_toolkit.filters import Condition
            is_cred = Condition(lambda: self.tab == "credentials")
            has_toast = Condition(self._has_active_toast)
            cred_body = VSplit([
                Window(content=FormattedTextControl(self._render_list_pane),
                       width=Dimension(weight=42, min=24)),
                Window(width=1, char="│", style="class:border"),
                Window(content=FormattedTextControl(self._render_detail_pane),
                       width=Dimension(weight=58, min=28)),
            ])
            single_body = Window(content=FormattedTextControl(_body_content))
            from prompt_toolkit.layout.containers import ConditionalContainer
            return HSplit([
                Window(height=1, content=FormattedTextControl(self._render_header), style="class:header"),
                Window(height=1, content=FormattedTextControl(self._render_subbar)),
                Window(height=1, char="─", style="class:border"),
                ConditionalContainer(cred_body, filter=is_cred),
                ConditionalContainer(single_body, filter=~is_cred),
                ConditionalContainer(
                    Window(height=1, content=FormattedTextControl(self._render_toast_bar)),
                    filter=has_toast,
                ),
                Window(height=1, content=FormattedTextControl(self._render_footer), style="class:footer"),
            ])

        def _on_tick():
            if not self.vault.is_unlocked():
                self._clear_reveal()
                if self.app is not None and self.app.is_running:
                    self.app.exit(result=("locked_timeout", None))

        def _build_app(inp, out):
            app = Application(
                layout=Layout(_layout_root()),
                key_bindings=kb,
                style=_theme_style(),
                full_screen=True,
                mouse_support=True,
                refresh_interval=1.0,
                input=inp,
                output=out,
            )
            app.before_render += lambda _a: _on_tick()
            return app

        if input is not None and output is not None:
            self.app = _build_app(input, output)
            return self.app.run()
        with pui._private_terminal() as (reader, out):
            self.app = _build_app(reader, out)
            return self.app.run()

    def _toggle_reveal(self) -> None:
        e = self._current_entry()
        if e is None:
            return
        if self.revealed_id == e["id"]:
            self._clear_reveal()
            return
        try:
            self.revealed_secret = self.vault.get_secret(e["id"])
            self.revealed_id = e["id"]
        except pv.VaultLocked:
            self._clear_reveal()
            if self.app is not None and self.app.is_running:
                self.app.exit(result=("lock", None))
        except pv.VaultError as exc:
            self._set_toast(str(exc), error=True)


# ── Modal workflows launched from the Vault TUI ────────────────────────

def _add_entry_modal(vault: pv.PasswordVault) -> str:
    try:
        chosen = pui._select_dialog(
            [
                ("login", "Website login (username + password + HTTPS origins)"),
                ("secret", "API key / Token (single or multi-line secret)"),
                ("note", "Secure note (encrypted private text)"),
            ],
            title="New credential",
            full_screen=True,
            letter_shortcuts=True,
            hint="l login · s key/secret · n note · Esc cancel",
        )
        kind = str(chosen[0]) if chosen is not None else None
    except Exception:
        raw = pui._ask("Kind: (1) login  (2) key/secret  (3) note [1]: ")
        kind = {"1": "login", "2": "secret", "3": "note"}.get((raw or "1").strip() or "1")
    if kind not in ("login", "secret", "note"):
        return "Cancelled."
    description = pui._description_input()
    if description is None:
        return "Cancelled."
    if kind == "login":
        return pui._add_login_flow(vault, description.strip()) or "Cancelled."
    if kind == "secret":
        return pui._add_secret_flow(vault, description.strip()) or "Cancelled."
    # Secure note
    body = pui._secret_lines("Secure note content (hidden; Ctrl+D saves, Esc cancels): ")
    if body is None:
        return "Cancelled."
    if not vault.is_unlocked():
        return "Vault locked."
    vault.add_entry(description.strip(), [], kind="note", notes=body)
    return f"Added note '{description.strip()}'."


def _cloud_sync_modal(
    vault: pv.PasswordVault,
    *,
    existing_pin: Optional[str] = None,
) -> tuple[str, bool, Optional[str]]:
    """Sync local vault with vault.laintas.com; returns (msg, is_error, active_cloud_pin)."""
    prof = vcs.resolve_cli_cloud_profile()
    if not prof.get("signed_in"):
        if not prof.get("official_backend"):
            return "Cloud Vault requires the official Laintas backend (laintas.com).", True, None
        if not pui._confirm("Sign in to your Laintas account to link Cloud Vault now?"):
            return "Cloud sync cancelled.", False, None
        ok_login, login_msg = vcs.trigger_cli_browser_login()
        if not ok_login:
            return login_msg, True, None
        prof = vcs.resolve_cli_cloud_profile()
        if not prof.get("signed_in"):
            return "Sign-in did not establish an active Laintas session.", True, None

    user_id, token, api_url = prof["user_id"], prof["token"], prof["api_url"]
    pin = existing_pin
    if not pin:
        pin = run_pin_gate(
            mode="single",
            heading="Cloud Laintas Vault PIN",
            subtitle=f"Enter your 6-digit vault.laintas.com PIN ({prof.get('display_name') or user_id}).",
        )
    if not pin:
        return "Cloud sync cancelled.", False, existing_pin

    try:
        res = vcs.sync_with_cloud(
            vault, owner=user_id, session_token=token, pin=pin, base_url=api_url
        )
    except vcs.CloudVaultError as exc:
        if exc.code == "confirm_pin":
            confirm = run_pin_gate(
                mode="single",
                heading="Confirm new Cloud Vault PIN",
                subtitle="No cloud vault exists yet — re-enter the 6-digit PIN to create it.",
            )
            if not confirm:
                return "Cloud sync cancelled.", False, existing_pin
            if confirm != pin:
                return "Cloud PIN confirmation did not match.", True, existing_pin
            try:
                res = vcs.sync_with_cloud(
                    vault, owner=user_id, session_token=token,
                    pin=pin, confirm_pin=confirm, base_url=api_url,
                )
            except vcs.CloudVaultError as exc2:
                return f"Cloud sync failed ({exc2.code}): {exc2}", True, existing_pin
        else:
            return f"Cloud sync failed ({exc.code}): {exc}", True, (None if exc.code == "password" else existing_pin)

    created = " (created cloud vault)" if res.get("created_remote") else ""
    return (
        f"Cloud sync complete{created}: {res['pulled']} pulled, "
        f"{res['pushed']} pushed ({res['total_remote']} in cloud)."
    ), False, pin


def _change_pin_modal(vault: pv.PasswordVault) -> tuple[str, bool]:
    new_pin = run_pin_gate(
        mode="setup",
        heading="Set new 6-digit unlock PIN",
        subtitle="Re-encrypts local vault.bin with a fresh salt.",
    )
    if not new_pin:
        return "PIN change cancelled.", False
    try:
        vault.change_passphrase(new_pin)
    except pv.VaultError as exc:
        return f"Could not update PIN: {exc}", True
    return "6-digit unlock PIN updated.", False


def _export_laintas_json_modal(vault: pv.PasswordVault) -> tuple[str, bool]:
    dest = pui._ask("Export Laintas Vault backup path (e.g. ~/laintas-vault-backup.json): ")
    if not dest or not dest.strip():
        return "Export cancelled.", False
    pin = run_pin_gate(
        mode="setup",
        heading="Set backup 6-digit PIN",
        subtitle="Protects this JSON backup (importable on vault.laintas.com).",
    )
    if not pin:
        return "Export cancelled.", False
    try:
        snap = vault.get_sync_snapshot()
        text = vcs.export_laintas_backup(snap["entries"], pin)
        out_path = os.path.abspath(os.path.expanduser(dest.strip()))
        os.makedirs(os.path.dirname(out_path) or ".", mode=0o700, exist_ok=True)
        pv._atomic_write(out_path, text.encode("utf-8"), mode=0o600)
        return f"Encrypted Laintas Vault backup written to {out_path} (0600).", False
    except (pv.VaultError, vcs.CloudVaultError, OSError) as exc:
        return f"Export failed: {exc}", True


def _import_laintas_json_modal(vault: pv.PasswordVault) -> tuple[str, bool]:
    src = pui._ask("Laintas Vault JSON backup file to import: ")
    if not src or not src.strip():
        return "Import cancelled.", False
    path = os.path.abspath(os.path.expanduser(src.strip()))
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = fh.read()
    except OSError as exc:
        return f"Could not read backup: {exc}", True
    pin = run_pin_gate(
        mode="single",
        heading="Backup 6-digit PIN",
        subtitle="Enter the 6-digit PIN used when exporting this backup.",
    )
    if not pin:
        return "Import cancelled.", False
    try:
        items = vcs.import_laintas_backup(raw, pin)
    except vcs.CloudVaultError as exc:
        return f"Import failed ({exc.code}): {exc}", True

    existing = {
        (e["kind"], e["description"], tuple(e.get("origins") or []))
        for e in vault.list_entries(include_trashed=True)
    }
    imported = skipped = 0
    for item in items:
        sig = (item["kind"], item["description"], tuple(item.get("origins") or []))
        if sig in existing:
            skipped += 1
            continue
        vault.add_entry(
            item["description"],
            item.get("origins") or [],
            username=item.get("username"),
            password=item.get("password"),
            notes=item.get("notes", ""),
            kind=item["kind"],
            secret=item.get("secret"),
            policy=item.get("policy", pv.DEFAULT_POLICY),
            star=bool(item.get("star")),
            tags=item.get("tags", ""),
        )
        existing.add(sig)
        imported += 1
    return f"Imported {imported} entry(s) from Laintas Vault backup ({skipped} skipped).", False


def _sync_live_cloud(vault: pv.PasswordVault, cloud_pin: Optional[str]) -> tuple[bool, str]:
    """Push/pull encrypted updates silently using the active unlocked cloud session PIN."""
    if not cloud_pin:
        return False, "not in cloud mode"
    user_id, token, api_url = vcs.resolve_cli_cloud_auth()
    if not user_id or not token or not api_url:
        return False, "signed out"
    try:
        vcs.sync_with_cloud(
            vault, owner=user_id, session_token=token, pin=cloud_pin, base_url=api_url
        )
        return True, ""
    except vcs.CloudVaultError as exc:
        return False, exc.code
    except Exception:
        return False, "network"


# ── Top-level entry point: Dual-Mode Gate -> 3-Tab Vault TUI ──────────

def run_vault_tui(vault: pv.PasswordVault) -> None:
    """Full Vault lifecycle: Local/Cloud Gate -> 3-tab TUI -> Lock."""
    # Offer one-time migration only if an older root-level shared vault exists.
    if not vault.exists() and hasattr(vault, "has_legacy_vault") and vault.has_legacy_vault():
        if pui._confirm("A legacy shared vault exists on this machine. Migrate it now?"):
            migrated = run_pin_gate(
                mode="unlock",
                heading="Migrate legacy vault",
                subtitle="Enter legacy vault PIN or press Tab for old vault password.",
                allow_passphrase_toggle=True,
                legacy_hint=True,
                verify_fn=lambda pw: _try_migrate(vault, pw),
            )
            if migrated is None:
                return

    feedback = ""
    feedback_err = False
    active_tab = "credentials"
    active_filter = "all"
    gate_mode = "local"
    gate_banner = ""
    gate_banner_err = False
    cloud_mode = False
    cloud_pin: Optional[str] = None
    cloud_account = ""

    while True:
        if not vault.is_unlocked():
            cloud_pin = None
            cloud_mode = False
            cloud_account = ""
            prof = vcs.resolve_cli_cloud_profile()
            local_exists = vault.exists()
            local_is_legacy = local_exists and (vault.lock_mode() != "pin")
            kind, value = run_vault_gate(
                local_exists=local_exists,
                local_is_legacy=local_is_legacy,
                local_verify_fn=vault.unlock if local_exists else None,
                cloud_profile=prof,
                initial_mode=gate_mode,
                banner=gate_banner,
                banner_error=gate_banner_err,
            )
            gate_banner = ""
            gate_banner_err = False

            if kind == "cancel":
                break
            if kind == "cloud_login":
                gate_mode = "cloud"
                ok_login, login_msg = vcs.trigger_cli_browser_login()
                gate_banner = login_msg
                gate_banner_err = not ok_login
                continue
            if kind == "local_create" and value:
                gate_mode = "local"
                try:
                    vault.create(value)
                except pv.VaultExists:
                    if not vault.unlock(value):
                        gate_banner = "Local vault already exists — enter its PIN to unlock."
                        gate_banner_err = True
                        continue
                feedback = "Local encrypted vault created and unlocked."
                feedback_err = False
            elif kind == "local_unlock":
                gate_mode = "local"
                feedback = "Local vault unlocked."
                feedback_err = False
            elif kind in ("cloud_unlock", "cloud_create") and value:
                gate_mode = "cloud"
                # Ensure local encrypted cache is created/unlocked to hold synced credentials.
                if not vault.exists():
                    try:
                        vault.create(value)
                    except pv.VaultExists:
                        vault.unlock(value)
                if not vault.is_unlocked():
                    if not vault.unlock(value):
                        is_leg = (vault.lock_mode() != "pin")
                        local_secret = run_pin_gate(
                            mode="unlock",
                            heading="Unlock local vault to merge with Cloud",
                            subtitle="Local vault uses a different PIN/password — enter it once to sync.",
                            allow_passphrase_toggle=is_leg,
                            legacy_hint=is_leg,
                            verify_fn=vault.unlock,
                        )
                        if local_secret is None:
                            gate_banner = "Cloud unlock cancelled — local vault remained locked."
                            gate_banner_err = False
                            continue
                try:
                    res = vcs.sync_with_cloud(
                        vault,
                        owner=prof["user_id"],
                        session_token=prof["token"],
                        pin=value,
                        confirm_pin=value if kind == "cloud_create" else None,
                        base_url=prof["api_url"],
                    )
                except vcs.CloudVaultError as exc:
                    vault.lock()
                    gate_banner = f"Cloud sync failed ({exc.code}): {exc}"
                    gate_banner_err = True
                    continue
                cloud_mode = True
                cloud_pin = value
                cloud_account = prof.get("display_name") or prof.get("user_id") or ""
                created = " (created cloud vault)" if res.get("created_remote") else ""
                feedback = (
                    f"Cloud Vault linked{created}: {res['pulled']} pulled, "
                    f"{res['pushed']} pushed ({res['total_remote']} in cloud)."
                )
                feedback_err = False
            else:
                continue

        tui = VaultTUI(
            vault,
            feedback=feedback,
            initial_tab=active_tab,
            initial_filter=active_filter,
            cloud_mode=cloud_mode,
            cloud_account=cloud_account,
            on_auto_sync=(lambda: _sync_live_cloud(vault, cloud_pin)) if cloud_mode else None,
        )
        tui.toast_err = feedback_err
        action, payload = tui.run_once()
        active_tab = tui.tab
        active_filter = _FILTERS[tui.filter_idx][0]
        feedback = ""
        feedback_err = False

        if action == "quit":
            break
        if action in ("lock", "locked_timeout", "setting:lock"):
            pui._flush_clipboard_now()
            try:
                import model_route as _mr
                _mr.clear_vault_session_cache()
            except Exception:
                pass
            cloud_pin = None
            cloud_mode = False
            cloud_account = ""
            vault.lock()
            continue

        try:
            mutated = False
            if action == "add":
                feedback = _add_entry_modal(vault)
                mutated = not feedback.lower().startswith("cancelled")
            elif action == "edit":
                feedback = pui._edit_flow(vault, payload) or "Cancelled."
                mutated = not feedback.lower().startswith("cancelled")
            elif action == "delete":
                feedback = pui._delete_flow(vault, payload) or "Cancelled."
                mutated = not feedback.lower().startswith("cancelled")
            elif action == "setting:sync":
                feedback, feedback_err, new_pin = _cloud_sync_modal(
                    vault, existing_pin=cloud_pin
                )
                if not feedback_err and new_pin:
                    cloud_pin = new_pin
                    cloud_mode = True
                    prof = vcs.resolve_cli_cloud_profile()
                    cloud_account = prof.get("display_name") or prof.get("user_id") or ""
                    gate_mode = "cloud"
                elif new_pin is None:
                    cloud_pin = None
                    cloud_mode = False
            elif action == "setting:changepin":
                feedback, feedback_err = _change_pin_modal(vault)
            elif action == "setting:generate":
                feedback = pui._generate_flow(vault) or "Cancelled."
            elif action == "setting:import_csv":
                feedback = pui._import_csv_flow(vault) or "Cancelled."
                mutated = not feedback.lower().startswith("cancelled")
            elif action == "setting:export_json":
                feedback, feedback_err = _export_laintas_json_modal(vault)
            elif action == "setting:import_json":
                feedback, feedback_err = _import_laintas_json_modal(vault)
                mutated = (not feedback_err) and not feedback.lower().startswith("import cancelled")
            elif action == "setting:backup_bin":
                feedback = pui._backup_flow(vault) or "Cancelled."

            if mutated and cloud_mode and cloud_pin and vault.is_unlocked():
                sync_ok, sync_err = _sync_live_cloud(vault, cloud_pin)
                if sync_ok:
                    feedback = f"{feedback} · Synced with vault.laintas.com"
                else:
                    feedback = f"{feedback} · Cloud sync pending ({sync_err})"
                    feedback_err = True
        except pv.VaultLocked:
            cloud_pin = None
            cloud_mode = False
            feedback = "Vault locked."
        except pv.VaultError as exc:
            feedback = str(exc) or "Vault operation failed."
            feedback_err = True
        except OSError as exc:
            feedback = f"Storage error: {exc}"
            feedback_err = True

    cloud_pin = None
    cloud_mode = False
    vault.lock()
    print("Vault closed — locked.")


def _try_migrate(vault: pv.PasswordVault, passphrase: str) -> bool:
    try:
        vault.migrate_legacy_vault(passphrase)
        return True
    except pv.VaultAuthError:
        return False
