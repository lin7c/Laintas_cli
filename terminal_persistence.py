"""Terminal registry persistence — survives CLI process restarts.

Named sub-terminals (and /app host terminals) are serialized under
`~/.laintas/terminals/registry.json`. The live PTY cannot outlive this
process; restore respawns a new shell (or nested CLI / application) with
the same name, parent, index, cwd and agent bindings.

term0 is created every launch and is never stored. Ephemeral terminals
(persistent=False) are also omitted. User-initiated /terminate forgets a
record; process shutdown saves first and does not forget.

Agent identity stays separate from terminal identity: this module stores
terminal metadata and the ids of stationed/dialog agents, not the agents
themselves.
"""
from __future__ import annotations

import json
import os
import random
import re
import secrets
import shlex
import socket
import stat
import threading
import time
from pathlib import Path
from typing import Optional

import json_store
import paths

TERMINALS_DIR = paths.account_path("TERMINALS_DIR")
SCHEMA_VERSION = 1
KIND_SHELL = "shell"
KIND_NESTED_CLI = "nested_cli"
KIND_APP = "app"
KIND_SSH = "ssh"
KIND_SSH_CLI = "ssh_cli"
KIND_ENDLOOM = "endloom"
KNOWN_KINDS = (KIND_SHELL, KIND_NESTED_CLI, KIND_APP, KIND_SSH, KIND_SSH_CLI, KIND_ENDLOOM)
APP_COMMAND_PREFIX = "laintas-cli app:"
SSH_COMMAND_PREFIX = "ssh:"
SSH_CLI_COMMAND_PREFIX = "ssh-cli:"
ENDLOOM_COMMAND_PREFIX = "endloom:"
_SSH_TARGET_RE = re.compile(r"^[A-Za-z0-9._@:\[\]-]{1,253}$")
_ENDLOOM_IDENT_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_ENDLOOM_DRIVERS = ("native", "docker", "microvm")
_ENDLOOM_ROLES = ("owner", "guest", "operator")
_ENDLOOM_ACCESS = ("", "rw", "ro")
_REMOTE_CLI_FORBIDDEN = frozenset(";&|`$<>\n\r\x00")


def _ensure_dir() -> None:
    TERMINALS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(TERMINALS_DIR, 0o700)
    except OSError:
        pass


def registry_path() -> Path:
    return Path(TERMINALS_DIR) / "registry.json"


def validate_ssh_target(target: str) -> str:
    """Validate an SSH host/user@host target against option and shell injection."""
    value = str(target or "").strip()
    if not value or value.startswith("-") or not _SSH_TARGET_RE.fullmatch(value):
        raise ValueError(
            "Invalid SSH target. Use host or user@host (letters, digits, ., _, -, :, [], @; cannot start with '-')."
        )
    if "@" in value:
        user, host = value.rsplit("@", 1)
        if not user or not host or host.startswith("-"):
            raise ValueError("Invalid SSH target: expected user@host.")
    return value


def validate_ssh_port(port) -> Optional[int]:
    """Validate an optional SSH port (1-65535)."""
    if port is None or port == "":
        return None
    if isinstance(port, bool):
        raise ValueError("SSH port must be an integer between 1 and 65535.")
    try:
        num = int(port)
    except (TypeError, ValueError) as exc:
        raise ValueError("SSH port must be an integer between 1 and 65535.") from exc
    if not (1 <= num <= 65535):
        raise ValueError("SSH port must be between 1 and 65535.")
    return num


def validate_ssh_identity(identity, *, must_exist: bool = False) -> Optional[str]:
    """Validate an optional SSH identity file path."""
    if identity is None:
        return None
    raw = str(identity).strip()
    if not raw:
        return None
    if raw.startswith("-") or any(ch in raw for ch in ("\x00", "\n", "\r")):
        raise ValueError("Invalid SSH identity file path.")
    expanded = os.path.expanduser(raw)
    if must_exist and not os.path.isfile(expanded):
        raise ValueError(f"SSH identity file not found: {expanded}")
    return expanded


def build_ssh_command(target: str, *, port=None, identity=None,
                      ssh_bin: str = "ssh", must_exist_identity: bool = False) -> str:
    """Build a shell-safe `exec ssh ...` command for a first-class SSH sub-terminal."""
    clean_target = validate_ssh_target(target)
    clean_port = validate_ssh_port(port)
    clean_identity = validate_ssh_identity(identity, must_exist=must_exist_identity)
    argv = [
        ssh_bin,
        "-tt",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
    ]
    if clean_port is not None:
        argv += ["-p", str(clean_port)]
    if clean_identity:
        argv += ["-i", clean_identity]
    argv += ["--", clean_target]
    return "exec " + shlex.join(argv)


