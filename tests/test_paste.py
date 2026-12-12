"""Paste import: verbatim-only metadata, overrides, fallbacks, dedupe and the one-job pipeline."""

import io
from types import SimpleNamespace

import pytest

from src import db, linkimport, paste
from src.linkimport import LinkUnavailable
from src.normalize import Posting

POSTING = """DevOps Engineer (m/w/d) – Kubernetes & GitLab CI
Beispiel Systems GmbH · Austin (hybrid)

Deine Aufgaben: Du betreibst unsere Kubernetes-Plattform, baust CI/CD-Pipelines mit GitLab CI und automatisierst mit Python.
Dein Profil: Erfahrung mit Docker, Terraform und Monitoring. Ansprechpartnerin: Frau Anna Muster, anna.muster@beispiel.example
Wir bieten ein Team in Austin, flexible Arbeitszeiten und Weiterbildung. Bewirb dich jetzt über LinkedIn oder Glassdoor.
"""


def _llm(**data):
    return lambda *a, **k: {"title": None, "company": None, "location": None, "contact_name": None, **data}


def test_metadata_must_appear_verbatim_in_the_text_so_the_model_cannot_invent_a_company():
    meta = paste.extract_metadata(POSTING, _llm(title="DevOps Engineer (m/w/d) – Kubernetes & GitLab CI",
                                                company="Totally Invented AG", location="Austin (hybrid)",
                                                contact_name="Frau Anna Muster"))
    assert meta["title"].startswith("DevOps Engineer") and meta["location"] == "Austin (hybrid)"
    assert meta["contact_name"] == "Frau Anna Muster"
    assert meta["company"] == "Beispiel Systems GmbH"            # LLM value rejected → regex finds the real legal-form name


def test_job_board_names_are_never_the_company_and_llm_failure_falls_back_to_regex():
    assert paste.extract_metadata(POSTING, _llm(company="LinkedIn"))["company"] == "Beispiel Systems GmbH"

    def broken(*a, **k):
        raise RuntimeError("llm down")
    meta = paste.extract_metadata(POSTING, broken)
    assert meta["title"].startswith("DevOps Engineer") and meta["company"] == "Beispiel Systems GmbH"


@pytest.mark.parametrize("model_title", [None, "https://jobs.example.org/devops-engineer",
                                         "devops-engineer"])
def test_link_and_its_slug_are_never_extracted_as_job_title(model_title):
    text = "https://jobs.example.org/devops-engineer\n" + POSTING
    meta = paste.extract_metadata(text, _llm(title=model_title))
    assert meta["title"] == "DevOps Engineer (m/w/d) – Kubernetes & GitLab CI"


def test_www_link_is_not_used_as_a_title():
    meta = paste.extract_metadata("www.example.org/devops-engineer\n" + POSTING, _llm())
    assert meta["title"] == "DevOps Engineer (m/w/d) – Kubernetes & GitLab CI"


def test_explicit_url_is_not_accepted_as_a_title(temp_db):
    with pytest.raises(ValueError, match="title"):
        paste.import_pasted(POSTING, title="https://jobs.example.org/devops-engineer", chat_json=_llm())


def test_existing_url_title_is_recovered_only_from_a_repeated_posting_title():
    url = "https://jobs.example.org/devops-engineer"
    text = (f"## Linked job posting\nA description of the job.\n\n## Original saved posting\n"
            f"Title: {url}\nCompany: Example GmbH\nSource URL: {url}\n"
            "Example GmbH logo\nDevOps Engineer* Linux\nExample GmbH\nDevOps Engineer* Linux\n")
    assert paste.recover_posting_title(text) == "DevOps Engineer* Linux"
    assert paste.recover_posting_title(text.replace("DevOps Engineer* Linux\n", "", 1)) is None


