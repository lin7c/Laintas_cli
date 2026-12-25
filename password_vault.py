"""password_vault: encrypted credential storage backing /password.

Implements the storage half of docs/password-vault-design.md:

- AES-256-GCM (audited `cryptography` package) with a fresh random nonce per
  encryption; the format version is bound as AEAD associated data.
- scrypt (memory-hard) passphrase derivation with a random 32-byte salt;
  KDF parameters live in a plaintext header inside the vault file.
- vault.bin is the single source of truth and is replaced atomically
  (write-temp + fsync + rename), so a crash leaves either the complete old
  or the complete new state, never a mixture.
- meta.json is a disposable cache of public metadata (opaque id,
  user-written description, approved HTTPS origins) so listings work while
  the vault is locked. It is rebuilt from vault.bin on unlock and after
  every mutation. Usernames, passwords, and notes live only inside the
  encrypted blob and are never written anywhere else.
- The derived key exists only in process memory, auto-locks after
  AUTOLOCK_SECONDS of inactivity, and references are dropped on lock/exit.
  Python cannot guarantee memory erasure; references are simply discarded.
- Everything fails closed: truncated files, tampered ciphertext, version
  mismatch, or malformed JSON are hard errors, never silent partial loads.

This module never prints, logs, or returns secret values except through
get_secret(), which exists for a future trusted broker process and must
never be wired to a model-facing tool.
"""

from __future__ import annotations

import base64
import csv
import fcntl
import functools
import io
import ipaddress
import json
import math
import os
import re
import secrets
import sys
import tempfile
import threading
import time
import urllib.parse
import weakref
from datetime import datetime, timezone
from hashlib import scrypt

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

VAULT_FORMAT = 2
_MAGIC = b"LPV1\n"
# The AAD deliberately stays b"password-vault:1": format 2 reuses the
# format-1 AEAD binding so v1 vaults remain decryptable and migrate
# transparently on unlock. The in-blob "format" field distinguishes the
# payload versions.
_AAD = b"password-vault:1"
_KINDS = ("login", "secret", "note")
POLICIES = ("auto", "approve", "manual")
DEFAULT_POLICY = "approve"
PIN_LENGTH = 6
_PIN_RE = re.compile(r"^\d{6}$")
NONCE_BYTES = 12
SALT_BYTES = 32
AUTOLOCK_SECONDS = 600
AUTOLOCK_OPTIONS = (300, 900, 1800, 0)  # 5m, 15m, 30m, lock-on-close


def normalize_digits(text: str) -> str:
    """Fold full-width Chinese digits (０-９) to ASCII digits (0-9)."""
    out = []
    for ch in str(text or ""):
        code = ord(ch)
        if 0xFF10 <= code <= 0xFF19:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(ch)
    return "".join(out)


def is_valid_pin(value: str) -> bool:
    """True when *value* is a 6-digit numeric PIN (matching laintas-vault)."""
    return isinstance(value, str) and bool(_PIN_RE.fullmatch(value))

_SCRYPT_N = 2 ** 15
_SCRYPT_R = 8
_SCRYPT_P = 1
_KEY_LEN = 32
# hashlib.scrypt requires maxmem >= 128*r*n; give comfortable headroom so
# unlock never dies on the OpenSSL default limit.
_SCRYPT_MAXMEM = 128 * _SCRYPT_R * _SCRYPT_N * 4

_DESCRIPTION_MAX = 200
_ID_RE = re.compile(r"^cred_[0-9a-f]{12}$")

#: Sentinel for update_entry(): leave this field unchanged.
KEEP = object()


class VaultError(RuntimeError):
    """Vault state is unusable (corrupt, tampered, or wrong format)."""


class VaultAuthError(VaultError):
    """Decryption failed: wrong passphrase or tampered ciphertext."""


class VaultNotInitialized(VaultError):
    """No vault exists yet."""


class VaultExists(VaultError):
    """A vault already exists where one was about to be created."""


class VaultLocked(RuntimeError):
    """A secret operation was requested while the vault is locked."""


def _root_laintas_dir() -> str:
    env_home = os.environ.get("LAINTAS_HOME", "").strip()
    if env_home:
        return os.path.abspath(os.path.expanduser(env_home))
    return os.path.join(os.path.expanduser("~"), ".laintas")


def legacy_vault_dir() -> str:
    """Shared root vault location used before per-account isolation."""
    return os.path.join(_root_laintas_dir(), "password-vault")


def default_vault_dir() -> str:
    """Resolve the active account's password vault directory.

    When signed into an account profile (paths.ACCOUNT_USER_ID configured and
    HOME not overridden outside ROOT_HOME), isolate the vault inside that
    account's directory (~/.laintas/accounts/<sha256(userId)>/password-vault)
    so switching accounts never exposes another account's metadata cache.
    """
    env_home = os.environ.get("LAINTAS_HOME", "").strip()
    if env_home:
        base = os.path.abspath(os.path.expanduser(env_home))
        paths_mod = sys.modules.get("paths")
        if (paths_mod is not None and getattr(paths_mod, "_ACCOUNT_CONFIGURED", False)
                and getattr(paths_mod, "ACCOUNT_USER_ID", "")
                and os.path.abspath(str(paths_mod.ROOT_HOME)) == base):
            return os.path.join(str(paths_mod.LAINTAS_HOME), "password-vault")
        return os.path.join(base, "password-vault")

    paths_mod = sys.modules.get("paths")
    user_home = os.path.abspath(os.path.expanduser("~"))
    if (paths_mod is not None and getattr(paths_mod, "_ACCOUNT_CONFIGURED", False)
            and getattr(paths_mod, "ACCOUNT_USER_ID", "")
            and os.path.abspath(str(paths_mod.ROOT_HOME)) == os.path.join(user_home, ".laintas")):
        return os.path.join(str(paths_mod.LAINTAS_HOME), "password-vault")
    return os.path.join(user_home, ".laintas", "password-vault")


def normalize_policy(policy=None) -> str:
    if policy is None or policy == "":
        return DEFAULT_POLICY
    if isinstance(policy, str) and policy in POLICIES:
        return policy
    raise VaultError(f"unsupported credential policy: {policy!r} (expected one of {', '.join(POLICIES)})")


