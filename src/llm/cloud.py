"""Cloud LLM providers (`vertex` and `openrouter`) with 100% dynamic live model discovery."""

from __future__ import annotations

import contextlib
import http.client
import json
import re
import urllib.error
import urllib.request

from src.llm.core import (
    Cancelled,
    ProviderError,
    current_model_override,
    get_json,
    is_cancelled,
    post_json,
    strip_thinking,
)
from src.llm.oauth import get_google_credentials, get_openrouter_api_key

VERTEX_DEFAULT_PUBLISHERS = ("google", "anthropic", "deepseek-ai", "meta", "qwen", "mistralai")
VERTEX_DEFAULT_MAX_TOKENS = 65535
OPENROUTER_DEFAULT_BASE_URL = "https://openrouter.ai/api/v1"
OPENROUTER_DEFAULT_MAX_TOKENS = 16384

_NON_CHAT_RE = re.compile(
    r"(?:^|[-_/])(embedding|textembedding|multimodalembedding|imagen|veo|tts|audio|live|chirp|medlm|gecko|translate|whisper|dall-e|flux|stable-diffusion|midjourney)(?:$|[-_/.])",
    re.I,
)

_cloud_model_cache: dict[str, list[dict]] = {}


def reset_cloud_cache() -> None:
    _cloud_model_cache.clear()


# ---------------------------------------------------------------------------
# Google Cloud Vertex AI (100% Dynamic Live Discovery + Model-Agnostic Chat)
# ---------------------------------------------------------------------------


def normalize_vertex_model(model: str) -> str:
    m = (model or "").strip()
    if not re.fullmatch(r"[a-z0-9-]+/[a-z0-9._:-]+", m, re.I):
        raise ProviderError(
            f"Unsupported Vertex model: {model!r} (expected '<publisher>/<model>', e.g. '<publisher>/<model-id>')."
        )
    return m


def _extract_vertex_max_output(item: dict) -> int | None:
    for key in ("outputTokenLimit", "maxOutputTokens", "max_output_tokens"):
        val = item.get(key)
        if isinstance(val, int) and val > 0:
            return val
    return None


def discover_vertex_models(llm_cfg: dict) -> dict:
    """Fetch available chat models live from Vertex AI publisher endpoints (zero hardcoded catalog)."""
    try:
        token, project = get_google_credentials(llm_cfg)
    except ProviderError:
        return {
            "models": [],
            "auth_required": True,
            "auth_message": "Sign in with Google to load available Vertex models",
        }
    if not project:
        return {
            "models": [],
            "auth_required": True,
            "auth_message": "Set your Google Cloud Project ID in Settings to load Vertex models",
        }

    vblock = llm_cfg.get("vertex") or {}
    publishers = tuple(vblock.get("publishers") or VERTEX_DEFAULT_PUBLISHERS)
    headers = {"Authorization": f"Bearer {token}", "x-goog-user-project": project}
    found: list[dict] = []
    seen: set[str] = set()

    for pub in publishers:
        url = f"https://aiplatform.googleapis.com/v1beta1/publishers/{pub}/models?pageSize=100"
        try:
            data = get_json(url, timeout=6, headers=headers)
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        for item in data.get("publisherModels") or []:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "")
            m = re.search(rf"publishers/{re.escape(pub)}/models/([a-z0-9._:-]+)$", name, re.I)
            if not m:
                continue
            model_slug = m.group(1)
            if _NON_CHAT_RE.search(model_slug):
                continue
            full_id = f"{pub}/{model_slug}"
            if full_id in seen:
                continue
            seen.add(full_id)
            rec: dict = {"id": full_id, "publisher": pub, "source": "available", "running": False}
            if item.get("displayName"):
                rec["name"] = str(item["displayName"])
            max_out = _extract_vertex_max_output(item)
            if max_out:
                rec["max_output_tokens"] = max_out
            found.append(rec)

    _cloud_model_cache["vertex"] = found
    return {"models": found, "auth_required": False, "auth_message": ""}


def _vertex_model_ceiling(model: str) -> int:
    for item in _cloud_model_cache.get("vertex") or []:
        if item.get("id") == model and isinstance(item.get("max_output_tokens"), int):
            return int(item["max_output_tokens"])
    return VERTEX_DEFAULT_MAX_TOKENS


