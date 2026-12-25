"""Extension: ssh

Connect to saved hosts, with passwords taken from the /password vault:

    /ssh                          list profiles (pick one to connect)
    /ssh list                     list profiles
    /ssh add <alias> <user@host> [--port <n>] [--jump <target>]
                                 [--cred <credential-id>] [--remote-cli <cmd>]
    /ssh show <alias>             one profile (never the secret)
    /ssh remove <alias>           remove a profile
    /ssh <alias>                  enter: connect and step into the remote
                                  laintas-cli; leaving it returns here
    /ssh <alias> --term           attach the remote laintas-cli as a child
                                  terminal in this CLI's terminal tree
    /ssh <alias> --shell          plain remote shell

Profiles hold no secret: only the id of a vault entry. The secret is
fetched in this process at connect time and written to the ssh pty
when the password prompt appears -- never into argv, the environment,
a file, or a log (see connect.py). Nothing is offered to the model:
no tools, no events, no injected context.
"""
from __future__ import annotations

import sys

from . import connect as _connect
from . import store as _store

_ctx = None

_SUBCOMMANDS = [
    ("list", "List profiles"),
    ("add", "Save a profile: /ssh add <alias> <user@host> [--port n] [--jump target] [--cred credential-id]"),
    ("show", "Show one profile"),
    ("remove", "Remove a profile"),
    ("help", "Show usage"),
]

_ARG_RULES = (
    ("", 8, "/ssh [<alias> [--term|--shell]] | list | add | show | remove | help"),
    ("list", 1, "/ssh list"),
    ("add", 16, "/ssh add <alias> <user@host> [--port <n>] [--jump <target>] [--cred <credential-id>] [--remote-cli <cmd>]"),
    ("show", 2, "/ssh show <alias>"),
    ("remove", 2, "/ssh remove <alias>"),
    ("help", 1, "/ssh help"),
)


def _escape(value) -> str:
    try:
        from rich.markup import escape
        return escape(str(value))
    except Exception:
        return str(value).replace("[", "\\[")


def _say(text: str = "") -> None:
    console = getattr(_ctx, "console", None)
    if console is not None:
        console.print(text)
    else:
        print(text)


# ── argument parsing (pure, unit-tested) ─────────────────────────────────

def parse_connect_args(argv: list) -> tuple:
    """``<alias> [--term|--shell]`` -> (alias, mode-or-None).

    None means no flag was given: the caller resolves the effective
    mode from the profile's stored default, which itself defaults to
    "enter" (see store.DEFAULT_MODE).
    """
    if not argv:
        raise ValueError("missing alias")
    alias = argv[0]
    mode = None
    for token in argv[1:]:
        low = token.lower()
        if low == "--term":
            chosen = "term"
        elif low == "--shell":
            chosen = "shell"
        else:
            raise ValueError(f"unknown option: {token}")
        if mode is not None and mode != chosen:
            raise ValueError("choose only one of --term and --shell")
        mode = chosen
    return alias, mode


def parse_add_args(argv: list) -> dict:
    """``<alias> <target> [flags]`` -> profile fields for store.add_profile."""
    if len(argv) < 2:
        raise ValueError(
            "usage: /ssh add <alias> <user@host> [--port <n>] "
            "[--jump <target>] [--cred <credential-id>] [--remote-cli <cmd>]")
    alias, target = argv[0], argv[1]
    user, host = _store.split_target(target)
    fields = {"alias": alias, "host": host, "user": user, "port": None,
              "jump": "", "credential_id": "", "remote_cli": "laintas-cli"}
    options = {"--port": "port", "--jump": "jump", "--cred": "credential_id",
               "--credential": "credential_id", "--remote-cli": "remote_cli"}
    idx = 2
    while idx < len(argv):
        token = argv[idx]
        key, eq, value = token.partition("=")
        field = options.get(key.lower())
        if field is None:
            raise ValueError(f"unknown option: {token}")
        if not eq:
            idx += 1
            if idx >= len(argv):
                raise ValueError(f"{key} requires a value")
            value = argv[idx]
        fields[field] = value
        idx += 1
    if fields["jump"]:
        jump_user, jump_host = _store.split_target(fields["jump"])
        fields["jump"] = f"{jump_user}@{jump_host}" if jump_user else jump_host
    return fields


# ── commands ──────────────────────────────────────────────────────────────

def _describe(profile: dict) -> str:
    line = (f"  [bold]{_escape(profile['alias'])}[/bold]  "
            f"{_escape(_store.target_of(profile))}")
    if profile.get("port"):
        line += f" [dim]:{profile['port']}[/dim]"
    if profile.get("jump"):
        line += f"  [dim]via {_escape(profile['jump'])}[/dim]"
    line += f"  [dim]default: {profile['mode']}[/dim]"
    line += (f"  [dim]vault: {_escape(profile['credential_id'])}[/dim]"
             if profile.get("credential_id")
             else "  [dim]no vault entry (password asked interactively)[/dim]")
    return line


