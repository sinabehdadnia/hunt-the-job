"""Tests for the 1-Click Browser Clipper, multi-country official aggregators (The Muse, Jooble, Reed),
and Optional Assisted / Automated Applying (dry-run, CAPTCHA guard, unanswered-question guard, opt-in auto-submit).
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from src import auto_apply, clipper, config, db, gui, tailor
from src.sources import global_boards

SAMPLE_CV = """# Alex Rivera

## Contact Information
- **Name**: Alex Rivera
- **Email**: alex.rivera@example.com
- **Phone**: +1 555 014 8920
- **LinkedIn**: linkedin.com/in/alex-rivera
- **GitHub**: github.com/alex-rivera

## Professional Profile
Senior Software Engineer.

## Experience
### Senior Software Engineer | Northstar | 01.2022 – Present
- **APIs**: Built Python services.

## Education
- **B.Sc. Computer Science** | State University | 2020

## Core Competencies
### Backend
Python, PostgreSQL

## Languages
- **English**: Native
"""


# ─────────────────────────── Browser Clipper ───────────────────────────────

def test_clipper_bookmarklet_post_dedupe_and_token_rotation(temp_db):
    server = gui.GuiServer("127.0.0.1", 0, pipeline=lambda p, log: {"job_id": p["job_id"]}, token="tok123")
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect)

    try:
        # Fetch bookmarklet URI
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/clipper",
            headers={"X-Hunt-Token": "tok123", "Host": f"127.0.0.1:{port}"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            clip_info = json.loads(r.read().decode())
        assert clip_info["bookmarklet"].startswith("javascript:")
        assert f"http://127.0.0.1:{port}" in clip_info["bookmarklet"]
        tok = db.get_or_create_clip_token()

        # Bad clip_token rejected with 403
        bad_body = urllib.parse.urlencode({"clip_token": "wrong", "title": "X", "text": "A" * 100}).encode()
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/clip",
            data=bad_body,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Host": f"127.0.0.1:{port}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc:
            opener.open(bad_req, timeout=5)
        assert exc.value.code == 403

        # Valid form POST from LinkedIn clips job and redirects 303 to /?job=<id>
        good_body = urllib.parse.urlencode({
            "clip_token": tok,
            "title": "Staff Backend Engineer",
            "company": "Stripe",
            "location": "London, UK (Hybrid)",
            "url": "https://www.linkedin.com/jobs/view/999888/",
            "text": "We are hiring a Staff Backend Engineer to scale payments infrastructure in Python and Go. " * 4,
        }).encode()
        good_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/clip",
            data=good_body,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Host": f"127.0.0.1:{port}"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as redir:
            opener.open(good_req, timeout=5)
        assert redir.value.code == 303
        loc = redir.value.headers["Location"]
        assert loc.startswith("/?job=")
        jid = int(loc.split("=")[1])
        job = db.get_job(jid)
        assert job["title"] == "Staff Backend Engineer" and job["company"] == "Stripe"
        assert job["source"] == "clipper:linkedin" and job["triage_state"] == "saved"

        # Re-clipping the same URL deduplicates
        res2 = clipper.ingest_clipped_job(
            title="Staff Backend Engineer",
            company="Stripe",
            url="https://www.linkedin.com/jobs/view/999888/",
            text="Duplicate description text " * 10,
        )
        assert res2["new"] is False and res2["id"] == jid

        # Rotating token invalidates old token
        rot_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/clipper/rotate",
            data=b"{}",
            headers={"X-Hunt-Token": "tok123", "Content-Type": "application/json", "Host": f"127.0.0.1:{port}"},
            method="POST",
        )
        with urllib.request.urlopen(rot_req, timeout=5) as r:
            rot = json.loads(r.read().decode())
        assert rot["bookmarklet"] != clip_info["bookmarklet"]
        assert db.get_or_create_clip_token() != tok
    finally:
        server.shutdown()
        server.server_close()


def test_clipper_bookmarklet_works_in_real_chromium_under_strict_csp_and_coop(temp_db, tmp_path, monkeypatch):
    """Simulate a strict-CSP + COOP: same-origin job site (like LinkedIn) running the real bookmarklet JS."""
    from playwright.sync_api import sync_playwright

    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"target_roles": ["Backend Engineer"]}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)

    # Simulated LinkedIn-like site with strict form-action/connect-src CSP + COOP
    class StrictJobSite(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            html = """<!doctype html><html><head><title>Senior Platform Engineer - Acme | LinkedIn</title>
            <script type="application/ld+json">
            {"@type":"JobPosting","title":"Senior Platform Engineer","hiringOrganization":{"name":"Acme Global"},
             "jobLocation":{"address":{"addressLocality":"London","addressCountry":"UK"}},
             "description":"<p>We are hiring a Senior Platform Engineer to build Python APIs and Kubernetes clusters across global regions.</p>"}
            </script></head><body><h1>Senior Platform Engineer</h1><main>Build Python APIs and Kubernetes clusters across global regions.</main></body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "form-action 'none'; connect-src 'none'")
            self.send_header("Cross-Origin-Opener-Policy", "same-origin")
            self.end_headers()
            self.wfile.write(html.encode())

    job_site = HTTPServer(("127.0.0.1", 0), StrictJobSite)
    site_port = job_site.server_address[1]
    threading.Thread(target=job_site.serve_forever, daemon=True).start()

    gui_srv = gui.GuiServer("127.0.0.1", 0, pipeline=lambda p, log: {"job_id": p["job_id"]}, token="tok123")
    gui_port = gui_srv.server_address[1]
    threading.Thread(target=gui_srv.serve_forever, daemon=True).start()

    try:
        tok = db.get_or_create_clip_token()
        bm = clipper.build_bookmarklet(f"http://127.0.0.1:{gui_port}", tok)
        js_code = bm.removeprefix("javascript:")

        with sync_playwright() as p:
            browser = p.chromium.launch()
            ctx = browser.new_context()
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{site_port}/jobs/view/123", wait_until="domcontentloaded")
            with ctx.expect_page() as popup_info:
                page.evaluate(js_code)
            popup = popup_info.value
            popup.wait_for_selector("#jobDetail h2", timeout=10000)
            assert "Senior Platform Engineer" in popup.locator("#jobDetail h2").inner_text()
            assert "Acme Global" in popup.locator("#jobDetail").inner_text()
            browser.close()
    finally:
        job_site.shutdown()
        job_site.server_close()
        gui_srv.shutdown()
        gui_srv.server_close()


