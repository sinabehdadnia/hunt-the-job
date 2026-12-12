"""Managed local LLM servers (`llamacpp` and `strata`) with dynamic model discovery and idle shutdown."""

from __future__ import annotations

import atexit
import contextlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path
from urllib.parse import urlparse

from src.llm.core import (
    LOCAL_PROVIDERS,
    Cancelled,
    ProviderError,
    configured_provider,
    current_model_override,
    is_cancelled,
    load_prefs,
    post_json,
    strip_thinking,
    warn,
)

LLAMACPP_BASE_URL = "http://127.0.0.1:8080/v1"
LLAMACPP_API_KEY = "llama"
LLAMACPP_MAX_OUTPUT_TOKENS = 16384
LLAMACPP_STARTUP_TIMEOUT_S = 120
DEFAULT_LLAMACPP_ARGS = (
    "-ngl", "99", "-fa", "on", "-c", "65536",
    "--cache-type-k", "q4_0", "--cache-type-v", "q4_0",
    "--parallel", "1", "-ub", "256", "--no-mmproj", "--jinja",
)

STRATA_BASE_URL = "http://127.0.0.1:8080/v1"
STRATA_API_KEY = "strata"
STRATA_MAX_OUTPUT_TOKENS = 16384
STRATA_STARTUP_TIMEOUT_S = 180

_LOCAL_DEFAULTS = {
    "llamacpp": {
        "base_url": LLAMACPP_BASE_URL,
        "api_key": LLAMACPP_API_KEY,
        "max_output_tokens": LLAMACPP_MAX_OUTPUT_TOKENS,
        "startup_timeout_s": LLAMACPP_STARTUP_TIMEOUT_S,
        "label": "llama.cpp",
        "proc_label": "llama-server",
    },
    "strata": {
        "base_url": STRATA_BASE_URL,
        "api_key": STRATA_API_KEY,
        "max_output_tokens": STRATA_MAX_OUTPUT_TOKENS,
        "startup_timeout_s": STRATA_STARTUP_TIMEOUT_S,
        "label": "Strata",
        "proc_label": "strata",
    },
}

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DEFAULT_IDLE_SHUTDOWN_S = 300

_state: dict = {"llamacpp": None, "strata": None, "resolved": {}}
_lifecycle_lock = threading.Lock()
_state_lock = threading.Lock()
_server_proc: subprocess.Popen | None = None
_server_kind: str | None = None
_server_base: str | None = None
_server_logs: deque[str] = deque(maxlen=80)
_probe_meta_cache: dict[str, dict] = {}
_atexit_registered = False
_idle_timer: threading.Timer | None = None
_idle_deadline: float | None = None
_active_uses: int = 0


def reset_local_cache() -> None:
    _state.update(llamacpp=None, strata=None, resolved={})


def _local_block(provider: str, llm_cfg: dict) -> dict:
    return llm_cfg.get(provider) or {}


def _local_base(provider: str, llm_cfg: dict) -> str:
    default = _LOCAL_DEFAULTS[provider]["base_url"]
    return (_local_block(provider, llm_cfg).get("base_url") or default).rstrip("/")


def _local_key(provider: str, llm_cfg: dict) -> str:
    default = _LOCAL_DEFAULTS[provider]["api_key"]
    return _local_block(provider, llm_cfg).get("api_key") or default


