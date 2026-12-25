"""The single source of UI colors for the whole CLI.

Every surface (the Rich console theme, the prompt / slash menu / status
bar, the full-screen Agents view, Markdown) derives its colors from the
role palettes below instead of carrying its own hex values. ``PALETTES``
is the base table; per-user overrides written by the ``/theme`` TUI live
in ``~/.laintas/theme_custom.json`` and are layered on top by
``palette()``.

Fixed output spelled the old way (``[dim]``, ``[yellow]``, ``style="cyan"``)
is rerouted onto the palette by ``adapt`` and ``StyleResolver``: those
names would otherwise render with the terminal's 16-color palette and the
faint attribute, which is where washed-out output came from. The CLI
never repaints the terminal, and the ``body`` / ``heading`` / ``path``
roles are empty by default, meaning "keep the terminal's own foreground";
a user override in the TUI can pin them to an explicit hex.

Nothing else is recolored: explicit RGB values and styles that paint a
background pass through ``adapt``, and tool rows, thinking notes and
model output render inside ``authored_styles``, which skips the resolver.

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
PALETTES = {
    "dark": {
        "body": "", "heading": "", "path": "",
        "muted": "#a3adb8", "subtle": "#8e98a4", "faint": "#484f58",
        "chrome_subtle": "#6e7681",
        "success": "#56d364", "warning": "#e3b341", "error": "#ff7b72",
        "error_strong": "#f85149", "warning_deep": "#d29922",
        "info": "#79d8e0", "link": "#58a6ff",
        "agent": "#b9a3ff", "agent_ui": "#a78bfa",
        "accent": "#3fb950", "accent_dim": "#2ea043",
        "accent_bright": "#4ade80", "accent_mid": "#238636",
        "code": "#ffa657", "violet": "#d2a8ff", "violet_deep": "#a371f7",
        "rule": "#586069", "track": "#484f58",
        "plate_fg": "#e6edf3", "plate_bg": "#161b22",
        "selected_fg": "#f0f6fc", "selected_bg": "#21262d",
        "menu_fg": "#c9d1d9", "menu_meta": "#8b949e",
    },
    "light": {
        "body": "", "heading": "", "path": "",
        "muted": "#57606a", "subtle": "#626a73", "faint": "#818b98",
        "chrome_subtle": "#6e7781",
        "success": "#17752f", "warning": "#8a5a00", "error": "#cf222e",
        "error_strong": "#cf222e", "warning_deep": "#9a6700",
        "info": "#0f6f78", "link": "#0969da",
        "agent": "#7a44d6", "agent_ui": "#8250df",
        "accent": "#176f2c", "accent_dim": "#238636",
        "accent_bright": "#116329", "accent_mid": "#1a7f37",
        "code": "#953800", "violet": "#8250df", "violet_deep": "#8250df",
        "rule": "#afb8c1", "track": "#d0d7de",
        "plate_fg": "#24292f", "plate_bg": "#f6f8fa",
        "selected_fg": "#24292f", "selected_bg": "#d0d7de",
        "menu_fg": "#24292f", "menu_meta": "#57606a",
    },
}

#: Roles the /theme TUI offers, in display order. Paired roles (a painted
#: background and its text) are edited through their two entries here;
#: the TUI groups them visually.
TUI_ROLES = (
    "body", "heading", "muted", "subtle", "faint",
    "accent", "accent_bright", "success", "warning", "error",
    "info", "link", "agent_ui", "code",
    "plate_bg", "plate_fg", "selected_bg", "selected_fg",
    "menu_meta",
)

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _custom_home() -> Path:
    """LAINTAS_HOME, mirrored from paths.py (this module stays stdlib-only)."""
    return Path(os.environ.get(
        "LAINTAS_HOME", str(Path.home() / ".laintas"))).expanduser()


def custom_path() -> Path:
    return _custom_home() / "theme_custom.json"


_custom_cache: dict = {"path": None, "mtime": None, "data": None}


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
    load_custom()  # re-read so the cache matches what is on disk


def scale_brightness(hexcode: str, factor: float) -> str:
    """Scale a #rrggbb color's lightness by factor, keeping hue/saturation."""
    if not _HEX_RE.match(hexcode or ""):
        return hexcode
    red, green, blue = (int(hexcode[i:i + 2], 16) / 255 for i in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(red, green, blue)
    lightness = min(1.0, max(0.0, lightness * factor))
    red, green, blue = colorsys.hls_to_rgb(hue, lightness, saturation)
    return "#%02x%02x%02x" % (round(red * 255), round(green * 255), round(blue * 255))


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


#: Built palettes, keyed by (mode, custom file path, custom file mtime).
#: ``color()`` is called per style per render, and rebuilding meant a
#: ``stat()`` plus up to 28 brightness scalings for every single lookup.
#: The custom file's mtime is part of the key, so a /theme edit (which
#: rewrites the file, and whose save path also resets the load cache)
#: invalidates naturally. Callers get a copy, so nobody can mutate the
#: cached palette.
_palette_cache: dict = {}


def palette(mode: str | None = None) -> dict:
    """The full role palette for a mode, with user overrides applied.

    The per-mode "global" factor scales every hex role's brightness;
    per-role overrides then pin individual roles to the exact hex the
    user picked in the TUI.
    """
    mode = mode or _active
    custom = load_custom()
    key = (mode, _custom_cache.get("path"), _custom_cache.get("mtime"))
    cached = _palette_cache.get(key)
    if cached is not None:
        return dict(cached)
    base = PALETTES.get(mode, PALETTES["dark"])
    entry = custom.get(mode) or {}
    factor = entry.get("global", 1.0)
    out = {}
    for role, value in base.items():
        if value and factor != 1.0:
            value = scale_brightness(value, factor)
        out[role] = value
    for role, value in (entry.get("roles") or {}).items():
        if role in out:
            out[role] = value
    _palette_cache.clear()
    _palette_cache[key] = out
    return dict(out)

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
            "markdown.code": "", "markdown.code_block": "",
        })
        return styles
    styles.update({
        "foreground": p["body"], "path": p["path"],
        "muted": p["muted"], "subtle": p["subtle"],
        "success": p["success"], "warning": p["warning"],
        "error": "bold " + p["error"],
        "info": p["info"], "agent": p["agent"],
        "accent": p["accent"], "accent.dim": p["accent_dim"], "glyph": p["accent"],
        "rule": p["rule"], "track": p["track"],
        "surface": f"{p['plate_fg']} on {p['plate_bg']}",
        "selected": f"bold {p['selected_fg']} on {p['selected_bg']}",
        "markdown.code": p["body"], "markdown.code_block": p["body"],
        # Rich quotes in magenta, which here is the agent identity color.
        "markdown.block_quote": "italic " + p["muted"],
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
