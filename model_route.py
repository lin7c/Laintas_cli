"""Local model activation & direct provider routing for `/active`.

Laintas CLI supports two complementary BYOK activation modes (both managed via
`/active`, mirroring `laintas.com/activate` and `/vault`'s Local/Cloud split):

  * **Cloud Activation** (`active_cloud_sync.py`, `https://laintas.com/api/keys`):
    Keys are sealed by the Laintas gateway (AES-256-GCM) and exposed across all
    Laintas products as `key/<slug>/<model>` when Cloud activation is ON.
  * **Local Activation** (this module, offline/direct from this machine):
    Providers live in `~/.laintas/model_providers.json`. API keys are stored in
    Laintas Vault (`vault:<cred_id>`, encrypted in `vault.bin`), referenced via
    environment variables (`env:<VAR>`), or kept in owner-only `model_keys.json`
    (`0600`). When Local activation is ON, enabled chat models appear in
    `/model` as `local/<slug>/<model>` and are called directly from this machine
    without passing through the Laintas backend.

Trust rules:
  * A provider key is a separate credential from the Laintas session and is
    never sent anywhere except the provider it was added for.
  * Keys never live in `model_providers.json`, so the provider/model board can
    be read or listed without exposing secrets.
  * Explicit selection only: turning activation ON makes `local/<slug>/<model>`
    selectable in `/model` without altering default Laintas routing.
  * The policy engine can forbid direct routes (`directModel: "deny"`) or
    restrict them to named hosts (`directModelHosts`).
"""

from __future__ import annotations

import atexit
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import json_store
import paths
import terminal_preferences


#: The route that means "use the backend". Reserved: cannot be a provider slug.
DEFAULT_ROUTE = "laintas"
#: Reserved slugs that cannot be used as provider short names.
RESERVED_NAMES = frozenset({
    DEFAULT_ROUTE, "add", "remove", "list", "status", "models", "help",
    "local", "cloud", "key", "auto", "reset", "default", "clear",
})
PREF_KEY = "model_route"
ENV_OVERRIDE = "LAINTAS_MODEL_ROUTE"
LOCAL_MODEL_PREFIX = "local/"
VAULT_AUTH_PREFIX = "vault:"
MAX_LOCAL_SOURCES = 10
MAX_LOCAL_MODELS = 200

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")
LEGACY_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
MODEL_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,119}$")

CAPABILITIES = (
    "chat", "vision", "audio_input", "video_input",
    "image", "video", "embedding", "rerank", "ocr", "transcription", "speech",
)
CHAT_INPUTS = ("vision", "audio_input", "video_input")
STANDALONE = ("image", "video", "embedding", "rerank", "ocr", "transcription", "speech")
CAP_LABELS = {
    "chat": "Chat",
    "vision": "Vision",
    "audio_input": "Audio input",
    "video_input": "Video input",
    "image": "Image gen",
    "video": "Video gen",
    "embedding": "Embedding",
    "rerank": "Rerank",
    "ocr": "OCR",
    "transcription": "Transcription",
    "speech": "Speech",
}


@dataclass(frozen=True)
class Preset:
    id: str
    label: str
    base_url: str
    group: str = "popular"
    hint: str = "sk-…"
    test_model: str = ""
    #: OpenAI renamed the output ceiling for its reasoning models; everybody
    #: else still takes `max_tokens`.
    max_tokens_param: str = "max_tokens"
    #: `stream_options.include_usage` gives real token counts for /usage. A
    #: strict custom server may reject the unknown field, hence a switch.
    stream_usage: bool = True


#: Provider presets aligned with laintas/src/lib/activateRouting.js.
PROVIDER_PRESETS: tuple[Preset, ...] = (
    Preset("deepseek", "DeepSeek", "https://api.deepseek.com/v1", "popular", "sk-…"),
    Preset("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", "popular", "sk-or-…"),
    Preset("openai", "OpenAI", "https://api.openai.com/v1", "popular", "sk-…",
           max_tokens_param="max_completion_tokens"),
    Preset("anthropic", "Anthropic", "https://api.anthropic.com/v1", "popular", "sk-ant-…",
           test_model="claude-sonnet-4-5"),
    Preset("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai",
           "popular", "AIza…"),
    Preset("siliconflow", "SiliconFlow", "https://api.siliconflow.cn/v1", "cn", "sk-…"),
    Preset("dashscope", "Alibaba Cloud Model Studio",
           "https://dashscope.aliyuncs.com/compatible-mode/v1", "cn", "sk-…"),
    Preset("ark", "Volcengine Ark", "https://ark.cn-beijing.volces.com/api/v3", "cn", "…"),
    Preset("moonshot", "Moonshot AI (Kimi)", "https://api.moonshot.cn/v1", "cn", "sk-…"),
    Preset("zhipu", "Zhipu AI (BigModel)", "https://open.bigmodel.cn/api/paas/v4", "cn", "…"),
    Preset("groq", "Groq", "https://api.groq.com/openai/v1", "global", "gsk_…"),
    Preset("xai", "xAI", "https://api.x.ai/v1", "global", "xai-…"),
    Preset("mistral", "Mistral", "https://api.mistral.ai/v1", "global", "…"),
    Preset("jina", "Jina", "https://api.jina.ai/v1", "global", "jina_…",
           test_model="jina-embeddings-v3"),
    Preset("custom", "Custom OpenAI-compatible", "", "custom", "sk-…",
           stream_usage=False),
)

PRESETS: dict[str, Preset] = {p.id: p for p in PROVIDER_PRESETS}
# Legacy preset alias kept so previously saved "claude" entries resolve cleanly.
PRESETS["claude"] = Preset(
    "claude", "Claude (Anthropic)", "https://api.anthropic.com/v1",
    "popular", "sk-ant-…", test_model="claude-sonnet-4-5",
)

QUICK_PRESET_IDS = (
    "deepseek", "openrouter", "openai", "anthropic", "gemini", "siliconflow", "dashscope",
)


def detect_provider_hint(api_key: str) -> Optional[str]:
    """Best-effort provider preset hint from a key prefix (mirrors activateRouting.js)."""
    k = str(api_key or "").strip()
    if k.startswith("sk-or-v1-") or k.startswith("sk-or-"):
        return "openrouter"
    if k.startswith("sk-ant-"):
        return "anthropic"
    if k.startswith("AIza"):
        return "gemini"
    if k.startswith("gsk_"):
        return "groq"
    if k.startswith("xai-"):
        return "xai"
    if k.startswith("jina_"):
        return "jina"
    return None


