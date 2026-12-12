from datetime import UTC, datetime

import pytest

from src.normalize import (
    Posting,
    build_raw_text,
    dedupe_key,
    detect_language,
    html_to_text,
    location_verdict,
    normalize_title,
    parse_date,
    remote_region_ok,
    title_passes_filter,
)

CFG = {
    "title_must_match_any": ["devops", "cloud", "sre", "platform", "ai"],
    "title_exclude": ["ios", "frontend", "product manager"],
    "tag_keywords": ["devops", "kubernetes"],
}


@pytest.mark.parametrize("a,b", [
    ("DevOps Engineer (m/w/d)", "DevOps Engineer (w/m/d)"),
    ("DevOps Engineer (m/w/d)", "DevOps  Engineer – m/f/d"),
    ("Senior DevOps Engineer*", "Senior DevOps Engineer (all genders)"),
    ("Cloud Entwickler:in", "Cloud Entwickler/in"),
])
def test_same_job_same_title_key(a, b):
    assert normalize_title(a) == normalize_title(b)


def test_dedupe_key_ignores_legal_form_and_markers():
    assert dedupe_key("TIMOCOM GmbH", "DevOps Engineer (m/w/d)") == dedupe_key("Timocom", "DevOps-Engineer (w/m/d)")
    assert dedupe_key("A GmbH", "DevOps Engineer") != dedupe_key("B GmbH", "DevOps Engineer")
    assert dedupe_key("Undisclosed employer", "DevOps Engineer") is None


def test_title_filter_short_tokens_need_word_boundary():
    assert title_passes_filter("AI Platform Engineer", CFG)
    assert not title_passes_filter("Sales Manager Mail", CFG)          # 'ai' inside 'Mail' must not match
    assert not title_passes_filter("iOS DevOps Engineer", CFG)          # exclusion wins
    assert not title_passes_filter("Product Manager Cloud", CFG)


def test_title_filter_tags_only_use_narrow_keywords():
    assert title_passes_filter("Systems Specialist", CFG, extra_text="DevOps Remote")
    assert not title_passes_filter("Systems Specialist", CFG, extra_text="AI Cloud Software")


REGION_KW = {"region_terms": ["austin", "dallas", "texas"], "region_label": "Texas", "remote_eligible_regions": ["europe", "eu", "emea", "germany", "deutschland", "dach", "worldwide", "us"]}


@pytest.mark.parametrize("loc,kw,expected", [
    ("Austin", {}, True),
    ("Seattle; Dallas", {}, True),                                     # multi-site incl. target region
    ("München", {}, False),
    ("München (5 Tage on-site, kein Remote)", {}, False),              # negated remote must not count
    ("Berlin, Remote", {}, True),
    ("Hamburg", {"remote": True}, True),
    ("Remote — UK only", {}, False),
    ("Remote — Europe", {}, True),
    ("London, UK", {}, False),
    ("", {}, True),                                                    # unknown → keep for the evaluator
    ("Musterstadt", {}, True),
])
def test_location_gate(loc, kw, expected):
    assert location_verdict(loc, **{**REGION_KW, **kw})[0] is expected


def test_location_gate_reads_body_for_remote_signal():
    assert location_verdict("Berlin", body="Wir bieten 100% remote Arbeit", **REGION_KW)[0]
    assert not location_verdict("Berlin", body="Büro in Berlin, Anwesenheit vor Ort", **REGION_KW)[0]


def test_remote_region():
    eu = ["europe", "eu", "emea", "germany"]
    assert remote_region_ok("Worldwide", eu) and remote_region_ok("", eu) and remote_region_ok("Europe, USA", eu)
    assert not remote_region_ok("USA", eu) and not remote_region_ok("LATAM, APAC", eu)


GERMAN = ("Wir suchen einen erfahrenen DevOps Engineer für unser Team. Du bist verantwortlich für den Betrieb der "
          "Plattform und die Automatisierung der Pipelines. Dein Profil: Du hast Erfahrung mit Kubernetes und bist "
          "bereit, mit uns die Cloud-Infrastruktur weiter auszubauen und neue Ideen einzubringen.")
ENGLISH = ("We are looking for an experienced DevOps engineer to join our team. You will be responsible for the "
           "platform and for the automation of the pipelines. Your profile: you have experience with Kubernetes and "
           "are ready to work with us on the cloud infrastructure of the company.")
FRENCH = ("Nous recherchons un ingénieur DevOps expérimenté pour rejoindre notre équipe à Paris. Vous serez chargé de "
          "la plateforme et de l'automatisation des pipelines. Votre profil : vous avez de l'expérience avec "
          "Kubernetes et vous souhaitez développer l'infrastructure cloud avec nous.")


def test_language_detection():
    assert detect_language(GERMAN) == "de"
    assert detect_language(ENGLISH) == "en"
    assert detect_language(FRENCH) == "other"
    assert detect_language("kurz") == "unknown"


def test_html_to_text_handles_escaped_html_and_bullets():
    text = html_to_text("&lt;p&gt;Hallo&amp;nbsp;Welt&lt;/p&gt;&lt;ul&gt;&lt;li&gt;Eins&lt;/li&gt;&lt;li&gt;Zwei&lt;/li&gt;&lt;/ul&gt;")
    assert text.splitlines() == ["Hallo Welt", "", "- Eins", "- Zwei"]


def test_parse_date_formats():
    assert parse_date("2026-06-15 09:26:14 UTC") == datetime(2026, 6, 15, 9, 26, 14, tzinfo=UTC)
    assert parse_date(1783347760971).year == 2026                       # epoch ms
    assert parse_date("2026-11-04T09:31:26-05:00").hour == 9
    assert parse_date("garbage") is None


def test_raw_text_header_block():
    p = Posting(title="DevOps", company="X", url="https://x/1", source="t", location="Köln", body="Body text",
                published=datetime(2026, 11, 1, tzinfo=UTC))
    text = build_raw_text(p)
    for field in ("Title: DevOps", "Company: X", "Location: Köln", "Work style:", "Contract:", "Salary information:",
                  "Published: 2026-11-01", "Source URL: https://x/1"):
        assert field in text
    assert text.endswith("Body text")
