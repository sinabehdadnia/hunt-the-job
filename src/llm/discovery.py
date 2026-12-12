"""Unified model discovery, routing, connection testing, and chat entrypoints across all 4 LLM providers."""

from __future__ import annotations

from src.llm.cloud import (
    complete_openrouter,
    complete_vertex,
    discover_openrouter_models,
    discover_vertex_models,
    reset_cloud_cache,
)
from src.llm.core import (
    PROVIDERS,
    ProviderError,
    configured_provider,
    current_model_override,
    extract_json,
    load_prefs,
)
from src.llm.local import (
    _local_base,
    _local_key,
    complete_local,
    discover_llamacpp_files,
    discover_strata_profiles,
    probe_endpoint,
    reset_local_cache,
    resolve_local_model,
)
from src.llm.oauth import google_auth_status, openrouter_auth_status

_TRANSIENT_JSON_ERRORS = ("did not return valid JSON", "structured_output_failed", "ended with 'length'")


def reset_cache() -> None:
    """Clear cached local and cloud model discovery lists."""
    reset_local_cache()
    reset_cloud_cache()


def list_available_models(provider: str | None = None, llm_cfg: dict | None = None) -> dict:
    """Return dynamically discovered models for `provider` (zero hardcoded model catalogs)."""
    cfg = llm_cfg if llm_cfg is not None else (load_prefs().get("llm") or {})
    prov = (provider or "").strip() or configured_provider("evaluation", cfg)
    if prov not in PROVIDERS:
        raise ValueError(f"Unknown LLM provider: {prov!r}")

    block = cfg.get(prov) or {}
    configured = str(block.get("model") or next(iter((block.get("models") or {}).values()), "") or "").strip()
    items: list[dict] = []
    seen: set[str] = set()

    def add(mid: str, *, running: bool = False, source: str = "configured", extra: dict | None = None) -> None:
        mid = (mid or "").strip()
        if not mid:
            return
        if mid in seen:
            if running:
                for it in items:
                    if it["id"] == mid:
                        it["running"] = True
                        it["source"] = "running"
            return
        seen.add(mid)
        rec = {"id": mid, "running": running, "source": source}
        if extra:
            rec.update(extra)
        items.append(rec)

    if prov == "vertex":
        if configured:
            add(configured, source="configured")
        res = discover_vertex_models(cfg)
        for rec in res["models"]:
            extra = {k: v for k, v in rec.items() if k not in ("id", "running", "source")}
            add(rec["id"], source="available", extra=extra)
        return {
            "provider": prov,
            "configured_model": configured,
            "models": items,
            "auth_required": res["auth_required"],
            "auth_message": res["auth_message"],
            "auth": google_auth_status(cfg),
        }

    if prov == "openrouter":
        if configured:
            add(configured, source="configured")
        for rec in discover_openrouter_models(cfg):
            extra = {k: v for k, v in rec.items() if k not in ("id", "running", "source")}
            add(rec["id"], source="available", extra=extra)
        auth = openrouter_auth_status(cfg)
        return {
            "provider": prov,
            "configured_model": configured,
            "models": items,
            "auth_required": not auth["connected"],
            "auth_message": "" if auth["connected"] else "Sign in with OpenRouter to use cloud models",
            "auth": auth,
        }

    # Local providers: llamacpp & strata
    info = probe_endpoint(_local_base(prov, cfg), _local_key(prov, cfg))
    if info["status"] == "ready":
        hint = info.get("server_hint")
        if hint in (None, prov):
            for name, ctx in info["models"]:
                add(name, running=True, source="running", extra={"n_ctx": ctx} if ctx else None)

    if prov == "strata":
        for rec in discover_strata_profiles(cfg):
            add(rec["id"], source="installed", extra={"profile": rec["profile"]})
    elif prov == "llamacpp":
        for rec in discover_llamacpp_files(cfg):
            add(rec["id"], source="installed", extra={"model_path": rec["model_path"]})

    if configured:
        add(configured, source="configured")
    for v in (block.get("models") or {}).values():
        if v:
            add(str(v), source="configured")

    return {
        "provider": prov,
        "configured_model": configured,
        "models": items,
        "auth_required": False,
        "auth_message": "",
    }


def resolve_model(task: str | None = None) -> str:
    """Resolve the active model ID for `task`."""
    llm_cfg = load_prefs().get("llm", {})
    provider = configured_provider(task, llm_cfg)
    if provider == "vertex":
        m = current_model_override() or str((llm_cfg.get("vertex") or {}).get("model") or "").strip()
        if not m:
            raise ProviderError("No Vertex AI model configured.")
        return m
    if provider == "openrouter":
        m = current_model_override() or str((llm_cfg.get("openrouter") or {}).get("model") or "").strip()
        if not m:
            raise ProviderError("No OpenRouter model configured.")
        return m
    return resolve_local_model(provider, task, llm_cfg)


