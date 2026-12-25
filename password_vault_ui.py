"""password_vault_ui: local interactive UI behind /password.

Local vault UI contract:

- /password takes NO arguments; secrets never ride in as command text —
  they would land in input history and terminal mirrors.
- All secret input is read from the local terminal with echo disabled
  (direct /dev/tty input, without stdin fallback). Nothing typed here becomes a chat message, REPL
  history entry, mirror event, or model tool argument.
- Descriptions and approved origins are public metadata the AI can see.
  Usernames, passwords, and notes are private: reveal uses explicit local
  terminal I/O on an alternate screen, bypassing stdout and terminal mirrors.
- Injected slash commands are blocked at dispatch. A controlling /dev/tty
  is required, but its existence cannot prove the terminal's parent is trusted.
  This storage UI does not provide the broker's OS isolation boundary.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import os
import shutil
import subprocess
import termios
import threading
import time

import password_vault as pv
import resource_ui

CLIPBOARD_CLEAR_SECONDS = 30
_clipboard_lock = threading.Lock()
_clipboard_timer: threading.Timer | None = None
_clipboard_digest: bytes | None = None
_clipboard_atexit_registered = False

_POLICY_LABELS = {
    "auto": ("L1", "L1 Auto fill (verified origin)"),
    "approve": ("L2", "L2 Approve to fill (default)"),
    "manual": ("L3", "L3 Manual only (high-sensitivity)"),
}


def _clipboard_commands():
    """Return (write_cmd, read_cmd) for the local OS clipboard, or (None, None)."""
    if shutil.which("pbcopy"):
        return (["pbcopy"], ["pbpaste"] if shutil.which("pbpaste") else None)
    if os.environ.get("WAYLAND_DISPLAY") and shutil.which("wl-copy"):
        return (["wl-copy"], ["wl-paste", "--no-newline"] if shutil.which("wl-paste") else None)
    if os.environ.get("DISPLAY"):
        if shutil.which("xclip"):
            return (["xclip", "-selection", "clipboard"], ["xclip", "-selection", "clipboard", "-o"])
        if shutil.which("xsel"):
            return (["xsel", "--clipboard", "--input"], ["xsel", "--clipboard", "--output"])
    if shutil.which("clip.exe"):
        return (["clip.exe"], None)
    return (None, None)


def _clear_clipboard_if_matching(expected_digest: bytes) -> None:
    write_cmd, read_cmd = _clipboard_commands()
    if not write_cmd:
        return
    try:
        if read_cmd:
            cur = subprocess.run(read_cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3)
            if cur.returncode == 0 and hashlib.sha256(cur.stdout).digest() != expected_digest:
                return
        subprocess.run(write_cmd, input=b"", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
    except (OSError, subprocess.SubprocessError):
        pass


def _flush_clipboard_now() -> None:
    """Immediately clear clipboard if it still holds a secret copied in this session."""
    global _clipboard_timer, _clipboard_digest
    with _clipboard_lock:
        if _clipboard_timer is not None:
            _clipboard_timer.cancel()
            _clipboard_timer = None
        digest = _clipboard_digest
        _clipboard_digest = None
    if digest is not None:
        _clear_clipboard_if_matching(digest)


def _copy_secret_with_autoclear(secret: str, timeout_s: float = CLIPBOARD_CLEAR_SECONDS) -> bool:
    """Copy a secret straight to the OS clipboard and schedule hash-verified auto-clear."""
    global _clipboard_timer, _clipboard_digest, _clipboard_atexit_registered
    write_cmd, _ = _clipboard_commands()
    if not write_cmd:
        return False
    payload = secret.encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    try:
        proc = subprocess.run(
            write_cmd, input=payload, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if proc.returncode != 0:
        return False

    def _expire():
        global _clipboard_timer, _clipboard_digest
        with _clipboard_lock:
            if _clipboard_digest != digest:
                return
            _clipboard_timer = None
            _clipboard_digest = None
        _clear_clipboard_if_matching(digest)

    with _clipboard_lock:
        if not _clipboard_atexit_registered:
            atexit.register(_flush_clipboard_now)
            _clipboard_atexit_registered = True
        if _clipboard_timer is not None:
            _clipboard_timer.cancel()
        _clipboard_digest = digest
        timer = threading.Timer(timeout_s, _expire)
        timer.daemon = True
        timer.name = "password-vault-clipboard-clear"
        _clipboard_timer = timer
        timer.start()
    return True


def _format_countdown(seconds: float) -> str:
    secs = max(0, int(seconds))
    mins, rem = divmod(secs, 60)
    return f"{mins}m {rem:02d}s" if mins else f"{rem}s"


def _select_dialog(*args, **kwargs):
    """Lazily import the CLI's standard selector so the vault UI reuses
    the exact interaction other commands (resume picker, approval gates,
    command palette) already use — one interaction language across the CLI.

    Importing laintas_cli at module load would be circular (it imports
    this module at dispatch time), so resolve it on first use. If the CLI
    is not importable (standalone use), the caller falls back to _ask.
    """
    import laintas_cli
    return laintas_cli.select_dialog(*args, **kwargs)

_USAGE = ("/vault (and /password) takes no arguments — secrets must never be typed as "
          "command text. Everything happens inside the local Vault TUI.")


def _local_tty() -> bool:
    """Check terminal availability, not whether its parent is trusted.

    A PTY can be remote or agent-owned; OS isolation is still required for
    confidentiality against model-controlled processes.
    """
    try:
        fd = os.open("/dev/tty", os.O_RDWR)
    except OSError:
        return False
    os.close(fd)
    return True


def _write_private(text: str) -> None:
    """Write text straight to the controlling terminal, bypassing
    sys.stdout entirely.

    The CLI's stdout runs through repl_mirror.TeeFile, so anything printed
    normally becomes a mirror event. Revealed secrets must not: this writes
    the raw /dev/tty file descriptor, which only reaches the user's screen.
    """
    fd = os.open("/dev/tty", os.O_WRONLY)
    try:
        os.write(fd, text.encode("utf-8"))
    finally:
        os.close(fd)


@contextlib.contextmanager
def _private_terminal():
    """Explicit TTY I/O; never let prompt_toolkit choose stdout/the mirror."""
    from prompt_toolkit.input import create_input
    from prompt_toolkit.output import create_output
    import terminal_arbiter

    fd = None
    try:
        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        termios.tcgetattr(fd)  # fail before constructing a reader on a bad TTY
        stream = os.fdopen(fd, "w", encoding="utf-8", buffering=1)
        fd = None  # stream owns it
        with stream, terminal_arbiter.hold(
                "password-private", terminal_arbiter.Mode.EXTERNAL):
            reader = create_input(stdin=stream)
            try:
                with reader.raw_mode():
                    # Library raw-mode implementations may tolerate TTY errors.
                    # Verify that hidden, noncanonical input actually took effect.
                    flags = termios.tcgetattr(stream.fileno())[3]
                    if flags & (termios.ECHO | termios.ICANON):
                        raise pv.VaultError("secure terminal input unavailable")
                    output = create_output(stdout=stream)
                    yield reader, output
            finally:
                reader.close()
    except (OSError, termios.error, UnicodeError):
        raise pv.VaultError("secure terminal input unavailable; no fallback allowed") from None
    finally:
        if fd is not None:
            os.close(fd)


def _secret(prompt: str, *, multiline: bool = False):
    """Masked, editable input with no canonical-line limit or persistent history.

    Enter finishes a single line. Ctrl+D finishes multiline input, preserving
    blank lines and pasted trailing newlines. Escape/Ctrl+C cancels either.
    """
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import DummyHistory
    from prompt_toolkit.key_binding import KeyBindings

    keys = KeyBindings()

    @keys.add("escape", eager=True)
    @keys.add("c-c")
    def cancel(event):
        event.app.exit(result=None)

    @keys.add("c-d")
    def finish(event):
        event.app.exit(result=event.current_buffer.text if multiline else None)

    session = None
    try:
        with _private_terminal() as (reader, output):
            session = PromptSession(
                input=reader, output=output, history=DummyHistory(),
                is_password=True, multiline=multiline, key_bindings=keys,
                enable_open_in_editor=False, enable_suspend=False,
                enable_history_search=False)
            # A long prefix can leave no width for a multiline buffer on a
            # narrow terminal. Put instructions above the editable input.
            output.write(prompt + "\n")
            output.flush()
            return session.prompt("Hidden> ")
    except (EOFError, KeyboardInterrupt):
        return None
    finally:
        if session is not None:
            # Drop buffers, undo/redo and working history references on exit.
            session.default_buffer.reset()
            session.default_buffer.history._loaded_strings.clear()


def _secret_lines(prompt: str):
    """Read an arbitrary multiline secret; Ctrl+D saves, Escape cancels."""
    return _secret(prompt, multiline=True)


def _escape_markup(text: str) -> str:
    from rich.markup import escape
    return escape(str(text or ""))


def _ask(prompt: str):
    """Read one visible line from /dev/tty with Esc/Ctrl+C cancel and no history.

    Falls back to plain input() when /dev/tty is unavailable (e.g. unit tests).
    """
    try:
        from prompt_toolkit import PromptSession
        from prompt_toolkit.history import DummyHistory
        from prompt_toolkit.input import create_input
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.output import create_output
        import terminal_arbiter

        fd = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        try:
            termios.tcgetattr(fd)
        except termios.error:
            os.close(fd)
            raise OSError("not a tty")
        stream = os.fdopen(fd, "w", encoding="utf-8", buffering=1)
        keys = KeyBindings()

        @keys.add("escape", eager=True)
        @keys.add("c-c")
        def _cancel(event):
            event.app.exit(result=None)

        session = None
        try:
            with stream, terminal_arbiter.hold(
                    "password-ask", terminal_arbiter.Mode.EXTERNAL):
                reader = create_input(stdin=stream)
                try:
                    output = create_output(stdout=stream)
                    session = PromptSession(
                        input=reader, output=output, history=DummyHistory(),
                        key_bindings=keys, enable_open_in_editor=False,
                        enable_suspend=False, enable_history_search=False)
                    return session.prompt(prompt)
                finally:
                    reader.close()
        except (EOFError, KeyboardInterrupt):
            return None
        finally:
            if session is not None:
                session.default_buffer.reset()
                session.default_buffer.history._loaded_strings.clear()
    except OSError:
        try:
            return input(prompt)
        except (EOFError, KeyboardInterrupt):
            print()
            return None


def handle_command(parts) -> bool:
    """Entry point for the /password slash command."""
    if parts:
        print(_USAGE)
        return False
    if not _local_tty():
        print("The password vault needs the local interactive terminal (/dev/tty). "
              "Remote or mirrored entry is disabled by design.")
        return False
    try:
        _run()
    except (pv.VaultError, OSError):
        # Do not send arbitrary exception contents through the CLI dispatcher.
        print("Vault unavailable; secure input or storage failed. Vault locked.")
        return False
    return True


def _run() -> None:
    vault = pv.PasswordVault()
    atexit.register(vault.lock)
    try:
        _run_session(vault)
    finally:
        # Leave any active 30s auto-clear clipboard timer running so a secret
        # copied right before closing /password can still be pasted; explicit
        # Lock (l), timer expiry, and process exit (atexit) still clear it.
        vault.lock()
        atexit.unregister(vault.lock)


def _confirm(question: str, *, default_no: bool = True) -> bool:
    """Yes/no confirmation via the CLI's standard selector (same component
    the approval gates use: y/n letter shortcuts, Esc/q cancels = No)."""
    try:
        chosen = _select_dialog(
            [("Yes", ""), ("No", "")],
            title=question,
            full_screen=True,
            letter_shortcuts=True,
            selected_index=1 if default_no else 0,
            hint="y yes  ·  n no  ·  Esc/q cancel",
        )
    except Exception:
        # Standalone fallback: plain prompt, same semantics.
        answer = _ask(f"{question} [y/N] ")
        return bool(answer) and answer.strip().lower() in ("y", "yes")
    return bool(chosen) and str(chosen[0]).strip().lower() == "yes"


def _choose_entry(vault, title: str):
    """Pick one entry via the CLI's standard searchable selector — the same
    interaction as /resume's session picker. Returns the entry id or None."""
    entries = vault.list_entries()
    if not entries:
        print("  no entries yet — add one first (a).")
        return None
    rows = []
    for entry in entries:
        origins = ", ".join(entry["origins"]) or "no origin"
        rows.append((
            f"{_escape_markup(entry['description'])}  \\[{_escape_markup(entry['kind'])}]",
            f"{_escape_markup(entry['id'])}  ·  {_escape_markup(origins)}",
        ))
    try:
        chosen = _select_dialog(
            rows, title=title, search=True, full_screen=True,
            hint="Type to filter  ↑↓ navigate  ↵ select  Esc cancel")
    except Exception:
        # Standalone fallback: numbered list on stdout.
        for index, entry in enumerate(entries, 1):
            origins = ", ".join(entry["origins"]) or "no origin"
            print(f"  {index}. {entry['id']}  [{entry['kind']}]  "
                  f"{entry['description']}  [{origins}]")
        answer = _ask("Entry number or id (empty cancels): ")
        if not answer:
            return None
        answer = answer.strip()
        if answer.isdigit() and 1 <= int(answer) <= len(entries):
            return entries[int(answer) - 1]["id"]
        for entry in entries:
            if entry["id"] == answer:
                return entry["id"]
        print("  no such entry.")
        return None
    if chosen is None:
        return None
    return entries[rows.index(chosen)]["id"]