def _cmd_list(pick: bool = False) -> None:
    profiles = _store.load_store()["profiles"]
    if not profiles:
        _say("[dim]No SSH profiles yet.[/dim] Add one with "
             "/ssh add <alias> <user@host> --cred <credential-id>.")
        return
    _say(f"[bold]SSH profiles[/bold] ({len(profiles)})")
    for profile in sorted(profiles, key=lambda p: p["alias"].lower()):
        _say(_describe(profile))
    if pick and sys.stdin.isatty():
        try:
            choice = input("Alias to connect (Enter to cancel): ").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if choice:
            _cmd_connect([choice])


def _cmd_add(argv: list) -> None:
    try:
        fields = parse_add_args(argv)
        store = _store.load_store()
        profile = _store.add_profile(store, **fields)
    except ValueError as exc:
        _say(f"[yellow]{_escape(exc)}[/yellow]")
        return
    _store.save_store(store)
    _say(f"[green]saved[/green] {_describe(profile)}")


def _cmd_show(argv: list) -> None:
    if not argv:
        _say("Usage: /ssh show <alias>")
        return
    profile = _store.find_profile(_store.load_store(), argv[0])
    if profile is None:
        _say(f"[yellow]no profile named {_escape(argv[0])!r}[/yellow]")
        return
    _say(_describe(profile))
    _say(f"  [dim]remote CLI[/dim]  {_escape(profile['remote_cli'])}")


def _cmd_remove(argv: list) -> None:
    if not argv:
        _say("Usage: /ssh remove <alias>")
        return
    store = _store.load_store()
    profile = _store.find_profile(store, argv[0])
    if profile is None:
        _say(f"[yellow]no profile named {_escape(argv[0])!r}[/yellow]")
        return
    if sys.stdin.isatty():
        try:
            answer = input(f"Remove profile {profile['alias']}? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            _say("[dim]cancelled[/dim]")
            return
    _store.remove_profile(store, profile["alias"])
    _store.save_store(store)
    _say(f"[green]removed[/green] [bold]{_escape(profile['alias'])}[/bold]")


def _cmd_connect(argv: list) -> None:
    try:
        alias, chosen = parse_connect_args(argv)
    except ValueError as exc:
        _say(f"[yellow]{_escape(exc)}[/yellow]")
        return
    profile = _store.find_profile(_store.load_store(), alias)
    if profile is None:
        _say(f"[yellow]no profile named {_escape(alias)!r} -- "
             f"/ssh list shows them all[/yellow]")
        return
    # An explicit flag always wins; without one, the profile's stored
    # default applies (which is "enter" unless changed at add time).
    mode = chosen or profile.get("mode") or "enter"
    secret = None
    if profile.get("credential_id"):
        try:
            secret, _username = _connect.get_vault_secret(
                profile["credential_id"])
        except Exception as exc:
            _say(f"[red]{_escape(exc)}[/red]")
            return
    target = _store.target_of(profile)
    try:
        if mode == "term":
            result = _connect.create_child_terminal(profile, secret)
            _say(f"[green]Created remote CLI terminal "
                 f"[bold]{_escape(result['terminal'])}[/bold] -> "
                 f"[bold]{_escape(target)}[/bold]. Use /t to enter it.[/green]")
        else:
            argv_ssh = _connect.build_ssh_argv(profile, mode)
            label = "remote laintas-cli" if mode == "enter" else "remote shell"
            _say(f"[dim]Connecting to {_escape(target)} ({label}); "
                 f"exit returns here.[/dim]")
            code = _connect.run_interactive(argv_ssh, secret)
            _say(f"[dim]SSH session ended (exit {code}).[/dim]")
    except Exception as exc:
        _say(f"[red]{_escape(exc)}[/red]")
    finally:
        secret = None


def _cmd_help() -> None:
    for line in (
            "/ssh                       list profiles (pick one to connect)",
            "/ssh <alias>               enter the remote laintas-cli",
            "/ssh <alias> --term        attach it as a child terminal here",
            "/ssh <alias> --shell       plain remote shell",
            "/ssh add <alias> <user@host> [--port n] [--jump target] [--cred id]",
            "/ssh show <alias>          one profile",
            "/ssh remove <alias>        remove a profile",
            "/ssh list                  list profiles"):
        _say(line)


def handle(parts: list, raw_line: str = "") -> None:
    """`/ssh ...` -- the host passes the split parts and the raw line."""
    argv = [str(p) for p in (parts or [])[1:]]
    if not argv:
        _cmd_list(pick=True)
        return
    verb = argv[0].lower()
    rest = argv[1:]
    if verb == "list":
        _cmd_list()
    elif verb == "add":
        _cmd_add(rest)
    elif verb == "show":
        _cmd_show(rest)
    elif verb == "remove":
        _cmd_remove(rest)
    elif verb == "help":
        _cmd_help()
    elif verb.startswith("-"):
        _cmd_help()
    else:
        _cmd_connect(argv)


def setup(ctx) -> None:
    global _ctx
    _store.bind_storage(getattr(ctx, "data_dir", None))
    _ctx = ctx
    ctx.register_command(
        "ssh", handle,
        description="SSH: saved hosts, vault passwords, remote laintas-cli",
        subcommands=_SUBCOMMANDS,
        arg_rules=_ARG_RULES)


def teardown() -> None:
    global _ctx
    _ctx = None
    _store.bind_storage(None)