def derive_slug(label: str) -> str:
    """Derive a clean slug from a provider label (mirrors hosted-keys.js)."""
    base = re.sub(r"[^a-z0-9]+", "-", str(label or "").lower()).strip("-")
    slug = (base if re.match(r"^[a-z]", base) else f"k-{base}")[:28].rstrip("-")
    if len(slug) >= 2 and slug not in RESERVED_NAMES and SLUG_RE.fullmatch(slug):
        return slug
    return f"key-{secrets.token_hex(3)}"


def is_valid_model_id(model_id: str) -> bool:
    s = str(model_id or "").strip()
    return bool(MODEL_ID_RE.fullmatch(s)) and ".." not in s


def normalize_caps(value: Any) -> Optional[list[str]]:
    """Normalize a capability list identically to laintas/server/hosted-keys.js."""
    if not isinstance(value, (list, tuple)):
        return None
    caps: list[str] = []
    for item in value:
        cid = str(item or "").strip()
        if cid not in CAPABILITIES:
            return None
        if cid not in caps:
            caps.append(cid)
    if not caps:
        return []
    standalone = [c for c in caps if c in STANDALONE]
    if standalone:
        return standalone if len(caps) == 1 else None
    return ["chat", *[c for c in CHAT_INPUTS if c in caps]]


def classify_local_model(model_id: str) -> tuple[list[str], str]:
    """Heuristic capability classifier for models discovered from a local provider."""
    low = str(model_id or "").lower()
    if any(tok in low for tok in ("embed", "bge-", "e5-", "text-embedding", "jina-embeddings")):
        return ["embedding"], "pattern"
    if "rerank" in low:
        return ["rerank"], "pattern"
    if any(tok in low for tok in ("whisper", "transcrib", "stt", "asr")):
        return ["transcription"], "pattern"
    if any(tok in low for tok in ("tts", "speech", "kokoro", "cosyvoice")):
        return ["speech"], "pattern"
    if any(tok in low for tok in ("ocr", "dots-ocr", "deepseek-ocr")):
        return ["ocr"], "pattern"
    if any(tok in low for tok in ("dall-e", "flux", "imagen", "sdxl", "stable-diffusion",
                                  "midjourney", "gpt-image", "cogview", "seedream", "kolors")):
        return ["image"], "pattern"
    if any(tok in low for tok in ("sora", "veo", "kling", "hailuo", "wan2", "seedance", "cogvideo")):
        return ["video"], "pattern"
    if any(tok in low for tok in ("vision", "-vl", "gpt-4o", "gpt-4.1", "gpt-5", "claude-3",
                                  "claude-4", "claude-sonnet", "claude-opus", "claude-haiku",
                                  "gemini-1.5", "gemini-2", "gemini-3", "grok-2-vision",
                                  "pixtral", "qvq", "qwen2.5-vl", "qwen3-vl")):
        return ["chat", "vision"], "pattern"
    return ["chat"], "default"


def normalize_models_list(value: Any) -> Optional[list[dict]]:
    """Validate and bound a source's model entries (max 200)."""
    if not isinstance(value, (list, tuple)) or len(value) > MAX_LOCAL_MODELS:
        return None
    seen: set[str] = set()
    out: list[dict] = []
    for item in value:
        if isinstance(item, str):
            mid = item.strip()
            raw: dict[str, Any] = {}
        elif isinstance(item, dict):
            mid = str(item.get("id") or "").strip()
            raw = item
        else:
            return None
        if not is_valid_model_id(mid):
            return None
        if mid in seen:
            continue
        seen.add(mid)
        try:
            win = int(raw.get("context_window") or 0)
        except (TypeError, ValueError):
            win = 0
        win = win if 0 < win <= 10_000_000 else 0
        if "caps" in raw and raw["caps"] is not None:
            caps = normalize_caps(raw["caps"])
            if caps is None:
                return None
            basis = str(raw.get("basis") or "person")
        else:
            caps, basis = classify_local_model(mid)
        entry: dict[str, Any] = {
            "id": mid,
            "context_window": win,
            "caps": caps,
            "basis": basis,
            "enabled": raw.get("enabled") is not False,
        }
        out.append(entry)
    return out


def format_context_window(tokens: int) -> str:
    try:
        n = int(tokens or 0)
    except (TypeError, ValueError):
        return ""
    if n <= 0:
        return ""
    if n >= 1_000_000:
        val = n / 1_000_000
        return f"{int(val)}M" if n % 1_000_000 == 0 else f"{val:.1f}M"
    if n >= 1000:
        return f"{round(n / 1000)}K"
    return str(n)


def host_of(url: str) -> str:
    try:
        return (urlsplit(url or "").netloc or "").lower()
    except ValueError:
        return str(url or "")


def parse_local_model_id(model_id: str) -> Optional[tuple[str, str]]:
    """Split ``local/<slug>/<model>`` into ``(slug, model)`` or return None."""
    s = str(model_id or "").strip()
    if not s.startswith(LOCAL_MODEL_PREFIX):
        return None
    rest = s[len(LOCAL_MODEL_PREFIX):]
    if "/" not in rest:
        return None
    slug, model = rest.split("/", 1)
    slug = slug.strip()
    model = model.strip()
    if not slug or not model:
        return None
    return slug, model


def format_local_model_id(slug: str, model_id: str) -> str:
    return f"{LOCAL_MODEL_PREFIX}{slug}/{model_id}"


@dataclass(frozen=True)
class DirectRoute:
    name: str
    preset: str
    base_url: str
    model: str
    auth: str = "stored"
    #: Tokens, from the provider's /models listing or set by the user; 0 means
    #: unknown and the CLI falls back to `/config budget assumed_window`.
    context_window: int = 0
    #: The provider refused `reasoning_effort` for this model once; the CLI
    #: stops sending it rather than failing every turn.
    reasoning_unsupported: bool = False

    @property
    def host(self) -> str:
        return (urlsplit(self.base_url).hostname or "").lower()

    @property
    def spec(self) -> Preset:
        return PRESETS.get(self.preset, PRESETS["custom"])