def _probe_health_origin(base_url: str) -> dict | None:
    parsed = urlparse(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    origin = f"{parsed.scheme}://{parsed.netloc}"
    try:
        with urllib.request.urlopen(urllib.request.Request(f"{origin}/health"), timeout=2) as resp:
            data = json.load(resp)
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def probe_endpoint(base_url: str, api_key: str) -> dict:
    """Probe `GET /v1/models` -> `{'status': 'ready'|'loading'|'down', 'models': [...], 'owned_by': set, 'server_hint': str|None}`."""
    models: list[tuple[str, int]] = []
    seen: set[str] = set()
    owned_by: set[str] = set()
    headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
    try:
        req = urllib.request.Request(f"{base_url.rstrip('/')}/models", headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 503:
            return {"status": "loading", "models": [], "owned_by": set(), "server_hint": None}
        return {"status": "down", "models": [], "owned_by": set(), "server_hint": None}
    except Exception:
        return {"status": "down", "models": [], "owned_by": set(), "server_hint": None}

    if not isinstance(data, dict):
        return {"status": "down", "models": [], "owned_by": set(), "server_hint": None}

    raw_entries = list(data.get("data") or []) + list(data.get("models") or [])
    for m in raw_entries:
        if not isinstance(m, dict):
            continue
        owner = str(m.get("owned_by") or "").strip().lower()
        if owner:
            owned_by.add(owner)
        name = m.get("id") or m.get("name")
        if not name or name in seen:
            continue
        seen.add(name)
        ctx = (m.get("meta") or {}).get("n_ctx") or m.get("n_ctx") or m.get("max_model_len") or m.get("context_length")
        models.append((name, int(ctx) if isinstance(ctx, (int, float)) else 0))

    server_hint: str | None = None
    if "strata" in owned_by:
        server_hint = "strata"
    elif "llamacpp" in owned_by:
        server_hint = "llamacpp"

    if models:
        return {"status": "ready", "models": models, "owned_by": owned_by, "server_hint": server_hint}

    health = _probe_health_origin(base_url)
    if health and health.get("service") == "strata" and not health.get("loaded"):
        return {"status": "loading", "models": [], "owned_by": {"strata"}, "server_hint": "strata"}
    return {"status": "down", "models": [], "owned_by": owned_by, "server_hint": server_hint}


def _probe_local(provider: str, llm_cfg: dict) -> tuple[str, list[tuple[str, int]], dict | None]:
    base = _local_base(provider, llm_cfg)
    info = probe_endpoint(base, _local_key(provider, llm_cfg))
    _probe_meta_cache[base] = info
    return info["status"], info["models"], info


def _configured_model_names(provider: str, llm_cfg: dict) -> set[str]:
    block = _local_block(provider, llm_cfg)
    names: set[str] = set()
    if block.get("model"):
        names.add(str(block["model"]))
    for v in (block.get("models") or {}).values():
        if v:
            names.add(str(v))
    return names


def _proc_alive(proc: subprocess.Popen | None) -> bool:
    return proc is not None and proc.poll() is None


def _identify_running_server(base_url: str, models: list[tuple[str, int]], meta: dict | None, llm_cfg: dict) -> str:
    hint = (meta or {}).get("server_hint")
    if hint in LOCAL_PROVIDERS:
        return hint
    served = {n for n, _ in models}
    lcpp_cfg = _configured_model_names("llamacpp", llm_cfg)
    strata_cfg = _configured_model_names("strata", llm_cfg)
    matches_lcpp = bool(served & lcpp_cfg)
    matches_strata = bool(served & strata_cfg)
    if matches_strata and not matches_lcpp:
        return "strata"
    if matches_lcpp and not matches_strata:
        return "llamacpp"
    with _state_lock:
        if _proc_alive(_server_proc) and _server_kind in LOCAL_PROVIDERS and (
            _server_base is None or _server_base == base_url.rstrip("/")
        ):
            return _server_kind
    return "external"


def local_models(provider: str, llm_cfg: dict) -> list[tuple[str, int]]:
    if _state[provider] is None:
        status, models, meta = _probe_local(provider, llm_cfg)
        if status != "ready" or not models:
            return []
        other = "strata" if provider == "llamacpp" else "llamacpp"
        if _identify_running_server(_local_base(provider, llm_cfg), models, meta, llm_cfg) == other:
            return []
        _state[provider] = models
    return _state[provider]


def resolve_local_model(provider: str, task: str | None, llm_cfg: dict) -> str:
    block = _local_block(provider, llm_cfg)
    label = _LOCAL_DEFAULTS[provider]["label"]
    wanted = current_model_override() or (block.get("models") or {}).get(task or "") or block.get("model")
    cache = _state["resolved"]
    key = f"{provider}:{task or ''}:{wanted or ''}"
    if key in cache:
        return cache[key]
    installed = local_models(provider, llm_cfg)
    if not installed:
        if wanted:
            return str(wanted)
        raise ProviderError(
            f"No {label} model configured (llm.{provider}.models / llm.{provider}.model) and the server is unreachable."
        )
    names = [n for n, _ in installed]
    if not wanted:
        if len(names) != 1:
            raise ProviderError(
                f"{label} serves {len(names)} models ({', '.join(names)}); "
                f"set llm.{provider}.models per task or llm.{provider}.model."
            )
        chosen = names[0]
    elif wanted in names:
        chosen = str(wanted)
    else:
        print(f"  ℹ️  Model '{wanted}' is not served by {label} — using '{names[0]}' instead.")
        chosen = names[0]
    cache[key] = chosen
    return chosen


def discover_strata_profiles(llm_cfg: dict) -> list[dict]:
    """Scan installed Strata profile JSONs (`~/.local/share/strata/install/` + configured `profile_dir`)."""
    block = llm_cfg.get("strata") or {}
    dirs = [Path(block["profile_dir"]).expanduser()] if block.get("profile_dir") else []
    default_dir = Path.home() / ".local" / "share" / "strata" / "install"
    if default_dir not in dirs:
        dirs.append(default_dir)
    if block.get("profile"):
        pdir = Path(str(block["profile"])).expanduser().parent
        if pdir not in dirs:
            dirs.insert(0, pdir)
    found: list[dict] = []
    seen: set[str] = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            if p.name.lower().startswith("calibration"):
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            name = str(data.get("model_name") or "").strip()
            if not name or name in seen:
                continue
            seen.add(name)
            found.append({"id": name, "profile": str(p)})
    return found


def discover_llamacpp_files(llm_cfg: dict) -> list[dict]:
    """Scan local llama.cpp GGUF directories (`model_path`, `~/.cache/llama.cpp`, `~/.local/share/llama.cpp`)."""
    block = llm_cfg.get("llamacpp") or {}
    dirs: list[Path] = []
    if block.get("model_path"):
        p = Path(str(block["model_path"])).expanduser()
        dirs.append(p.parent if p.suffix.lower() == ".gguf" else p)
    for d in (Path.home() / ".cache" / "llama.cpp", Path.home() / ".local" / "share" / "llama.cpp"):
        if d not in dirs:
            dirs.append(d)
    found: list[dict] = []
    seen: set[str] = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.gguf")):
            low = p.name.lower()
            if "mmproj" in low or "vocab" in low:
                continue
            stem = p.stem
            if stem not in seen:
                seen.add(stem)
                found.append({"id": stem, "model_path": str(p)})
    return found


def _find_bin(server_bin: str, fallback_dir: Path | None = None) -> str | None:
    found = shutil.which(server_bin)
    if not found and fallback_dir and Path(server_bin).name == server_bin:
        candidate = fallback_dir / server_bin
        if candidate.is_file() and os.access(candidate, os.X_OK):
            found = str(candidate)
    return found


def _validate_local_base(base: str, label: str) -> tuple[str, int]:
    parsed = urlparse(base)
    if parsed.scheme != "http" or (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
        raise ProviderError(f"Cannot auto-start {label} for non-local URL: {base!r}")
    return parsed.hostname or "127.0.0.1", parsed.port or 8080


def llamacpp_server_command(llm_cfg: dict) -> list[str]:
    block = llm_cfg.get("llamacpp") or {}
    host, port = _validate_local_base(_local_base("llamacpp", llm_cfg), "llama.cpp")
    server_bin = str(block.get("server_bin") or "llama-server")
    binary = _find_bin(server_bin, Path.home() / ".local" / "bin")
    if not binary:
        raise ProviderError(
            f"llama-server binary not found ({server_bin!r}); install llama.cpp or set llm.llamacpp.server_bin."
        )
    raw_args = block.get("server_args")
    extra = [str(a) for a in (DEFAULT_LLAMACPP_ARGS if raw_args is None else raw_args)]
    cmd = [binary]

    has_model_flag = any(f in extra for f in ("-m", "--model", "-hf", "-hfr", "--hf-repo"))
    if not has_model_flag:
        override_m = current_model_override()
        if override_m:
            matched = next((f["model_path"] for f in discover_llamacpp_files(llm_cfg) if f["id"] == override_m), None)
            cmd += ["-m", matched] if matched else ["-hf", str(override_m)]
        elif block.get("model_path") and Path(str(block["model_path"])).expanduser().is_file():
            cmd += ["-m", str(Path(str(block["model_path"])).expanduser())]
        else:
            hf_repo = block.get("hf_repo") or block.get("model") or next(
                (v for v in (block.get("models") or {}).values() if v), None
            )
            if not hf_repo:
                raise ProviderError(
                    "No llama.cpp model configured to launch (set llm.llamacpp.model, model_path, or hf_repo)."
                )
            matched = next((f["model_path"] for f in discover_llamacpp_files(llm_cfg) if f["id"] == hf_repo), None)
            cmd += ["-m", matched] if matched else ["-hf", str(hf_repo)]

    cmd += extra
    if "--host" not in extra:
        cmd += ["--host", host]
    if "--port" not in extra and "-p" not in extra:
        cmd += ["--port", str(port)]
    api_key = _local_key("llamacpp", llm_cfg)
    if api_key and "--api-key" not in extra and "--api-key-file" not in extra:
        cmd += ["--api-key", api_key]
    return cmd


def strata_server_command(llm_cfg: dict) -> tuple[list[str], dict[str, str]]:
    block = llm_cfg.get("strata") or {}
    host, port = _validate_local_base(_local_base("strata", llm_cfg), "Strata")
    env = {
        **os.environ,
        "STRATA_HOST": host,
        "STRATA_PORT": str(port),
    }
    profile = block.get("profile")
    wanted_model = current_model_override() or block.get("model") or next(
        (v for v in (block.get("models") or {}).values() if v), None
    )
    if wanted_model and (current_model_override() or not profile):
        matched_prof = next(
            (rec["profile"] for rec in discover_strata_profiles(llm_cfg) if rec["id"] == wanted_model),
            None,
        )
        if matched_prof:
            profile = matched_prof
    if profile:
        env["STRATA_PROFILE"] = str(Path(str(profile)).expanduser())

    extra = [str(a) for a in (block.get("server_args") or [])]
    strata_bin = str(block.get("strata_bin") or "strata")
    binary = _find_bin(strata_bin, Path.home() / ".local" / "bin")
    if not binary:
        raise ProviderError(f"strata binary not found ({strata_bin!r}); install strata or set llm.strata.strata_bin.")
    if not profile:
        raise ProviderError(
            "No Strata profile found. Install a profile under ~/.local/share/strata/install/ or set llm.strata.profile."
        )
    cmd = [binary, "serve", "--profile", env["STRATA_PROFILE"], "--host", host, "--port", str(port), *extra]
    return cmd, env


def _drain_stream(stream, buf: deque[str]) -> None:
    try:
        for line in stream:
            s = line.strip()
            if s:
                buf.append(s)
    except Exception:
        pass
    finally:
        with contextlib.suppress(Exception):
            stream.close()


def _port_is_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.3):
            return True
    except OSError:
        return False


def _terminate_proc_group(proc: subprocess.Popen, timeout_s: float = 10.0) -> None:
    if proc.poll() is not None:
        return
    pid = proc.pid if isinstance(getattr(proc, "pid", None), int) else None
    pgid: int | None = None
    if pid is not None and hasattr(os, "getpgid") and hasattr(os, "killpg"):
        with contextlib.suppress(OSError):
            cand = os.getpgid(pid)
            if cand != os.getpgrp():
                pgid = cand
    with contextlib.suppress(OSError):
        if pgid is not None:
            os.killpg(pgid, signal.SIGTERM)
        else:
            proc.terminate()
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            if pgid is not None:
                os.killpg(pgid, signal.SIGKILL)
            else:
                proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=3)


def _wait_for_release(base_url: str, timeout_s: float = 15.0) -> bool:
    parsed = urlparse(base_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080
    deadline = time.monotonic() + timeout_s
    while True:
        if not _port_is_open(host, port):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.25)


def _idle_shutdown_s(llm_cfg: dict | None = None) -> float:
    cfg = load_prefs().get("llm", {}) if llm_cfg is None else llm_cfg
    raw = cfg.get("idle_shutdown_s", DEFAULT_IDLE_SHUTDOWN_S)
    try:
        val = float(0 if raw is None else raw)
    except (TypeError, ValueError):
        return float(DEFAULT_IDLE_SHUTDOWN_S)
    return max(0.0, val)


def _cancel_idle_timer_locked() -> None:
    global _idle_timer, _idle_deadline
    if _idle_timer is not None:
        _idle_timer.cancel()
        _idle_timer = None
    _idle_deadline = None


def _on_idle_timeout() -> None:
    with _lifecycle_lock:
        with _state_lock:
            if _active_uses > 0 or not _proc_alive(_server_proc):
                return
            if _idle_deadline is not None and time.monotonic() + 0.05 < _idle_deadline:
                return
            kind = _server_kind
        _stop_managed_locked(log=lambda *_args: None, wait_release=False)
        if kind:
            print(f"  🛑 Stopped idle {kind} server.")


def _schedule_idle_shutdown(llm_cfg: dict | None = None) -> None:
    global _idle_timer, _idle_deadline
    timeout_s = _idle_shutdown_s(llm_cfg)
    with _state_lock:
        _cancel_idle_timer_locked()
        if timeout_s <= 0 or _active_uses > 0 or not _proc_alive(_server_proc):
            return
        _idle_deadline = time.monotonic() + timeout_s
        timer = threading.Timer(timeout_s, _on_idle_timeout)
        timer.daemon = True
        timer.start()
        _idle_timer = timer


@contextlib.contextmanager
def local_server_session():
    """Keep a managed local LLM server alive during active work, then arm the idle-shutdown timer."""
    global _active_uses
    with _state_lock:
        _active_uses += 1
        _cancel_idle_timer_locked()
    try:
        yield
    finally:
        with _state_lock:
            _active_uses = max(0, _active_uses - 1)
        _schedule_idle_shutdown()


def _stop_managed_locked(log=print, wait_release: bool = True) -> tuple[bool, str | None, str | None]:
    global _server_proc, _server_kind, _server_base
    with _state_lock:
        _cancel_idle_timer_locked()
        proc = _server_proc
        kind = _server_kind
        base = _server_base or LLAMACPP_BASE_URL
        _server_proc = None
        _server_kind = None
        _server_base = None
    if proc is None:
        return True, None, None
    was_running = proc.poll() is None
    if was_running:
        proc_label = _LOCAL_DEFAULTS.get(kind or "", {}).get("proc_label", kind or "local server")
        log(f"  🛑 Stopping {proc_label}...")
        _terminate_proc_group(proc)
    reset_local_cache()
    if was_running and wait_release:
        if not _wait_for_release(base):
            msg = f"Timed out waiting for {base} to be released."
            log(f"  ❌ {msg}")
            return False, kind, msg
        log(f"  ✓ Stopped {kind} server.")
    return True, kind, None


def stop_local_server(log=print, wait_release: bool = True) -> dict:
    """Terminate the managed local LLM server subprocess if started by Hunt the Job."""
    with _lifecycle_lock:
        ok, stopped, err = _stop_managed_locked(log=log, wait_release=wait_release)
        if not ok:
            return {"ok": False, "active": stopped or "external", "error": err}
        if stopped:
            return {"ok": True, "active": "stopped", "stopped": stopped}
    status = local_server_status()
    if status["active"] != "stopped":
        msg = f"Port is in use by an external {status['active']} server not started by Hunt the Job; stop it manually."
        log(f"  ⚠️  {msg}")
        return {"ok": False, "active": status["active"], "external": True, "error": msg}
    return {"ok": True, "active": "stopped"}


def _shutdown_managed_server() -> None:
    with _lifecycle_lock:
        _stop_managed_locked(log=lambda *_args: None, wait_release=False)


def local_server_status(llm_cfg: dict | None = None) -> dict:
    llm_cfg = load_prefs().get("llm", {}) if llm_cfg is None else llm_cfg
    with _state_lock:
        proc = _server_proc
        kind = _server_kind
        srv_base = _server_base
        logs = list(_server_logs)
        idle_deadline = _idle_deadline
        active_uses = _active_uses

    alive = _proc_alive(proc)
    idle_in_s = (
        max(0, int(round(idle_deadline - time.monotonic())))
        if (alive and idle_deadline is not None and active_uses == 0)
        else None
    )
    candidates: list[tuple[str, str]] = []
    seen_urls: set[str] = set()
    preferred = ([kind] if kind in LOCAL_PROVIDERS else []) + [p for p in LOCAL_PROVIDERS if p != kind]
    for prov in preferred:
        url = _local_base(prov, llm_cfg)
        if url not in seen_urls:
            seen_urls.add(url)
            candidates.append((prov, url))

    for prov, url in candidates:
        status, models, meta = _probe_local(prov, llm_cfg)
        if status == "ready" and models:
            active = _identify_running_server(url, models, meta, llm_cfg)
            return {
                "active": active,
                "status": "ready",
                "state": "running",
                "models": [n for n, _ in models],
                "managed": bool(alive and kind == active),
                "idle_in_s": idle_in_s if (alive and kind == active) else None,
                "base_url": url,
                "logs": logs,
            }
        if status == "loading":
            active = (kind if alive and (not srv_base or srv_base == url) else None) or (
                (meta or {}).get("server_hint") or prov
            )
            return {
                "active": active,
                "status": "loading",
                "state": "starting",
                "models": [],
                "managed": bool(alive and kind == active),
                "idle_in_s": None,
                "base_url": url,
                "logs": logs,
            }

    if alive and kind in LOCAL_PROVIDERS:
        return {
            "active": kind,
            "status": "loading",
            "state": "starting",
            "models": [],
            "managed": True,
            "idle_in_s": None,
            "base_url": srv_base or _local_base(kind, llm_cfg),
            "logs": logs,
        }
    return {
        "active": "stopped",
        "status": "down",
        "state": "stopped",
        "models": [],
        "managed": False,
        "idle_in_s": None,
        "base_url": _local_base("llamacpp", llm_cfg),
        "logs": logs,
    }


def _launch_local_proc(provider: str, llm_cfg: dict, log=print) -> tuple[subprocess.Popen | None, str | None]:
    global _server_proc, _server_kind, _server_base, _atexit_registered
    try:
        if provider == "llamacpp":
            cmd, env = llamacpp_server_command(llm_cfg), None
        else:
            cmd, env = strata_server_command(llm_cfg)
    except ProviderError as e:
        msg = str(e)
        log(f"  ⚠️  {msg}")
        return None, msg

    if not _atexit_registered:
        atexit.register(_shutdown_managed_server)
        _atexit_registered = True

    base = _local_base(provider, llm_cfg)
    proc_label = _LOCAL_DEFAULTS[provider]["proc_label"]
    with _state_lock:
        _server_logs.clear()
    log(f"  🚀 Starting {proc_label} ({Path(cmd[0]).name}) on {base}...")
    try:
        popen_kwargs: dict = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.PIPE,
            "text": True,
            "errors": "replace",
            "start_new_session": True,
        }
        if env is not None:
            popen_kwargs["env"] = env
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except OSError as e:
        msg = f"Could not start {proc_label}: {e}"
        log(f"  ❌ {msg}")
        return None, msg

    if proc.stderr is not None:
        threading.Thread(target=_drain_stream, args=(proc.stderr, _server_logs), daemon=True).start()
    with _state_lock:
        _server_proc = proc
        _server_kind = provider
        _server_base = base
    return proc, None


