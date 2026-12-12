import src.db as db
from src import evaluator, hunt

GOOD = {
    "fit_score": 80, "grade": "B", "recommendation": "HIGH_MATCH", "dealbreaker_detected": False,
    "red_flags": [], "pros": ["Kubernetes"], "cons": [], "summary": "Solid fit. More text.",
}


def test_pipeline_survives_llm_failures_and_prefilters(temp_db, monkeypatch):
    ok = db.insert_job("Backend Engineer", "Alpha Corp", "Python PostgreSQL Kubernetes Docker " * 20, location="Austin, TX", source="t")
    boom = db.insert_job("Platform Engineer", "Beta Corp", "Python PostgreSQL Kubernetes " * 20, location="Austin, TX", source="t")
    onsite = db.insert_job("Backend Engineer", "Gamma Corp", "Office " * 50, location="Seattle, WA (on-site)", source="t")
    offtopic = db.insert_job("Accountant", "Delta Corp", "Spreadsheets and tax filings " * 20, location="Austin, TX", source="t")

    def fake_chat_json(system, user, **kw):
        if "Beta Corp" in user:
            raise TimeoutError("llm timed out")
        return dict(GOOD)

    monkeypatch.setattr(evaluator.llm_client, "chat_json", fake_chat_json)
    results, failures = evaluator.evaluate_pending(db.get_unevaluated_jobs(), prefilter=True, log=lambda m: None)

    assert [f["job_id"] for f in failures] == [boom] and "timed out" in failures[0]["error"]
    assert db.get_job(ok)["fit_score"] >= 80 and db.get_job(ok)["status"] == "evaluated"
    assert db.get_job(boom)["status"] == "discovered"
    for jid, dealbreaker in ((onsite, 1), (offtopic, 0)):
        job = db.get_job(jid)
        assert job["status"] == "evaluated" and job["fit_score"] <= 20 and job["dealbreaker_triggered"] == dealbreaker
        assert job["match_summary"].startswith("Skipped before LLM evaluation")
    assert [j["id"] for j in db.get_unevaluated_jobs()] == [boom]


def test_report_ranks_and_lists_failures(temp_db, tmp_path):
    a = db.insert_job("Backend Engineer", "Alpha Corp", "x", url="https://a/1", location="Austin, TX")
    b = db.insert_job("SRE", "Beta Corp", "x", url="https://b/1", location="Remote")
    db.update_evaluation(a, 82, "B", "Good fit. Details.", ["Python"], [], [], False)
    db.update_evaluation(b, 91, "A", "Great fit.", ["Terraform"], [], [], False)
    db.update_tailoring(b, "r.md", str(tmp_path / "beta-corp_sre" / "resume.pdf"), "c.md", "c.pdf", cover_verified=False)
    rows = [hunt.summarize_job(j) for j in db.get_jobs_for_report("2000-01-01 00:00:00", [])]
    assert [r["id"] for r in rows] == [b, a]
    path = hunt.write_report(rows, {}, [{"job_id": 7, "stage": "tailoring", "error": "timeout"}], 75, tmp_path)
    text = path.read_text(encoding="utf-8")
    assert path.name.startswith("hunt_report_") and "✗ review" in text and "job #7 [tailoring]: timeout" in text
    assert text.index("Beta Corp") < text.index("Alpha Corp")
