"""active_cloud_sync: Cloud Activation HTTP client for `laintas.com/api/keys`.

Talks to the official Laintas backend's hosted-keys API (`server/hosted-keys.js`)
using the CLI's authenticated `X-Session-Token` + `X-Account-Owner` headers with
`allow_redirects=False` — identical security posture to `vault_cloud_sync.py`.

Hosted keys are sealed by the Laintas gateway (AES-256-GCM, bound to user and
record) and exposed as explicit `key/<slug>/<model>` entries in `/model` across
all Laintas products once the Cloud activation switch is ON.
"""

from __future__ import annotations

import os
from typing import Any, Callable, Optional

import vault_cloud_sync as vcs

_HTTP_TIMEOUT = 45


class CloudActiveError(RuntimeError):
    """Structured error returned by `/api/keys`."""

    def __init__(self, code: str, message: str = "", status: int = 0):
        self.code = code
        self.status = status
        super().__init__(message or code)


def resolve_cli_cloud_profile() -> dict:
    """Return cloud auth profile dict for the `/active` Cloud mode."""
    prof = vcs.resolve_cli_cloud_profile()
    base = ""
    if prof.get("api_url"):
        # Replace trailing /api/vault with /api/keys
        base = prof["api_url"].rsplit("/api/vault", 1)[0].rstrip("/") + "/api/keys"
    elif prof.get("official_backend"):
        import backend_profiles
        try:
            bp = backend_profiles.resolve(
                os.environ.get("LAINTAS_BACKEND") or "https://laintas.com"
            )
            base = f"{bp.base_url.rstrip('/')}/api/keys"
        except Exception:
            base = "https://laintas.com/api/keys"
    return {
        "signed_in": bool(prof.get("signed_in")),
        "official_backend": bool(prof.get("official_backend")),
        "user_id": str(prof.get("user_id") or ""),
        "token": str(prof.get("token") or ""),
        "api_url": base,
        "display_name": str(prof.get("display_name") or ""),
    }


def trigger_cli_browser_login() -> tuple[bool, str]:
    """Reuse the CLI's browser OAuth/device login flow for Cloud Activation."""
    return vcs.trigger_cli_browser_login()


class CloudActiveClient:
    """Authenticated client for `/api/keys` on the official Laintas backend."""

    def __init__(
        self,
        owner: str,
        session_token: str,
        base_url: str = "https://laintas.com/api/keys",
        *,
        requester: Optional[Callable] = None,
    ):
        self.owner = str(owner or "").strip()
        self.session_token = str(session_token or "").strip()
        self.base_url = str(base_url or "https://laintas.com/api/keys").rstrip("/")
        self._requester = requester

    def _request(
        self,
        path: str = "",
        method: str = "GET",
        payload: Any = None,
        timeout: int = _HTTP_TIMEOUT,
    ) -> dict:
        import requests as _requests

        if not self.owner or not self.session_token:
            raise CloudActiveError("session", "Sign in to Laintas first (/login).", 401)

        headers = {
            "X-Active-Client": "laintas-cli",
            "X-Session-Token": self.session_token,
            "X-Account-Owner": self.owner,
        }
        if payload is not None:
            headers["Content-Type"] = "application/json"

        url = self.base_url + (path if path.startswith("/") or not path else "/" + path)
        call = self._requester or _requests.request
        try:
            resp = call(
                method,
                url,
                headers=headers,
                json=payload if payload is not None else None,
                timeout=timeout,
                allow_redirects=False,
            )
        except Exception as exc:
            raise CloudActiveError("network", f"Could not reach Laintas Cloud: {exc}") from None

        body: dict = {}
        try:
            parsed = resp.json()
            if isinstance(parsed, dict):
                body = parsed
        except Exception:
            pass

        if 300 <= resp.status_code < 400:
            raise CloudActiveError(
                "network",
                "Redirect refused: cross-origin credential forwarding is disabled.",
                resp.status_code,
            )

        if not (200 <= resp.status_code < 300):
            err_msg = str(body.get("error") or body.get("detail") or f"HTTP {resp.status_code}")
            err_code = str(body.get("code") or "")
            if resp.status_code in (401, 403):
                mapped = "session"
            elif resp.status_code == 429:
                mapped = "rate_limit"
            elif resp.status_code == 409:
                mapped = err_code or "conflict"
            elif resp.status_code == 404:
                mapped = "not_found"
            elif resp.status_code == 400:
                mapped = err_code or "validation"
            elif resp.status_code in (502, 503):
                mapped = err_code or "gateway"
            else:
                mapped = err_code or "network"
            raise CloudActiveError(mapped, err_msg, resp.status_code)

        return body

    def get_overview(self) -> dict:
        data = self._request("", "GET")
        return {
            "mode": "cloud",
            "activated": bool(data.get("activated")),
            "sources": list(data.get("sources") or []),
            "limits": dict(data.get("limits") or {"sources": 10, "models": 200}),
            "catalog": data.get("catalog"),
            "channels": data.get("channels"),
        }

    def set_activated(self, activated: bool) -> dict:
        return self._request("/settings", "PUT", {"activated": bool(activated)})

    def create_source(
        self,
        *,
        label: str,
        base_url: str,
        api_key: str,
        slug: str = "",
        test_model: str = "",
    ) -> dict:
        payload: dict[str, Any] = {
            "label": str(label or "").strip(),
            "base_url": str(base_url or "").strip(),
            "api_key": str(api_key or "").strip(),
        }
        if slug:
            payload["slug"] = str(slug).strip().lower()
        if test_model:
            payload["test_model"] = str(test_model).strip()
        return self._request("/sources", "POST", payload)

    def update_source(
        self,
        source_id: str,
        *,
        label: Optional[str] = None,
        status: Optional[str] = None,
        models: Optional[list[dict]] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        test_model: Optional[str] = None,
    ) -> dict:
        payload: dict[str, Any] = {}
        if label is not None:
            payload["label"] = str(label).strip()
        if status is not None:
            payload["status"] = str(status).strip()
        if models is not None:
            payload["models"] = list(models)
        if api_key is not None:
            payload["api_key"] = str(api_key).strip()
        if base_url is not None:
            payload["base_url"] = str(base_url).strip()
        if test_model is not None:
            payload["test_model"] = str(test_model).strip()
        return self._request(f"/sources/{source_id}", "PATCH", payload)

    def check_source(self, source_id: str) -> dict:
        return self._request(f"/sources/{source_id}/check", "POST")

    def delete_source(self, source_id: str) -> dict:
        return self._request(f"/sources/{source_id}", "DELETE")


def make_client_from_cli_session(*, requester: Optional[Callable] = None) -> tuple[Optional[CloudActiveClient], dict]:
    """Construct a CloudActiveClient from the active CLI session, or return (None, profile)."""
    prof = resolve_cli_cloud_profile()
    if not prof.get("signed_in"):
        return None, prof
    client = CloudActiveClient(
        prof["user_id"],
        prof["token"],
        base_url=prof["api_url"],
        requester=requester,
    )
    return client, prof
