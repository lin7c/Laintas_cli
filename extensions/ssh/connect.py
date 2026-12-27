"""Connection machinery for the ssh extension.

Three modes, one rule: the vault secret travels ONLY through a pty.

* enter (default): system ssh in a pty, foreground, running the remote
  laintas-cli; leaving the remote CLI returns here. No tunnels, no
  terminal_link adoption.
* shell: the same pty relay without the remote CLI command.
* term: the host's existing ssh_cli path (terminal_persistence.
  prepare_ssh_cli_launch + deliver_ssh_bootstrap + register_terminal);
  the remote CLI becomes a child terminal in the local tree.

The system ssh binary is always used, so the person's ssh config and
ProxyCommand keep working. The secret is never placed in argv, the
environment, a file, or a log line: it is written to the pty master
when (and only when) an ssh password prompt is seen, the same posture
as terminal_persistence.deliver_ssh_bootstrap. Host key checking is
left at the ssh default.
"""
from __future__ import annotations

import getpass
import os
import re
import select
import shlex
import subprocess
import sys
import threading
import time
from typing import Optional

from . import store as _store

# A password prompt is the tail of the output ending in "password:" or
# "passphrase:" (OpenSSH: "user@host's password: "). Prompts are matched
# on a bounded tail so echoed session text cannot retrigger feeding.
_PROMPT_RE = re.compile(rb"(?i)(?:password|passphrase)[^\r\n:]{0,60}:\s*$")
_TAIL = 2048


class SshError(RuntimeError):
    pass


# ── argv construction (secret-free by construction) ──────────────────────

def _validators():
    """The host's own ssh validators, when the host package is importable."""
    try:
        import terminal_persistence as tp
        return tp
    except Exception:
        return None


def build_ssh_argv(profile: dict, mode: str, *, ssh_bin: str = "ssh") -> list:
    """Build the ssh argv for enter/shell mode. No secret is involved.

    Validation reuses terminal_persistence (validate_ssh_target /
    validate_ssh_port / validate_ssh_remote_cli) so a profile cannot
    smuggle ssh options or shell syntax past the host's own checks.
    """
    tp = _validators()
    target = _store.target_of(profile)
    port = profile.get("port")
    jump = str(profile.get("jump") or "").strip()
    remote_cli = str(profile.get("remote_cli") or "laintas-cli")
    if tp is not None:
        target = tp.validate_ssh_target(target)
        port = tp.validate_ssh_port(port)
        if jump:
            jump = tp.validate_ssh_target(jump)
        if mode == "enter":
            remote_cli = tp.validate_ssh_remote_cli(remote_cli)
    else:
        for label, value in (("target", target), ("jump", jump)):
            if not value:
                continue
            if value.startswith("-") or any(ch.isspace() for ch in value):
                raise ValueError(f"invalid ssh {label}: {value!r}")
            _, _, host_part = value.rpartition("@")
            if not host_part or host_part.startswith("-"):
                raise ValueError(f"invalid ssh {label}: {value!r}")
        if port is not None:
            port_int = int(port)
            if not (1 <= port_int <= 65535):
                raise ValueError(f"invalid ssh port: {port!r}")
            port = port_int
    argv = [ssh_bin, "-tt",
            "-o", "ServerAliveInterval=30",
            "-o", "ServerAliveCountMax=3"]
    if jump:
        argv += ["-J", jump]
    if port is not None:
        argv += ["-p", str(port)]
    argv += ["--", target]
    if mode == "enter":
        argv += shlex.split(remote_cli)
    elif mode != "shell":
        raise SshError(f"build_ssh_argv does not serve mode {mode!r}")
    return argv


# ── vault access (host process only) ─────────────────────────────────────

