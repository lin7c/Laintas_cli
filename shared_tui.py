"""Interactive full-screen TUI browser for Laintas shared storage (`/shared`).

Keeps all navigation state in :class:`SharedBrowserState` so it is fast (one
listing call, instant in-memory directory drill-down) and unit-testable without
a PTY. Non-interactive terminals automatically fall back to the static listing.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from typing import Callable, Optional

import shared_storage as ss


_KNOWN_DESCRIPTIONS = {
    "helpwo-workspaces": "Helpwow Cloud Workspaces and Helpwo Bot backups",
    "helpwo-workspaces/cloud": "Helpwow Cloud Workspace (pure-frontend cloud storage)",
    "context-envelopes": "Context Envelopes (cross-product conversation hand-overs)",
    "handoff": "CLI handoff checkpoints",
}


@dataclass(frozen=True)
class BrowserRow:
    """One selectable row in the TUI list (either ``..`` or a storage Entry)."""
    entry: Optional[ss.Entry]   # None represents the parent ".." row
    label: str
    is_parent: bool = False

    @property
    def is_dir(self) -> bool:
        return self.is_parent or (self.entry is not None and self.entry.is_dir)

    @property
    def path(self) -> str:
        return "" if self.entry is None else self.entry.path


class SharedBrowserState:
    """Pure state controller for the `/shared` folder-indexed TUI."""

    def __init__(
        self,
        entries: list[ss.Entry],
        usage: Optional[ss.Usage] = None,
        initial_prefix: str = "",
    ):
        self.all_entries: list[ss.Entry] = list(entries)
        self.usage: Optional[ss.Usage] = usage
        self.cwd: str = (initial_prefix or "").replace("\\", "/").strip("/")
        self.cursor: int = 0
        self.scroll: int = 0
        self.filter_text: str = ""
        self.filter_active: bool = False
        self.status_message: str = ""
        self.status_tone: str = "info"  # 'info' | 'ok' | 'warn' | 'error'
        self.pending_delete: Optional[ss.Entry] = None
        self._cursor_memory: dict[str, str] = {}

    def set_data(self, entries: list[ss.Entry], usage: Optional[ss.Usage] = None) -> None:
        selected_path = self.selected_entry().path if self.selected_entry() else ""
        self.all_entries = list(entries)
        if usage is not None:
            self.usage = usage
        self.pending_delete = None
        self._restore_cursor(selected_path)

    def rows(self) -> list[BrowserRow]:
        indexed = ss.index_folder(self.all_entries, self.cwd)
        needle = self.filter_text.strip().lower()
        if needle:
            indexed = [e for e in indexed if needle in e.name.lower()]
        out: list[BrowserRow] = []
        if self.cwd and not needle:
            out.append(BrowserRow(entry=None, label="..", is_parent=True))
        for entry in indexed:
            out.append(BrowserRow(entry=entry, label=f"{entry.name}/" if entry.is_dir else entry.name))
        return out

    def clamp(self) -> list[BrowserRow]:
        current_rows = self.rows()
        if not current_rows:
            self.cursor = 0
            self.scroll = 0
        else:
            self.cursor = max(0, min(self.cursor, len(current_rows) - 1))
        return current_rows

    def selected_row(self) -> Optional[BrowserRow]:
        current_rows = self.clamp()
        if not current_rows:
            return None
        return current_rows[self.cursor]

    def selected_entry(self) -> Optional[ss.Entry]:
        row = self.selected_row()
        return None if row is None else row.entry

    def move(self, delta: int) -> None:
        self.pending_delete = None
        current_rows = self.clamp()
        if not current_rows:
            return
        self.cursor = max(0, min(len(current_rows) - 1, self.cursor + delta))

    def move_home(self) -> None:
        self.pending_delete = None
        self.cursor = 0

    def move_end(self) -> None:
        self.pending_delete = None
        current_rows = self.clamp()
        if current_rows:
            self.cursor = len(current_rows) - 1

    def enter_selected(self) -> Optional[ss.Entry]:
        """Enter the selected folder (or go up on ``..``).

        Returns the selected file :class:`ss.Entry` if the cursor is on a file
        so the caller can decide whether to pull/inspect it, or ``None`` after
        navigating directories.
        """
        self.pending_delete = None
        row = self.selected_row()
        if row is None:
            return None
        if row.is_parent:
            self.go_up()
            return None
        assert row.entry is not None
        if row.entry.is_dir:
            self._cursor_memory[self.cwd] = row.entry.path
            self.cwd = row.entry.path
            self.filter_text = ""
            self.filter_active = False
            self.cursor = 0
            self.scroll = 0
            self.status_message = ""
            return None
        return row.entry

    def go_up(self) -> bool:
        self.pending_delete = None
        if not self.cwd:
            return False
        child_path = self.cwd
        parent = self.cwd.rsplit("/", 1)[0] if "/" in self.cwd else ""
        self.cwd = parent
        self.filter_text = ""
        self.filter_active = False
        self.status_message = ""
        self._restore_cursor(self._cursor_memory.get(parent) or child_path)
        return True

    def _restore_cursor(self, wanted_path: str) -> None:
        current_rows = self.rows()
        if wanted_path:
            for idx, row in enumerate(current_rows):
                if row.path == wanted_path:
                    self.cursor = idx
                    return
        self.cursor = max(0, min(self.cursor, max(0, len(current_rows) - 1)))

    def request_delete(self) -> Optional[ss.Entry]:
        entry = self.selected_entry()
        if entry is None:
            return None
        self.pending_delete = entry
        if entry.is_dir:
            extra = " (system folder!)" if entry.path in _KNOWN_DESCRIPTIONS else ""
            self.status_message = (
                f"Delete folder '{entry.name}/' ({entry.item_count} files){extra}? "
                f"Press y to confirm, any other key to cancel."
            )
        else:
            self.status_message = (
                f"Delete '{entry.name}' ({ss.human_bytes(entry.size)})? "
                f"Press y to confirm, any other key to cancel."
            )
        self.status_tone = "warn"
        return entry

    def deletion_result(self, path: str, removed: Optional[int]) -> None:
        self.pending_delete = None
        if removed is None:
            self.set_status(f"Deletion queued for {path}. Refresh to check progress.")
        else:
            self.remove_local_subtree(path)
            self.set_status(f"Deleted {path} ({removed} objects).", "ok")

    def cancel_delete(self) -> None:
        if self.pending_delete is not None:
            self.pending_delete = None
            self.status_message = "Delete cancelled."
            self.status_tone = "info"

    def set_status(self, message: str, tone: str = "info") -> None:
        self.status_message = message
        self.status_tone = tone

    def breadcrumb(self) -> str:
        return f"/{self.cwd}" if self.cwd else "/"

    def describe_entry(self, entry: ss.Entry) -> str:
        if entry.path in _KNOWN_DESCRIPTIONS:
            return _KNOWN_DESCRIPTIONS[entry.path]
        if entry.path.startswith("helpwo-workspaces/") and entry.path.count("/") == 1:
            return "Helpwo Bot workspace backup"
        return ""

    def remove_local_subtree(self, target_path: str) -> None:
        prefix = f"{target_path}/"
        self.all_entries = [
            e for e in self.all_entries
            if e.path != target_path and not e.path.startswith(prefix)
        ]
        self.pending_delete = None
        self.clamp()


def run_shared_tui(
    client: ss.SharedStorage,
    initial_prefix: str = "",
    *,
    entries: Optional[list[ss.Entry]] = None,
    usage: Optional[ss.Usage] = None,
    local_dir: Optional[str] = None,
    style_factory: Optional[Callable[[], object]] = None,
    run_wrapper: Optional[Callable[[Callable[[], object]], object]] = None,
) -> None:
    """Launch the full-screen prompt_toolkit browser for Laintas Storage."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import DynamicContainer, Dimension, HSplit, Layout, VSplit, Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.mouse_events import MouseEventType
    from prompt_toolkit.styles import Style

    dest_dir = os.path.abspath(local_dir or os.getcwd())
    state = SharedBrowserState(
        entries=entries if entries is not None else client.list(),
        usage=usage if usage is not None else client.usage(),
        initial_prefix=initial_prefix,
    )

    def _term_size() -> tuple[int, int]:
        sz = shutil.get_terminal_size((100, 30))
        return sz.columns, sz.lines

    def _list_height() -> int:
        _, rows = _term_size()
        # Reserve header (2) + separator (1) + filter (1) + footer/status (3)
        return max(5, rows - 7)

    def _sync_scroll(total_rows: int) -> tuple[int, int]:
        vis_h = _list_height()
        if state.cursor < state.scroll:
            state.scroll = state.cursor
        elif state.cursor >= state.scroll + vis_h:
            state.scroll = state.cursor - vis_h + 1
        max_scroll = max(0, total_rows - vis_h)
        state.scroll = max(0, min(state.scroll, max_scroll))
        return state.scroll, min(total_rows, state.scroll + vis_h)

    def _header_fragments():
        cols, _ = _term_size()
        left = f"  Laintas Storage  ·  {state.breadcrumb()}"
        right = ""
        if state.usage is not None:
            used = ss.human_bytes(state.usage.used_bytes)
            limit = ss.human_bytes(state.usage.max_bytes) if state.usage.max_bytes else ""
            right = f"{used} / {limit}  " if limit else f"{used} used  "
        pad = max(2, cols - len(left) - len(right))
        return [
            ("class:title", left),
            ("class:muted", " " * pad + right),
        ]

    def _filter_fragments():
        if state.filter_active:
            return [
                ("class:accent", "  / "),
                ("class:text", state.filter_text),
                ("class:cursor", " "),
                ("class:muted", "   (Enter apply · Esc clear)"),
            ]
        if state.filter_text:
            return [
                ("class:muted", f"  Filter: {state.filter_text}   (/ edit · Esc clear)"),
            ]
        count = len(state.rows())
        noun = "item" if count == 1 else "items"
        return [("class:muted", f"  {count} {noun} in {state.breadcrumb()}")]

    def _list_fragments():
        current_rows = state.clamp()
        if not current_rows:
            msg = "  No matching items." if state.filter_text else "  This folder is empty."
            return [("class:muted", "\n" + msg)]
        cols, _ = _term_size()
        pane_w = int(cols * 0.56) if cols >= 84 else cols
        start, end = _sync_scroll(len(current_rows))
        out = []
        for idx in range(start, end):
            row = current_rows[idx]
            selected = idx == state.cursor
            pointer = "▸ " if selected else "  "
            icon = "↩ " if row.is_parent else ("📁 " if row.is_dir else "📄 ")
            if row.is_parent:
                meta = "parent"
            elif row.is_dir and row.entry is not None:
                c = row.entry.item_count
                meta = f"{c}f · {ss.human_bytes(row.entry.size)}" if c else "empty"
            elif row.entry is not None:
                meta = ss.human_bytes(row.entry.size)
            else:
                meta = ""

            avail = max(12, pane_w - len(pointer) - 4 - len(meta) - 4)
            name = row.label
            if len(name) > avail:
                name = name[: max(1, avail - 1)] + "…"
            gap = max(1, pane_w - len(pointer) - 3 - len(name) - len(meta) - 2)
            row_style = "class:selected" if selected else ("class:folder" if row.is_dir else "class:text")
            meta_style = "class:selected-muted" if selected else "class:muted"
            out.append((row_style, f"{pointer}{icon}{name}"))
            out.append((meta_style, " " * gap + meta + "\n"))
        return out

    def _detail_fragments():
        row = state.selected_row()
        if row is None:
            return [("class:muted", "\n  Nothing selected.")]
        if row.is_parent:
            parent = state.cwd.rsplit("/", 1)[0] if "/" in state.cwd else ""
            return [
                ("class:preview-title", "  Parent folder\n\n"),
                ("class:muted", f"  Target: /{parent}\n"),
                ("class:muted", "  Press Enter or Backspace to go up."),
            ]
        entry = row.entry
        assert entry is not None
        lines = [
            ("class:preview-title", f"  {'📁 ' if entry.is_dir else '📄 '}{entry.name}{'/' if entry.is_dir else ''}\n\n"),
            ("class:muted", "  Path:     "), ("class:preview", f"{entry.path}\n"),
            ("class:muted", "  Type:     "), ("class:preview", f"{'Folder' if entry.is_dir else 'File'}\n"),
        ]
        if entry.is_dir:
            summary = (
                f"{entry.item_count} {'file' if entry.item_count == 1 else 'files'} "
                f"· {ss.human_bytes(entry.size)}"
                if entry.item_count else "Empty"
            )
            lines.extend([("class:muted", "  Contents: "), ("class:preview", f"{summary}\n")])
        else:
            lines.extend([("class:muted", "  Size:     "), ("class:preview", f"{ss.human_bytes(entry.size)}\n")])
        mod = (entry.modified or "")[:19].replace("T", " ") or "—"
        lines.extend([("class:muted", "  Modified: "), ("class:preview", f"{mod}\n")])
        desc = state.describe_entry(entry)
        if desc:
            lines.extend([("\n", ""), ("class:accent", f"\n  {desc}\n")])
        lines.append(("class:muted", "\n  Actions:\n"))
        if entry.is_dir:
            lines.append(("class:muted", "    Enter / →   Open folder\n"))
        else:
            lines.append(("class:muted", f"    Enter / d   Pull to {os.path.basename(dest_dir) or dest_dir}/\n"))
        lines.append(("class:muted", "    x           Delete\n"))
        lines.append(("class:muted", "    r           Refresh storage\n"))
        return lines

    def _footer_fragments():
        lines = []
        if state.status_message:
            tone_cls = {
                "ok": "class:ok",
                "warn": "class:warn",
                "error": "class:error",
            }.get(state.status_tone, "class:accent")
            lines.append((tone_cls, f"  {state.status_message}\n"))
        else:
            lines.append(("class:muted", "\n"))
        if state.pending_delete is not None:
            lines.append(("class:warn", "  y Confirm delete · any other key Cancel"))
        else:
            lines.append((
                "class:muted",
                "  ↑↓ Move · Enter/→ Open · ←/Bksp Up · / Filter · d Pull · x Delete · r Refresh · q Quit",
            ))
        return lines

    def _pull_entry(entry: ss.Entry) -> None:
        if entry.is_dir:
            state.set_status("Select a file to pull (or press Enter to open this folder).", "info")
            return
        local_target = os.path.join(dest_dir, os.path.basename(entry.path))
        try:
            written = client.pull_file(entry.path, local_target)
            state.set_status(f"Pulled {entry.name} → {local_target} ({ss.human_bytes(written)})", "ok")
        except ss.SharedStorageError as exc:
            state.set_status(str(exc), "error")

    def _confirm_delete() -> None:
        target = state.pending_delete
        if target is None:
            return
        try:
            removed = client.remove(target.path)
            state.deletion_result(target.path, removed)
            if removed is None:
                return
            try:
                state.usage = client.usage()
            except ss.SharedStorageError:
                pass
        except ss.SharedStorageError as exc:
            state.pending_delete = None
            state.set_status(str(exc), "error")

    def _refresh() -> None:
        try:
            fresh_entries = client.list()
            fresh_usage = client.usage()
            state.set_data(fresh_entries, fresh_usage)
            state.set_status("Refreshed from Laintas Storage.", "ok")
        except ss.SharedStorageError as exc:
            state.set_status(str(exc), "error")

    class _ClickableListControl(FormattedTextControl):
        def mouse_handler(self, mouse_event):
            if mouse_event.event_type == MouseEventType.SCROLL_UP:
                state.move(-3)
                return None
            if mouse_event.event_type == MouseEventType.SCROLL_DOWN:
                state.move(3)
                return None
            if mouse_event.event_type == MouseEventType.MOUSE_UP:
                rows = state.clamp()
                clicked = state.scroll + mouse_event.position.y
                if 0 <= clicked < len(rows):
                    if state.cursor == clicked:
                        picked = state.enter_selected()
                        if picked is not None:
                            _pull_entry(picked)
                    else:
                        state.pending_delete = None
                        state.cursor = clicked
                return None
            return NotImplemented

    kb = KeyBindings()

    @kb.add("c-c")
    def _ctrl_c(event):
        event.app.exit()

    @kb.add("escape")
    def _esc(event):
        if state.pending_delete is not None:
            state.cancel_delete()
            return
        if state.filter_active or state.filter_text:
            state.filter_active = False
            state.filter_text = ""
            state.clamp()
            return
        event.app.exit()

    @kb.add("up")
    def _up(event):
        state.move(-1)

    @kb.add("down")
    def _down(event):
        state.move(1)

    @kb.add("pageup")
    def _pgup(event):
        state.move(-max(1, _list_height() - 1))

    @kb.add("pagedown")
    def _pgdn(event):
        state.move(max(1, _list_height() - 1))

    @kb.add("home")
    def _home(event):
        state.move_home()

    @kb.add("end")
    def _end(event):
        state.move_end()

    @kb.add("enter")
    def _enter(event):
        if state.pending_delete is not None:
            state.cancel_delete()
            return
        if state.filter_active:
            state.filter_active = False
            state.clamp()
            return
        picked = state.enter_selected()
        if picked is not None:
            _pull_entry(picked)

    @kb.add("right")
    def _right(event):
        if state.filter_active:
            return
        if state.pending_delete is not None:
            state.cancel_delete()
            return
        row = state.selected_row()
        if row is not None and row.is_dir:
            state.enter_selected()

    @kb.add("left")
    def _left(event):
        if state.filter_active:
            return
        state.go_up()

    @kb.add("backspace")
    def _backspace(event):
        if state.pending_delete is not None:
            state.cancel_delete()
            return
        if state.filter_active:
            state.filter_text = state.filter_text[:-1]
            state.clamp()
            return
        state.go_up()

    @kb.add("<any>")
    def _char(event):
        data = event.data
        if not data or len(data) != 1 or not data.isprintable():
            return
        if state.pending_delete is not None:
            if data.lower() == "y":
                _confirm_delete()
            else:
                state.cancel_delete()
            return
        if state.filter_active:
            state.filter_text += data
            state.cursor = 0
            state.scroll = 0
            state.clamp()
            return
        if data == "/":
            state.filter_active = True
            return
        if data == "q":
            event.app.exit()
            return
        if data == "j":
            state.move(1)
            return
        if data == "k":
            state.move(-1)
            return
        if data == "h":
            state.go_up()
            return
        if data == "l":
            row = state.selected_row()
            if row is not None and row.is_dir:
                state.enter_selected()
            return
        if data == "d":
            entry = state.selected_entry()
            if entry is not None:
                _pull_entry(entry)
            return
        if data == "x":
            state.request_delete()
            return
        if data == "r":
            _refresh()
            return

    @kb.add("delete")
    def _del(event):
        if not state.filter_active:
            state.request_delete()

    list_ctrl = _ClickableListControl(_list_fragments, focusable=True)
    list_win = Window(content=list_ctrl, wrap_lines=False, always_hide_cursor=True)
    detail_win = Window(
        content=FormattedTextControl(_detail_fragments),
        wrap_lines=True,
        always_hide_cursor=True,
        width=Dimension(weight=44),
    )
    list_win_wide = Window(
        content=list_ctrl,
        wrap_lines=False,
        always_hide_cursor=True,
        width=Dimension(weight=56),
    )
    wide_body = VSplit([
        list_win_wide,
        Window(width=1, char="│", style="class:separator"),
        detail_win,
    ])
    body = DynamicContainer(lambda: wide_body if _term_size()[0] >= 84 else list_win)

    root = HSplit([
        Window(content=FormattedTextControl(_header_fragments), height=1, wrap_lines=False, always_hide_cursor=True),
        Window(height=1, char="─", style="class:separator"),
        Window(content=FormattedTextControl(_filter_fragments), height=1, wrap_lines=False, always_hide_cursor=True),
        body,
        Window(height=1, char="─", style="class:separator"),
        Window(content=FormattedTextControl(_footer_fragments), height=2, wrap_lines=False, always_hide_cursor=True),
    ])

    def _build_default_style() -> Style:
        try:
            import terminal_theme
            mode = terminal_theme.active()
            if mode == "mono":
                return Style.from_dict({
                    "title": "bold",
                    "accent": "bold",
                    "folder": "bold",
                    "text": "",
                    "muted": "dim",
                    "separator": "dim",
                    "selected": "reverse bold",
                    "selected-muted": "reverse",
                    "preview-title": "bold",
                    "preview": "",
                    "cursor": "reverse",
                    "ok": "bold",
                    "warn": "bold",
                    "error": "bold reverse",
                })
            p = terminal_theme.palette(mode)
            return Style.from_dict({
                "title": f"bold {p['accent_bright']}",
                "accent": p["accent"],
                "folder": f"bold {p['link']}",
                "text": p["body"] or p["menu_fg"],
                "muted": p["muted"],
                "separator": p["rule"],
                "selected": f"bg:{p['selected_bg']} {p['selected_fg']} bold",
                "selected-muted": f"bg:{p['selected_bg']} {p['muted']}",
                "preview-title": f"bold {p['info']}",
                "preview": p["body"] or p["menu_fg"],
                "cursor": "reverse",
                "ok": p["success"],
                "warn": p["warning"],
                "error": f"bold {p['error']}",
            })
        except Exception:
            return Style.from_dict({
                "title": "bold ansicyan",
                "accent": "ansicyan",
                "folder": "bold ansiblue",
                "text": "",
                "muted": "ansibrightblack",
                "separator": "ansibrightblack",
                "selected": "reverse bold",
                "selected-muted": "reverse",
                "preview-title": "bold",
                "preview": "",
                "cursor": "reverse",
                "ok": "ansigreen",
                "warn": "ansiyellow",
                "error": "ansired",
            })

    style = style_factory() if style_factory is not None else _build_default_style()

    app = Application(
        layout=Layout(root),
        key_bindings=kb,
        style=style,
        full_screen=True,
        mouse_support=True,
        refresh_interval=None,
    )
    app.ttimeoutlen = 0.1

    if run_wrapper is not None:
        run_wrapper(app.run)
    else:
        app.run()
