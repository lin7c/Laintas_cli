"""vault_cloud_sync: zero-knowledge Python client & 3-way sync for laintas-vault.

Byte-for-byte wire-compatible with ``laintas-vault/src/sdk.js`` and
``laintas-vault/src/sync.js``:

- 6-digit numeric PIN -> PBKDF2-HMAC-SHA256 (1,000,000 iterations) -> AES-256-GCM
  wrapping a random 32-byte root key.
- Per-item AES-256-GCM with AAD ``["laintas-vault",1,<owner>,<id>]`` (compact JSON).
- Talks to ``/api/vault`` on the official Laintas backend using the CLI's
  authenticated ``X-Session-Token`` + ``X-Vault-Client: laintas-cli`` +
  ``X-Vault-Owner: <userId>`` with ``allow_redirects=False``.
- Never exposes plaintext secrets, PINs, or root keys to the backend, logs,
  or model tools.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
import uuid
from typing import Any, Callable, Optional

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

import password_vault as pv

PIN_LENGTH = 6
PIN_ITERATIONS = 1_000_000
_BACKUP_AAD = b"laintas-vault-backup:1"
_SYNC_KINDS = ("login", "key", "note")
_ALL_REMOTE_KINDS = ("login", "key", "note", "file", "folder")
_HTTP_TIMEOUT = 30


class CloudVaultError(RuntimeError):
    """Structured error matching laintas-vault/src/sdk.js error codes."""

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(message or code)


# ── Low-level crypto (wire-identical to laintas-vault/src/sdk.js) ──────

def _b64e(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _b64d(text: str) -> bytes:
    if not isinstance(text, str):
        raise CloudVaultError("format", "expected base64 string")
    try:
        return base64.b64decode(text, validate=True)
    except Exception:
        raise CloudVaultError("format", "invalid base64 payload") from None


def _derive_pin_key(pin: str, salt: bytes, iterations: int = PIN_ITERATIONS) -> bytes:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(pin.encode("utf-8"))


def _item_aad(owner: str, item_id: str) -> bytes:
    return json.dumps(
        ["laintas-vault", 1, owner, item_id],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")


def _encrypt_envelope(key: bytes, owner: str, item_id: str, plaintext: bytes) -> dict:
    iv = secrets.token_bytes(12)
    cipher = AESGCM(key).encrypt(iv, plaintext, _item_aad(owner, item_id))
    return {"v": 1, "iv": _b64e(iv), "box": _b64e(cipher)}


def _decrypt_envelope(key: bytes, owner: str, item_id: str, envelope: dict) -> bytes:
    if not isinstance(envelope, dict) or envelope.get("v") != 1:
        raise CloudVaultError("format", "unsupported envelope format")
    iv = _b64d(envelope.get("iv", ""))
    box = _b64d(envelope.get("box", ""))
    if len(iv) != 12 or len(box) < 16:
        raise CloudVaultError("format", "malformed envelope")
    try:
        return AESGCM(key).decrypt(iv, box, _item_aad(owner, item_id))
    except InvalidTag:
        raise CloudVaultError("password", "decryption failed") from None


def wrap_root_key(owner: str, pin: str, raw_key: bytes) -> dict:
    if not pv.is_valid_pin(pin):
        raise CloudVaultError("pin", "PIN must be 6 digits")
    salt = secrets.token_bytes(32)
    derived = _derive_pin_key(pin, salt, PIN_ITERATIONS)
    env = _encrypt_envelope(derived, owner, "root", raw_key)
    return {
        "v": env["v"],
        "iv": env["iv"],
        "box": env["box"],
        "salt": _b64e(salt),
        "iter": PIN_ITERATIONS,
    }


def unwrap_root_key(owner: str, pin: str, root_env: dict) -> bytes:
    if not isinstance(root_env, dict):
        raise CloudVaultError("format", "missing root envelope")
    raw_iter = root_env.get("iter")
    iterations = (
        raw_iter
        if isinstance(raw_iter, int) and not isinstance(raw_iter, bool)
        and 600_000 <= raw_iter <= 2_000_000
        else 600_000
    )
    salt = _b64d(root_env.get("salt", ""))
    if len(salt) != 32:
        raise CloudVaultError("format", "invalid root salt")
    derived = _derive_pin_key(pin, salt, iterations)
    return _decrypt_envelope(derived, owner, "root", root_env)


# ── Cross-product encrypted JSON backup (compatible with vault.laintas.com) ──

def export_laintas_backup(entries: list[dict], pin: str) -> str:
    """Export local entries as a Laintas Vault JSON backup locked by a 6-digit PIN."""
    if not pv.is_valid_pin(pin):
        raise CloudVaultError("pin", "Backup PIN must be 6 digits.")
    clean = []
    for entry in entries:
        if entry.get("trashed"):
            continue
        remote = local_to_remote(entry)
        if remote is not None:
            remote.pop("version", None)
            clean.append(remote)
    salt = secrets.token_bytes(32)
    iv = secrets.token_bytes(12)
    key = _derive_pin_key(pin, salt, PIN_ITERATIONS)
    plain = json.dumps(
        {"format": 1, "exportedAt": int(time.time() * 1000), "items": clean},
        ensure_ascii=False,
    ).encode("utf-8")
    cipher = AESGCM(key).encrypt(iv, plain, _BACKUP_AAD)
    return json.dumps(
        {
            "format": 1,
            "product": "laintas-vault",
            "iterations": PIN_ITERATIONS,
            "salt": _b64e(salt),
            "iv": _b64e(iv),
            "ciphertext": _b64e(cipher),
        },
        indent=2,
        ensure_ascii=False,
    )


def import_laintas_backup(text: str, pin: str) -> list[dict]:
    """Decrypt a Laintas Vault JSON backup and return normalized local entry dicts."""
    try:
        env = json.loads(text)
    except ValueError:
        raise CloudVaultError("format", "Backup file is not valid JSON.") from None
    if (
        not isinstance(env, dict)
        or env.get("format") != 1
        or env.get("product") != "laintas-vault"
        or not isinstance(env.get("iterations"), int)
        or not (100_000 <= env["iterations"] <= 5_000_000)
    ):
        raise CloudVaultError("format", "Not a Laintas Vault encrypted backup.")
    salt = _b64d(env.get("salt", ""))
    iv = _b64d(env.get("iv", ""))
    cipher = _b64d(env.get("ciphertext", ""))
    if len(salt) != 32 or len(iv) != 12 or len(cipher) < 16:
        raise CloudVaultError("format", "Corrupt backup envelope.")
    key = _derive_pin_key(pin, salt, env["iterations"])
    try:
        plain = AESGCM(key).decrypt(iv, cipher, _BACKUP_AAD)
    except InvalidTag:
        raise CloudVaultError("password", "Wrong backup PIN or tampered file.") from None
    try:
        payload = json.loads(plain.decode("utf-8"))
    except ValueError:
        raise CloudVaultError("format", "Corrupt backup payload.") from None
    if not isinstance(payload, dict) or payload.get("format") != 1 or not isinstance(payload.get("items"), list):
        raise CloudVaultError("format", "Unsupported backup structure.")
    out = []
    for row in payload["items"]:
        local = remote_to_local(row)
        if local is not None:
            out.append(local)
    return out


# ── Local <-> Remote credential mapping ────────────────────────────────

def remote_to_local(row: dict) -> Optional[dict]:
    """Convert a laintas-vault item dict to a CLI password_vault entry dict."""
    if not isinstance(row, dict):
        return None
    rkind = row.get("kind")
    if rkind not in _SYNC_KINDS:
        return None
    raw_title = str(row.get("title") or "").strip()
    if not raw_title:
        return None
    try:
        desc = pv._clean_description(raw_title[:pv._DESCRIPTION_MAX])
    except pv.VaultError:
        return None
    raw_origins = list(row.get("origins") or [])
    if not raw_origins and row.get("url"):
        raw_origins = [str(row["url"])]
    origins = []
    for item in raw_origins:
        coerced = pv.coerce_origin(str(item))
        if coerced and coerced not in origins:
            origins.append(coerced)
    pol = row.get("policy") if row.get("policy") in pv.POLICIES else pv.DEFAULT_POLICY
    notes = str(row.get("notes") or "")
    star = bool(row.get("star"))
    tags = str(row.get("tags") or "")

    if rkind == "login":
        if not origins:
            return None
        return {
            "kind": "login",
            "description": desc,
            "origins": origins,
            "username": str(row.get("username") or ""),
            "password": str(row.get("secret") or ""),
            "notes": notes,
            "policy": pol,
            "star": star,
            "tags": tags,
        }
    if rkind == "key":
        secret_val = str(row.get("secret") or "")
        if not secret_val:
            return None
        return {
            "kind": "secret",
            "description": desc,
            "origins": origins,
            "secret": secret_val,
            "notes": notes,
            "policy": pol,
            "star": star,
            "tags": tags,
        }
    return {
        "kind": "note",
        "description": desc,
        "origins": origins,
        "notes": notes,
        "policy": pol,
        "star": star,
        "tags": tags,
    }


def local_to_remote(entry: dict, existing_row: Optional[dict] = None) -> Optional[dict]:
    """Convert a CLI password_vault entry dict to a laintas-vault item draft."""
    if not isinstance(entry, dict):
        return None
    lkind = entry.get("kind")
    origins = list(entry.get("origins") or [])
    base: dict[str, Any] = {}
    if existing_row:
        base["id"] = existing_row["id"]
        base["version"] = existing_row["version"]
        if existing_row.get("sourceId"):
            base["sourceId"] = existing_row["sourceId"]
    base.update({
        "title": str(entry.get("description") or "").strip()[:160],
        "notes": str(entry.get("notes") or ""),
        "tags": str(entry.get("tags") or ""),
        "star": bool(entry.get("star")),
        "trashed": False,
    })
    if lkind == "login":
        base.update({
            "kind": "login",
            "username": str(entry.get("username") or ""),
            "secret": str(entry.get("password") or ""),
            "url": origins[0] if origins else "",
            "origins": origins,
            "policy": entry.get("policy") or pv.DEFAULT_POLICY,
        })
        return base
    if lkind == "secret":
        base.update({
            "kind": "key",
            "secret": str(entry.get("secret") or ""),
            "url": origins[0] if origins else "",
            "origins": origins,
            "policy": entry.get("policy") or pv.DEFAULT_POLICY,
        })
        return base
    if lkind == "note":
        base["kind"] = "note"
        return base
    return None


# ── HTTP transport to /api/vault ───────────────────────────────────────

def make_cli_transport(
    owner: str,
    session_token: str,
    base_url: str = "https://laintas.com/api/vault",
    *,
    requester: Optional[Callable] = None,
) -> Callable:
    """Create a request callable speaking the laintas-vault HTTP protocol."""
    import requests as _requests

    base = base_url.rstrip("/")

    def request(
        item_id: str = "",
        method: str = "GET",
        payload: Any = None,
        version: Optional[str] = None,
        root_version: Optional[str] = None,
    ) -> dict:
        headers = {
            "X-Vault-Client": "laintas-cli",
            "X-Session-Token": session_token,
            "X-Vault-Owner": owner,
        }
        if method != "GET":
            if root_version:
                headers["X-Vault-Root"] = root_version
            headers["Content-Type"] = "application/json"
            if item_id != "batch":
                if version:
                    headers["If-Match"] = version
                else:
                    headers["If-None-Match"] = "*"

        if not item_id:
            url = base
        elif item_id.startswith("?"):
            url = base + item_id
        else:
            url = base + "/" + item_id

        call = requester or _requests.request
        try:
            resp = call(
                method,
                url,
                headers=headers,
                json=payload if payload is not None else None,
                timeout=_HTTP_TIMEOUT,
                allow_redirects=False,
            )
        except Exception as exc:
            raise CloudVaultError("network", f"Could not reach cloud vault: {exc}") from None

        if not (200 <= resp.status_code < 300):
            err_code = None
            try:
                body = resp.json()
                err_code = body.get("error") if isinstance(body, dict) else None
            except Exception:
                pass
            if resp.status_code == 429 or err_code == "rate_limited":
                raise CloudVaultError("rate_limit", "Too many vault requests; try again later.")
            mapped = {
                401: "session",
                403: "session",
                404: "conflict",
                409: "conflict",
                413: "quota",
            }.get(resp.status_code, "network")
            raise CloudVaultError(mapped, f"Cloud vault error ({resp.status_code})")

        try:
            return resp.json()
        except ValueError:
            raise CloudVaultError("network", "Cloud vault returned invalid JSON") from None

    return request


# ── Cloud session & 3-way conflict-checked sync (mirrors src/sync.js) ──

class CloudVaultSession:
    """Unlocked zero-knowledge session against the cloud /api/vault API."""

    def __init__(self, owner: str, key: bytes, version: str, request: Callable):
        self.owner = owner
        self._key: Optional[bytes] = key
        self.version = version
        self._request = request

    def lock(self) -> None:
        self._key = None

    def _require_key(self) -> bytes:
        if self._key is None:
            raise CloudVaultError("locked", "Cloud vault session is locked")
        return self._key

    def _decode(self, item_id: str, env: dict) -> dict:
        key = self._require_key()
        raw = _decrypt_envelope(key, self.owner, item_id, env)
        try:
            item = json.loads(raw.decode("utf-8"))
        except ValueError:
            raise CloudVaultError("format", "Malformed decrypted item") from None
        if not isinstance(item, dict) or item.get("kind") not in _ALL_REMOTE_KINDS or not item.get("title"):
            raise CloudVaultError("format", "Unsupported cloud item shape")
        return {**item, "id": item_id, "version": env["version"]}

    def list_items(self, prefetched_items: list, prefetched_headers: Optional[dict] = None) -> list[dict]:
        key = self._require_key()
        _ = key
        root_row = next((r for r in prefetched_items if r.get("id") == "root"), None)
        if not root_row or root_row.get("version") != self.version:
            raise CloudVaultError("session", "Cloud vault root changed")
        headers = dict(prefetched_headers or {})
        to_fetch = [
            row["id"] for row in prefetched_items
            if row.get("id") != "root" and row.get("id") not in headers
        ]
        for start in range(0, len(to_fetch), 100):
            chunk = to_fetch[start:start + 100]
            resp = self._request("batch", "POST", {"ids": chunk})
            batch_items = resp.get("items") if isinstance(resp, dict) else None
            if not isinstance(batch_items, dict):
                raise CloudVaultError("network", "Batch header fetch failed")
            headers.update(batch_items)

        out = []
        for row in prefetched_items:
            rid = row.get("id")
            if rid == "root":
                continue
            env = headers.get(rid)
            if not env:
                raise CloudVaultError("conflict", f"Missing envelope for {rid}")
            out.append(self._decode(rid, env))
        return out

    def save_item(self, draft: dict) -> dict:
        key = self._require_key()
        item_id = str(draft.get("id") or uuid.uuid4())
        expected = draft.get("version")
        data = {k: v for k, v in draft.items() if k not in ("id", "version")}
        data["title"] = str(data.get("title") or "").strip()
        data["time"] = int(time.time() * 1000)
        data["trashed"] = bool(data.get("trashed"))
        if data.get("kind") not in _ALL_REMOTE_KINDS or not data["title"] or item_id == "root":
            raise CloudVaultError("format", "Invalid cloud item draft")
        encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        if len(encoded) > 48_000:
            raise CloudVaultError("size", "Vault item exceeds 48 KB limit")
        env = _encrypt_envelope(key, self.owner, item_id, encoded)
        res = self._request(item_id, "PUT", env, expected, self.version)
        return {**data, "id": item_id, "version": res["version"]}


def open_cloud_vault(
    owner: str,
    pin: str,
    *,
    request: Callable,
    create: bool = False,
    initial_root: Optional[dict] = None,
) -> CloudVaultSession:
    if not owner:
        raise CloudVaultError("session", "Not signed in")
    if create:
        raw_key = secrets.token_bytes(32)
        wrapped = wrap_root_key(owner, pin, raw_key)
        saved = request("root", "PUT", wrapped)
        return CloudVaultSession(owner, raw_key, saved["version"], request)
    root = initial_root or request("root")
    raw_key = unwrap_root_key(owner, pin, root)
    return CloudVaultSession(owner, raw_key, root["version"], request)


def _entry_fields(entry: dict) -> list:
    return [
        entry.get("kind", ""),
        entry.get("description", ""),
        sorted(entry.get("origins") or []),
        entry.get("username", ""),
        entry.get("password", ""),
        entry.get("secret", ""),
    ]


def _entry_identity(entry: dict) -> str:
    return json.dumps(_entry_fields(entry), ensure_ascii=False, separators=(",", ":"))


def _entry_digest(entry: dict) -> str:
    payload = _entry_fields(entry) + [
        entry.get("policy", pv.DEFAULT_POLICY),
        entry.get("notes", ""),
        bool(entry.get("star")),
        entry.get("tags", ""),
    ]
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _b64e(hashlib.sha256(raw).digest())


def sync_with_cloud(
    vault: pv.PasswordVault,
    *,
    owner: str,
    session_token: str,
    pin: str,
    confirm_pin: Optional[str] = None,
    base_url: str = "https://laintas.com/api/vault",
    requester: Optional[Callable] = None,
) -> dict:
    """Run 3-way conflict-checked sync between local PasswordVault and cloud laintas-vault."""
    if not owner or not session_token:
        raise CloudVaultError("session", "Sign in to Laintas first (/login).")
    if not pv.is_valid_pin(pin):
        raise CloudVaultError("pin", "Cloud Vault PIN must be 6 digits.")

    snapshot = vault.get_sync_snapshot()
    entries = snapshot["entries"]
    links = dict(snapshot["links"])

    request = make_cli_transport(owner, session_token, base_url=base_url, requester=requester)
    listing = request("?with_root=1&with_headers=1")
    items = listing.get("items")
    root = listing.get("root")
    headers = listing.get("headers")

    if not isinstance(items, list) or (items and not root):
        raise CloudVaultError("conflict", "Cloud vault state is inconsistent.")
    if not root and any(v.get("owner") == owner for v in links.values()):
        raise CloudVaultError(
            "conflict",
            "Cloud vault was reset while local sync links exist; back up locally before syncing.",
        )
    if not root and confirm_pin != pin:
        raise CloudVaultError("confirm_pin", "Confirm the new 6-digit cloud PIN to initialize cloud Vault.")

    cloud = open_cloud_vault(owner, pin, request=request, create=(not root), initial_root=root)
    try:
        rows = cloud.list_items(items, headers) if root else []
        remote = {r["id"]: r for r in rows if r.get("kind") in _SYNC_KINDS}
        local = {e["id"]: dict(e) for e in entries}
        writes: list[dict] = []
        pulled = 0

        def link(eid: str, row: dict, entry: dict) -> None:
            links[eid] = {
                "owner": owner,
                "id": row["id"],
                "version": row["version"],
                "digest": _entry_digest(entry),
            }

        def pull(eid: str, row: dict, entry: dict) -> None:
            nonlocal pulled
            local[eid] = {**entry, "id": eid}
            pulled += 1
            link(eid, row, entry)

        for eid, prior in list(links.items()):
            if prior.get("owner") != owner:
                raise CloudVaultError("conflict", "Local sync links belong to a different account.")
            entry = local.get(eid)
            row = remote.pop(prior.get("id"), None)
            if not row and (entry or any(i.get("id") == prior.get("id") for i in items)):
                raise CloudVaultError("conflict", "A linked cloud entry disappeared unexpectedly.")
            dirty = (entry is None) or (_entry_digest(entry) != prior.get("digest"))
            if not row or row.get("trashed"):
                if entry and dirty:
                    raise CloudVaultError("conflict", "Entry was edited locally and trashed in cloud.")
                if eid in local:
                    local.pop(eid, None)
                    pulled += 1
                links.pop(eid, None)
                continue
            draft = remote_to_local(row)
            if not draft:
                raise CloudVaultError("conflict", "Could not map cloud entry to local schema.")
            if row.get("version") != prior.get("version"):
                if dirty and (not entry or _entry_digest(entry) != _entry_digest(draft)):
                    raise CloudVaultError("conflict", f"Both local and cloud edited '{draft['description']}'.")
                pull(eid, row, draft)
            elif dirty:
                writes.append({"id": eid, "entry": entry, "row": row})

        # First-time link matching by credential identity.
        unlinked: dict[str, list[dict]] = {}
        for entry in entries:
            eid = entry["id"]
            if eid not in links and eid in local:
                unlinked.setdefault(_entry_identity(entry), []).append(entry)

        for row in remote.values():
            draft = remote_to_local(row)
            if not draft:
                continue
            bucket = unlinked.get(_entry_identity(draft))
            match = bucket.pop() if bucket else None
            if row.get("trashed"):
                if match:
                    raise CloudVaultError("conflict", f"Entry '{draft['description']}' is trashed in cloud.")
                continue
            if match:
                if _entry_digest(match) != _entry_digest(draft):
                    raise CloudVaultError("conflict", f"Entry '{draft['description']}' differs between local and cloud.")
                link(match["id"], row, match)
            else:
                new_id = "cred_" + secrets.token_hex(6)
                while new_id in local or new_id in links:
                    new_id = "cred_" + secrets.token_hex(6)
                pull(new_id, row, draft)

        for bucket in unlinked.values():
            for entry in bucket:
                writes.append({"id": entry["id"], "entry": entry, "row": None})

        total_remote = sum(1 for r in rows if not r.get("trashed") and r.get("kind") in _SYNC_KINDS)
        for job in writes:
            eid = job["id"]
            entry = job["entry"]
            row = job["row"]
            if entry is not None:
                draft_remote = local_to_remote(entry, row)
                if draft_remote is None:
                    continue
                saved = cloud.save_item(draft_remote)
                if row is None:
                    total_remote += 1
                link(eid, saved, entry)
            elif row is not None:
                cloud.save_item({**row, "trashed": True})
                total_remote = max(0, total_remote - 1)
                links.pop(eid, None)

        vault.apply_sync_result(list(local.values()), links)
        return {
            "pulled": pulled,
            "pushed": len(writes),
            "total_remote": total_remote,
            "created_remote": not root,
        }
    finally:
        cloud.lock()


# ── Helpers for the CLI session & Vault MCP Requests tab ───────────────

def resolve_cli_cloud_profile() -> dict:
    """Return cloud auth profile dict for the Vault gate & header status."""
    import backend_profiles
    import mcp_client

    try:
        session = mcp_client.current_cli_session() or {}
    except Exception:
        session = {}
    token = str(session.get("token") or "").strip()
    user_id = str(session.get("userId") or "").strip()
    display = str(
        session.get("userEmail") or session.get("userName") or user_id or ""
    ).strip()
    try:
        profile = backend_profiles.resolve(
            os.environ.get("LAINTAS_BACKEND") or "https://laintas.com"
        )
    except Exception:
        return {
            "signed_in": False,
            "official_backend": False,
            "user_id": "",
            "token": "",
            "api_url": "",
            "display_name": "",
        }
    if not profile.sends_laintas_credentials:
        return {
            "signed_in": False,
            "official_backend": False,
            "user_id": "",
            "token": "",
            "api_url": "",
            "display_name": "",
        }
    api_url = f"{profile.base_url.rstrip('/')}/api/vault"
    return {
        "signed_in": bool(user_id and token),
        "official_backend": True,
        "user_id": user_id,
        "token": token,
        "api_url": api_url,
        "display_name": display,
    }


def resolve_cli_cloud_auth() -> tuple[str, str, str]:
    """Return (user_id, session_token, vault_api_url) for official CLI cloud sync."""
    prof = resolve_cli_cloud_profile()
    if not prof["signed_in"]:
        return "", "", ""
    return prof["user_id"], prof["token"], prof["api_url"]


def probe_cloud_vault(
    owner: str,
    session_token: str,
    base_url: str,
    *,
    requester=None,
) -> dict:
    """Lightweight check whether the signed-in user already has a Cloud Vault."""
    try:
        request = make_cli_transport(
            owner, session_token, base_url=base_url, requester=requester
        )
        res = request("?with_root=1")
        root = res.get("root") if isinstance(res, dict) else None
        items = [it for it in ((res or {}).get("items") or []) if it.get("id") != "root"]
        return {
            "ok": True,
            "exists": bool(root),
            "item_count": len(items),
            "error": "",
            "code": "",
        }
    except CloudVaultError as exc:
        return {
            "ok": False,
            "exists": False,
            "item_count": 0,
            "error": str(exc),
            "code": exc.code,
        }
    except Exception as exc:
        return {
            "ok": False,
            "exists": False,
            "item_count": 0,
            "error": str(exc),
            "code": "network",
        }


def verify_cloud_pin(
    owner: str,
    session_token: str,
    pin: str,
    base_url: str,
    *,
    requester=None,
) -> tuple[bool, str]:
    """Verify a 6-digit PIN against an existing Cloud Vault root envelope."""
    if not pv.is_valid_pin(pin):
        return False, "Please enter a 6-digit numeric PIN."
    try:
        request = make_cli_transport(
            owner, session_token, base_url=base_url, requester=requester
        )
        res = request("?with_root=1")
        root = res.get("root") if isinstance(res, dict) else None
        if not root:
            return False, "No cloud vault exists yet — confirm PIN to create one."
        unwrap_root_key(owner, pin, root)
        return True, ""
    except CloudVaultError as exc:
        if exc.code == "password":
            return False, "Incorrect Cloud Vault 6-digit PIN — try again."
        return False, str(exc) or "Could not verify Cloud Vault PIN."
    except Exception as exc:
        return False, str(exc) or "Could not reach Cloud Vault."


def trigger_cli_browser_login() -> tuple[bool, str]:
    """Launch the CLI's browser OAuth/device login flow for Cloud Vault linkage."""
    try:
        import account_store
        import laintas_cli
        import paths
    except Exception as exc:
        return False, f"Login module unavailable: {exc}"

    try:
        new_session = laintas_cli.login_via_browser()
    except Exception as exc:
        return False, f"Browser login failed: {exc}"

    if not isinstance(new_session, dict) or not new_session.get("userId") or not new_session.get("token"):
        return False, "Sign-in cancelled."

    try:
        account_store.remember(paths.ROOT_HOME, new_session)
    except Exception:
        pass
    try:
        import mcp_client
        # Update active CLI session reference if a live session dict is registered
        cur = mcp_client.current_cli_session()
        if isinstance(cur, dict):
            cur.clear()
            cur.update(new_session)
    except Exception:
        pass
    label = new_session.get("userEmail") or new_session.get("userName") or new_session.get("userId")
    return True, f"Signed in as {label}"