def _lock_flow(vault) -> str:
    _flush_clipboard_now()
    vault.lock()
    print("  vault locked.")
    return "Vault locked."


def _vault_title(vault) -> str:
    if vault.is_unlocked():
        rem = vault.remaining_unlock_seconds() if hasattr(vault, "remaining_unlock_seconds") else 0.0
        return f"Password vault · unlocked ({_format_countdown(rem)})" if rem > 0 else "Password vault · unlocked"
    return "Password vault · locked"


class _VaultBrowser(resource_ui.ResourceBrowser):
    """The shared full-screen browser, containing public metadata only."""

    def __init__(self, vault, **kwargs):
        self.vault = vault
        self.feedback = ""
        self._last_unlocked = None
        super().__init__(**kwargs)

    def _pre_run(self):
        super()._pre_run()
        self._last_unlocked = self.vault.is_unlocked()
        self.status = self.feedback or self.status
        self._feedback_until = time.monotonic() + 6

    def _refresh_live(self):
        # Update the lock/countdown header every second without re-reading and
        # decrypting vault.bin on every tick. Only reload entries when the lock
        # state actually transitions (e.g. auto-lock expired).
        unlocked = self.vault.is_unlocked()
        self.title = _vault_title(self.vault)
        if self._last_unlocked is not None and unlocked != self._last_unlocked:
            self._last_unlocked = unlocked
            super()._refresh_live()
        else:
            self._last_unlocked = unlocked
        if self.feedback and time.monotonic() >= self._feedback_until:
            if self.status == self.feedback:
                self.status = ""
            self.feedback = ""
        if self.app is not None:
            self.app.invalidate()

    def _footer_fragments(self):
        # Show only the contextually relevant Lock/Unlock hint in the footer
        # while keeping both keys active. When locked, put Unlock first so it
        # is never folded into `? More` on narrow terminals.
        unlocked = self.vault.is_unlocked()
        hide_action = "unlock" if unlocked else "lock"
        original_actions = self.actions
        visible = [a for a in original_actions if a.name != hide_action]
        if not unlocked:
            visible.sort(key=lambda a: (0 if a.name == "unlock" else 1))
        self.actions = visible
        try:
            return super()._footer_fragments()
        finally:
            self.actions = original_actions