@dataclass(frozen=True)
class LocalSource:
    """ActivatePage-equivalent representation of a local BYOK provider source."""
    slug: str
    label: str
    preset: str
    base_url: str
    auth: str = "stored"
    key_hint: str = ""
    status: str = "active"          # active | disabled | invalid
    models: tuple[dict, ...] = ()
    default_model: str = ""
    last_error: str = ""
    last_checked_at: str = ""
    no_reasoning: tuple[str, ...] = ()

    @property
    def id(self) -> str:
        return self.slug

    @property
    def host(self) -> str:
        return (urlsplit(self.base_url).hostname or "").lower()

    @property
    def spec(self) -> Preset:
        return PRESETS.get(self.preset, PRESETS["custom"])

    def to_board_dict(self) -> dict:
        """Return a dict matching the shape of `/api/keys` source objects."""
        return {
            "id": self.slug,
            "slug": self.slug,
            "label": self.label,
            "preset": self.preset,
            "base_url": self.base_url,
            "auth": self.auth,
            "key_hint": f"…{self.key_hint}" if self.key_hint else None,
            "status": self.status,
            "models": [dict(m) for m in self.models],
            "default_model": self.default_model,
            "last_error": self.last_error or None,
            "last_checked_at": self.last_checked_at or None,
        }


# ── In-memory unlocked Vault key cache ──────────────────────────────────────

_VAULT_SESSION_KEYS: dict[str, str] = {}


def cache_vault_key(cred_id: str, secret_value: str) -> None:
    if cred_id and secret_value:
        _VAULT_SESSION_KEYS[str(cred_id)] = str(secret_value)


def clear_vault_session_cache() -> None:
    """Drop any decrypted Vault API keys cached in process memory."""
    _VAULT_SESSION_KEYS.clear()


atexit.register(clear_vault_session_cache)


def resolve_vault_key(cred_id: str, *, interactive: bool = False) -> str:
    """Resolve an API key stored in local Laintas Vault (`vault:<cred_id>`)."""
    cid = str(cred_id or "").strip()
    if not cid:
        return ""
    cached = _VAULT_SESSION_KEYS.get(cid)
    if cached:
        return cached
    if not interactive:
        return ""
    try:
        import password_vault as pv
        import password_vault_ui as pui
        import vault_tui
    except Exception:
        return ""
    if not pui._local_tty():
        return ""
    vault = pv.PasswordVault()
    if not vault.exists():
        return ""
    try:
        is_legacy = vault.lock_mode() != "pin"
        pin = vault_tui.run_pin_gate(
            mode="unlock",
            heading="Unlock /vault for API key",
            subtitle="Enter your 6-digit Vault PIN to unlock this provider key for this CLI session.",
            allow_passphrase_toggle=is_legacy,
            legacy_hint=is_legacy,
            verify_fn=vault.unlock,
        )
        if not pin or not vault.is_unlocked():
            return ""
        sec = vault.get_secret(cid)
        val = str(sec.get("secret") or sec.get("password") or "").strip()
        sec.clear()
        if val:
            cache_vault_key(cid, val)
        return val
    except Exception:
        return ""
    finally:
        try:
            vault.lock()
        except Exception:
            pass


def save_key_to_vault(vault, label: str, base_url: str, api_key: str) -> str:
    """Store *api_key* as an encrypted `secret` entry inside an unlocked PasswordVault."""
    import password_vault as pv
    origin = pv.coerce_origin(base_url) if base_url else None
    origins = [origin] if origin else []
    desc = f"{str(label or 'Provider').strip()} API Key"[:pv._DESCRIPTION_MAX]
    cred_id = vault.add_entry(
        desc,
        origins,
        kind="secret",
        secret=str(api_key).strip(),
        notes=f"Managed by /active ({base_url})",
        policy="manual",
        tags="active,api-key",
    )
    cache_vault_key(cred_id, str(api_key).strip())
    return cred_id


def list_vault_api_keys(vault, *, base_url: str = "") -> list[dict]:
    """Return non-trashed Vault secret entries, prioritizing entries matching *base_url*."""
    import password_vault as pv
    want_origin = pv.coerce_origin(base_url) if base_url else None
    entries = [
        e for e in vault.list_entries(include_trashed=False)
        if e.get("kind") == "secret"
    ]
    def _sort_key(e: dict):
        origins = e.get("origins") or []
        matched = bool(want_origin and want_origin in origins)
        has_tag = "active" in str(e.get("tags") or "").lower()
        return (0 if matched else 1, 0 if has_tag else 1, str(e.get("description") or "").lower())
    entries.sort(key=_sort_key)
    return entries


# ── storage ─────────────────────────────────────────────────────────────────

_READ_CACHE: dict[str, tuple[int, str]] = {}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read(path) -> dict:
    # mtime-cached: the status bar and the thinking spinner ask which model is
    # live many times a second, and that answer reads these files.
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return {}
    hit = _READ_CACHE.get(str(path))
    if hit and hit[0] == stamp:
        return json.loads(hit[1])
    if not path.is_file() or not paths.ensure_private_file(path):
        return {}
    try:
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    _READ_CACHE[str(path)] = (stamp, text)
    return data


def _read_store() -> dict:
    data = _read(paths.MODEL_PROVIDERS_FILE)
    providers = data.get("providers")
    if not isinstance(providers, dict):
        providers = {}
    if "activated" in data:
        activated = bool(data.get("activated"))
    else:
        # Backward compat: an existing v1 file with saved routes stays activated
        # so upgrading doesn't silently break configured direct routes.
        activated = bool(providers)
    return {
        "version": int(data.get("version") or 2),
        "activated": activated,
        "providers": providers,
    }


def _providers() -> dict:
    return _read_store()["providers"]


def _write_store(entries: dict, *, activated: Optional[bool] = None) -> None:
    if activated is None:
        activated = _read_store()["activated"]
    json_store.save_json_atomic(
        paths.MODEL_PROVIDERS_FILE,
        {"version": 2, "activated": bool(activated), "providers": entries},
        mode=0o600,
    )
    _READ_CACHE.pop(str(paths.MODEL_PROVIDERS_FILE), None)


def _write_keys(keys: dict) -> None:
    json_store.save_json_atomic(paths.MODEL_KEYS_FILE, keys, mode=0o600)
    _READ_CACHE.pop(str(paths.MODEL_KEYS_FILE), None)