def fetch_mcp_vault_overview() -> dict:
    """Query the built-in cloud Vault MCP (status + pending/approved grants).

    Never raises; returns a UI-friendly summary dict even when offline or
    signed out.
    """
    try:
        from tools import get_registry
        reg = get_registry()
        status_tool = reg.get("mcp.vault.vault_status")
        grants_tool = reg.get("mcp.vault.vault_list_grants")
    except Exception:
        status_tool = grants_tool = None

    if status_tool is None and grants_tool is None:
        return {
            "connected": False,
            "status": None,
            "grants": [],
            "message": "Cloud Vault MCP is not connected (sign in with /login or run /mcp connect vault).",
        }

    status_data = None
    grants_list: list = []
    err_msg = ""

    def _parse_mcp_result(res):
        if not isinstance(res, dict) or not res.get("ok"):
            return None, str((res or {}).get("error") or "unavailable")
        raw = res.get("result")
        if isinstance(raw, (dict, list)):
            return raw, ""
        if isinstance(raw, str):
            try:
                return json.loads(raw), ""
            except ValueError:
                return {"raw": raw}, ""
        return raw, ""

    if status_tool is not None:
        try:
            status_data, err = _parse_mcp_result(status_tool.invoke({}, None))
            if err:
                err_msg = err
        except Exception as exc:
            err_msg = str(exc)

    if grants_tool is not None:
        try:
            gdata, gerr = _parse_mcp_result(grants_tool.invoke({}, None))
            if isinstance(gdata, dict) and isinstance(gdata.get("requests"), list):
                grants_list = gdata["requests"]
            elif isinstance(gdata, dict) and isinstance(gdata.get("grants"), list):
                grants_list = gdata["grants"]
            elif isinstance(gdata, list):
                grants_list = gdata
            elif gerr and not err_msg:
                err_msg = gerr
        except Exception as exc:
            if not err_msg:
                err_msg = str(exc)

    return {
        "connected": status_data is not None or bool(grants_list),
        "status": status_data,
        "grants": grants_list,
        "message": err_msg,
    }


def revoke_mcp_vault_grant(request_id: str) -> tuple[bool, str]:
    """Revoke a cloud Vault MCP request/grant by ID."""
    try:
        from tools import get_registry
        tool = get_registry().get("mcp.vault.vault_revoke_grant")
        if tool is None:
            return False, "Cloud Vault MCP is not connected."
        res = tool.invoke({"request_id": str(request_id)}, None)
        if isinstance(res, dict) and res.get("ok"):
            return True, f"Revoked request {request_id}."
        return False, str((res or {}).get("error") or "Could not revoke request.")
    except Exception as exc:
        return False, str(exc)
