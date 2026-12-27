"""The single source of UI colors for the whole CLI.

Every surface (the Rich console theme, tool rows & inline diffs, prompt /
slash menu / status bar, spinners & thinking shimmer, approval prompts,
download progress, the full-screen Agents view and resource TUIs, Markdown)
derives its colors from the role palettes below instead of carrying its own
hex values. ``PALETTES`` is the base table (restored to the classic Laintas
green/red/violet palette); per-user overrides written by the ``/theme`` TUI
live in ``~/.laintas/theme_custom.json`` and are layered on top by
``palette()``.

Fixed output spelled the old way (``[dim]``, ``[yellow]``, ``style="cyan"``)
is rerouted onto the palette by ``adapt`` and ``StyleResolver``: those
names would otherwise render with the terminal's 16-color palette and the
faint attribute, which is where washed-out output came from. The CLI
never repaints the terminal, and the ``body`` / ``heading`` roles are empty
by default, meaning "keep the terminal's own foreground"; a user override
in the TUI can pin them to an explicit hex.

``surface`` (used on tool rows and inline diffs) is **background-only**
(``on <tool_bg>``) so inner semantic markup such as green tool names
(``[tool.name]``), status dots (``[success]`` / ``[error]``), secondary
hints (``[muted]``), and diff ``+``/``-`` lines always keep their own
foreground colors.

This module imports no agent state.
"""
from __future__ import annotations

import colorsys
import contextlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

THEMES = ("auto", "dark", "light", "mono")

# "dark" is text for a dark terminal, "light" is text for a light one.
# An empty string means "no color of our own" (the terminal's foreground).
# Defaults match the classic long-used Laintas palette (GitHub Dark/Light
# green/red/violet family).
PALETTES = {
    "dark": {
        # General & Markdown
        "body": "",
        "heading": "",
        "path": "#c9d1d9",
        "code": "#ffa657",
        "md_quote": "#8b949e",
        "muted": "#8b949e",
        "subtle": "#6e7681",
        "rule": "#30363d",
        # Tools & Diffs
        "tool_name": "#2ea043",
        "tool_bg": "#161b22",
        "diff_add": "#4ade80",
        "diff_del": "#f85149",
        "diff_hunk": "#7aa2f7",
        "shimmer": "#3fb950",
        # Status & Semantics
        "accent": "#3fb950",
        "accent_bright": "#4ade80",
        "accent_dim": "#2ea043",
        "accent_mid": "#238636",
        "success": "#4ade80",
        "warning": "#e3b341",
        "warning_deep": "#d29922",
        "error": "#f85149",
        "error_strong": "#f85149",
        "info": "#79d8e0",
        "link": "#58a6ff",
        "agent": "#a78bfa",
        "agent_ui": "#a78bfa",
        "violet": "#d2a8ff",
        "violet_deep": "#a371f7",
        # Prompt, Menu & Chrome
        "logo_accent": "#f85149",
        "menu_fg": "#c9d1d9",
        "menu_meta": "#8b949e",
        "chrome_subtle": "#6e7681",
        "faint": "#484f58",
        "track": "#484f58",
        # Plates & Selection
        "plate_bg": "#161b22",
        "plate_fg": "#e6edf3",
        "selected_bg": "#21262d",
        "selected_fg": "#f0f6fc",
    },
    "light": {
        # General & Markdown
        "body": "",
        "heading": "",
        "path": "#24292f",
        "code": "#953800",
        "md_quote": "#57606a",
        "muted": "#57606a",
        "subtle": "#626a73",
        "rule": "#d0d7de",
        # Tools & Diffs
        "tool_name": "#238636",
        "tool_bg": "#f6f8fa",
        "diff_add": "#116329",
        "diff_del": "#cf222e",
        "diff_hunk": "#0969da",
        "shimmer": "#176f2c",
        # Status & Semantics
        "accent": "#176f2c",
        "accent_bright": "#116329",
        "accent_dim": "#238636",
        "accent_mid": "#1a7f37",
        "success": "#116329",
        "warning": "#8a5a00",
        "warning_deep": "#9a6700",
        "error": "#cf222e",
        "error_strong": "#cf222e",
        "info": "#0f6f78",
        "link": "#0969da",
        "agent": "#7a44d6",
        "agent_ui": "#7a44d6",
        "violet": "#8250df",
        "violet_deep": "#8250df",
        # Prompt, Menu & Chrome
        "logo_accent": "#cf222e",
        "menu_fg": "#24292f",
        "menu_meta": "#57606a",
        "chrome_subtle": "#6e7781",
        "faint": "#818b98",
        "track": "#d0d7de",
        # Plates & Selection
        "plate_bg": "#f6f8fa",
        "plate_fg": "#24292f",
        "selected_bg": "#d0d7de",
        "selected_fg": "#24292f",
    },
}

