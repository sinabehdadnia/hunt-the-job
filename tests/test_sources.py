import json
from pathlib import Path

import src.db as db
from src.normalize import Posting
from src.sources.ats import (
    normalize_greenhouse,
    normalize_lever,
    normalize_personio,
    normalize_recruitee,
    normalize_smartrecruiters,
    parse_personio_xml,
)
from src.sources.career_pages import extract_jobpostings, jobposting_to_posting
from src.sources.common import KnownJobs, SourceStats, ingest
from src.sources.global_boards import normalize_himalayas, normalize_jobicy
from src.sources.remote_boards import normalize_remoteok, normalize_remotive

FIX = Path(__file__).parent / "fixtures"
ENTRY = {"provider": "x", "slug": "acme", "name": "Acme"}


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_greenhouse_normalizer():
    p = normalize_greenhouse(load("greenhouse.json")["jobs"][0], ENTRY)
    assert (p.title, p.company, p.source) == ("Senior Platform Engineer", "Northstar Labs", "greenhouse")
    assert "Austin" in p.location and p.published.year == 2026
    assert "Kubernetes" in p.body and "- Terraform and GitLab CI" in p.body and "&" not in p.body


def test_lever_normalizer():
    p = normalize_lever(load("lever.json")[0], ENTRY)
    assert p.location == "Berlin; Köln" and p.work_style == "Hybrid" and p.contract == "Full Time"
    assert p.published.year == 2026 and "Aufgaben" in p.body and "- Terraform" in p.body


def test_personio_normalizer():
    recs = parse_personio_xml((FIX / "personio.xml").read_bytes())
    p = normalize_personio(recs[0], {**ENTRY, "slug": "adorsys"})
    assert p.company == "adorsys GmbH & Co KG" and p.url == "https://adorsys.jobs.personio.de/job/2890008"
    assert p.remote is True and "60.000–75.000 EUR/year" in p.salary
    assert "Betrieb von Kubernetes-Clustern" in p.body and "Dein Profil" in p.body


def test_recruitee_normalizer():
    p = normalize_recruitee(load("recruitee.json")["offers"][0], ENTRY)
    assert "Köln" in p.location and p.remote is True and p.url.endswith("senior-cloud-engineer")
    assert "Terraform" in p.body and p.published.month == 11


def test_smartrecruiters_normalizer_defers_detail_fetch():
    p = normalize_smartrecruiters(load("smartrecruiters_list.json")["content"][0], {**ENTRY, "slug": "Sixt"})
    assert p.location == "Munich, BY, Germany" and p.pregate_location and p.fetch_detail and p.body == ""
    assert p.url == "https://jobs.smartrecruiters.com/Sixt/744000160164122"


def test_global_board_normalizers():
    h = normalize_himalayas({
        "title": "Backend Engineer", "companyName": "CloudCo", "locationRestrictions": ["Worldwide"],
        "pubDate": 1783347760, "description": "<p>Python APIs</p>", "applicationLink": "https://example.com/j/1",
    })
    assert h.source == "himalayas" and h.remote is True and "Python APIs" in h.body
    j = normalize_jobicy({
        "jobTitle": "Platform Engineer", "companyName": "SkyLabs", "jobGeo": "Anywhere",
        "pubDate": "2026-11-19 14:58:42", "jobDescription": "<p>Kubernetes</p>", "url": "https://example.com/j/2",
    })
    assert j.source == "jobicy" and j.remote is True and "Kubernetes" in j.body
    r = normalize_remotive({"title": "T", "company_name": "C", "candidate_required_location": "Worldwide",
                            "publication_date": "2026-11-19T14:58:42", "description": "<p>x</p>", "url": "u"})
    assert r.location == "Remote — Worldwide" and r.remote
    o = normalize_remoteok({"position": "Dev â\x80\x99s", "company": "C", "location": "Europe", "epoch": "1795171204",
                            "description": "<p>x</p>", "url": "u", "salary_min": 50000, "salary_max": 70000})
    assert o.title == "Dev ’s" and "50.000–70.000" in o.salary


def test_jsonld_extraction_and_mapping():
    found = extract_jobpostings((FIX / "jobposting_page.html").read_text(encoding="utf-8"))
    assert [j["title"] for j in found] == ["Platform Engineer", "Expired Role"]
    p = jobposting_to_posting(found[0], fallback_company="Fallback", fallback_url="https://x/job")
    assert p.company == "Example Systems Inc." and p.location == "Austin, TX, US" and p.url == "https://x/job"
    assert p.salary == "120.000–145.000 USD/year" and "- Terraform" in p.body and p.published.day == 15
    assert jobposting_to_posting(found[1]) is None


def _posting(**kw):
    body = ("We are looking for a Platform Engineer to join our infrastructure team. You will operate our cloud "
            "platform and automate delivery pipelines with GitHub Actions. Your profile: experience with Kubernetes "
            "and Terraform, and enthusiasm for building reliable distributed systems. ") * 2
    base = dict(title="Platform Engineer", company="Acme Corp", url="https://a/1", source="board-a",
                location="Austin, TX", body=body)
    base.update(kw)
    return Posting(**base)


CFG = {"title_must_match_any": ["platform"], "title_exclude": [], "max_age_days": 30,
       "locations": ["Austin", "Dallas"], "region_label": "Texas"}


def test_ingest_dedupes_across_sources_and_gates(temp_db):
    known = KnownJobs()
    stats = SourceStats("a")
    ingest([_posting()], CFG, None, lambda m: None, known, stats)
    assert stats.new == 1

    stats_b = SourceStats("b")
    ingest([
        _posting(url="https://b/9", source="board-b", title="Platform Engineer", company="Acme"),
        _posting(url="https://b/2", title="Platform Engineer", company="Other", location="Seattle, WA"),
        _posting(url="https://b/3", title="Platform Engineer", company="Third", body="Nous cherchons " * 80),
        _posting(url="https://b/4", title="Barista", company="Cafe"),
    ], CFG, None, lambda m: None, known, stats_b)
    assert (stats_b.new, stats_b.duplicates, stats_b.filtered) == (0, 1, 3)
    assert set(stats_b.reasons) == {"location: on-site outside Texas", "language", "title"}
    assert len(db.get_all_jobs()) == 1
    assert [r["url"] for r in db.get_job_links(db.get_all_jobs()[0]["id"])] == ["https://a/1", "https://b/9"]