def is_local_activated() -> bool:
    """True when the local activation master switch is ON."""
    return bool(_read_store()["activated"])


def set_local_activated(enabled: bool) -> bool:
    """Toggle the local activation master switch (mirrors PUT /api/keys/settings)."""
    store = _read_store()
    _write_store(store["providers"], activated=bool(enabled))
    return bool(enabled)


def normalize_url(value: str) -> str:
    raw = (value or "").strip().rstrip("/")
    parts = urlsplit(raw)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("provider URL must be an absolute http(s) URL")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ValueError("provider URL must not contain credentials, query or fragment")
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme != "https" and not local:
        # The key and every prompt travel this connection.
        raise ValueError("provider URL must be https (http only for localhost)")
    return urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip("/"), "", ""))


def _models_from_entry(entry: dict) -> list[dict]:
    """Build normalized model list from a v2 or legacy v1 provider entry."""
    raw_models = entry.get("models")
    if isinstance(raw_models, list):
        norm = normalize_models_list(raw_models)
        if norm is not None:
            return norm
    # Legacy v1 synthesis from `windows` and `model`
    windows = entry.get("windows") if isinstance(entry.get("windows"), dict) else {}
    default_model = str(entry.get("model") or "").strip()
    ids: list[str] = []
    if default_model:
        ids.append(default_model)
    for mid in sorted(windows):
        if mid not in ids:
            ids.append(mid)
    out: list[dict] = []
    for mid in ids[:MAX_LOCAL_MODELS]:
        if not is_valid_model_id(mid):
            continue
        try:
            win = int(windows.get(mid) or 0)
        except (TypeError, ValueError):
            win = 0
        caps, basis = classify_local_model(mid)
        out.append({
            "id": mid,
            "context_window": max(0, win),
            "caps": caps,
            "basis": basis,
            "enabled": True,
        })
    return out


def _source_from(slug: str, entry: dict) -> Optional[LocalSource]:
    if not isinstance(entry, dict):
        return None
    try:
        url = normalize_url(str(entry.get("baseUrl") or ""))
    except ValueError:
        return None
    preset = str(entry.get("preset") or "custom")
    spec = PRESETS.get(preset, PRESETS["custom"])
    label = str(entry.get("label") or "").strip() or (spec.label if preset != "custom" else slug)
    models = _models_from_entry(entry)
    default_model = str(entry.get("model") or "").strip()
    if not default_model and models:
        enabled = [m["id"] for m in models if m.get("enabled") is not False]
        default_model = enabled[0] if enabled else models[0]["id"]
    status = str(entry.get("status") or "active")
    if status not in ("active", "disabled", "invalid"):
        status = "active"
    auth = str(entry.get("auth") or "stored")
    key_hint = str(entry.get("keyHint") or "").strip()
    if not key_hint and auth == "stored":
        stored_key = str(_read(paths.MODEL_KEYS_FILE).get(slug) or "").strip()
        if len(stored_key) >= 4:
            key_hint = stored_key[-4:]
    return LocalSource(
        slug=slug,
        label=label,
        preset=preset,
        base_url=url,
        auth=auth,
        key_hint=key_hint,
        status=status,
        models=tuple(models),
        default_model=default_model,
        last_error=str(entry.get("lastError") or ""),
        last_checked_at=str(entry.get("lastCheckedAt") or ""),
        no_reasoning=tuple(str(x) for x in (entry.get("noReasoning") or [])),
    )


def list_local_sources() -> list[LocalSource]:
    out = [_source_from(slug, entry) for slug, entry in _providers().items()]
    return sorted((s for s in out if s is not None), key=lambda s: s.slug)


def get_local_source(slug: str) -> Optional[LocalSource]:
    return _source_from(slug, _providers().get(slug))


def get_local_overview() -> dict:
    """Return ActivatePage-shaped overview dict for local activation mode."""
    sources = list_local_sources()
    return {
        "mode": "local",
        "activated": is_local_activated(),
        "sources": [s.to_board_dict() for s in sources],
        "limits": {"sources": MAX_LOCAL_SOURCES, "models": MAX_LOCAL_MODELS},
    }


def _route_from(name: str, entry: dict, *, model_override: str = "") -> Optional[DirectRoute]:
    src = _source_from(name, entry)
    if src is None:
        return None
    model = str(model_override or src.default_model or "")
    win = 0
    for m in src.models:
        if m["id"] == model:
            win = int(m.get("context_window") or 0)
            break
    if not win:
        windows = entry.get("windows") if isinstance(entry.get("windows"), dict) else {}
        try:
            win = int(windows.get(model) or 0)
        except (TypeError, ValueError):
            win = 0
    return DirectRoute(
        name=name,
        preset=src.preset,
        base_url=src.base_url,
        model=model,
        auth=src.auth,
        context_window=max(0, win),
        reasoning_unsupported=model in src.no_reasoning,
    )


def list_routes() -> list[DirectRoute]:
    routes = [_route_from(name, entry) for name, entry in _providers().items()]
    return sorted((r for r in routes if r), key=lambda r: r.name)


def get_route(name: str, *, model_override: str = "") -> Optional[DirectRoute]:
    return _route_from(name, _providers().get(name), model_override=model_override)


def api_key(route: DirectRoute, *, interactive: bool = False) -> str:
    if route.auth.startswith("env:"):
        variable = route.auth[4:]
        return os.environ.get(variable, "").strip() if variable else ""
    if route.auth.startswith(VAULT_AUTH_PREFIX):
        cred_id = route.auth[len(VAULT_AUTH_PREFIX):]
        return resolve_vault_key(cred_id, interactive=interactive)
    keys = _read(paths.MODEL_KEYS_FILE)
    return str(keys.get(route.name) or "").strip()


def source_api_key(source: LocalSource, *, interactive: bool = False) -> str:
    route = DirectRoute(
        name=source.slug, preset=source.preset, base_url=source.base_url,
        model=source.default_model, auth=source.auth,
    )
    return api_key(route, interactive=interactive)


def key_preview(route: DirectRoute) -> str:
    if route.auth.startswith("env:"):
        return f"${route.auth[4:]}"
    if route.auth.startswith(VAULT_AUTH_PREFIX):
        cid = route.auth[len(VAULT_AUTH_PREFIX):]
        state = "unlocked" if cid in _VAULT_SESSION_KEYS else "vault"
        return f"/vault ({cid} · {state})"
    key = api_key(route)
    return f"{key[:3]}…{key[-4:]}" if len(key) > 10 else ("set" if key else "missing")