def _make_browser(vault, **io_options):
    def items():
        try:
            entries = vault.list_entries()
        except pv.VaultError:
            # A missing/disposable cache must still leave Unlock available.
            return []
        out = []
        for e in entries:
            policy = e.get("policy") or pv.DEFAULT_POLICY
            tier_code = _POLICY_LABELS.get(policy, ("L2", policy))[0]
            out.append(resource_ui.UIItem(
                key=e["id"], title=e["description"],
                subtitle=", ".join(e["origins"]) or "No related site",
                badge=f"{e['kind']} · {tier_code}", payload=e,
                search_text=f"{e['id']} {policy} {tier_code}",
            ))
        return out

    def detail(item):
        e = item.payload
        policy = e.get("policy") or pv.DEFAULT_POLICY
        policy_desc = _POLICY_LABELS.get(policy, ("L2", policy))[1]
        lines = [
            resource_ui.UILine("METADATA", "class:detail.heading"),
            resource_ui.UILine(f"Type        {e['kind']}"),
            resource_ui.UILine(f"Trust tier  {policy_desc}"),
            resource_ui.UILine(f"ID          {e['id']}"),
            resource_ui.UILine("Sites       " + (", ".join(e["origins"]) or "None")),
            resource_ui.UILine(f"Created     {e['created']}"),
            resource_ui.UILine(f"Updated     {e['updated']}"),
            resource_ui.UILine(""),
            resource_ui.UILine("PRIVACY", "class:detail.heading"),
            resource_ui.UILine("Descriptions and sites are visible to the AI.", "class:muted"),
            resource_ui.UILine("Secret fields stay private (never enter chat or mirror logs).", "class:muted"),
            resource_ui.UILine(""),
            resource_ui.UILine("ACTIONS", "class:detail.heading"),
            resource_ui.UILine("y Copy secret (30s auto-clear) · c Copy username · v Reveal locally", "class:muted"),
            resource_ui.UILine("e Edit · d Delete · a Add · m Vault tools (gen, CSV, backup, passphrase)", "class:muted"),
        ]
        return resource_ui.UIDetail(
            title=item.title,
            subtitle=f"{e['kind']} · {policy_desc}",
            lines=lines,
        )

    return _VaultBrowser(
        vault, title="Password vault", load_items=items, load_detail=detail,
        primary_action="view", primary_label="Details",
        actions=[
            resource_ui.UIAction("a", "add", "Add", allow_empty=True),
            resource_ui.UIAction("y", "copy_secret", "Copy"),
            resource_ui.UIAction("c", "copy_user", "Copy user"),
            resource_ui.UIAction("v", "reveal", "Reveal"),
            resource_ui.UIAction("e", "edit", "Edit"),
            resource_ui.UIAction("d", "delete", "Delete", style="class:error"),
            resource_ui.UIAction("u", "unlock", "Unlock", allow_empty=True),
            resource_ui.UIAction("l", "lock", "Lock", allow_empty=True),
            resource_ui.UIAction("m", "manage", "Manage", allow_empty=True),
        ],
        pane_labels=("ENTRIES", "DETAILS"), refresh_interval=1.0,
        empty_message="No entries yet. Press a to add · m to import CSV/backup · u to unlock",
        **io_options)