def test_import_stores_detected_fields_contact_and_clean_text(temp_db):
    r = paste.import_pasted(POSTING, chat_json=_llm(contact_name="Frau Anna Muster", location="Austin (hybrid)"))
    assert r["new"] and r["company"] == "Beispiel Systems GmbH" and r["location"] == "Austin (hybrid)"
    row = db.get_job(r["id"])
    assert row["source"] == "paste" and row["contact_name"] == "Frau Anna Muster" and "Kubernetes-Plattform" in row["raw_text"]
    assert "Company: Beispiel Systems GmbH" in row["raw_text"]


def test_flags_override_detection_and_pasting_twice_does_not_duplicate(temp_db):
    first = paste.import_pasted(POSTING, title="Platform Engineer", company="Andere AG", location="Köln", chat_json=_llm())
    assert (first["title"], first["company"], first["location"]) == ("Platform Engineer", "Andere AG", "Köln")
    again = paste.import_pasted(POSTING, title="Platform Engineer", company="Andere AG", location="Köln", chat_json=_llm())
    assert again["id"] == first["id"] and again["new"] is False and len(db.get_all_jobs()) == 1


def test_missing_title_or_company_is_asked_interactively_else_defaults(temp_db):
    text = "Wir suchen Verstärkung für unser Team. " * 12
    asked = []
    r = paste.import_pasted(text, ask=lambda q: asked.append(q) or ("Cloud Engineer" if "title" in q else "Muster GmbH"),
                            chat_json=_llm())
    assert (r["title"], r["company"]) == ("Cloud Engineer", "Muster GmbH") and len(asked) == 2
    r2 = paste.import_pasted(text + "anders", chat_json=_llm())
    assert (r2["title"], r2["company"]) == ("Unknown Role", "Unknown Company")


def test_too_short_text_is_rejected(temp_db):
    with pytest.raises(ValueError, match="too short"):
        paste.import_pasted("Kurzer Text", chat_json=_llm())


def test_too_short_text_without_a_link_points_at_the_link_option(temp_db):
    with pytest.raises(ValueError, match="job link"):
        paste.import_pasted("Kurzer Text", chat_json=_llm())


def test_pasting_only_a_link_imports_the_posting_from_the_page(temp_db, monkeypatch):
    """A paste that is just a link is read from the page instead of being rejected as too short."""
    url = "https://jobs.example.org/devops/1"
    fetched = []
    monkeypatch.setattr(linkimport, "check_url", lambda u, **kw: u)
    monkeypatch.setattr(linkimport, "fetch_posting", lambda u, **kw: fetched.append(u) or Posting(
        title="DevOps Engineer", company="Beispiel AG", url=u, source="link", location="Austin",
        body="Kubernetes, Terraform and GitLab CI. " * 20))
    r = paste.import_pasted(url, chat_json=_llm())
    assert r["from_link"] is True and len(fetched) == 1
    assert (r["title"], r["company"], r["location"]) == ("DevOps Engineer", "Beispiel AG", "Austin")
    row = db.get_job(r["id"])
    assert row["raw_text"].startswith("Title: DevOps Engineer") and "Kubernetes" in row["raw_text"]
    assert db.get_job_links(r["id"])[0]["fetched"] == 1   # stored → enrichment must not read it again


def test_pasting_an_already_tracked_link_returns_the_job_without_fetching(temp_db, monkeypatch):
    url = "https://jobs.example.org/devops/1"
    fetched = []
    monkeypatch.setattr(linkimport, "check_url", lambda u, **kw: u)
    monkeypatch.setattr(linkimport, "fetch_posting", lambda u, **kw: fetched.append(u) or Posting(
        title="DevOps Engineer", company="Beispiel AG", url=u, source="link",
        body="Kubernetes, Terraform and GitLab CI. " * 20))
    first = paste.import_pasted(url, chat_json=_llm())
    fetched.clear()
    again = paste.import_pasted(url, chat_json=_llm())
    assert again["id"] == first["id"] and again["new"] is False and again["from_link"] is True
    assert fetched == []   # a tracked link is not read a second time


