"""Terminal-native views for agent evidence, documents, and operations.

The module owns one prompt_toolkit Application for an entire browsing session.
It supports responsive split/single-pane layouts, fuzzy search, lazy details,
in-place resource actions, live refresh, status feedback, and styled content.
Command handlers provide data and behavior; they do not build terminal layouts.
The presentation layer deliberately supports three product-specific idioms:
``timeline`` for AI/tool evidence, ``document`` for long-form knowledge, and
``operations`` for mutable runtime resources.
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
import os
import re
import shutil
import threading
import time
from typing import Any, Callable, Iterable, Optional, Union

from prompt_toolkit.application import Application
from prompt_toolkit.buffer import Buffer
from prompt_toolkit.filters import Condition
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import (
    ConditionalContainer, Dimension, DynamicContainer, HSplit, Layout, VSplit,
    Window)
from prompt_toolkit.layout.controls import BufferControl, FormattedTextControl
from prompt_toolkit.layout.processors import BeforeInput
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth

import terminal_arbiter
from terminal_layout import (
    fit_hints, fit_line, iter_wrapped_fragments, themed_style, wrap_fragments)


_MARKUP_RE = re.compile(r"\[/?[^\]]+\]")
#: ANSI SGR / OSC / single-char escape sequences plus bare carriage return.
#: Stripping these (rather than dropping only the ESC byte) is what stops
#: ``\x1b[31m`` from surviving as a visible ``[31m`` residue in the browser.
_ANSI_RE = re.compile(
    r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07|\x1b[@-Z\\-~]|\x1b[()][AB12]|\x0d")


def clean_ansi(value: Any) -> str:
    """Remove ANSI escape sequences and bare CR from one display value.

    This is the single sanitizer every render path (list, detail, timeline,
    search indexing) routes through, so all ResourceBrowser call sites —
    /told browse included — share the same behaviour.
    """
    return _ANSI_RE.sub("", str(value or "")).replace("\r", "")


def plain(value: Any) -> str:
    """Remove ANSI escapes, Rich markup, and control characters."""
    # ANSI first: the markup regex would otherwise swallow the "[" of an
    # SGR like "\x1b[0m", leaving a bare ESC that mis-triggers the single-char
    # escape branch and eats the following letter (e.g. "\x1br" -> "r").
    text = _MARKUP_RE.sub("", clean_ansi(str(value or "")))
    return "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)


def fuzzy_match(text: str, query: str) -> bool:
    """Fast subsequence match used by every resource screen."""
    query = query.casefold().strip()
    if not query:
        return True
    cursor = iter(text.casefold())
    return all(any(char == candidate for candidate in cursor) for char in query)


def display_width(value: Any) -> int:
    return sum(max(0, get_cwidth(char)) for char in str(value or ""))


def truncate_display(value: Any, width: int, suffix: str = "") -> str:
    """Clamp text by terminal cell width, including CJK/full-width glyphs."""
    text = str(value or "")
    width = max(0, int(width))
    if display_width(text) <= width:
        return text
    suffix_width = display_width(suffix)
    budget = max(0, width - suffix_width)
    out = []
    used = 0
    for char in text:
        char_width = max(0, get_cwidth(char))
        if used + char_width > budget:
            break
        out.append(char)
        used += char_width
    return "".join(out) + (suffix if width >= suffix_width else "")


@dataclass(frozen=True)
class UILine:
    text: str
    style: str = "class:detail"
    level: int = 1
    #: Verdict recorded by the producer: "", "ok" or "failed". Display-only —
    #: a line without one is rendered neutral rather than guessed as success.
    state: str = ""


class _DetailLines(list):
    """Mutable source lines with constant-time render-cache invalidation."""

    def __init__(self, values=()):
        super().__init__(values)
        self.version = object()

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.version = object()

    def __delitem__(self, key):
        super().__delitem__(key)
        self.version = object()

    def append(self, value):
        super().append(value)
        self.version = object()

    def extend(self, values):
        self.version = object()
        super().extend(values)

    def insert(self, index, value):
        super().insert(index, value)
        self.version = object()

    def pop(self, index=-1):
        value = super().pop(index)
        self.version = object()
        return value

    def remove(self, value):
        super().remove(value)
        self.version = object()

    def clear(self):
        super().clear()
        self.version = object()

    def reverse(self):
        super().reverse()
        self.version = object()

    def sort(self, *args, **kwargs):
        self.version = object()
        super().sort(*args, **kwargs)

    def __iadd__(self, values):
        self.extend(values)
        return self

    def __imul__(self, count):
        super().__imul__(count)
        self.version = object()
        return self


@dataclass
class UIDetail:
    title: str
    subtitle: str = ""
    lines: list[UILine] = field(default_factory=list)
    start_line: int = 0
    kind: str = ""
    collapsible: bool = False
    expanded_sections: set[int] = field(default_factory=set)

    def __setattr__(self, name, value):
        if name == "lines" and not isinstance(value, _DetailLines):
            value = _DetailLines(value)
        super().__setattr__(name, value)

    @classmethod
    def text(cls, title: str, content: Any, subtitle: str = "",
             style: str = "class:detail") -> "UIDetail":
        lines = str(content if content is not None else "(empty)").splitlines()
        return cls(title=title, subtitle=subtitle,
                   lines=[UILine(line, style) for line in lines] or [UILine("(empty)")])


@dataclass
class UIItem:
    key: str
    title: str
    subtitle: str = ""
    status: str = ""
    status_style: str = "class:muted"
    badge: str = ""
    payload: Any = None
    search_text: str = ""
    ordinal: str = ""

    def haystack(self) -> str:
        return " ".join((self.title, self.subtitle, self.status,
                         self.badge, self.search_text))


@dataclass(frozen=True)
class UIAction:
    key: str
    name: str
    label: str
    handler: Optional[Callable[[Optional[UIItem]], "UIActionResult"]] = None
    style: str = "class:accent"
    allow_empty: bool = False


@dataclass
class UIActionResult:
    message: str = ""
    message_style: str = "class:success"
    refresh: bool = False
    close: bool = False
    value: Any = None
    detail: Optional[UIDetail] = None


@dataclass(frozen=True)
class UIOutcome:
    action: str
    item: Optional[UIItem] = None
    value: Any = None


ItemLoader = Callable[[], Iterable[UIItem]]
DetailLoader = Callable[[UIItem], UIDetail]
AssistantHandler = Callable[
    [Optional[UIItem], Optional[UIDetail], str, threading.Event], Any]


_STYLE = Style.from_dict({
    # Reuse the main CLI's green/red/violet system. Green identifies active
    # navigation and successful work, red remains destructive/error-only, and
    # violet separates user/tool/code material without reintroducing blue.
    "root": "bg:#0d1117 #e6edf3",
    "header": "bg:#161b22 #e6edf3",
    "header.brand": "bg:#161b22 #4ade80 bold",
    "header.path": "bg:#161b22 #6e7681",
    "header.meta": "bg:#161b22 #8b949e",
    "pane.header": "bg:#161b22 #8b949e bold",
    "pane.header.focus": "bg:#161b22 #4ade80 bold",
    "border": "#30363d",
    "border.focus": "#2ea043",
    "list": "bg:#0d1117 #e6edf3",
    "list.selected": "bg:#21262d #f0f6fc",
    "list.marker": "#3fb950 bold",
    "list.title": "#e6edf3",
    "list.title.selected": "#f0f6fc bold",
    "list.subtitle": "#8b949e",
    "list.badge": "#a78bfa bold",
    "muted": "#8b949e",
    "accent": "#3fb950 bold",
    "success": "#4ade80",
    "warning": "#e3b341",
    "error": "#f85149 bold",
    "detail": "#c9d1d9",
    "detail.title": "#f0f6fc bold",
    "detail.subtitle": "#8b949e",
    "detail.add": "#4ade80 bg:#102619",
    "detail.delete": "#ff7b72 bg:#2d1518",
    "detail.heading": "#4ade80 bold",
    "detail.code": "#d2a8ff",
    "timeline.rail": "#31533a",
    "timeline.user": "#d2a8ff bold",
    "timeline.ai": "#4ade80 bold",
    "timeline.tool": "#a78bfa bold",
    "search": "bg:#161b22 #f0f6fc",
    "search.prompt": "bg:#161b22 #4ade80 bold",
    "search.match": "bg:#3b275f #f0f6fc bold",
    "search.match.current": "bg:#238636 #ffffff bold",
    "assistant": "bg:#161b22 #f0f6fc",
    "assistant.prompt": "bg:#161b22 #a78bfa bold",
    "footer": "bg:#161b22 #8b949e",
    "footer.key": "bg:#161b22 #e6edf3 bold",
    "help": "bg:#161b22 #c9d1d9",
    "help.heading": "bg:#161b22 #4ade80 bold",
})

_PRESENTATIONS = frozenset({"timeline", "document", "operations"})
_PANE_LABELS = {
    "timeline": ("CONVERSATIONS", "EVIDENCE STREAM"),
    "document": ("LIBRARY", "DOCUMENT"),
    "operations": ("RESOURCES", "INSPECTOR"),
}


def _browser_style() -> Style:
    """Keep resource screens readable with the terminal's active theme."""
    return themed_style(_STYLE)