# Alias links: when a primary role is customized by the user, its legacy/alias
# role inherits that override unless the alias itself was explicitly overridden.
_ROLE_ALIASES = {
    "agent_ui": "agent",
    "error_strong": "error",
    "faint": "track",
    "warning_deep": "warning",
}

#: Grouped semantic roles exposed in the /theme TUI, in display order.
ROLE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("General & Markdown", (
        "body", "heading", "path", "code", "md_quote", "muted", "subtle", "rule",
    )),
    ("Tools & Diffs", (
        "tool_name", "tool_bg", "diff_add", "diff_del", "diff_hunk", "shimmer",
    )),
    ("Status & Semantics", (
        "accent", "accent_bright", "accent_dim", "success", "warning", "error",
        "info", "link", "agent",
    )),
    ("Prompt & Menu", (
        "logo_accent", "menu_fg", "menu_meta", "chrome_subtle", "track",
    )),
    ("Plates & Selection", (
        "plate_bg", "plate_fg", "selected_bg", "selected_fg",
    )),
)

#: Flat tuple of all roles the /theme TUI offers, in display order.
TUI_ROLES: tuple[str, ...] = tuple(
    role for _group, roles in ROLE_GROUPS for role in roles
)

#: Built-in color presets users can apply from /theme (per dark/light mode).
#: Empty dict for a mode means "use base PALETTES[mode]".
PRESETS: dict[str, dict[str, dict[str, str]]] = {
    "classic": {
        "dark": {},
        "light": {},
    },
    "high-contrast": {
        "dark": {
            "muted": "#a3adb8",
            "subtle": "#8e98a4",
            "chrome_subtle": "#8e98a4",
            "menu_meta": "#a3adb8",
            "error": "#ff7b72",
            "error_strong": "#ff7b72",
            "diff_del": "#ff7b72",
            "agent": "#b9a3ff",
            "agent_ui": "#b9a3ff",
            "tool_name": "#3fb950",
            "rule": "#586069",
        },
        "light": {
            "muted": "#424a53",
            "subtle": "#57606a",
            "chrome_subtle": "#57606a",
            "menu_meta": "#424a53",
            "tool_name": "#116329",
            "rule": "#afb8c1",
        },
    },
    "ocean": {
        "dark": {
            "accent": "#38bdf8",
            "accent_bright": "#7dd3fc",
            "accent_dim": "#0ea5e9",
            "tool_name": "#38bdf8",
            "shimmer": "#38bdf8",
            "success": "#34d399",
            "diff_add": "#34d399",
            "logo_accent": "#fb7185",
            "plate_bg": "#0f172a",
            "tool_bg": "#0f172a",
            "selected_bg": "#1e293b",
        },
        "light": {
            "accent": "#0369a1",
            "accent_bright": "#0284c7",
            "accent_dim": "#0369a1",
            "tool_name": "#0369a1",
            "shimmer": "#0284c7",
            "success": "#047857",
            "diff_add": "#047857",
            "logo_accent": "#be123c",
            "plate_bg": "#f0f9ff",
            "tool_bg": "#f0f9ff",
            "selected_bg": "#bae6fd",
        },
    },
    "amber": {
        "dark": {
            "accent": "#f59e0b",
            "accent_bright": "#fbbf24",
            "accent_dim": "#d97706",
            "tool_name": "#fbbf24",
            "shimmer": "#f59e0b",
            "success": "#4ade80",
            "diff_add": "#4ade80",
            "logo_accent": "#f85149",
            "plate_bg": "#1c1917",
            "tool_bg": "#1c1917",
            "selected_bg": "#292524",
        },
        "light": {
            "accent": "#b45309",
            "accent_bright": "#92400e",
            "accent_dim": "#b45309",
            "tool_name": "#b45309",
            "shimmer": "#b45309",
            "success": "#15803d",
            "diff_add": "#15803d",
            "logo_accent": "#b91c1c",
            "plate_bg": "#fafaf9",
            "tool_bg": "#fafaf9",
            "selected_bg": "#e7e5e4",
        },
    },
}