def source_auth_summary(source: LocalSource) -> str:
    if source.auth.startswith("env:"):
        return f"Env ${source.auth[4:]}"
    if source.auth.startswith(VAULT_AUTH_PREFIX):
        cid = source.auth[len(VAULT_AUTH_PREFIX):]
        hint = f" …{source.key_hint}" if source.key_hint else ""
        unlocked = " · unlocked" if cid in _VAULT_SESSION_KEYS else " · locked"
        return f"Laintas Vault ({cid}{hint}{unlocked})"
    hint = f"…{source.key_hint}" if source.key_hint else "set"
    return f"Local file 0600 ({hint})"


def validate_name(name: str) -> str:
    if not LEGACY_NAME_RE.fullmatch(name or ""):
        return "name must be 1-64 chars of letters, digits, . _ -"
    if name.lower() in RESERVED_NAMES:
        return f"{name!r} is reserved"
    return ""


def save_local_source(
    slug: str,
    *,
    label: str = "",
    preset: str = "custom",
    base_url: str = "",
    models: Optional[list[dict]] = None,
    default_model: str = "",
    key: str = "",
    key_env: str = "",
    vault_cred_id: str = "",
    key_hint: str = "",
    status: str = "active",
    last_error: str = "",
    last_checked_at: str = "",
) -> LocalSource:
    """Create or replace a local provider source."""
    problem = validate_name(slug)
    if problem:
        raise ValueError(problem)
    if preset not in PRESETS:
        preset = "custom"
    url = normalize_url(base_url or PRESETS[preset].base_url)
    if key_env and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
        raise ValueError("key variable must be a plain environment variable name")

    store = _read_store()
    entries = dict(store["providers"])
    if slug not in entries and len(entries) >= MAX_LOCAL_SOURCES:
        raise ValueError(f"At most {MAX_LOCAL_SOURCES} local providers can be saved")

    norm_models = normalize_models_list(models or []) or []
    if default_model and is_valid_model_id(default_model) and not any(m["id"] == default_model for m in norm_models):
        caps, basis = classify_local_model(default_model)
        norm_models.insert(0, {
            "id": default_model,
            "context_window": 0,
            "caps": caps,
            "basis": basis,
            "enabled": True,
        })
    if not default_model and norm_models:
        enabled = [m["id"] for m in norm_models if m.get("enabled") is not False]
        default_model = enabled[0] if enabled else norm_models[0]["id"]

    if vault_cred_id:
        auth = f"{VAULT_AUTH_PREFIX}{vault_cred_id}"
        hint = key_hint or (key[-4:] if len(key) >= 4 else "")
    elif key_env:
        auth = f"env:{key_env}"
        hint = ""
    else:
        auth = "stored"
        hint = key_hint or (key[-4:] if len(key) >= 4 else "")

    windows = {m["id"]: int(m["context_window"]) for m in norm_models if m.get("context_window")}
    clean_label = str(label or "").strip()[:120] or (PRESETS[preset].label if preset != "custom" else slug)
    prev = entries.get(slug) if isinstance(entries.get(slug), dict) else {}
    entries[slug] = {
        "preset": preset,
        "label": clean_label,
        "baseUrl": url,
        "model": default_model,
        "auth": auth,
        "keyHint": hint or str(prev.get("keyHint") or ""),
        "status": status if status in ("active", "disabled", "invalid") else "active",
        "models": norm_models,
        "windows": windows,
        "lastError": str(last_error or ""),
        "lastCheckedAt": last_checked_at or _utc_now(),
        "noReasoning": list(prev.get("noReasoning") or []),
    }

    keys = _read(paths.MODEL_KEYS_FILE)
    if key_env or vault_cred_id:
        keys.pop(slug, None)
    elif key:
        keys[slug] = key
    _write_keys(keys)
    _write_store(entries)
    return _source_from(slug, entries[slug])


def update_local_source(
    slug: str,
    *,
    label: Optional[str] = None,
    status: Optional[str] = None,
    models: Optional[list[dict]] = None,
    base_url: Optional[str] = None,
    key: Optional[str] = None,
    key_env: Optional[str] = None,
    vault_cred_id: Optional[str] = None,
    key_hint: Optional[str] = None,
    last_error: Optional[str] = None,
    last_checked_at: Optional[str] = None,
) -> LocalSource:
    """Patch fields on an existing local provider source."""
    store = _read_store()
    entries = dict(store["providers"])
    entry = entries.get(slug)
    if not isinstance(entry, dict):
        raise ValueError(f"Unknown local provider: {slug}")
    entry = dict(entry)
    old_url = str(entry.get("baseUrl") or "")

    if label is not None:
        clean = str(label).strip()[:120]
        if not clean:
            raise ValueError("label cannot be empty")
        entry["label"] = clean

    if status is not None:
        if status not in ("active", "disabled", "invalid"):
            raise ValueError("status must be active, disabled, or invalid")
        entry["status"] = status
        if status == "active" and last_error is None:
            entry["lastError"] = ""

    if models is not None:
        norm = normalize_models_list(models)
        if norm is None:
            raise ValueError(f"models must be a valid list of at most {MAX_LOCAL_MODELS} models")
        before = {m["id"]: m for m in _models_from_entry(entry)}
        for m in norm:
            old = before.get(m["id"])
            if old and old.get("caps") != m.get("caps"):
                m["basis"] = "person"
        entry["models"] = norm
        entry["windows"] = {m["id"]: int(m["context_window"]) for m in norm if m.get("context_window")}
        cur_default = str(entry.get("model") or "")
        if not cur_default or not any(m["id"] == cur_default and m.get("enabled") is not False for m in norm):
            enabled = [m["id"] for m in norm if m.get("enabled") is not False]
            entry["model"] = enabled[0] if enabled else (norm[0]["id"] if norm else "")

    new_url = normalize_url(base_url) if base_url is not None else None
    replacing_key = (key is not None) or (key_env is not None) or (vault_cred_id is not None)
    if new_url is not None and new_url != old_url and not replacing_key:
        raise ValueError("Changing the Base URL requires entering or picking the API key again")

    if new_url is not None:
        entry["baseUrl"] = new_url

    keys = _read(paths.MODEL_KEYS_FILE)
    keys_dirty = False
    if vault_cred_id is not None:
        entry["auth"] = f"{VAULT_AUTH_PREFIX}{vault_cred_id}"
        if key_hint is not None:
            entry["keyHint"] = key_hint
        elif key:
            entry["keyHint"] = key[-4:]
        if keys.pop(slug, None) is not None:
            keys_dirty = True
    elif key_env is not None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key_env):
            raise ValueError("key variable must be a plain environment variable name")
        entry["auth"] = f"env:{key_env}"
        entry["keyHint"] = ""
        if keys.pop(slug, None) is not None:
            keys_dirty = True
    elif key is not None:
        clean_key = str(key).strip()
        if not clean_key:
            raise ValueError("API key cannot be empty")
        entry["auth"] = "stored"
        entry["keyHint"] = clean_key[-4:] if len(clean_key) >= 4 else ""
        keys[slug] = clean_key
        keys_dirty = True

    if last_error is not None:
        entry["lastError"] = str(last_error)[:300]
    if last_checked_at is not None:
        entry["lastCheckedAt"] = str(last_checked_at)

    if keys_dirty:
        _write_keys(keys)
    entries[slug] = entry
    _write_store(entries)
    return _source_from(slug, entry)