def test_link_only_import_marks_the_link_so_enrichment_does_not_read_it_again(temp_db, monkeypatch):
    url = "https://jobs.example.org/devops/1"
    monkeypatch.setattr(linkimport, "check_url", lambda u, **kw: u)
    monkeypatch.setattr(linkimport, "fetch_posting", lambda u, **kw: Posting(
        title="DevOps Engineer", company="Beispiel AG", url=u, source="link",
        body="Kubernetes, Terraform and GitLab CI. " * 20))
    r = paste.import_pasted(url, chat_json=_llm())
    monkeypatch.setattr(paste, "fetch_posting", lambda u: (_ for _ in ()).throw(
        AssertionError("the linked posting was already imported; it must not be read twice")))
    assert paste.enrich_job(r["id"], log=lambda m: None) is False


def test_link_from_paste_is_saved_and_read_once_without_losing_original(temp_db, monkeypatch):
    url = "https://jobs.example.org/jobs/42"
    fetched = []
    linked = "Linked requirement: use Flux for releases. " * 120
    monkeypatch.setattr(paste, "fetch_posting", lambda u: fetched.append(u) or Posting(
        title="", company="", url=u, source="link", body=linked))
    result = paste.import_pasted(POSTING + "\n" + url, chat_json=_llm())
    assert db.get_job(result["id"])["url"] == url
    before = db.get_job(result["id"])["raw_text"]
    assert paste.enrich_job(result["id"], log=lambda m: None)
    row = db.get_job(result["id"])
    assert before in row["raw_text"] and linked[:4000] in row["raw_text"]
    assert linked[4000:] in row["raw_text"] and row["raw_text"].index("Kubernetes-Plattform") < 9000
    assert not paste.enrich_job(result["id"], log=lambda m: None)
    assert fetched == [url]


def test_duplicate_posting_preserves_both_links_and_reads_the_new_one(temp_db, monkeypatch):
    monkeypatch.setattr(paste, "fetch_posting", lambda u: Posting(
        title="", company="", url=u, source="link", body="Fetched job details. " * 20))
    first = paste.import_pasted(POSTING, url="https://jobs.example.org/jobs/1", chat_json=_llm())
    second = paste.import_pasted(POSTING, url="https://jobs.example.org/jobs/2", chat_json=_llm())
    assert second["id"] == first["id"] and not second["new"]
    assert [r["url"] for r in db.get_job_links(first["id"])] == [
        "https://jobs.example.org/jobs/1", "https://jobs.example.org/jobs/2"]
    assert db.job_id_for_url("https://jobs.example.org/jobs/2") == first["id"]
    assert paste.enrich_job(first["id"], log=lambda m: None)


def test_failed_link_read_preserves_posting_and_reports_reason(temp_db, monkeypatch):
    url = "https://jobs.example.org/jobs/blocked"
    monkeypatch.setattr(paste, "fetch_posting", lambda u: (_ for _ in ()).throw(LinkUnavailable("HTTP 403")))
    result = paste.import_pasted(POSTING, url=url, chat_json=_llm())
    before = db.get_job(result["id"])["raw_text"]
    log = []
    assert not paste.enrich_job(result["id"], log=log.append)
    assert db.get_job(result["id"])["raw_text"] == before
    assert db.get_job(result["id"])["url"] == url and "HTTP 403" in log[0]