def validate_ssh_remote_cli(remote_cli) -> str:
    """Validate optional remote CLI command (default: 'laintas-cli')."""
    raw = str(remote_cli or "laintas-cli").strip() or "laintas-cli"
    if len(raw) > 512 or raw.startswith("-") or any(ch in _REMOTE_CLI_FORBIDDEN for ch in raw):
        raise ValueError("Invalid remote CLI command.")
    try:
        tokens = shlex.split(raw)
    except ValueError as exc:
        raise ValueError(f"Invalid remote CLI command: {exc}") from exc
    if not tokens or tokens[0].startswith("-"):
        raise ValueError("Invalid remote CLI command.")
    return raw


def _pick_free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _pick_remote_tunnel_ports() -> tuple[int, int]:
    first = random.randint(38000, 60998)
    second = random.randint(38000, 60998)
    if second == first:
        second = first + 1
    return first, second


def build_ssh_cli_command(
    target: str,
    *,
    terminal_name: str,
    parent_terminal: str,
    depth: int,
    instance_id: str,
    # Older callers pass these. Never interpolate credentials in argv.
    invitation: Optional[dict] = None,
    worker_secret: Optional[str] = None,
    parent_peer: Optional[dict] = None,
    local_worker_port: int,
    remote_worker_port: int,
    remote_ctrl_port: int,
    ctrl_port: int,
    port=None,
    identity=None,
    remote_cli: str = "laintas-cli",
    ssh_bin: str = "ssh",
    must_exist_identity: bool = False,
    ready_marker: str = "LAINTAS_LINK_READY",
) -> str:
    """Build a dual-tunneled `exec ssh ...` command launching a linked remote laintas-cli.

    Tunnel layout (all loopback-only, encrypted by SSH):
      -L 127.0.0.1:local_worker_port  -> remote 127.0.0.1:remote_worker_port (controller -> worker RPC)
      -R 127.0.0.1:remote_ctrl_port   -> local  127.0.0.1:ctrl_port          (worker -> controller commit/release)
    """
    clean_target = validate_ssh_target(target)
    clean_port = validate_ssh_port(port)
    clean_identity = validate_ssh_identity(identity, must_exist=must_exist_identity)
    clean_cli = validate_ssh_remote_cli(remote_cli)
    cli_tokens = shlex.split(clean_cli)

    terminal_id = paths.child_terminal_id(terminal_name, parent_terminal or "term0")
    remote_env = {
        "LAINTAS_TERMINAL_ID": terminal_id,
        "LAINTAS_INSTANCE_ID": str(instance_id),
        "LAINTAS_TERM_LISTEN_PORT": str(int(remote_worker_port)),
    }
    exports = "; ".join(f"export {k}={shlex.quote(v)}" for k, v in remote_env.items())
    cli_argv = cli_tokens + [
        "--depth", str(max(1, int(depth))),
        "--terminal-name", terminal_name,
        "--parent-terminal", parent_terminal or "term0",
    ]
    # The command line is public on many systems. Read a single, tab-delimited
    # record from the authenticated SSH channel, only after disabling echo.
    # Split the marker so even a diagnostic echoing argv cannot trigger delivery.
    marker_parts = shlex.join([ready_marker[:8], ready_marker[8:]])
    remote_inner = (
        f"{exports}; saved=$(stty -g) && stty -echo && "
        f"printf '\\n%s%s\\n' {marker_parts} && "
        "IFS='\t' read -r LAINTAS_TERM_SECRET LAINTAS_TERM_PARENT_PEER LAINTAS_TERM_INVITE && "
        'stty "$saved" && export LAINTAS_TERM_SECRET LAINTAS_TERM_PARENT_PEER LAINTAS_TERM_INVITE && '
        f"exec {shlex.join(cli_argv)}"
    )
    remote_cmd = "sh -c " + shlex.quote(remote_inner)

    argv = [
        ssh_bin,
        "-tt",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-o", "ExitOnForwardFailure=yes",
        "-L", f"127.0.0.1:{int(local_worker_port)}:127.0.0.1:{int(remote_worker_port)}",
        "-R", f"127.0.0.1:{int(remote_ctrl_port)}:127.0.0.1:{int(ctrl_port)}",
    ]
    if clean_port is not None:
        argv += ["-p", str(clean_port)]
    if clean_identity:
        argv += ["-i", clean_identity]
    argv += ["--", clean_target, remote_cmd]
    return "exec " + shlex.join(argv)