# ─────────────────────────── Multi-Country Aggregators ─────────────────────

def test_themuse_and_jooble_normalizers_and_graceful_skip(temp_db, monkeypatch):
    p_muse = global_boards.normalize_themuse({
        "name": "Product Manager",
        "company": {"name": "Linear"},
        "locations": [{"name": "Flexible / Remote"}, {"name": "New York, NY"}],
        "categories": [{"name": "Product Management"}],
        "levels": [{"name": "Senior Level"}],
        "refs": {"landing_page": "https://www.themuse.com/jobs/linear/pm"},
        "contents": "<p>Lead product roadmap and customer discovery.</p>",
    })
    assert p_muse.source == "themuse" and p_muse.remote is True and "New York" in p_muse.location

    p_jooble = global_boards.normalize_jooble({
        "title": "Software Engineer",
        "company": "GlobalTech",
        "location": "Toronto, Canada",
        "link": "https://jooble.org/desc/123",
        "snippet": "Python and TypeScript backend systems.",
        "salary": "$130,000",
    })
    assert p_jooble.source == "jooble" and p_jooble.location == "Toronto, Canada"

    monkeypatch.delenv("JOOBLE_API_KEY", raising=False)
    assert global_boards.discover_jooble({}, log=lambda m: None).errors == 0


# ─────────────────────────── Optional Auto-Apply ───────────────────────────

def test_auto_apply_ats_detection_field_mapping_and_preflight(temp_db, tmp_path, monkeypatch):
    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"apply": {"work_authorization": "US Citizen", "requires_sponsorship": False}}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)

    assert auto_apply.detect_ats("https://boards.greenhouse.io/acme/jobs/1") == "greenhouse"
    assert auto_apply.detect_ats("https://jobs.lever.co/acme/1") == "lever"
    assert auto_apply.detect_ats("https://jobs.ashbyhq.com/acme/1") == "ashby"
    assert auto_apply.detect_ats("mailto:jobs@acme.com") == "email"

    prof = auto_apply.resolve_candidate_profile()
    assert prof["first_name"] == "Alex" and prof["last_name"] == "Rivera"
    assert prof["email"] == "alex.rivera@example.com"
    assert prof["linkedin_url"] == "https://linkedin.com/in/alex-rivera"

    assert auto_apply.map_form_field("First Name", "first_name", "text", prof) == ("Alex", "first_name")
    assert auto_apply.map_form_field("Email Address", "email", "email", prof) == ("alex.rivera@example.com", "email")
    assert auto_apply.map_form_field("Resume / CV", "resume", "file", prof) == ("__RESUME_PDF__", "resume_pdf")
    assert auto_apply.map_form_field("Requires sponsorship?", "visa", "text", prof) == ("No", "requires_sponsorship")
    # Never fabricates answers to unknown custom questions
    assert auto_apply.map_form_field("What is your favorite book?", "fav_book", "text", prof) == (None, "unknown")

    jid = db.insert_job("Backend Engineer", "Acme", "Python " * 40, url="https://boards.greenhouse.io/acme/jobs/1")
    pf = auto_apply.preflight_check(jid, mode="auto_submit")
    assert pf["can_auto_submit"] is False  # no tailored verified resume yet
    assert any("Resume PDF" in r for r in pf["blocking_reasons"])


