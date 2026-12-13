"""Unified LLM layer for Hunt the Job: 4 first-class providers with dynamic discovery and cloud OAuth.

Providers:
  - `llamacpp`: Managed local `llama-server` (dynamic `/v1/models` + local `.gguf` files)
  - `strata`:   Managed local `strata serve` (dynamic `/v1/models` + installed profile JSONs)
  - `vertex`:   Google Cloud Vertex AI (OAuth / ADC + dynamic live publisher model discovery)
  - `openrouter`: OpenRouter (1-click OAuth PKCE / API key + dynamic `/api/v1/models` discovery)
"""

from __future__ import annotations

from src.llm.cloud import (
    discover_openrouter_models,
    discover_vertex_models,
    normalize_vertex_model,
)
from src.llm.core import (
    CLOUD_PROVIDERS,
    DEFAULT_PREFS_PATH,
    LOCAL_PROVIDERS,
    PROVIDERS,
    Cancelled,
    ProviderError,
    cancel_thread,
    configured_provider,
    extract_json,
    is_cancelled,
    model_override,
    provider_override,
    reset_cancel,
    strip_thinking,
)
from src.llm.discovery import (
    chat_json,
    chat_text,
    list_available_models,
    reset_cache,
    resolve_model,
    test_connection,
)
from src.llm.local import (
    DEFAULT_IDLE_SHUTDOWN_S,
    DEFAULT_LLAMACPP_ARGS,
    LLAMACPP_BASE_URL,
    STRATA_BASE_URL,
    check_local,
    discover_llamacpp_files,
    discover_strata_profiles,
    ensure_local_server,
    llamacpp_server_command,
    local_server_session,
    local_server_status,
    probe_endpoint,
    stop_local_server,
    strata_server_command,
)
from src.llm.oauth import (
    complete_google_oauth,
    complete_openrouter_oauth,
    disconnect_google,
    disconnect_openrouter,
    get_google_credentials,
    get_openrouter_api_key,
    google_auth_status,
    oauth_status,
    openrouter_auth_status,
    start_google_oauth,
    start_openrouter_oauth,
)

PREFS_PATH = DEFAULT_PREFS_PATH

__all__ = [
    "CLOUD_PROVIDERS",
    "DEFAULT_IDLE_SHUTDOWN_S",
    "DEFAULT_LLAMACPP_ARGS",
    "LLAMACPP_BASE_URL",
    "LOCAL_PROVIDERS",
    "PREFS_PATH",
    "PROVIDERS",
    "STRATA_BASE_URL",
    "Cancelled",
    "ProviderError",
    "cancel_thread",
    "chat_json",
    "chat_text",
    "check_local",
    "complete_google_oauth",
    "complete_openrouter_oauth",
    "configured_provider",
    "disconnect_google",
    "disconnect_openrouter",
    "discover_llamacpp_files",
    "discover_openrouter_models",
    "discover_strata_profiles",
    "discover_vertex_models",
    "ensure_local_server",
    "extract_json",
    "get_google_credentials",
    "get_openrouter_api_key",
    "google_auth_status",
    "is_cancelled",
    "list_available_models",
    "llamacpp_server_command",
    "local_server_session",
    "local_server_status",
    "model_override",
    "normalize_vertex_model",
    "oauth_status",
    "openrouter_auth_status",
    "probe_endpoint",
    "provider_override",
    "reset_cache",
    "reset_cancel",
    "resolve_model",
    "start_google_oauth",
    "start_openrouter_oauth",
    "stop_local_server",
    "strata_server_command",
    "strip_thinking",
    "test_connection",
]