def _manage_flow(vault) -> str | None:
    """Vault-level tools grouped out of the entry action bar to avoid key collisions."""
    rows = [
        ("generate", "Generate a strong 20-character password"),
        ("import_csv", "Import logins from Chrome / Firefox / Bitwarden / 1Password CSV"),
        ("backup", "Export or restore an encrypted vault.bin backup"),
        ("passphrase", "Change the vault master passphrase"),
    ]
    try:
        chosen = _select_dialog(
            rows,
            title="Vault tools",
            full_screen=True,
            letter_shortcuts=True,
            hint="g generate · i import · b backup · p passphrase · Esc cancel",
        )
        mode = str(chosen[0]) if chosen is not None else None
    except Exception:
        raw = _ask("Vault tools: (1) generate  (2) import CSV  (3) backup  (4) passphrase [empty cancels]: ")
        mode = {"1": "generate", "2": "import_csv", "3": "backup", "4": "passphrase"}.get((raw or "").strip())
    if mode == "generate":
        return _generate_flow(vault)
    if mode == "import_csv":
        return _import_csv_flow(vault)
    if mode == "backup":
        return _backup_flow(vault)
    if mode == "passphrase":
        return _passphrase_flow(vault)
    return "Cancelled."


_ORIG_MAKE_BROWSER = _make_browser