def test_auto_apply_playwright_dry_run_safety_guards_and_opt_in_submit(temp_db, tmp_path, monkeypatch):
    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"apply": {"notice_period": "2 weeks"}}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", tmp_path / "output")

    resume_pdf = tmp_path / "output" / "resume.pdf"
    resume_pdf.parent.mkdir(parents=True, exist_ok=True)
    resume_pdf.write_bytes(b"%PDF-1.4\n%mock\n")

    submitted_hits = []

    class FormHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/clean":
                html = """<!doctype html><html><body><form method="POST" action="/submit">
                  <label for="fn">First Name</label><input id="fn" name="first_name" required>
                  <label for="ln">Last Name</label><input id="ln" name="last_name" required>
                  <label for="em">Email</label><input id="em" name="email" type="email" required>
                  <label for="cv">Resume</label><input id="cv" name="resume" type="file" required>
                  <button type="submit">Submit Application</button>
                </form></body></html>"""
            elif self.path == "/captcha":
                html = """<!doctype html><html><body><form method="POST" action="/submit">
                  <label for="em">Email</label><input id="em" name="email" required>
                  <div class="g-recaptcha">CAPTCHA</div>
                  <button type="submit">Submit Application</button>
                </form></body></html>"""
            else:
                html = """<!doctype html><html><body><form method="POST" action="/submit">
                  <label for="em">Email</label><input id="em" name="email" required>
                  <label for="q1">Why did you choose our mission?</label><input id="q1" name="mission" required>
                  <button type="submit">Submit Application</button>
                </form></body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(html.encode())

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            _ = self.rfile.read(length)
            submitted_hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<h1>Application Received!</h1>")

    srv = HTTPServer(("127.0.0.1", 0), FormHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        jid = db.insert_job("Backend Engineer", "Acme", "Python " * 40, url=f"http://127.0.0.1:{port}/clean")
        db.update_tailoring(jid, None, str(resume_pdf), None, None, resume_verified=True)

        # 1. Dry-run inspects fields without submitting
        dr = auto_apply.run_auto_apply(jid, mode="dry_run", allow_private=True, log=lambda m: None)
        assert dr["status"] == "dry_run_ok" and len(dr["filled_fields"]) == 4 and not submitted_hits

        # 2. CAPTCHA page refuses to auto-submit
        cap = auto_apply.run_auto_apply(
            jid, mode="auto_submit", target_url=f"http://127.0.0.1:{port}/captcha",
            allow_submit=True, allow_private=True, log=lambda m: None,
        )
        assert cap["status"] == "blocked" and cap["captcha_detected"] is True and not submitted_hits

        # 3. Unanswered required custom question refuses to auto-submit
        unans = auto_apply.run_auto_apply(
            jid, mode="auto_submit", target_url=f"http://127.0.0.1:{port}/custom",
            allow_submit=True, allow_private=True, log=lambda m: None,
        )
        assert unans["status"] == "blocked" and len(unans["unanswered_questions"]) == 1 and not submitted_hits

        # 4. Clean form with explicit opt-in submits cleanly and marks job as applied
        sub = auto_apply.run_auto_apply(
            jid, mode="auto_submit", target_url=f"http://127.0.0.1:{port}/clean",
            allow_submit=True, allow_private=True, log=lambda m: None,
        )
        assert sub["status"] == "submitted" and sub["submitted"] is True
        assert submitted_hits == ["/submit"]
        assert db.get_job(jid)["status"] == "applied"
        assert len(db.get_apply_runs(jid)) == 4
    finally:
        srv.shutdown()
        srv.server_close()


def test_gui_runs_polling_handles_invalid_since_and_apply_assistant_streams_cleanly(temp_db, tmp_path, monkeypatch):
    """Regression: ?since=undefined must not crash do_GET, and UI polling must use r.log / r.log_total."""
    from playwright.sync_api import sync_playwright

    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"target_roles": ["Backend Engineer"]}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", tmp_path / "output")

    # Slow worker that logs 2 lines so polling executes multiple iterations
    def slow_job(payload, log):
        import time as _t
        log("Step 1: checking")
        _t.sleep(0.3)
        log("Step 2: done")
        return {"job_id": payload["job_id"], "message": "Completed cleanly"}

    gui_srv = gui.GuiServer("127.0.0.1", 0, pipeline=slow_job, token="tok123")
    port = gui_srv.server_address[1]
    threading.Thread(target=gui_srv.serve_forever, daemon=True).start()

    try:
        jid = db.insert_job("Backend Engineer", "Acme", "Python " * 40, url="https://www.linkedin.com/jobs/view/123")
        rid = gui_srv.runs.submit({"job_id": jid})

        # ?since=undefined must return 200 (never crash socket with Failed to fetch)
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/runs/{rid}?since=undefined",
            headers={"X-Hunt-Token": "tok123", "Host": f"127.0.0.1:{port}"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            body = json.loads(r.read().decode())
        assert r.status == 200 and "log" in body and "log_total" in body

        # Clicking Run Apply Assistant on a LinkedIn URL shows helpful inline guidance, zero JS errors
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/?job={jid}", wait_until="networkidle")
            page.wait_for_selector("#applyErrBox")
            assert "LinkedIn" in page.locator("#applyErrBox").inner_text()
            assert not errors
            browser.close()
    finally:
        gui_srv.shutdown()
        gui_srv.server_close()


def test_auto_apply_handles_german_recruitee_fields_llm_groups_and_iframes(temp_db, tmp_path, monkeypatch):
    """Verify full-name priority, photo protection, number/date coercion, Apply-tab click, LLM radio/checkbox groups, and iframe forms."""
    from src import llm as llm_mod

    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({
        "compensation": {"minimum_base_salary": 75000, "currency": "EUR"},
        "target_locations": ["Austin", "Remote"],
        "apply": {"notice_period": "2 weeks notice"},
    }, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", tmp_path / "output")

    prof = auto_apply.resolve_candidate_profile()
    assert auto_apply.map_form_field("Vor- und Nachname *", "candidate.name", "text", prof) == ("Alex Rivera", "full_name")
    assert auto_apply.map_form_field("Foto *", "candidate.photo", "file", prof, accept="image/*") == (None, "photo")
    assert auto_apply.map_form_field("Gehaltsvorstellung *", "salary", "number", prof) == ("75000", "salary_expectation")
    start_val, start_key = auto_apply.map_form_field("Ab wann könntest du starten? *", "start", "date", prof)
    assert start_key == "notice_period" and start_val and len(start_val) == 10

    # Mock LLM for screening radio & checkbox groups
    monkeypatch.setattr(llm_mod, "ensure_local_server", lambda *a, **k: True)
    monkeypatch.setattr(llm_mod, "resolve_model", lambda *a, **k: "mock-model")

    def fake_chat_json(sys_p, user_p, **kw):
        import re as _re
        m = _re.search(r"<untrusted_form_fields>\s*(.*?)\s*</untrusted_form_fields>", user_p, _re.S)
        qs = json.loads(m.group(1))
        answers = []
        for q in qs:
            if q["type"] == "radio_group":
                answers.append({"id": q["id"], "choice_label": "Ja", "confidence": "high", "source": "CV", "needs_human": False})
            elif q["type"] == "checkbox_group":
                answers.append({"id": q["id"], "choice_labels": ["Remote Hub"], "confidence": "high", "source": "Preferences", "needs_human": False})
        return {"answers": answers}

    monkeypatch.setattr(llm_mod, "chat_json", fake_chat_json)

    class MultiFormHandler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.path == "/tabbed":
                html = """<!doctype html><html><body>
                  <button id="openBtn" onclick="document.getElementById('frm').style.display='block'">Jetzt Bewerben</button>
                  <form id="frm" style="display:none">
                    <label for="nm">Vor- und Nachname *</label><input id="nm" name="candidate.name" required>
                    <label for="em">E-Mail *</label><input id="em" type="email" name="candidate.email" required>
                    <label for="sal">Gehaltsvorstellung *</label><input id="sal" type="number" name="salary" required>
                    <label for="dt">Ab wann könntest du starten? *</label><input id="dt" type="date" name="start" required>
                    <label for="ph">Foto *</label><input id="ph" type="file" accept="image/*" required>
                    <label for="cv">Lebenslauf *</label><input id="cv" type="file" required>
                    <fieldset><legend>Sprichst du Deutsch? *</legend>
                      <label><input type="radio" name="lang" value="yes" required> Ja</label>
                      <label><input type="radio" name="lang" value="no" required> Nein</label>
                    </fieldset>
                    <fieldset><legend>Standort? *</legend>
                      <label><input type="checkbox" name="loc.0"> Office A</label>
                      <label><input type="checkbox" name="loc.1"> Remote Hub</label>
                    </fieldset>
                    <label><input type="checkbox" name="consent" required> Datenschutzerklärung akzeptieren</label>
                  </form></body></html>"""
                code = 200
            elif self.path == "/iframe-host":
                html = '<!doctype html><html><body><h1>Career Page</h1><iframe src="/iframe-form"></iframe></body></html>'
                code = 200
            elif self.path == "/iframe-form":
                html = '<!doctype html><html><body><form><label for="em">Email</label><input id="em" type="email" required></form></body></html>'
                code = 200
            else:
                html = "<h1>403 Access Denied</h1>"
                code = 403
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

    srv = HTTPServer(("127.0.0.1", 0), MultiFormHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    try:
        resume_pdf = tmp_path / "output" / "resume.pdf"
        resume_pdf.parent.mkdir(parents=True, exist_ok=True)
        resume_pdf.write_bytes(b"%PDF-1.4\n%mock\n")

        jid = db.insert_job("Senior Engineer", "Northstar Demo", "Python " * 40, url=f"http://127.0.0.1:{port}/tabbed")
        db.update_tailoring(jid, None, str(resume_pdf), None, None, resume_verified=True)

        # 1. Tabbed German form with number/date/photo/LLM radio+checkbox groups
        r1 = auto_apply.run_auto_apply(jid, mode="guided", use_llm=True, allow_private=True, headless=True, log=lambda m: None)
        assert r1["status"] == "ready_for_review"
        filled_map = {f["field"]: f["value"] for f in r1["filled_fields"]}
        assert filled_map["Vor- und Nachname *"] == "Alex Rivera"
        assert filled_map["Gehaltsvorstellung *"] == "75000"
        assert filled_map["Lebenslauf *"] == "resume.pdf"
        assert filled_map["Sprichst du Deutsch? *"] == "Ja"
        assert filled_map["Standort? *"] == "Remote Hub"
        # Photo & GDPR consent stay manual (never mis-filled!)
        unans_fields = [u["field"] for u in r1["unanswered_questions"]]
        assert "Foto *" in unans_fields
        assert any("Datenschutzerklärung" in f for f in unans_fields)

        # 2. Iframe-embedded ATS form
        r2 = auto_apply.run_auto_apply(jid, mode="dry_run", target_url=f"http://127.0.0.1:{port}/iframe-host",
                                       use_llm=False, allow_private=True, headless=True, log=lambda m: None)
        assert r2["status"] == "dry_run_ok" and any(f["mapped_to"] == "email" for f in r2["filled_fields"])

        # 3. HTTP 403 WAF returns blocked cleanly
        r3 = auto_apply.run_auto_apply(jid, mode="dry_run", target_url=f"http://127.0.0.1:{port}/waf",
                                       use_llm=False, allow_private=True, headless=True, log=lambda m: None)
        assert r3["status"] == "blocked" and "403" in r3["message"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_gui_inline_editing_for_job_url_documents_and_memory(temp_db, tmp_path, monkeypatch):
    """End-to-end Playwright verification of editing job fields/URL, Apply URL save, cover letter edit, and memory edit."""
    from playwright.sync_api import sync_playwright

    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"target_roles": ["Engineer"]}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", tmp_path / "output")

    jid = db.insert_job(
        "Old Role Title", "Old Co", "We need a Python backend engineer to build APIs and services. " * 6,
        url="https://old-board.example/jobs/old-123", location="Old City",
    )
    cover_md = tmp_path / "output" / "cover_letter.md"
    cover_md.parent.mkdir(parents=True, exist_ok=True)
    cover_md.write_text("Dear Recruiting Team,\n\nOriginal cover letter body text for testing.\n")
    db.update_tailoring(jid, None, None, str(cover_md), None)

    from src import memory as mem_mod
    mem_mod.add_memory("fact", "Notice period", "4 weeks notice")

    gui_srv = gui.GuiServer("127.0.0.1", 0, token="tok123")
    port = gui_srv.server_address[1]
    threading.Thread(target=gui_srv.serve_forever, daemon=True).start()

    console_errors, http_errors = [], []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1360, "height": 900})
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append(str(e)))
            page.on("response", lambda r: http_errors.append(f"{r.status} {r.url}") if r.status >= 400 else None)

            page.goto(f"http://127.0.0.1:{port}/?job={jid}", wait_until="networkidle")
            page.wait_for_selector("#btnEditJob")

            # 1. Edit job title, company, location, and replace board URL with direct career link
            page.click("#btnEditJob")
            page.fill("#editJobTitle", "Senior Cloud Engineer")
            page.fill("#editJobCompany", "Northstar Cloud")
            page.fill("#editJobLocation", "Remote / Austin")
            page.fill("#editJobUrl", "https://careers.northstar.example/o/senior-cloud")
            page.click("#btnSaveJobEdit")
            page.locator('#jobDetail h2:has-text("Senior Cloud Engineer")').wait_for(timeout=10000)

            assert "Senior Cloud Engineer" in page.locator("#jobDetail h2").inner_text()
            primary_href = page.locator('#jobDetail a:has-text("Open job posting")').get_attribute("href")
            assert primary_href == "https://careers.northstar.example/o/senior-cloud"
            assert page.locator("#applyTargetUrl").input_value() == "https://careers.northstar.example/o/senior-cloud"

            # 2. Save a different URL directly from the Apply Assistant Save URL button
            page.fill("#applyTargetUrl", "https://boards.greenhouse.io/northstar/jobs/99")
            with page.expect_response(lambda r: f"/api/jobs/{jid}" in r.url and r.request.method == "POST"):
                page.click("#btnSaveApplyUrl")
            assert db.get_job(jid)["url"] == "https://boards.greenhouse.io/northstar/jobs/99"

            # 3. Edit Cover Letter inline & re-render PDF
            page.click("#btnEditCoverDoc")
            page.locator("#jobDetail textarea.mono").first.fill("Dear Recruiting Team,\n\nEdited cover letter with updated closing.\n")
            page.click('button:has-text("Save & Re-render PDF")')
            page.locator('#jobDetail:has-text("Edited cover letter with updated closing.")').wait_for(timeout=15000)
            assert "Edited cover letter with updated closing." in page.locator("#jobDetail").inner_text()

            # 4. Edit Memory item inline in Saved Facts & Style
            page.click("#navMemory")
            page.wait_for_selector('#memoryList button:has-text("Edit")')
            page.click('#memoryList button:has-text("Edit")')
            page.locator('#memoryList input.input').first.fill("Availability")
            page.locator('#memoryList textarea').first.fill("2 weeks notice")
            page.click('#memoryList button:has-text("Save")')
            page.locator('#memoryList:has-text("Availability")').wait_for(timeout=10000)
            assert "Availability" in page.locator("#memoryList").inner_text()
            assert "2 weeks notice" in page.locator("#memoryList").inner_text()

            browser.close()
    finally:
        gui_srv.shutdown()
        gui_srv.server_close()

    assert not console_errors, console_errors
    assert not http_errors, http_errors


def test_moved_repo_output_paths_resolve_safely_and_cover_textarea_strips_markdown(temp_db, tmp_path, monkeypatch):
    """Files stored with an old repo's output/ prefix still load from the current OUTPUT_DIR, while traversal is blocked."""
    out_root = tmp_path / "output"
    job_dir = out_root / "28_acme_engineer"
    job_dir.mkdir(parents=True)
    (job_dir / "cover_letter.md").write_text("**Acme Corp**\n\nDear Team,\n\nI built **scalable APIs**.\n")
    (job_dir / "cover_letter.pdf").write_bytes(b"%PDF-1.4\n%ok\n")
    monkeypatch.setattr(tailor, "OUTPUT_DIR", out_root)

    # Moved repo path resolves cleanly inside current OUTPUT_DIR
    relocated = gui._safe_file("/old/moved-repo/output/28_acme_engineer/cover_letter.md")
    assert relocated == (job_dir / "cover_letter.md").resolve()

    # Path traversal or outside files are still strictly refused
    outside = tmp_path / "secret.txt"
    outside.write_text("nope")
    assert gui._safe_file(str(outside)) is None
    assert gui._safe_file("/old/output/../secret.txt") is None

    # Markdown formatting is stripped cleanly for plain-text form textareas
    plain = auto_apply._markdown_to_plain("**Acme Corp**\n\n# Heading\n\nI built **scalable APIs**.")
    assert "**" not in plain and "# " not in plain and "Acme Corp" in plain and "scalable APIs" in plain