def prepare_ssh_cli_launch(
    service,
    name: str,
    owner_id: str,
    target: str,
    *,
    parent_terminal: str = "term0",
    depth: int = 1,
    port=None,
    identity=None,
    remote_cli: str = "laintas-cli",
    ssh_bin: str = "ssh",
    must_exist_identity: bool = False,
) -> dict:
    """Reserve a terminal_link creation invite + direct tunnel peer and build the SSH command."""
    clean_target = validate_ssh_target(target)
    clean_port = validate_ssh_port(port)
    clean_identity = validate_ssh_identity(identity, must_exist=must_exist_identity)
    clean_cli = validate_ssh_remote_cli(remote_cli)

    transport = getattr(service, "transport", None)
    server = getattr(transport, "server", None)
    ctrl_port = int(getattr(server, "server_port", 0) or 0)
    ctrl_secret = str(getattr(transport, "secret", "") or "")
    ctrl_ref = str(getattr(transport, "ref", "") or "")
    if not ctrl_port or not ctrl_secret or not ctrl_ref:
        raise RuntimeError("Local terminal-link endpoint is not listening.")

    local_worker_port = _pick_free_local_port()
    remote_worker_port, remote_ctrl_port = _pick_remote_tunnel_ports()
    worker_secret = secrets.token_hex(32)
    tunnel_secret = secrets.token_hex(32)
    ready_marker = "LAINTAS_LINK_READY_" + secrets.token_hex(16)

    instance, invitation = service.prepare_created(name, owner_id)
    worker_ref = "local:" + instance
    try:
        transport.register_peer(
            worker_ref,
            port=local_worker_port,
            secret=worker_secret, local_secret=tunnel_secret,
            user_id=getattr(service, "user_id", ""),
        )
        parent_peer = {
            "ref": ctrl_ref,
            "port": remote_ctrl_port,
            "secret": tunnel_secret,
            "user_id": getattr(service, "user_id", ""),
        }
        ssh_cmd = build_ssh_cli_command(
            clean_target,
            terminal_name=name,
            ready_marker=ready_marker,
            parent_terminal=parent_terminal,
            depth=depth,
            instance_id=instance,
            local_worker_port=local_worker_port,
            remote_worker_port=remote_worker_port,
            remote_ctrl_port=remote_ctrl_port,
            ctrl_port=ctrl_port,
            port=clean_port,
            identity=clean_identity,
            remote_cli=clean_cli,
            ssh_bin=ssh_bin,
            must_exist_identity=must_exist_identity,
        )
    except BaseException:
        transport.unregister_peer(worker_ref)
        try:
            service.release(name)
        except Exception:
            pass
        raise
    return {
        "command": ssh_cmd,
        "ready_marker": ready_marker,
        "bootstrap": ("\t".join((worker_secret, json.dumps(parent_peer, separators=(",", ":")),
                                 json.dumps(invitation, separators=(",", ":")))) + "\n").encode("ascii"),
        "instance": instance,
        "invitation": invitation,
        "ssh_target": clean_target,
        "ssh_port": clean_port,
        "ssh_identity": clean_identity,
        "ssh_remote_cli": clean_cli,
        "local_worker_port": local_worker_port,
        "remote_worker_port": remote_worker_port,
        "remote_ctrl_port": remote_ctrl_port,
    }


def deliver_ssh_bootstrap(sub, launch: dict) -> None:
    """Wait for the remote shell after interactive SSH authentication."""
    marker = launch["ready_marker"]
    payload = launch.pop("bootstrap")
    expires = launch["invitation"]["expires"]
    # Keep our own reference so teardown cannot recycle the descriptor under
    # this writer for a different terminal.
    fd = os.dup(sub._pty.master_fd)

    def deliver():
        import termios
        try:
            while time.time() < expires and sub.is_alive():
                if marker in sub.full_output.splitlines():
                    if termios.tcgetattr(fd)[3] & termios.ECHO:
                        break
                    if os.write(fd, payload) != len(payload):
                        break
                    return
                sub.read_output(timeout=0.1)
                time.sleep(0.02)
        except (OSError, ValueError, AttributeError, termios.error):
            pass
        finally:
            os.close(fd)
        sub.close()

    try:
        threading.Thread(target=deliver, daemon=True, name="ssh-link-bootstrap").start()
    except BaseException:
        os.close(fd)
        raise


