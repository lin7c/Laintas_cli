"""Official Laintas messages, delivered into the L> inbox.

The CLI already has a message list with a read state that survives restarts
(``startup_mail``), so an announcement published on laintas.com does not need a
second inbox here — it needs to become one of those items. That is all this
module does: fetch what the account can see, and post each message under a
stable key with the server's content digest.

The digest is the part that matters. ``startup_mail`` records read receipts
against it, so a message re-posted on every start stays read, while one whose
text was edited on the site comes back unread — which is exactly what
"we changed the announcement" should mean.

Everything here is best-effort and off the critical path. A missing network, a
logged-out session, or a self-hosted backend simply means no official messages
this session; the last successful fetch is cached so a flight-mode start still
shows what was already published.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import startup_mail

import paths

#: Where the last successful fetch is kept, so an offline start is not silent.
CACHE_FILE = paths.account_path("LAINTAS_HOME") / "messages.json"

#: Session cookie names, newest first. Exported because `verify_session` in the
#: CLI reads the same credential — two copies of this list would drift, and the
#: symptom would be a silently signed-out feature rather than an error.
SESSION_COOKIE_NAMES = (
    "__Secure-laintas-v2.session_token",
    "laintas-v2.session_token",
    "__Secure-better-auth.session_token",
    "better-auth.session_token",
)

#: Site level → the four styles `startup_mail` knows.
_LEVELS = {"info": "info", "notice": "warn", "critical": "alert"}

#: An announcement is a paragraph, not a document. Anything longer is the site's
#: job; the inbox shows enough to decide whether to open the link.
_BODY_MAX = 1200

_TIMEOUT = 5

#: Deletions the site has not confirmed yet (offline, signed out, a 5xx).
#: Retried on the next sync, and kept out of the list until then, so a
#: message deleted here does not come back just because the network was down.
PENDING_DELETES_FILE = paths.account_path("LAINTAS_HOME") / "messages-deleted.json"

#: Only ever posted from one thread, but the cache write is not, so guard it.
_LOCK = threading.RLock()

#: What the last sync used, so a delete from the inbox can reach the same site.
_remote: dict = {"session": None, "base_url": ""}
#: L> key (``official:<slug>``) → server id (``o:<n>`` / ``s:<n>``).
_ids: dict[str, str] = {}

KEY_PREFIX = "official:"


def auth_args(session: dict) -> dict | None:
    """Request kwargs carrying this session's credential, or None if signed out."""
    cookies = (session or {}).get("cookies") or {}
    for name in SESSION_COOKIE_NAMES:
        token = cookies.get(name, "")
        if token:
            return {"cookies": {name: token}}
    headers = (session or {}).get("headers") or {}
    if headers.get("Authorization"):
        return {"headers": {"Authorization": headers["Authorization"]}}
    return None


def remembered_session() -> dict:
    """The session the last sync or delete used, or {} if none ran yet.

    Callers that were never handed the live session dict — the message
    reader is built without one — can still act on the account through
    the session the startup sync already proved works.
    """
    return _remote["session"] or {}


def _load_cache() -> list[dict]:
    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_cache(messages: list[dict]) -> None:
    with _LOCK:
        try:
            CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE_FILE.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(messages, handle, ensure_ascii=False)
            os.replace(tmp, CACHE_FILE)
        except Exception:
            pass


