"""SSH profile storage for the ssh extension.

A profile is everything about a connection EXCEPT the secret: alias,
host, user, port, jump host, the profile's default mode, and the id of
the password-vault entry that holds the password. The password itself
never appears here -- it stays in the vault and is fetched by id at
connect time, in the host process only (see connect.py).

Storage mirrors the project extension: the host supplies a directory
scoped to the active account; standalone use falls back to
``~/.laintas/ssh/profiles.json``. Writes are atomic (temp file, fsync,
``os.replace``). Stdlib only: this module must not import the host.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Optional

MODES = ("enter", "term", "shell")
DEFAULT_MODE = "enter"

_ALIAS_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_FORBIDDEN = ("\x00", "\n", "\r", " ", "\t")

_account_dir: Optional[Path] = None


def bind_storage(directory: Optional[Path]) -> None:
    global _account_dir
    _account_dir = Path(directory) if directory is not None else None


def storage_dir() -> Path:
    """The extension's data directory, resolved fresh on every call."""
    if _account_dir is not None:
        return _account_dir
    base = os.environ.get("LAINTAS_HOME") or str(Path.home() / ".laintas")
    return Path(base).expanduser() / "ssh"


def profiles_path() -> Path:
    return storage_dir() / "profiles.json"


def _read_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, ValueError):
        return default
    return value if isinstance(value, type(default)) else default


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def empty_store() -> dict:
    return {"version": 1, "profiles": []}


def load_store() -> dict:
    data = _read_json(profiles_path(), empty_store())
    data.setdefault("version", 1)
    data.setdefault("profiles", [])
    return data


def save_store(store: dict) -> None:
    _write_json(profiles_path(), store)


def _check_token(value: str, field: str) -> str:
    text = str(value or "").strip()
    if not text or text.startswith("-") or any(ch in text for ch in _FORBIDDEN):
        raise ValueError(f"invalid {field}: {value!r}")
    return text


def validate_alias(alias: str) -> str:
    text = str(alias or "").strip()
    if not _ALIAS_RE.fullmatch(text) or text.startswith("-") \
            or text.lower() == "term0":
        raise ValueError(
            "alias must be 1-64 letters, digits, dot, underscore or hyphen")
    return text


def find_profile(store: dict, alias: str) -> Optional[dict]:
    if not alias:
        return None
    lowered = str(alias).lower()
    for profile in store["profiles"]:
        if profile["alias"].lower() == lowered:
            return profile
    return None


def add_profile(store: dict, alias: str, host: str, user: str = "",
                port=None, jump: str = "", credential_id: str = "",
                remote_cli: str = "laintas-cli",
                mode: str = DEFAULT_MODE) -> dict:
    alias = validate_alias(alias)
    if find_profile(store, alias) is not None:
        raise ValueError(f"a profile named {alias!r} already exists")
    host = _check_token(host, "host")
    user = _check_token(user, "user") if user else ""
    jump = _check_token(jump, "jump host") if jump else ""
    if port is not None and port != "":
        try:
            port = int(port)
        except (TypeError, ValueError):
            raise ValueError("port must be an integer between 1 and 65535")
        if not 1 <= port <= 65535:
            raise ValueError("port must be between 1 and 65535")
    else:
        port = None
    credential_id = str(credential_id or "").strip()
    if credential_id and any(ch in credential_id for ch in _FORBIDDEN):
        raise ValueError("invalid credential id")
    mode = str(mode or DEFAULT_MODE).strip().lower()
    if mode not in MODES:
        raise ValueError(f"mode must be one of: {', '.join(MODES)}")
    stamp = time.time()
    profile = {
        "alias": alias,
        "host": host,
        "user": user,
        "port": port,
        "jump": jump,
        "credential_id": credential_id,
        "remote_cli": str(remote_cli or "laintas-cli").strip() or "laintas-cli",
        "mode": mode,
        "created": stamp,
        "updated": stamp,
    }
    store["profiles"].append(profile)
    return profile


def remove_profile(store: dict, alias: str) -> Optional[dict]:
    profile = find_profile(store, alias)
    if profile is None:
        return None
    store["profiles"] = [p for p in store["profiles"] if p is not profile]
    return profile


def split_target(target: str) -> tuple:
    """Split ``user@host`` into (user, host); user is "" when absent."""
    text = _check_token(target, "target")
    if "@" in text:
        user, host = text.rsplit("@", 1)
        return _check_token(user, "user"), _check_token(host, "host")
    return "", text


def target_of(profile: dict) -> str:
    """The ssh target for a profile: ``user@host`` or just ``host``."""
    if profile.get("user"):
        return f"{profile['user']}@{profile['host']}"
    return str(profile["host"])
