"""Full-screen /theme editor: tune every UI role with live preview.

The left pane groups every semantic role from ``terminal_theme`` by UI
surface (General & Markdown, Tools & Diffs, Status & Semantics, Prompt &
Menu, Plates & Selection), plus top-level controls for Global brightness,
built-in Presets, and active CLI theme mode (auto/dark/light/mono).

Every color role supports four editing controls:
- Brightness: Left/Right (+/-8%) and ,/. (+/-2% fine)
- Hue & Saturation: [/] (hue +/-15 deg) and -/+ (saturation +/-10%)
- Direct #Hex input: press # (or e) to type #RRGGBB / #RGB (or "auto" to unpin)
- Quick Swatch Picker: press Space (or p) to browse 24 curated colors live

The right pane renders a miniature of the real CLI — Markdown, fenced code
blocks, multi-color tool call rows (green dot + green tool name + muted
args on tool_bg), inline +/- diffs, thinking shimmer, divider rules,
download progress, approvals, slash menu, and prompt/status bar — using
the working palette, with ``◀`` markers showing every line affected by the
selected role.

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

# 24 curated terminal-friendly colors (2 rows x 12 cols in the swatch picker).
COLOR_SWATCHES: tuple[tuple[str, str], ...] = (
    # Row 1: vivid accents & semantics
    ("Classic green", "#2ea043"),
    ("Accent green", "#3fb950"),
    ("Bright green", "#4ade80"),
    ("Emerald", "#34d399"),
    ("Teal", "#2dd4bf"),
    ("Cyan", "#79d8e0"),
    ("Sky", "#38bdf8"),
    ("Blue", "#58a6ff"),
    ("Indigo", "#7aa2f7"),
    ("Violet", "#a78bfa"),
    ("Lavender", "#d2a8ff"),
    ("Rose", "#fb7185"),
    # Row 2: warm semantics, neutrals & surfaces
    ("Classic red", "#f85149"),
    ("Soft red", "#ff7b72"),
    ("Orange", "#ffa657"),
    ("Amber", "#e3b341"),
    ("Gold", "#fbbf24"),
    ("Light text", "#e6edf3"),
    ("Menu grey", "#c9d1d9"),
    ("Muted grey", "#8b949e"),
    ("Subtle grey", "#6e7681"),
    ("Rule grey", "#30363d"),
    ("Dark plate", "#161b22"),
    ("Dark select", "#21262d"),
)

# role -> (Short label, where it shows up)
ROLE_LABELS: dict[str, tuple[str, str]] = {
    # General & Markdown
    "body": ("Body", "Plain text & Markdown prose"),
    "heading": ("Heading", "Markdown headings (# .. ######)"),
    "path": ("Path", "File paths & locations"),
    "code": ("Code", "Inline code & code tokens"),
    "md_quote": ("Blockquote", "Markdown > quote blocks"),
    "muted": ("Secondary", "Tool args/meta, notes & elapsed time"),
    "subtle": ("Tertiary", "Subtle labels & secondary chrome"),
    "rule": ("Rule", "Horizontal divider lines & borders"),
    # Tools & Diffs
    "tool_name": ("Tool name", "Tool call names & Read group labels"),
    "tool_bg": ("Tool bg", "Tool row & inline diff background"),
    "diff_add": ("Diff +", "Added lines (+) in inline & approval diffs"),
    "diff_del": ("Diff -", "Deleted lines (-) in inline & approval diffs"),
    "diff_hunk": ("Diff @@", "Hunk headers (@@) in approval diffs"),
    "shimmer": ("Spinner", "Relay spinner & Thinking shimmer wave"),
    # Status & Semantics
    "accent": ("Accent", "Primary active markers & progress bar"),
    "accent_bright": ("Bright green", "Prompt caret, ACT badge & L> green"),
    "accent_dim": ("Gutter", "Prompt left bar & focused panel border"),
    "success": ("Success", "Green status dots & completion states"),
    "warning": ("Warning", "Warnings, approvals & PLAN mode"),
    "error": ("Error", "Errors, failed dots & destructive ops"),
    "info": ("Info", "Info notices & preview titles"),
    "link": ("Link", "Links, URLs & folder highlights"),
    "agent": ("Agent", "Agent names, badges & orchestration"),
    # Prompt & Menu
    "logo_accent": ("Logo >", "Red '>' accent in the L> mark"),
    "menu_fg": ("Menu text", "Slash menu, dialog & toolbar text"),
    "menu_meta": ("Menu meta", "Slash menu right-side descriptions"),
    "chrome_subtle": ("Bar sep", "Status bar & rprompt separators"),
    "track": ("Track", "Download rail track & faint chrome"),
    # Plates & Selection
    "plate_bg": ("Plate bg", "Code block, slash menu & header bg"),
    "plate_fg": ("Plate text", "Code block & plate foreground text"),
    "selected_bg": ("Select bg", "Highlighted menu & list row bg"),
    "selected_fg": ("Select text", "Highlighted menu & list row text"),
}

GLOBAL_ROW = "__global__"
PRESET_ROW = "__preset__"
MODE_ROW = "__mode__"

TOP_ROWS = (GLOBAL_ROW, PRESET_ROW, MODE_ROW)
ROWS = TOP_ROWS + terminal_theme.TUI_ROLES

# Roles that may remain unpinned ("") to follow the terminal foreground.
_PINNABLE_ROLES = frozenset({"body", "heading"})

# Where an empty (follow-the-terminal) role starts when first pinned.
_PIN_START = {"dark": "#e6edf3", "light": "#24292f"}

# Background roles and the text role they must stay readable against.
_PAIR_TEXT = {
    "plate_bg": "plate_fg",
    "selected_bg": "selected_fg",
    "tool_bg": "tool_name",
}

# Module-level handoff for `_cmd_theme` so `run_theme_tui() -> bool` keeps its
# stable signature while still letting the user change auto/dark/light/mono
# inside the TUI.
_initial_theme_setting: str = "auto"
_saved_theme_setting: str | None = None


def set_initial_theme_setting(setting: str) -> None:
    global _initial_theme_setting, _saved_theme_setting
    normalized = str(setting or "auto").strip().lower()
    _initial_theme_setting = (
        normalized if normalized in terminal_theme.THEMES else "auto"
    )
    _saved_theme_setting = None


def take_saved_theme_setting() -> str | None:
    global _saved_theme_setting
    val, _saved_theme_setting = _saved_theme_setting, None
    return val


def _lightness(hexcode: str) -> float:
    red, green, blue = (int(hexcode[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(red, green, blue)[1]


def _color_distance(hex_a: str, hex_b: str) -> float:
    ra, ga, ba = (int(hex_a[i:i + 2], 16) for i in (1, 3, 5))
    rb, gb, bb = (int(hex_b[i:i + 2], 16) for i in (1, 3, 5))
    return ((ra - rb) ** 2 + (ga - gb) ** 2 + (ba - bb) ** 2) ** 0.5


def _group_start_indices() -> tuple[int, ...]:
    """Row indices (into ROWS) where each visual group starts."""
    starts = [0]
    offset = len(TOP_ROWS)
    for _name, roles in terminal_theme.ROLE_GROUPS:
        starts.append(offset)
        offset += len(roles)
    return tuple(starts)


_GROUP_STARTS = _group_start_indices()


class ThemeEditor:
    """Working state for one TUI session (kept UI-free for testing)."""

    def __init__(self, start_mode: str | None = None,
                 theme_setting: str | None = None):
        global _initial_theme_setting
        mode = start_mode or terminal_theme.active()
        self.mode = mode if mode in ("dark", "light") else "dark"
        if theme_setting is None:
            setting = _initial_theme_setting
            _initial_theme_setting = "auto"
        else:
            setting = theme_setting
        self.theme_setting = (
            setting if setting in terminal_theme.THEMES else "auto"
        )
        self._initial_setting = self.theme_setting
        saved = terminal_theme.load_custom()
        self.entries = {
            m: copy.deepcopy(saved.get(m) or {}) for m in ("dark", "light")
        }
        self.selected = 0
        self.sim_index = 0 if self.mode == "dark" else 4
        self.dirty = False
        # Sub-editor state: None | "hex" | "swatch"
        self.input_mode: str | None = None
        self.hex_buffer: str = ""
        self.hex_error: str = ""
        self.swatch_index: int = 0
        self._swatch_backup: tuple[str, str | None] | None = None

    # -- palette ------------------------------------------------------
    def entry(self) -> dict:
        return self.entries[self.mode]

    def preset(self) -> str:
        name = self.entry().get("preset")
        return name if name in terminal_theme.PRESETS else "classic"

    def palette(self) -> dict:
        """Effective palette for the mode being edited, working copy applied."""
        base = dict(terminal_theme.PALETTES[self.mode])
        entry = self.entry()
        preset_name = entry.get("preset")
        if preset_name in terminal_theme.PRESETS:
            base.update(terminal_theme.PRESETS[preset_name].get(self.mode) or {})
        factor = entry.get("global", 1.0)
        out = {}
        for role, value in base.items():
            if value and factor != 1.0:
                value = terminal_theme.scale_brightness(value, factor)
            out[role] = value
        explicit = entry.get("roles") or {}
        for role, value in explicit.items():
            if role in out:
                out[role] = value
        for alias, primary in terminal_theme._ROLE_ALIASES.items():
            if alias not in explicit and primary in explicit and alias in out:
                out[alias] = explicit[primary]
        return out

    def value(self, row: str) -> str:
        """Current effective value of a row: a hex or "" (follow terminal)."""
        if row in TOP_ROWS:
            return ""
        return self.palette()[row]

    def factor(self) -> float:
        return float(self.entry().get("global", 1.0))

    def is_role_row(self, row: str | None = None) -> bool:
        target = ROWS[self.selected] if row is None else row
        return target not in TOP_ROWS

    # -- editing --------------------------------------------------------
    def adjust(self, step: float) -> None:
        """Scale the selected row's brightness, or step preset/mode rows."""
        row = ROWS[self.selected]
        if row == PRESET_ROW:
            self.cycle_preset(1 if step >= 1.0 else -1)
            return
        if row == MODE_ROW:
            self.cycle_theme_setting(1 if step >= 1.0 else -1)
            return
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

    def adjust_hue(self, degrees: float) -> None:
        """Rotate hue of the selected role by ``degrees``."""
        row = ROWS[self.selected]
        if row in TOP_ROWS:
            return
        current = self.value(row)
        roles = self.entry().setdefault("roles", {})
        if not current:
            current = _PIN_START[self.mode]
        roles[row] = terminal_theme.shift_hue(current, degrees)
        self.dirty = True

    def adjust_saturation(self, delta: float) -> None:
        """Adjust saturation of the selected role by ``delta`` (-1..+1)."""
        row = ROWS[self.selected]
        if row in TOP_ROWS:
            return
        current = self.value(row)
        roles = self.entry().setdefault("roles", {})
        if not current:
            current = _PIN_START[self.mode]
        roles[row] = terminal_theme.scale_saturation(current, delta)
        self.dirty = True

    def set_role_hex(self, raw_value: str) -> tuple[bool, str]:
        """Set the selected role to an explicit hex, or unpin with 'auto'/'-'."""
        row = ROWS[self.selected]
        if row in TOP_ROWS:
            return False, "Select a color role first"
        text = str(raw_value or "").strip().lower()
        roles = self.entry().setdefault("roles", {})
        if text in ("", "auto", "clear", "follow", "-"):
            if row in _PINNABLE_ROLES:
                roles.pop(row, None)
                self.dirty = True
                return True, ""
            return False, "Enter a #RRGGBB or #RGB color"
        normalized = terminal_theme.normalize_hex(text)
        if not normalized:
            return False, "Invalid hex (use #RRGGBB or #RGB)"
        roles[row] = normalized
        self.dirty = True
        return True, ""

    # -- inline #Hex sub-editor -----------------------------------------
    def begin_hex_edit(self) -> bool:
        row = ROWS[self.selected]
        if row in TOP_ROWS:
            return False
        self.input_mode = "hex"
        self.hex_buffer = self.value(row) or "#"
        self.hex_error = ""
        return True

    def hex_type(self, ch: str) -> None:
        if self.input_mode != "hex":
            return
        if len(self.hex_buffer) >= 12:
            return
        self.hex_buffer += ch
        self.hex_error = ""

    def hex_backspace(self) -> None:
        if self.input_mode != "hex":
            return
        if self.hex_buffer:
            self.hex_buffer = self.hex_buffer[:-1]
            self.hex_error = ""

    def commit_hex_edit(self) -> bool:
        if self.input_mode != "hex":
            return False
        ok, err = self.set_role_hex(self.hex_buffer)
        if not ok:
            self.hex_error = err
            return False
        self.input_mode = None
        self.hex_buffer = ""
        self.hex_error = ""
        return True

    # -- inline Swatch Picker sub-editor --------------------------------
    def begin_swatch_pick(self) -> bool:
        row = ROWS[self.selected]
        if row in TOP_ROWS:
            return False
        roles = self.entry().get("roles") or {}
        prev = roles.get(row)
        self._swatch_backup = (row, prev)
        current = self.value(row) or _PIN_START[self.mode]
        self.swatch_index = min(
            range(len(COLOR_SWATCHES)),
            key=lambda i: _color_distance(current, COLOR_SWATCHES[i][1]),
        )
        self.input_mode = "swatch"
        return True

    def move_swatch(self, delta: int) -> None:
        if self.input_mode != "swatch":
            return
        self.swatch_index = (self.swatch_index + delta) % len(COLOR_SWATCHES)
        row = ROWS[self.selected]
        self.entry().setdefault("roles", {})[row] = COLOR_SWATCHES[self.swatch_index][1]
        self.dirty = True

    def commit_swatch_pick(self) -> bool:
        if self.input_mode != "swatch":
            return False
        row = ROWS[self.selected]
        self.entry().setdefault("roles", {})[row] = COLOR_SWATCHES[self.swatch_index][1]
        self._swatch_backup = None
        self.input_mode = None
        self.dirty = True
        return True

    def cancel_submode(self) -> bool:
        if self.input_mode == "swatch" and self._swatch_backup is not None:
            row, prev = self._swatch_backup
            roles = self.entry().setdefault("roles", {})
            if prev is None:
                roles.pop(row, None)
            else:
                roles[row] = prev
            self._swatch_backup = None
            self.input_mode = None
            return True
        if self.input_mode == "hex":
            self.input_mode = None
            self.hex_buffer = ""
            self.hex_error = ""
            return True
        return False

    # -- preset, mode & resets ------------------------------------------
    def cycle_preset(self, delta: int = 1) -> None:
        names = terminal_theme.PRESET_NAMES
        cur = self.preset()
        idx = (names.index(cur) + delta) % len(names)
        nxt = names[idx]
        entry = self.entry()
        if nxt == "classic":
            entry.pop("preset", None)
        else:
            entry["preset"] = nxt
        # Clear stale per-role overrides when switching presets so the preset
        # shows cleanly immediately.
        entry.pop("roles", None)
        self.dirty = True

    def cycle_theme_setting(self, delta: int = 1) -> None:
        themes = terminal_theme.THEMES
        idx = (themes.index(self.theme_setting) + delta) % len(themes)
        self.theme_setting = themes[idx]
        if self.theme_setting in ("dark", "light") and self.mode != self.theme_setting:
            self.mode = self.theme_setting
            self.sim_index = 0 if self.mode == "dark" else 4
        self.dirty = True

    def reset_row(self) -> None:
        row = ROWS[self.selected]
        entry = self.entry()
        if row == GLOBAL_ROW:
            if "global" in entry:
                del entry["global"]
                self.dirty = True
            return
        if row == PRESET_ROW:
            if "preset" in entry:
                del entry["preset"]
                self.dirty = True
            return
        if row == MODE_ROW:
            if self.theme_setting != "auto":
                self.theme_setting = "auto"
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

    def next_group(self, delta: int = 1) -> None:
        if delta > 0:
            for start in _GROUP_STARTS:
                if start > self.selected:
                    self.selected = start
                    return
            self.selected = _GROUP_STARTS[0]
        else:
            for start in reversed(_GROUP_STARTS):
                if start < self.selected:
                    self.selected = start
                    return
            self.selected = _GROUP_STARTS[-1]

    def cycle_background(self) -> None:
        self.sim_index = (self.sim_index + 1) % len(SIM_BACKGROUNDS)

    def toggle_mode(self) -> None:
        self.mode = "light" if self.mode == "dark" else "dark"
        self.sim_index = 0 if self.mode == "dark" else 4

    def sim_background(self) -> str:
        return SIM_BACKGROUNDS[self.sim_index][1]

    def contrast_note(self, row: str) -> tuple[float | None, bool]:
        """(ratio, ok) for a row against what it will sit on."""
        if row in TOP_ROWS:
            return None, True
        pal = self.palette()
        if row in _PAIR_TEXT:
            ratio = terminal_theme.contrast_ratio(pal[_PAIR_TEXT[row]], pal[row])
            return ratio, ratio >= 4.5
        value = pal[row]
        if not value:
            return None, True
        if row in ("tool_name", "diff_add", "diff_del"):
            bg = pal["tool_bg"]
        elif row == "plate_fg":
            bg = pal["plate_bg"]
        elif row == "selected_fg":
            bg = pal["selected_bg"]
        elif row == "menu_meta":
            bg = pal["plate_bg"]
        else:
            bg = self.sim_background()
        ratio = terminal_theme.contrast_ratio(value, bg)
        return ratio, ratio >= 3.0

    def save(self) -> bool:
        global _saved_theme_setting
        data = terminal_theme.load_custom()
        for mode, entry in self.entries.items():
            clean = {}
            if entry.get("global") not in (None, 1.0):
                clean["global"] = entry["global"]
            preset = entry.get("preset")
            if preset and preset in terminal_theme.PRESETS and preset != "classic":
                clean["preset"] = preset
            roles = {k: v for k, v in (entry.get("roles") or {}).items() if v}
            if roles:
                clean["roles"] = roles
            if clean:
                data[mode] = clean
            else:
                data.pop(mode, None)
        terminal_theme.save_custom(data)
        if self.theme_setting != self._initial_setting:
            _saved_theme_setting = self.theme_setting
        self.dirty = False
        return True


