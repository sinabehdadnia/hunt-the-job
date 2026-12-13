"""HTTP server, security guards, OAuth callbacks, and REST handlers for the local Web GUI."""

from __future__ import annotations

import base64
import contextlib
import html as html_lib
import json
import re
import secrets
import sqlite3
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from src import auto_apply, clipper, config, db, delete_job, discovery, llm, memory, onboarding, outreach, tailor
from src.llm.core import load_prefs
from src.web.runs import LOCAL_TASKS, RunManager, default_pipeline, provider_label, run_board_search
from src.web.views import (
    FILE_COLUMNS,
    MAX_BODY,
    MAX_UPLOAD_BODY,
    hint_suggestions,
    job_view,
    list_inbox_cards,
    list_jobs,
    parse_delete_payload,
    parse_job_update,
    parse_run_payload,
    parse_search_payload,
    safe_file,
)

PAGE_PATH = Path(__file__).parent.parent / "gui_page.html"
ASSETS_DIR = Path(__file__).parent.parent / "gui_assets"


class Handler(BaseHTTPRequestHandler):
    server_version = "HuntGUI/1.0"

    def log_message(self, *args):
        pass

    def _drain_body(self, max_drain: int = 65536) -> None:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = 0
        if 0 < length <= max_drain:
            with contextlib.suppress(OSError):
                self.rfile.read(length)

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, code: int, obj):
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json; charset=utf-8")

    def _guard(self, query: dict) -> bool:
        if self.headers.get("Host", "") not in self.server.allowed_hosts:
            self._json(403, {"error": "forbidden host"})
            return False
        token = (
            self.headers.get("X-Hunt-Token")
            or self.headers.get("X-Token")
            or (query.get("t") or query.get("token") or [""])[0]
        )
        if not secrets.compare_digest(token.encode("utf-8", "replace"), self.server.token.encode("utf-8")):
            self._json(403, {"error": "invalid session token"})
            return False
        return True

    def _oauth_error_page(self, title: str, message: str):
        safe_title = html_lib.escape(title)
        safe_msg = html_lib.escape(message)
        body = (
            "<!doctype html><meta charset='utf-8'>"
            "<body style='font-family:system-ui,sans-serif;max-width:560px;margin:48px auto;padding:0 20px;'>"
            f"<h2>{safe_title}</h2><p>{safe_msg}</p>"
            "<p><a href='/'>Return to Hunt the Job</a></p></body>"
        ).encode()
        return self._send(400, body, "text/html; charset=utf-8")

    def _handle_oauth_callback(self, provider: str, query: dict):
        if self.headers.get("Host", "") not in self.server.allowed_hosts:
            return self._json(403, {"error": "forbidden host"})
        if (query.get("error") or [""])[0]:
            err = (query.get("error_description") or query.get("error") or ["cancelled"])[0]
            return self._oauth_error_page("Sign-in cancelled", err)
        code = (query.get("code") or [""])[0].strip()
        state = (query.get("state") or [""])[0].strip()
        try:
            if provider == "openrouter":
                llm.complete_openrouter_oauth(code, state or None)
            else:
                llm.complete_google_oauth(code, state)
        except Exception as e:
            return self._oauth_error_page(f"{provider.title()} sign-in failed", str(e))
        llm.reset_cache()
        self.server.invalidate_health()
        return self._send(303, b"", "text/plain; charset=utf-8", {"Location": f"/?oauth={provider}&status=connected"})

    def do_GET(self):
        url = urlparse(self.path)
        path, query = url.path, parse_qs(url.query)
        if path == "/":
            if self.headers.get("Host", "") not in self.server.allowed_hosts:
                return self._json(403, {"error": "forbidden host"})
            page = PAGE_PATH.read_text(encoding="utf-8").replace("__TOKEN__", self.server.token)
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8", {
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                ),
            })
        if path == "/oauth/openrouter/callback":
            return self._handle_oauth_callback("openrouter", query)
        if path == "/oauth/google/callback":
            return self._handle_oauth_callback("vertex", query)
        if path == "/clip":
            if self.headers.get("Host", "") not in self.server.allowed_hosts:
                return self._json(403, {"error": "forbidden host"})
            return self._send(200, clipper.CLIP_RECEIVER_HTML.encode("utf-8"), "text/html; charset=utf-8", {
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
                ),
            })
        if path.startswith("/assets/"):
            if self.headers.get("Host", "") not in self.server.allowed_hosts:
                return self._json(403, {"error": "forbidden host"})
            name = path[len("/assets/"):]
            if not re.fullmatch(r"[a-zA-Z0-9._-]+", name):
                return self._json(404, {"error": "not found"})
            asset = (ASSETS_DIR / name).resolve()
            if not asset.is_file() or not asset.is_relative_to(ASSETS_DIR.resolve()):
                return self._json(404, {"error": "not found"})
            ctype = {
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
            }.get(asset.suffix, "application/octet-stream")
            return self._send(200, asset.read_bytes(), ctype)
        if not self._guard(query):
            return
        if path == "/api/jobs":
            q = (query.get("q") or [""])[0].strip()
            triage = (query.get("triage") or ["saved"])[0].strip().lower()
            status = (query.get("status") or [""])[0].strip().lower()
            show_all = (query.get("all") or [""])[0].lower() in ("1", "true", "yes")
            limit = None if (show_all or q) else 60
            return self._json(200, list_jobs(limit=limit, q=q, triage=triage, status=status))
        if path == "/api/inbox":
            q = (query.get("q") or [""])[0].strip()
            return self._json(200, list_inbox_cards(q=q))
        if path == "/api/counts":
            return self._json(200, {"triage": db.get_triage_counts(), "status": db.get_status_counts()})
        if path == "/api/memory":
            kind = (query.get("kind") or [""])[0].strip() or None
            try:
                return self._json(200, {"items": memory.list_memory(kind), "insights": memory.learned_insights()})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        if path == "/api/config":
            cv_text = config.RESUME_PATH.read_text(encoding="utf-8") if config.RESUME_PATH.exists() else ""
            cv_summary = onboarding.structure_cv_markdown(cv_text)["summary"] if cv_text.strip() else None
            photo = self._find_profile_photo()
            return self._json(200, {
                "onboarded": config.is_onboarded(),
                "preferences": config.load_preferences(),
                "cv_markdown": cv_text,
                "cv_summary": cv_summary,
                "has_photo": photo is not None,
                "sources": list(discovery.SOURCES),
                "source_meta": discovery.SOURCE_META,
                "providers": list(llm.PROVIDERS),
                "oauth": llm.oauth_status(),
            })
        if path == "/api/config/photo":
            photo = self._find_profile_photo()
            if not photo:
                return self._json(404, {"error": "no photo uploaded"})
            ctype = {".png": "image/png", ".webp": "image/webp"}.get(photo.suffix.lower(), "image/jpeg")
            return self._send(200, photo.read_bytes(), ctype)
        if path == "/api/oauth/status":
            return self._json(200, llm.oauth_status())
        if path == "/api/clipper":
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
            origin = f"http://{host}"
            tok = db.get_or_create_clip_token()
            return self._json(200, {"origin": origin, "bookmarklet": clipper.build_bookmarklet(origin, tok)})
        m = re.fullmatch(r"/api/jobs/(\d+)/apply-preflight", path)
        if m:
            mode = (query.get("mode") or ["guided"])[0].strip().lower()
            target_url = (query.get("url") or [""])[0].strip() or None
            try:
                pf = auto_apply.preflight_check(int(m.group(1)), mode=mode, target_url=target_url)
                pf["runs"] = db.get_apply_runs(int(m.group(1)), limit=5)
                return self._json(200, pf)
            except LookupError as e:
                return self._json(404, {"error": str(e)})
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        m = re.fullmatch(r"/api/jobs/(\d+)/hint-suggestions", path)
        if m:
            sugg = hint_suggestions(int(m.group(1)))
            return self._json(200, sugg) if sugg else self._json(404, {"error": "unknown job"})
        m = re.fullmatch(r"/api/jobs/(\d+)", path)
        if m:
            view = job_view(int(m.group(1)))
            return self._json(200, view) if view else self._json(404, {"error": "unknown job"})
        m = re.fullmatch(r"/api/runs/([0-9a-f]+)", path)
        if m:
            try:
                since = max(0, int((query.get("since") or ["0"])[0] or 0))
            except ValueError:
                since = 0
            run = self.server.runs.get(m.group(1), since)
            return self._json(200, run) if run else self._json(404, {"error": "unknown run"})
        if path == "/api/health":
            return self._json(200, self.server.health())
        if path == "/api/llm/status":
            return self._json(200, llm.local_server_status())
        if path == "/api/llm/models":
            prov = (query.get("provider") or [""])[0].strip() or None
            try:
                return self._json(200, llm.list_available_models(prov))
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        m = re.fullmatch(r"/files/(\d+)/([a-z_]+)", path)
        if m and m.group(2) == "apply_screenshot":
            runs = db.get_apply_runs(int(m.group(1)), limit=1)
            file = safe_file(runs[0].get("screenshot_path")) if runs else None
            if not file:
                return self._json(404, {"error": "screenshot not found"})
            return self._send(200, file.read_bytes(), "image/png", {"Content-Disposition": f'inline; filename="{file.name}"'})
        if m and m.group(2) in FILE_COLUMNS:
            job = db.get_job(int(m.group(1)))
            col, ctype = FILE_COLUMNS[m.group(2)]
            file = safe_file(job[col]) if job else None
            if not file:
                return self._json(404, {"error": "file not found"})
            return self._send(200, file.read_bytes(), ctype, {"Content-Disposition": f'inline; filename="{file.name}"'})
        self._json(404, {"error": "not found"})

    def _read_json_body(self, max_bytes: int = MAX_BODY) -> tuple[dict | None, tuple[int, dict] | None]:
        if "application/json" not in self.headers.get("Content-Type", ""):
            return None, (415, {"error": "JSON body required"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 < length <= max_bytes:
            return None, (413, {"error": "body missing or too large"})
        try:
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("body must be a JSON object")
            return data, None
        except (ValueError, UnicodeDecodeError) as e:
            return None, (400, {"error": str(e)})

    def _handle_clip_post(self):
        if self.headers.get("Host", "") not in self.server.allowed_hosts:
            return self._json(403, {"error": "forbidden host"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            length = -1
        if not 0 < length <= MAX_BODY:
            return self._json(413, {"error": "body missing or too large"})
        raw_body = self.rfile.read(length).decode("utf-8", errors="replace")
        ctype = (self.headers.get("Content-Type") or "").lower()
        if "application/json" in ctype:
            try:
                data = json.loads(raw_body)
            except ValueError as e:
                return self._json(400, {"error": str(e)})
        else:
            parsed = parse_qs(raw_body, keep_blank_values=True)
            data = {k: (v[0] if v else "") for k, v in parsed.items()}

        supplied = str(data.get("clip_token") or "")
        expected = db.get_or_create_clip_token()
        if not secrets.compare_digest(supplied.encode("utf-8", "replace"), expected.encode("utf-8")):
            return self._json(403, {"error": "invalid clipper token — re-drag the bookmarklet from Setup & Settings"})

        try:
            res = clipper.ingest_clipped_job(
                title=str(data.get("title") or ""),
                company=str(data.get("company") or ""),
                location=str(data.get("location") or ""),
                url=str(data.get("url") or ""),
                text=str(data.get("text") or ""),
                triage_state=str(data.get("triage_state") or "saved"),
            )
        except ValueError as e:
            if "application/json" in ctype:
                return self._json(400, {"error": str(e)})
            return self._oauth_error_page("Could not clip job", str(e))

        if "application/json" in ctype:
            return self._json(200, res)
        return self._send(303, b"", "text/plain; charset=utf-8", {"Location": f"/?job={res['id']}"})

    def do_POST(self):
        url = urlparse(self.path)
        if url.path == "/clip":
            return self._handle_clip_post()
        if not self._guard(parse_qs(url.query)):
            return
        path = url.path

        m = re.fullmatch(r"/api/runs/([0-9a-f]+)/cancel", path)
        if m:
            self._drain_body()
            status = self.server.runs.cancel(m.group(1))
            return self._json(200, {"status": status}) if status else self._json(404, {"error": "unknown run"})

        if path == "/api/clipper/rotate":
            self._drain_body()
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
            origin = f"http://{host}"
            tok = db.get_or_create_clip_token(rotate=True)
            return self._json(200, {"origin": origin, "bookmarklet": clipper.build_bookmarklet(origin, tok)})

        if path == "/api/oauth/openrouter/start":
            self._drain_body()
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
            cb = f"http://{host}/oauth/openrouter/callback"
            return self._json(200, llm.start_openrouter_oauth(cb))

        if path == "/api/oauth/google/start":
            self._drain_body()
            host = self.headers.get("Host") or f"127.0.0.1:{self.server.server_address[1]}"
            cb = f"http://{host}/oauth/google/callback"
            try:
                return self._json(200, llm.start_google_oauth(cb))
            except llm.ProviderError as e:
                return self._json(400, {"error": str(e)})

        if path == "/api/oauth/disconnect":
            data, err = self._read_json_body()
            if err:
                return self._json(*err)
            prov = str(data.get("provider") or "").strip().lower()
            if prov == "openrouter":
                llm.disconnect_openrouter()
            elif prov in ("vertex", "google"):
                llm.disconnect_google()
            else:
                return self._json(400, {"error": "provider must be 'openrouter' or 'vertex'"})
            llm.reset_cache()
            self.server.invalidate_health()
            return self._json(200, {"ok": True, "oauth": llm.oauth_status()})

        inbox_approve = re.fullmatch(r"/api/inbox/(\d+)/approve", path)
        inbox_dismiss = re.fullmatch(r"/api/inbox/(\d+)/dismiss", path)
        inbox_restore = re.fullmatch(r"/api/inbox/(\d+)/restore", path)
        job_status = re.fullmatch(r"/api/jobs/(\d+)/status", path)
        job_stage_details = re.fullmatch(r"/api/jobs/(\d+)/stage-details", path)
        job_note = re.fullmatch(r"/api/jobs/(\d+)/note", path)
        job_outreach = re.fullmatch(r"/api/jobs/(\d+)/outreach", path)
        job_apply = re.fullmatch(r"/api/jobs/(\d+)/apply", path)
        job_doc = re.fullmatch(r"/api/jobs/(\d+)/document", path)
        application = re.fullmatch(r"/api/jobs/(\d+)/application", path)
        job_update = re.fullmatch(r"/api/jobs/(\d+)", path)
        memory_update = re.fullmatch(r"/api/memory/(\d+)", path)
        is_memory_create = path == "/api/memory"
        is_search = path == "/api/search"
        is_bulk_delete = path == "/api/jobs/delete"
        is_cfg_prefs = path == "/api/config/preferences"
        is_cfg_cv = path == "/api/config/cv"
        is_cfg_format_cv = path == "/api/config/format-cv"
        is_cfg_upload_cv = path == "/api/config/upload-cv"
        is_cfg_upload_photo = path == "/api/config/upload-photo"
        is_cfg_upload_letter = path == "/api/config/upload-letter"
        is_cfg_test_llm = path == "/api/config/test-llm"

        known_route = any([
            path == "/api/runs", application, job_update, job_status, job_stage_details, job_note, job_outreach,
            job_apply, job_doc, inbox_approve, inbox_dismiss, inbox_restore,
            is_memory_create, memory_update, is_search, is_bulk_delete,
            is_cfg_prefs, is_cfg_cv, is_cfg_format_cv, is_cfg_upload_cv, is_cfg_upload_photo, is_cfg_upload_letter, is_cfg_test_llm,
        ])
        if not known_route:
            return self._json(404, {"error": "not found"})

        max_bytes = MAX_UPLOAD_BODY if (is_cfg_upload_cv or is_cfg_upload_photo or is_cfg_upload_letter) else MAX_BODY
        data, err = self._read_json_body(max_bytes=max_bytes)
        if err:
            return self._json(*err)

        try:
            if inbox_approve:
                jid = int(inbox_approve.group(1))
                db.approve_job(jid)
                memory.record_triage_feedback(jid, "approve")
                run_id = None
                if data.get("tailor"):
                    payload = parse_run_payload({
                        "job_id": jid, "make_resume": True, "make_letter": True,
                        "provider": data.get("provider") or "", "model": data.get("model") or "",
                    })
                    run_id = self.server.runs.submit(payload)
                return self._json(200, {"job": job_view(jid), "counts": db.get_triage_counts(), "run_id": run_id})
            if inbox_dismiss:
                jid = int(inbox_dismiss.group(1))
                reason = str(data.get("reason") or "").strip() or None
                db.dismiss_job(jid, reason=reason)
                memory.record_triage_feedback(jid, "dismiss", reason=reason)
                return self._json(200, {"id": jid, "counts": db.get_triage_counts()})
            if inbox_restore:
                jid = int(inbox_restore.group(1))
                db.restore_job(jid)
                return self._json(200, {"job": job_view(jid), "counts": db.get_triage_counts()})
            if job_status:
                jid = int(job_status.group(1))
                st = str(data.get("status") or "").strip().lower()
                note = str(data.get("note") or "").strip() or None
                db.update_status(jid, st, note)
                return self._json(200, job_view(jid))
            if job_stage_details:
                jid = int(job_stage_details.group(1))
                st = str(data.get("status") or "").strip().lower() or None
                db.save_stage_details(
                    jid,
                    status=st,
                    interview_at=data.get("interview_at") if "interview_at" in data else None,
                    interview_stage=data.get("interview_stage") if "interview_stage" in data else None,
                    offer_amount=data.get("offer_amount") if "offer_amount" in data else None,
                    offer_deadline=data.get("offer_deadline") if "offer_deadline" in data else None,
                    note=data.get("note"),
                )
                return self._json(200, job_view(jid))
            if job_note:
                jid = int(job_note.group(1))
                note = str(data.get("note") or "").strip()
                if not note:
                    raise ValueError("Note cannot be empty.")
                db.add_note(jid, note[:1000])
                return self._json(200, job_view(jid))
            if job_doc:
                return self._save_job_document(int(job_doc.group(1)), data)
            if job_apply:
                return self._submit_job_apply(int(job_apply.group(1)), data)
            if job_outreach:
                jid = int(job_outreach.group(1))
                kind = str(data.get("kind") or "initial").strip().lower()
                cname = str(data.get("contact_name") or "").strip() or None
                cemail = str(data.get("contact_email") or "").strip() or None
                provider = data.get("provider") or None
                model = str(data.get("model") or "").strip() or None
                with llm.provider_override(provider), llm.model_override(model):
                    res = outreach.draft_outreach(jid, kind=kind, contact_name=cname, contact_email=cemail)
                return self._json(200, {"draft": res, "job": job_view(jid)})
            if is_memory_create:
                item = memory.add_memory(
                    kind=str(data.get("kind") or "fact"),
                    topic=str(data.get("topic") or ""),
                    content=str(data.get("content") or ""),
                    tags=data.get("tags") if isinstance(data.get("tags"), list) else None,
                    pinned=bool(data.get("pinned", False)),
                    source=str(data.get("source") or "manual"),
                )
                return self._json(201, item)
            if memory_update:
                item = memory.update_memory(
                    int(memory_update.group(1)),
                    topic=data.get("topic") if "topic" in data else None,
                    content=data.get("content") if "content" in data else None,
                    tags=data.get("tags") if isinstance(data.get("tags"), list) else None,
                    pinned=bool(data["pinned"]) if "pinned" in data else None,
                )
                return self._json(200, item)
            if is_cfg_prefs:
                norm_provider = str(data.pop("_provider", "") or "").strip() or None
                norm_model = str(data.pop("_model", "") or "").strip() or None
                auto_norm = bool(data.pop("_normalize", True))
                used_llm = False
                if auto_norm:
                    data, used_llm = onboarding.normalize_preferences_with_llm(
                        data, provider=norm_provider, model=norm_model
                    )
                saved = config.save_preferences(data)
                llm.reset_cache()
                self.server.invalidate_health()
                return self._json(200, {
                    "preferences": saved,
                    "onboarded": config.is_onboarded(),
                    "normalized_with_llm": used_llm,
                })
            if is_cfg_cv:
                md = str(data.get("markdown") or "").strip()
                if len(md) < 40:
                    raise ValueError("Master CV content is too short.")
                provider = str(data.get("provider") or "").strip() or None
                model = str(data.get("model") or "").strip() or None
                if not onboarding._is_already_structured(md):
                    parsed = onboarding.structure_cv_with_llm(md, provider=provider, model=model)
                    if parsed["method"] == "llm":
                        md = parsed["markdown"].strip()
                else:
                    parsed = onboarding.structure_cv_markdown(md)
                config.RESUME_PATH.parent.mkdir(parents=True, exist_ok=True)
                config.RESUME_PATH.write_text(md + "\n", encoding="utf-8")
                return self._json(200, {
                    "saved": True,
                    "markdown": md,
                    "method": parsed.get("method", "already_structured"),
                    "llm_error": parsed.get("llm_error"),
                    "summary": parsed["summary"],
                    "onboarded": config.is_onboarded(),
                })
            if is_cfg_format_cv:
                raw_txt = str(data.get("text") or data.get("markdown") or "").strip()
                if len(raw_txt) < 40:
                    raise ValueError("Paste your CV text first (at least a few lines).")
                provider = str(data.get("provider") or "").strip() or None
                model = str(data.get("model") or "").strip() or None
                res = onboarding.structure_cv_with_llm(raw_txt, provider=provider, model=model, force=True)
                return self._json(200, res)
            if is_cfg_upload_cv:
                fname = str(data.get("filename") or "cv.txt")
                raw_b64 = str(data.get("content_base64") or "")
                raw_bytes = base64.b64decode(raw_b64) if raw_b64 else str(data.get("text") or "").encode("utf-8")
                extracted = onboarding.extract_document_text(fname, raw_bytes)
                provider = str(data.get("provider") or "").strip() or None
                model = str(data.get("model") or "").strip() or None
                use_llm = bool(data.get("use_llm", True))
                res = (
                    onboarding.structure_cv_with_llm(extracted, provider=provider, model=model)
                    if use_llm
                    else onboarding.structure_cv_markdown(extracted)
                )
                return self._json(200, res)
            if is_cfg_upload_photo:
                return self._handle_photo_upload(data)
            if is_cfg_upload_letter:
                fname = str(data.get("filename") or "cover_letter.txt")
                raw_b64 = str(data.get("content_base64") or "")
                raw_bytes = base64.b64decode(raw_b64) if raw_b64 else str(data.get("text") or "").encode("utf-8")
                extracted = onboarding.extract_document_text(fname, raw_bytes)
                analyzed = onboarding.analyze_cover_letter_sample(extracted, filename=fname)
                saved_mem = None
                if data.get("save_to_memory", True):
                    saved_mem = memory.add_memory(
                        kind="style_sample",
                        topic=f"Style sample: {fname}",
                        content=analyzed["excerpt"],
                        tags=["style", "uploaded"],
                        source="upload",
                    )
                return self._json(200, {**analyzed, "memory_item": saved_mem})
            if is_cfg_test_llm:
                provider = str(data.get("provider") or "llamacpp")
                override = data.get("config") if isinstance(data.get("config"), dict) else None
                return self._json(200, llm.test_connection(provider, cfg_override=override))
            if application:
                db.save_application(
                    int(application.group(1)),
                    data.get("applied_date"),
                    data.get("expected_salary", ""),
                    mark_applied=data.get("mark_applied", False),
                )
                return self._json(200, job_view(int(application.group(1))))
            if job_update:
                jid = int(job_update.group(1))
                fields = parse_job_update(data)
                db.update_job_fields(jid, **fields)
                if fields.get("company") is not None or fields.get("title") is not None:
                    from src.outdir import sync_job_output_dir

                    sync_job_output_dir(tailor.OUTPUT_DIR, jid)
                return self._json(200, job_view(jid))
            if is_bulk_delete:
                return self._bulk_delete(parse_delete_payload(data))
            if is_search:
                search_payload = parse_search_payload(data)
                run_id = self.server.runs.submit(search_payload, runner=self.server.search_runner)
                return self._json(202, {"run_id": run_id})
            payload = parse_run_payload(data)
        except LookupError as e:
            return self._json(404, {"error": str(e)})
        except sqlite3.Error as e:
            return self._json(500, {"error": f"Database error: {e}"})
        except (ValueError, UnicodeDecodeError) as e:
            return self._json(400, {"error": str(e)})
        except Exception as e:
            return self._json(500, {"error": f"Request failed: {str(e)[:300]}"})
        try:
            run_id = self.server.runs.submit(payload)
        except ValueError as e:
            return self._json(400, {"error": str(e)})
        self.server.invalidate_health()
        self._json(202, {"run_id": run_id, "job_id": payload["job_id"]})

    def _save_job_document(self, jid: int, data: dict):
        kind = str(data.get("kind") or "").strip().lower()
        md = str(data.get("markdown") or "").strip()
        if kind not in ("cover", "resume"):
            raise ValueError("'kind' must be 'cover' or 'resume'.")
        if len(md) < 20:
            raise ValueError("Document content is too short.")
        job = db.get_job(jid)
        if not job:
            raise LookupError("unknown job")
        from src.normalize import detect_language
        from src.outdir import job_output_dir
        from src.pdf_engine import render_cover_pdf, render_resume_pdf

        out_dir = job_output_dir(tailor.OUTPUT_DIR, job)
        out_dir.mkdir(parents=True, exist_ok=True)
        lang = "de" if detect_language(md) == "de" else "en"
        pdf_error = None
        if kind == "cover":
            md_path = out_dir / "cover_letter.md"
            pdf_path: Path | None = out_dir / "cover_letter.pdf"
            md_path.write_text(md + "\n", encoding="utf-8")
            try:
                render_cover_pdf(md, pdf_path, title=f"{job['title']} — {job['company']}", lang=lang)
            except Exception as e:
                pdf_error = str(e)[:200]
                pdf_path = None
            db.update_tailoring(jid, None, None, str(md_path), str(pdf_path) if pdf_path else None)
        else:
            md_path = out_dir / "resume.md"
            pdf_path = out_dir / "resume.pdf"
            md_path.write_text(md + "\n", encoding="utf-8")
            try:
                render_resume_pdf(md, pdf_path, title=job["title"], lang=lang)
            except Exception as e:
                pdf_error = str(e)[:200]
                pdf_path = None
            db.update_tailoring(jid, str(md_path), str(pdf_path) if pdf_path else None, None, None)
        view = job_view(jid)
        if pdf_error and view is not None:
            view["pdf_warning"] = pdf_error
        return self._json(200, view)

    def _submit_job_apply(self, jid: int, data: dict):
        mode = str(data.get("mode") or "dry_run").strip().lower()
        allow_submit = bool(data.get("allow_submit", False))
        ignore_ver = bool(data.get("ignore_verification", False))
        target_url = str(data.get("target_url") or "").strip() or None
        pf = auto_apply.preflight_check(jid, mode=mode, target_url=target_url, ignore_verification=ignore_ver)
        if pf.get("is_major_board"):
            raise ValueError(pf["blocking_reasons"][0])
        if mode == "auto_submit" and not allow_submit:
            raise ValueError("Check the opt-in confirmation box to allow automatic submission.")
        if mode == "auto_submit" and pf["blocking_reasons"]:
            raise ValueError("; ".join(pf["blocking_reasons"]))
        apply_payload = {
            "job_id": jid,
            "mode": mode,
            "allow_submit": allow_submit,
            "ignore_verification": ignore_ver,
            "target_url": target_url,
            "allow_private": bool(data.get("allow_private", False)),
            "use_llm": bool(data.get("use_llm", True)),
            "provider": str(data.get("provider") or "").strip() or None,
            "model": str(data.get("model") or "").strip() or None,
        }

        def _apply_runner(p, log):
            return auto_apply.run_auto_apply(
                p["job_id"],
                mode=p["mode"],
                target_url=p["target_url"],
                allow_submit=p["allow_submit"],
                ignore_verification=p["ignore_verification"],
                allow_private=p["allow_private"],
                use_llm=p["use_llm"],
                provider=p["provider"],
                model=p["model"],
                headless=(p["mode"] != "guided"),
                log=log,
            )

        run_id = self.server.runs.submit(apply_payload, runner=_apply_runner)
        return self._json(202, {"run_id": run_id, "job_id": jid, "mode": mode})

    def _bulk_delete(self, ids: list[int]):
        try:
            deleted, failure = self.server.runs.delete_jobs(ids)
        except RuntimeError as e:
            return self._json(409, {"error": str(e), "deleted": []})
        if failure is None:
            return self._json(200, {"deleted": deleted, "warning": delete_job.LIMITATION})
        job_id, error = failure
        if isinstance(error, (OSError, sqlite3.Error)):
            status = 500
            message = f"Job #{job_id}: deletion failed; retry after resolving the error: {error}"
        else:
            status = 404 if isinstance(error, LookupError) else 409
            message = f"Job #{job_id}: {error}"
        if deleted:
            message += f" ({len(deleted)} earlier job(s) were deleted)"
        return self._json(status, {"error": message, "deleted": deleted})

    def _find_profile_photo(self) -> Path | None:
        assets = config.DATA_DIR / "assets"
        for ext in (".jpg", ".jpeg", ".png", ".webp"):
            p = assets / f"profile_photo{ext}"
            if p.is_file():
                return p
        legacy = assets / "cv_img-001.jpg"
        return legacy if legacy.is_file() else None

    def _handle_photo_upload(self, data: dict):
        raw_b64 = str(data.get("content_base64") or "")
        if not raw_b64:
            raise ValueError("No image data received.")
        raw_bytes = base64.b64decode(raw_b64)
        if len(raw_bytes) > 5 * 1024 * 1024:
            raise ValueError("Profile photo exceeds the 5 MB limit.")
        if raw_bytes[:3] == b"\xff\xd8\xff":
            ext = ".jpg"
        elif raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
            ext = ".png"
        elif raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            ext = ".webp"
        else:
            raise ValueError("Unsupported image format. Upload a JPG, PNG, or WebP photo.")
        assets = config.DATA_DIR / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        for old_ext in (".jpg", ".jpeg", ".png", ".webp"):
            old = assets / f"profile_photo{old_ext}"
            if old.exists():
                old.unlink()
        dest = assets / f"profile_photo{ext}"
        dest.write_bytes(raw_bytes)
        prefs = config.load_preferences()
        rel_path = f"data/assets/profile_photo{ext}"
        prefs.setdefault("pdf", {})["photo_path"] = rel_path
        prefs.setdefault("apply", {})["photo_path"] = rel_path
        config.save_preferences(prefs)
        return self._json(200, {"saved": True, "photo_path": rel_path, "has_photo": True})

    def do_DELETE(self):
        url = urlparse(self.path)
        if not self._guard(parse_qs(url.query)):
            return
        if url.path == "/api/config/photo":
            photo = self._find_profile_photo()
            if photo and photo.is_file():
                photo.unlink()
            prefs = config.load_preferences()
            if isinstance(prefs.get("pdf"), dict):
                prefs["pdf"].pop("photo_path", None)
            if isinstance(prefs.get("apply"), dict):
                prefs["apply"].pop("photo_path", None)
            config.save_preferences(prefs)
            return self._json(200, {"deleted": True, "has_photo": False})
        mem_match = re.fullmatch(r"/api/memory/(\d+)", url.path)
        if mem_match:
            ok = memory.delete_memory(int(mem_match.group(1)))
            return self._json(200, {"deleted": True}) if ok else self._json(404, {"error": "unknown memory item"})
        match = re.fullmatch(r"/api/jobs/(\d+)", url.path)
        if not match:
            return self._json(404, {"error": "not found"})
        try:
            self.server.runs.delete_job(int(match.group(1)))
        except LookupError as e:
            return self._json(404, {"error": str(e)})
        except (delete_job.UnsafeDeletion, RuntimeError) as e:
            return self._json(409, {"error": str(e)})
        except (OSError, sqlite3.Error) as e:
            return self._json(500, {"error": f"Deletion failed; retry after resolving the error: {e}"})
        return self._json(200, {"warning": delete_job.LIMITATION})


class GuiServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        host: str,
        port: int,
        pipeline=default_pipeline,
        token: str | None = None,
        search_runner=run_board_search,
    ):
        super().__init__((host, port), Handler)
        self.token = token or secrets.token_urlsafe(24)
        self.search_runner = search_runner
        self.runs = RunManager(pipeline, search_runner=search_runner)
        real = self.server_address[1]
        self.allowed_hosts = {f"127.0.0.1:{real}", f"localhost:{real}"}
        self._health: tuple[float, dict] = (0.0, {})

    def invalidate_health(self) -> None:
        self._health = (0.0, {})

    def health(self) -> dict:
        if time.time() - self._health[0] > 15:
            try:
                ok = bool(llm.check_local(LOCAL_TASKS))
                with llm.provider_override("llamacpp"):
                    llamacpp_ready = bool(llm.check_local(LOCAL_TASKS))
                with llm.provider_override("strata"):
                    strata_ready = bool(llm.check_local(LOCAL_TASKS))
                llm_cfg = load_prefs().get("llm", {})
                ready_map = {"llamacpp": llamacpp_ready, "strata": strata_ready}
                local_ready = all(
                    ready_map.get(llm.configured_provider(t, llm_cfg), False)
                    for t in LOCAL_TASKS
                    if llm.configured_provider(t, llm_cfg) not in llm.CLOUD_PROVIDERS
                )
                cloud = [t for t in LOCAL_TASKS if llm.configured_provider(t, llm_cfg) in llm.CLOUD_PROVIDERS]
            except Exception:
                ok = local_ready = llamacpp_ready = strata_ready = False
                cloud = []
            self._health = (
                time.time(),
                {
                    "local": ok,
                    "local_all_tasks": local_ready,
                    "llamacpp_all_tasks": llamacpp_ready,
                    "strata_all_tasks": strata_ready,
                    "cloud_tasks": cloud,
                    "labels": {p: provider_label(p) for p in llm.PROVIDERS},
                },
            )
        return self._health[1]


def serve(port: int = 8765, open_browser: bool = True) -> None:
    db.init_db()
    server = GuiServer("127.0.0.1", port)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"Hunt-the-Job GUI: {url}   (Ctrl-C to stop; local models start on demand when generating)")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        llm.stop_local_server(log=lambda *_args: None, wait_release=False)
