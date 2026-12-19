"""Full-screen /theme editor: adjust role brightness, watch a live preview.

The list edits semantic roles from terminal_theme (never individual
components). The right pane is a miniature of the real UI - heading, body,
tool rows, approval, diff, the slash menu, the status bar - rendered with
the working palette, so every keypress shows exactly what will change.
A simulated-background switcher paints the preview on other terminals'
backgrounds, and a contrast readout guards each role against the
background it will actually sit on.

Nothing is written until Enter: the working copy lives in memory, Esc
discards it. Saving stores per-mode overrides in
~/.laintas/theme_custom.json through terminal_theme.save_custom.
"""
from __future__ import annotations

import colorsys
import copy

import terminal_theme

# (label, hex) backgrounds the preview can simulate.
SIM_BACKGROUNDS = (
    ("Dark #0D1117", "#0d1117"),
    ("Dimmed #22272E", "#22272e"),
    ("Campbell #0C0C0C", "#0c0c0c"),
    ("Solarized #002B36", "#002b36"),
    ("Light grey #F6F8FA", "#f6f8fa"),
    ("White #FFFFFF", "#ffffff"),
)

# role -> (Chinese label, where it shows up)
ROLE_LABELS = {
    "body": ("Body", "Body text · plain output"),
    "heading": ("Heading", "Markdown headings"),
    "muted": ("Secondary", "Command notes · secondary lines"),
    "subtle": ("Tertiary", "Status bar secondary info"),
    "faint": ("Faintest", "Rules · counters · separators"),
    "accent": ("Accent", "Active markers · emphasis"),
    "accent_bright": ("Bright green", "Prompt caret · ready state"),
    "success": ("Success", "Success · diff additions"),
    "warning": ("Warning", "Warnings · approvals"),
    "error": ("Error", "Errors · diff deletions"),
    "info": ("Info", "Info status"),
    "link": ("Link", "Links · clickable items"),
    "agent_ui": ("Agent", "Agent names and status"),
    "code": ("Code", "Code keywords"),
    "plate_bg": ("Plate bg", "Code block · menu background"),
    "plate_fg": ("Plate text", "Text on a plate"),
    "selected_bg": ("Selected bg", "Menu current row background"),
    "selected_fg": ("Selected text", "Menu current row text"),
    "menu_meta": ("Menu meta", "Menu right-side notes"),
}

GLOBAL_ROW = "__global__"
ROWS = (GLOBAL_ROW,) + terminal_theme.TUI_ROLES

# Where an empty (follow-the-terminal) role starts when first pinned.
_PIN_START = {"dark": "#e6edf3", "light": "#24292f"}

# Background roles and the text role they must stay readable against.
_PAIR_TEXT = {"plate_bg": "plate_fg", "selected_bg": "selected_fg"}