PRESET_NAMES: tuple[str, ...] = tuple(PRESETS.keys())

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_HEX3_RE = re.compile(r"^#[0-9a-fA-F]{3}$")

# Classic default shimmer gradient (exact match to historical Laintas CLI).
_CLASSIC_SHIMMER_BASE = "#1f7a3f"
_CLASSIC_SHIMMER_GRAD = (
    "#2ea043", "#3fb950", "#4ade80", "#7ee787",
    "#b7f7c0", "#7ee787", "#4ade80", "#3fb950",
)


def _custom_home() -> Path:
    """LAINTAS_HOME, mirrored from paths.py (this module stays stdlib-only)."""
    return Path(os.environ.get(
        "LAINTAS_HOME", str(Path.home() / ".laintas"))).expanduser()


def custom_path() -> Path:
    return _custom_home() / "theme_custom.json"


_custom_cache: dict = {"path": None, "mtime": None, "data": None}


def normalize_hex(value: str) -> str | None:
    """Normalize ``#rgb``, ``rgb``, ``#rrggbb``, or ``rrggbb`` to ``#rrggbb``."""
    text = str(value or "").strip()
    if not text:
        return None
    if not text.startswith("#"):
        text = "#" + text
    if _HEX_RE.match(text):
        return text.lower()
    if _HEX3_RE.match(text):
        return "#" + "".join(ch * 2 for ch in text[1:]).lower()
    return None


def is_valid_hex(value: str) -> bool:
    return normalize_hex(value) is not None


def load_custom() -> dict:
    """The user's theme overrides: {mode: {"global": float, "roles": {}}}.

    Any failure (missing file, bad JSON, unknown role, bad hex) degrades
    to no overrides so a broken file can never break rendering.
    """
    path = custom_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = None
    if _custom_cache["path"] == str(path) and _custom_cache["mtime"] == mtime:
        return _custom_cache["data"] or {}
    data: dict = {}
    if mtime is not None:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for mode in ("dark", "light"):
                    entry = raw.get(mode)
                    if not isinstance(entry, dict):
                        continue
                    clean: dict = {}
                    factor = entry.get("global")
                    if isinstance(factor, (int, float)) and not isinstance(factor, bool):
                        clean["global"] = min(1.6, max(0.4, float(factor)))
                    preset = entry.get("preset")
                    if isinstance(preset, str) and preset in PRESETS:
                        clean["preset"] = preset
                    roles = entry.get("roles")
                    if isinstance(roles, dict):
                        clean["roles"] = {
                            k: v.lower() for k, v in roles.items()
                            if k in PALETTES[mode] and isinstance(v, str)
                            and _HEX_RE.match(v)}
                    if clean:
                        data[mode] = clean
        except Exception:
            data = {}
    _custom_cache.update(path=str(path), mtime=mtime, data=data)
    return data


def save_custom(data: dict) -> None:
    """Persist overrides written by the /theme TUI (atomic replace)."""
    path = custom_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    _custom_cache.update(path=str(path), mtime=None, data=None)
    _palette_cache.clear()
    load_custom()  # re-read so the cache matches what is on disk


