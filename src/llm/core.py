"""Core LLM primitives: configuration loading, cancellation, HTTP transport, and JSON extraction."""

from __future__ import annotations

import contextlib
import http.client
import io
import json
import re
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

import yaml

PROVIDERS = ("llamacpp", "strata", "vertex", "openrouter")
LOCAL_PROVIDERS = ("llamacpp", "strata")
CLOUD_PROVIDERS = ("vertex", "openrouter")

DEFAULT_PREFS_PATH = Path(__file__).parent.parent.parent / "data" / "preferences.yaml"

_override = threading.local()
_conns: dict[int, http.client.HTTPConnection] = {}
_cancelled: set[int] = set()


class Cancelled(BaseException):
    """Raised when the user cancels a run (BaseException so `except Exception` fallbacks don't swallow it)."""


class ProviderError(RuntimeError):
    """Raised when an LLM provider or its configuration fails."""


def get_prefs_path() -> Path:
    """Resolve the active preferences path (respecting test monkeypatches on `src.llm.PREFS_PATH`)."""
    import src.llm as llm_pkg

    return Path(getattr(llm_pkg, "PREFS_PATH", DEFAULT_PREFS_PATH))


def load_prefs() -> dict:
    p = get_prefs_path()
    if not p.exists():
        return {}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {}


def warn(msg: str) -> None:
    print(f"  ⚠️  llm: {msg}")


@contextlib.contextmanager
def provider_override(provider: str | None):
    """Route every task on the current thread to `provider` (None keeps preferences)."""
    if provider is not None and provider not in PROVIDERS:
        raise ValueError(f"Unknown LLM provider: {provider!r}")
    previous = getattr(_override, "provider", None)
    _override.provider = provider
    try:
        yield
    finally:
        _override.provider = previous


@contextlib.contextmanager
def model_override(model: str | None):
    """Use `model` for every task on the current thread (None keeps preferences)."""
    clean = (model or "").strip() or None
    previous = getattr(_override, "model", None)
    _override.model = clean
    try:
        yield
    finally:
        _override.model = previous


def current_model_override() -> str | None:
    return getattr(_override, "model", None)


def current_provider_override() -> str | None:
    return getattr(_override, "provider", None)


def configured_provider(task: str | None, llm_cfg: dict) -> str:
    provider = current_provider_override() or (llm_cfg.get("providers") or {}).get(task or "", "llamacpp")
    if provider not in PROVIDERS:
        raise ValueError(f"Unknown LLM provider for {task or 'default'}: {provider!r}")
    return provider


def reset_cancel(thread_id: int | None = None) -> None:
    _cancelled.discard(thread_id or threading.get_ident())


def is_cancelled(thread_id: int | None = None) -> bool:
    return (thread_id or threading.get_ident()) in _cancelled


def cancel_thread(thread_id: int) -> None:
    """Abort an in-flight LLM request and mark `thread_id` cancelled."""
    _cancelled.add(thread_id)
    conn = _conns.get(thread_id)
    if conn is not None and conn.sock is not None:
        with contextlib.suppress(OSError):
            conn.sock.shutdown(socket.SHUT_RDWR)


def post_json(url: str, body: dict, timeout: int, headers: dict[str, str]) -> dict:
    tid = threading.get_ident()
    if tid in _cancelled:
        raise Cancelled("stopped by the user")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Invalid LLM endpoint")
    path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
    conn_cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parsed.hostname, parsed.port, timeout=timeout)
    _conns[tid] = conn
    try:
        conn.request("POST", path, json.dumps(body).encode("utf-8"), headers)
        resp = conn.getresponse()
        raw = resp.read()
    except (OSError, http.client.HTTPException):
        if tid in _cancelled:
            raise Cancelled("stopped by the user") from None
        raise
    finally:
        _conns.pop(tid, None)
        conn.close()
    if resp.status >= 400:
        raise urllib.error.HTTPError(url, resp.status, resp.reason, resp.headers, io.BytesIO(raw))
    return json.loads(raw)


def get_json(url: str, timeout: int = 10, headers: dict[str, str] | None = None) -> dict | list:
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


def extract_json(text: str) -> dict:
    """Extract the first JSON object from model output, tolerating markdown fences and `<think>` blocks."""
    cleaned = re.sub(r"```(?:json)?\s*", "", strip_thinking(text)).strip()
    try:
        return json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        pass
    match = re.search(r"\{.*\}", cleaned, re.DOTALL)
    if match:
        try:
            return json.loads(match.group(), strict=False)
        except json.JSONDecodeError:
            pass
    raise ValueError(f"Could not extract valid JSON from model output:\n{cleaned[:500]}")