def _lightness(hexcode: str) -> float:
    red, green, blue = (int(hexcode[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(red, green, blue)[1]


class ThemeEditor:
    """Working state for one TUI session (kept UI-free for testing)."""

    def __init__(self, start_mode: str | None = None):
        mode = start_mode or terminal_theme.active()
        self.mode = mode if mode in ("dark", "light") else "dark"
        saved = terminal_theme.load_custom()
        self.entries = {
            m: copy.deepcopy(saved.get(m) or {}) for m in ("dark", "light")}
        self.selected = 0
        self.sim_index = 0 if self.mode == "dark" else 4
        self.dirty = False

    # -- palette ------------------------------------------------------
    def entry(self) -> dict:
        return self.entries[self.mode]

    def palette(self) -> dict:
        """Effective palette for the mode being edited, working copy applied."""
        base = terminal_theme.PALETTES[self.mode]
        entry = self.entry()
        factor = entry.get("global", 1.0)
        out = {}
        for role, value in base.items():
            if value and factor != 1.0:
                value = terminal_theme.scale_brightness(value, factor)
            out[role] = value
        for role, value in (entry.get("roles") or {}).items():
            if role in out:
                out[role] = value
        return out

    def value(self, row: str) -> str:
        """Current effective value of a row: a hex, "" (follow terminal)."""
        if row == GLOBAL_ROW:
            return ""
        return self.palette()[row]

    def factor(self) -> float:
        return float(self.entry().get("global", 1.0))

    # -- editing --------------------------------------------------------
    def adjust(self, step: float) -> None:
        """Scale the selected row's brightness by step (1.05 = +5%)."""
        row = ROWS[self.selected]
        entry = self.entry()
        if row == GLOBAL_ROW:
            factor = min(1.6, max(0.4, self.factor() * step))
            if factor != self.factor():
                entry["global"] = round(factor, 3)
                self.dirty = True
            return
        current = self.value(row)
        roles = entry.setdefault("roles", {})
        if not current:
            if step > 1.0:
                roles[row] = _PIN_START[self.mode]
                self.dirty = True
            return
        roles[row] = terminal_theme.scale_brightness(current, step)
        self.dirty = True

    def reset_row(self) -> None:
        row = ROWS[self.selected]
        entry = self.entry()
        if row == GLOBAL_ROW:
            if "global" in entry:
                del entry["global"]
                self.dirty = True
            return
        roles = entry.get("roles") or {}
        if row in roles:
            del roles[row]
            self.dirty = True

    def reset_all(self) -> None:
        if self.entry():
            self.entries[self.mode] = {}
            self.dirty = True

    def move(self, delta: int) -> None:
        self.selected = (self.selected + delta) % len(ROWS)

    def cycle_background(self) -> None:
        self.sim_index = (self.sim_index + 1) % len(SIM_BACKGROUNDS)

    def toggle_mode(self) -> None:
        self.mode = "light" if self.mode == "dark" else "dark"
        self.sim_index = 0 if self.mode == "dark" else 4

    def sim_background(self) -> str:
        return SIM_BACKGROUNDS[self.sim_index][1]

    def contrast_note(self, row: str) -> tuple[float | None, bool]:
        """(ratio, ok) for a row against what it will sit on."""
        if row == GLOBAL_ROW:
            return None, True
        pal = self.palette()
        if row in _PAIR_TEXT:
            ratio = terminal_theme.contrast_ratio(pal[_PAIR_TEXT[row]], pal[row])
            return ratio, ratio >= 4.5
        value = pal[row]
        if not value:
            return None, True
        ratio = terminal_theme.contrast_ratio(value, self.sim_background())
        return ratio, ratio >= 3.0

    def save(self) -> bool:
        data = terminal_theme.load_custom()
        for mode, entry in self.entries.items():
            clean = {}
            if entry.get("global") not in (None, 1.0):
                clean["global"] = entry["global"]
            roles = {k: v for k, v in (entry.get("roles") or {}).items() if v}
            if roles:
                clean["roles"] = roles
            if clean:
                data[mode] = clean
            else:
                data.pop(mode, None)
        terminal_theme.save_custom(data)
        self.dirty = False
        return True


def _bar(value: str, factor: float | None = None) -> str:
    if factor is not None:
        filled = round((factor - 0.4) / 1.2 * 10)
    elif value:
        filled = round(_lightness(value) * 10)
    else:
        return "Follow terminal"
    return "─" * max(0, min(10, filled)) + "●" + "─" * max(0, 9 - min(10, filled))


def run_theme_tui(start_mode: str | None = None) -> bool:
    """Open the editor; True when the user saved with Enter.

    Rendering note: there is deliberately no DynamicStyle and no style
    classes for colors. Every fragment carries a literal style string
    computed from the working palette, so prompt_toolkit's cell diffing
    only rewrites the cells that actually changed - a rebuilt Style dict
    made every keypress repaint the whole screen (visible flicker).
    """
    from prompt_toolkit.application import Application
    from prompt_toolkit.formatted_text import FormattedText
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import HSplit, Layout, VSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.styles import Style

    ed = ThemeEditor(start_mode)

    def _style(fg: str = "", bg: str = "", bold: bool = False,
               reverse: bool = False) -> str:
        parts = []
        if bg:
            parts.append(f"bg:{bg}")
        if fg:
            parts.append(fg)
        if bold:
            parts.append("bold")
        if reverse:
            parts.append("reverse")
        return " ".join(parts)

    def _pad(fragments, width: int, bg: str):
        """Pad a line to a fixed cell width with bg-styled spaces.

        Keeps every line's length constant across keypresses (the marker
        slot included), so selection moves never shift other cells.
        """
        used = 0
        for _, text in fragments:
            used += sum(2 if ord(ch) > 0x2E7F else 1 for ch in text)
        if used < width:
            fragments = fragments + [(_style(bg=bg), " " * (width - used))]
        return fragments

    def _frame():
        """(palette, sim bg, representative fg for follow-terminal roles)."""
        pal = ed.palette()
        bg = ed.sim_background()
        dark_sim = _lightness(bg) < 0.5
        # An unpinned body/heading renders in the terminal's own color,
        # which the simulation cannot know; a mid representative tone is
        # used so pinning or adjusting the role is visible in the preview
        # (the pin start #e6edf3 would otherwise equal the old fallback
        # and look like nothing changed).
        rep = "#aeb9c2" if dark_sim else "#454f59"
        return pal, bg, rep

    def list_text():
        pal, bg, _rep = _frame()
        dim = _style(pal["subtle"], bg)
        lines = []
        for i, row in enumerate(ROWS):
            sel = i == ed.selected
            base = _style(bg=bg, bold=sel, reverse=sel)
            mark = ">" if sel else " "
            if row == GLOBAL_ROW:
                label, where = "Global", "Scales every role together"
                shown = f"{ed.factor():.2f}x"
                bar = _bar("", ed.factor())
            else:
                label, where = ROLE_LABELS[row]
                shown = pal[row] or "Follow terminal"
                bar = _bar(pal[row]) if pal[row] else "-" * 11
            ratio, ok = ed.contrast_note(row)
            note = "" if ratio is None else f" {ratio:.1f}:1" + ("" if ok else " ⚠")
            if sel:
                lines.append(("[SetCursorPosition]", ""))
            lines.extend(_pad([(base, f"{mark} {label:<12} {bar} {shown}{note}")],
                              46, bg))
            lines.append(("", "\n"))
            lines.extend(_pad([(base if sel else dim, f"    {where}")], 46, bg))
            lines.append(("", "\n"))
        return FormattedText(lines)

    # Each preview line: (fragments, roles it uses)
    def preview_lines():
        pal, bg, rep = _frame()

        def fg(role: str) -> str:
            return pal[role] or rep

        body = _style(fg("body"), bg)
        lines = [
            ([(_style(fg("heading"), bg, bold=True), "## Fixed the sign-in issue")],
             {"heading"}),
            ([(body, "Body sentence with a path "),
              (_style(pal["menu_fg"], bg), "~/project/app.py"),
              (body, " and code "),
              (_style(pal["code"], bg), "config.json")], {"body", "code"}),
            ([(_style(pal["plate_fg"], pal["plate_bg"]), " ● shell  ls -la · exit 0 · 1.2s ")],
             {"plate_bg", "plate_fg"}),
            ([(_style(pal["muted"], bg), "Reading session history...")], {"muted"}),
            ([(_style(pal["subtle"], bg), "12k tokens used · context 34%")], {"subtle"}),
            ([(_style(pal["faint"], bg), "------ rule · round 3 ------")], {"faint"}),
            ([(_style(pal["warning"], bg, bold=True), "⚠ APPROVAL REQUIRED"),
              (body, " needs your confirmation")], {"warning", "body"}),
            ([(_style(pal["success"], bg), "+ one added line of code")], {"success"}),
            ([(_style(pal["error"], bg), "- one deleted line of code")], {"error"}),
            ([(_style(pal["agent_ui"], bg), "◆ primary agent working"),
              (_style(pal["info"], bg), " · info status"),
              (_style(pal["link"], bg), " · docs link")], {"agent_ui", "info", "link"}),
            ([(_style(pal["menu_fg"], pal["plate_bg"]), " /model   Switch model ")],
             {"plate_bg", "body"}),
            ([(_style(pal["selected_fg"], pal["selected_bg"], bold=True),
              " /theme   Adjust theme ")], {"selected_bg", "selected_fg"}),
            ([(_style(pal["menu_meta"], pal["plate_bg"]), " /help    All commands ")],
             {"menu_meta"}),
            ([(_style(pal["accent_bright"], bg), "L> 2"),
              (body, " | primary | "),
              (_style(pal["success"], bg), "ACT"),
              (_style(pal["muted"], bg), " deepseek-v4.1-flash")],
             {"accent_bright", "success", "muted"}),
        ]
        row = ROWS[ed.selected]
        marker = _style(pal["warning"], bg, bold=True)
        out = []
        for fragments, roles in lines:
            frags = list(fragments)
            hit = row == GLOBAL_ROW or row in roles
            frags.append((marker, " ◀" if hit else "  "))
            out.extend(_pad(frags, 100, bg))
            out.append(("", "\n"))
        label, _hexv = SIM_BACKGROUNDS[ed.sim_index]
        out.extend(_pad([(_style(pal["subtle"], bg),
                          f"Background: {label} (B to switch) · Editing: {ed.mode} (M to switch)")],
                        100, bg))
        out.append(("", "\n"))
        # Selected-role sample: a solid swatch plus a sample sentence, so
        # an adjustment always has one unmissable place to look.
        if row == GLOBAL_ROW:
            sample = [(body, f"Global brightness {ed.factor():.2f}x - every role scales together")]
        else:
            name = ROLE_LABELS[row][0]
            value = pal[row]
            if row in _PAIR_TEXT:
                swatch = _style(pal[_PAIR_TEXT[row]], value, bold=True)
                sample = [(swatch, "  Sample text on this background  "),
                          (body, f"  {name} {value}")]
            elif value:
                sample = [(_style(value, bg, bold=True), "██████"),
                          (_style(value, bg), f"  {name} sample sentence {value}")]
            else:
                sample = [(_style(rep, bg, bold=True), "██████"),
                          (_style(rep, bg), f"  {name} follows your terminal - press Right to pin a color")]
        out.extend(_pad(sample, 100, bg))
        out.append(("", "\n"))
        ratio, ok = ed.contrast_note(row)
        if ratio is not None:
            name = "Global" if row == GLOBAL_ROW else ROLE_LABELS[row][0]
            out.extend(_pad([(_style(pal["success"] if ok else pal["error"], bg, bold=not ok),
                              f"{name} contrast {ratio:.1f}:1" + ("" if ok else " - too low to read"))],
                            100, bg))
        return FormattedText(out)

    def header_text():
        pal, bg, rep = _frame()
        state = "Unsaved changes" if ed.dirty else "No changes"
        text = f" /theme editor · preset {ed.mode} · {state} "
        return FormattedText(_pad(
            [(_style(pal["heading"] or pal["plate_fg"], bg, bold=True), text)], 146, bg))

    def footer_text():
        pal, bg, _rep = _frame()
        text = (" Up/Down Select · Left/Right Brightness +/-10% · ,/. Fine +/-2% · B Background · M Dark/Light"
                " · R Reset row · Shift+R Reset all · Enter Save & apply · Esc Discard ")
        return FormattedText(_pad([(_style(pal["muted"], bg), text)], 146, bg))

    kb = KeyBindings()

    @kb.add("up")
    def _up(event):
        ed.move(-1)

    @kb.add("down")
    def _down(event):
        ed.move(1)

    @kb.add("left")
    def _left(event):
        ed.adjust(0.90)

    @kb.add("right")
    def _right(event):
        ed.adjust(1.10)

    @kb.add(",")
    def _fine_down(event):
        ed.adjust(0.98)

    @kb.add(".")
    def _fine_up(event):
        ed.adjust(1.02)

    @kb.add("b")
    def _bg(event):
        ed.cycle_background()

    @kb.add("m")
    def _mode(event):
        ed.toggle_mode()

    @kb.add("r")
    def _reset(event):
        ed.reset_row()

    @kb.add("R")
    def _reset_all(event):
        ed.reset_all()

    @kb.add("enter")
    def _save(event):
        ed.save()
        event.app.exit(result=True)

    @kb.add("escape")
    @kb.add("q")
    def _quit(event):
        event.app.exit(result=False)

    @kb.add("c-c")
    def _ctrl_c(event):
        event.app.exit(result=False)

    layout = Layout(HSplit([
        Window(FormattedTextControl(header_text), height=1),
        VSplit([
            Window(FormattedTextControl(list_text, focusable=True, show_cursor=False),
                   width=46),
            Window(FormattedTextControl(preview_lines)),
        ]),
        Window(FormattedTextControl(footer_text), height=1),
    ]))
    app = Application(
        layout=layout, key_bindings=kb, full_screen=True,
        style=Style.from_dict({}))
    result = app.run()
    return bool(result)