def validate_endloom_node(node) -> Optional[str]:
    if node is None:
        return None
    raw = str(node).strip()
    if not raw:
        return None
    if raw.startswith("remote:"):
        raw = raw[len("remote:"):]
    if not _ENDLOOM_IDENT_RE.fullmatch(raw):
        raise ValueError("Invalid Endloom node name (use 1-64 letters, digits, '.', '_', or '-').")
    return raw


def validate_endloom_driver(driver) -> str:
    raw = str(driver or "native").strip().lower() or "native"
    if raw not in _ENDLOOM_DRIVERS:
        raise ValueError(f"Invalid Endloom driver {raw!r}; choose from {', '.join(_ENDLOOM_DRIVERS)}.")
    return raw


def validate_endloom_role(role) -> str:
    raw = str(role or "owner").strip().lower() or "owner"
    if raw not in _ENDLOOM_ROLES:
        raise ValueError(f"Invalid Endloom seat role {raw!r}; choose from {', '.join(_ENDLOOM_ROLES)}.")
    return raw


def validate_endloom_access(access) -> str:
    raw = str(access or "").strip().lower()
    if raw not in _ENDLOOM_ACCESS:
        raise ValueError("Invalid Endloom seat access; choose 'rw' or 'ro'.")
    return raw


def validate_endloom_ttl(ttl) -> int:
    if ttl is None or ttl == "":
        return 0
    if isinstance(ttl, bool):
        raise ValueError("Endloom TTL must be a non-negative integer (seconds).")
    try:
        num = int(ttl)
    except (TypeError, ValueError) as exc:
        raise ValueError("Endloom TTL must be a non-negative integer (seconds).") from exc
    if num < 0 or num > 30 * 86400:
        raise ValueError("Endloom TTL must be between 0 and 2592000 seconds.")
    return num


def format_endloom_command(env_name: str, *, node: Optional[str] = None,
                           driver: str = "native", role: str = "owner") -> str:
    loc = f"{node}/{env_name}" if node else env_name
    return f"{ENDLOOM_COMMAND_PREFIX}{loc} ({driver},{role})"


def infer_kind(command: str = "", app_name: str = "", ssh_target: str = "",
               endloom_env: str = "", endloom_node: str = "") -> str:
    command = str(command or "")
    if endloom_env or endloom_node or command.startswith(ENDLOOM_COMMAND_PREFIX):
        return KIND_ENDLOOM
    if command.startswith(SSH_CLI_COMMAND_PREFIX):
        return KIND_SSH_CLI
    if ssh_target or command.startswith(SSH_COMMAND_PREFIX):
        return KIND_SSH
    if app_name or command.startswith(APP_COMMAND_PREFIX):
        return KIND_APP
    if command == "laintas-cli" or command.startswith("laintas-cli "):
        return KIND_NESTED_CLI
    return KIND_SHELL


def infer_app_name(command: str = "", app_name: str = "") -> str:
    if app_name:
        return str(app_name)
    command = str(command or "")
    if command.startswith(APP_COMMAND_PREFIX):
        return command[len(APP_COMMAND_PREFIX):].strip()
    return ""


def infer_ssh_target(command: str = "", ssh_target: str = "") -> str:
    if ssh_target:
        return str(ssh_target).strip()
    command = str(command or "")
    if command.startswith(SSH_CLI_COMMAND_PREFIX):
        return command[len(SSH_CLI_COMMAND_PREFIX):].strip()
    if command.startswith(SSH_COMMAND_PREFIX):
        return command[len(SSH_COMMAND_PREFIX):].strip()
    return ""