def coerce_origin(origin: str):
    """Extract an exact HTTPS origin from a pasted HTTPS URL (stripping path/query/fragment).

    Unlike normalize_origin(), this accepts a pasted full HTTPS URL such as
    'https://github.com/login?return_to=%2F' and returns 'https://github.com'.
    Still strictly rejects http://, bare hostnames without https://, wildcards,
    userinfo, control chars, or invalid ports.
    """
    if not isinstance(origin, str):
        return None
    text = origin.strip()
    if not text or any(ord(ch) <= 32 or ord(ch) == 127 for ch in text):
        return None
    direct = normalize_origin(text)
    if direct is not None:
        return direct
    try:
        parsed = urllib.parse.urlsplit(text)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or "@" in parsed.netloc or not parsed.hostname:
        return None
    if parsed.netloc.endswith(":"):
        return None
    host = parsed.hostname.lower()
    if ":" in host:
        candidate = f"https://[{host}]" + (f":{port}" if port is not None else "")
    else:
        candidate = f"https://{host}" + (f":{port}" if port is not None else "")
    return normalize_origin(candidate)


_PW_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_PW_LOWER = "abcdefghijkmnopqrstuvwxyz"
_PW_DIGITS = "23456789"
_PW_SYMBOLS = "!@#$%^&*-_=+?"
_PW_ALL = _PW_UPPER + _PW_LOWER + _PW_DIGITS + _PW_SYMBOLS


def generate_password(length: int = 20) -> str:
    """Generate a cryptographically random strong password."""
    length = max(12, min(128, int(length)))
    chars = [
        secrets.choice(_PW_UPPER),
        secrets.choice(_PW_LOWER),
        secrets.choice(_PW_DIGITS),
        secrets.choice(_PW_SYMBOLS),
    ]
    chars.extend(secrets.choice(_PW_ALL) for _ in range(length - len(chars)))
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def password_strength(password: str) -> dict:
    """Estimate password strength without returning or logging the password."""
    if not isinstance(password, str) or not password:
        return {"score": 0, "label": "empty", "bits": 0}
    pool = 0
    if any("a" <= c <= "z" for c in password):
        pool += 26
    if any("A" <= c <= "Z" for c in password):
        pool += 26
    if any("0" <= c <= "9" for c in password):
        pool += 10
    if any(not c.isalnum() for c in password):
        pool += 32
    bits = int(round(len(password) * math.log2(max(pool, 1))))
    if bits < 36 or len(password) < 8:
        return {"score": 1, "label": "weak", "bits": bits}
    if bits < 56:
        return {"score": 2, "label": "fair", "bits": bits}
    if bits < 76:
        return {"score": 3, "label": "good", "bits": bits}
    return {"score": 4, "label": "strong", "bits": bits}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_origin(origin: str):
    """Canonicalize to exactly 'https://host' or 'https://host:port'.

    Returns None for anything that is not an explicit HTTPS origin: http,
    wildcards, userinfo, paths, queries, fragments, or bad ports.
    Subdomains are NOT expanded — origin matching is exact by design.
    """
    if not isinstance(origin, str):
        return None
    text = origin.strip()
    if not text:
        return None
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in text):
        return None
    try:
        parsed = urllib.parse.urlsplit(text)
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "https" or "@" in parsed.netloc:
        return None
    host = (parsed.hostname or "").lower()
    if not host or any(ch in host for ch in "*\\%") or port == 0:
        return None
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return None
    try:
        if ":" in host:
            host = f"[{ipaddress.IPv6Address(host).compressed}]"
        else:
            host = host.encode("idna").decode("ascii")
            labels = host.rstrip(".").split(".")
            if len(host) > 253 or any(
                    not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in labels):
                return None
    except (ValueError, UnicodeError):
        return None
    if parsed.netloc.endswith(":"):
        return None
    if port is None or port == 443:
        return f"https://{host}"
    return f"https://{host}:{port}"


def _valid_id(value) -> bool:
    return isinstance(value, str) and _ID_RE.fullmatch(value) is not None


def _clean_description(description) -> str:
    if not isinstance(description, str):
        raise VaultError("description must be text")
    text = (description or "").strip()
    if not text:
        raise VaultError("description must not be empty")
    if len(text) > _DESCRIPTION_MAX:
        raise VaultError(f"description longer than {_DESCRIPTION_MAX} characters")
    if any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in text):
        raise VaultError("description must be a single line")
    return text


def _clean_origins(origins) -> list:
    """Validate user-supplied origins at write time; returns canonical list."""
    if isinstance(origins, str) or not isinstance(origins, (list, tuple)) or not origins:
        raise VaultError("origins must be a non-empty list of exact HTTPS origins")
    canon = []
    for origin in origins:
        normalized = normalize_origin(origin if isinstance(origin, str) else "")
        if normalized is None:
            raise VaultError(
                f"not an exact HTTPS origin: {origin!r} "
                "(no http, wildcards, paths, userinfo, or subdomain expansion)")
        if normalized not in canon:
            canon.append(normalized)
    return canon


def _validate_origins_list(origins, *, allow_empty: bool = False) -> None:
    """Validate stored origins: canonical, no duplicates; non-empty unless
    explicitly allowed (secret entries may have no origin at all)."""
    if not isinstance(origins, list):
        raise VaultError("entry origins must be a list")
    if not origins and not allow_empty:
        raise VaultError("entry origins must be a non-empty list")
    seen = set()
    for origin in origins:
        if not isinstance(origin, str) or normalize_origin(origin) != origin:
            raise VaultError(f"entry origin is not canonical: {origin!r}")
        if origin in seen:
            raise VaultError("duplicate entry origin")
        seen.add(origin)


def _validate_kdf(kdf) -> dict:
    if not isinstance(kdf, dict):
        raise VaultError("vault header: kdf block missing")
    if set(kdf) != {"algo", "salt", "n", "r", "p", "dklen"}:
        raise VaultError("vault header: unexpected kdf fields")
    if kdf["algo"] != "scrypt":
        raise VaultError("vault header: unsupported kdf algorithm")
    for name in ("n", "r", "p", "dklen"):
        if type(kdf[name]) is not int:
            raise VaultError("vault header: non-integer kdf parameter")
    if not (2 ** 14 <= kdf["n"] <= 2 ** 22) or kdf["n"] & (kdf["n"] - 1):
        raise VaultError("vault header: kdf n out of accepted range")
    if not (1 <= kdf["r"] <= 32) or not (1 <= kdf["p"] <= 8):
        raise VaultError("vault header: kdf r/p out of accepted range")
    if kdf["dklen"] != _KEY_LEN:
        raise VaultError("vault header: unsupported key length")
    # Header is untrusted: bound both peak memory and total CPU work before
    # asking OpenSSL to derive anything.
    if (128 * kdf["n"] * kdf["r"] + 256 * kdf["r"] * kdf["p"]
            >= _SCRYPT_MAXMEM or kdf["n"] * kdf["r"] * kdf["p"]
            > _SCRYPT_N * _SCRYPT_R * 8):
        raise VaultError("vault header: kdf resource limit exceeded")
    try:
        salt = base64.b64decode(kdf["salt"], validate=True)
    except Exception:
        raise VaultError("vault header: salt is not valid base64")
    if len(salt) < 16:
        raise VaultError("vault header: salt too short")
    return kdf


