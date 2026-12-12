import pytest

import src.db as db
from src.evaluator import prefilter_job
from src.normalize import (
    Posting,
    build_raw_text,
    html_to_text,
    location_verdict,
    locations_overlap,
    merge_locations,
    title_passes_filter,
)
from src.sources.common import KnownJobs, SourceStats, ingest

BODY = ("We are looking for a Platform Engineer for our cloud team. You are responsible for operating the "
        "platform and automating CI/CD pipelines. Your profile: hands-on experience with Kubernetes and "
        "Terraform and a strong interest in reliable production systems. ") * 2


def test_escaped_html_inside_literal_tags_does_not_leak():
    raw = ("<p>&lt;p&gt;&lt;strong&gt;Tasks&lt;/strong&gt;&lt;/p&gt;&lt;ul&gt;&lt;li&gt;CI/CD &amp;amp; IaC&lt;/li&gt;"
           "&lt;li&gt;Kubernetes&lt;br/&gt;Operations&lt;/li&gt;&lt;/ul&gt;</p>")
    text = html_to_text(raw)
    assert text.splitlines() == ["Tasks", "", "- CI/CD & IaC", "- Kubernetes", "Operations"]
    assert "<" not in text and "&lt;" not in text and "<strong>" not in text


def test_triple_escaped_html_is_bounded_and_tag_free():
    text = html_to_text("&amp;lt;p&amp;gt;Hello&amp;lt;/p&amp;gt;")
    assert text == "Hello"
    nested = "&lt;div&gt;"
    assert "<" not in html_to_text(nested * 8 + "x")


REGION_KW = {
    "region_terms": ["austin", "dallas", "texas"],
    "region_label": "Texas",
    "remote_eligible_regions": ["worldwide", "anywhere", "global", "usa", "united states", "us", "north america"],
}


@pytest.mark.parametrize("loc,kw,expected,reason", [
    ("Cambridge, UK", {}, False, "on-site outside Texas"),
    ("Zurich, CH", {}, False, "on-site outside Texas"),
    ("Remote, Austria; Munich, Germany", {}, False, "remote restricted outside Texas"),
    ("Remote (UK only)", {}, False, "remote restricted outside Texas"),
    ("Remote — Worldwide", {}, True, "remote"),
    ("Remote, US", {}, True, "remote"),
    ("Remote — North America", {}, True, "remote"),
    ("Seattle, WA", {}, False, "on-site outside Texas"),
    ("Seattle; Austin", {}, True, "texas"),
    ("Seattle", {"remote": True}, True, "remote"),
    ("Seattle", {"body": "Work style: Homeoffice possible (partial/hybrid)"}, False, "on-site outside Texas"),
    ("Seattle", {"body": "Work style: Remote"}, True, "remote"),
    ("Seattle", {"body": "This role is 100% remote across the US"}, True, "remote"),
])
def test_location_gate_regressions(loc, kw, expected, reason):
    keep, why = location_verdict(loc, **{**REGION_KW, **kw})
    assert keep is expected and reason in why


def test_remote_flag_survives_into_the_raw_text_so_the_prefilter_agrees():
    p = Posting(title="Platform Engineer", company="Acme", url="https://x", source="himalayas", location="Boston",
                remote=True, body=BODY)
    raw = build_raw_text(p)
    assert "Work style: Remote" in raw
    assert location_verdict("Boston", p.title, p.body, True)[0] and location_verdict("Boston", p.title, raw)[0]
    assert prefilter_job(p.title, p.location, raw, {"discovery": {"locations": ["Austin"]}}) is None
    hybrid = Posting(title="Platform Engineer", company="Acme", url="https://x", source="t", location="Boston", body=BODY)
    assert prefilter_job(hybrid.title, hybrid.location, build_raw_text(hybrid), {"discovery": {"locations": ["Austin"]}})[1]


CFG = {"title_must_match_any": ["devops", "cloud", "platform", "ai"],
       "title_exclude": ["word:intern", "word:internship", "working student", "word:scientist", "partner manager",
                         "word:accountant"]}


@pytest.mark.parametrize("title,ok", [
    ("Summer Intern - Cloud", False), ("Cloud Internship 2027", False), ("Data Scientist (AI Platform)", False),
    ("ISV Partner Manager Cloud", False), ("Cloud Accountant", False), ("Working Student DevOps", False),
    ("Internal Developer Platform Engineer", True),
    ("International Cloud Engineer", True), ("Platform Engineer", True),
])
def test_title_exclusions_are_whole_word(title, ok):
    assert title_passes_filter(title, CFG) is ok


def test_example_preferences_exclude_intern_roles():
    import yaml

    from src.discovery import PREFS_PATH
    disc = yaml.safe_load(PREFS_PATH.read_text(encoding="utf-8"))["discovery"]
    assert not title_passes_filter("Summer Intern Software Engineer", disc)
    assert title_passes_filter("Internal Platform Engineer", disc)


def _posting(**kw):
    base = dict(title="Platform Engineer", company="Northstar Systems Inc.", url="https://a/1", source="a",
                location="Seattle, WA", body=BODY)
    base.update(kw)
    return Posting(**base)


CFG_ING = {"title_must_match_any": ["platform"], "title_exclude": [], "max_age_days": 30, "locations": ["Austin", "Dallas"]}


def test_same_title_in_different_cities_is_not_a_duplicate(temp_db):
    known, stats = KnownJobs(), SourceStats("a")
    ingest([_posting(location="Austin, TX", url="https://a/1"),
            _posting(location="Dallas, TX", url="https://a/2")], CFG_ING, None, lambda m: None, known, stats)
    assert stats.new == 2 and stats.duplicates == 0
    stats = SourceStats("b")
    ingest([_posting(company="Northstar Systems", location="Dallas", url="https://b/9", title="Platform Engineer")],
           CFG_ING, None, lambda m: None, known, stats)
    assert stats.duplicates == 1 and stats.new == 0


def test_duplicate_adds_sites_and_preferred_region_comes_first(temp_db):
    known = KnownJobs()
    ingest([_posting(location="Dallas, TX", url="https://a/1")], CFG_ING, None, lambda m: None, known, SourceStats("a"))
    ingest([_posting(company="Northstar Systems", location="Dallas, TX; Denver, CO", url="https://b/2")], CFG_ING, None,
           lambda m: None, known, SourceStats("b"))
    assert db.get_all_jobs()[0]["location"] == "Dallas, TX; Denver, CO"
    assert KnownJobs().find(None, "Northstar Systems", "Platform Engineer", "Denver") is not None


def test_location_overlap_rules():
    assert not locations_overlap("Seattle", "Austin, TX")
    assert locations_overlap("München, Bayern", "Munich") and locations_overlap("Köln; Berlin", "Cologne")
    assert locations_overlap("", "Seattle") and locations_overlap("Remote", "Seattle")
    assert merge_locations("Seattle", "Austin", ["austin"]) == "Austin; Seattle"