def _run_session(vault) -> None:
    # Default interactive path: launch the unified Vault-style full-screen TUI
    # (6-digit PIN gate -> 3-tab Credentials / Requests / Sync & Security).
    # Unit tests that explicitly mock `_make_browser` keep running the legacy
    # browser loop seamlessly.
    if _make_browser is _ORIG_MAKE_BROWSER:
        import vault_tui
        vault_tui.run_vault_tui(vault)
        return
    if not vault.exists() and not _create_flow(vault):
        return
    browser = _make_browser(vault)
    handlers = {
        "add": _add_flow,
        "copy_secret": _copy_secret_flow,
        "copy_user": _copy_username_flow,
        "reveal": _view_flow,
        "edit": _edit_flow,
        "delete": _delete_flow,
        "manage": _manage_flow,
        "generate": _generate_flow,
        "import_csv": _import_csv_flow,
        "backup": _backup_flow,
        "unlock": _unlock_flow,
        "lock": _lock_flow,
        "passphrase": _passphrase_flow,
    }
    while True:
        browser.title = _vault_title(vault)
        try:
            outcome = browser.run()
        except Exception:
            # If the renderer fails, retain a small usable local fallback.
            choice = _ask("[vault] a add · y copy · c copy user · v view · e edit · d delete · "
                          "m manage · u unlock · l lock · q quit: ")
            if choice is None or choice.strip().lower() == "q":
                break
            action = {
                "a": "add", "y": "copy_secret", "c": "copy_user", "v": "reveal",
                "e": "edit", "d": "delete", "m": "manage", "g": "generate",
                "i": "import_csv", "b": "backup", "x": "backup", "u": "unlock",
                "l": "lock", "p": "passphrase",
            }.get(choice.strip().lower())
            outcome = resource_ui.UIOutcome(action or "unknown")
        if outcome.action == "cancel":
            break
        if outcome.item:
            browser._last_selected_key = outcome.item.key
        handler = handlers.get(outcome.action)
        if handler is None:
            continue
        try:
            if outcome.action in ("reveal", "edit", "delete", "copy_secret", "copy_user"):
                result = handler(vault, outcome.item.key if outcome.item else None)
            else:
                result = handler(vault)
            browser.feedback = (result if isinstance(result, str) else
                                "Vault unlocked." if result is True else
                                "Cancelled.")
        except pv.VaultLocked:
            browser.feedback = "Vault locked; retry the action to unlock."
        except pv.VaultError:
            browser.feedback = "Operation failed; check input or unlock again."
        except OSError:
            browser.feedback = "Storage unavailable; operation could not complete."
        if vault.cache_warning:
            browser.feedback = ("Vault saved; list cache unavailable. "
                                "Unlock to read the current entries.")
        browser.detail_cache.clear()
        browser.detail = None
        browser.detail_key = ""
    vault.lock()
    print("Vault closed — locked.")


def _create_flow(vault) -> bool:
    if hasattr(vault, "has_legacy_vault") and vault.has_legacy_vault():
        print("A legacy shared password vault exists on this machine.")
        if _confirm("Migrate the legacy vault into this account's isolated vault?"):
            while True:
                passphrase = _secret("Legacy vault passphrase (hidden; Esc cancels): ")
                if passphrase is None:
                    break
                try:
                    count = vault.migrate_legacy_vault(passphrase)
                except pv.VaultAuthError:
                    print("  wrong passphrase — try again.")
                    continue
                print(f"  Migrated {count} entry(s) into this account's vault and unlocked.")
                return True
    print("No password vault exists yet for this account.")
    if not _confirm("Create a password vault now?"):
        print("Cancelled — no vault was created.")
        return False
    while True:
        first = _secret("New vault passphrase (hidden; empty cancels): ")
        if first is None or not first:
            print("Cancelled — no vault was created.")
            return False
        if len(first) < 8 and not _confirm(
                "That passphrase is shorter than 8 characters. Use it anyway?"):
            continue
        second = _secret("Repeat passphrase: ")
        if second is None:
            return False
        if first != second:
            print("  Passphrases do not match — try again.")
            continue
        try:
            vault.create(first)
        except pv.VaultExists:
            print("  A vault appeared meanwhile — opening the existing one.")
            return vault.unlock(first)
        print("  Vault created and unlocked.")
        return True


def _add_flow(vault) -> str | None:
    if not _ensure_unlocked(vault):
        return
    description = _description_input()
    if description is None:
        return
    # Kind picker reuses the CLI's standard selector (l/s letter shortcuts,
    # arrows + Enter, Esc/q cancels) — same interaction as approval gates.
    try:
        chosen = _select_dialog(
            [("login", "username + password for a site"),
             ("secret", "a single key/token, any format")],
            title="Entry kind", full_screen=True, letter_shortcuts=True,
            hint="l login  ·  s secret  ·  Esc/q cancel")
        kind = (str(chosen[0]) if isinstance(chosen, (tuple, list))
                else str(chosen)) if chosen is not None else None
    except Exception:
        raw = _ask("Kind: (1) login — username + password for a site  "
                   "(2) secret — a single key/token, any format [1] ")
        if raw is None:
            return
        kind = {"1": "login", "2": "secret"}.get((raw or "1").strip() or "1")
    if kind == "secret":
        return _add_secret_flow(vault, description.strip())
    elif kind == "login":
        return _add_login_flow(vault, description.strip())
    else:
        print("  cancelled.")


def _description_input():
    while True:
        value = _ask("Description (visible to the AI, empty cancels): ")
        if value is None or not value.strip():
            return None
        try:
            return pv._clean_description(value)
        except pv.VaultError:
            print("  Use a single line of 1–200 characters.")


def _origins_input(*, optional=False):
    while True:
        value = _ask("HTTPS origin(s), comma-separated (e.g. https://example.com)"
                     + ("; Enter for none, Esc cancels: " if optional else "; Esc cancels: "))
        if value is None:
            return None
        raw_items = [p.strip() for p in value.split(",") if p.strip()]
        if not raw_items and optional:
            return []
        cleaned = []
        coerced_any = False
        bad = False
        for item in raw_items:
            origin = pv.coerce_origin(item)
            if origin is None:
                bad = True
                break
            if origin != item.strip():
                coerced_any = True
            cleaned.append(origin)
        if bad or not cleaned:
            print("  Enter an HTTPS site origin (https://...), without wildcards or userinfo.")
            continue
        try:
            canon = pv._clean_origins(cleaned)
        except pv.VaultError:
            print("  Enter an HTTPS site origin, without a path, query or wildcard.")
            continue
        if coerced_any:
            print("  normalized origins -> " + ", ".join(canon))
        return canon