def _new_kdf() -> dict:
    return {
        "algo": "scrypt",
        "salt": base64.b64encode(secrets.token_bytes(SALT_BYTES)).decode("ascii"),
        "n": _SCRYPT_N, "r": _SCRYPT_R, "p": _SCRYPT_P, "dklen": _KEY_LEN,
    }


def _derive_key(passphrase: str, salt: bytes, n: int, r: int, p: int, dklen: int) -> bytes:
    try:
        return scrypt(passphrase.encode("utf-8"), salt=salt, n=n, r=r, p=p,
                      maxmem=_SCRYPT_MAXMEM, dklen=dklen)
    except (ValueError, MemoryError):
        raise VaultError("vault key derivation failed") from None


def _split_vault_file(raw: bytes):
    """Split vault.bin into (kdf dict, nonce, ciphertext)."""
    if not raw.startswith(_MAGIC):
        raise VaultError("vault file: bad magic (not a password vault or wrong format)")
    rest = raw[len(_MAGIC):]
    newline = rest.find(b"\n")
    if newline < 0 or newline > 4096:
        raise VaultError("vault file: header is corrupt")
    # ValueError covers JSONDecodeError and UnicodeDecodeError: a tampered
    # or corrupt header must surface as VaultError, never as a raw exception.
    try:
        kdf = json.loads(rest[:newline].decode("utf-8"))
    except ValueError:
        raise VaultError("vault file: header is not valid JSON")
    _validate_kdf(kdf)
    body = rest[newline + 1:]
    if len(body) <= NONCE_BYTES:
        raise VaultError("vault file: payload is truncated")
    return kdf, body[:NONCE_BYTES], body[NONCE_BYTES:]


def _serialize_vault(kdf: dict, key: bytes, blob: dict) -> bytes:
    nonce = secrets.token_bytes(NONCE_BYTES)  # unique per encryption, always
    ciphertext = AESGCM(key).encrypt(
        nonce, json.dumps(blob).encode("utf-8"), _AAD)
    return _MAGIC + json.dumps(kdf).encode("utf-8") + b"\n" + nonce + ciphertext


def _decrypt_blob(kdf: dict, key: bytes, nonce: bytes, ciphertext: bytes) -> dict:
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, _AAD)
    except InvalidTag:
        raise VaultAuthError("vault decryption failed (wrong passphrase or tampered file)")
    try:
        blob = json.loads(plaintext.decode("utf-8"))
    except ValueError:
        raise VaultError("vault payload is not valid JSON")
    return _migrate_blob(blob)


_LOGIN_FIELDS = {"kind", "description", "origins", "username", "password",
                 "notes", "created", "updated"}
_SECRET_FIELDS = {"kind", "description", "origins", "secret", "notes",
                  "created", "updated"}
_NOTE_FIELDS = {"kind", "description", "origins", "notes", "created", "updated"}
_OPTIONAL_ENTRY_FIELDS = {"policy", "star", "trashed", "tags"}
_LEGACY_V1_FIELDS = {"description", "origins", "username", "password",
                     "notes", "created", "updated"}
_BLOB_REQUIRED_FIELDS = {"format", "entries"}
_BLOB_OPTIONAL_FIELDS = {"sync_links", "lock_mode"}


def _validate_entry(eid: str, entry) -> None:
    if not _valid_id(eid):
        raise VaultError("vault payload: bad entry id")
    if not isinstance(entry, dict):
        raise VaultError("vault payload: entry must be an object")
    kind = entry.get("kind")
    keys = set(entry)
    if kind == "login":
        base_fields = _LOGIN_FIELDS
    elif kind == "secret":
        base_fields = _SECRET_FIELDS
    elif kind == "note":
        base_fields = _NOTE_FIELDS
    else:
        raise VaultError("vault payload: unknown entry kind")
    if not base_fields.issubset(keys) or not keys.issubset(base_fields | _OPTIONAL_ENTRY_FIELDS):
        raise VaultError("vault payload: unexpected entry fields")
    if "policy" in entry and (not isinstance(entry["policy"], str) or entry["policy"] not in POLICIES):
        raise VaultError("vault payload: bad entry policy")
    if "star" in entry and not isinstance(entry["star"], bool):
        raise VaultError("vault payload: bad entry star")
    if "trashed" in entry and not isinstance(entry["trashed"], bool):
        raise VaultError("vault payload: bad entry trashed")
    if "tags" in entry and not isinstance(entry["tags"], str):
        raise VaultError("vault payload: bad entry tags")
    if _clean_description(entry["description"]) != entry["description"]:
        raise VaultError("vault payload: non-canonical description")
    _validate_origins_list(entry["origins"],
                           allow_empty=(kind in ("secret", "note")))
    for field in ("created", "updated", "notes"):
        if not isinstance(entry[field], str):
            raise VaultError("vault payload: bad entry field type")
    if kind == "login":
        for field in ("username", "password"):
            if not isinstance(entry[field], str):
                raise VaultError("vault payload: bad entry field type")
    elif kind == "secret":
        if not isinstance(entry["secret"], str) or not entry["secret"]:
            raise VaultError("vault payload: empty secret value")


def _validate_legacy_v1_entry(eid: str, entry) -> bool:
    """True when the entry has the exact format-1 login shape."""
    if (not isinstance(entry, dict) or set(entry) != _LEGACY_V1_FIELDS
            or not _valid_id(eid)):
        return False
    if _clean_description(entry["description"]) != entry["description"]:
        return False
    try:
        _validate_origins_list(entry["origins"])
    except VaultError:
        return False
    return all(isinstance(entry[f], str)
               for f in ("username", "password", "notes", "created", "updated"))


def _validate_sync_links(links) -> None:
    if not isinstance(links, dict):
        raise VaultError("vault payload: sync_links must be an object")
    for eid, meta in links.items():
        if not isinstance(eid, str) or not isinstance(meta, dict):
            raise VaultError("vault payload: bad sync_links entry")


