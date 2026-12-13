"""Comprehensive tests for Phases 2–6: generic config, onboarding, discovery inbox triage,
adaptive local RAG memory, smart hints, hint fidelity, non-DevOps profiles, and cancellation.
"""

from __future__ import annotations

import base64
import json
import threading
import time
from datetime import date
from pathlib import Path

import pytest

from src import config, db, gui, letter, memory, onboarding
from src.cv import experience_years, parse_cv
from src.evaluator import candidate_experience_line
from src.normalize import Posting, location_verdict, remote_region_ok
from src.sources.common import KnownJobs, SourceStats, ingest

AUTH = {"X-Token": "tok123"}
DESIGNER_CV = """# Jordan Lee

## Contact Information
- **Name**: Jordan Lee
- **Email**: jordan.lee@example.com

## Professional Profile
Senior Product Designer crafting accessible SaaS interfaces and design systems.

## Experience

### Senior Product Designer | Studio North | 01.2023 – Present
- **Design Systems**: Built and maintained a multi-brand Figma component library used by 18 engineers.
- **User Research**: Led 40+ usability sessions driving a 28% lift in onboarding completion.

### UX Designer | PixelCraft Ltd | 01.2020 – 12.2022
- **Checkout Redesign**: Streamlined checkout flows and mobile accessibility across iOS and web.

## Education
- **B.A. Interaction Design** | University of the Arts | 2016 – 2019

## Core Competencies

### Design & Prototyping
Figma, Design Systems, Prototyping, Accessibility (WCAG), User Research

## Languages
- **English**: Native
"""


# ─────────────────────────── Config & Onboarding ───────────────────────────

def test_example_preferences_validate_and_missing_file_uses_defaults(tmp_path):
    example = Path(__file__).parents[1] / "data.example" / "preferences.yaml"
    loaded = config.load_preferences(example)
    assert loaded["target_roles"] and loaded["compensation"]["currency"] == "USD"

    missing = config.load_preferences(tmp_path / "does_not_exist.yaml")
    assert missing["tailoring"]["threshold_score"] == 75
    assert missing["tailoring"]["output_language"] == "auto"

    with pytest.raises(ValueError):
        config.validate_preferences({"tailoring": {"output_language": "fr"}})


def test_generic_non_devops_profile_works_end_to_end():
    cv = parse_cv(DESIGNER_CV)
    yrs = experience_years(cv, date(2026, 1, 1), role_keywords=["product designer", "ux"])
    assert yrs["primary"] == 6.1 and yrs["total"] == 6.1
    line = candidate_experience_line(cv, date(2026, 1, 1), field="Product Design", role_keywords=["product designer", "ux"])
    assert "Product Design" in line and "6.1 years" in line

    uk_kw = {"region_terms": ["london", "manchester"], "region_label": "UK", "remote_eligible_regions": ["uk", "united kingdom", "europe"]}
    assert location_verdict("London, UK", **uk_kw)[0] is True
    assert location_verdict("New York, US", **uk_kw)[0] is False
    assert location_verdict("Remote — UK", **uk_kw)[0] is True
    assert remote_region_ok("UK only", ["uk"]) is True
    assert remote_region_ok("US only", ["uk"]) is False


def test_onboarding_cv_structuring_and_cover_letter_style_extraction():
    raw_cv = (
        "Jordan Lee\njordan@example.com\n+44 20 7946 0958\n\n"
        "Experience\nSenior Product Designer | Studio North | 01.2023 - Present\n"
        "- Built accessible Figma design systems\n\n"
        "Skills\nFigma, Prototyping, WCAG\n\n"
        "Languages\nEnglish: Native\n"
    )
    res = onboarding.structure_cv_markdown(raw_cv)
    assert "## Contact Information" in res["markdown"]
    assert res["summary"]["name"] == "Jordan Lee"
    assert res["summary"]["experiences"] == 1

    sample_letter = (
        "Dear Recruiting Team,\n\n"
        "I am excited to apply for the Senior Product Designer role. My focus on accessible "
        "design systems directly aligns with your product roadmap.\n\n"
        "At Studio North, I partnered closely with engineering to ship a shared Figma library.\n\n"
        "I would love to discuss how I can contribute to your team."
    )
    analyzed = onboarding.analyze_cover_letter_sample(sample_letter, filename="past_letter.txt")
    assert analyzed["word_count"] > 30
    assert analyzed["style_notes"]
    assert "style inspiration only" in analyzed["disclaimer"].lower()