def migrate_local_key_to_vault(slug: str, vault) -> tuple[bool, str]:
    """Move a local provider's plaintext key from model_keys.json into encrypted /vault."""
    src = get_local_source(slug)
    if src is None:
        return False, f"Provider '{slug}' not found."
    if src.auth.startswith(VAULT_AUTH_PREFIX):
        return False, f"'{src.label}' is already stored in /vault."
    if src.auth.startswith("env:"):
        return False, f"'{src.label}' reads its key from environment variable ${src.auth[4:]}."
    raw_key = source_api_key(src, interactive=False)
    if not raw_key:
        return False, f"No stored local key found for '{src.label}'."
    cred_id = save_key_to_vault(vault, src.label, src.base_url, raw_key)
    update_local_source(
        slug,
        vault_cred_id=cred_id,
        key_hint=raw_key[-4:] if len(raw_key) >= 4 else "",
    )
    return True, f"Moved '{src.label}' key into encrypted /vault ({cred_id}) and scrubbed model_keys.json."


def save_route(name: str, preset: str, base_url: str, model: str,
               key: str = "", key_env: str = "",
               windows: Optional[dict] = None) -> DirectRoute:
    """Backward-compatible wrapper around `save_local_source`."""
    problem = validate_name(name)
    if problem:
        raise ValueError(problem)
    if preset not in PRESETS:
        raise ValueError(f"unknown preset: {preset}")
    url = normalize_url(base_url or PRESETS[preset].base_url)
    models_draft: list[dict] = []
    win_map = {k: int(v) for k, v in (windows or {}).items() if isinstance(v, int) and v >= 0}
    seen: set[str] = set()
    if model:
        caps, basis = classify_local_model(model)
        models_draft.append({
            "id": model,
            "context_window": max(0, int(win_map.get(model) or 0)),
            "caps": caps,
            "basis": basis,
            "enabled": True,
        })
        seen.add(model)
    for mid, w in sorted(win_map.items()):
        if mid not in seen and is_valid_model_id(mid):
            caps, basis = classify_local_model(mid)
            models_draft.append({
                "id": mid,
                "context_window": max(0, int(w)),
                "caps": caps,
                "basis": basis,
                "enabled": True,
            })
            seen.add(mid)
    save_local_source(
        name,
        label=PRESETS[preset].label if preset != "custom" else name,
        preset=preset,
        base_url=url,
        models=models_draft,
        default_model=model,
        key=key,
        key_env=key_env,
    )
    return get_route(name)


def set_route_model(name: str, model: str = "", window: int = 0) -> None:
    """Change a route's default model and/or record the context window for it."""
    store = _read_store()
    entries = dict(store["providers"])
    if name not in entries:
        raise ValueError(f"unknown model route: {name}")
    entry = dict(entries[name])
    if model:
        entry["model"] = model
    target = entry.get("model") or model
    models = _models_from_entry(entry)
    found = False
    for m in models:
        if m["id"] == target:
            if window > 0:
                m["context_window"] = int(window)
            found = True
            break
    if not found and target and is_valid_model_id(target):
        caps, basis = classify_local_model(target)
        models.append({
            "id": target,
            "context_window": int(window) if window > 0 else 0,
            "caps": caps,
            "basis": basis,
            "enabled": True,
        })
    entry["models"] = models
    if window > 0 and target:
        windows = dict(entry.get("windows") or {})
        windows[target] = int(window)
        entry["windows"] = windows
    entries[name] = entry
    _write_store(entries)


def mark_reasoning_unsupported(name: str, model: str) -> None:
    store = _read_store()
    entries = dict(store["providers"])
    entry = entries.get(name)
    if not isinstance(entry, dict):
        return
    entry = dict(entry)
    refused = list(entry.get("noReasoning") or [])
    if model not in refused:
        entry["noReasoning"] = refused + [model]
        entries[name] = entry
        _write_store(entries)


def remove_route(name: str) -> bool:
    store = _read_store()
    entries = dict(store["providers"])
    if entries.pop(name, None) is None:
        return False
    _write_store(entries)
    keys = _read(paths.MODEL_KEYS_FILE)
    if keys.pop(name, None) is not None:
        _write_keys(keys)
    if selected_name() == name:
        select(DEFAULT_ROUTE)
    return True


def list_active_local_models() -> list[dict]:
    """Return selectable `/model` rows for enabled local chat models.

    Returns an empty list when the local activation master switch is OFF
    (matching ActivatePage's master-switch semantics).
    """
    if not is_local_activated():
        return []
    out: list[dict] = []
    for src in list_local_sources():
        if src.status != "active":
            continue
        blocked = policy_refusal_for_source(src)
        for m in src.models:
            if m.get("enabled") is False:
                continue
            caps = m.get("caps") or []
            if "chat" not in caps:
                continue
            full_id = format_local_model_id(src.slug, m["id"])
            out.append({
                "id": full_id,
                "name": m["id"],
                "model_id": m["id"],
                "slug": src.slug,
                "provider": "local-keys",
                "supply": f"Activated · Local ({src.label})",
                "description": f"Local key · {src.label}" + (f" · {blocked}" if blocked else ""),
                "tier": "",
                "context_window": int(m.get("context_window") or 0),
                "blocked": blocked,
            })
    return out