def serialize_terminal(info) -> Optional[dict]:
    """Metadata for one persistable terminal. None if it should not be saved."""
    name = str(getattr(info, "name", "") or "")
    if not name or name == "term0":
        return None
    if getattr(info, "persistent", True) is False:
        return None
    command = str(getattr(info, "command", "") or "")
    ssh_target = infer_ssh_target(command, getattr(info, "ssh_target", "") or "")
    endloom_env = str(getattr(info, "endloom_env", "") or "")
    endloom_node = str(getattr(info, "endloom_node", "") or "")
    kind = str(getattr(info, "kind", "") or infer_kind(
        command, getattr(info, "app_name", "") or "", ssh_target, endloom_env, endloom_node))
    if kind not in KNOWN_KINDS:
        kind = infer_kind(command, "", ssh_target, endloom_env, endloom_node)
    last_cwd = getattr(info, "last_cwd", None)
    if not last_cwd:
        session = getattr(info, "session", None)
        last_cwd = getattr(session, "_laintas_last_cwd", None) if session else None
    record = {
        "schema_version": SCHEMA_VERSION,
        "name": name,
        "command": command,
        "kind": kind,
        "app_name": infer_app_name(command, getattr(info, "app_name", "") or ""),
        "parent_terminal": getattr(info, "parent_terminal", None) or "term0",
        "index": int(getattr(info, "index", 0) or 0),
        "created_at": getattr(info, "created_at", time.time()),
        "created_by": getattr(info, "created_by", "") or "",
        "stationed_agent_id": getattr(info, "stationed_agent_id", None),
        "dialog_agent_id": getattr(info, "dialog_agent_id", None),
        "model_override": getattr(info, "model_override", None),
        "provider_override": getattr(info, "provider_override", None),
        "trigger_pattern": getattr(info, "trigger_pattern", None),
        "trigger_agent_ids": list(getattr(info, "trigger_agent_ids", None) or []),
        "trigger_debounce_ms": float(getattr(info, "trigger_debounce_ms", 500.0) or 500.0),
        "trigger_max_per_scan": int(getattr(info, "trigger_max_per_scan", 50) or 50),
        "retain_completed": bool(getattr(info, "retain_completed", False)),
        "last_cwd": str(last_cwd) if last_cwd else None,
        "persistent": True,
    }
    if ssh_target:
        record["ssh_target"] = ssh_target
    ssh_port = getattr(info, "ssh_port", None)
    if ssh_port is not None:
        record["ssh_port"] = int(ssh_port)
    ssh_identity = getattr(info, "ssh_identity", None)
    if ssh_identity:
        record["ssh_identity"] = str(ssh_identity)
    ssh_remote_cli = getattr(info, "ssh_remote_cli", None)
    if ssh_remote_cli:
        record["ssh_remote_cli"] = str(ssh_remote_cli)
    if kind == KIND_ENDLOOM or endloom_env or endloom_node:
        if endloom_env:
            record["endloom_env"] = endloom_env
        if endloom_node:
            record["endloom_node"] = endloom_node
        endloom_driver = getattr(info, "endloom_driver", None)
        if endloom_driver:
            record["endloom_driver"] = str(endloom_driver)
        endloom_image = getattr(info, "endloom_image", None)
        if endloom_image:
            record["endloom_image"] = str(endloom_image)
        endloom_role = getattr(info, "endloom_role", None)
        if endloom_role:
            record["endloom_role"] = str(endloom_role)
        endloom_access = getattr(info, "endloom_access", None)
        if endloom_access:
            record["endloom_access"] = str(endloom_access)
        endloom_ttl = getattr(info, "endloom_ttl", None)
        if endloom_ttl:
            record["endloom_ttl"] = int(endloom_ttl)
    return record


def load_all() -> list[dict]:
    data = json_store.load_json(registry_path(), dict)
    if not isinstance(data, dict):
        return []
    records = data.get("terminals")
    if not isinstance(records, list):
        return []
    out = []
    seen = set()
    for item in records:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name == "term0" or name in seen:
            continue
        seen.add(name)
        out.append(item)
    return out


def save_all(records: list[dict]) -> bool:
    """Replace the workspace registry with ``records`` (term0 already omitted)."""
    try:
        _ensure_dir()
    except OSError:
        return False
    cleaned = []
    seen = set()
    for item in records:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or name == "term0" or name in seen:
            continue
        seen.add(name)
        cleaned.append(item)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "saved_at": time.time(),
        "terminals": cleaned,
    }
    try:
        json_store.save_json_atomic(registry_path(), payload,
                                    mode=stat.S_IRUSR | stat.S_IWUSR)
        return True
    except (OSError, TypeError, ValueError):
        return False


def delete_terminal(name: str) -> bool:
    """Forget one persisted terminal. Returns True if it was present."""
    name = str(name or "").strip()
    if not name:
        return False
    records = load_all()
    kept = [item for item in records if item.get("name") != name]
    if len(kept) == len(records):
        return False
    return save_all(kept)


def upsert_terminal(record: dict) -> bool:
    name = str((record or {}).get("name") or "").strip()
    if not name or name == "term0":
        return False
    records = [item for item in load_all() if item.get("name") != name]
    records.append(record)
    return save_all(records)