def test_company_update_syncs_raw_text_and_model_dropdown_resolves_strata_profile(temp_db, tmp_path, monkeypatch):
    """Verify Company: Unknown Company is synced in raw_text, and Strata model discovery sets STRATA_PROFILE."""
    from src import letter as letter_mod
    from src import llm as llm_mod

    # 1. Company edit updates stale "Company: Unknown Company" inside raw_text
    raw = "Title: DevOps Engineer\nCompany: Unknown Company\nLocation: Berlin\n\nBuild CI/CD pipelines. " * 10
    jid = db.insert_job("DevOps Engineer", "Unknown Company", raw, location="Berlin")
    db.update_job_fields(jid, company="Northstar Systems Inc.")
    updated = db.get_job(jid)
    assert updated["company"] == "Northstar Systems Inc."
    assert "Company: Unknown Company" not in updated["raw_text"]
    assert "Company: Northstar Systems Inc." in updated["raw_text"]

    # Even if raw_text still had stale Unknown Company, analyze_job overrides it with the saved company
    seen_prompt = []
    monkeypatch.setattr(llm_mod, "chat_json", lambda s, u, **k: (seen_prompt.append(u), {"company_name": "Unknown Company", "role_title": "DevOps Engineer", "language": "en"})[1])
    out = letter_mod.analyze_job("Platform Engineer", "Northstar Systems Inc.", raw)
    assert out["company_name"] == "Northstar Systems Inc."
    assert "Company: Northstar Systems Inc." in seen_prompt[0]

    # 2. Dynamic Strata profile discovery & automatic STRATA_PROFILE matching for model_override
    pdir = tmp_path / "strata_profiles"
    pdir.mkdir()
    p1 = pdir / "strata-coder.json"
    p2 = pdir / "strata-general.json"
    p1.write_text(json.dumps({"model_name": "coder-model"}))
    p2.write_text(json.dumps({"model_name": "general-test-model"}))
    fake_bin = tmp_path / "strata"
    fake_bin.write_text("#!/bin/sh\n")
    fake_bin.chmod(0o755)

    fake_llm_cfg = {
        "providers": {"evaluation": "strata"},
        "strata": {"base_url": "http://127.0.0.1:8080/v1", "profile_dir": str(pdir), "strata_bin": str(fake_bin), "model": "general-test-model"},
    }
    monkeypatch.setattr("src.llm.discovery.probe_endpoint", lambda *a, **k: {"status": "down", "models": [], "owned_by": set(), "server_hint": None})
    avail = llm_mod.list_available_models("strata", fake_llm_cfg)
    ids = [m["id"] for m in avail["models"]]
    assert "coder-model" in ids and "general-test-model" in ids

    with llm_mod.model_override("general-test-model"):
        cmd, env = llm_mod.strata_server_command(fake_llm_cfg)
        assert env["STRATA_PROFILE"] == str(p2) and cmd[1] == "serve"

    with llm_mod.model_override("coder-model"):
        _, env2 = llm_mod.strata_server_command(fake_llm_cfg)
        assert env2["STRATA_PROFILE"] == str(p1)