def _migrate_blob(blob):
    """Validate any supported blob version and return (v2 blob, changed).

    Format 1 entries were logins by definition: each gains kind="login".
    A malformed legacy entry raises VaultError — migration never invents
    data for an entry it cannot interpret.
    """
    if not isinstance(blob, dict):
        raise VaultError("vault payload: not an object")
    if blob.get("format") == VAULT_FORMAT:
        keys = set(blob)
        if not _BLOB_REQUIRED_FIELDS.issubset(keys) or not keys.issubset(_BLOB_REQUIRED_FIELDS | _BLOB_OPTIONAL_FIELDS):
            raise VaultError("vault payload: unexpected fields")
        if not isinstance(blob.get("entries"), dict):
            raise VaultError("vault payload: entries must be an object")
        if "sync_links" in blob:
            _validate_sync_links(blob["sync_links"])
        if "lock_mode" in blob and blob["lock_mode"] not in ("pin", "passphrase"):
            raise VaultError("vault payload: bad lock_mode")
        for eid, entry in blob["entries"].items():
            _validate_entry(eid, entry)
        return blob, False
    if blob.get("format") != 1:
        raise VaultError("vault payload: unsupported format")
    if set(blob) != {"format", "entries"}:
        raise VaultError("vault payload: unexpected fields")
    entries = blob.get("entries")
    if not isinstance(entries, dict):
        raise VaultError("vault payload: entries must be an object")
    migrated = {}
    for eid, entry in entries.items():
        if not _validate_legacy_v1_entry(eid, entry):
            raise VaultError(f"vault payload: un-migratable legacy entry {eid}")
        migrated[eid] = {"kind": "login", **entry}
    return {"format": VAULT_FORMAT, "entries": migrated}, True


def _validate_blob(blob) -> dict:
    """Validate a current-format (v2) blob in place."""
    if not isinstance(blob, dict):
        raise VaultError("vault payload: not an object")
    if blob.get("format") != VAULT_FORMAT:
        raise VaultError("vault payload: unsupported format")
    keys = set(blob)
    if not _BLOB_REQUIRED_FIELDS.issubset(keys) or not keys.issubset(_BLOB_REQUIRED_FIELDS | _BLOB_OPTIONAL_FIELDS):
        raise VaultError("vault payload: unexpected fields")
    entries = blob.get("entries")
    if not isinstance(entries, dict):
        raise VaultError("vault payload: entries must be an object")
    if "sync_links" in blob:
        _validate_sync_links(blob["sync_links"])
    if "lock_mode" in blob and blob["lock_mode"] not in ("pin", "passphrase"):
        raise VaultError("vault payload: bad lock_mode")
    for eid, entry in entries.items():
        _validate_entry(eid, entry)
    return blob


def _validate_cache(data) -> dict:
    if not isinstance(data, dict) or data.get("format") != VAULT_FORMAT:
        raise VaultError("metadata cache: unsupported format")
    if not {"format", "entries"}.issubset(set(data)) or not set(data).issubset({"format", "entries", "lock_mode"}):
        raise VaultError("metadata cache: unexpected fields")
    if "lock_mode" in data and data["lock_mode"] not in ("pin", "passphrase"):
        raise VaultError("metadata cache: bad lock_mode")
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise VaultError("metadata cache: entries must be a list")
    ids = set()
    _CACHE_BASE_FIELDS = {"id", "kind", "description", "origins", "created", "updated"}
    _CACHE_OPT_FIELDS = {"policy", "star", "trashed", "tags"}
    for entry in entries:
        if not isinstance(entry, dict):
            raise VaultError("metadata cache: entry must be an object")
        ekeys = set(entry)
        if not _CACHE_BASE_FIELDS.issubset(ekeys) or not ekeys.issubset(_CACHE_BASE_FIELDS | _CACHE_OPT_FIELDS):
            raise VaultError("metadata cache: unexpected entry fields")
        if "policy" in entry and (not isinstance(entry["policy"], str) or entry["policy"] not in POLICIES):
            raise VaultError("metadata cache: bad entry policy")
        if "star" in entry and not isinstance(entry["star"], bool):
            raise VaultError("metadata cache: bad entry star")
        if "trashed" in entry and not isinstance(entry["trashed"], bool):
            raise VaultError("metadata cache: bad entry trashed")
        if "tags" in entry and not isinstance(entry["tags"], str):
            raise VaultError("metadata cache: bad entry tags")
        if not _valid_id(entry["id"]):
            raise VaultError("metadata cache: bad entry id")
        if entry["id"] in ids:
            raise VaultError("metadata cache: duplicate entry id")
        ids.add(entry["id"])
        if entry["kind"] not in _KINDS:
            raise VaultError("metadata cache: unknown entry kind")
        if _clean_description(entry["description"]) != entry["description"]:
            raise VaultError("metadata cache: non-canonical description")
        _validate_origins_list(entry["origins"],
                               allow_empty=(entry["kind"] in ("secret", "note")))
        for field in ("created", "updated"):
            if not isinstance(entry[field], str) or not entry[field]:
                raise VaultError("metadata cache: bad timestamp")
    return data


def _public_view(eid: str, entry: dict) -> dict:
    view = {
        "id": eid,
        "kind": entry["kind"],
        "policy": entry.get("policy") if entry.get("policy") in POLICIES else DEFAULT_POLICY,
        "description": entry["description"],
        "origins": list(entry["origins"]),
        "created": entry["created"],
        "updated": entry["updated"],
    }
    if entry.get("star"):
        view["star"] = True
    if entry.get("trashed"):
        view["trashed"] = True
    if entry.get("tags"):
        view["tags"] = str(entry["tags"])
    return view


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        if written <= 0:
            raise OSError("short write")
        view = view[written:]


def _atomic_write(path: str, data: bytes, mode: int = 0o600) -> None:
    """Write bytes to path atomically: temp file + fsync + rename.

    Exclusive random temp creation avoids following a predictable symlink.
    Ordinary failures clean up; a process crash may leave an encrypted orphan.
    """
    directory = os.path.dirname(path) or "."
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".tmp.", dir=directory)
    try:
        try:
            os.fchmod(fd, mode)
            _write_all(fd, data)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, path)
        dir_fd = os.open(directory, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


class _FileLock:
    """Advisory whole-vault lock so two CLI processes cannot interleave
    read-modify-write cycles on the same files."""

    def __init__(self, path: str, exclusive: bool):
        self._path = path
        self._exclusive = exclusive
        self._fd = None

    def __enter__(self):
        self._fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self._fd, fcntl.LOCK_EX if self._exclusive else fcntl.LOCK_SH)
        return self

    def __exit__(self, *exc):
        try:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
        finally:
            os.close(self._fd)
            self._fd = None


def _serialized(method):
    @functools.wraps(method)
    def guarded(self, *args, **kwargs):
        with self._state_lock:
            return method(self, *args, **kwargs)
    return guarded


