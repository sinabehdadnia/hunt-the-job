import io
import json
import sqlite3
from pathlib import Path

import pytest
from rich.console import Console

import main as cli
import src.db as db
from src import outdir, tailor
from tests.conftest import FIX
from tests.test_letter import ANALYSIS_DE, GOOD_DE, VERIFY_OK, _plan

POSTING_DE = (FIX / "posting_de_kafka.txt").read_text()


@pytest.fixture
def console(monkeypatch):
    import src.ui
    buf = io.StringIO()
    c = Console(file=buf, width=250, force_terminal=False, color_system=None)
    monkeypatch.setattr(src.ui, "console", c)
    monkeypatch.setattr(cli, "console", c)
    return buf


# ───────────────────────────── M1: --help must not touch the DB ────────────

def test_help_and_no_args_never_initialise_the_database(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "must_not_exist.db")
    monkeypatch.setattr(db, "init_db", lambda: pytest.fail("init_db called"))
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0 and "--add-text" in capsys.readouterr().out
    assert cli.main([]) == 0
    assert not (tmp_path / "must_not_exist.db").exists() and not list(tmp_path.glob("*"))


# ───────────────────────────── M2: --tailor must not force ─────────────────

@pytest.fixture
def commands(temp_db, monkeypatch):
    calls = []
    monkeypatch.setattr(cli, "cmd_tailor", lambda force=False: calls.append(("tailor", force)))
    monkeypatch.setattr(cli, "cmd_evaluate", lambda force=False: calls.append(("evaluate", force)))
    monkeypatch.setattr(cli, "cmd_status", lambda: calls.append(("status",)))
    return calls


def test_tailor_only_forces_with_force(commands):
    cli.main(["--tailor"])
    cli.main(["--tailor", "--force"])
    cli.main(["--run-all"])
    cli.main(["--run-all", "--force"])
    assert commands == [("tailor", False), ("tailor", True), ("evaluate", False), ("tailor", False), ("status",),
                        ("evaluate", True), ("tailor", True), ("status",)]
    assert "overwrites existing output" in cli.build_parser().format_help().replace("\n", " ").replace("  ", "")


def _evaluated(temp_db, title, score=80, status="evaluated", company="Acme GmbH"):
    job = temp_db.insert_job(title, company, "Kubernetes " * 40, url=f"https://x/{title}", location="Köln")
    temp_db.update_evaluation(job, score, "B", "ok", [], [], [], False)
    if status != "evaluated":
        temp_db.update_status(job, status)
    return job


def test_tailoring_pass_skips_finished_and_applied_jobs_and_reads_the_threshold(temp_db, monkeypatch, tmp_path):
    fresh, done, _applied, _low = (_evaluated(temp_db, "A"), _evaluated(temp_db, "B", status="tailored"),
                                 _evaluated(temp_db, "C", status="applied"), _evaluated(temp_db, "D", score=70))
    seen = []
    monkeypatch.setattr(tailor, "tailor_job", lambda jid, *a, **k: seen.append(jid) or {})
    tailor.run_tailoring_pass(log=lambda m: None)
    assert seen == [fresh]                                          # not the tailored (hand-edited?) one, not applied, not 70
    seen.clear()
    tailor.run_tailoring_pass(force=True, log=lambda m: None)
    assert sorted(seen) == sorted([fresh, done])                    # force redoes tailored, but never applied
    prefs = tmp_path / "prefs.yaml"
    prefs.write_text("tailoring:\n  threshold_score: 85\n")
    monkeypatch.setattr(tailor, "PREFS_PATH", prefs)
    seen.clear()
    tailor.run_tailoring_pass(log=lambda m: None)
    assert seen == []                                               # tailoring.threshold_score is honoured


# ───────────────────────────── DB behaviour ────────────────────────────────

OLD_SCHEMA = """CREATE TABLE jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, company TEXT NOT NULL, location TEXT,
 url TEXT UNIQUE, source TEXT DEFAULT 'manual', raw_text TEXT NOT NULL, scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
 fit_score INTEGER, grade TEXT, match_summary TEXT, pros TEXT, cons TEXT, red_flags TEXT, dealbreaker_triggered INTEGER DEFAULT 0,
 evaluated_at TIMESTAMP, tailored_resume_md TEXT, tailored_resume_pdf TEXT, cover_letter_md TEXT, cover_letter_pdf TEXT,
 tailored_at TIMESTAMP, status TEXT DEFAULT 'discovered')"""