# ── policy ──────────────────────────────────────────────────────────────────

def _host_allowed(host: str, patterns: list) -> bool:
    for pattern in patterns:
        pattern = str(pattern or "").strip().lower()
        if not pattern:
            continue
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]):
                return True
        elif host == pattern:
            return True
    return False


def policy_refusal(route: DirectRoute, config: Optional[dict] = None) -> str:
    """Why the policy in force forbids *route*, or "" when it may be used."""
    if config is None:
        try:
            import policy
            config = policy.get_config()
        except Exception:
            config = {}
    config = config or {}
    source = "organisation policy" if config.get("_org_policy") else "policy"
    if str(config.get("directModel", "allow")).lower() == "deny":
        return f"{source} forbids direct model routes (directModel: deny)"
    hosts = config.get("directModelHosts")
    if isinstance(hosts, list) and not _host_allowed(route.host, hosts):
        return f"{source} does not allow {route.host} (directModelHosts)"
    return ""


def policy_refusal_for_source(source: LocalSource, config: Optional[dict] = None) -> str:
    route = DirectRoute(
        name=source.slug, preset=source.preset,
        base_url=source.base_url, model=source.default_model, auth=source.auth,
    )
    return policy_refusal(route, config=config)


# ── selection & resolution ──────────────────────────────────────────────────

def selected_name() -> str:
    override = os.environ.get(ENV_OVERRIDE, "").strip()
    if override:
        return override
    return str(terminal_preferences.get(PREF_KEY, "") or DEFAULT_ROUTE)


def select(name: str) -> None:
    if name == DEFAULT_ROUTE:
        terminal_preferences.delete(PREF_KEY)
    else:
        terminal_preferences.set_value(PREF_KEY, name)


def resolve(
    selected_model: str = "",
    *,
    interactive_vault: bool = True,
) -> tuple[Optional[DirectRoute], str]:
    """``(route, note)`` for the current call.

    Supports two forms:
      1. Explicit local model selection: ``local/<slug>/<model>`` (from `/model`
         or `/active`). Respects the local activation master switch, provider
         status, per-model enable toggle, policy, and Vault/env/file key.
      2. Explicit env/legacy route override: ``LAINTAS_MODEL_ROUTE`` (`--route`)
         or legacy terminal preference.

    ``route`` is None when the backend serves the model. ``note`` explains a
    selection that could not be honoured; the caller refuses the turn rather
    than silently falling back to the backend.
    """
    parsed = parse_local_model_id(selected_model)
    if parsed is not None:
        slug, model_id = parsed
        if not is_local_activated():
            return None, "Local activation is switched off — open /active to turn it on, or use /model reset"
        src = get_local_source(slug)
        if src is None:
            return None, f"local provider {slug!r} is not configured (open /active)"
        if src.status != "active":
            return None, f"local provider {src.label!r} is {src.status} (open /active)"
        model_entry = next((m for m in src.models if m["id"] == model_id), None)
        if model_entry is not None and model_entry.get("enabled") is False:
            return None, f"model {model_id!r} is disabled under {src.label!r} (open /active)"
        route = get_route(slug, model_override=model_id)
        if route is None:
            return None, f"local provider {slug!r} has an invalid configuration (open /active)"
        refusal = policy_refusal(route)
        if refusal:
            return None, f"local provider {slug!r} is blocked: {refusal}"
        resolved_key = api_key(route, interactive=interactive_vault)
        if not resolved_key:
            if route.auth.startswith(VAULT_AUTH_PREFIX):
                return None, f"local provider {src.label!r} key is in locked /vault — open /active or /vault to unlock"
            return None, f"local provider {src.label!r} has no API key ({key_preview(route)})"
        return route, ""

    name = selected_name()
    if name == DEFAULT_ROUTE:
        return None, ""
    route = get_route(name)
    if route is None:
        return None, f"model route {name!r} is not configured (open /active)"
    if not route.model:
        return None, f"model route {name!r} has no model (open /active)"
    refusal = policy_refusal(route)
    if refusal:
        return None, f"model route {name!r} is blocked: {refusal}"
    resolved_key = api_key(route, interactive=interactive_vault)
    if not resolved_key:
        if route.auth.startswith(VAULT_AUTH_PREFIX):
            return None, f"model route {name!r} key is in locked /vault — open /active or /vault to unlock"
        return None, f"model route {name!r} has no API key ({key_preview(route)})"
    return route, ""


def active_model(selected_model: str = "") -> str:
    """The model a direct route will call, or "" when the backend serves it.

    Cheap (cached reads, no policy evaluation or Vault prompting) because the
    status bar and the window bookkeeping key on it.
    """
    parsed = parse_local_model_id(selected_model)
    if parsed is not None:
        return parsed[1]
    name = selected_name()
    if name == DEFAULT_ROUTE:
        return ""
    route = get_route(name)
    return route.model if route else ""


# ── wire ────────────────────────────────────────────────────────────────────

GEAR_TO_EFFORT = {"none": "minimal", "low": "low", "medium": "medium",
                  "high": "high", "max": "high"}

_MESSAGE_KEYS = ("role", "content", "name", "tool_calls", "tool_call_id")


def _clean_message(message: dict) -> dict:
    return {k: message[k] for k in _MESSAGE_KEYS if k in message}