def test_outdir_never_writes_outside_base_and_markdown_preview_renders_clean_html(temp_db, tmp_path, monkeypatch):
    """Verify job_output_dir stays inside current OUTPUT_DIR, Re-score unchecked stays skipped, and preview renders bold/headings."""
    from playwright.sync_api import sync_playwright

    from src import outdir, paste

    old_repo_out = tmp_path / "old_repo" / "output" / "28_old_co_role"
    old_repo_out.mkdir(parents=True)
    new_base = tmp_path / "new_repo" / "output"
    new_base.mkdir(parents=True)

    fake_job = {
        "id": 28,
        "company": "Northstar",
        "title": "Platform Engineer",
        "tailored_resume_pdf": str(old_repo_out / "resume.pdf"),
    }
    resolved = outdir.job_output_dir(new_base, fake_job)
    assert resolved.resolve().is_relative_to(new_base.resolve())

    jid = db.insert_job("Platform Engineer", "Northstar", "Docker Kubernetes CI/CD " * 20, location="Remote")
    db.update_evaluation(jid, 76, "B", "Good fit.", ["Docker"], [], [], False)
    db.update_job_fields(jid, company="Northstar Corp")
    assert db.get_job(jid)["evaluation_stale"] == 1
    eval_called = []
    monkeypatch.setattr("src.evaluator.evaluate_pending", lambda *a, **k: (eval_called.append(True), ([], []))[1])
    res = paste.process_job(jid, make_resume=False, make_letter=False, reevaluate=False, force_stale_reeval=False, log=lambda m: None)
    assert res["score"] == 76 and not eval_called

    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"target_roles": ["Platform Engineer"]}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", new_base)
    cov = new_base / "28_northstar_platform" / "cover_letter.md"
    cov.parent.mkdir(parents=True, exist_ok=True)
    cov.write_text("**Northstar Corp**\n\n**Application for Platform Engineer**\n\nDear Team,\n\n- **Kubernetes**: Production experience.\n")
    db.update_tailoring(jid, None, None, str(cov), None)

    gui_srv = gui.GuiServer("127.0.0.1", 0, token="tok123")
    port = gui_srv.server_address[1]
    threading.Thread(target=gui_srv.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(f"http://127.0.0.1:{port}/?job={jid}", wait_until="networkidle")
            page.wait_for_selector(".doc-preview strong")
            preview_text = page.locator(".doc-preview").first.inner_text()
            assert "**" not in preview_text
            assert "Northstar Corp" in preview_text
            browser.close()
    finally:
        gui_srv.shutdown()
        gui_srv.server_close()


def test_vertex_dynamic_discovery_and_model_agnostic_requests(monkeypatch):
    from src import llm as llm_mod

    monkeypatch.setattr(
        "src.llm.discovery.discover_vertex_models",
        lambda cfg: {
            "models": [{"id": "acme-pub/acme-chat-v1", "source": "available", "running": False, "max_output_tokens": 32768}],
            "auth_required": False,
            "auth_message": "",
        },
    )
    monkeypatch.setattr("src.llm.discovery.google_auth_status", lambda cfg: {"connected": True, "method": "oauth", "project_id": "demo-proj"})
    avail = llm_mod.list_available_models("vertex", {"vertex": {"project_id": "demo-proj", "model": "partner-pub/partner-model-v2"}})
    ids = [m["id"] for m in avail["models"]]
    assert ids == ["partner-pub/partner-model-v2", "acme-pub/acme-chat-v1"]
    assert avail["auth_required"] is False

    assert llm_mod.normalize_vertex_model("acme-pub/acme-chat-v1") == "acme-pub/acme-chat-v1"

    monkeypatch.setattr("src.llm.cloud.get_google_credentials", lambda cfg: ("tok-123", "my-gcp-project"))
    seen = []
    monkeypatch.setattr(
        "src.llm.cloud.post_json",
        lambda url, body, timeout, headers: (
            seen.append((url, body)),
            {"choices": [{"finish_reason": "stop", "message": {"content": "hello"}}]},
        )[1],
    )
    fake_cfg = {"providers": {"evaluation": "vertex"}, "vertex": {"project_id": "my-gcp-project", "model": "acme-pub/acme-chat-v1"}, "num_predict": 2048}
    monkeypatch.setattr("src.llm.discovery.load_prefs", lambda: {"llm": fake_cfg})
    with llm_mod.provider_override("vertex"), llm_mod.model_override("acme-pub/acme-chat-v1"):
        out = llm_mod.chat_text("sys", "usr", task="evaluation")
    assert out == "hello"
    _, sent_body = seen[0]
    assert sent_body["model"] == "acme-pub/acme-chat-v1"
    assert "chat_template_kwargs" not in sent_body
    assert sent_body["max_tokens"] <= 65535


def test_editing_company_or_title_renames_output_folder_and_updates_db_paths(temp_db, tmp_path, monkeypatch):
    from src import outdir

    out_root = tmp_path / "output"
    old_dir = out_root / "28_unknown-company_junior-devops"
    old_dir.mkdir(parents=True)
    cov_md = old_dir / "cover_letter.md"
    cov_pdf = old_dir / "cover_letter.pdf"
    res_pdf = old_dir / "resume.pdf"
    cov_md.write_text("Dear Team,\n\nHello.\n")
    cov_pdf.write_bytes(b"%PDF-1.4\n")
    res_pdf.write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(tailor, "OUTPUT_DIR", out_root)

    jid = db.insert_job("Junior DevOps", "Unknown Company", "Body " * 40, location="Berlin")
    db.update_tailoring(jid, None, str(res_pdf), str(cov_md), str(cov_pdf))

    db.update_job_fields(jid, company="Northstar Systems Inc.")
    renamed = outdir.sync_job_output_dir(out_root, jid)
    assert renamed is not None
    assert "northstar-systems-inc" in renamed.name
    assert not old_dir.exists()
    assert (renamed / "cover_letter.pdf").is_file()
    row = db.get_job(jid)
    assert row["cover_letter_pdf"] == str(renamed / "cover_letter.pdf")
    assert row["tailored_resume_pdf"] == str(renamed / "resume.pdf")


def test_gui_interview_and_offer_stage_tracking_and_filtering(temp_db, tmp_path, monkeypatch):
    """Verify clicking Interviewing & Offer inside Application Status saves structured details and matches stage filters."""
    from playwright.sync_api import sync_playwright

    rp = tmp_path / "master_resume.md"
    rp.write_text(SAMPLE_CV)
    pp = tmp_path / "preferences.yaml"
    config.save_preferences({"target_roles": ["Engineer"]}, pp)
    monkeypatch.setattr(config, "RESUME_PATH", rp)
    monkeypatch.setattr(config, "PREFS_PATH", pp)

    jid = db.insert_job("Senior Cloud Engineer", "Acme", "Python Kubernetes " * 25, location="Remote")
    gui_srv = gui.GuiServer("127.0.0.1", 0, token="tok123")
    port = gui_srv.server_address[1]
    threading.Thread(target=gui_srv.serve_forever, daemon=True).start()

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 1360, "height": 900})
            page.goto(f"http://127.0.0.1:{port}/?job={jid}", wait_until="networkidle")
            page.wait_for_selector('[data-set-stage="interviewing"]')

            # Click Interviewing stage -> interview details box appears -> save date & round
            page.click('[data-set-stage="interviewing"]')
            page.wait_for_selector("#interviewDetailsBox", state="visible")
            page.fill("#interviewDateInp", "2026-12-20")
            page.fill("#interviewStageInp", "Technical Round 1")
            page.click("#btnSaveInterview")
            page.wait_for_timeout(300)
            row = db.get_job(jid)
            assert row["status"] == "interviewing" and row["interview_stage"] == "Technical Round 1" and row["interview_at"] == "2026-12-20"

            # Filter left list by Interviewing -> job appears
            page.click('#stageFilters [data-stage="interviewing"]')
            page.wait_for_timeout(250)
            assert "Senior Cloud Engineer" in page.locator("#jobList").inner_text()

            # Click Offer stage -> offer details box appears -> save compensation & deadline
            page.click('[data-set-stage="offer"]')
            page.wait_for_selector("#offerDetailsBox", state="visible")
            page.fill("#offerAmountInp", "90,000 EUR")
            page.fill("#offerDeadlineInp", "2026-12-30")
            page.click("#btnSaveOffer")
            page.wait_for_timeout(300)
            row2 = db.get_job(jid)
            assert row2["status"] == "offer" and row2["offer_amount"] == "90,000 EUR" and row2["offer_deadline"] == "2026-12-30"

            # Filter left list by Offer -> job appears
            page.click('#stageFilters [data-stage="offer"]')
            page.wait_for_timeout(250)
            assert "Senior Cloud Engineer" in page.locator("#jobList").inner_text()

            browser.close()
    finally:
        gui_srv.shutdown()
        gui_srv.server_close()