def test_old_schema_database_is_migrated_in_place(tmp_path, monkeypatch):
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as conn:
        conn.execute(OLD_SCHEMA)
        conn.execute("INSERT INTO jobs (title, company, raw_text, status, fit_score) VALUES ('DevOps', 'Acme', 'text', 'tailored', 88)")
    monkeypatch.setattr(db, "DB_PATH", path)
    db.init_db()
    db.init_db()                                                    # idempotent
    job = db.get_job(1)
    assert (job["title"], job["status"], job["fit_score"]) == ("DevOps", "tailored", 88)
    for col in ("applied_at", "contact_name", "cover_verified", "cover_analysis_path", "resume_verified", "resume_analysis_path"):
        assert col in job.keys()  # noqa: SIM118  (sqlite3.Row: `in` tests values, not keys)
    db.update_tailoring(1, "r.md", "r.pdf", "c.md", "c.pdf", cover_verified=True, resume_verified=False)
    assert (db.get_job(1)["resume_verified"], db.get_job(1)["cover_verified"]) == (0, 1)


def test_corrected_title_requires_new_evaluation_before_tailoring(temp_db):
    job = _evaluated(temp_db, "DevOps Engineer")
    assert db.update_job_title(job, "Platform Engineer")
    assert job in [j["id"] for j in db.get_unevaluated_jobs()]
    assert job not in [j["id"] for j in db.get_tailorable_jobs()]
    db.update_evaluation(job, 82, "B", "updated", [], [], [], False)
    assert db.get_job(job)["evaluation_stale"] == 0
    assert job in [j["id"] for j in db.get_tailorable_jobs()]


@pytest.mark.parametrize("status", ["applied", "interviewing", "offer", "rejected"])
def test_tailoring_and_reevaluating_never_overwrite_the_lifecycle_status(temp_db, status):
    job = _evaluated(temp_db, "A")
    temp_db.update_status(job, status, "note")
    temp_db.update_tailoring(job, "r.md", "r.pdf", "c.md", "c.pdf", cover_verified=True, resume_verified=True)
    temp_db.update_evaluation(job, 60, "C", "re-scored", [], [], [], False)
    row = temp_db.get_job(job)
    assert row["status"] == status and row["fit_score"] == 60 and row["resume_verified"] == 1
    assert job not in [j["id"] for j in temp_db.get_tailorable_jobs(force=True)]
    assert job not in [j["id"] for j in temp_db.get_unevaluated_jobs(force=True)]


# ───────────────────────────── M5: output folders ──────────────────────────

def test_output_folders_include_the_job_id_and_reuse_legacy_folders(temp_db, tmp_path):
    a = temp_db.insert_job("DevOps Engineer (m/w/d)", "Undisclosed employer", "x", url="https://a")
    b = temp_db.insert_job("DevOps Engineer (m/w/d)", "Undisclosed employer", "y", url="https://b")
    da, db_ = outdir.job_output_dir(tmp_path, temp_db.get_job(a)), outdir.job_output_dir(tmp_path, temp_db.get_job(b))
    assert da != db_ and da.name == f"{a}_undisclosed-employer_devops-engineer-m-w-d"
    legacy = tmp_path / "techconsult-d-sseldorf-gmbh_devops-engineer"
    legacy.mkdir()
    (legacy / "resume.pdf").write_text("x")
    temp_db.update_tailoring(a, str(legacy / "resume.md"), str(legacy / "resume.pdf"), "", "")
    assert outdir.job_output_dir(tmp_path, temp_db.get_job(a)) == legacy        # stored reference keeps working
    assert outdir.job_output_dir(tmp_path, temp_db.get_job(b)) == db_