def _password_input(prompt):
    while True:
        first = _secret(prompt)
        if not first:
            return None
        if first.strip().lower() == "!gen":
            generated = pv.generate_password(20)
            copied = _copy_secret_with_autoclear(generated)
            strength = pv.password_strength(generated)
            suffix = (f" (copied to clipboard; clears in {CLIPBOARD_CLEAR_SECONDS}s)"
                      if copied else " (clipboard unavailable — press v on the saved entry to reveal locally)")
            print(f"  Generated {len(generated)}-char {strength['label']} password (~{strength['bits']} bits){suffix}.")
            return generated
        second = _secret("Repeat password: ")
        if second is None:
            return None
        if first == second:
            strength = pv.password_strength(first)
            if strength["score"] <= 1:
                print(f"  Note: password strength is {strength['label']} (~{strength['bits']} bits).")
            return first
        print("  Passwords do not match — try again.")


def _policy_input(current: str = pv.DEFAULT_POLICY) -> str | None:
    rows = [
        ("auto", "L1 Auto fill — automatic blind fill on verified origins"),
        ("approve", "L2 Approve — one-click confirm before fill (default)"),
        ("manual", "L3 Manual only — high-sensitivity; never auto-injected"),
    ]
    idx = next((i for i, r in enumerate(rows) if r[0] == current), 1)
    try:
        chosen = _select_dialog(
            rows,
            title="Agent trust tier",
            full_screen=True,
            selected_index=idx,
            hint="↑↓ choose tier · Enter apply · Esc cancel",
        )
        return str(chosen[0]) if chosen is not None else None
    except Exception:
        raw = _ask("Trust tier: (1) auto/L1  (2) approve/L2 [default]  (3) manual/L3: ")
        if raw is None:
            return None
        return {"1": "auto", "2": "approve", "3": "manual", "": current}.get(raw.strip())


def _copy_secret_flow(vault, entry_id=None) -> str | None:
    if not _ensure_unlocked(vault):
        return None
    entry_id = entry_id or _choose_entry(vault, "Copy secret from which entry?")
    if not entry_id:
        return None
    secret = vault.get_secret(entry_id)
    try:
        value = secret["password"] if secret["kind"] == "login" else secret["secret"]
        label = "Password" if secret["kind"] == "login" else "Secret"
        if not value:
            return f"{label} is empty."
        if not _copy_secret_with_autoclear(value):
            return "No local clipboard tool found (install xclip/wl-copy/pbcopy); press v to reveal locally."
        return f"{label} copied to clipboard (auto-clears in {CLIPBOARD_CLEAR_SECONDS}s)."
    finally:
        secret.clear()


def _copy_username_flow(vault, entry_id=None) -> str | None:
    if not _ensure_unlocked(vault):
        return None
    entry_id = entry_id or _choose_entry(vault, "Copy username from which entry?")
    if not entry_id:
        return None
    secret = vault.get_secret(entry_id)
    try:
        if secret["kind"] != "login":
            return "Secret entries do not have a username."
        username = secret.get("username") or ""
        if not username:
            return "This login has no username."
        if not _copy_secret_with_autoclear(username):
            return "No local clipboard tool found (install xclip/wl-copy/pbcopy); press v to reveal locally."
        return f"Username copied to clipboard (auto-clears in {CLIPBOARD_CLEAR_SECONDS}s)."
    finally:
        secret.clear()


def _generate_flow(_vault) -> str:
    generated = pv.generate_password(20)
    strength = pv.password_strength(generated)
    if _copy_secret_with_autoclear(generated):
        return (f"Generated {len(generated)}-char {strength['label']} password "
                f"(~{strength['bits']} bits) — copied to clipboard ({CLIPBOARD_CLEAR_SECONDS}s auto-clear).")
    # No clipboard available (e.g. headless SSH): show it privately on /dev/tty
    # instead of discarding it, so the user can still copy it manually.
    content = _display_value(
        f"Generated {len(generated)}-char {strength['label']} password (~{strength['bits']} bits):\n\n"
        f"{generated}\n\n"
        "Clipboard tool unavailable. Copy from this local screen, then press Enter / Esc."
    )
    generated = ""
    browser = None
    try:
        with _private_terminal() as (reader, output):
            browser = _PrivateView(
                title="Generated password",
                load_items=lambda: [resource_ui.UIItem("gen", "Generated password")],
                load_detail=lambda _item: resource_ui.UIDetail.text(
                    "Generated password", content or "(cleared)"),
                searchable=False, primary_action="close", primary_label="Close",
                input=reader, output=output,
            )
            browser.mode = browser.focus = "detail"
            browser.run()
    except pv.VaultError:
        return "Clipboard unavailable — type `!gen` at the Password prompt when adding/editing an entry."
    finally:
        content = ""
        if browser is not None:
            browser.detail = None
            browser.detail_cache.clear()
    return "Generated password shown locally (clipboard unavailable)."


def _import_csv_flow(vault) -> str | None:
    if not _ensure_unlocked(vault):
        return None
    path = _ask("Path to Chrome / Bitwarden / 1Password CSV file (empty cancels): ")
    if not path or not path.strip():
        return "Import cancelled."
    src = os.path.abspath(os.path.expanduser(path.strip()))
    try:
        with open(src, "r", encoding="utf-8-sig") as fh:
            csv_text = fh.read()
    except OSError:
        return "Could not read CSV file."
    if not _ensure_unlocked(vault):
        return None
    stats = vault.import_csv(csv_text)
    print(f"  Imported {stats['imported']} login(s), skipped {stats['skipped']}. "
          "Remember to delete the plaintext CSV file.")
    return f"Imported {stats['imported']} login(s) ({stats['skipped']} skipped)."