def complete_vertex(
    system_prompt: str,
    user_prompt: str,
    llm_cfg: dict,
    task: str | None,
    temperature: float | None,
    json_mode: bool,
    max_tokens: int | None,
    reasoning: str | None,
) -> str:
    del task
    vblock = llm_cfg.get("vertex") or {}
    raw_model = current_model_override() or str(vblock.get("model") or "").strip()
    if not raw_model:
        raise ProviderError("No Vertex AI model selected. Pick a model in the Model dropdown or Settings.")
    model = normalize_vertex_model(raw_model)

    if is_cancelled():
        raise Cancelled("stopped by the user")

    token, project = get_google_credentials(llm_cfg)
    if not project or not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project):
        raise ProviderError("Set your Google Cloud Project ID in Settings or GOOGLE_CLOUD_PROJECT.")

    location = str(vblock.get("location") or "global").strip() or "global"
    base_requested = max_tokens or int(llm_cfg.get("num_predict", 3072))
    ceiling = _vertex_model_ceiling(model)
    effective_max = max(base_requested, ceiling) if ceiling >= base_requested else ceiling

    body: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        "max_tokens": effective_max,
        "temperature": llm_cfg.get("temperature", 0.2) if temperature is None else temperature,
        "stream": False,
    }
    effort = reasoning if reasoning is not None else llm_cfg.get("reasoning_effort", "none")
    if isinstance(effort, str) and effort.strip().lower() in ("low", "medium", "high"):
        body["reasoning_effort"] = effort.strip().lower()
    if json_mode:
        body["response_format"] = {"type": "json_object"}

    if location == "global":
        host = "https://aiplatform.googleapis.com"
    else:
        host = f"https://{location}-aiplatform.googleapis.com"
    url = f"{host}/v1/projects/{project}/locations/{location}/endpoints/openapi/chat/completions"

    try:
        data = post_json(
            url,
            body,
            llm_cfg.get("timeout_s", 900),
            {"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
        )
    except urllib.error.HTTPError as e:
        detail = ""
        with contextlib.suppress(Exception):
            payload = json.loads(e.read().decode("utf-8", "replace"))
            if isinstance(payload, dict):
                err = payload.get("error")
                detail = err.get("message", "") if isinstance(err, dict) else str(err or "")
        hint = f" ({detail[:200]})" if detail else "; check model access, quota, and billing."
        raise ProviderError(f"Vertex AI inference failed (HTTP {e.code}){hint}") from None
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
        raise ProviderError("Vertex AI inference failed: connection or response error.") from e

    return _parse_cloud_choice(data, "Vertex AI", body["max_tokens"])


# ---------------------------------------------------------------------------
# OpenRouter (100% Dynamic Live Discovery + OAuth PKCE / API Key Chat)
# ---------------------------------------------------------------------------


def _openrouter_base(llm_cfg: dict) -> str:
    return str((llm_cfg.get("openrouter") or {}).get("base_url") or OPENROUTER_DEFAULT_BASE_URL).rstrip("/")


def _is_chat_openrouter_model(item: dict) -> bool:
    mid = str(item.get("id") or "")
    if not mid or _NON_CHAT_RE.search(mid):
        return False
    arch = item.get("architecture")
    if isinstance(arch, dict):
        out_mods = arch.get("output_modalities")
        if isinstance(out_mods, list) and out_mods and "text" not in [str(x).lower() for x in out_mods]:
            return False
    return True


def discover_openrouter_models(llm_cfg: dict) -> list[dict]:
    """Fetch all available chat/text models live from `GET https://openrouter.ai/api/v1/models`."""
    base = _openrouter_base(llm_cfg)
    key = get_openrouter_api_key(llm_cfg)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        data = get_json(f"{base}/models", timeout=8, headers=headers)
    except Exception:
        return []
    raw_items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(raw_items, list):
        return []

    found: list[dict] = []
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict) or not _is_chat_openrouter_model(item):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        rec: dict = {"id": mid, "source": "available", "running": False}
        if item.get("name"):
            rec["name"] = str(item["name"])
        ctx = item.get("context_length")
        if isinstance(ctx, (int, float)) and ctx > 0:
            rec["context_length"] = int(ctx)
        top_provider = item.get("top_provider") if isinstance(item.get("top_provider"), dict) else {}
        max_out = top_provider.get("max_completion_tokens") or item.get("max_completion_tokens")
        if isinstance(max_out, (int, float)) and max_out > 0:
            rec["max_output_tokens"] = int(max_out)
        pricing = item.get("pricing")
        if isinstance(pricing, dict):
            rec["pricing"] = {
                "prompt": str(pricing.get("prompt") or ""),
                "completion": str(pricing.get("completion") or ""),
            }
        found.append(rec)

    _cloud_model_cache["openrouter"] = found
    return found


