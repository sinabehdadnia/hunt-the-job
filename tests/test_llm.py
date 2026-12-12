"""Tests for the modular `src/llm/` package: 4 providers, dynamic model discovery, and cloud OAuth."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
import yaml

from src import llm
from src.llm import cloud, core, discovery, oauth


def _write_prefs(tmp_path, llm_cfg: dict):
    p = tmp_path / "preferences.yaml"
    p.write_text(yaml.safe_dump({"llm": llm_cfg}), encoding="utf-8")
    return p


@pytest.fixture(autouse=True)
def _clean_llm_state(tmp_path, monkeypatch):
    p = _write_prefs(tmp_path, {"providers": {"evaluation": "llamacpp"}})
    monkeypatch.setattr(llm, "PREFS_PATH", p)
    llm.reset_cache()
    llm.reset_cancel()
    yield
    llm.reset_cache()
    llm.reset_cancel()


# ─────────────────────────── Core & JSON extraction ────────────────────────


def test_providers_and_overrides():
    assert llm.PROVIDERS == ("llamacpp", "strata", "vertex", "openrouter")
    assert llm.LOCAL_PROVIDERS == ("llamacpp", "strata")
    assert llm.CLOUD_PROVIDERS == ("vertex", "openrouter")

    cfg = {"providers": {"evaluation": "llamacpp"}}
    assert llm.configured_provider("evaluation", cfg) == "llamacpp"
    with llm.provider_override("openrouter"):
        assert llm.configured_provider("evaluation", cfg) == "openrouter"
    assert llm.configured_provider("evaluation", cfg) == "llamacpp"

    with pytest.raises(ValueError), llm.provider_override("unknown_provider"):
        pass

    assert llm.strip_thinking("<think>scratchpad</think>Final answer") == "Final answer"
    assert llm.extract_json("```json\n{\"ok\": true}\n```") == {"ok": True}
    assert llm.extract_json("<think>plan</think> prefix {\"score\": 88} suffix") == {"score": 88}
    with pytest.raises(ValueError):
        llm.extract_json("not json at all")


def test_chat_json_retries_transient_errors(monkeypatch):
    calls = []
    responses = ["not json", '{"ok": 1}']

    def fake_complete(*args, **kwargs):
        calls.append(1)
        return responses.pop(0)

    monkeypatch.setattr(discovery, "_complete", fake_complete)
    assert llm.chat_json("sys", "usr", retries=2) == {"ok": 1}
    assert len(calls) == 2


# ─────────────────────────── OpenRouter OAuth PKCE & Discovery ─────────────


def test_openrouter_oauth_pkce_flow_permissions_and_disconnect(tmp_path, monkeypatch):
    started = llm.start_openrouter_oauth("http://127.0.0.1:8765/oauth/openrouter/callback")
    parsed = urlparse(started["auth_url"])
    qs = parse_qs(parsed.query)
    assert parsed.netloc == "openrouter.ai" and parsed.path == "/auth"
    assert qs["code_challenge_method"] == ["S256"]
    assert "code_challenge" in qs and len(qs["code_challenge"][0]) >= 40
    assert "state=" in qs["callback_url"][0]

    exchanged = []
    monkeypatch.setattr(
        oauth,
        "_exchange_openrouter_code",
        lambda code, verifier: (exchanged.append((code, verifier)), {"key": "sk-or-v1-test-oauth-key"})[1],
    )
    res = llm.complete_openrouter_oauth("auth-code-123", started["state"])
    assert res == {"ok": True, "provider": "openrouter"}
    assert exchanged[0][0] == "auth-code-123" and len(exchanged[0][1]) >= 40

    tok_file = tmp_path / ".oauth_tokens.json"
    assert tok_file.exists()
    mode = stat.S_IMODE(os.stat(tok_file).st_mode)
    assert mode == 0o600

    assert llm.get_openrouter_api_key({}) == "sk-or-v1-test-oauth-key"
    assert llm.openrouter_auth_status({}) == {"connected": True, "method": "oauth"}

    llm.disconnect_openrouter()
    assert llm.openrouter_auth_status({}) == {"connected": False, "method": "none"}
    assert llm.get_openrouter_api_key({"openrouter": {"api_key": "sk-or-manual"}}) == "sk-or-manual"


def test_openrouter_dynamic_models_and_chat(monkeypatch):
    fake_api_models = {
        "data": [
            {
                "id": "acme/chat-pro",
                "name": "Acme Chat Pro",
                "context_length": 128000,
                "architecture": {"output_modalities": ["text"]},
                "top_provider": {"max_completion_tokens": 16384},
                "pricing": {"prompt": "0.000001", "completion": "0.000003"},
            },
            {
                "id": "acme/image-gen",
                "name": "Acme Image",
                "architecture": {"output_modalities": ["image"]},
            },
            {
                "id": "acme/text-embedding-v1",
                "name": "Acme Embed",
                "architecture": {"output_modalities": ["text"]},
            },
        ]
    }
    monkeypatch.setattr(cloud, "get_json", lambda url, timeout=8, headers=None: fake_api_models)
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-env-key")

    avail = llm.list_available_models("openrouter", {"openrouter": {"model": "acme/chat-pro"}})
    ids = [m["id"] for m in avail["models"]]
    assert ids == ["acme/chat-pro"]
    assert avail["auth_required"] is False

    # Chat completion sends proper headers, reasoning, and response_format
    seen = []
    monkeypatch.setattr(
        cloud,
        "post_json",
        lambda url, body, timeout, headers: (
            seen.append((url, body, headers)),
            {"choices": [{"finish_reason": "stop", "message": {"content": '{"fit": 90}'}}]},
        )[1],
    )
    cfg = {"providers": {"evaluation": "openrouter"}, "openrouter": {"model": "acme/chat-pro"}}
    monkeypatch.setattr(discovery, "load_prefs", lambda: {"llm": cfg})
    with llm.provider_override("openrouter"):
        out = llm.chat_json("sys", "usr", task="evaluation", reasoning="low")
    assert out == {"fit": 90}
    url, body, headers = seen[0]
    assert url == "https://openrouter.ai/api/v1/chat/completions"
    assert headers["Authorization"] == "Bearer sk-or-env-key"
    assert headers["X-Title"] == "Hunt the Job"
    assert body["reasoning"] == {"effort": "low"}
    assert body["response_format"] == {"type": "json_object"}


# ─────────────────────────── Vertex OAuth + Dynamic Discovery ──────────────


def test_vertex_oauth_flow_refresh_and_adc_fallback(tmp_path, monkeypatch):
    cfg = {"vertex": {"project_id": "demo-proj-123", "oauth_client_id": "cid.apps.googleusercontent.com", "oauth_client_secret": "csec"}}
    started = llm.start_google_oauth("http://127.0.0.1:8765/oauth/google/callback", cfg)
    parsed = urlparse(started["auth_url"])
    qs = parse_qs(parsed.query)
    assert parsed.netloc == "accounts.google.com"
    assert qs["client_id"] == ["cid.apps.googleusercontent.com"]
    assert qs["code_challenge_method"] == ["S256"]

    monkeypatch.setattr(
        oauth,
        "_post_google_token",
        lambda form: {"access_token": "ya29.fresh", "refresh_token": "1//ref", "expires_in": 3600}
        if form.get("grant_type") == "authorization_code"
        else {"access_token": "ya29.refreshed", "expires_in": 3600},
    )
    res = llm.complete_google_oauth("g-code", started["state"], cfg)
    assert res == {"ok": True, "provider": "vertex"}
    assert llm.get_google_credentials(cfg) == ("ya29.fresh", "demo-proj-123")

    # Expire stored token -> automatic refresh
    tok_file = tmp_path / ".oauth_tokens.json"
    data = json.loads(tok_file.read_text(encoding="utf-8"))
    data["google"]["expires_at"] = int(time.time()) - 10
    tok_file.write_text(json.dumps(data), encoding="utf-8")
    assert llm.get_google_credentials(cfg) == ("ya29.refreshed", "demo-proj-123")

    # Disconnect -> falls back to ADC if available, else raises ProviderError
    llm.disconnect_google()
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.setattr(oauth, "_adc_credentials", lambda: ("ya29.adc", "adc-proj"))
    assert llm.get_google_credentials({"vertex": {}}) == ("ya29.adc", "adc-proj")


def test_vertex_dynamic_discovery_unauthenticated_and_live(monkeypatch):
    # Unauthenticated -> zero hardcoded models + clear sign-in prompt
    monkeypatch.setattr(cloud, "get_google_credentials", lambda cfg: (_ for _ in ()).throw(llm.ProviderError("auth needed")))
    monkeypatch.setattr(discovery, "google_auth_status", lambda cfg: {"connected": False, "method": "none", "project_id": ""})
    unauth = llm.list_available_models("vertex", {"vertex": {}})
    assert unauth["models"] == []
    assert unauth["auth_required"] is True
    assert "Sign in with Google" in unauth["auth_message"]

    # Authenticated -> dynamically fetches across publishers and filters non-chat models
    monkeypatch.setattr(cloud, "get_google_credentials", lambda cfg: ("ya29.tok", "demo-proj-123"))
    monkeypatch.setattr(discovery, "google_auth_status", lambda cfg: {"connected": True, "method": "oauth", "project_id": "demo-proj-123"})

    def fake_get(url, timeout=6, headers=None):
        if "/publishers/google/" in url:
            return {
                "publisherModels": [
                    {"name": "publishers/google/models/chat-alpha", "outputTokenLimit": 32768},
                    {"name": "publishers/google/models/textembedding-004"},
                    {"name": "publishers/google/models/imagen-v3"},
                ]
            }
        if "/publishers/meta/" in url:
            return {"publisherModels": [{"name": "publishers/meta/models/open-chat-instruct"}]}
        return {"publisherModels": []}

    monkeypatch.setattr(cloud, "get_json", fake_get)
    avail = llm.list_available_models("vertex", {"vertex": {"project_id": "demo-proj-123"}})
    ids = [m["id"] for m in avail["models"]]
    assert ids == ["google/chat-alpha", "meta/open-chat-instruct"]
    assert avail["auth_required"] is False


# ─────────────────────────── Local Providers (llamacpp & strata) ───────────


def test_llamacpp_and_strata_dynamic_discovery_and_commands(tmp_path, monkeypatch):
    gguf_dir = tmp_path / "ggufs"
    gguf_dir.mkdir()
    m1 = gguf_dir / "local-chat-q4.gguf"
    m1.write_bytes(b"gguf")
    (gguf_dir / "mmproj-ignore.gguf").write_bytes(b"ignore")

    fake_llama = tmp_path / "llama-server"
    fake_llama.write_text("#!/bin/sh\n")
    fake_llama.chmod(0o755)

    cfg = {
        "llamacpp": {
            "base_url": "http://127.0.0.1:8080/v1",
            "model_path": str(gguf_dir),
            "server_bin": str(fake_llama),
            "model": "local-chat-q4",
        }
    }
    monkeypatch.setattr(discovery, "probe_endpoint", lambda *a, **k: {"status": "down", "models": [], "owned_by": set(), "server_hint": None})
    avail = llm.list_available_models("llamacpp", cfg)
    assert [m["id"] for m in avail["models"]] == ["local-chat-q4"]

    cmd = llm.llamacpp_server_command(cfg)
    assert cmd[0] == str(fake_llama) and "-m" in cmd and str(m1) in cmd


def test_local_http_completion_against_mock_server(tmp_path, monkeypatch):
    class MockHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/v1/models":
                body = json.dumps({"data": [{"id": "mock-local-model", "owned_by": "llamacpp", "meta": {"n_ctx": 32768}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            req = json.loads(self.rfile.read(length))
            assert req["model"] == "mock-local-model"
            body = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": "hello local"}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = HTTPServer(("127.0.0.1", 0), MockHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        p = _write_prefs(tmp_path, {
            "providers": {"evaluation": "llamacpp"},
            "llamacpp": {"base_url": f"http://127.0.0.1:{port}/v1", "api_key": "llama", "model": "mock-local-model"},
        })
        monkeypatch.setattr(llm, "PREFS_PATH", p)
        assert llm.check_local(("evaluation",)) is True
        assert llm.chat_text("sys", "usr", task="evaluation") == "hello local"
        status = llm.local_server_status()
        assert status["active"] == "llamacpp" and status["models"] == ["mock-local-model"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_gui_oauth_endpoints_start_callback_and_disconnect(gui_env, monkeypatch):
    auth_hdr = {"X-Hunt-Token": "tok123", "Content-Type": "application/json"}
    code, raw = gui_env.call("POST", "/api/oauth/openrouter/start", {}, headers=auth_hdr)
    assert code == 200
    body = json.loads(raw)
    assert body["auth_url"].startswith("https://openrouter.ai/auth?")
    state = body["state"]

    monkeypatch.setattr(oauth, "_exchange_openrouter_code", lambda c, v: {"key": "sk-or-gui-tok"})
    code, _ = gui_env.call("GET", f"/oauth/openrouter/callback?code=abc&state={state}")
    assert code == 303

    code, raw = gui_env.call("GET", "/api/oauth/status", headers={"X-Hunt-Token": "tok123"})
    assert code == 200 and json.loads(raw)["openrouter"]["connected"] is True

    code, raw = gui_env.call("POST", "/api/oauth/disconnect", {"provider": "openrouter"}, headers=auth_hdr)
    assert code == 200 and json.loads(raw)["oauth"]["openrouter"]["connected"] is False


def test_cancel_thread_raises_cancelled():
    tid = threading.get_ident()
    llm.cancel_thread(tid)
    with pytest.raises(llm.Cancelled):
        core.post_json("http://127.0.0.1:1/v1/chat/completions", {}, 5, {})
    llm.reset_cancel(tid)
    assert SimpleNamespace(ok=True).ok