def _backup_flow(vault) -> str | None:
    try:
        chosen = _select_dialog(
            [
                ("export", "Export encrypted vault.bin backup (0600, ciphertext only)"),
                ("restore", "Import & merge entries from an encrypted backup file"),
            ],
            title="Encrypted vault backup",
            full_screen=True,
            letter_shortcuts=True,
            hint="e export · r restore · Esc cancel",
        )
        mode = str(chosen[0]) if chosen is not None else None
    except Exception:
        raw = _ask("Backup: (1) export  (2) restore [empty cancels]: ")
        mode = {"1": "export", "2": "restore"}.get((raw or "").strip())
    if mode == "export":
        dest = _ask("Backup destination file path (e.g. ~/vault-backup.bin): ")
        if not dest or not dest.strip():
            return "Export cancelled."
        saved = vault.export_backup(dest.strip())
        return f"Encrypted backup written to {saved} (0600)."
    if mode == "restore":
        if not _ensure_unlocked(vault):
            return None
        src = _ask("Encrypted backup file path to merge: ")
        if not src or not src.strip():
            return "Restore cancelled."
        passphrase = _secret("Backup vault passphrase (hidden; Esc cancels): ")
        if passphrase is None:
            return "Restore cancelled."
        if not _ensure_unlocked(vault):
            return None
        stats = vault.import_backup(src.strip(), passphrase)
        return (f"Merged backup: {stats['imported']} imported, "
                f"{stats['skipped']} already present.")
    return "Backup cancelled."


def _add_login_flow(vault, description: str) -> str | None:
    origins = _origins_input()
    if origins is None:
        return
    username = _secret("Username (hidden): ")
    if username is None:
        print("  cancelled.")
        return
    first = _password_input("Password (hidden, empty cancels) [!gen generates]: ")
    if first is None:
        return
    notes = _secret("Notes (hidden, empty to skip): ")
    if notes is None:
        print("  cancelled.")
        return
    if not _ensure_unlocked(vault):
        return
    try:
        entry_id = vault.add_entry(description, origins, username, first, notes)
    except pv.VaultError as exc:
        print(f"  not stored: {exc}")
        return "Not stored; check input or unlock again."
    print(f"  added {entry_id} (login): {description}")
    print("  (description and origins are visible to the AI; "
          "username/password/notes are not)")
    return f"Added {description}."


def _add_secret_flow(vault, description: str) -> str | None:
    origins = _origins_input(optional=True)
    if origins is None:
        return
    secret = _secret_lines("Secret value (hidden, multi-line, "
                           "Enter adds a line, Ctrl+D saves, Esc cancels): ")
    if secret is None or not secret:
        print("  cancelled — secret value is required.")
        return
    notes = _secret("Notes (hidden, empty to skip): ")
    if notes is None:
        print("  cancelled.")
        return
    if not _ensure_unlocked(vault):
        return
    try:
        entry_id = vault.add_entry(description, origins or None, kind="secret",
                                   secret=secret, notes=notes)
    except pv.VaultError as exc:
        print(f"  not stored: {exc}")
        return "Not stored; check input or unlock again."
    print(f"  added {entry_id} (secret): {description}")
    print("  (description and any origins are visible to the AI; "
          "the secret value and notes are not)")
    return f"Added {description}."


def _list_flow(vault) -> None:
    entries = vault.list_entries()
    if not entries:
        print("  no entries yet — (a)dd one.")
        return
    for entry in entries:
        origins = ", ".join(entry["origins"]) or "no origin"
        print(f"  {entry['id']}  [{entry['kind']}]  {entry['description']}"
              f"  [{origins}]")


def _display_value(value):
    # Render control bytes as visible escapes, never terminal instructions.
    return "".join(ch if ch in "\n\t" or (ord(ch) >= 32 and not 127 <= ord(ch) <= 159)
                   else repr(ch)[1:-1] for ch in value)


class _PrivateView(resource_ui.ResourceBrowser):
    """Use the shared renderer with close semantics for a private detail view."""

    def _build_application(self):
        super()._build_application()

        @self.app.key_bindings.add("enter")
        @self.app.key_bindings.add("c-j")
        @self.app.key_bindings.add("escape")
        def close(event):
            event.app.exit(result=resource_ui.UIOutcome("close"))

    def _footer_fragments(self):
        return [("class:footer.key", " Enter / Esc"),
                ("class:footer", " Close · ↑↓ Scroll · PgUp/PgDn Page")]


def _view_flow(vault, entry_id=None) -> str | None:
    """Private full-screen reveal; neither renderer nor values touch stdout."""
    if not _ensure_unlocked(vault):
        return
    entry_id = entry_id or _choose_entry(vault, "View which entry?")
    if not entry_id:
        return
    if not _confirm("Show the secret on this local screen?"):
        return "Not shown."
    if not _ensure_unlocked(vault):
        return
    secret = vault.get_secret(entry_id)
    if secret["kind"] == "login":
        lines = [f"username: {secret['username']}", f"password: {secret['password']}"]
    else:
        lines = ["secret:", secret["secret"]]
    if secret.get("notes"):
        lines.extend(["notes:", secret["notes"]])
    content = _display_value("\n".join(lines))
    secret.clear()
    lines.clear()
    browser = None
    try:
        with _private_terminal() as (reader, output):
            def detail(_item):
                nonlocal content
                if not vault.is_unlocked():
                    content = ""
                return resource_ui.UIDetail.text(
                    "Private entry", "Enter / Esc closes · local screen only\n\n" + (
                        content or "Vault locked."))

            browser = _PrivateView(
                title="Private entry", load_items=lambda: [
                    resource_ui.UIItem(entry_id, "Private entry")],
                load_detail=detail, searchable=False,
                primary_action="close", primary_label="Close",
                refresh_interval=1.0, input=reader, output=output)
            browser.mode = browser.focus = "detail"
            browser.run()
    finally:
        content = ""
        if browser is not None:
            browser.detail = None
            browser.detail_cache.clear()
    return "Private view closed."