# ─────────────────────────── Discovery Inbox & Triage ──────────────────────

def test_discovery_inbox_approve_dismiss_and_no_resurface(temp_db):
    body = ("We are looking for a Senior Product Designer to own our Figma design system, conduct user research, "
            "and collaborate with product and engineering teams across web applications. ") * 3
    p = Posting(
        title="Senior Product Designer", company="Acme Design Co", url="https://jobs.example/design-1",
        source="remotive", location="Remote — Worldwide", body=body, remote=True,
    )
    cfg = {"title_must_match_any": ["designer"], "title_exclude": [], "max_age_days": 30}
    stats = ingest([p], cfg, limit=10, log=lambda m: None, known=KnownJobs(), stats=SourceStats("remotive"))
    assert stats.new == 1
    jid = stats.new_ids[0]

    # Lands in Inbox, NOT in saved Pipeline
    assert db.get_triage_counts() == {"inbox": 1, "saved": 0, "dismissed": 0}
    assert len(db.get_jobs_by_triage("inbox")) == 1
    assert len(db.get_jobs_by_triage("saved")) == 0

    # Dismissing keeps it out of Pipeline AND prevents future searches from resurfacing it
    db.dismiss_job(jid, reason="Not interested")
    assert db.get_triage_counts() == {"inbox": 0, "saved": 0, "dismissed": 1}
    stats2 = ingest([p], cfg, limit=10, log=lambda m: None, known=KnownJobs(), stats=SourceStats("remotive"))
    assert stats2.new == 0 and stats2.duplicates == 1

    # Restore -> Inbox -> Approve -> Saved Pipeline
    db.restore_job(jid)
    assert db.get_triage_counts()["inbox"] == 1
    db.approve_job(jid)
    assert db.get_triage_counts() == {"inbox": 0, "saved": 1, "dismissed": 0}


# ─────────────────────────── Local RAG Memory ──────────────────────────────

def test_memory_crud_bm25_retrieval_and_triage_insights(temp_db):
    f1 = memory.add_memory("fact", "Prometheus monitoring", "Hands-on Prometheus and Grafana alerting setup.", pinned=False)
    f2 = memory.add_memory("fact", "Availability", "Available with 4 weeks notice.", pinned=True)
    s1 = memory.add_memory("style_sample", "Direct opening style", "Open with concrete product impact.", pinned=False)

    assert len(memory.list_memory()) == 3
    assert len(memory.list_memory("fact")) == 2

    hits = memory.retrieve("Looking for Prometheus alerting and Grafana dashboards", kind="fact", top_k=3)
    assert hits[0]["id"] == f2["id"]  # pinned always prioritized
    assert any(h["id"] == f1["id"] for h in hits)

    facts_md = memory.memory_facts_section("Prometheus Grafana observability")
    assert "Prometheus monitoring" in facts_md and memory.MEMORY_FACTS_TITLE in facts_md

    style_md = memory.style_samples_block("Direct opening style")
    assert "STYLE & TONE INSPIRATION ONLY" in style_md and "Open with concrete product impact" in style_md

    updated = memory.update_memory(f1["id"], pinned=True, topic="Prometheus & Grafana")
    assert updated["pinned"] is True and updated["topic"] == "Prometheus & Grafana"
    assert memory.delete_memory(s1["id"]) is True

    # Triage feedback learning
    j1 = db.insert_job("Backend Python Engineer", "Alpha", "Python FastAPI PostgreSQL " * 20, location="Remote", triage_state="inbox")
    j2 = db.insert_job("Frontend Angular Dev", "Beta", "Angular CSS HTML " * 20, location="On-site", triage_state="inbox")
    memory.record_triage_feedback(j1, "approve")
    memory.record_triage_feedback(j2, "dismiss")
    ins = memory.learned_insights()
    assert ins["total_decisions"] == 2 and ins["approves"] == 1 and ins["dismisses"] == 1
    assert any(s["keyword"] == "Python" for s in ins["liked_signals"])


