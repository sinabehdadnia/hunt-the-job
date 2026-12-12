"""Confirmed strengths, PDF styling, and the no-home-address rule."""

from src import pdf_engine
from src.strengths import (
    load_strengths,
    matching_strengths,
    strength_sources,
    strengths_emphasis,
    strengths_section,
    traits_block,
)

POSTING = "We are looking for support with OpenTelemetry observability, SLO monitoring, and GraphQL APIs."


def test_example_strengths_file_loads_with_exposure_items_marked():
    s = load_strengths()
    topics = {x["topic"]: x for x in s["strengths"]}
    assert topics["API Reliability & Observability"]["depth"] == "hands-on"
    assert topics["GraphQL"]["depth"] == "contact"
    assert s["search_center"] == "Austin, TX" and len(s["traits"]) >= 1


def test_section_is_appended_as_cv_facts_and_marks_exposure_only():
    section = strengths_section(load_strengths())
    assert "Confirmed strengths" in section and "OpenTelemetry" in section
    assert "exposure only" in section.lower() and "GraphQL" in section
    assert strengths_section(None) == "" and strengths_section({}) == ""


def test_only_strengths_that_match_the_posting_are_emphasised():
    s = load_strengths()
    topics = [x["topic"] for x in matching_strengths(s, POSTING)]
    assert topics == ["API Reliability & Observability", "GraphQL"]
    block = strengths_emphasis(s, POSTING)
    assert "OpenTelemetry" in block
    assert "EXPOSURE ONLY" in strengths_emphasis(s, "GraphQL")
    assert strengths_emphasis(s, "Embedded C firmware engineer") == ""
    assert "at most ONE short sentence" in traits_block(s)


def test_short_anchors_match_whole_words_only():
    s = {"strengths": [{"topic": "ML", "fact": "x", "anchors": ["ml"]}]}
    assert matching_strengths(s, "html and xml") == [] and matching_strengths(s, "ML pipelines")


def test_strength_sources_are_citable_names_not_employers():
    sources = strength_sources(load_strengths())
    assert "opentelemetry" in sources and "northstar" not in sources


def test_pdfs_use_jetbrains_mono_without_photo_border_or_home_address():
    html = pdf_engine._md_to_html("## Profile\nText")
    cover = pdf_engine._cover_to_html("Hello")
    subtitle = "Senior Software Engineer · Backend · Cloud"
    for page in (html, cover):
        assert "JetBrainsMono" in page and "__FONT__" not in page
        assert "Austin, TX (Remote-friendly)" in page
        assert page.count(subtitle) == 1
    photo_rule = html.split(".photo-container img {")[1].split("}")[0]
    assert "border:" not in photo_rule.replace("border-radius", "")


def test_repair_path_puts_a_matching_hands_on_strength_into_the_proofs_but_never_exposure_only_ones():
    from src import letter

    s = load_strengths()
    analysis = {
        "tech_stack": ["OpenTelemetry", "GraphQL"],
        "key_requirements": [{"requirement": "Observability and SLO monitoring", "quote": None}],
        "key_responsibilities": [],
    }
    plan = {
        "proof": [
            {"requirement": "APIs", "accomplishment": "Northstar Commerce Inc.: Built FastAPI services"},
            {"requirement": "ETL", "accomplishment": "Brightline Analytics: Maintained Python ETL jobs"},
        ]
    }
    letter._inject_strength_proof(plan, analysis, s, {"terms": [], "phrases": [], "words": []})
    assert len(plan["proof"]) == 2 and plan["proof"][0]["requirement"] == "Observability and SLO monitoring"
    assert "OpenTelemetry" in plan["proof"][0]["accomplishment"]

    only_contact = {"tech_stack": ["GraphQL"], "key_requirements": [], "key_responsibilities": []}
    plan2 = {"proof": [{"accomplishment": "x"}, {"accomplishment": "y"}]}
    letter._inject_strength_proof(plan2, only_contact, s, {"terms": [], "phrases": [], "words": []})
    assert plan2["proof"] == [{"accomplishment": "x"}, {"accomplishment": "y"}]


def test_invented_chronology_between_employers_is_forbidden():
    import re

    from src import letter

    low = "parallel habe ich bei northstar die migration geleitet"
    assert any(re.search(rf"(?<!\w){re.escape(p)}", low) for p in letter.FORBIDDEN_PHRASES)


def test_long_cover_letter_is_tightened_until_it_fits_one_page(monkeypatch, tmp_path):
    rendered, pages = [], iter([2, 1])
    monkeypatch.setattr(pdf_engine, "_render_pdf", lambda html, out: _record(rendered, html))
    monkeypatch.setattr(pdf_engine, "pdf_page_count", lambda path: next(pages))
    pdf_engine.render_cover_pdf("Text", tmp_path / "c.pdf", lang="en")
    assert len(rendered) == 2 and pdf_engine.COVER_FIT_CSS[0] not in rendered[0]
    assert pdf_engine.COVER_FIT_CSS[0] in rendered[1] and '<html lang="en">' in rendered[1]


async def _record(rendered, html):
    rendered.append(html)