def get_vault_secret(credential_id: str, *, vault=None,
                     passphrase_prompt=None) -> tuple:
    """Return (secret, username-or-None) for a vault entry id.

    Generic over the vault's existing kinds: a "login" entry yields its
    password, a "secret" entry yields its secret value. The vault has
    no ssh-specific kind (login entries require HTTPS origins), so a
    profile references the entry by id only -- see the extension docs.

    A locked vault is unlocked here, in the host process, by asking the
    person for the passphrase; nothing is persisted to make a later
    reconnect work without them.
    """
    if vault is None:
        import password_vault as pv
        vault = pv.PasswordVault()
    if not vault.exists():
        raise SshError("no password vault exists yet -- create one with /vault")
    if not vault.is_unlocked():
        ask = passphrase_prompt or (
            lambda: getpass.getpass("Vault passphrase: "))
        if not vault.unlock(ask()):
            raise SshError("vault unlock failed -- wrong passphrase")
    data = vault.get_secret(credential_id)
    if data.get("kind") == "login":
        return str(data.get("password") or ""), data.get("username")
    return str(data.get("secret") or ""), None


# ── foreground pty relay (enter / shell) ─────────────────────────────────

def _set_winsize(master_fd: int, source_fd: int) -> None:
    try:
        import fcntl
        import struct
        import termios
        size = fcntl.ioctl(source_fd, termios.TIOCGWINSZ, b"\x00" * 8)
        fcntl.ioctl(master_fd, termios.TIOCSWINSZ, size)
    except Exception:
        pass


def run_interactive(argv: list, secret: Optional[str] = None, *,
                    stdin_fd: Optional[int] = None,
                    stdout_fd: Optional[int] = None,
                    max_password_attempts: int = 3,
                    env: Optional[dict] = None) -> int:
    """Run argv attached to a fresh pty, relaying the person's terminal.

    When an ssh password prompt appears in the output and a secret was
    supplied, the secret is written to the pty master (never echoed by
    us, never logged). Returns the process exit code.
    """
    import pty as pty_mod

    if stdin_fd is None:
        stdin_fd = sys.stdin.fileno()
    if stdout_fd is None:
        stdout_fd = sys.stdout.fileno()
    master_fd, slave_fd = pty_mod.openpty()
    _set_winsize(master_fd, stdout_fd)
    proc = subprocess.Popen(
        argv, stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
        env=dict(os.environ) if env is None else env, close_fds=True)
    os.close(slave_fd)

    old_termios = None
    try:
        import termios
        import tty
        if os.isatty(stdin_fd):
            old_termios = termios.tcgetattr(stdin_fd)
            tty.setraw(stdin_fd)
    except Exception:
        old_termios = None

    attempts = 0
    tail = b""
    watch_stdin = True
    try:
        while True:
            alive = proc.poll() is None
            fds = [master_fd] + ([stdin_fd] if watch_stdin else [])
            try:
                ready, _, _ = select.select(fds, [], [], 0.1)
            except (OSError, ValueError):
                ready = []
            for fd in ready:
                if fd == master_fd:
                    try:
                        data = os.read(master_fd, 65536)
                    except OSError:
                        data = b""
                    if not data:
                        return proc.wait()
                    os.write(stdout_fd, data)
                    if secret is not None and attempts < max_password_attempts:
                        tail = (tail + data)[-_TAIL:]
                        if _PROMPT_RE.search(tail):
                            os.write(master_fd,
                                     secret.encode("utf-8") + b"\n")
                            attempts += 1
                            tail = b""
                else:
                    try:
                        data = os.read(stdin_fd, 65536)
                    except OSError:
                        data = b""
                    if data:
                        os.write(master_fd, data)
                    else:
                        watch_stdin = False
            if not alive:
                # Drain whatever the process left in the pty, then finish.
                try:
                    data = os.read(master_fd, 65536)
                except OSError:
                    data = b""
                if data:
                    os.write(stdout_fd, data)
                    continue
                return proc.wait()
    finally:
        if old_termios is not None:
            try:
                import termios
                termios.tcsetattr(stdin_fd, termios.TCSADRAIN, old_termios)
            except Exception:
                pass
        try:
            os.close(master_fd)
        except OSError:
            pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    return proc.wait()


# ── child-terminal mode (--term) ─────────────────────────────────────────