def hex_to_hls(hexcode: str) -> tuple[float, float, float]:
    """Return (hue 0..1, lightness 0..1, saturation 0..1) for #rrggbb."""
    red, green, blue = (int(hexcode[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(red, green, blue)


def hls_to_hex(hue: float, lightness: float, saturation: float) -> str:
    """Convert HLS (0..1 each) back to #rrggbb."""
    red, green, blue = colorsys.hls_to_rgb(
        hue % 1.0, min(1.0, max(0.0, lightness)), min(1.0, max(0.0, saturation)))
    return "#%02x%02x%02x" % (round(red * 255), round(green * 255), round(blue * 255))


def scale_brightness(hexcode: str, factor: float) -> str:
    """Scale a #rrggbb color's lightness by factor, keeping hue/saturation."""
    if not _HEX_RE.match(hexcode or ""):
        return hexcode
    hue, lightness, saturation = hex_to_hls(hexcode)
    # Nudge pure black upward slightly when brightening so it does not stay stuck.
    if lightness == 0.0 and factor > 1.0:
        lightness = 0.06
    else:
        lightness = min(1.0, max(0.0, lightness * factor))
    return hls_to_hex(hue, lightness, saturation)


def shift_hue(hexcode: str, degrees: float) -> str:
    """Rotate a #rrggbb color's hue by ``degrees`` (-360..+360)."""
    if not _HEX_RE.match(hexcode or ""):
        return hexcode
    hue, lightness, saturation = hex_to_hls(hexcode)
    # If the color is achromatic (grey/white/black), give it enough chroma and
    # mid lightness so hue adjustments are immediately visible.
    if saturation < 0.08:
        saturation = 0.45
        if lightness < 0.15:
            lightness = 0.45
        elif lightness > 0.92:
            lightness = 0.72
    hue = (hue + degrees / 360.0) % 1.0
    return hls_to_hex(hue, lightness, saturation)


def scale_saturation(hexcode: str, delta: float) -> str:
    """Adjust a #rrggbb color's saturation by ``delta`` (-1.0..+1.0)."""
    if not _HEX_RE.match(hexcode or ""):
        return hexcode
    hue, lightness, saturation = hex_to_hls(hexcode)
    saturation = min(1.0, max(0.0, saturation + delta))
    return hls_to_hex(hue, lightness, saturation)


def luminance(hexcode: str) -> float:
    """WCAG relative luminance of a #rrggbb color (0 for non-hex input)."""
    if not _HEX_RE.match(hexcode or ""):
        return 0.0

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(int(hexcode[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast_ratio(first: str, second: str) -> float:
    """WCAG contrast ratio between two #rrggbb colors."""
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def shimmer_gradient(mode: str | None = None, base_hex: str | None = None) -> tuple[str, tuple[str, ...]]:
    """Return ``(dim_base, 8-step wave)`` for the thinking/streaming shimmer.

    Returns the exact classic green wave when ``shimmer`` is at its default
    dark value (``#3fb950``), and derives a smooth HLS highlight wave from
    whatever ``shimmer`` color is active otherwise.
    """
    mode = mode or _active
    if mode == "mono":
        return "", ()
    seed = base_hex if base_hex is not None else color("shimmer", mode)
    if not _HEX_RE.match(seed or ""):
        return _CLASSIC_SHIMMER_BASE, _CLASSIC_SHIMMER_GRAD
    if seed.lower() == "#3fb950":
        return _CLASSIC_SHIMMER_BASE, _CLASSIC_SHIMMER_GRAD
    hue, lightness, saturation = hex_to_hls(seed)
    if mode == "light":
        # On a light background, sweep darker -> brighter -> darker around seed.
        dim_base = hls_to_hex(hue, min(0.75, lightness + 0.14), max(0.15, saturation * 0.75))
        steps = (0.04, 0.0, -0.06, -0.12, -0.18, -0.12, -0.06, 0.0)
    else:
        dim_base = hls_to_hex(hue, max(0.16, lightness * 0.62), saturation)
        steps = (-0.07, 0.0, 0.09, 0.20, 0.34, 0.20, 0.09, 0.0)
    grad = tuple(
        hls_to_hex(hue, min(0.95, max(0.12, lightness + delta)), saturation)
        for delta in steps
    )
    return dim_base, grad


#: Built palettes, keyed by (mode, custom file path, custom file mtime).
#: ``color()`` is called per style per render, and rebuilding meant a
#: ``stat()`` plus brightness scalings for every single lookup.
#: The custom file's mtime is part of the key, so a /theme edit (which
#: rewrites the file, and whose save path also resets the load cache)
#: invalidates naturally. Callers get a copy, so nobody can mutate the
#: cached palette.
_palette_cache: dict = {}


def custom_roles(mode: str | None = None) -> dict[str, str]:
    """Return the user's explicit per-role overrides for ``mode``."""
    mode = mode or _active
    entry = load_custom().get(mode) or {}
    return dict(entry.get("roles") or {})


def palette(mode: str | None = None) -> dict:
    """The full role palette for a mode, with user overrides applied.

    Layering order:
    1. ``PALETTES[mode]`` (classic defaults)
    2. Optional saved preset (``entry["preset"]``)
    3. Per-mode global brightness factor (``entry["global"]``)
    4. Explicit per-role overrides (``entry["roles"]``), propagated to any
       un-overridden alias roles (e.g. ``agent`` -> ``agent_ui``).
    """
    mode = mode or _active
    custom = load_custom()
    key = (mode, _custom_cache.get("path"), _custom_cache.get("mtime"))
    cached = _palette_cache.get(key)
    if cached is not None:
        return dict(cached)
    base = dict(PALETTES.get(mode, PALETTES["dark"]))
    entry = custom.get(mode) or {}
    preset_name = entry.get("preset")
    if preset_name in PRESETS:
        base.update(PRESETS[preset_name].get(mode) or {})
    factor = entry.get("global", 1.0)
    out = {}
    for role, value in base.items():
        if value and factor != 1.0:
            value = scale_brightness(value, factor)
        out[role] = value
    explicit = entry.get("roles") or {}
    for role, value in explicit.items():
        if role in out:
            out[role] = value
    for alias, primary in _ROLE_ALIASES.items():
        if alias not in explicit and primary in explicit and alias in out:
            out[alias] = explicit[primary]
    _palette_cache.clear()
    _palette_cache[key] = out
    return dict(out)


# Specialized REPL-only roles that share a default dark hex with a core UI
# role. Full-screen TUI hex translation (Agents mode, ResourceBrowser) applies
# these BEFORE core UI roles so customizing e.g. `accent` or `plate_bg` wins
# over `shimmer` or `tool_bg` when both are explicitly overridden.
_SPECIALIZED_HEX_ROLES = frozenset({
    "track", "shimmer", "tool_bg", "tool_name",
    "diff_add", "diff_del", "logo_accent", "md_quote",
    "agent_ui", "error_strong", "warning_deep", "chrome_subtle", "menu_meta",
})


def hex_translation_table(target_mode: str) -> dict[str, str]:
    """Map dark-base hexes to ``target_mode`` hexes for full-screen TUI themes.

    Core UI roles take precedence over specialized REPL-only roles when two
    roles share the same default dark hex, and explicit user overrides always
    beat un-overridden defaults.
    """
    table: dict[str, str] = {}
    dark_base = PALETTES["dark"]
    target = palette(target_mode)
    explicit = custom_roles(target_mode)
    # 1. Non-explicit specialized roles
    for role, dark_hex in dark_base.items():
        if dark_hex and role in _SPECIALIZED_HEX_ROLES and role not in explicit and role != "track":
            table[dark_hex.lower()] = target[role]
    # 2. Non-explicit core roles
    for role, dark_hex in dark_base.items():
        if dark_hex and role not in _SPECIALIZED_HEX_ROLES and role not in explicit:
            table[dark_hex.lower()] = target[role]
    # 3. Explicit specialized roles (if user edited only a specialized role)
    for role, value in explicit.items():
        if role in _SPECIALIZED_HEX_ROLES and value:
            dark_hex = dark_base.get(role)
            if dark_hex:
                table[dark_hex.lower()] = value
    # 4. Explicit core roles (highest precedence)
    for role, value in explicit.items():
        if role not in _SPECIALIZED_HEX_ROLES and value:
            dark_hex = dark_base.get(role)
            if dark_hex:
                table[dark_hex.lower()] = value
    return table


# Standard ANSI color number -> palette role. None means "terminal default".
_ANSI_ROLES = {
    0: None, 1: "error", 2: "success", 3: "warning", 4: "info", 5: "agent",
    6: "info", 7: None, 8: "subtle", 9: "error", 10: "success", 11: "warning",
    12: "info", 13: "agent", 14: "info", 15: None,
}

_active = "dark"
_detected: str | None = None
_probed = False
#: Keys the user typed while the terminal was being asked for its background.
#: The probe has to read them to find the reply; the caller puts them back.
_typeahead = ""


def color(role: str, mode: str | None = None) -> str:
    """Hex color for a palette role (user overrides included); "" in mono."""
    mode = mode or _active
    return "" if mode == "mono" else palette(mode)[role]


def active() -> str:
    """The resolved mode in effect: dark, light or mono."""
    return _active


def set_active(mode: str) -> None:
    global _active
    if mode not in ("dark", "light", "mono"):
        raise ValueError("resolved theme must be dark, light, or mono")
    _active = mode


# ── Terminal background ───────────────────────────────────────────────

_OSC11 = re.compile(
    rb"\x1b\]11;rgba?:([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})/([0-9a-fA-F]{1,4})")
_DA1 = re.compile(rb"\x1b\[\?[0-9;]*c")
_REPLIES = re.compile(rb"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[\?[0-9;]*c")
_OTHER_SEQUENCES = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1bO.|\x1b.?")


def typed_during_probe(reply: bytes) -> str:
    """What the user typed alongside the terminal's replies, as text.

    Editing keys are dropped rather than replayed out of context; printable
    text and Enter survive.
    """
    rest = _OTHER_SEQUENCES.sub(b"", _REPLIES.sub(b"", reply or b""))
    text = rest.decode("utf-8", errors="ignore").replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch == "\n" or ch == "\t" or ch.isprintable())


def take_typeahead() -> str:
    """Return and clear the text typed during the last probe."""
    global _typeahead
    text, _typeahead = _typeahead, ""
    return text


def parse_background_reply(data: bytes) -> tuple[float, float, float] | None:
    """Parse an OSC 11 reply into 0..1 RGB, or None when it carries none."""
    match = _OSC11.search(data or b"")
    if not match:
        return None
    return tuple(int(part, 16) / (16 ** len(part) - 1) for part in match.groups())


def classify(rgb: tuple[float, float, float]) -> str:
    """dark or light, by relative luminance of the background."""
    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
    red, green, blue = (linear(c) for c in rgb)
    # 0.18 is the luminance where black and white text contrast equally.
    return "light" if 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.18 else "dark"


def from_colorfgbg(value: str | None) -> str | None:
    """Read the background half of COLORFGBG ("15;0", "0;default;15")."""
    try:
        index = int(str(value or "").split(";")[-1])
    except ValueError:
        return None
    if not 0 <= index <= 15:
        return None
    return "light" if index in (7, 15) else "dark"


def _query_terminal(first_byte: float = 0.4, total: float = 1.0) -> bytes:
    """Ask the terminal for its background through the terminal arbiter.

    The query is followed by a device-attributes request. Every terminal
    answers that one, so its reply marks the end of the exchange: a terminal
    without OSC 11 costs one round trip instead of a full timeout, and no late
    reply is left behind to land in the prompt.
    """
    out = sys.__stdout__
    if os.environ.get("TERM", "dumb") in ("", "dumb"):
        return b""
    try:
        if out is None or not out.isatty():
            return b""
        import terminal_arbiter
        arbiter = terminal_arbiter.get_arbiter()
        if not arbiter.interactive:
            return b""
        reply = b""
        with arbiter.hold("theme-probe", terminal_arbiter.Mode.CBREAK,
                          timeout=0.5, raw_bytes=True) as term:
            if not term.interactive:
                return b""
            os.write(out.fileno(), b"\x1b]11;?\x07\x1b[c")
            started = time.monotonic()
            while True:
                elapsed = time.monotonic() - started
                limit = total if reply else first_byte
                if elapsed >= limit:
                    break
                chunk = term.read_bytes(timeout=limit - elapsed)
                if not chunk:
                    break
                reply += chunk
                if _DA1.search(reply):
                    break
        return reply
    except Exception:
        # Detection is a convenience; a busy or unusual terminal falls back.
        return b""


def detect_background(*, refresh: bool = False, query=_query_terminal) -> str | None:
    """dark, light, or None when the terminal does not say. Probed once."""
    global _detected, _probed, _typeahead
    if _probed and not refresh:
        return _detected
    _probed = True
    reply = query()
    _typeahead += typed_during_probe(reply)
    rgb = parse_background_reply(reply)
    _detected = classify(rgb) if rgb else from_colorfgbg(os.environ.get("COLORFGBG"))
    return _detected


def _no_color_requested() -> bool:
    """Honour the standard NO_COLOR convention (non-empty disables colour)."""
    return bool(os.environ.get("NO_COLOR"))


def resolve(name: str | None, *, refresh: bool = False) -> str:
    """Turn a theme setting into the mode to render: dark, light or mono."""
    normalized = str(name or "auto").strip().lower()
    if normalized in ("dark", "light", "mono"):
        return normalized
    if normalized != "auto":
        raise ValueError("theme expects auto, dark, light, or mono")
    if _no_color_requested():
        return "mono"
    return detect_background(refresh=refresh) or "dark"


def resolve_quietly(name: str | None) -> str:
    """resolve() for render paths: never probes, never raises."""
    normalized = str(name or "auto").strip().lower()
    if normalized in ("dark", "light", "mono"):
        return normalized
    if _no_color_requested():
        return "mono"
    return _detected or (_active if _active != "mono" else "dark")


# ── Rich styles ───────────────────────────────────────────────────────

_ATTRIBUTES = ("bold", "italic", "underline", "blink", "blink2", "reverse",
               "conceal", "strike", "underline2", "frame", "encircle", "overline")


def _rebuild(style, *, color_value, dim):
    from rich.style import Style
    return Style(color=color_value, bgcolor=style.bgcolor, dim=dim, link=style.link,
                 meta=style.meta or None,
                 **{name: getattr(style, name) for name in _ATTRIBUTES})


def adapt(style, mode: str | None = None):
    """Move a style off the terminal's 16 colors and the faint attribute.

    Explicit RGB and 256-color values are the author's choice and pass
    through, as does anything that paints a background.
    """
    from rich.color import ColorType
    mode = mode or _active
    shade = style.color
    standard = shade is not None and shade.type == ColorType.STANDARD
    if mode == "mono":
        return _rebuild(style, color_value=None, dim=style.dim) if standard else style
    if style.bgcolor is not None or style.reverse:
        return style
    if not standard and not style.dim:
        return style
    value = shade
    if standard:
        role = _ANSI_ROLES.get(shade.number)
        value = color(role, mode) if role else None
    if style.dim and value is None:
        value = color("muted", mode)
    return _rebuild(style, color_value=value, dim=False if style.dim else style.dim)


def rich_styles(mode: str) -> dict:
    """Every Rich style name the CLI renders with, for one resolved mode.

    Semantic names resolve through the palette. In color modes, keep Rich's
    ANSI defaults for authored output. StyleResolver recolors command markup.
    ``surface`` is background-only (``on <tool_bg>``) so tool names, status
    dots, muted arguments, and diff +/- lines preserve their own colors.
    """
    from rich.default_styles import DEFAULT_STYLES
    styles = (dict(DEFAULT_STYLES) if mode != "mono"
              else {name: adapt(style, mode) for name, style in DEFAULT_STYLES.items()})
    p = palette(mode) if mode != "mono" else {}
    heading_color = p.get("heading") or p.get("body") or None
    # Headings are body text set apart by weight; Rich's magenta would read
    # as the agent identity color.
    for level in range(1, 8):
        heading = styles.get(f"markdown.h{level}")
        if heading is not None:
            styles[f"markdown.h{level}"] = _rebuild(
                heading, color_value=heading_color, dim=False)
    if mode == "mono":
        styles.update({
            "accent": "bold", "accent.dim": "dim", "success": "bold",
            "error": "bold reverse", "warning": "bold", "info": "", "foreground": "",
            "muted": "dim", "subtle": "dim", "surface": "", "selected": "reverse",
            "agent": "bold", "path": "", "glyph": "bold", "rule": "dim", "track": "dim",
            "tool.name": "bold", "diff.add": "bold", "diff.del": "bold reverse",
            "diff.hunk": "bold",
            "markdown.code": "", "markdown.code_block": "",
        })
        return styles
    explicit = custom_roles(mode)
    # Keep default inline code clean (follows body/terminal foreground), while
    # allowing an explicit /theme override on `code` to recolor inline code.
    inline_code_style = p["code"] if "code" in explicit else p["body"]
    styles.update({
        "foreground": p["body"],
        "path": p["path"],
        "muted": p["muted"],
        "subtle": p["subtle"],
        "success": p["success"],
        "warning": p["warning"],
        "error": "bold " + p["error"],
        "info": p["info"],
        "agent": p["agent"],
        "accent": p["accent"],
        "accent.dim": p["accent_dim"],
        "glyph": p["accent"],
        "rule": p["rule"],
        "track": p["track"],
        # Background-only surface: never overwrite foreground spans on tool
        # rows or inline diffs.
        "surface": f"on {p['tool_bg']}",
        "selected": f"bold {p['selected_fg']} on {p['selected_bg']}",
        "tool.name": p["tool_name"],
        "diff.add": p["diff_add"],
        "diff.del": p["diff_del"],
        "diff.hunk": p["diff_hunk"],
        "markdown.code": inline_code_style,
        "markdown.code_block": p["body"],
        # Rich quotes in magenta, which here is the agent identity color.
        "markdown.block_quote": "italic " + p["md_quote"],
        "markdown.link": p["link"],
        "markdown.link_url": p["link"],
    })
    return styles


_authored = threading.local()


@contextlib.contextmanager
def authored_styles():
    """Render this thread's output with styles exactly as written."""
    _authored.depth = getattr(_authored, "depth", 0) + 1
    try:
        yield
    finally:
        _authored.depth -= 1


def authored() -> bool:
    return bool(getattr(_authored, "depth", 0))


class StyleResolver:
    """Resolve plain style spellings (``dim``, ``dim yellow``, ``bold accent``).

    Rich turns those straight into ANSI colors and the faint attribute. This
    adapts them, word by word where they mix in a theme name.
    """

    _KEYWORDS = frozenset({"on", "not", "link"})

    def __init__(self, styles: dict, mode: str):
        self._styles = styles
        self._mode = mode
        self._cache: dict = {}

    def __call__(self, name: str):
        """A Style, or None to let Rich resolve the name itself."""
        try:
            return self._cache[name]
        except KeyError:
            pass
        if len(self._cache) > 4096:
            self._cache.clear()
        result = self._cache[name] = self._resolve(name)
        return result

    def _resolve(self, name: str):
        from rich.style import Style
        from rich import errors
        # A plain style spelling (``dim``, ``yellow``) is adapted even though
        # Rich also lists it as a default theme name; a name that only the
        # theme knows (``muted``, ``markdown.code``) is left to the theme.
        try:
            return adapt(Style.parse(name), self._mode)
        except errors.StyleSyntaxError:
            pass
        words = name.split()
        if len(words) < 2 or self._KEYWORDS.intersection(words):
            return None
        parts = []
        for word in words:
            try:
                known = adapt(Style.parse(word), self._mode)
            except errors.StyleSyntaxError:
                known = self._styles.get(word)
                if known is None:
                    return None
            parts.append(known)
        return Style.combine(parts)