def _load_pending() -> list[str]:
    try:
        with open(PENDING_DELETES_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return [str(i) for i in data if isinstance(i, str)] if isinstance(data, list) else []
    except Exception:
        return []


def _save_pending(ids: list[str]) -> None:
    with _LOCK:
        try:
            if not ids:
                PENDING_DELETES_FILE.unlink(missing_ok=True)
                return
            PENDING_DELETES_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = PENDING_DELETES_FILE.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump(sorted(set(ids)), handle)
            os.replace(tmp, PENDING_DELETES_FILE)
        except Exception:
            pass


def _mcp_client(session: dict, base_url: str):
    """Return an EdgeMcpClient for official Laintas origins with a session token."""
    if not session or not base_url:
        return None
    try:
        import edge_mcp
        if not edge_mcp.is_official_laintas_origin(base_url):
            return None
        return edge_mcp.client_for_session(session, timeout=max(_TIMEOUT, 15))
    except Exception:
        return None


def delivery_auth(session: dict, base_url: str) -> dict | None:
    """The session header works on Core and on the context gateway."""
    token = (session or {}).get("token")
    if token:
        import edge_mcp
        if edge_mcp.is_official_laintas_origin(base_url):
            return {"headers": {"X-Session-Token": token}}
    return auth_args(session)


def _site_auth(session: dict, base_url: str) -> dict | None:
    """Use a token-only session for Core fallback only at official origins."""
    credentials = auth_args(session)
    if credentials or not (session or {}).get("token"):
        return credentials
    import edge_mcp
    if edge_mcp.is_official_laintas_origin(base_url):
        return {"headers": {"Authorization": f"Bearer {session['token']}"}}
    return None


def _delete_on_site(session: dict, base_url: str, message_id: str) -> bool:
    """True once the site has the delete (or the message is already gone)."""
    if not base_url or not message_id:
        return False
    client = _mcp_client(session, base_url)
    if client is not None:
        try:
            import edge_mcp
            result = client.call_tool("messages", "messages_delete", {"id": message_id})
            ok, _payload, _err = edge_mcp.unpack_tool_result(result, "messages_delete")
            if ok:
                return True
        except Exception:
            pass
    args = _site_auth(session, base_url)
    if not args:
        return False
    try:
        import requests
        response = requests.post(
            f"{base_url.rstrip('/')}/api/messages/delete",
            json={"id": message_id},
            timeout=_TIMEOUT, allow_redirects=False, **args,
        )
        # 200 with deleted=0 means "nothing of yours by that id" — done either way.
        return response.status_code == 200
    except Exception:
        return False


def _flush_pending(session: dict, base_url: str) -> list[str]:
    """Retry unconfirmed deletes; returns the ones still pending."""
    with _LOCK:
        pending = _load_pending()
        if not pending:
            return []
        left = [i for i in pending if not _delete_on_site(session, base_url, i)]
        _save_pending(left)
        return left


def delete(keys) -> int:
    """Delete these L> items from the account's inbox on the site as well.

    Takes L> keys; anything that is not an official message is ignored, so a
    caller can pass whatever it just removed locally. The request runs in the
    background — the local list has already changed, and a failure only means
    the delete is retried on the next start.
    """
    ids = [_ids[k] for k in keys if isinstance(k, str) and k.startswith(KEY_PREFIX) and k in _ids]
    if not ids:
        return 0
    with _LOCK:
        _save_pending(_load_pending() + ids)
    session, base_url = _remote["session"], _remote["base_url"]
    if session and base_url:
        threading.Thread(target=_flush_pending, args=(session, base_url),
                         daemon=True, name="official-messages-delete").start()
    return len(ids)


def fetch(session: dict, base_url: str, *, lang: str = "zh") -> list[dict] | None:
    """The account's live messages, or None when the site could not be asked."""
    lang_code = "en" if lang == "en" else "zh"
    client = _mcp_client(session, base_url)
    if client is not None:
        try:
            import edge_mcp
            result = client.call_tool(
                "messages", "messages_list", {"lang": lang_code, "limit": 50})
            ok, payload, _err = edge_mcp.unpack_tool_result(result, "messages_list")
            if ok and isinstance(payload.get("messages"), list):
                messages = payload["messages"]
                # A truncated page must never replace the complete offline cache.
                if int(payload.get("total", len(messages))) <= len(messages):
                    return [m for m in messages if isinstance(m, dict) and m.get("slug")]
        except Exception:
            pass
    args = _site_auth(session, base_url)
    if not args:
        return None
    try:
        import requests  # imported here so the module is importable without it
        response = requests.get(
            f"{base_url.rstrip('/')}/api/messages",
            params={"lang": lang_code},
            timeout=_TIMEOUT, allow_redirects=False, **args,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
    except Exception:
        return None
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list):
        return None
    return [m for m in messages if isinstance(m, dict) and m.get("slug")]


def reply_id(key: str) -> str | None:
    message_id = _ids.get(key, "")
    return message_id if message_id.startswith("s:") else None


def receiver_directory(session: dict, base_url: str) -> list[dict]:
    """Return account receiver names and instance IDs, never credentials."""
    args = delivery_auth(session, base_url)
    if not args:
        raise ValueError("Sign in to list receivers.")
    import requests
    response = requests.get(f"{base_url.rstrip('/')}/api/messages?receivers=1",
                            timeout=15, allow_redirects=False, **args)
    rows = response.json().get("receivers") if response.status_code == 200 else None
    if not isinstance(rows, list):
        raise ValueError("Receiver directory unavailable.")
    return rows


def send_note(
    session: dict,
    base_url: str,
    *,
    title: str,
    body: str,
    from_label: str = "laintas-cli",
    delivery: dict | None = None,
) -> tuple[bool, str]:
    """Post a note into this account's own Laintas inbox via MCP (with HTTP fallback)."""
    clean_title = str(title or "").strip()
    clean_body = str(body or "").strip()
    if not clean_title and not clean_body:
        return False, "title or body required"
    # Old MCP servers ignore unknown to/instanceId fields. Nest the entire
    # addressed request on the HTTP path so older servers reject it as empty.
    if delivery is not None:
        args = delivery_auth(session, base_url)
        if not args:
            return False, "Sign in to send a message."
        try:
            import requests
            response = requests.post(f"{base_url.rstrip('/')}/api/messages/send",
                                     json={"delivery": {**delivery, "title": clean_title, "body": clean_body}},
                                     timeout=15, allow_redirects=False, **args)
            if response.status_code == 200 and response.json().get("ok") is True:
                return True, "Message delivered."
            return False, f"Could not deliver (HTTP {response.status_code}). Check the receiver."
        except Exception:
            return False, "Delivery unconfirmed. Check before retrying."
    client = _mcp_client(session, base_url)
    if client is not None:
        try:
            import edge_mcp
            result = client.call_tool(
                "messages",
                "messages_send",
                {"title": clean_title, "body": clean_body, "from": from_label},
            )
            ok, _payload, err = edge_mcp.unpack_tool_result(result, "messages_send")
            if ok:
                return True, "Sent to your Laintas inbox."
            # Fall back to the HTTP endpoint only if the live gateway does not
            # yet expose messages_send; real validation/auth errors surface directly.
            if err.strip().lower() != "unknown tool: messages_send":
                return False, f"Could not send: {err}"
        except Exception:
            # The write may already have committed. Only an explicit unknown
            # tool response above guarantees it is safe to try the other API.
            return False, "Delivery unconfirmed. Check your inbox before retrying."
    args = _site_auth(session, base_url)
    if not args:
        return False, "Sign in to send a message."
    try:
        import requests
        response = requests.post(
            f"{base_url.rstrip('/')}/api/messages/send",
            json={"title": clean_title, "body": clean_body, "from": from_label},
            timeout=15, allow_redirects=False, **args)
    except Exception as exc:
        return False, f"Could not send: {exc}"
    if response.status_code != 200:
        return False, f"Could not send (HTTP {response.status_code})."
    return True, "Sent to your Laintas inbox."


def post(messages: list[dict]) -> int:
    """Put each message in the L> list. Returns how many were posted.

    Keyed by slug so a message re-posted on the next start updates in place,
    and digested by the server's own fingerprint so an edited message becomes
    unread again while an unchanged one stays read.
    """
    posted = 0
    pending = set(_load_pending())
    for message in messages:
        if str(message.get("id") or "") in pending:
            continue
        slug = str(message.get("slug") or "").strip()
        title = str(message.get("title") or "").strip()
        if not slug or not title:
            continue
        body = str(message.get("body") or "").strip()[:_BODY_MAX]
        action = str(message.get("actionUrl") or "").strip()
        digest = str(message.get("digest") or "")
        message_id = str(message.get("id") or "")
        if message_id:
            _ids[f"{KEY_PREFIX}{slug}"] = message_id
        startup_mail.post(
            f"official:{slug}", title, body,
            action=f"laintas.com{action}" if action.startswith("/") else action,
            level=_LEVELS.get(str(message.get("level")), "info"),
            # Fall back to hashing the rendered text only if the site did not
            # send a digest; never leave it empty, or the receipt cannot match.
            digest=f"official:{slug}:{digest}" if digest else "",
        )
        posted += 1
    return posted


def sync(session: dict, base_url: str, *, lang: str = "zh") -> int:
    """Fetch and post, falling back to the last successful fetch when offline."""
    _remote.update(session=session, base_url=base_url)
    # Deletes first, so the list fetched next already reflects them.
    _flush_pending(session, base_url)
    messages = fetch(session, base_url, lang=lang)
    if messages is None:
        return post(_load_cache())
    _save_cache(messages)
    return post(messages)