def check_local(tasks: tuple[str, ...] = ("evaluation",)) -> bool:
    """True if the required local server (`llamacpp` or `strata`) is reachable and serves the wanted model."""
    try:
        llm_cfg = load_prefs().get("llm", {})
        local_used = {configured_provider(t, llm_cfg) for t in tasks if configured_provider(t, llm_cfg) in LOCAL_PROVIDERS}
        if len(local_used) > 1:
            return False
        for task in tasks:
            provider = configured_provider(task, llm_cfg)
            if provider in LOCAL_PROVIDERS:
                installed = local_models(provider, llm_cfg)
                served = [n for n, _ in installed]
                explicit_model = current_model_override()
                if explicit_model and explicit_model not in served:
                    return False
                if not installed or resolve_local_model(provider, task, llm_cfg) not in served:
                    return False
        return True
    except Exception:
        return False


def ensure_local_server(tasks: tuple[str, ...] = ("evaluation",), log=print) -> bool:
    """Ensure the local server (`llamacpp` or `strata`) needed for `tasks` is running and ready."""
    global _server_proc, _server_kind, _server_base
    llm_cfg = load_prefs().get("llm", {})
    needed = list(dict.fromkeys(p for p in (configured_provider(t, llm_cfg) for t in tasks) if p in LOCAL_PROVIDERS))
    if not needed:
        with _lifecycle_lock:
            if _proc_alive(_server_proc):
                log("  🛑 Stopping local LLM server (cloud provider selected)...")
                _stop_managed_locked(log=log, wait_release=False)
        return True
    if len(needed) > 1:
        log(f"  ⚠️  Cannot run multiple local servers simultaneously ({', '.join(needed)}).")
        return False

    provider = needed[0]
    if tasks and check_local(tasks):
        _schedule_idle_shutdown(llm_cfg)
        return True

    with _lifecycle_lock:
        if tasks and _state[provider] is not None and check_local(tasks):
            _schedule_idle_shutdown(llm_cfg)
            return True
        block = _local_block(provider, llm_cfg)
        meta_def = _LOCAL_DEFAULTS[provider]
        base = _local_base(provider, llm_cfg)
        with _state_lock:
            cur_proc = _server_proc
            cur_kind = _server_kind

        wanted_model = current_model_override() or block.get("model") or next(
            (v for v in (block.get("models") or {}).values() if v), None
        )
        if _proc_alive(cur_proc) and cur_kind:
            need_restart = cur_kind != provider
            if not need_restart and wanted_model:
                st_cur, cur_models, _ = _probe_local(provider, llm_cfg)
                if st_cur == "ready" and cur_models and wanted_model not in [n for n, _ in cur_models]:
                    need_restart = True
            if need_restart:
                log(f"  🔄 Switching local LLM server to {provider}" + (f" ({wanted_model})" if wanted_model else "") + "...")
                ok, _, _ = _stop_managed_locked(log=log, wait_release=True)
                if not ok:
                    return False

        status, models, meta = _probe_local(provider, llm_cfg)
        if status == "ready" and models:
            identified = _identify_running_server(base, models, meta, llm_cfg)
            if identified != provider:
                log(f"  ⚠️  Cannot start {meta_def['label']}: {base} is occupied by an external {identified} server.")
                return False
            served_names = [n for n, _ in models]
            if wanted_model and wanted_model not in served_names:
                log(
                    f"  ⚠️  {meta_def['label']} at {base} is serving '{served_names[0]}' (started externally), "
                    f"not '{wanted_model}'."
                )
                return False
            _state[provider] = models
            ok = check_local(tasks) if tasks else True
            if ok:
                _schedule_idle_shutdown(llm_cfg)
            return ok

        if status == "loading":
            hint = (meta or {}).get("server_hint")
            if hint in LOCAL_PROVIDERS and hint != provider and not _proc_alive(_server_proc):
                log(f"  ⚠️  Cannot start {meta_def['label']}: {base} has an external {hint} server starting.")
                return False

        if block.get("auto_start", True) is False:
            return False

        with _state_lock:
            needs_spawn = status == "down" and not _proc_alive(_server_proc)
        if needs_spawn:
            proc, _ = _launch_local_proc(provider, llm_cfg, log=log)
            if proc is None:
                return False
        else:
            log(f"  ⏳ Waiting for {meta_def['proc_label']} to finish loading...")

        timeout_s = float(block.get("startup_timeout_s", meta_def["startup_timeout_s"]))
        deadline = time.monotonic() + timeout_s
        while True:
            if is_cancelled():
                raise Cancelled("stopped by the user")
            with _state_lock:
                proc = _server_proc
            if proc is not None and proc.poll() is not None:
                rc = proc.returncode
                with _state_lock:
                    _server_proc = None
                    _server_kind = None
                    _server_base = None
                    tail = " | ".join(list(_server_logs)[-5:])
                log(f"  ❌ {meta_def['proc_label']} exited with code {rc}" + (f": {tail}" if tail else ""))
                return False

            _state[provider] = None
            status, models, meta = _probe_local(provider, llm_cfg)
            if status == "ready" and models:
                identified = _identify_running_server(base, models, meta, llm_cfg)
                if identified != provider:
                    log(f"  ❌ Unexpected {identified} server responded on {base} while waiting for {provider}.")
                    return False
                _state[provider] = models
                _state["resolved"] = {k: v for k, v in _state["resolved"].items() if not k.startswith(f"{provider}:")}
                ok = check_local(tasks) if tasks else True
                if ok:
                    _schedule_idle_shutdown(llm_cfg)
                    log(f"  ✅ {meta_def['proc_label']} is ready.")
                    return True
                return False
            if time.monotonic() >= deadline:
                log(f"  ❌ Timed out after {int(timeout_s)}s waiting for {meta_def['proc_label']}.")
                _stop_managed_locked(log=log, wait_release=False)
                return False
            time.sleep(0.5)