def _feed_subterminal_password(sub, secret: str, *,
                               timeout: float = 120.0) -> threading.Thread:
    """Feed the vault secret to an ssh_cli sub-terminal's pty on prompt.

    Mirrors terminal_persistence.deliver_ssh_bootstrap: write through a
    duplicated master fd so teardown cannot recycle the descriptor, and
    fall back to send_keys when the session has no direct fd.
    """
    def feed() -> None:
        deadline = time.time() + timeout
        seen = 0
        fed = 0
        while time.time() < deadline and fed < 3:
            try:
                if not sub.is_alive():
                    return
                text = sub.full_output or ""
                fresh = text[seen:]
                seen = len(text)
                if fresh and _PROMPT_RE.search(
                        fresh.encode("utf-8", "replace")[-_TAIL:]):
                    payload = secret.encode("utf-8") + b"\n"
                    master_fd = getattr(getattr(sub, "_pty", None),
                                        "master_fd", None)
                    if isinstance(master_fd, int):
                        fd = os.dup(master_fd)
                        try:
                            os.write(fd, payload)
                        finally:
                            os.close(fd)
                    else:
                        sub.send_keys(secret + "\n")
                    fed += 1
                sub.read_output(timeout=0.1)
            except Exception:
                return
            time.sleep(0.05)

    thread = threading.Thread(target=feed, daemon=True,
                              name="ssh-term-password")
    thread.start()
    return thread


def create_child_terminal(profile: dict, secret: Optional[str] = None, *,
                          name: Optional[str] = None) -> dict:
    """Create an ssh_cli child terminal through the host's own machinery.

    This is the /term --ssh <target> --cli flow, reused as-is:
    terminal_link.get_service + terminal_persistence.prepare_ssh_cli_
    launch (dual loopback tunnels, ready marker, bootstrap delivered
    over the pty after echo-off) + SubTerminalSession +
    agent_loop.register_terminal. Terminal metadata therefore carries
    only the target/port/remote-cli the host itself records -- never
    the vault secret and never the credential id.
    """
    import terminal_link
    import terminal_persistence as tp

    import laintas_cli as host

    target = tp.validate_ssh_target(_store.target_of(profile))
    port = tp.validate_ssh_port(profile.get("port"))
    remote_cli = tp.validate_ssh_remote_cli(
        profile.get("remote_cli") or "laintas-cli")
    term_name = name or profile["alias"]
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", term_name) \
            or term_name.lower() == "term0":
        raise SshError(f"invalid terminal name derived from alias: {term_name!r}")

    terminal_link.check_terminal_creation()
    try:
        service = terminal_link.get_service()
    except terminal_link.LinkError:
        if terminal_link._service is not None:
            raise
        service = None
    if service is None:
        raise SshError(
            "a remote CLI terminal needs the terminal-link service; "
            "use the default enter mode or --shell instead")

    owner = None
    try:
        owner = host.get_current_agent() or host.get_agent("primary")
    except Exception:
        owner = None
    launch = tp.prepare_ssh_cli_launch(
        service, term_name, owner.id if owner else "", target,
        parent_terminal="term0", depth=1, port=port,
        remote_cli=remote_cli, must_exist_identity=True)
    sub = None
    try:
        sub = host.SubTerminalSession(launch["command"], use_tmux=False)
        sub.start()
        tp.deliver_ssh_bootstrap(sub, launch)
        if secret:
            _feed_subterminal_password(sub, secret)
        time.sleep(0.15)
        if not sub.is_alive():
            raise SshError(f"SSH process exited ({target})")
        sub.read_output(timeout=0.1)
        reg_kwargs = {
            "name": term_name,
            "parent_terminal": "term0",
            "kind": "ssh_cli",
            "ssh_target": target,
            "ssh_remote_cli": remote_cli,
            "link_creation_id": launch["invitation"]["id"],
        }
        if port is not None:
            reg_kwargs["ssh_port"] = port
        host.register_terminal(sub, f"ssh-cli:{target}", 0, **reg_kwargs)
    except BaseException:
        if sub is not None:
            try:
                sub.close()
            except Exception:
                pass
        try:
            service.release(term_name)
        except Exception:
            pass
        raise
    return {"terminal": term_name, "ssh_target": target, "kind": "ssh_cli"}