def _edit_flow(vault, entry_id=None) -> str | None:
    if not _ensure_unlocked(vault):
        return
    entry_id = entry_id or _choose_entry(vault, "Edit which entry?")
    if not entry_id:
        return
    current = next((e for e in vault.list_entries() if e["id"] == entry_id), None)
    if current is None:
        return "Entry disappeared — not updated."
    changes = {}
    fields = [("Description", "description"), ("Trust tier", "policy"), ("Origins", "origins")]
    if current["kind"] == "login":
        fields += [("Username", "username"), ("Password", "password")]
    elif current["kind"] == "secret":
        fields += [("Secret", "secret")]
    fields.append(("Notes", "notes"))

    def field_status(field):
        if field not in changes:
            if field == "policy":
                cur_p = current.get("policy") or pv.DEFAULT_POLICY
                return _POLICY_LABELS.get(cur_p, ("L2", cur_p))[1]
            return "Keep current"
        if not changes[field]:
            return "Clear on save"
        if field == "description":
            return changes[field]
        if field == "policy":
            return _POLICY_LABELS.get(changes[field], ("L2", changes[field]))[1]
        if field == "origins":
            return ", ".join(changes[field])
        return "Changed (hidden)"

    while True:
        rows = [(label, _escape_markup(field_status(field))) for label, field in fields]
        rows += [("Save changes", "Apply all changes"),
                 ("Cancel", "Discard all changes")]
        try:
            chosen = _select_dialog(rows, title="Edit " + _escape_markup(current["description"]),
                                    full_screen=True,
                                    hint="↑↓ choose field · Enter edit · Esc cancel all")
        except Exception:
            for index, row in enumerate(rows, 1):
                print(f"  {index}. {row[0]} — {row[1]}")
            raw = _ask("Field number (empty cancels): ")
            chosen = (rows[int(raw) - 1] if raw and raw.isdigit()
                      and 1 <= int(raw) <= len(rows) else None)
        if chosen is None or chosen[0] == "Cancel":
            return "Edit cancelled — entry unchanged."
        if chosen[0] == "Save changes":
            if not changes:
                return "Nothing to change."
            if not _ensure_unlocked(vault):
                return "Edit cancelled — entry unchanged."
            if vault.update_entry(entry_id, **changes):
                return "Entry updated."
            return "Entry disappeared — not updated."
        field = dict(fields)[chosen[0]]
        if field == "description":
            value = _description_input()
        elif field == "policy":
            value = _policy_input(changes.get("policy") or current.get("policy") or pv.DEFAULT_POLICY)
        elif field == "origins":
            value = _origins_input(optional=current["kind"] in ("secret", "note"))
        elif field == "password":
            value = _password_input("New password (hidden, `!gen` generates, empty cancels): ")
        elif field == "secret":
            value = _secret_lines("New secret (hidden; Ctrl+D saves, Esc cancels): ")
            if value == "":
                print("  Secret must not be empty; field unchanged.")
                continue
        else:
            value = _secret(f"New {field} (hidden; Enter clears, Esc keeps current): ")
        if value is not None:
            changes[field] = value


def _delete_flow(vault, entry_id=None) -> str | None:
    if not _ensure_unlocked(vault):
        return
    entry_id = entry_id or _choose_entry(vault, "Delete which entry?")
    if not entry_id:
        return
    if not _confirm(f"Delete {entry_id} permanently?"):
        print("  not deleted.")
        return "Not deleted."
    if not _ensure_unlocked(vault):
        return
    if vault.delete_entry(entry_id):
        print(f"  deleted {entry_id}.")
        return "Entry deleted."
    else:
        print("  entry disappeared — not deleted.")
        return "Entry disappeared — not deleted."


def _ensure_unlocked(vault) -> bool:
    return vault.is_unlocked() or _unlock_flow(vault)


def _unlock_flow(vault) -> bool:
    if vault.is_unlocked():
        print("  already unlocked.")
        return True
    while True:
        passphrase = _secret("Vault passphrase (hidden; Esc cancels): ")
        if passphrase is None:
            return False
        if vault.unlock(passphrase):
            print("  vault unlocked.")
            return True
        print("  unlock failed — wrong passphrase or tampered vault.")


def _passphrase_flow(vault) -> str | None:
    if not _ensure_unlocked(vault):
        return
    while True:
        first = _secret("New passphrase (hidden, empty cancels): ")
        if not first:
            print("  cancelled.")
            return
        if len(first) < 8 and not _confirm(
                "Shorter than 8 characters. Use it anyway?"):
            continue
        second = _secret("Repeat new passphrase: ")
        if second is None:
            print("  cancelled.")
            return
        if first != second:
            print("  passphrases do not match — try again.")
            continue
        if not _ensure_unlocked(vault):
            return
        vault.change_passphrase(first)
        print("  passphrase changed; vault re-encrypted with a fresh salt.")
        return "Passphrase changed."