class _MouseControl(FormattedTextControl):
    """Formatted control with a small version-compatible mouse hook."""

    def __init__(self, *args, mouse_callback=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._mouse_callback = mouse_callback

    def mouse_handler(self, mouse_event):
        if self._mouse_callback is not None:
            return self._mouse_callback(mouse_event)
        return NotImplemented


class ResourceBrowser:
    """Responsive list/detail application with optional in-place actions."""

    def __init__(self, *, title: str, load_items: ItemLoader,
                 load_detail: Optional[DetailLoader] = None,
                 actions: Iterable[UIAction] = (),
                 primary_action: str = "view",
                 primary_label: Union[str, Callable[[Optional[UIItem]], str]] = "View",
                 searchable: bool = True,
                 refresh_interval: Optional[float] = None,
                 empty_message: str = "Nothing here yet.",
                 initial_key: str = "", presentation: str = "operations",
                 pane_labels: Optional[tuple[str, str]] = None,
                 collapsible_detail: bool = False,
                 assistant_handler: Optional[AssistantHandler] = None,
                 assistant_placeholder: str = "Ask about this context",
                 assistant_label: str = "AI",
                 input=None, output=None):
        self.title = title
        self.load_items = load_items
        self.load_detail = load_detail
        self.actions = list(actions)
        self.primary_action = primary_action
        self.primary_label = primary_label
        self.searchable = searchable
        self.refresh_interval = refresh_interval
        self.empty_message = empty_message
        self.initial_key = initial_key
        self.presentation = (presentation if presentation in _PRESENTATIONS
                             else "operations")
        self.pane_labels = pane_labels or _PANE_LABELS[self.presentation]
        self.collapsible_detail = bool(collapsible_detail)
        self.assistant_handler = assistant_handler
        self.assistant_placeholder = assistant_placeholder
        self.assistant_label = assistant_label
        self._input = input
        self._output = output

        self.items: list[UIItem] = []
        self.filtered: list[UIItem] = []
        self.selected = 0
        self.list_scroll = 0
        self.detail_scroll = 0
        self.selected_section = 0
        self._detail_cursor = 0
        self.detail: Optional[UIDetail] = None
        self.detail_key = ""
        self.detail_cache: dict[str, UIDetail] = {}
        self.mode = "list"       # narrow screens: list | detail
        self.focus = "list"      # wide screens: list | detail
        self.status = ""
        self.status_style = "class:muted"
        self.search_active = False
        self.assistant_active = False
        self.assistant_busy = False
        self._assistant_interrupt = threading.Event()
        self._assistant_thread: Optional[threading.Thread] = None
        self._assistant_request = 0
        self.search_scope = "list"
        self._list_query = ""
        self._detail_query = ""
        self._detail_search_key = ""
        self._detail_matches: list[tuple[int, int, int]] = []
        self._detail_matches_by_line = {}
        self._detail_match_index = -1
        self._search_return_scroll = 0
        self.help_open = False
        self._help_return_focus = "list"
        self._help_return_mode = "list"
        self._last_loaded = 0.0
        self._last_selected_key = initial_key
        self._running = False
        self._closed = False
        self._help_scroll = 0
        self._detail_rows_cache = None
        self._detail_headings_cache = None
        self._detail_end_task = None
        self._detail_end_request = 0
        self._detail_end_status = None
        self._filter_return_key = ""
        self._filter_return_scroll = 0
        self._filter_return_query = ""
        self._last_wide = self.is_wide
        self._last_width = shutil.get_terminal_size((100, 30)).columns
        self._lock = threading.RLock()

        self.search = Buffer(name="resource_search", multiline=False)
        self.search.on_text_changed += self._on_search_changed
        self.assistant = Buffer(name="resource_assistant", multiline=False)
        self._build_application()

    @property
    def is_wide(self) -> bool:
        return shutil.get_terminal_size((100, 30)).columns >= 104

    def _selected_item(self) -> Optional[UIItem]:
        if not self.filtered:
            return None
        self.selected = max(0, min(self.selected, len(self.filtered) - 1))
        return self.filtered[self.selected]

    def _body_height(self) -> int:
        rows = shutil.get_terminal_size((100, 30)).lines
        return max(1, rows - 4 - bool(self.status) - self.search_active
                   - bool(self.assistant_handler)
                   - bool(self._list_query and not self.search_active)
                   - bool(self.detail and self.detail.subtitle and not self.help_open
                          and (self.is_wide or self.mode == "detail")))

    def _pane_width(self, pane: str) -> int:
        width = shutil.get_terminal_size((100, 30)).columns
        left = max(32, int(width * 0.38))
        return max(1, (left if pane == "list" else width - left - 1)
                   if self.is_wide else width)

    def _resize_focus(self, app) -> None:
        width = shutil.get_terminal_size((100, 30)).columns
        if width != self._last_width:
            self._last_width = width
            cached = self._detail_rows_cache
            if (self.detail and cached and cached[2]
                    and cached[0][0] is self.detail.lines.version):
                source = cached[2][min(self.detail_scroll, len(cached[2]) - 1)]
                self.detail_scroll = self._detail_position(source)
            if self._detail_query and self._detail_matches:
                self._locate_detail_match()
        wide = self.is_wide
        if wide == self._last_wide:
            return
        self._last_wide = wide
        if not wide:
            self.mode = "detail" if self.help_open or self.focus == "detail" else "list"
        if not self.search_active and not self.assistant_active:
            self._focus_pane(self.focus, app)

    def reload(self, *, preserve: bool = True) -> None:
        with self._lock:
            selected = self._selected_item()
            selected_key = selected.key if preserve and selected else self._last_selected_key
            try:
                self.items = list(self.load_items() or ())
                self.status = ""
            except Exception as exc:
                self.items = []
                self.status = f"Could not load items: {type(exc).__name__}: {exc}"
                self.status_style = "class:error"
            self._last_loaded = time.monotonic()
            self._filter(reset=False, selected_key=selected_key)

    def _filter(self, reset: bool = False, selected_key: str = "") -> None:
        query = self._list_query if self.searchable else ""
        self.filtered = [item for item in self.items
                         if fuzzy_match(item.haystack(), query)]
        if selected_key:
            index = next((i for i, item in enumerate(self.filtered)
                          if item.key == selected_key), None)
            if index is not None:
                self.selected = index
            elif reset:
                self.selected = 0
        elif reset:
            self.selected = 0
        self.selected = max(0, min(self.selected, max(0, len(self.filtered) - 1)))
        self.list_scroll = min(self.list_scroll, self.selected)
        self._sync_detail()
        if hasattr(self, "app") and self.app.is_running:
            self.app.invalidate()

    def _on_search_changed(self, buffer: Buffer) -> None:
        """Apply the search buffer to the pane from which search was opened."""
        if self.search_scope == "detail":
            self._detail_query = buffer.text
            self._detail_search_key = self.detail_key if buffer.text else ""
            self._rebuild_detail_matches(reset=True)
        else:
            self._list_query = buffer.text
            self._filter(reset=True)

    def _rebuild_detail_matches(self, *, reset: bool) -> None:
        """Index literal, case-insensitive matches in the complete detail."""
        self._detail_matches = []
        self._detail_matches_by_line = {}
        query = self._detail_query
        if self.detail is not None and query:
            pattern = re.compile(re.escape(query), re.IGNORECASE)
            for line_index, line in enumerate(self.detail.lines):
                # Search against the same sanitized text that is rendered, so
                # match offsets align with what the user sees (ANSI escapes in
                # stored tool/shell output would otherwise shift highlighting).
                self._detail_matches.extend(
                    (line_index, match.start(), match.end())
                    for match in pattern.finditer(clean_ansi(line.text)))
            for index, (line_index, start, end) in enumerate(self._detail_matches):
                self._detail_matches_by_line.setdefault(line_index, []).append((index, start, end))
        if not self._detail_matches:
            self._detail_match_index = -1
        elif reset or self._detail_match_index < 0:
            self._detail_match_index = 0
            self._locate_detail_match()
        else:
            self._detail_match_index = min(
                self._detail_match_index, len(self._detail_matches) - 1)
        if hasattr(self, "app") and self.app.is_running:
            self.app.invalidate()

    def _locate_detail_match(self) -> None:
        if not self._detail_matches or self._detail_match_index < 0:
            return
        line_index = self._detail_matches[self._detail_match_index][0]
        if self.detail and self.collapsible_detail and self.detail.collapsible:
            headings = self._detail_headings()
            section = next((i for i in reversed(range(len(headings)))
                            if headings[i] <= line_index), None)
            if section is not None:
                self.selected_section = section
                self.detail.expanded_sections.add(section)
            visible = self._detail_visible_indices()
            if line_index not in visible:
                return
            self._detail_cursor = self._detail_position(line_index)
        source_line = line_index
        line_index = self._detail_position(source_line)
        # Stop at the hit, even if the source line contains megabytes of text.
        index = line_index
        while True:
            rows = self._detail_rows(limit=index + 1)
            if index >= len(rows) or self._detail_row_sources[index] != source_line:
                break
            row = rows[index]
            if any(style == "class:search.match.current" for style, _ in row):
                line_index = index
                break
            index += 1
        # Put the hit near the upper third instead of pinning it to the edge.
        height = self._body_height()
        self.detail_scroll = max(0, line_index - max(0, height // 3))

    def _jump_detail_match(self, delta: int) -> None:
        if not self._detail_matches:
            return
        self._detail_match_index = (
            self._detail_match_index + delta) % len(self._detail_matches)
        self._locate_detail_match()
        if hasattr(self, "app") and self.app.is_running:
            self.app.invalidate()

    def _detail_search_ready(self) -> bool:
        return bool(self._detail_query and self._detail_matches and
                    (self.focus == "detail" or
                     (not self.is_wide and self.mode == "detail")))

    @staticmethod
    def _highlight_fragments(text: str, base_style: str,
                             spans: list[tuple[int, int, bool]]):
        """Split one display string without changing its visible contents."""
        if not spans:
            return [(base_style, text)]
        fragments = []
        cursor = 0
        for start, end, current in spans:
            if start > cursor:
                fragments.append((base_style, text[cursor:start]))
            fragments.append(("class:search.match.current" if current
                              else "class:search.match", text[start:end]))
            cursor = end
        if cursor < len(text):
            fragments.append((base_style, text[cursor:]))
        return fragments

    def _detail_text_fragments(self, line_index: int, text: str,
                               base_style: str):
        spans = [
            (start, end, match_index == self._detail_match_index)
            for match_index, start, end
            in self._detail_matches_by_line.get(line_index, ())
        ]
        return self._highlight_fragments(text, base_style, spans)

    def _list_text_fragments(self, text: str, base_style: str):
        """Highlight the fuzzy subsequence when it is visible in this field."""
        query = self._list_query.casefold().strip()
        if not query:
            return [(base_style, text)]
        positions = []
        start = 0
        folded = text.casefold()
        for char in query:
            found = folded.find(char, start)
            if found < 0:
                return [(base_style, text)]
            positions.append(found)
            start = found + 1
        spans = []
        for position in positions:
            if spans and position == spans[-1][1]:
                spans[-1] = (spans[-1][0], position + 1, False)
            else:
                spans.append((position, position + 1, False))
        return self._highlight_fragments(text, base_style, spans)

    def _sync_detail(self, force: bool = False) -> None:
        item = self._selected_item()
        if item is None or self.load_detail is None:
            self.detail = None
            self.detail_key = ""
            self._detail_matches = []
            self._detail_matches_by_line = {}
            self._detail_match_index = -1
            self._detail_search_key = ""
            return
        # Narrow screens do not render the detail pane while browsing. Avoid
        # expensive file/session reads until the user actually opens an item.
        if not force and not self.is_wide and self.mode != "detail":
            return
        if not force and self.detail_key == item.key and self.detail is not None:
            return
        self._last_selected_key = item.key
        if not force and item.key in self.detail_cache:
            detail = self.detail_cache[item.key]
        else:
            try:
                detail = self.load_detail(item)
            except Exception as exc:
                detail = UIDetail.text(
                    item.title,
                    f"Could not load detail: {type(exc).__name__}: {exc}")
                detail.lines[0] = UILine(detail.lines[0].text, "class:error")
            self.detail_cache[item.key] = detail
        changed_item = bool(
            self._detail_search_key and self._detail_search_key != item.key)
        self.detail = detail
        self.detail_key = item.key
        self.selected_section = 0
        self._detail_cursor = 0
        self.detail_scroll = self._detail_position(max(0, int(detail.start_line or 0)))
        if changed_item:
            self._detail_query = ""
            self._detail_search_key = ""
            self._detail_matches = []
            self._detail_matches_by_line = {}
            self._detail_match_index = -1
        elif self._detail_query:
            # Live managers can replace the detail object for the same stable
            # item. Preserve the query and rebuild offsets against new text.
            self._detail_search_key = item.key
            self._rebuild_detail_matches(reset=False)

    def _move_selection(self, delta: int) -> None:
        if not self.filtered:
            return
        self.selected = max(0, min(len(self.filtered) - 1,
                                   self.selected + delta))
        self._sync_detail()

    def _detail_visible_indices(self) -> list[int]:
        if not self.detail or not (self.collapsible_detail and self.detail.collapsible):
            return list(range(len(self.detail.lines))) if self.detail else []
        visible, section = [], -1
        for index, line in enumerate(self.detail.lines):
            if line.style == "class:detail.heading":
                section += 1; visible.append(index)
            elif section in self.detail.expanded_sections:
                visible.append(index)
        return visible

    def _detail_headings(self) -> list[int]:
        if not self.detail:
            return []
        version = self.detail.lines.version
        if self._detail_headings_cache is None or self._detail_headings_cache[0] is not version:
            headings = [i for i, line in enumerate(self.detail.lines)
                        if line.style == "class:detail.heading"]
            self._detail_headings_cache = (version, headings)
        return self._detail_headings_cache[1]

    def _toggle_detail_section(self, source_line: int) -> None:
        if not self.detail or not self.detail.collapsible: return
        headings = self._detail_headings()
        if source_line in headings:
            section = headings.index(source_line)
            self.selected_section = section
            if section in self.detail.expanded_sections: self.detail.expanded_sections.remove(section)
            else: self.detail.expanded_sections.add(section)
            self._detail_cursor = self._detail_position(source_line)
            self.detail_scroll = self._detail_cursor
            self.app.invalidate()

    def _expand_all_detail(self) -> None:
        if not self.detail or not self.detail.collapsible: return
        count = len(self._detail_headings())
        if len(self.detail.expanded_sections) == count: self.detail.expanded_sections.clear()
        else: self.detail.expanded_sections = set(range(count))
        headings = self._detail_headings()
        if headings:
            self.selected_section = min(self.selected_section, len(headings) - 1)
            self._detail_cursor = self._detail_position(headings[self.selected_section])
            self.detail_scroll = self._detail_cursor
        self.app.invalidate()

    def _move_detail(self, delta: int) -> None:
        if self.help_open:
            self._help_scroll = max(0, self._help_scroll + delta)
            return
        collapsible = bool(self.detail and self.collapsible_detail and self.detail.collapsible)
        start = self._detail_cursor if collapsible else self.detail_scroll
        rows = self._detail_rows(limit=max(1, start + delta + self._body_height()))
        count = len(rows)
        self.detail_scroll = max(0, min(max(0, count - 1), start + delta))
        if rows and collapsible:
            self._detail_cursor = self.detail_scroll
            source_line = self._detail_row_sources[self.detail_scroll]
            headings = self._detail_headings()
            self.selected_section = max(
                0, sum(index <= source_line for index in headings) - 1)

    def _cancel_detail_end(self) -> None:
        """Any newer input takes priority over a pending jump to the end."""
        self._detail_end_request += 1
        if self._detail_end_task is not None:
            self._detail_end_task.cancel()
            self._detail_end_task = None
        self._restore_detail_end_status()

    def _restore_detail_end_status(self) -> None:
        if self._detail_end_status is not None:
            if self.status == "Finding the final lines…":
                self.status, self.status_style = self._detail_end_status
            self._detail_end_status = None

    def _start_detail_end(self) -> None:
        self._cancel_detail_end()
        self._detail_rows(limit=0)
        cache = self._detail_rows_cache
        if cache[4]:
            self._move_detail(len(cache[1]))
            return
        self._detail_end_status = (self.status, self.status_style)
        self.status, self.status_style = "Finding the final lines…", "class:muted"
        request = self._detail_end_request
        self._detail_end_task = self.app.create_background_task(
            self._finish_detail_end(request, cache))

    async def _finish_detail_end(self, request, cache) -> None:
        import asyncio
        try:
            while (self._running and not self.app.is_done
                   and request == self._detail_end_request):
                rows = self._detail_rows(limit=len(cache[1]) + 128)
                if self._detail_rows_cache is not cache:
                    return
                if cache[4]:
                    self.detail_scroll = max(0, len(rows) - self._body_height())
                    if self.detail and self.collapsible_detail and self.detail.collapsible:
                        self._detail_cursor = max(0, len(rows) - 1)
                        self.selected_section = max(0, len(self._detail_headings()) - 1)
                    return
                # Share the input/render loop while indexing a large tail.
                await asyncio.sleep(0)
        finally:
            if request == self._detail_end_request:
                self._detail_end_task = None
                self._restore_detail_end_status()
                if not self._closed and not self.app.is_done:
                    self.app.invalidate()

    def _detail_anchors(self) -> list[int]:
        """Return meaningful navigation stops for the current inspector."""
        if not self.detail:
            return []
        if self.detail.kind == "diff":
            return [index for index, line in enumerate(self.detail.lines)
                    if line.style in {"class:detail.add", "class:detail.delete"}]
        return [index for index, line in enumerate(self.detail.lines)
                if line.style == "class:detail.heading"]

    def _jump_detail_anchor(self, forward: bool = True) -> None:
        if self.detail and self.collapsible_detail and self.detail.collapsible:
            headings = self._detail_headings()
            if headings:
                visible = self._detail_visible_indices()
                anchors = [self._detail_position(index) for index in headings]
                cursor = self._detail_cursor
                if forward:
                    target = next((i for i in anchors if i > cursor), anchors[0])
                else:
                    target = next((i for i in reversed(anchors) if i < cursor), anchors[-1])
                self.selected_section = anchors.index(target)
                self._detail_cursor = target
                self.detail_scroll = target
            return
        anchors = [self._detail_position(index) for index in self._detail_anchors()]
        if not anchors:
            return
        if forward:
            target = next((line for line in anchors
                           if line > self.detail_scroll), anchors[0])
        else:
            target = next((line for line in reversed(anchors)
                           if line < self.detail_scroll), anchors[-1])
        self.detail_scroll = target

    def _list_row_height(self) -> int:
        # Runtime managers favour scan speed; transcripts and documents keep a
        # second line because their context is part of the identity.
        return 1 if self.presentation == "operations" else 2

    def _focus_pane(self, pane: str, app=None) -> None:
        """Keep logical and prompt_toolkit focus synchronized.

        Narrow layouts change visibility dynamically. Both pane windows stay
        in the layout tree (see ``_build_application``), while this guard also
        makes terminal-resize races harmless.
        """
        pane = "detail" if pane == "detail" else "list"
        self.focus = pane
        target_app = app or getattr(self, "app", None)
        target = (getattr(self, "detail_window", None) if pane == "detail"
                  else getattr(self, "list_window", None))
        if target_app is None or target is None:
            return
        try:
            target_app.layout.focus(target)
        except ValueError:
            # A resize can swap the outer responsive container in the same
            # event-loop tick. The next render repairs focus without crashing.
            target_app.invalidate()

    def _execute_action(self, action: UIAction) -> None:
        item = self._selected_item()
        if item is None and not action.allow_empty:
            return
        if action.handler is None:
            self.app.exit(result=UIOutcome(
                action.name, item, item.payload if item is not None else None))
            return
        try:
            result = action.handler(item) or UIActionResult()
        except Exception as exc:
            result = UIActionResult(
                message=f"{action.label} failed: {type(exc).__name__}: {exc}",
                message_style="class:error")
        self.status = result.message
        self.status_style = result.message_style
        if result.detail is not None:
            key = item.key if item is not None else "__action__"
            self.detail_cache[key] = result.detail
            self.detail = result.detail
            self.detail_key = key
            self.detail_scroll = self._detail_position(max(0, result.detail.start_line))
            self.mode = "detail"
            self._focus_pane("detail")
        if result.refresh:
            self.detail_cache.clear()
            self.detail = None
            self.detail_key = ""
            self.reload(preserve=True)
            self.status = result.message
            self.status_style = result.message_style
        if result.close:
            self.app.exit(result=UIOutcome(action.name, item, result.value))

    def _primary(self) -> None:
        item = self._selected_item()
        if item is None:
            return
        action = next((a for a in self.actions
                       if a.name == self.primary_action), None)
        if action is not None:
            self._execute_action(action)
            return
        if self.primary_action != "view":
            self.app.exit(result=UIOutcome(
                self.primary_action, item, item.payload))
            return
        self.mode = "detail"
        self._focus_pane("detail")
        self._sync_detail(force=True)

    def _list_fragments(self):
        pane_width = self._pane_width("list")
        row_height = self._list_row_height()
        visible_rows = max(1, (self._body_height() - 1) // row_height)
        if self.selected < self.list_scroll:
            self.list_scroll = self.selected
        if self.selected >= self.list_scroll + visible_rows:
            self.list_scroll = self.selected - visible_rows + 1
        start = max(0, self.list_scroll)
        end = min(len(self.filtered), start + visible_rows)
        fragments = []
        if not self.filtered:
            if self.status_style == "class:error" and self.status:
                message = "Could not load this list."
                next_action = "Press Ctrl+R to retry or Esc to close."
            elif self.items:
                message = "No matches for this filter."
                next_action = "Press / to edit the filter or Esc to clear it."
            else:
                message = self.empty_message
                next_action = "Press ? for available actions or Esc to close."
            rows = wrap_fragments([("class:detail.title", message + "\n\n"),
                                   ("class:muted", next_action)], max(1, pane_width - 4))
            return [(style, "  " + value if index == 0 else value)
                    for row in rows for index, (style, value) in enumerate(row + [("", "\n")])]
        for index in range(start, end):
            item = self.filtered[index]
            selected = index == self.selected
            base = "class:list.selected" if selected else "class:list"
            marker = "›" if selected else " "
            badge = f"{plain(item.badge).upper()}  " if item.badge else ""
            status = f"  {item.status}" if item.status else ""
            ordinal = item.ordinal or (
                f"{len(self.filtered) - index:02d}  "
                if self.presentation == "timeline" else "")
            max_title = max(
                1, pane_width - display_width(status)
                - display_width(badge) - display_width(ordinal) - 7)
            title = truncate_display(
                plain(item.title).replace("\n", " "), max_title)
            subtitle = plain(item.subtitle).replace("\n", " ")
            fragments.extend([
                ("class:list.marker" if selected else base, f" {marker} "),
                ("class:muted", ordinal),
                ("class:list.badge" if item.badge else base, badge),
            ])
            fragments.extend(self._list_text_fragments(
                title,
                "class:list.title.selected" if selected
                else "class:list.title"))
            if self.presentation == "operations" and subtitle:
                inline_width = max(
                    0, pane_width - display_width(title) - display_width(status)
                    - display_width(badge) - 9)
                if inline_width >= 8:
                    fragments.extend([
                        ("class:muted", "  —  "),
                    ])
                    fragments.extend(self._list_text_fragments(
                        truncate_display(subtitle, inline_width),
                        "class:list.subtitle"))
            fragments.extend([
                (item.status_style if item.status else base, status),
                (base, "\n"),
            ])
            if self.presentation != "operations":
                fragments.extend([
                    ("class:timeline.rail" if self.presentation == "timeline"
                     else base,
                     "     │ " if self.presentation == "timeline" else "     "),
                ])
                fragments.extend(self._list_text_fragments(
                        truncate_display(subtitle, max(1, pane_width - 8)),
                    "class:list.subtitle"))
                fragments.append(("class:list.subtitle", "\n"))
        if end < len(self.filtered):
            fragments.append(("class:muted", f"     ↓ {len(self.filtered) - end} more\n"))
        return fragments

    def _list_mouse(self, mouse_event):
        """Make rows genuinely clickable instead of merely enabling mouse mode."""
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self._move_selection(-2)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self._move_selection(2)
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_UP:
            index = (self.list_scroll
                     + max(0, mouse_event.position.y // self._list_row_height()))
            if index < len(self.filtered):
                self.selected = index
                self.focus = "list"
                if not self.is_wide:
                    self.mode = "detail"
                    self._focus_pane("detail")
                    self._sync_detail(force=True)
                else:
                    self._sync_detail()
                self.app.invalidate()
            return None
        return NotImplemented

    def _iter_detail_rows(self, width):
        detail = self.detail
        if detail is None:
            for row in iter_wrapped_fragments(
                    [("class:muted", "\n  Select an item to see its details.\n")], width):
                yield row, 0
            return
        section = -1
        collapsible = self.collapsible_detail and detail.collapsible
        for line_index, line in enumerate(detail.lines):
            heading = line.style == "class:detail.heading"
            if heading:
                section += 1
            elif collapsible and section not in detail.expanded_sections:
                continue
            fragments = []
            if self.presentation == "timeline" and detail.kind != "diff":
                upper = line.text.upper()
                if heading:
                    if line.state == "failed":
                        glyph, style = "✗", "class:timeline.failed"
                    elif line.state == "ok":
                        glyph, style = "✓", "class:timeline.tool"
                    elif upper.startswith(("PROMPT", "USER")):
                        glyph, style = "●", "class:timeline.user"
                    elif upper.startswith(("AI", "ASSISTANT")):
                        glyph, style = "●", "class:timeline.ai"
                    else:
                        glyph, style = "├", "class:timeline.tool"
                    if self.collapsible_detail and detail.collapsible:
                        marker = "▼" if section in detail.expanded_sections else "▶"
                        fragments.append((style, f" {marker}{glyph} "))
                    else:
                        fragments.append((style, f" {glyph} "))
                    fragments.extend(self._detail_text_fragments(
                        line_index, plain(line.text), style))
                    fragments.append((style, "\n"))
                elif not line.text:
                    fragments.append(("class:timeline.rail", " │\n"))
                else:
                    fragments.append(("class:timeline.rail", " │  "))
                    base_style = ("class:detail.failed" if line.state == "failed"
                            else (line.style or "class:detail"))
                    fragments.extend(self._detail_text_fragments(
                        line_index, clean_ansi(line.text), base_style))
                    fragments.append((base_style, "\n"))
            else:
                prefix = "   " if self.presentation == "document" else " "
                base_style = ("class:detail.failed" if line.state == "failed"
                            else (line.style or "class:detail"))
                fragments.append((base_style, prefix))
                fragments.extend(self._detail_text_fragments(
                    line_index, clean_ansi(line.text), base_style))
                fragments.append((base_style, "\n"))
            for row in iter_wrapped_fragments(fragments, width):
                yield row, line_index

    def _detail_rows(self, *, limit=None, source_line=None):
        """Extend the row index only as far as the requested viewport needs."""
        detail = self.detail
        width = max(1, self._pane_width("detail") - 1)
        key = (detail.lines.version if detail else None, width, self.presentation,
               detail.kind if detail else None,
               bool(detail and detail.collapsible), self.collapsible_detail,
               tuple(sorted(detail.expanded_sections)) if detail else (),
               self._detail_query, self._detail_match_index)
        if not self._detail_rows_cache or self._detail_rows_cache[0] != key:
            self._detail_rows_cache = [key, [], [], self._iter_detail_rows(width), False]
        _, rows, sources, remaining, exhausted = self._detail_rows_cache
        while ((limit is None or len(rows) < limit)
               and (source_line is None or not sources or sources[-1] < source_line)
               and not exhausted):
            try:
                row, source = next(remaining)
            except StopIteration:
                self._detail_rows_cache[4] = True
                break
            rows.append(row)
            sources.append(source)
        self._detail_row_sources = sources
        return rows

    def _detail_position(self, source_line: int) -> int:
        self._detail_rows(source_line=source_line)
        index = bisect_left(self._detail_row_sources, source_line)
        return index if (index < len(self._detail_row_sources)
                         and self._detail_row_sources[index] == source_line) else 0

    def _detail_fragments(self):
        if self.help_open:
            return self._help_fragments()
        height = self._body_height()
        rows = self._detail_rows(limit=self.detail_scroll + height)
        self.detail_scroll = max(0, min(self.detail_scroll, max(0, len(rows) - height)))
        heading = None
        if (self.detail and self.collapsible_detail and self.detail.collapsible
                and self.presentation == "timeline" and self.detail.kind != "diff"):
            headings = self._detail_headings()
            if 0 <= self.selected_section < len(headings):
                heading = headings[self.selected_section]
        fragments = []
        for index in range(self.detail_scroll, min(len(rows), self.detail_scroll + height)):
            selected = heading is not None and self._detail_row_sources[index] == heading
            fragments.extend((style + " reverse" if selected and style.startswith("class:timeline.") else style, value)
                             for style, value in rows[index])
            fragments.append(("", "\n"))
        return fragments

    def _help_fragments(self):
        rows = [
            ("NAVIGATION", "↑/↓ or j/k  move    g/G  first/last    PgUp/PgDn  page"),
            ("VIEW", "Enter  open/focus    Tab  switch pane    [/ ]  section"),
        ]
        if self.collapsible_detail:
            rows.append(("READ", "↑/↓  scroll    [/]  select section    Enter  expand/collapse    p  read next    x  expand/collapse all"))
        if self.searchable:
            rows.append(("SEARCH", "/  find in focused pane    n/N  next/previous match"))
        if self.assistant_handler is not None:
            rows.append((self.assistant_label, "a  focus input    Enter  submit    Esc  return"))
        action_text = "    ".join(
            f"{'Enter' if action.key == 'enter' else action.key}  {action.label}"
            for action in self.actions
        )
        if action_text:
            rows.append(("ACTIONS", action_text))
        rows.append(("REFRESH", "Ctrl+R  reload the list"))
        if self.status:
            rows.append(("LAST RESULT", plain(self.status)))
        rows.append(("CLOSE", "?  close help    q  close screen"))
        fragments = [("class:help.heading", " KEYBOARD\n"),
                     ("class:border", " ───────────────────────────────────────\n")]
        for heading, body in rows:
            fragments.extend([
                ("class:help.heading", f" {heading}\n"),
                ("class:help", f"   {body}\n\n"),
            ])
        physical = wrap_fragments(fragments, max(1, self._pane_width("detail") - 1))
        height = self._body_height()
        self._help_scroll = min(self._help_scroll, max(0, len(physical) - height))
        return [(style, value) for row in physical[self._help_scroll:self._help_scroll + height]
                for style, value in row + [("", "\n")]]

    def _detail_mouse(self, mouse_event):
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self._move_detail(-3)
            return None
        if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self._move_detail(3)
            return None
        if mouse_event.event_type == MouseEventType.MOUSE_UP and self.detail and self.detail.collapsible:
            pos = self.detail_scroll + max(0, mouse_event.position.y)
            self._detail_rows(limit=pos + 1)
            if pos < len(self._detail_row_sources):
                self._toggle_detail_section(self._detail_row_sources[pos])
            return None
        return NotImplemented

    def _header_fragments(self):
        count = len(self.filtered)
        total = len(self.items)
        scope = f"{count}/{total}" if count != total else str(total)
        mode = "DETAIL" if (not self.is_wide and self.mode == "detail") else "BROWSE"
        width = shutil.get_terminal_size((100, 30)).columns
        suffix = f"  {scope} · {mode}"
        prefix = "  LAINTAS / " if width >= 80 else "  "
        available = max(1, width - display_width(prefix + suffix) - 1)
        return [("class:header.brand", prefix),
                ("class:header", truncate_display(plain(self.title).upper(), available, "…")),
                ("class:header.meta", suffix)]

    def _pane_header_fragments(self, pane: str):
        left, right = self.pane_labels
        label = left if pane == "list" else right
        focused = (self.focus == pane or
                   (not self.is_wide and self.mode == pane))
        style = "class:pane.header.focus" if focused else "class:pane.header"
        if pane == "list":
            suffix = f"  {self.selected + 1 if self.filtered else 0}/{len(self.filtered)}"
        elif self.help_open:
            suffix = "  SHORTCUTS"
        elif self.detail:
            suffix = "  " + truncate_display(
                plain(self.detail.title), max(12, shutil.get_terminal_size().columns // 3))
            if self._detail_query:
                current = (self._detail_match_index + 1
                           if self._detail_match_index >= 0 else 0)
                suffix += f"  ·  FIND {current}/{len(self._detail_matches)}"
        else:
            suffix = ""
        return fit_line([(style, f"  {label}{suffix}")], self._pane_width(pane) - 1)

    def _search_prompt_fragments(self):
        label = "Find in detail" if self.search_scope == "detail" else "Filter list"
        return [("class:search.prompt", f"  {label}  ")]

    def _assistant_prompt_fragments(self):
        label = "Working…" if self.assistant_busy else self.assistant_placeholder
        return [("class:assistant.prompt", f"  {self.assistant_label}  {label}  ")]

    def _submit_assistant(self) -> None:
        """Run the optional inspector assistant without blocking terminal repaint."""
        prompt = self.assistant.text.strip()
        if not prompt or self.assistant_handler is None or self.assistant_busy:
            return
        # The strip is an input, not a document: once the text is taken,
        # it is gone, so a second Enter cannot submit the same words
        # twice (a resent command, a duplicated note).
        self.assistant.text = ""
        item, detail = self._selected_item(), self.detail
        self._assistant_interrupt = threading.Event()
        interrupt = self._assistant_interrupt
        self._assistant_request += 1
        request = self._assistant_request
        self.assistant_busy = True
        self.status = ("AI is inspecting the selected context…" if self.assistant_label == "AI"
                       else "Applying command…")
        self.status_style = "class:muted"

        def complete(result=None, error=None) -> None:
            if request != self._assistant_request:
                return
            try:
                if error is not None:
                    raise error
                if isinstance(result, UIActionResult):
                    action_result = result
                elif isinstance(result, UIDetail):
                    action_result = UIActionResult(detail=result)
                else:
                    action_result = UIActionResult(
                        detail=UIDetail.text("AI RESPONSE", result))
                if self._closed or interrupt.is_set():
                    return
                if action_result.refresh:
                    self._refresh_live()
                current = self._selected_item()
                deferred = bool(item is not None and (current is None or current.key != item.key))
                if action_result.detail is not None:
                    if item is not None:
                        self.detail_cache[item.key] = action_result.detail
                    if not deferred:
                        self.detail = action_result.detail
                        self.detail_key = "__assistant__"
                        self.detail_scroll = self._detail_position(max(0, action_result.detail.start_line))
                        self.focus = "detail"
                        if not self.is_wide:
                            self.mode = "detail"
                self.status = action_result.message or (
                    f"{self.assistant_label} response ready for {plain(item.title)}. Select it to read."
                    if deferred and action_result.detail is not None else f"{self.assistant_label} complete")
                self.status_style = action_result.message_style
            except Exception as exc:
                if not self._closed and not interrupt.is_set():
                    self.status = f"{self.assistant_label} failed: {type(exc).__name__}: {exc}"
                    self.status_style = "class:error"
            finally:
                self.assistant_busy = False
                if interrupt.is_set() and not self._closed:
                    self.status = ("AI request cancelled." if self.assistant_label == "AI"
                                   else "Stopped waiting for the command. Refresh to check its result.")
                    self.status_style = "class:muted"
                if hasattr(self, "app") and self.app.is_running:
                    self.app.invalidate()

        def work() -> None:
            result, error = None, None
            try:
                result = self.assistant_handler(item, detail, prompt, interrupt)
            except Exception as exc:
                error = exc
            loop = getattr(self.app, "loop", None)
            if self.app.is_running and loop is not None:
                try:
                    loop.call_soon_threadsafe(lambda: complete(result, error))
                    return
                except RuntimeError:
                    pass  # The application closed between the check and publish.
            complete(result, error)

        self._assistant_thread = threading.Thread(
            target=work, name="resource-ui-assistant", daemon=True)
        self._assistant_thread.start()

    def _current_primary_label(self) -> str:
        if callable(self.primary_label):
            try:
                label = str(self.primary_label(self._selected_item()) or "")
                if label:
                    return label
            except Exception:
                pass
            return "View"
        return str(self.primary_label or "View")

    def _footer_fragments(self):
        width = max(1, shutil.get_terminal_size((100, 30)).columns)
        if self.help_open:
            return fit_hints([("Esc", "Back"), ("↑↓", "Scroll"), ("PgUp/PgDn", "Page")], width, more=None)
        if self.search_active:
            return fit_hints([("Esc", "Cancel"), ("Enter", "Apply"), ("Ctrl+U", "Clear")], width, more=None)
        if self.assistant_active:
            return fit_hints([("Esc", "Cancel" if self.assistant_busy else "Back"),
                              ("Enter", "Run" if self.assistant_label == "Command" else "Send")], width, more=None)
        if not self.is_wide and self.mode == "detail":
            parts = [("Esc", "Back"), ("↑↓", "Scroll"),
                     ("[/]", "Section"), ("Pg", "Page")]
            if self._detail_query:
                parts[0] = ("Esc", "Clear Find")
                parts.insert(1, ("n/N", "Match"))
            parts.extend((action.key, action.label) for action in self.actions
                         if action.name != self.primary_action)
        else:
            parts = [("Esc", "Close")]
            if self.filtered:
                parts.extend([("↵", self._current_primary_label()), ("↑↓", "Navigate")])
            if self.searchable:
                parts.append(("/", "Find"))
            parts.extend((action.key, action.label) for action in self.actions
                         if action.name != self.primary_action)
            if self.is_wide:
                parts.append(("Tab", "Focus"))
                if self.focus == "detail":
                    parts.append(("[/]", "Section"))
                    if self._detail_query:
                        parts.append(("n/N", "Match"))
            parts.append(("?", "Keys"))
        if self.collapsible_detail and self.detail and self.detail.collapsible and (
                self.focus == "detail" or (not self.is_wide and self.mode == "detail")):
            parts = [("↑↓", "Scroll"), ("[/]", "Section"), ("↵", "Expand/Collapse"), ("p", "Next"),
                     ("x", "Expand/Collapse all"), ("Esc", "Back")]
        if self.assistant_handler is not None and not self.assistant_active:
            parts.insert(-1, ("a", {"Command": "Command", "AI": "Ask AI"}.get(
                self.assistant_label, self.assistant_label)))
        escape_label = ("Clear Find" if self._detail_query else
                        "Back" if not self.is_wide and self.mode == "detail" else
                        "Clear filter" if self._list_query else "Close")
        parts = [(key, escape_label if key == "Esc" else label) for key, label in parts]
        if width < 100 or self.collapsible_detail:
            # Closing the view must remain visible when optional actions no
            # longer fit. The full key list remains one ? away.
            exits = [part for part in parts if part[0] == "Esc"]
            parts = exits + [part for part in parts if part[0] != "Esc"]
        return fit_hints(parts, width)

    def _build_application(self) -> None:
        kb = KeyBindings()
        browsing = Condition(
            lambda: not self.search_active and not self.assistant_active)

        @kb.add("up", filter=browsing)
        def _up(event):
            if self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._move_detail(-1)
            else:
                self._move_selection(-1)

        @kb.add("down", filter=browsing)
        def _down(event):
            if self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._move_detail(1)
            else:
                self._move_selection(1)

        @kb.add("k", filter=browsing)
        def _vim_up(event):
            _up(event)

        @kb.add("j", filter=browsing)
        def _vim_down(event):
            _down(event)

        @kb.add("pageup", filter=browsing)
        def _page_up(event):
            if self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._move_detail(-10)
            else:
                self._move_selection(-10)

        @kb.add("pagedown", filter=browsing)
        def _page_down(event):
            if self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._move_detail(10)
            else:
                self._move_selection(10)

        @kb.add("home", filter=browsing)
        def _home(event):
            if self.help_open:
                self._help_scroll = 0
            elif self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self.selected_section = 0
                self._detail_cursor = 0
                self.detail_scroll = 0
            else:
                self.selected = 0
                self._sync_detail()

        @kb.add("end", filter=browsing)
        def _end(event):
            if self.help_open:
                self._help_scroll = 10 ** 12
            elif self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._start_detail_end()
            elif self.filtered:
                self.selected = len(self.filtered) - 1
                self._sync_detail()

        @kb.add("g", filter=browsing)
        def _first(event):
            _home(event)

        @kb.add("G", filter=browsing)
        def _last(event):
            _end(event)

        @kb.add("]", filter=browsing)
        def _next_anchor(event):
            if self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._jump_detail_anchor(True)

        @kb.add("[", filter=browsing)
        def _previous_anchor(event):
            if self.focus == "detail" or (not self.is_wide and self.mode == "detail"):
                self._jump_detail_anchor(False)

        @kb.add("p", filter=browsing)
        def _read_next(event):
            if self.detail and self.detail.collapsible:
                headings=self._detail_headings()
                nxt=next((i for i in range(len(headings)) if i not in self.detail.expanded_sections), None)
                if nxt is not None:
                    self.selected_section = nxt
                    self.detail.expanded_sections.add(nxt); self.detail_scroll=self._detail_position(headings[nxt]); event.app.invalidate()
                    self._detail_cursor = self.detail_scroll

        @kb.add("x", filter=browsing)
        def _expand(event): self._expand_all_detail()

        @kb.add("enter")
        def _enter(event):
            if self.help_open:
                _help(event)
            elif self.assistant_active:
                self._submit_assistant()
            elif self.search_active:
                self.search_active = False
                pane = (self.mode if not self.is_wide else self.focus)
                self._focus_pane(pane, event.app)
            elif self.detail and self.detail.collapsible and (self.focus == "detail" or (not self.is_wide and self.mode == "detail")):
                headings=self._detail_headings()
                if headings:
                    current = max(0, min(len(headings) - 1, self.selected_section))
                    self._toggle_detail_section(headings[current])
                    self.detail_scroll = self._detail_position(headings[current])
                    event.app.invalidate()
            elif not self.is_wide and self.mode == "detail":
                self.mode = "list"
                self._focus_pane("list", event.app)
            else:
                self._primary()

        @kb.add("/", filter=browsing)
        def _search(event):
            if not self.searchable or self.help_open:
                return
            detail_scope = bool(
                not self.help_open and self.detail is not None and
                (self.focus == "detail" or
                 (not self.is_wide and self.mode == "detail")))
            self.search_scope = "detail" if detail_scope else "list"
            if detail_scope:
                self._search_return_scroll = self.detail_scroll
                value = self._detail_query
            else:
                value = self._list_query
                item = self._selected_item()
                self._filter_return_key = item.key if item else ""
                self._filter_return_scroll = self.list_scroll
                self._filter_return_query = value
            self.search_active = True
            self.search.text = value
            self.search.cursor_position = len(value)
            if detail_scope:
                self._rebuild_detail_matches(reset=True)
            event.app.layout.focus(self.search_window)

        @kb.add("tab", filter=browsing)
        def _tab(event):
            if self.help_open:
                return
            if self.is_wide:
                self.focus = "detail" if self.focus == "list" else "list"
                event.app.layout.focus(
                    self.detail_window if self.focus == "detail"
                    else self.list_window)

        @kb.add("?")
        def _help(event):
            if self.search_active or self.assistant_active:
                return
            if not self.help_open:
                self._help_return_focus = self.focus
                self._help_return_mode = self.mode
                self.help_open = True
                self._help_scroll = 0
                if not self.is_wide:
                    self.mode = "detail"
                self._focus_pane("detail", event.app)
            else:
                self.help_open = False
                if not self.is_wide:
                    self.mode = self._help_return_mode
                self._focus_pane(self._help_return_focus, event.app)
            event.app.invalidate()

        @kb.add("escape")
        def _escape(event):
            if self.help_open:
                self.help_open = False
                if not self.is_wide:
                    self.mode = self._help_return_mode
                self._focus_pane(self._help_return_focus, event.app)
            elif self.assistant_active:
                if self.assistant_busy:
                    self._assistant_interrupt.set()
                    self.status = f"Cancelling {self.assistant_label.lower()}…"
                    self.status_style = "class:muted"
                self.assistant_active = False
                pane = (self.mode if not self.is_wide else self.focus)
                self._focus_pane(pane, event.app)
            elif self.search_active:
                restore_detail = self.search_scope == "detail"
                if restore_detail:
                    self.search.text = ""
                    self._detail_query = ""
                    self._detail_search_key = ""
                    self._detail_matches = []
                    self._detail_matches_by_line = {}
                    self._detail_match_index = -1
                    self.detail_scroll = self._search_return_scroll
                else:
                    self.search.text = self._filter_return_query
                    self._list_query = self._filter_return_query
                    self._filter(selected_key=self._filter_return_key)
                    self.list_scroll = self._filter_return_scroll
                self.search_active = False
                pane = (self.mode if not self.is_wide else self.focus)
                self._focus_pane(pane, event.app)
            elif self._detail_query:
                self._detail_query = ""
                self._detail_search_key = ""
                self._detail_matches = []
                self._detail_matches_by_line = {}
                self._detail_match_index = -1
                event.app.invalidate()
            elif not self.is_wide and self.mode == "detail":
                self.mode = "list"
                self._focus_pane("list", event.app)
            elif self._list_query:
                item = self._selected_item()
                self._list_query = ""
                self.search.text = ""
                self._filter(selected_key=item.key if item else "")
            else:
                event.app.exit(result=UIOutcome("cancel"))

        @kb.add("c-u", filter=Condition(lambda: self.search_active))
        def _clear_search(event):
            self.search.text = ""

        @kb.add("r", filter=Condition(lambda: not self.help_open and
                 not self.search_active and not self.assistant_active))
        @kb.add("c-r", filter=Condition(lambda: not self.help_open and
                 not self.search_active and not self.assistant_active))
        def _retry(event):
            self._refresh_live()

        @kb.add("q", filter=browsing)
        @kb.add("c-c")
        def _quit(event):
            event.app.exit(result=UIOutcome("cancel"))

        @kb.add("n", filter=Condition(
            lambda: not self.search_active and not self.assistant_active and
            self._detail_search_ready()))
        def _next_match(event):
            self._jump_detail_match(1)

        @kb.add("N", filter=Condition(
            lambda: not self.search_active and not self.assistant_active and
            self._detail_search_ready()))
        def _previous_match(event):
            self._jump_detail_match(-1)

        for action in self.actions:
            if action.key in {"enter", "escape", "q", "/", "tab"}:
                continue

            action_filter = Condition(
                lambda key=action.key: not self.search_active and
                not self.assistant_active and not self.help_open and not (
                    key in {"n", "N"} and self._detail_search_ready()))

            @kb.add(action.key, filter=action_filter)
            def _action(event, selected_action=action):
                self._execute_action(selected_action)

        @kb.add("a", filter=Condition(
            lambda: self.assistant_handler is not None and
            not self.search_active and not self.assistant_active))
        def _ask_assistant(event):
            self.assistant_active = True
            event.app.layout.focus(self.assistant_window)

        header = Window(
            FormattedTextControl(self._header_fragments), height=1,
            style="class:header", always_hide_cursor=True)
        self.search_window = Window(
            BufferControl(
                buffer=self.search,
                input_processors=[BeforeInput(self._search_prompt_fragments)]),
            height=1, style="class:search")
        search_container = ConditionalContainer(
            self.search_window,
            filter=Condition(lambda: self.searchable and self.search_active))
        self.assistant_window = Window(
            BufferControl(
                buffer=self.assistant,
                input_processors=[BeforeInput(self._assistant_prompt_fragments)]),
            height=1, style="class:assistant")
        assistant_container = ConditionalContainer(
            self.assistant_window,
            filter=Condition(lambda: self.assistant_handler is not None))
        self.list_window = Window(
            _MouseControl(
                self._list_fragments, focusable=True,
                mouse_callback=self._list_mouse),
            style="class:list", always_hide_cursor=True,
            width=Dimension(weight=38))
        self.detail_window = Window(
            _MouseControl(
                self._detail_fragments, focusable=True,
                mouse_callback=self._detail_mouse),
            style="class:root", always_hide_cursor=True, wrap_lines=False,
            width=Dimension(weight=62))
        self.list_header = Window(
            FormattedTextControl(lambda: self._pane_header_fragments("list")),
            height=1, style="class:pane.header", always_hide_cursor=True)
        self.detail_header = Window(
            FormattedTextControl(lambda: self._pane_header_fragments("detail")),
            height=1, style="class:pane.header", always_hide_cursor=True)
        list_pane = HSplit([self.list_header, self.list_window])
        detail_subtitle = ConditionalContainer(Window(
            FormattedTextControl(lambda: fit_line([
                ("class:detail.subtitle", "  " + plain(self.detail.subtitle) if self.detail else "")],
                self._pane_width("detail") - 1)), height=1),
            filter=Condition(lambda: bool(self.detail and self.detail.subtitle and not self.help_open)))
        detail_pane = HSplit([self.detail_header, detail_subtitle, self.detail_window])
        divider = Window(char="│", width=1, style="class:border")
        split = VSplit([
            list_pane,
            divider,
            detail_pane,
        ], padding=0)
        # Keep both narrow panes in the static layout tree and only toggle
        # visibility. This lets prompt_toolkit focus a pane during the same key
        # event that changes ``mode``; a DynamicContainer here made the target
        # window temporarily absent and caused search Enter/Esc crashes.
        narrow = HSplit([
            ConditionalContainer(
                list_pane, filter=Condition(lambda: self.mode == "list")),
            ConditionalContainer(
                detail_pane, filter=Condition(lambda: self.mode == "detail")),
        ])
        body = DynamicContainer(lambda: split if self.is_wide else narrow)
        footer = Window(
            FormattedTextControl(self._footer_fragments), height=1,
            style="class:footer", always_hide_cursor=True)
        status = ConditionalContainer(Window(
            FormattedTextControl(lambda: fit_line([(self.status_style, "  " + plain(self.status))],
                                                 shutil.get_terminal_size((100, 30)).columns - 1)),
            height=1, style="class:footer", always_hide_cursor=True),
            filter=Condition(lambda: bool(self.status)))
        query = ConditionalContainer(Window(
            FormattedTextControl(lambda: fit_line([
                ("class:search.prompt", "  Filter: "),
                ("class:detail", self._list_query),
                ("class:muted", "  ·  Esc clears")],
                shutil.get_terminal_size((100, 30)).columns - 1)), height=1),
            filter=Condition(lambda: bool(self._list_query and not self.search_active)))
        root = HSplit([
            header, search_container, query, body, assistant_container, status, footer])
        io_options = {}
        if self._input is not None:
            io_options["input"] = self._input
        if self._output is not None:
            io_options["output"] = self._output
        self.app = Application(
            layout=Layout(root, focused_element=self.list_window),
            key_bindings=kb, style=_browser_style(), full_screen=True,
            # Static browsers repaint only on input/invalidation. Live managers
            # use the explicit reload task below, avoiding duplicate timers.
            mouse_support=True, refresh_interval=None,
            before_render=self._resize_focus,
            **io_options)
        self.app.ttimeoutlen = 0.1
        self.app.key_processor.before_key_press += lambda _processor: self._cancel_detail_end()

    def _refresh_live(self) -> None:
        """Refresh data without pulling a reader back to the first line."""
        with self._lock:
            key, scroll = self.detail_key, self.detail_scroll
            status, style = self.status, self.status_style
            self.detail_cache.clear()
            self.detail = None
            self.detail_key = ""
            self.reload(preserve=True)
            if self.detail_key == key:
                self.detail_scroll = scroll
            if not self.status:
                self.status, self.status_style = status, style

    def _pre_run(self) -> None:
        self._closed = False
        self.reload(preserve=False)
        self._running = True
        if self.refresh_interval:
            async def _refresh_loop():
                import asyncio
                while self._running and not self.app.is_done:
                    await asyncio.sleep(max(0.2, self.refresh_interval))
                    self._refresh_live()
                    self.app.invalidate()
            self.app.create_background_task(_refresh_loop())

    def run(self) -> UIOutcome:
        """Run one full browser session and restore terminal state on exit."""
        try:
            import laintas_cli
            laintas_cli._clear_stale_running_loop()
        except Exception:
            pass
        try:
            with terminal_arbiter.hold(
                    "resource-browser", terminal_arbiter.Mode.EXTERNAL, timeout=10.0):
                outcome = self.app.run(pre_run=self._pre_run)
            return outcome if isinstance(outcome, UIOutcome) else UIOutcome("cancel")
        except (KeyboardInterrupt, EOFError):
            return UIOutcome("cancel")
        finally:
            self._running = False
            self._closed = True
            self._cancel_detail_end()
            self._assistant_request += 1
            self.assistant_busy = False
            self._assistant_interrupt.set()
            if (self._assistant_thread is not None
                    and self._assistant_thread.is_alive()):
                self._assistant_thread.join(timeout=3.0)
            try:
                import laintas_cli
                laintas_cli._clear_stale_running_loop()
            except Exception:
                pass
