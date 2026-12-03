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

import os
import stat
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
KNOWN_KINDS = (KIND_SHELL, KIND_NESTED_CLI, KIND_APP)
APP_COMMAND_PREFIX = "laintas-cli app:"


def _ensure_dir() -> None:
    TERMINALS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(TERMINALS_DIR, 0o700)
    except OSError:
        pass


def registry_path() -> Path:
    return Path(TERMINALS_DIR) / "registry.json"


def infer_kind(command: str = "", app_name: str = "") -> str:
    command = str(command or "")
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


def serialize_terminal(info) -> Optional[dict]:
    """Metadata for one persistable terminal. None if it should not be saved."""
    name = str(getattr(info, "name", "") or "")
    if not name or name == "term0":
        return None
    if getattr(info, "persistent", True) is False:
        return None
    command = str(getattr(info, "command", "") or "")
    kind = str(getattr(info, "kind", "") or infer_kind(
        command, getattr(info, "app_name", "") or ""))
    if kind not in KNOWN_KINDS:
        kind = infer_kind(command)
    last_cwd = getattr(info, "last_cwd", None)
    if not last_cwd:
        session = getattr(info, "session", None)
        last_cwd = getattr(session, "_laintas_last_cwd", None) if session else None
    return {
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