# ─────────────────────────── Hint Fidelity & Cancellation ──────────────────

def test_relevant_hint_terms_only_selects_posting_relevant_topics():
    posting = "We use Prometheus, Grafana, and Kubernetes for our production services."
    hint = "I have hands-on Prometheus experience and also used Redis in a side project."
    assert letter.relevant_hint_terms(hint, posting) == ["Prometheus"]


def test_run_manager_cancels_queued_and_running_jobs_reliably(temp_db):
    j1 = db.insert_job("Role 1", "Co 1", "Body " * 50)
    j2 = db.insert_job("Role 2", "Co 2", "Body " * 50)
    j3 = db.insert_job("Role 3", "Co 3", "Body " * 50)
    started = threading.Event()
    release = threading.Event()

    def slow_pipeline(payload, log):
        if payload.get("job_id") == j1:
            started.set()
            release.wait(timeout=3)
        return {"job_id": payload.get("job_id")}

    mgr = gui.RunManager(pipeline=slow_pipeline)
    r1 = mgr.submit({"job_id": j1})
    assert started.wait(timeout=2)
    r2 = mgr.submit({"job_id": j2})

    # Cancel queued run r2 immediately
    assert mgr.cancel(r2) == "cancelled"
    assert mgr.get(r2)["status"] == "cancelled"

    # Cancel running run r1
    assert mgr.cancel(r1) in ("running", "cancelling")
    release.set()
    deadline = time.time() + 2
    while time.time() < deadline and mgr.get(r1)["status"] == "running":
        time.sleep(0.02)
    assert mgr.get(r1)["status"] in ("cancelled", "done")

    # Subsequent run still executes cleanly
    r3 = mgr.submit({"job_id": j3})
    deadline = time.time() + 2
    while time.time() < deadline and mgr.get(r3)["status"] in ("queued", "running"):
        time.sleep(0.02)
    assert mgr.get(r3)["status"] == "done" and mgr.get(r3)["result"] == {"job_id": j3}


# ─────────────────────────── GUI API Integration ───────────────────────────