def _messages(payload: dict) -> list:
    if payload.get("messages"):
        thread = [_clean_message(m) for m in payload["messages"] if isinstance(m, dict)]
    else:
        thread = [_clean_message(m) for m in (payload.get("history") or [])
                  if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
        if payload.get("message"):
            thread.append({"role": "user", "content": str(payload["message"])})
    system = str(payload.get("systemPrompt") or "")
    if system and not (thread and thread[0].get("role") == "system"):
        thread.insert(0, {"role": "system", "content": system})
    return thread


def build_request(route: DirectRoute, payload: dict) -> tuple[str, dict, dict]:
    """Translate a gateway `/api/chat/stream` payload into a provider request."""
    spec = route.spec
    body: dict = {"model": route.model, "messages": _messages(payload), "stream": True}
    if payload.get("maxTokens"):
        body[spec.max_tokens_param] = int(payload["maxTokens"])
    effort = GEAR_TO_EFFORT.get(str(payload.get("reasoningEffort") or "").lower())
    if effort and not route.reasoning_unsupported:
        body["reasoning_effort"] = effort
    if payload.get("tools"):
        body["tools"] = payload["tools"]
        body["tool_choice"] = payload.get("tool_choice") or "auto"
    if spec.stream_usage:
        body["stream_options"] = {"include_usage": True}
    headers = {"Content-Type": "application/json",
               "Authorization": f"Bearer {api_key(route)}"}
    return f"{route.base_url}/chat/completions", body, headers


def usage_billing(usage: dict) -> dict:
    """An OpenAI `usage` block in the shape the gateway's `_billing` event has."""
    details = usage.get("prompt_tokens_details") or {}
    out_details = usage.get("completion_tokens_details") or {}
    return {
        "promptTokens": int(usage.get("prompt_tokens") or 0),
        "completionTokens": int(usage.get("completion_tokens") or 0),
        "cachedPromptTokens": int(details.get("cached_tokens") or 0),
        "reasoningTokens": int(out_details.get("reasoning_tokens") or 0),
        "costCents": 0,
        "billingDomain": "direct",
        "official": False,
    }


def error_message(body) -> str:
    """Providers nest the reason: ``{"error": {"message": ...}}``."""
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or err)
        if err:
            return str(err)
        return str(body.get("message") or body.get("detail") or "")
    return ""


def fetch_models(base_url: str, key: str, timeout: float = 20.0) -> list[str]:
    """`GET /models` — proves the key works and lists what it can call."""
    return sorted(fetch_catalog(base_url, key, timeout))


def _window_of(item: dict) -> int:
    for field in ("context_length", "context_window", "max_model_len", "max_context_length"):
        try:
            value = int(item.get(field) or 0)
        except (TypeError, ValueError):
            value = 0
        if value > 0:
            return value
    return 0


def fetch_catalog(base_url: str, key: str, timeout: float = 20.0) -> dict:
    """``{model id: context window or 0}`` from `GET /models`."""
    import requests
    response = requests.get(f"{normalize_url(base_url)}/models",
                            headers={"Authorization": f"Bearer {key}"},
                            timeout=timeout, allow_redirects=False)
    if response.status_code != 200:
        try:
            reason = error_message(response.json())
        except ValueError:
            reason = response.text[:200]
        raise RuntimeError(f"HTTP {response.status_code}: {reason or 'request refused'}")
    data = response.json().get("data") or []
    return {str(item["id"]): _window_of(item) for item in data
            if isinstance(item, dict) and item.get("id")}


def verify_local_provider(
    base_url: str,
    key: str,
    *,
    test_model: str = "",
    timeout: float = 20.0,
) -> list[dict]:
    """Verify a local provider key live and return classified model dicts.

    Tries `GET /models` first; if the provider returns no list (or 404/405) and
    *test_model* was supplied, falls back to a minimal 1-token chat probe.
    """
    import requests
    norm = normalize_url(base_url)
    catalog_err: Optional[Exception] = None
    catalog: dict[str, int] = {}
    try:
        catalog = fetch_catalog(norm, key, timeout=timeout)
    except Exception as exc:
        catalog_err = exc

    if catalog:
        out: list[dict] = []
        for mid in sorted(catalog)[:MAX_LOCAL_MODELS]:
            if not is_valid_model_id(mid):
                continue
            caps, basis = classify_local_model(mid)
            out.append({
                "id": mid,
                "context_window": int(catalog[mid] or 0),
                "caps": caps,
                "basis": basis,
                "enabled": True,
            })
        if test_model and is_valid_model_id(test_model) and not any(m["id"] == test_model for m in out):
            caps, basis = classify_local_model(test_model)
            out.insert(0, {
                "id": test_model,
                "context_window": 0,
                "caps": caps,
                "basis": basis,
                "enabled": True,
            })
        return out

    # If /models returned 200 with empty list OR failed with 404/405 and test_model given, probe it.
    if test_model and is_valid_model_id(test_model):
        resp = requests.post(
            f"{norm}/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={"model": test_model, "messages": [{"role": "user", "content": "hi"}], "max_tokens": 1},
            timeout=timeout,
            allow_redirects=False,
        )
        if 200 <= resp.status_code < 300:
            caps, basis = classify_local_model(test_model)
            return [{
                "id": test_model,
                "context_window": 0,
                "caps": caps,
                "basis": basis,
                "enabled": True,
            }]
        try:
            reason = error_message(resp.json())
        except ValueError:
            reason = resp.text[:200]
        raise RuntimeError(f"HTTP {resp.status_code}: {reason or 'test model refused'}")

    if catalog_err is not None:
        raise catalog_err
    return []


def check_and_sync_local_source(slug: str, *, key_override: str = "", timeout: float = 20.0) -> dict:
    """Re-verify a saved local provider and merge newly discovered models (never drops edits)."""
    src = get_local_source(slug)
    if src is None:
        raise ValueError(f"Unknown local provider: {slug}")
    key = key_override or source_api_key(src, interactive=False)
    if not key:
        raise RuntimeError(f"API key unavailable ({source_auth_summary(src)})")
    test_model = src.default_model or (src.models[0]["id"] if src.models else "")
    try:
        discovered = verify_local_provider(src.base_url, key, test_model=test_model, timeout=timeout)
    except Exception as exc:
        msg = str(exc)[:300]
        rejected = ("HTTP 401" in msg) or ("HTTP 403" in msg)
        updated = update_local_source(
            slug,
            status="invalid" if (rejected and src.status == "active") else src.status,
            last_error=msg,
            last_checked_at=_utc_now(),
        )
        return {"ok": False, "added": 0, "error": msg, "source": updated}

    existing = [dict(m) for m in src.models]
    known = {m["id"] for m in existing}
    room = max(0, MAX_LOCAL_MODELS - len(existing))
    added = [m for m in discovered if m["id"] not in known][:room]
    merged = existing + added
    next_status = "active" if src.status == "invalid" else src.status
    updated = update_local_source(
        slug,
        status=next_status,
        models=merged,
        last_error="",
        last_checked_at=_utc_now(),
    )
    return {"ok": True, "added": len(added), "error": "", "source": updated}