def _complete(
    system_prompt: str,
    user_prompt: str,
    task: str | None,
    num_ctx: int | None,
    temperature: float | None,
    json_mode: bool,
    reasoning: str | None = None,
    max_tokens: int | None = None,
) -> str:
    del num_ctx
    llm_cfg = load_prefs().get("llm", {})
    provider = configured_provider(task, llm_cfg)
    if provider == "vertex":
        return complete_vertex(system_prompt, user_prompt, llm_cfg, task, temperature, json_mode, max_tokens, reasoning)
    if provider == "openrouter":
        return complete_openrouter(
            system_prompt, user_prompt, llm_cfg, task, temperature, json_mode, max_tokens, reasoning
        )
    return complete_local(
        provider, system_prompt, user_prompt, llm_cfg, task, temperature, json_mode, max_tokens, reasoning
    )


def chat_json(
    system_prompt: str,
    user_prompt: str,
    num_ctx: int | None = None,
    task: str | None = None,
    temperature: float | None = None,
    retries: int = 2,
    reasoning: str | None = None,
    max_tokens: int | None = None,
) -> dict:
    """Return parsed JSON from the configured LLM, retrying transient JSON/length errors."""
    last_err: Exception | None = None
    for _ in range(retries + 1):
        try:
            raw = _complete(
                system_prompt,
                user_prompt,
                task,
                num_ctx,
                temperature,
                json_mode=True,
                reasoning=reasoning,
                max_tokens=max_tokens,
            )
        except ProviderError as e:
            if not any(marker in str(e) for marker in _TRANSIENT_JSON_ERRORS):
                raise
            last_err = e
            continue
        try:
            return extract_json(raw)
        except ValueError as e:
            last_err = e
    raise last_err  # type: ignore[misc]


def chat_text(
    system_prompt: str,
    user_prompt: str,
    num_ctx: int | None = None,
    task: str | None = None,
    temperature: float | None = None,
    reasoning: str | None = None,
    max_tokens: int | None = None,
) -> str:
    """Return raw text response from the configured LLM."""
    return _complete(
        system_prompt,
        user_prompt,
        task,
        num_ctx,
        temperature,
        json_mode=False,
        reasoning=reasoning,
        max_tokens=max_tokens,
    )


def test_connection(provider: str, cfg_override: dict | None = None) -> dict:
    """Live connection check for Settings & Onboarding. Never raises."""
    if provider not in PROVIDERS:
        return {"ok": False, "provider": provider, "message": f"Unknown provider: {provider}"}
    try:
        llm_cfg = dict(load_prefs().get("llm") or {})
        if cfg_override:
            merged = dict(llm_cfg.get(provider) or {})
            merged.update(cfg_override)
            llm_cfg[provider] = merged

        if provider == "vertex":
            status = google_auth_status(llm_cfg)
            if not status["connected"]:
                return {
                    "ok": False,
                    "provider": provider,
                    "message": "Not signed in to Google Cloud. Click 'Sign in with Google' or run `gcloud auth application-default login`.",
                }
            if not status["project_id"]:
                return {"ok": False, "provider": provider, "message": "Set your Google Cloud Project ID."}
            avail = list_available_models("vertex", llm_cfg)
            models = [m["id"] for m in avail["models"]]
            return {
                "ok": True,
                "provider": provider,
                "message": f"Vertex AI connected ({status['method']}, project: {status['project_id']}, {len(models)} live model(s)).",
                "models": models,
            }

        if provider == "openrouter":
            status = openrouter_auth_status(llm_cfg)
            if not status["connected"]:
                return {
                    "ok": False,
                    "provider": provider,
                    "message": "Not connected to OpenRouter. Click 'Sign in with OpenRouter' or enter an API key.",
                }
            avail = list_available_models("openrouter", llm_cfg)
            models = [m["id"] for m in avail["models"]]
            return {
                "ok": True,
                "provider": provider,
                "message": f"OpenRouter connected ({status['method']}, {len(models)} live model(s)).",
                "models": models,
            }

        base = _local_base(provider, llm_cfg)
        key = _local_key(provider, llm_cfg)
        info = probe_endpoint(base, key)
        if info["status"] == "ready":
            models = [n for n, _ in info["models"]]
            return {
                "ok": True,
                "provider": provider,
                "base_url": base,
                "models": models,
                "message": f"Connected to {base} ({len(models)} model(s) running).",
            }
        if info["status"] == "loading":
            return {
                "ok": False,
                "provider": provider,
                "base_url": base,
                "models": [],
                "message": f"Server at {base} is currently loading a model.",
            }
        return {
            "ok": False,
            "provider": provider,
            "base_url": base,
            "models": [],
            "message": f"Could not reach {base}/models. Ensure the server is running or auto-start is enabled.",
        }
    except Exception as e:
        return {"ok": False, "provider": provider, "message": str(e)}