def _thinking_flag(effort) -> bool | None:
    if effort is None or (isinstance(effort, str) and effort.strip() == ""):
        return None
    return not (effort is False or str(effort).strip().lower() in ("none", "off", "false", "no", "0"))


def _strata_reasoning_effort(effort, thinking: bool | None) -> str | None:
    if thinking is None:
        return None
    if thinking is False:
        return "none"
    val = str(effort).strip().lower() if effort is not None else "low"
    return val if val in ("low", "medium", "high") else "low"


def complete_local(
    provider: str,
    system_prompt: str,
    user_prompt: str,
    llm_cfg: dict,
    task: str | None,
    temperature: float | None,
    json_mode: bool,
    max_tokens: int | None,
    reasoning: str | None,
) -> str:
    label = _LOCAL_DEFAULTS[provider]["label"]
    max_cap = int(_LOCAL_DEFAULTS[provider]["max_output_tokens"])
    model = resolve_local_model(provider, task, llm_cfg)
    if is_cancelled():
        raise Cancelled("stopped by the user")
    effort = reasoning if reasoning is not None else llm_cfg.get("reasoning_effort", "none")
    thinking = _thinking_flag(effort)
    wanted = max_tokens or int(llm_cfg.get("num_predict", 2048))
    if thinking is not False:
        wanted += int(llm_cfg.get("think_budget", 2048))
    body: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
        "max_tokens": min(wanted, max_cap),
        "temperature": llm_cfg.get("temperature", 0.2) if temperature is None else temperature,
        "stream": False,
    }
    if thinking is not None:
        body["chat_template_kwargs"] = {"enable_thinking": thinking}
        if provider == "strata":
            strata_effort = _strata_reasoning_effort(effort, thinking)
            if strata_effort is not None:
                body["reasoning_effort"] = strata_effort
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    served = dict(local_models(provider, llm_cfg))
    est_prompt = int((len(system_prompt) + len(user_prompt)) / 3)
    if served.get(model):
        room = served[model] - est_prompt - 64
        if body["max_tokens"] > room:
            warn(f"prompt ≈{est_prompt} tokens leaves {max(room, 0)} of the served {served[model]}-token context")
    url = f"{_local_base(provider, llm_cfg)}/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {_local_key(provider, llm_cfg)}"}
    with local_server_session():
        try:
            data = post_json(url, body, llm_cfg.get("timeout_s", 900), headers)
        except urllib.error.HTTPError as e:
            detail = ""
            with contextlib.suppress(Exception):
                payload = json.loads(e.read().decode("utf-8", "replace"))
                detail = (payload.get("error") or {}).get("message", "") if isinstance(payload, dict) else ""
            hint = f" Server said: {detail}" if detail else " Is the server running with the model loaded?"
            raise ProviderError(f"{label} inference failed (HTTP {e.code}).{hint}") from None
        except (OSError, http.client.HTTPException, json.JSONDecodeError) as e:
            raise ProviderError(f"{label} inference failed: connection or response error.") from e

    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ProviderError(f"{label} returned no completion choices.")
    choice = choices[0]
    reason = choice.get("finish_reason")
    if reason == "length":
        raise ProviderError(
            f"{label} completion ended with 'length' at the {body['max_tokens']}-token output limit; response discarded."
        )
    if reason != "stop":
        raise ProviderError(f"{label} completion did not finish normally: {reason!r}")
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content = strip_thinking(message.get("content") if isinstance(message.get("content"), str) else "")
    if not content:
        raise ProviderError(f"{label} returned an empty completion.")
    return content