def test_outreach_uses_the_same_folder_rule(temp_db, tmp_path, monkeypatch):
    from src import llm, outreach
    monkeypatch.setattr(outreach, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(llm, "chat_json", lambda s, u, **k: {"subject": "Hallo", "body": "Text"})
    a = temp_db.insert_job("DevOps", "Undisclosed employer", "x" * 50, url="https://a")
    b = temp_db.insert_job("DevOps", "Undisclosed employer", "y" * 50, url="https://b")
    pa, pb = outreach.draft_outreach(a)["path"], outreach.draft_outreach(b)["path"]
    assert Path(pa).parent != Path(pb).parent and Path(pa).parent.name.startswith(f"{a}_")


# ───────────────────────────── M10: Rich markup in untrusted text ──────────

def test_untrusted_titles_are_not_interpreted_as_rich_markup(temp_db, console):
    from src.ui import log
    log("  ➕ DevOps Engineer [m/w/d] [/x] [red]boom[/red] @ [bold]Evil[/bold]")
    out = console.getvalue()
    assert "[m/w/d]" in out and "[/x]" in out and "[red]boom[/red]" in out

    job = temp_db.insert_job("DevOps [m/w/d] [/x]", "Evil [bold]Corp[/bold]", "Kubernetes " * 30, url="https://e")
    temp_db.update_evaluation(job, 82, "B", "s", ["Pro [/x] one"], ["Con [red]two"], [], False)
    temp_db.update_tailoring(job, "r.md", str(Path("/tmp/x/12_evil/resume.pdf")), "c.md", "c.pdf", cover_verified=True,
                             resume_verified=False)
    cli.cmd_status()                                                 # raises MarkupError for "[/x]" without escaping
    cli.cmd_history(job)
    out = console.getvalue()
    assert "DevOps [m/w/d] [/x]" in out and "Evil [bold]Corp[/bold]" in out and "Pro [/x] one" in out
    assert "resume unverified" in out and "letter verified" in out


def test_discover_reports_unavailable_boards_and_rejects_non_http(console, temp_db, monkeypatch):
    from src import linkimport, netsafe
    def check(url, **kwargs):
        if not url.startswith("https://"):
            raise netsafe.UnsafeURL("only http(s) URLs are allowed")
        return url
    def blocked(*args, **kwargs):
        raise linkimport.LinkUnavailable("Use --add-text")
    monkeypatch.setattr(linkimport, "check_url", check)
    monkeypatch.setattr(linkimport, "fetch_posting", blocked)
    assert cli.cmd_discover(["https://www.linkedin.com/jobs/view/42", "file:///etc/passwd"], "T", "C", "Köln") is False
    out = console.getvalue().replace("\n", " ")
    assert "--add-text" in out and "only http(s)" in out


def test_add_text_keeps_pasted_posting_when_link_is_unavailable(temp_db, console, tmp_path, monkeypatch):
    from src import paste
    from src.linkimport import LinkUnavailable
    def blocked(url):
        raise LinkUnavailable("login wall")
    monkeypatch.setattr(paste, "fetch_posting", blocked)
    f = tmp_path / "posting.txt"
    f.write_text(POSTING_DE)
    assert cli.cmd_add_text(str(f), "Platform DevOps Engineer", "Beispiel Energie SE",
                            "https://www.linkedin.com/jobs/view/42", "Austin, TX") is True
    job = temp_db.get_all_jobs()[0]
    assert job["source"] == "import" and job["url"].startswith("https://www.linkedin.com") and job["location"] == "Austin, TX"
    assert "Title: Platform DevOps Engineer" in job["raw_text"] and "Confluent" in job["raw_text"]
    monkeypatch.setattr("sys.stdin", io.StringIO("zu kurz"))
    assert cli.cmd_add_text("-", "T", "C", None, None) is False and "too short" in console.getvalue()
    assert cli.cmd_add_text(str(tmp_path / "missing.txt"), "T", "C", None, None) is False
    assert cli.main(["--add-text", str(f), "--title", "Zweite Stelle", "--company", "X"]) == 0


def test_hunt_forwards_query_location_and_exits_nonzero_on_failures(temp_db, monkeypatch, console):
    import src.hunt
    monkeypatch.setattr(cli, "ensure_local_llm", lambda tasks=("evaluation",): True)
    seen = {}

    def fake_hunt(**kw):
        seen.update(kw)
        return {"discovery": {"stats": {}}, "rows": [], "min_score": 75, "report": Path("r.md"),
                "failures": [{"job_id": 3, "stage": "tailoring", "error": "timeout [/x]"}]}

    monkeypatch.setattr(src.hunt, "run_hunt", fake_hunt)
    assert cli.main(["--hunt", "--query", "Platform Engineer", "--location", "Köln", "--limit", "5"]) == 1
    assert seen["query"] == "Platform Engineer" and seen["location"] == "Köln" and seen["limit"] == 5
    assert "timeout [/x]" in console.getvalue()
    fake = lambda **kw: {"discovery": {"stats": {}}, "rows": [], "min_score": 75, "report": Path("r.md"), "failures": []}  # noqa: E731
    monkeypatch.setattr(src.hunt, "run_hunt", fake)
    assert cli.main(["--hunt"]) == 0


# ───────────────────────────── full tailor_job with fake LLM ───────────────

def test_tailor_job_end_to_end_with_page_limit_and_verification(temp_db, llm_fake, monkeypatch, tmp_path):
    from src import resume_builder as rb
    from src.cv import parse_cv
    prefs = tmp_path / "prefs.yaml"
    prefs.write_text("tailoring:\n  max_resume_pages: 2\n  include_cover_letter: true\n  output_language: auto\n")
    monkeypatch.setattr(tailor, "PREFS_PATH", prefs)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", tmp_path / "out")
    cv = parse_cv(tailor.RESUME_PATH.read_text())
    pages = iter([3, 3, 2])

    def fake_render(md, path, title="", lang="de"):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(md)

    monkeypatch.setattr(tailor, "render_resume_pdf", fake_render)
    monkeypatch.setattr(tailor, "render_cover_pdf", lambda md, path, title="", lang="de": Path(path).write_text(md))
    monkeypatch.setattr(tailor, "pdf_page_count", lambda path: next(pages))

    llm_fake.on("analysis", dict(ANALYSIS_DE))
    llm_fake.on("select", {"bullets": [{"id": b.id, "relevance": 8 if b.id == "e1b3" else 3} for e in cv.experiences for b in e.bullets],
                           "summary": "Cloud & AI Operations Engineer mit Schwerpunkt auf CI/CD, Docker und Terraform."})
    llm_fake.on("rephrase", {"bullets": []})
    llm_fake.on("check", {"items": [{"id": "summary", "supported": True}]})
    llm_fake.on("evidence", _plan())
    llm_fake.on("writer", GOOD_DE)
    llm_fake.on("proofread", lambda s, u, k: u)
    llm_fake.on("verify", VERIFY_OK)

    job = temp_db.insert_job("Platform DevOps Engineer (w/m/d)", "Beispiel Energie SE", POSTING_DE, url="https://x/1")
    temp_db.update_evaluation(job, 80, "B", "ok", [], [], [], False)
    temp_db.update_status(job, "applied")                            # an applied job must keep its status
    out = tailor.tailor_job(job, "Beispiel Energie SE", "Platform DevOps Engineer (w/m/d)", POSTING_DE)

    folder = Path(out["out_dir"])
    assert folder.name == f"{job}_beispiel-energie-se_platform-devops-engineer-w-m-d"
    md = (folder / "resume.md").read_text()
    assert "## Berufserfahrung" in md and "FastAPI" in md and out["resume_pages"] == 2
    audit = json.loads((folder / "resume_analysis.json").read_text())
    assert audit["resume_verified"] is True and audit["page_limit_ok"] is True and len(audit["dropped_bullets"]) == 2
    assert not set(audit["dropped_bullets"]) & set(audit["must_keep"])
    row = temp_db.get_job(job)
    assert (row["resume_verified"], row["cover_verified"], row["status"]) == (1, 1, "applied")
    assert (folder / "cover_letter.md").exists() and "Liebes Beispiel-Recruiting-Team," in (folder / "cover_letter.md").read_text()
    assert "Kafka" in json.loads((folder / "cover_letter_analysis.json").read_text())["evidence_map"]["gap_info"]["terms"]
    assert rb.validate_structure(md, cv) == []


def test_include_cover_letter_and_output_language_prefs_are_read(temp_db, llm_fake, monkeypatch, tmp_path):
    prefs = tmp_path / "prefs.yaml"
    prefs.write_text("tailoring:\n  include_cover_letter: false\n  output_language: en\n  max_resume_pages: 2\n")
    monkeypatch.setattr(tailor, "PREFS_PATH", prefs)
    monkeypatch.setattr(tailor, "OUTPUT_DIR", tmp_path / "out")
    monkeypatch.setattr(tailor, "render_resume_pdf", lambda md, path, title="", lang="de": Path(path).write_text(md))
    monkeypatch.setattr(tailor, "pdf_page_count", lambda path: 2)
    llm_fake.on("analysis", dict(ANALYSIS_DE))
    llm_fake.on("select", {"bullets": [], "summary": ""})
    llm_fake.on("rephrase", {"bullets": []})
    job = temp_db.insert_job("Platform DevOps Engineer", "Beispiel Energie SE", POSTING_DE, url="https://x/2")
    out = tailor.tailor_job(job, "Beispiel Energie SE", "Platform DevOps Engineer", POSTING_DE)
    assert out["cover_md"] is None and "writer" not in llm_fake.stages()
    assert "## Professional Experience" in Path(out["resume_md"]).read_text()          # German posting, English forced
    assert tailor.output_language({"tailoring": {"output_language": "auto"}}, "en") == "en"