class PasswordVault:
    """Encrypted credential vault. One instance per process is enough.

    Metadata (id/description/origins) is public by design and readable while
    locked through the disposable cache. Secret operations require unlock()
    and auto-lock after AUTOLOCK_SECONDS of inactivity.
    """

    def __init__(self, directory: str = None):
        self._dir = directory or default_vault_dir()
        self._blob_path = os.path.join(self._dir, "vault.bin")
        self._meta_path = os.path.join(self._dir, "meta.json")
        self._lock_path = os.path.join(self._dir, ".lock")
        self._key = None   # derived AES key while unlocked
        self._kdf = None   # kdf header dict while unlocked
        self._last_access = 0.0
        self._state_lock = threading.RLock()
        self._timer = None
        self._autolock_override: int | None = None
        self._lock_mode: str | None = None
        self.cache_warning = False

    def _effective_autolock(self) -> int:
        if self._autolock_override is not None:
            return self._autolock_override
        return AUTOLOCK_SECONDS

    @property
    def autolock_seconds(self) -> int:
        return self._effective_autolock()

    @_serialized
    def set_autolock_seconds(self, seconds: int) -> None:
        """Configure idle auto-lock seconds (0 = lock only on close)."""
        secs = int(seconds)
        if secs < 0:
            raise VaultError("autolock seconds must be >= 0")
        self._autolock_override = secs
        if self._key is not None:
            self._touch()

    def lock_mode(self) -> str:
        """Return 'pin' if vault uses a 6-digit PIN, else 'passphrase'."""
        if self._lock_mode in ("pin", "passphrase"):
            return self._lock_mode
        try:
            with open(self._meta_path, "rb") as fh:
                data = json.loads(fh.read().decode("utf-8"))
            if isinstance(data, dict) and data.get("lock_mode") in ("pin", "passphrase"):
                return data["lock_mode"]
        except (OSError, ValueError):
            pass
        return "passphrase"

    # ── state ──────────────────────────────────────────────────────────

    def exists(self) -> bool:
        return os.path.isfile(self._blob_path)

    @_serialized
    def is_unlocked(self) -> bool:
        limit = self._effective_autolock()
        if self._key is not None and limit > 0 and time.monotonic() - self._last_access >= limit:
            self.lock()
        return self._key is not None

    @_serialized
    def remaining_unlock_seconds(self) -> float:
        """Seconds left until auto-lock without extending the idle timer."""
        if not self.is_unlocked():
            return 0.0
        limit = self._effective_autolock()
        if limit <= 0:
            return 0.0
        return max(0.0, limit - (time.monotonic() - self._last_access))

    def has_legacy_vault(self) -> bool:
        """True if this account-isolated vault does not exist yet, while a legacy root vault does."""
        if self.exists():
            return False
        legacy = os.path.abspath(legacy_vault_dir())
        if os.path.abspath(self._dir) == legacy:
            return False
        return os.path.isfile(os.path.join(legacy, "vault.bin"))

    @_serialized
    def migrate_legacy_vault(self, passphrase: str, *, legacy_dir: str | None = None) -> int:
        """Verify passphrase against legacy shared vault and migrate entries into this isolated vault."""
        if self.exists():
            raise VaultExists("a vault already exists")
        src_dir = legacy_dir or legacy_vault_dir()
        if os.path.abspath(src_dir) == os.path.abspath(self._dir):
            raise VaultError("source and destination vault directories are identical")
        legacy = PasswordVault(src_dir)
        if not legacy.exists():
            raise VaultNotInitialized("no legacy vault exists")
        if not legacy.unlock(passphrase):
            raise VaultAuthError("legacy vault decryption failed (wrong passphrase)")
        try:
            with _FileLock(legacy._lock_path, exclusive=False):
                kdf, nonce, ciphertext = _split_vault_file(legacy._read_raw())
                blob, _ = legacy._decrypt_current(kdf, nonce, ciphertext)
        finally:
            legacy.lock()
        os.makedirs(self._dir, mode=0o700, exist_ok=True)
        os.chmod(self._dir, 0o700)
        with _FileLock(self._lock_path, exclusive=True):
            if os.path.isfile(self._blob_path):
                raise VaultExists("a vault already exists")
            new_kdf = _new_kdf()
            salt = base64.b64decode(new_kdf["salt"], validate=True)
            new_key = _derive_key(passphrase, salt, new_kdf["n"], new_kdf["r"], new_kdf["p"], new_kdf["dklen"])
            _atomic_write(self._blob_path, _serialize_vault(new_kdf, new_key, blob))
            self._refresh_cache(blob)
        self._kdf = new_kdf
        self._key = new_key
        self._touch()
        return len(blob["entries"])

    @_serialized
    def lock(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        self._key = None
        self._kdf = None

    def _touch(self) -> None:
        self._last_access = time.monotonic()
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        limit = self._effective_autolock()
        if limit <= 0:
            return
        owner = weakref.ref(self)

        def expire():
            vault = owner()
            if vault is not None:
                with vault._state_lock:
                    if vault._timer is timer:
                        vault.lock()

        timer = threading.Timer(limit, expire)
        timer.daemon = True
        timer.name = "password-vault-autolock"
        self._timer = timer
        timer.start()

    def _require_unlocked(self) -> None:
        if not self.is_unlocked():
            raise VaultLocked("vault is locked")
        self._touch()

    # ── internal readers/writers ───────────────────────────────────────

    def _read_raw(self) -> bytes:
        try:
            with open(self._blob_path, "rb") as fh:
                return fh.read()
        except FileNotFoundError:
            raise VaultNotInitialized("no vault exists yet")

    def _decrypt_current(self, kdf, nonce, ciphertext):
        # An unlocked key must remain paired with the header it authenticated
        # at unlock. Otherwise a changed salt could be copied into a new write
        # while still encrypting with the old key, making the vault unreadable.
        if kdf != self._kdf:
            self.lock()
            raise VaultAuthError("vault changed; unlock again")
        try:
            return _decrypt_blob(kdf, self._key, nonce, ciphertext)
        except VaultAuthError:
            self.lock()
            raise

    def _rebuild_cache(self, blob: dict) -> None:
        cache = {
            "format": VAULT_FORMAT,
            "entries": [_public_view(eid, entry)
                        for eid, entry in blob["entries"].items()],
        }
        if blob.get("lock_mode") in ("pin", "passphrase"):
            cache["lock_mode"] = blob["lock_mode"]
        _atomic_write(self._meta_path, json.dumps(cache, indent=2).encode("utf-8"))

    def _refresh_cache(self, blob: dict) -> None:
        """A disposable cache failure must not turn a committed write into failure."""
        try:
            self._rebuild_cache(blob)
        except OSError:
            self.cache_warning = True
            # Do not leave an old list pretending to describe the new vault.
            try:
                os.unlink(self._meta_path)
            except OSError:
                pass
        else:
            self.cache_warning = False

    # ── lifecycle ──────────────────────────────────────────────────────

    @_serialized
    def create(self, passphrase: str) -> None:
        """Initialize a new vault. Leaves it unlocked with zero entries."""
        if not passphrase:
            raise VaultError("passphrase must not be empty")
        os.makedirs(self._dir, mode=0o700, exist_ok=True)
        os.chmod(self._dir, 0o700)
        with _FileLock(self._lock_path, exclusive=True):
            if os.path.isfile(self._blob_path):
                raise VaultExists("a vault already exists")
            kdf = _new_kdf()
            salt = base64.b64decode(kdf["salt"], validate=True)
            key = _derive_key(passphrase, salt, kdf["n"], kdf["r"], kdf["p"], kdf["dklen"])
            blob = {
                "format": VAULT_FORMAT,
                "entries": {},
                "lock_mode": "pin" if is_valid_pin(passphrase) else "passphrase",
            }
            _atomic_write(self._blob_path, _serialize_vault(kdf, key, blob))
            self._refresh_cache(blob)
        self._kdf = kdf
        self._key = key
        self._lock_mode = blob["lock_mode"]
        self._touch()

    @_serialized
    def unlock(self, passphrase: str) -> bool:
        """Verify the passphrase and unlock. False on wrong passphrase or
        tampered ciphertext (both fail closed); hard error on corrupt
        structure. Also refreshes the public metadata cache."""
        self.lock()
        if not os.path.isfile(self._blob_path):
            raise VaultNotInitialized("no vault exists yet")
        with _FileLock(self._lock_path, exclusive=True):
            kdf, nonce, ciphertext = _split_vault_file(self._read_raw())
            salt = base64.b64decode(kdf["salt"], validate=True)
            key = _derive_key(passphrase, salt, kdf["n"], kdf["r"], kdf["p"], kdf["dklen"])
            try:
                blob, migrated = _decrypt_blob(kdf, key, nonce, ciphertext)
            except VaultAuthError:
                return False
            if migrated:
                # Transparent v1→v2 migration: persist the upgraded blob
                # atomically under the same passphrase before rebuilding
                # the public cache. A crash leaves the old v1 file — the
                # next unlock simply migrates again.
                _atomic_write(self._blob_path,
                              _serialize_vault(kdf, key, blob))
            self._refresh_cache(blob)
        self._kdf = kdf
        self._key = key
        self._lock_mode = blob.get("lock_mode") or ("pin" if is_valid_pin(passphrase) else "passphrase")
        self._touch()
        return True

    @_serialized
    def change_passphrase(self, new_passphrase: str) -> None:
        """Re-encrypt under a new passphrase with a fresh salt.

        Single-file atomic replace: a crash leaves the vault usable under
        either the old or the new passphrase, never under neither.
        """
        if not new_passphrase:
            raise VaultError("passphrase must not be empty")
        self._require_unlocked()
        with _FileLock(self._lock_path, exclusive=True):
            kdf, nonce, ciphertext = _split_vault_file(self._read_raw())
            blob, _ = self._decrypt_current(kdf, nonce, ciphertext)
            new_kdf = _new_kdf()
            new_salt = base64.b64decode(new_kdf["salt"], validate=True)
            new_key = _derive_key(new_passphrase, new_salt,
                                  new_kdf["n"], new_kdf["r"], new_kdf["p"], new_kdf["dklen"])
            blob["lock_mode"] = "pin" if is_valid_pin(new_passphrase) else "passphrase"
            _atomic_write(self._blob_path, _serialize_vault(new_kdf, new_key, blob))
            # Commit key state immediately with the authoritative vault. A
            # disposable cache write failure must not leave us using the old key.
            self._kdf = new_kdf
            self._key = new_key
            self._lock_mode = blob["lock_mode"]
            self._touch()
            self._refresh_cache(blob)
        self._kdf = new_kdf
        self._key = new_key
        self._touch()

    # ── mutations (unlock required) ────────────────────────────────────

    @_serialized
    def _mutate(self, apply) -> None:
        """Run apply(blob) under the exclusive lock, then persist atomically.

        The blob is re-read from disk inside the lock, so a concurrent
        process's committed writes are never lost. If the vault was
        re-encrypted under a different passphrase in the meantime, our key
        fails authentication and the operation fails closed.
        """
        self._require_unlocked()
        with _FileLock(self._lock_path, exclusive=True):
            kdf, nonce, ciphertext = _split_vault_file(self._read_raw())
            blob, _ = self._decrypt_current(kdf, nonce, ciphertext)
            apply(blob)
            _atomic_write(self._blob_path, _serialize_vault(kdf, self._key, blob))
            self._refresh_cache(blob)

    def add_entry(self, description, origins=None, username=None, password=None,
                  notes="", *, kind="login", secret=None,
                  policy=DEFAULT_POLICY, star: bool = False,
                  tags: str = "") -> str:
        """Add an entry. kind="login" keeps the classic shape (username +
        password + required origins); kind="secret" stores one arbitrary
        hidden value (API key, token, private key…) with optional origins;
        kind="note" stores an encrypted secure note with optional origins.
        The positional signature stays compatible with phase-1 callers.
        """
        description = _clean_description(description)
        notes = str(notes)
        tags_str = str(tags or "")
        clean_policy = normalize_policy(policy)
        if kind == "login":
            if username is None or password is None:
                raise VaultError("login entries need both username and password")
            canon = _clean_origins(origins)
            username = str(username)
            password = str(password)
            secret_value = None
        elif kind == "secret":
            if secret is None or not str(secret):
                raise VaultError("secret entries need a non-empty secret value")
            canon = _clean_origins(origins) if origins else []
            secret_value = str(secret)
            username = password = None
        elif kind == "note":
            canon = _clean_origins(origins) if origins else []
            username = password = secret_value = None
        else:
            raise VaultError(f"unknown entry kind: {kind!r}")
        now = utc_now()
        result = {}

        def apply(blob):
            entries = blob["entries"]
            eid = "cred_" + secrets.token_hex(6)
            while eid in entries:
                eid = "cred_" + secrets.token_hex(6)
            entry = {
                "kind": kind,
                "policy": clean_policy,
                "description": description, "origins": canon,
                "notes": notes, "created": now, "updated": now,
            }
            if star:
                entry["star"] = True
            if tags_str:
                entry["tags"] = tags_str
            if kind == "login":
                entry["username"] = username
                entry["password"] = password
            elif kind == "secret":
                entry["secret"] = secret_value
            entries[eid] = entry
            result["id"] = eid

        self._mutate(apply)
        return result["id"]

    def update_entry(self, entry_id, *, description=KEEP, origins=KEEP,
                     username=KEEP, password=KEEP, notes=KEEP,
                     secret=KEEP, policy=KEEP, star=KEEP,
                     trashed=KEEP, tags=KEEP) -> bool:
        """Update fields of one entry. Kind is immutable: the login, secret,
        and note field sets differ, so changing shape means delete + re-add.
        """
        found = {}

        def apply(blob):
            entry = blob["entries"].get(entry_id)
            if entry is None:
                return
            kind = entry["kind"]
            # Validate everything before touching the entry: an exception
            # here aborts _mutate before any write, so a rejected update
            # can never leave a half-changed vault.
            new = {}
            if description is not KEEP:
                new["description"] = _clean_description(description)
            if policy is not KEEP:
                new["policy"] = normalize_policy(policy)
            if origins is not KEEP:
                if origins:
                    new["origins"] = _clean_origins(origins)
                elif kind in ("secret", "note"):
                    new["origins"] = []
                else:
                    raise VaultError("login entries need at least one origin")
            if username is not KEEP:
                if kind != "login":
                    raise VaultError("only login entries have a username")
                new["username"] = str(username)
            if password is not KEEP:
                if kind != "login":
                    raise VaultError("only login entries have a password")
                new["password"] = str(password)
            if secret is not KEEP:
                if kind != "secret":
                    raise VaultError("only secret entries have a secret value")
                if not str(secret):
                    raise VaultError("secret value must not be empty")
                new["secret"] = str(secret)
            if notes is not KEEP:
                new["notes"] = str(notes)
            if star is not KEEP:
                new["star"] = bool(star)
            if trashed is not KEEP:
                new["trashed"] = bool(trashed)
            if tags is not KEEP:
                new["tags"] = str(tags or "")
            entry.update(new)
            if not entry.get("star"):
                entry.pop("star", None)
            if not entry.get("trashed"):
                entry.pop("trashed", None)
            if not entry.get("tags"):
                entry.pop("tags", None)
            entry["updated"] = utc_now()
            found["ok"] = True

        self._mutate(apply)
        return bool(found)

    def trash_entry(self, entry_id: str) -> bool:
        return self.update_entry(entry_id, trashed=True)

    def restore_entry(self, entry_id: str) -> bool:
        return self.update_entry(entry_id, trashed=False)

    def toggle_star(self, entry_id: str) -> bool:
        found = {}

        def apply(blob):
            entry = blob["entries"].get(entry_id)
            if entry is None:
                return
            if entry.get("star"):
                entry.pop("star", None)
                found["star"] = False
            else:
                entry["star"] = True
                found["star"] = True
            entry["updated"] = utc_now()

        self._mutate(apply)
        return bool(found.get("star", False))

    def delete_entry(self, entry_id) -> bool:
        found = {}

        def apply(blob):
            if blob["entries"].pop(entry_id, None) is not None:
                found["ok"] = True

        self._mutate(apply)
        return bool(found)

    # ── reads ───────────────────────────────────────────────────────────

    @_serialized
    def list_entries(self, *, include_trashed: bool = False) -> list:
        """Public metadata only: id, description, origins, timestamps.

        Works while locked (reads the disposable cache). Never contains
        usernames, passwords, or notes. Trashed entries are hidden by default.
        """
        if not os.path.isfile(self._blob_path):
            raise VaultNotInitialized("no vault exists yet")
        with _FileLock(self._lock_path, exclusive=False):
            if not os.path.isfile(self._blob_path):
                raise VaultNotInitialized("no vault exists yet")
            if self.is_unlocked():
                kdf, nonce, ciphertext = _split_vault_file(self._read_raw())
                blob, _ = self._decrypt_current(kdf, nonce, ciphertext)
                # Read the source of truth without extending the unlock timer:
                # automatic UI refreshes are not user activity.
                views = [_public_view(eid, entry)
                         for eid, entry in blob["entries"].items()]
                return views if include_trashed else [
                    v for v in views if not v.get("trashed")]
            if self.cache_warning:
                raise VaultError("metadata cache unavailable; unlock to read entries")
            try:
                with open(self._meta_path, "rb") as fh:
                    raw = fh.read()
            except FileNotFoundError:
                raise VaultError("metadata cache is missing; unlock the vault to rebuild it")
        try:
            cache = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise VaultError("metadata cache is not valid JSON")
        out = []
        for entry in _validate_cache(cache)["entries"]:
            if not include_trashed and entry.get("trashed"):
                continue
            item = dict(entry)
            item.setdefault("policy", DEFAULT_POLICY)
            out.append(item)
        return out

    def match_origin(self, url_or_origin: str) -> list[dict]:
        """Return public entries whose approved origins exactly match url_or_origin."""
        origin = coerce_origin(url_or_origin)
        if not origin:
            return []
        return [e for e in self.list_entries() if origin in e.get("origins", ())]

    @_serialized
    def export_backup(self, dest_path: str) -> str:
        """Write an authenticated, ciphertext-only copy of vault.bin (0600)."""
        if not os.path.isfile(self._blob_path):
            raise VaultNotInitialized("no vault exists yet")
        dest = os.path.abspath(os.path.expanduser(str(dest_path)))
        parent = os.path.dirname(dest) or "."
        os.makedirs(parent, mode=0o700, exist_ok=True)
        with _FileLock(self._lock_path, exclusive=False):
            raw = self._read_raw()
        # Validate header structure before exporting.
        _split_vault_file(raw)
        _atomic_write(dest, raw, mode=0o600)
        return dest

    @_serialized
    def import_backup(self, src_path: str, backup_passphrase: str, *,
                      overwrite_existing: bool = False) -> dict:
        """Decrypt an encrypted vault backup and merge its entries into this unlocked vault."""
        self._require_unlocked()
        src = os.path.abspath(os.path.expanduser(str(src_path)))
        try:
            with open(src, "rb") as fh:
                raw = fh.read()
        except OSError as exc:
            raise VaultError(f"could not read backup file: {exc}") from None
        kdf, nonce, ciphertext = _split_vault_file(raw)
        salt = base64.b64decode(kdf["salt"], validate=True)
        key = _derive_key(backup_passphrase, salt, kdf["n"], kdf["r"], kdf["p"], kdf["dklen"])
        src_blob, _ = _decrypt_blob(kdf, key, nonce, ciphertext)

        stats = {"imported": 0, "updated": 0, "skipped": 0}

        def apply(blob):
            entries = blob["entries"]
            sig_to_id = {
                (e["kind"], e["description"], tuple(e["origins"])): eid
                for eid, e in entries.items()
            }
            for src_entry in src_blob["entries"].values():
                sig = (src_entry["kind"], src_entry["description"], tuple(src_entry["origins"]))
                existing_id = sig_to_id.get(sig)
                if existing_id is not None:
                    if overwrite_existing:
                        entries[existing_id] = dict(src_entry)
                        entries[existing_id]["updated"] = utc_now()
                        stats["updated"] += 1
                    else:
                        stats["skipped"] += 1
                    continue
                eid = "cred_" + secrets.token_hex(6)
                while eid in entries:
                    eid = "cred_" + secrets.token_hex(6)
                entries[eid] = dict(src_entry)
                sig_to_id[sig] = eid
                stats["imported"] += 1

        self._mutate(apply)
        return stats

    @_serialized
    def import_csv(self, csv_text: str, *, default_policy: str = DEFAULT_POLICY) -> dict:
        """Import login entries from Chrome / Firefox / 1Password / Bitwarden CSV text."""
        self._require_unlocked()
        clean_policy = normalize_policy(default_policy)
        reader = csv.DictReader(io.StringIO(csv_text or ""))
        if not reader.fieldnames:
            raise VaultError("CSV has no header row")
        parsed_rows: list[dict] = []
        skipped = 0
        for row in reader:
            norm = {
                (k or "").strip().lower(): (v.strip() if isinstance(v, str) else "")
                for k, v in row.items()
                if k is not None
            }
            url_raw = (
                norm.get("url") or norm.get("origin") or norm.get("login_uri")
                or norm.get("website") or norm.get("hostname") or ""
            )
            password = norm.get("password") or norm.get("login_password") or ""
            username = norm.get("username") or norm.get("login_username") or norm.get("email") or ""
            title = (
                norm.get("name") or norm.get("title") or norm.get("description")
                or norm.get("service") or ""
            )
            notes = norm.get("note") or norm.get("notes") or norm.get("extra") or ""
            origin = coerce_origin(url_raw)
            if not origin or not password:
                skipped += 1
                continue
            desc_raw = title or urllib.parse.urlsplit(origin).hostname or origin
            desc_raw = re.sub(r"[\r\n\t]+", " ", desc_raw).strip()[:_DESCRIPTION_MAX]
            try:
                desc = _clean_description(desc_raw)
            except VaultError:
                skipped += 1
                continue
            parsed_rows.append({
                "description": desc,
                "origins": [origin],
                "username": username,
                "password": password,
                "notes": notes,
            })

        stats = {"imported": 0, "skipped": skipped}
        if not parsed_rows:
            return stats

        now = utc_now()

        def apply(blob):
            entries = blob["entries"]
            existing_sigs = {
                (e["kind"], e["description"], tuple(e["origins"]), e.get("username", ""))
                for e in entries.values()
            }
            for item in parsed_rows:
                sig = ("login", item["description"], tuple(item["origins"]), item["username"])
                if sig in existing_sigs:
                    stats["skipped"] += 1
                    continue
                eid = "cred_" + secrets.token_hex(6)
                while eid in entries:
                    eid = "cred_" + secrets.token_hex(6)
                entries[eid] = {
                    "kind": "login",
                    "policy": clean_policy,
                    "description": item["description"],
                    "origins": item["origins"],
                    "username": item["username"],
                    "password": item["password"],
                    "notes": item["notes"],
                    "created": now,
                    "updated": now,
                }
                existing_sigs.add(sig)
                stats["imported"] += 1

        self._mutate(apply)
        return stats

    @_serialized
    def get_secret(self, entry_id) -> dict:
        """Return username/password/notes for one entry.

        For a future trusted broker process only. Never wire this to a
        model-facing tool and never print the result.
        """
        self._require_unlocked()
        with _FileLock(self._lock_path, exclusive=False):
            kdf, nonce, ciphertext = _split_vault_file(self._read_raw())
            blob, _ = self._decrypt_current(kdf, nonce, ciphertext)
        entry = blob["entries"].get(entry_id)
        if entry is None:
            raise VaultError("no such entry")
        if entry["kind"] == "login":
            return {"kind": "login", "username": entry["username"],
                    "password": entry["password"], "notes": entry["notes"]}
        if entry["kind"] == "note":
            return {"kind": "note", "notes": entry["notes"]}
        return {"kind": "secret", "secret": entry["secret"],
                "notes": entry["notes"]}

    # ── cloud sync snapshot & cross-product backup ──────────────────────

    @_serialized
    def get_sync_snapshot(self) -> dict:
        """Return decrypted local entries + sync_links for 3-way cloud sync."""
        self._require_unlocked()
        with _FileLock(self._lock_path, exclusive=False):
            kdf, nonce, ciphertext = _split_vault_file(self._read_raw())
            blob, _ = self._decrypt_current(kdf, nonce, ciphertext)
        entries = []
        for eid, entry in blob["entries"].items():
            if entry.get("trashed"):
                continue
            entries.append({"id": eid, **dict(entry)})
        links = {k: dict(v) for k, v in (blob.get("sync_links") or {}).items()}
        return {"entries": entries, "links": links}

    @_serialized
    def apply_sync_result(self, entries: list[dict], links: dict) -> None:
        """Atomically persist merged entries and sync_links from cloud sync."""
        def apply(blob):
            existing_trashed = {
                eid: dict(e) for eid, e in blob["entries"].items()
                if e.get("trashed")
            }
            new_entries: dict[str, dict] = {}
            now = utc_now()
            for item in entries:
                eid = item.get("id") or ("cred_" + secrets.token_hex(6))
                if not _valid_id(eid):
                    eid = "cred_" + secrets.token_hex(6)
                while eid in new_entries:
                    eid = "cred_" + secrets.token_hex(6)
                kind = item["kind"]
                rec = {
                    "kind": kind,
                    "policy": normalize_policy(item.get("policy")),
                    "description": _clean_description(item["description"]),
                    "origins": _clean_origins(item["origins"]) if item.get("origins") else [],
                    "notes": str(item.get("notes") or ""),
                    "created": str(item.get("created") or now),
                    "updated": str(item.get("updated") or now),
                }
                if item.get("star"):
                    rec["star"] = True
                if item.get("tags"):
                    rec["tags"] = str(item["tags"])
                if kind == "login":
                    rec["username"] = str(item.get("username") or "")
                    rec["password"] = str(item.get("password") or "")
                elif kind == "secret":
                    rec["secret"] = str(item.get("secret") or "")
                _validate_entry(eid, rec)
                new_entries[eid] = rec
            for eid, rec in existing_trashed.items():
                if eid not in new_entries:
                    new_entries[eid] = rec
            _validate_sync_links(links)
            blob["entries"] = new_entries
            if links:
                blob["sync_links"] = {k: dict(v) for k, v in links.items()}
            else:
                blob.pop("sync_links", None)

        self._mutate(apply)