def test_linked_context_reaches_evaluation_and_tailoring_as_posting_data(temp_db, monkeypatch):
    import src.evaluator as evaluator
    import src.tailor as tailor
    marker = "A linked requirement not present in the pasted description."
    monkeypatch.setattr(paste, "fetch_posting", lambda u: Posting(
        title="", company="", url=u, source="link", body=marker * 6))
    result = paste.import_pasted(POSTING, url="https://jobs.example.org/jobs/1", chat_json=_llm())
    assert paste.enrich_job(result["id"], log=lambda m: None)
    seen = []
    ev = SimpleNamespace(fit_score=80, grade="B", dealbreaker_detected=False, dealbreaker_reason=None)
    def evaluate(jobs, **kwargs):
        seen.append(jobs[0]["raw_text"])
        return [{"job_id": jobs[0]["id"], "evaluation": ev}], []
    def tailor_job(job_id, company, title, raw_text, **kwargs):
        seen.append(raw_text)
        return {}
    monkeypatch.setattr(evaluator, "evaluate_pending", evaluate)
    monkeypatch.setattr(tailor, "tailor_job", tailor_job)
    paste.process_job(result["id"], log=lambda m: None)
    assert len(seen) == 2 and all(marker in text and "Kubernetes-Plattform" in text for text in seen)


def test_ambiguous_links_are_not_guessed_and_invalid_explicit_links_are_rejected(temp_db):
    result = paste.import_pasted(POSTING + "\nhttps://one.example/jobs/1\nhttps://two.example/jobs/2",
                                 chat_json=_llm())
    log = []
    assert result["ambiguous_links"] and db.get_job(result["id"])["url"] is None
    assert not paste.enrich_job(result["id"], log=log.append)
    assert "Multiple links" in log[0]
    with pytest.raises(ValueError, match="http"):
        paste.import_pasted(POSTING, url="javascript:alert(1)", chat_json=_llm())


def test_read_pasted_prompts_only_on_a_terminal():
    class TTY(io.StringIO):
        def isatty(self):
            return True
    said = []
    assert paste.read_pasted(TTY("abc"), prompt=said.append) == "abc" and said and "Ctrl-D" in said[0]
    said.clear()
    assert paste.read_pasted(io.StringIO("abc"), prompt=said.append) == "abc" and not said


def test_process_job_stops_at_a_dealbreaker_and_tailors_otherwise(temp_db, monkeypatch):
    import src.evaluator as evaluator
    import src.tailor as tailor
    jid = paste.import_pasted(POSTING, chat_json=_llm())["id"]
    calls = []

    def fake_eval(dealbreaker):
        ev = SimpleNamespace(fit_score=30 if dealbreaker else 70, grade="F" if dealbreaker else "C",
                             dealbreaker_detected=dealbreaker, dealbreaker_reason="on-site Munich" if dealbreaker else None)
        return lambda jobs, prefilter=True, log=print, **k: ([{"job_id": jobs[0]["id"], "evaluation": ev}], [])

    monkeypatch.setattr(evaluator, "evaluate_pending", fake_eval(True))
    monkeypatch.setattr(tailor, "tailor_job", lambda *a, **k: calls.append(a) or {})
    out = paste.process_job(jid, log=lambda m: None)
    assert out["dealbreaker"] and out["tailored"] is None and calls == []

    monkeypatch.setattr(evaluator, "evaluate_pending", fake_eval(False))
    monkeypatch.setattr(tailor, "tailor_job", lambda *a, **k: calls.append(a) or {"out_dir": "x", "verified": True})
    out = paste.process_job(jid, log=lambda m: None)
    assert out["tailored"]["verified"] and out["below_threshold"] and len(calls) == 1


def test_process_job_re_evaluates_a_title_correction_even_when_reusing_score(temp_db, monkeypatch):
    import src.evaluator as evaluator
    jid = paste.import_pasted(POSTING, chat_json=_llm())["id"]
    db.update_evaluation(jid, 80, "B", "old", [], [], [], False)
    db.update_job_title(jid, "Platform Engineer")
    seen = []
    ev = SimpleNamespace(fit_score=80, grade="B", dealbreaker_detected=False, dealbreaker_reason=None)
    def evaluate(jobs, **kwargs):
        seen.append(jobs[0]["title"])
        return [{"job_id": jid, "evaluation": ev}], []
    monkeypatch.setattr(evaluator, "evaluate_pending", evaluate)
    paste.process_job(jid, log=lambda m: None, make_resume=False, make_letter=False, reevaluate=False)
    assert seen == ["Platform Engineer"]