def _bar(value: str, factor: float | None = None) -> str:
    if factor is not None:
        filled = round((factor - 0.4) / 1.2 * 8)
    elif value:
        filled = round(_lightness(value) * 8)
    else:
        return "Follow   "
    pos = max(0, min(8, filled))
    return "─" * pos + "●" + "─" * (8 - pos)


def _format_hsl(hexcode: str) -> str:
    if not hexcode:
        return "Follow terminal"
    h, l, s = terminal_theme.hex_to_hls(hexcode)
    return f"H:{round(h * 360):3d}° S:{round(s * 100):3d}% L:{round(l * 100):3d}%"


def _list_header_before(index: int) -> str | None:
    """Return the group title to draw immediately before ROWS[index], or None."""
    if index == 0:
        return "Overview"
    offset = len(TOP_ROWS)
    for title, roles in terminal_theme.ROLE_GROUPS:
        if index == offset:
            return title
        offset += len(roles)
    return None


def list_line_for_row(row_index: int) -> int:
    """Exact 0-based line index of ROWS[row_index] inside the left list pane."""
    line = 0
    for i in range(row_index + 1):
        if _list_header_before(i) is not None:
            line += 1
        if i == row_index:
            return line
        line += 2
    return line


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

    LIST_W = 48
    PREV_W = 98
    TOTAL_W = LIST_W + PREV_W

    def _style(fg: str = "", bg: str = "", bold: bool = False,
               reverse: bool = False, italic: bool = False) -> str:
        parts = []
        if bg:
            parts.append(f"bg:{bg}")
        if fg:
            parts.append(fg)
        if bold:
            parts.append("bold")
        if italic:
            parts.append("italic")
        if reverse:
            parts.append("reverse")
        return " ".join(parts)

    def _pad(fragments, width: int, bg: str):
        """Pad a line to a fixed cell width with bg-styled spaces."""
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
        rep = "#aeb9c2" if dark_sim else "#454f59"
        return pal, bg, rep

    def list_text():
        pal, bg, _rep = _frame()
        dim = _style(pal["subtle"], bg)
        hdr_style = _style(pal["accent"], bg, bold=True)
        lines = []
        for i, row in enumerate(ROWS):
            sel = i == ed.selected
            group_hdr = _list_header_before(i)
            if group_hdr is not None:
                if sel and i == 0:
                    lines.append(("[SetCursorPosition]", ""))
                lines.extend(_pad([(hdr_style, f"── {group_hdr} ──")], LIST_W, bg))
                lines.append(("", "\n"))
            base = _style(bg=bg, bold=sel, reverse=sel)
            mark = ">" if sel else " "
            if sel and i != 0:
                lines.append(("[SetCursorPosition]", ""))
            if row == GLOBAL_ROW:
                label, where = "Global", "Scale every role's brightness"
                shown = f"{ed.factor():.2f}x"
                bar = _bar("", ed.factor())
                row_frags = [(base, f"{mark} {label:<11} {bar} {shown}")]
            elif row == PRESET_ROW:
                label, where = "Preset", "Left/Right or P to switch preset"
                shown = ed.preset()
                row_frags = [(base, f"{mark} {label:<11} [{shown}]")]
            elif row == MODE_ROW:
                label, where = "Theme mode", "Left/Right or T: auto/dark/light/mono"
                shown = ed.theme_setting
                row_frags = [(base, f"{mark} {label:<11} [{shown}]")]
            else:
                label, where = ROLE_LABELS[row]
                val = pal[row]
                shown = val or "Follow"
                bar = _bar(val)
                ratio, ok = ed.contrast_note(row)
                note = "" if ratio is None else f" {ratio:.1f}" + ("" if ok else "⚠")
                swatch_style = _style(val, bg) if val else dim
                swatch = "■" if val else "·"
                if sel:
                    row_frags = [
                        (base, f"{mark}"),
                        (swatch_style, swatch),
                        (base, f" {label:<11} {bar} {shown:<7}{note}"),
                    ]
                else:
                    row_frags = [
                        (base, f"{mark}"),
                        (swatch_style, swatch),
                        (base, f" {label:<11} {bar} {shown:<7}"),
                        (_style(pal["success"] if ok else pal["error"], bg), note),
                    ]
            lines.extend(_pad(row_frags, LIST_W, bg))
            lines.append(("", "\n"))
            lines.extend(_pad([(base if sel else dim, f"    {where}")], LIST_W, bg))
            lines.append(("", "\n"))
        return FormattedText(lines)

    # Each preview line: (fragments, roles it uses)
    def preview_lines():
        pal, bg, rep = _frame()

        def fg(role: str) -> str:
            return pal[role] or rep

        body = _style(fg("body"), bg)
        tbg = pal["tool_bg"]
        pbg = pal["plate_bg"]
        sbg = pal["selected_bg"]

        # Live shimmer preview using the working `shimmer` color.
        shim_base, shim_grad = terminal_theme.shimmer_gradient(
            ed.mode, base_hex=pal["shimmer"])
        shim_frags = [(_style(pal["shimmer"], bg, bold=True), "⠋ ")]
        shim_word = "Thinking…"
        for idx, ch in enumerate(shim_word):
            c = shim_grad[idx % len(shim_grad)] if shim_grad else pal["shimmer"]
            shim_frags.append((_style(c, bg, bold=(2 <= idx <= 5)), ch))
        shim_frags.append((_style(pal["muted"], bg), " 1.8s · gpt-5 · ACT"))

        lines = [
            # Markdown & Prose
            ([(_style(fg("heading"), bg, bold=True), "## Fixed the sign-in issue")],
             {"heading"}),
            ([(body, "Body text "),
              (_style(pal["path"], bg), "~/project/app.py"),
              (body, " and "),
              (_style(pal["code"], bg), "`config.json`")],
             {"body", "path", "code"}),
            ([(_style(pal["md_quote"], bg, italic=True), "▎ Quoted note inside Markdown")],
             {"md_quote"}),
            ([(_style(pal["plate_fg"], pbg), "  def render(theme): return theme.palette()  ")],
             {"plate_bg", "plate_fg"}),
            # Authentic Tool Call Rows (background-only surface, green tool name!)
            ([(_style(pal["success"], tbg), "  ● "),
              (_style(pal["tool_name"], tbg), "Shell"),
              (_style(pal["muted"], tbg), "  ls -la  2L · exit 0  ")],
             {"tool_bg", "success", "tool_name", "muted"}),
            ([(_style(pal["success"], tbg), "  ● "),
              (_style(pal["tool_name"], tbg), "Read"),
              (_style(pal["muted"], tbg), "  3 sources · app.py · theme.py  ")],
             {"tool_bg", "success", "tool_name", "muted"}),
            ([(_style(pal["error"], tbg, bold=True), "  ● "),
              (_style(pal["tool_name"], tbg), "Shell"),
              (_style(pal["muted"], tbg), "  rm bad  exit 1 · /why  ")],
             {"tool_bg", "error", "tool_name", "muted"}),
            # Inline Diff on tool_bg + Approval diff hunk
            ([(_style(pal["accent"], tbg), "  ▍ "),
              (_style(pal["diff_add"], tbg), "+2 "),
              (_style(pal["diff_del"], tbg), "−1"),
              (_style(pal["muted"], tbg), "  12 "),
              (_style(pal["diff_add"], tbg), "┃+ added line"),
              (_style(pal["muted"], tbg), "  13 "),
              (_style(pal["diff_del"], tbg), "┃- removed  ")],
             {"tool_bg", "accent", "diff_add", "diff_del", "muted"}),
            ([(_style(pal["diff_hunk"], bg), "  @@ -10,4 +10,5 @@ def apply_theme()")],
             {"diff_hunk"}),
            # Thinking shimmer, divider rule & download rail
            (shim_frags, {"shimmer", "muted"}),
            ([(_style(pal["rule"], bg), "────────── divider rule · round 3 ──────────")],
             {"rule"}),
            ([(_style(pal["accent"], bg), "  ↓ "),
              (_style(pal["menu_fg"], bg), "model.bin "),
              (_style(pal["accent"], bg), "━━━━━━"),
              (_style(pal["track"], bg), "──────"),
              (_style(pal["subtle"], bg), " 54% · 12k tokens")],
             {"accent", "track", "menu_fg", "subtle"}),
            # Approvals & Semantic Status
            ([(_style(pal["warning"], bg, bold=True), "⚠ Edit"),
              (body, " / "),
              (_style(pal["error"], bg, bold=True), "⚠ Delete"),
              (body, "  "),
              (_style(pal["agent"], bg, bold=True), "◆ primary"),
              (_style(pal["info"], bg), " · info"),
              (_style(pal["link"], bg), " · docs")],
             {"warning", "error", "agent", "info", "link", "body"}),
            # Slash Menu & Selected Row
            ([(_style(pal["menu_fg"], pbg), " /model   "),
              (_style(pal["menu_meta"], pbg), "Switch model                ")],
             {"plate_bg", "menu_fg", "menu_meta"}),
            ([(_style(pal["selected_fg"], sbg, bold=True), " /theme   "),
              (_style(pal["menu_meta"], sbg), "Adjust UI theme & colors    ")],
             {"selected_bg", "selected_fg", "menu_meta"}),
            # Prompt Gutter, Caret, L> Logo & Status Bar
            ([(_style(pal["accent_dim"], bg, bold=True), "│ "),
              (_style(pal["accent_bright"], bg), "› "),
              (_style(pal["accent_bright"], bg, bold=True), "L"),
              (_style(pal["logo_accent"], bg, bold=True), ">"),
              (_style(pal["accent_dim"], bg, bold=True), " 2"),
              (_style(pal["chrome_subtle"], bg), " │ "),
              (_style(pal["accent_bright"], bg, bold=True), "ACT"),
              (_style(pal["chrome_subtle"], bg), " │ "),
              (_style(pal["warning"], bg, bold=True), "PLAN"),
              (_style(pal["chrome_subtle"], bg), " │ "),
              (_style(pal["menu_fg"], bg), "12k tok"),
              (_style(pal["muted"], bg), " deepseek")],
             {"accent_dim", "accent_bright", "logo_accent", "chrome_subtle",
              "warning", "menu_fg", "muted"}),
        ]

        row = ROWS[ed.selected]
        marker = _style(pal["warning"], bg, bold=True)
        out = []
        for fragments, roles in lines:
            frags = list(fragments)
            hit = row in TOP_ROWS or row in roles
            frags.append((marker, " ◀" if hit else "  "))
            out.extend(_pad(frags, PREV_W, bg))
            out.append(("", "\n"))

        # Status line: simulated bg & editing mode
        label, _hexv = SIM_BACKGROUNDS[ed.sim_index]
        out.extend(_pad([(_style(pal["subtle"], bg),
                          f"Preview bg: {label} (B) · Column: {ed.mode} (M) · "
                          f"Preset: {ed.preset()} (P) · Active: {ed.theme_setting} (T)")],
                        PREV_W, bg))
        out.append(("", "\n"))

        # Selected-role Inspector: swatch + hex + HSL + WCAG contrast
        if row == GLOBAL_ROW:
            sample = [(body, f"Global brightness {ed.factor():.2f}x — Left/Right scales all roles")]
        elif row == PRESET_ROW:
            sample = [(body, f"Preset: {ed.preset()} — Left/Right or P switches baseline palette")]
        elif row == MODE_ROW:
            sample = [(body, f"Active CLI theme: {ed.theme_setting} — auto follows terminal background")]
        else:
            name = ROLE_LABELS[row][0]
            val = pal[row]
            hsl = _format_hsl(val)
            if row in _PAIR_TEXT:
                swatch = _style(pal[_PAIR_TEXT[row]], val, bold=True)
                sample = [(swatch, "  Sample on bg  "),
                          (body, f"  {name} {val}  ({hsl})")]
            elif val:
                sample = [(_style(val, bg, bold=True), "██████"),
                          (_style(val, bg), f"  {name} {val}  "),
                          (_style(pal["muted"], bg), f"({hsl})")]
            else:
                sample = [(_style(rep, bg, bold=True), "██████"),
                          (_style(rep, bg), f"  {name} follows terminal — Right/# to pin")]
        out.extend(_pad(sample, PREV_W, bg))
        out.append(("", "\n"))

        ratio, ok = ed.contrast_note(row)
        if ratio is not None:
            name = ROLE_LABELS[row][0]
            out.extend(_pad([(_style(pal["success"] if ok else pal["error"], bg, bold=not ok),
                              f"Contrast {name}: {ratio:.1f}:1"
                              + ("" if ok else " — low contrast warning"))],
                            PREV_W, bg))
            out.append(("", "\n"))

        # Active sub-editor: inline #Hex input OR 24-color Swatch Picker
        if ed.input_mode == "hex":
            preview_hex = terminal_theme.normalize_hex(ed.hex_buffer)
            swatch_frag = (
                (_style(preview_hex, bg, bold=True), " ██ ")
                if preview_hex else (_style(pal["subtle"], bg), " ·· ")
            )
            hint_extra = " (or 'auto' to unpin)" if row in _PINNABLE_ROLES else ""
            prompt_frags = [
                (_style(pal["accent_bright"], bg, bold=True), "Hex input: "),
                (_style(pal["selected_fg"], sbg, bold=True), f" {ed.hex_buffer}▌ "),
                swatch_frag,
                (_style(pal["muted"], bg), f"Enter apply · Esc cancel{hint_extra}"),
            ]
            out.extend(_pad(prompt_frags, PREV_W, bg))
            out.append(("", "\n"))
            if ed.hex_error:
                out.extend(_pad([(_style(pal["error"], bg, bold=True), f"  {ed.hex_error}")],
                                PREV_W, bg))
                out.append(("", "\n"))
        elif ed.input_mode == "swatch":
            sname, shex = COLOR_SWATCHES[ed.swatch_index]
            out.extend(_pad([(_style(pal["accent_bright"], bg, bold=True),
                              f"Swatches ({sname} {shex}) — Arrows pick · Enter apply · Esc revert")],
                            PREV_W, bg))
            out.append(("", "\n"))
            for row_start in (0, 12):
                sfrags = []
                for idx in range(row_start, min(row_start + 12, len(COLOR_SWATCHES))):
                    _sn, sh = COLOR_SWATCHES[idx]
                    if idx == ed.swatch_index:
                        sfrags.append((_style(pal["warning"], bg, bold=True), "["))
                        sfrags.append((_style(sh, bg, bold=True), "████"))
                        sfrags.append((_style(pal["warning"], bg, bold=True), "]"))
                    else:
                        sfrags.append((_style(bg=bg), " "))
                        sfrags.append((_style(sh, bg), "████"))
                        sfrags.append((_style(bg=bg), " "))
                out.extend(_pad(sfrags, PREV_W, bg))
                out.append(("", "\n"))

        return FormattedText(out)

    def header_text():
        pal, bg, _rep = _frame()
        state = "Unsaved changes" if ed.dirty else "Saved"
        text = (f" /theme editor · editing {ed.mode} · preset {ed.preset()}"
                f" · mode {ed.theme_setting} · {state} ")
        return FormattedText(_pad(
            [(_style(pal["heading"] or pal["plate_fg"], bg, bold=True), text)],
            TOTAL_W, bg))

    def footer_text():
        pal, bg, _rep = _frame()
        if ed.input_mode == "hex":
            text = " Type #RRGGBB or #RGB · Backspace Delete · Enter Apply · Esc Cancel "
        elif ed.input_mode == "swatch":
            text = " Left/Right/Up/Down Pick swatch (live preview) · Enter Apply · Esc Revert "
        else:
            text = (" Up/Down Select · Tab Group · Left/Right Bright · ,/. Fine · [/] Hue · -/+ Sat"
                    " · # Hex · Space Swatches · B Bg · M Dark/Light · P Preset · T Mode · r/R Reset · Enter Save · Esc Quit ")
        return FormattedText(_pad([(_style(pal["muted"], bg), text)], TOTAL_W, bg))

    kb = KeyBindings()

    @kb.add("up")
    def _up(event):
        if ed.input_mode == "swatch":
            ed.move_swatch(-12)
        elif ed.input_mode is None:
            ed.move(-1)

    @kb.add("down")
    def _down(event):
        if ed.input_mode == "swatch":
            ed.move_swatch(12)
        elif ed.input_mode is None:
            ed.move(1)

    @kb.add("left")
    def _left(event):
        if ed.input_mode == "swatch":
            ed.move_swatch(-1)
        elif ed.input_mode is None:
            ed.adjust(0.92)

    @kb.add("right")
    def _right(event):
        if ed.input_mode == "swatch":
            ed.move_swatch(1)
        elif ed.input_mode is None:
            ed.adjust(1.08)

    @kb.add("tab")
    def _tab(event):
        if ed.input_mode is None:
            ed.next_group(1)

    @kb.add("s-tab")
    def _stab(event):
        if ed.input_mode is None:
            ed.next_group(-1)

    @kb.add(",")
    def _fine_down(event):
        if ed.input_mode is None:
            ed.adjust(0.98)

    @kb.add(".")
    def _fine_up(event):
        if ed.input_mode is None:
            ed.adjust(1.02)

    @kb.add("[")
    def _hue_down(event):
        if ed.input_mode is None:
            ed.adjust_hue(-15.0)

    @kb.add("]")
    def _hue_up(event):
        if ed.input_mode is None:
            ed.adjust_hue(15.0)

    @kb.add("-")
    def _sat_down(event):
        if ed.input_mode == "hex":
            ed.hex_type("-")
        elif ed.input_mode is None:
            ed.adjust_saturation(-0.10)

    @kb.add("+")
    @kb.add("=")
    def _sat_up(event):
        if ed.input_mode is None:
            ed.adjust_saturation(0.10)

    @kb.add("#")
    def _open_hex(event):
        if ed.input_mode == "hex":
            ed.hex_type("#")
        elif ed.input_mode is None:
            ed.begin_hex_edit()

    @kb.add("e")
    def _open_hex_e(event):
        if ed.input_mode == "hex":
            ed.hex_type("e")
        elif ed.input_mode is None:
            ed.begin_hex_edit()

    @kb.add(" ")
    def _open_swatch(event):
        if ed.input_mode == "swatch":
            ed.commit_swatch_pick()
        elif ed.input_mode is None:
            ed.begin_swatch_pick()

    @kb.add("p")
    def _swatch_or_preset(event):
        if ed.input_mode == "hex":
            ed.hex_type("p")
        elif ed.input_mode == "swatch":
            ed.commit_swatch_pick()
        elif ed.input_mode is None:
            if ed.is_role_row():
                ed.begin_swatch_pick()
            else:
                ed.cycle_preset(1)

    @kb.add("P")
    def _cycle_preset(event):
        if ed.input_mode is None:
            ed.cycle_preset(1)

    @kb.add("b")
    def _bg(event):
        if ed.input_mode == "hex":
            ed.hex_type("b")
        elif ed.input_mode is None:
            ed.cycle_background()

    @kb.add("m")
    def _mode(event):
        if ed.input_mode == "hex":
            ed.hex_type("m")
        elif ed.input_mode is None:
            ed.toggle_mode()

    @kb.add("t")
    @kb.add("T")
    def _theme_setting(event):
        if ed.input_mode == "hex":
            ed.hex_type(event.data)
        elif ed.input_mode is None:
            ed.cycle_theme_setting(1)

    @kb.add("r")
    def _reset(event):
        if ed.input_mode == "hex":
            ed.hex_type("r")
        elif ed.input_mode is None:
            ed.reset_row()

    @kb.add("R")
    def _reset_all(event):
        if ed.input_mode is None:
            ed.reset_all()

    @kb.add("j")
    def _vim_down(event):
        if ed.input_mode == "hex":
            ed.hex_type("j")
        elif ed.input_mode is None:
            ed.move(1)

    @kb.add("k")
    def _vim_up(event):
        if ed.input_mode == "hex":
            ed.hex_type("k")
        elif ed.input_mode is None:
            ed.move(-1)

    @kb.add("backspace")
    def _backspace(event):
        if ed.input_mode == "hex":
            ed.hex_backspace()

    # Printable characters while typing inside the #Hex input box.
    for _ch in "0123456789abcdefABCDEFouclw":
        if _ch in ("b", "e", "m", "p", "r", "t", "j", "k"):
            continue

        def _make_hex_handler(char: str):
            def _handler(event):
                if ed.input_mode == "hex":
                    ed.hex_type(char)
            return _handler

        kb.add(_ch)(_make_hex_handler(_ch))

    @kb.add("enter")
    def _save(event):
        if ed.input_mode == "hex":
            ed.commit_hex_edit()
            return
        if ed.input_mode == "swatch":
            ed.commit_swatch_pick()
            return
        ed.save()
        event.app.exit(result=True)

    @kb.add("escape")
    def _esc(event):
        if ed.cancel_submode():
            return
        event.app.exit(result=False)

    @kb.add("q")
    def _quit(event):
        if ed.input_mode == "hex":
            ed.hex_type("q")
            return
        if ed.cancel_submode():
            return
        event.app.exit(result=False)

    @kb.add("c-c")
    def _ctrl_c(event):
        event.app.exit(result=False)

    layout = Layout(HSplit([
        Window(FormattedTextControl(header_text), height=1),
        VSplit([
            Window(FormattedTextControl(list_text, focusable=True, show_cursor=False),
                   width=LIST_W),
            Window(FormattedTextControl(preview_lines)),
        ]),
        Window(FormattedTextControl(footer_text), height=1),
    ]))
    app = Application(
        layout=layout, key_bindings=kb, full_screen=True,
        style=Style.from_dict({}))
    result = app.run()
    return bool(result)