def test_gui_inbox_memory_hints_and_onboarding_endpoints(temp_db, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "PREFS_PATH", tmp_path / "preferences.yaml")
    monkeypatch.setattr(config, "RESUME_PATH", tmp_path / "master_resume.md")

    server = gui.GuiServer("127.0.0.1", 0, pipeline=lambda p, log: {"job_id": p["job_id"]}, token="tok123")
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    import urllib.request

    def req(method, path, body=None):
        headers = {"X-Hunt-Token": "tok123", "Host": f"127.0.0.1:{port}"}
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method)
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode())

    try:
        # 1. Onboarding config starts un-onboarded
        st, cfg = req("GET", "/api/config")
        assert st == 200 and cfg["onboarded"] is False

        # Upload CV + Save CV + Save Preferences -> onboarded!
        b64_cv = base64.b64encode(DESIGNER_CV.encode()).decode()
        st, up = req("POST", "/api/config/upload-cv", {"filename": "cv.md", "content_base64": b64_cv})
        assert st == 200 and up["summary"]["name"] == "Jordan Lee"

        st, saved_cv = req("POST", "/api/config/cv", {"markdown": up["markdown"]})
        assert st == 200 and saved_cv["saved"] is True

        st, saved_prefs = req("POST", "/api/config/preferences", {"target_roles": ["Product Designer"]})
        assert st == 200 and saved_prefs["onboarded"] is True

        # Upload past cover letter -> style sample saved to memory
        b64_lt = base64.b64encode(b"Dear Team,\n\nI love building accessible interfaces for real users.\n\nBest, Jordan").decode()
        st, lt = req("POST", "/api/config/upload-letter", {"filename": "old.txt", "content_base64": b64_lt})
        assert st == 200 and lt["memory_item"]["kind"] == "style_sample"

        # 2. Memory API
        st, mem = req("POST", "/api/memory", {"kind": "fact", "topic": "Accessibility", "content": "WCAG AA audits", "pinned": True})
        assert st == 201 and mem["pinned"] is True
        st, all_mem = req("GET", "/api/memory")
        assert st == 200 and len(all_mem["items"]) == 2

        # 3. Inbox triage -> Approve -> Pipeline -> Hint Suggestions -> Status & Note
        jid = db.insert_job("Product Designer", "Acme", "Figma WCAG Prototyping " * 25, location="Remote", triage_state="inbox")
        st, inbox = req("GET", "/api/inbox")
        assert st == 200 and len(inbox["jobs"]) == 1

        st, appr = req("POST", f"/api/inbox/{jid}/approve", {"tailor": False})
        assert st == 200 and appr["counts"]["saved"] == 1 and appr["counts"]["inbox"] == 0

        st, sugg = req("GET", f"/api/jobs/{jid}/hint-suggestions")
        assert st == 200 and sugg["presets"] and any(m["topic"] == "Accessibility" for m in sugg["memory_facts"])

        st, updated = req("POST", f"/api/jobs/{jid}/status", {"status": "interviewing", "note": "Phone screen booked"})
        assert st == 200 and updated["status"] == "interviewing" and len(updated["history"]) == 1

        # 4. Duplicate job links (trailing slash / case differences) are deduplicated
        db.add_job_link(jid, "https://example.com/jobs/10")
        db.add_job_link(jid, "https://example.com/jobs/10/")
        st, view = req("GET", f"/api/jobs/{jid}")
        assert st == 200 and len(view["links"]) == 1
    finally:
        server.shutdown()
        server.server_close()


# ─────────────────────────── International Sources ─────────────────────────

def test_international_sources_normalize_and_ingest(temp_db, monkeypatch):
    from src.sources import ats, global_boards

    # Himalayas
    p_him = global_boards.normalize_himalayas({
        "title": "Product Designer",
        "companyName": "GlobalCo",
        "applicationLink": "https://himalayas.app/jobs/1",
        "locationRestrictions": ["United Kingdom", "Europe"],
        "description": "<p>Design systems and accessible web interfaces across global product teams.</p>" * 8,
        "minSalary": 90000,
        "maxSalary": 120000,
        "currency": "USD",
    })
    assert p_him.source == "himalayas" and p_him.remote is True and "United Kingdom" in p_him.location

    # Jobicy
    p_job = global_boards.normalize_jobicy({
        "jobTitle": "Senior Backend Engineer",
        "companyName": "RemoteCorp",
        "url": "https://jobicy.com/jobs/2",
        "jobGeo": "Anywhere",
        "jobDescription": "<p>Python APIs and PostgreSQL services for worldwide customers.</p>" * 8,
        "annualSalaryMin": 110000,
        "annualSalaryMax": 140000,
        "salaryCurrency": "USD",
    })
    assert p_job.source == "jobicy" and p_job.remote is True and "Anywhere" in p_job.location

    # We Work Remotely RSS
    rss = b"""<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><item>
      <title>Acme Labs: Staff Frontend Engineer</title>
      <link>https://weworkremotely.com/jobs/3</link>
      <region>Anywhere in the World</region>
      <category>Full-Stack Programming</category>
      <description>&lt;p&gt;Build fast React and TypeScript interfaces for our global team.&lt;/p&gt;</description>
    </item></channel></rss>"""
    wwr = global_boards.parse_wwr_rss(rss)
    assert len(wwr) == 1 and wwr[0].company == "Acme Labs" and wwr[0].title == "Staff Frontend Engineer"

    # Adzuna (US / UK multi-country)
    p_adz = global_boards.normalize_adzuna({
        "title": "Data Analyst",
        "company": {"display_name": "BrightData UK"},
        "location": {"display_name": "London, UK"},
        "redirect_url": "https://adzuna.co.uk/jobs/4",
        "description": "SQL, Python, and BI dashboards.",
        "salary_min": 65000,
        "salary_max": 80000,
    }, "gb")
    assert p_adz.source == "adzuna" and p_adz.location == "London, UK"

    # Ashby ATS
    p_ashby = ats.normalize_ashby({
        "title": "Platform Engineer",
        "location": "New York / Remote",
        "isRemote": True,
        "jobUrl": "https://jobs.ashbyhq.com/linear/1",
        "descriptionHtml": "<p>Build developer infrastructure.</p>",
        "department": "Engineering",
    }, {"name": "Linear", "slug": "linear"})
    assert p_ashby.source == "ashby" and p_ashby.remote is True and p_ashby.company == "Linear"

    # Adzuna gracefully skips when no API keys are configured
    monkeypatch.delenv("ADZUNA_APP_ID", raising=False)
    monkeypatch.delenv("ADZUNA_APP_KEY", raising=False)
    st = global_boards.discover_adzuna({}, log=lambda m: None)
    assert st.errors == 0 and st.new == 0