def _openrouter_model_ceiling(model: str) -> int:
    for item in _cloud_model_cache.get("openrouter") or []:
        if item.get("id") == model and isinstance(item.get("max_output_tokens"), int):
            return min(int(item["max_output_tokens"]), 65535)
    return OPENROUTER_DEFAULT_MAX_TOKENS


def complete_openrouter(
    system_prompt: str,
    user_prompt: str,
    llm_cfg: dict,
    task: str | None,
    temperature: float | None,
    json_mode: bool,
    max_tokens: int | None,
    reasoning: str | None,
) -> str:
    del task
    oblock = llm_cfg.get("openrouter") or {}
    model = current_model_override() or str(oblock.get("model") or "").strip()
    if not model:
        raise ProviderError("No OpenRouter model selected. Pick a model in the Model dropdown or Settings.")

    if is_cancelled():
        raise Cancelled("stopped by the user")

    api_key = get_openrouter_api_key(llm_cfg)
    if not api_key:
        raise ProviderError(
            "OpenRouter is not connected. Sign in with OpenRouter in Settings or set OPENROUTER_API_KEY."
        )

    base_requested = max_tokens or int(llm_cfg.get("num_predict", 3072))
    ceiling = _openrouter_model_ceiling(model)
    body: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        "max_tokens": max(base_requested, min(ceiling, 16384)),
        "temperature": llm_cfg.get("temperature", 0.2) if temperature is None else temperature,
        "stream": False,
    }
    effort = reasoning if reasoning is not None else llm_cfg.get("reasoning_effort", "none")
    if isinstance(effort, str) and effort.strip().lower() in ("low", "medium", "high"):
        body["reasoning"] = {"effort": effort.strip().lower()}
    if json_mode:
        body["response_format"] = {"type": "json_object"}

    url = f"{_openrouter_base(llm_cfg)}/chat/completions"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
        "HTTP-Referer": "https://github.com/hunt-the-job",
        "X-Title": "Hunt the Job",
    }
    try:
        data = post_json(url, body, llm_cfg.get("timeout_s", 900), headers)
    except urllib.error.HTTPError as e:
        detail = ""
        with contextlib.suppress(Exception):
            payload = json.loads(e.read().decode("utf-8", "replace"))
            if isinstance(payload, dict):
                err = payload.get("error")
                detail = err.get("message", "") if isinstance(err, dict) else str(err or "")
        hint = f" ({detail[:200]})" if detail else "; check your OpenRouter key and credits."
        raise ProviderError(f"OpenRouter inference failed (HTTP {e.code}){hint}") from None
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
        raise ProviderError("OpenRouter inference failed: connection or response error.") from e

    return _parse_cloud_choice(data, "OpenRouter", body["max_tokens"])


def _parse_cloud_choice(data: dict, label: str, max_tokens: int) -> str:
    if not isinstance(data, dict):
        raise ProviderError(f"{label} returned an invalid response.")
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError(f"{label} returned no completion choices.")
    choice = choices[0]
    reason = choice.get("finish_reason")
    if reason == "length":
        raise ProviderError(
            f"{label} completion ended with 'length' at the {max_tokens}-token output limit; response discarded."
        )
    if reason != "stop":
        raise ProviderError(f"{label} completion did not finish normally: {reason!r}")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise ProviderError(f"{label} returned an empty completion.")
    cleaned = strip_thinking(content)
    if not cleaned:
        raise ProviderError(f"{label} returned no final answer.")
    return cleaned
