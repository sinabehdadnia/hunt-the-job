"""Local OAuth 2.0 / PKCE flows and secure token storage (`0600`) for cloud LLM providers.

Supports:
  - OpenRouter 1-click OAuth PKCE (`openrouter.ai/auth` -> `POST /api/v1/auth/keys`)
  - Google Cloud Vertex AI OAuth 2.0 loopback flow (with automatic refresh) + ADC detection
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from src.llm.core import ProviderError, get_prefs_path, load_prefs

OPENROUTER_AUTH_URL = "https://openrouter.ai/auth"
OPENROUTER_KEYS_URL = "https://openrouter.ai/api/v1/auth/keys"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_SCOPE = "https://www.googleapis.com/auth/cloud-platform"

_PKCE_TTL_S = 600
_oauth_lock = threading.Lock()
_pending_openrouter: dict[str, dict] = {}
_pending_google: dict[str, dict] = {}


def _token_store_path() -> Path:
    return get_prefs_path().parent / ".oauth_tokens.json"


def _read_store() -> dict:
    path = _token_store_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_store(data: dict) -> None:
    path = _token_store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    payload = json.dumps(data, indent=2)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(payload)
    finally:
        if tmp.exists():
            os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _prune_expired(bucket: dict[str, dict]) -> None:
    now = time.monotonic()
    stale = [k for k, v in bucket.items() if now - v.get("created", 0.0) > _PKCE_TTL_S]
    for k in stale:
        bucket.pop(k, None)


# ---------------------------------------------------------------------------
# OpenRouter OAuth PKCE
# ---------------------------------------------------------------------------


def start_openrouter_oauth(callback_url: str) -> dict:
    """Create a PKCE challenge and return the OpenRouter authorization URL."""
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(24)
    sep = "&" if "?" in callback_url else "?"
    cb_with_state = f"{callback_url}{sep}state={urllib.parse.quote(state, safe='')}"
    with _oauth_lock:
        _prune_expired(_pending_openrouter)
        _pending_openrouter[state] = {
            "verifier": verifier,
            "callback_url": cb_with_state,
            "created": time.monotonic(),
        }
    params = urllib.parse.urlencode({
        "callback_url": cb_with_state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return {"auth_url": f"{OPENROUTER_AUTH_URL}?{params}", "state": state}


def _exchange_openrouter_code(code: str, verifier: str) -> dict:
    body = json.dumps({
        "code": code,
        "code_verifier": verifier,
        "code_challenge_method": "S256",
    }).encode("utf-8")
    req = urllib.request.Request(
        OPENROUTER_KEYS_URL,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def complete_openrouter_oauth(code: str, state: str | None = None) -> dict:
    """Exchange an OpenRouter PKCE code for a user API key and store it with `0600` permissions."""
    clean_code = (code or "").strip()
    if not clean_code:
        raise ProviderError("OpenRouter OAuth callback did not include an authorization code.")
    with _oauth_lock:
        _prune_expired(_pending_openrouter)
        session = _pending_openrouter.pop(state, None) if state else None
        if session is None and len(_pending_openrouter) == 1:
            _, session = _pending_openrouter.popitem()
    if not session:
        raise ProviderError("OpenRouter OAuth session expired or invalid; please start sign-in again.")
    try:
        payload = _exchange_openrouter_code(clean_code, session["verifier"])
    except urllib.error.HTTPError as e:
        raise ProviderError(f"OpenRouter key exchange failed (HTTP {e.code}).") from None
    except Exception as e:
        raise ProviderError(f"OpenRouter key exchange failed: {e}") from e
    api_key = str((payload or {}).get("key") or "").strip()
    if not api_key:
        raise ProviderError("OpenRouter key exchange returned no API key.")
    with _oauth_lock:
        store = _read_store()
        store["openrouter"] = {"api_key": api_key, "connected_at": int(time.time())}
        _write_store(store)
    return {"ok": True, "provider": "openrouter"}


def get_openrouter_api_key(llm_cfg: dict | None = None) -> str:
    """Resolve OpenRouter API key: OAuth token store -> preferences.yaml -> OPENROUTER_API_KEY."""
    with _oauth_lock:
        oauth_key = str((_read_store().get("openrouter") or {}).get("api_key") or "").strip()
    if oauth_key:
        return oauth_key
    cfg = load_prefs().get("llm", {}) if llm_cfg is None else llm_cfg
    cfg_key = str((cfg.get("openrouter") or {}).get("api_key") or "").strip()
    if cfg_key:
        return cfg_key
    return os.environ.get("OPENROUTER_API_KEY", "").strip()


def openrouter_auth_status(llm_cfg: dict | None = None) -> dict:
    with _oauth_lock:
        has_oauth = bool(str((_read_store().get("openrouter") or {}).get("api_key") or "").strip())
    if has_oauth:
        return {"connected": True, "method": "oauth"}
    cfg = load_prefs().get("llm", {}) if llm_cfg is None else llm_cfg
    if str((cfg.get("openrouter") or {}).get("api_key") or "").strip():
        return {"connected": True, "method": "api_key"}
    if os.environ.get("OPENROUTER_API_KEY", "").strip():
        return {"connected": True, "method": "env"}
    return {"connected": False, "method": "none"}


def disconnect_openrouter() -> dict:
    with _oauth_lock:
        store = _read_store()
        removed = store.pop("openrouter", None) is not None
        if removed:
            _write_store(store)
    return {"ok": True, "provider": "openrouter", "disconnected": removed}


# ---------------------------------------------------------------------------
# Google Cloud Vertex AI OAuth + ADC
# ---------------------------------------------------------------------------


def _google_client_config(llm_cfg: dict | None = None) -> tuple[str, str]:
    cfg = load_prefs().get("llm", {}) if llm_cfg is None else llm_cfg
    vblock = cfg.get("vertex") or {}
    client_id = str(vblock.get("oauth_client_id") or os.environ.get("GOOGLE_OAUTH_CLIENT_ID") or "").strip()
    client_secret = str(vblock.get("oauth_client_secret") or os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET") or "").strip()
    return client_id, client_secret


def start_google_oauth(callback_url: str, llm_cfg: dict | None = None) -> dict:
    """Create a Google OAuth 2.0 PKCE loopback authorization URL for Vertex AI."""
    client_id, client_secret = _google_client_config(llm_cfg)
    if not client_id:
        raise ProviderError(
            "Configure a Google Desktop OAuth Client ID (in Settings -> Vertex AI or GOOGLE_OAUTH_CLIENT_ID), "
            "or authenticate via `gcloud auth application-default login`."
        )
    verifier, challenge = _pkce_pair()
    state = secrets.token_urlsafe(24)
    with _oauth_lock:
        _prune_expired(_pending_google)
        _pending_google[state] = {
            "verifier": verifier,
            "callback_url": callback_url,
            "client_id": client_id,
            "client_secret": client_secret,
            "created": time.monotonic(),
        }
    params = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": callback_url,
        "response_type": "code",
        "scope": GOOGLE_SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return {"auth_url": f"{GOOGLE_AUTH_URL}?{params}", "state": state}


def _post_google_token(form: dict[str, str]) -> dict:
    body = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        GOOGLE_TOKEN_URL,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.load(resp)


def complete_google_oauth(code: str, state: str, llm_cfg: dict | None = None) -> dict:
    """Exchange Google OAuth authorization code for access + refresh tokens (`0600` storage)."""
    del llm_cfg
    clean_code = (code or "").strip()
    if not clean_code:
        raise ProviderError("Google OAuth callback did not include an authorization code.")
    with _oauth_lock:
        _prune_expired(_pending_google)
        session = _pending_google.pop(state, None)
    if not session:
        raise ProviderError("Google OAuth session expired or invalid; please try signing in again.")
    form = {
        "client_id": session["client_id"],
        "code": clean_code,
        "code_verifier": session["verifier"],
        "grant_type": "authorization_code",
        "redirect_uri": session["callback_url"],
    }
    if session.get("client_secret"):
        form["client_secret"] = session["client_secret"]
    try:
        payload = _post_google_token(form)
    except urllib.error.HTTPError as e:
        raise ProviderError(f"Google OAuth token exchange failed (HTTP {e.code}).") from None
    except Exception as e:
        raise ProviderError(f"Google OAuth token exchange failed: {e}") from e
    access = str((payload or {}).get("access_token") or "").strip()
    if not access:
        raise ProviderError("Google OAuth did not return an access token.")
    expires_in = int((payload or {}).get("expires_in") or 3600)
    rec = {
        "access_token": access,
        "refresh_token": str((payload or {}).get("refresh_token") or "").strip(),
        "expires_at": int(time.time()) + max(60, expires_in),
        "client_id": session["client_id"],
        "client_secret": session.get("client_secret", ""),
        "connected_at": int(time.time()),
    }
    with _oauth_lock:
        store = _read_store()
        store["google"] = rec
        _write_store(store)
    return {"ok": True, "provider": "vertex"}


def _refresh_google_oauth_token(rec: dict) -> str | None:
    refresh_tok = str(rec.get("refresh_token") or "").strip()
    client_id = str(rec.get("client_id") or "").strip()
    if not refresh_tok or not client_id:
        return None
    form = {
        "client_id": client_id,
        "refresh_token": refresh_tok,
        "grant_type": "refresh_token",
    }
    if rec.get("client_secret"):
        form["client_secret"] = str(rec["client_secret"])
    try:
        payload = _post_google_token(form)
    except Exception:
        return None
    access = str((payload or {}).get("access_token") or "").strip()
    if not access:
        return None
    expires_in = int((payload or {}).get("expires_in") or 3600)
    with _oauth_lock:
        store = _read_store()
        updated = dict(store.get("google") or rec)
        updated["access_token"] = access
        updated["expires_at"] = int(time.time()) + max(60, expires_in)
        store["google"] = updated
        _write_store(store)
    return access


def _configured_google_project(llm_cfg: dict | None = None) -> str:
    cfg = load_prefs().get("llm", {}) if llm_cfg is None else llm_cfg
    return str((cfg.get("vertex") or {}).get("project_id") or os.environ.get("GOOGLE_CLOUD_PROJECT") or "").strip()


def _adc_credentials() -> tuple[str | None, str]:
    """Best-effort Google Application Default Credentials lookup."""
    try:
        import google.auth
        from google.auth.transport.requests import Request

        credentials, default_project = google.auth.default(scopes=[GOOGLE_SCOPE])
        if not credentials.valid:
            credentials.refresh(Request())
        token = str(credentials.token or "").strip() or None
        return token, str(default_project or "").strip()
    except Exception:
        return None, ""


def get_google_credentials(llm_cfg: dict | None = None) -> tuple[str, str]:
    """Return `(access_token, project_id)` from stored Google OAuth (with refresh) or ADC."""
    project = _configured_google_project(llm_cfg)
    with _oauth_lock:
        rec = dict(_read_store().get("google") or {})
    if rec.get("access_token"):
        now = int(time.time())
        if int(rec.get("expires_at") or 0) > now + 60:
            return str(rec["access_token"]), project
        refreshed = _refresh_google_oauth_token(rec)
        if refreshed:
            return refreshed, project

    adc_token, adc_project = _adc_credentials()
    if adc_token:
        return adc_token, project or adc_project
    raise ProviderError(
        "Google Cloud authentication required. Sign in with Google in Settings or run "
        "`gcloud auth application-default login`."
    )


def _local_adc_file() -> Path | None:
    env_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p
    default_adc = Path.home() / ".config" / "gcloud" / "application_default_credentials.json"
    return default_adc if default_adc.is_file() else None


def google_auth_status(llm_cfg: dict | None = None) -> dict:
    """Inspect Google OAuth & local ADC status instantly without network metadata-server probes."""
    project = _configured_google_project(llm_cfg)
    client_id, _ = _google_client_config(llm_cfg)
    with _oauth_lock:
        rec = dict(_read_store().get("google") or {})
    if rec.get("access_token"):
        return {
            "connected": True,
            "method": "oauth",
            "project_id": project,
            "oauth_configured": bool(client_id),
        }
    adc_file = _local_adc_file()
    if adc_file is not None:
        adc_proj = ""
        try:
            adc_data = json.loads(adc_file.read_text(encoding="utf-8"))
            adc_proj = str(adc_data.get("quota_project_id") or adc_data.get("project_id") or "").strip()
        except Exception:
            pass
        return {
            "connected": True,
            "method": "adc",
            "project_id": project or adc_proj,
            "oauth_configured": bool(client_id),
        }
    return {
        "connected": False,
        "method": "none",
        "project_id": project,
        "oauth_configured": bool(client_id),
    }


def disconnect_google() -> dict:
    with _oauth_lock:
        store = _read_store()
        removed = store.pop("google", None) is not None
        if removed:
            _write_store(store)
    return {"ok": True, "provider": "vertex", "disconnected": removed}


def oauth_status(llm_cfg: dict | None = None) -> dict:
    return {
        "openrouter": openrouter_auth_status(llm_cfg),
        "vertex": google_auth_status(llm_cfg),
    }