def test_llm_cv_structuring_and_format_endpoint(gui_env, monkeypatch):
    from src import llm as llm_mod

    raw_unstructured = (
        "Jordan Lee\njordan.lee@example.com\n"
        "Staff Backend Engineer at Orbit Cloud from 2022 to Present.\n"
        "Built Go and Python microservices on Kubernetes with PostgreSQL.\n"
        "Skills: Go, Python, Kubernetes, PostgreSQL.\n"
    )
    formatted_md = (
        "# Jordan Lee\n\n"
        "## Contact Information\n- **Name**: Jordan Lee\n- **Email**: jordan.lee@example.com\n\n"
        "## Professional Profile\nStaff Backend Engineer specializing in Go, Python, and Kubernetes.\n\n"
        "## Experience\n\n### Staff Backend Engineer | Orbit Cloud | 01.2022 – Present\n"
        "- **Backend Services**: Built Go and Python microservices on Kubernetes with PostgreSQL.\n\n"
        "## Core Competencies\n\n### Backend & Cloud\nGo, Python, Kubernetes, PostgreSQL\n"
    )
    monkeypatch.setattr(llm_mod, "ensure_local_server", lambda tasks, **kw: True)
    monkeypatch.setattr(llm_mod, "chat_text", lambda sys, usr, **kw: f"```markdown\n{formatted_md}```")

    res = onboarding.structure_cv_with_llm(raw_unstructured)
    assert res["method"] == "llm"
    assert res["summary"]["name"] == "Jordan Lee"
    assert res["summary"]["experiences"] == 1
    assert res["summary"]["skill_groups"] == 1

    # Explicit Format CV with AI always invokes LLM even if headings/placeholders already exist
    mangled = "## Experience\n\n### Engineer | Employer | 01.2022 – Present\n- Worked at Orbit Cloud.\n"
    assert onboarding._is_already_structured(mangled) is False
    status, body = gui_env.call(
        "POST",
        "/api/config/format-cv",
        {"text": mangled},
        headers={"X-Hunt-Token": "tok123", "Content-Type": "application/json"},
    )
    assert status == 200
    parsed = json.loads(body)
    assert parsed["method"] == "llm" and "Orbit Cloud" in parsed["markdown"] and parsed["summary"]["experiences"] == 1

    # When LLM is unavailable, preserve raw extracted text verbatim instead of inserting fake Employer placeholders
    monkeypatch.setattr(llm_mod, "chat_text", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    fb = onboarding.structure_cv_with_llm(raw_unstructured)
    assert fb["method"] == "raw" and "offline" in fb["llm_error"]
    assert "Orbit Cloud" in fb["markdown"] and "| Employer |" not in fb["markdown"]


def test_flexible_preferences_normalization_company_link_extraction_and_photo_upload(gui_env, tmp_path, monkeypatch):
    import base64

    from src import config, linkimport
    from src import llm as llm_mod

    # 1. Flexible user preferences: deterministic cleanup + LLM polish
    messy = {
        "target_roles": ["software engineer, backend engineer; platform engineer"],
        "target_locations": ["berlin; munich"],
        "compensation": {"minimum_base_salary": 75000, "currency": "€"},
        "discovery": {"remote_eligible_regions": ["Germany, EU"]},
    }
    det = onboarding.normalize_preferences_flexible(messy)
    assert det["target_roles"] == ["software engineer", "backend engineer", "platform engineer"]
    assert det["target_locations"] == ["berlin", "munich"]
    assert det["compensation"]["currency"] == "EUR"
    assert det["discovery"]["remote_eligible_regions"] == ["germany", "eu"]

    monkeypatch.setattr(llm_mod, "check_local", lambda tasks: True)
    monkeypatch.setattr(
        llm_mod,
        "chat_json",
        lambda sys, usr, **kw: {
            "target_roles": ["Software Engineer", "Backend Engineer", "Platform Engineer"],
            "target_locations": ["Berlin", "Munich"],
            "currency": "EUR",
            "region_label": "Berlin / Munich",
            "region_terms": ["berlin", "munich", "münchen"],
            "discovery_locations": ["Berlin", "Munich"],
            "remote_eligible_regions": ["germany", "deutschland", "eu"],
            "experience_field": "Software Engineering",
            "role_keywords": ["software", "backend", "platform"],
        },
    )
    polished, used_llm = onboarding.normalize_preferences_with_llm(messy)
    assert used_llm is True
    assert polished["target_locations"] == ["Berlin", "Munich"]
    assert "münchen" in polished["discovery"]["region_terms"]

    # 2. Company name extraction from job links (prefers real company over DNS hostname)
    html = (
        "<html><head><title>Junior Operations Manager - Northstar Logistics Careers</title>"
        '<meta property="og:site_name" content="Northstar Logistics">'
        "</head><body><main><h1>Junior Operations Manager</h1><p>"
        + ("Manage daily operations and carrier coordination across hubs. " * 12)
        + "</p></main></body></html>"
    )
    posting = linkimport.extract_posting(html, "https://jobs.northstar-portal.example/role/42", "link")
    assert posting.company == "Northstar Logistics"

    # 3. CV Profile Photo upload / preview / delete
    data_dir = tmp_path / "photo_data"
    monkeypatch.setattr(config, "DATA_DIR", data_dir)
    monkeypatch.setattr(config, "PREFS_PATH", data_dir / "preferences.yaml")
    auth_hdr = {"X-Hunt-Token": "tok123", "Content-Type": "application/json"}

    # Reject non-image bytes
    st_bad, _ = gui_env.call(
        "POST", "/api/config/upload-photo",
        {"filename": "bad.txt", "content_base64": base64.b64encode(b"not an image").decode()},
        headers=auth_hdr,
    )
    assert st_bad == 400

    # Accept valid PNG
    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    st_ok, body = gui_env.call(
        "POST", "/api/config/upload-photo",
        {"filename": "me.png", "content_base64": base64.b64encode(png_bytes).decode()},
        headers=auth_hdr,
    )
    assert st_ok == 200 and json.loads(body)["has_photo"] is True
    st_get, img_body = gui_env.call("GET", "/api/config/photo", headers={"X-Hunt-Token": "tok123"})
    assert st_get == 200 and img_body == png_bytes

    st_del, _ = gui_env.call("DELETE", "/api/config/photo", headers={"X-Hunt-Token": "tok123"})
    assert st_del == 200
    assert gui_env.call("GET", "/api/config/photo", headers={"X-Hunt-Token": "tok123"})[0] == 404
