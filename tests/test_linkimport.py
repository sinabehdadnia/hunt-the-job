"""Single job-link import (LinkedIn, StepStone, ...): extraction, canonical URLs, refusals, dedupe, safety."""

import json

import pytest

from src import db, linkimport
from src.linkimport import LinkUnavailable, canonical_url, import_job_link
from src.netsafe import UnsafeURL, check_url

DESC = ("Als DevOps Engineer betreust du unsere Kubernetes-Plattform, baust CI/CD-Pipelines mit GitLab CI und automatisierst "
        "den Betrieb mit Python und Terraform. Du arbeitest im Team in Berlin und hybrid. ") * 2


def _jsonld_page(**over):
    jp = {"@context": "https://schema.org", "@type": "JobPosting", "title": "DevOps Engineer (m/w/d)",
          "description": f"<p>{DESC}</p>", "datePosted": "2026-11-10",
          "hiringOrganization": {"@type": "Organization", "name": "Beispiel AG"},
          "jobLocation": {"@type": "Place", "address": {"addressLocality": "Berlin", "addressRegion": "BE",
                                                       "addressCountry": "DE"}}, **over}
    return f'<html><head><script type="application/ld+json">{json.dumps(jp)}</script></head><body>x</body></html>'


LINKEDIN_MARKUP = f"""<html><body><h1 class="top-card-layout__title">Cloud Engineer</h1>
<a class="topcard__org-name-link">Muster GmbH</a><span class="topcard__flavor--bullet">Köln</span>
<div class="show-more-less-html__markup"><p>{DESC}</p></div></body></html>"""


def _fetch(status=200, html="", final=None):
    return lambda url, **kw: (status, html, final or url)


@pytest.mark.parametrize("url,expected", [
    ("https://de.linkedin.com/jobs/view/devops-engineer-at-acme-3912345678?trk=public_jobs&refId=abc",
     "https://www.linkedin.com/jobs/view/3912345678/"),
    ("https://www.linkedin.com/jobs/search/?currentJobId=3912345678&keywords=devops",
     "https://www.linkedin.com/jobs/view/3912345678/"),
    ("https://de.indeed.com/viewjob?jk=abcdef0123456789&from=serp&utm_source=x", "https://de.indeed.com/viewjob?jk=abcdef0123456789"),
    ("https://www.stepstone.de/stellenangebote--x--123-inline.html?utm_campaign=a&ref=b#top",
     "https://www.stepstone.de/stellenangebote--x--123-inline.html"),
    ("https://jobs.example.com/p?id=7&utm_medium=mail", "https://jobs.example.com/p?id=7"),
])
def test_canonical_url_strips_tracking_and_reduces_to_the_posting_id(url, expected):
    assert canonical_url(url) == expected


def test_jsonld_posting_is_stored_with_company_location_source_and_canonical_url(temp_db):
    r = import_job_link("https://www.stepstone.de/stellenangebote--x--123-inline.html?utm_source=a",
                        fetch=_fetch(html=_jsonld_page()))
    assert r["new"] and r["source"] == "stepstone" and r["company"] == "Beispiel AG"
    row = db.get_job(r["id"])
    assert row["url"] == "https://www.stepstone.de/stellenangebote--x--123-inline.html" and "Berlin" in row["location"]
    assert "Kubernetes" in row["raw_text"] and "<p>" not in row["raw_text"] and row["source"] == "stepstone"


def test_markup_fallback_reads_linkedin_style_pages_and_cli_overrides_win(temp_db):
    r = import_job_link("https://www.linkedin.com/jobs/view/3912345678", fetch=_fetch(html=LINKEDIN_MARKUP))
    assert (r["title"], r["company"], r["source"]) == ("Cloud Engineer", "Muster GmbH", "linkedin")
    r2 = import_job_link("https://www.linkedin.com/jobs/view/3912345679", title="Platform Engineer", company="Andere AG",
                         fetch=_fetch(html=LINKEDIN_MARKUP))
    assert (r2["title"], r2["company"]) == ("Platform Engineer", "Andere AG")


def test_same_link_twice_is_not_fetched_or_stored_again(temp_db):
    first = import_job_link("https://www.linkedin.com/jobs/view/x-3912345678?trk=a", fetch=_fetch(html=LINKEDIN_MARKUP))

    def boom(url, **kw):
        raise AssertionError("must not fetch an already tracked posting")
    again = import_job_link("https://de.linkedin.com/jobs/view/3912345678/?refId=zz", fetch=boom)
    assert again["id"] == first["id"] and again["new"] is False and len(db.get_all_jobs()) == 1


@pytest.mark.parametrize("status,html,final,needle", [
    (403, "<html>Access Denied</html>", None, "refused the request (HTTP 403)"),
    (999, "", None, "refused the request (HTTP 999)"),
    (404, "<html>not here</html>", None, "not found or has been removed"),
    (200, "<html><body>Please sign in</body></html>", "https://www.linkedin.com/authwall?trk=x", "login wall"),
    (200, "<html><body><p>Verify you are human (captcha)</p></body></html>", None, "no readable job description"),
])
def test_refusals_are_reported_with_the_paste_fallback_and_nothing_is_stored(temp_db, status, html, final, needle):
    with pytest.raises(LinkUnavailable) as e:
        import_job_link("https://www.stepstone.de/stellenangebote--x--1-inline.html", fetch=_fetch(status, html, final))
    assert needle in str(e.value) and "--add-text" in str(e.value) and "--url" in str(e.value)
    assert db.get_all_jobs() == []


def test_expired_posting_is_refused(temp_db):
    with pytest.raises(LinkUnavailable, match="expired"):
        import_job_link("https://www.glassdoor.de/job-listing/x-JV1.htm",
                        fetch=_fetch(html=_jsonld_page(validThrough="2020-01-01")))


def test_missing_title_asks_for_title_flag(temp_db):
    page = LINKEDIN_MARKUP.replace('<h1 class="top-card-layout__title">Cloud Engineer</h1>', "")
    with pytest.raises(LinkUnavailable, match="--title"):
        import_job_link("https://www.linkedin.com/jobs/view/3912345680", fetch=_fetch(html=page))


def test_only_explicit_links_may_reach_job_boards_and_private_targets_stay_refused():
    with pytest.raises(UnsafeURL):
        check_url("https://www.linkedin.com/jobs/view/1")                       # crawlers/configured pages: still refused
    assert check_url("https://www.linkedin.com/jobs/view/1", allow_private=True, allow_boards=True)
    with pytest.raises(UnsafeURL):
        check_url("http://127.0.0.1/jobs/view/1", allow_boards=True)             # SSRF protection stays on
    with pytest.raises(UnsafeURL):
        check_url("file:///etc/passwd", allow_boards=True)


def test_redirect_to_a_private_address_is_refused(temp_db):
    with pytest.raises(UnsafeURL):
        import_job_link("https://www.stepstone.de/stellenangebote--x--1-inline.html",
                        fetch=_fetch(html=_jsonld_page(), final="http://127.0.0.1/internal"))


def test_linked_company_page_respects_robots_before_fetching(monkeypatch):
    monkeypatch.setattr(linkimport, "check_url", lambda url, **kw: url)
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        return 200, "User-agent: *\nDisallow: /jobs\n", url

    with pytest.raises(LinkUnavailable, match="robots.txt"):
        linkimport.fetch_posting("https://jobs.example.org/jobs/1", fetch=fetch)
    assert calls == ["https://jobs.example.org/robots.txt"]


def test_linked_company_page_can_use_plain_html_body(monkeypatch):
    monkeypatch.setattr(linkimport, "check_url", lambda url, **kw: url)
    calls = []

    def fetch(url, **kwargs):
        calls.append(url)
        if url.endswith("/robots.txt"):
            return 404, "", url
        return 200, f"<html><body><nav>Navigation noise</nav><h1>DevOps Engineer</h1><p>{DESC}</p></body></html>", url

    posting = linkimport.fetch_posting("https://jobs.example.org/jobs/1", fetch=fetch)
    assert "Kubernetes-Plattform" in posting.body and "Navigation noise" not in posting.body
    assert calls == ["https://jobs.example.org/robots.txt", "https://jobs.example.org/jobs/1"]


def test_linked_page_rejects_private_address_before_fetching(monkeypatch):
    monkeypatch.delenv("HUNT_ALLOW_PRIVATE_URLS", raising=False)
    calls = []
    with pytest.raises(UnsafeURL):
        linkimport.fetch_posting("http://127.0.0.1/jobs/1",
                                 fetch=lambda *a, **k: calls.append(a))
    assert not calls


JS_ONLY_PAGE = "<html><head><title>Careers</title></head><body><div id='app'>Loading…</div></body></html>"


def test_js_only_page_is_rendered_in_the_browser_and_stored_with_all_fields(temp_db, monkeypatch):
    monkeypatch.setattr(linkimport, "check_url", lambda url, **kw: url)
    fetched, rendered = [], []

    def fetch(url, **kwargs):
        fetched.append(url)
        return (404, "", url) if url.endswith("/robots.txt") else (200, JS_ONLY_PAGE, url)

    def render(url):
        rendered.append(url)
        return _jsonld_page()

    r = import_job_link("https://jobs.example.com/devops/1", fetch=fetch, render=render)
    assert fetched == ["https://jobs.example.com/robots.txt", "https://jobs.example.com/devops/1"]
    assert rendered == ["https://jobs.example.com/devops/1"]
    assert (r["title"], r["company"], r["location"], r["new"]) == (
        "DevOps Engineer (m/w/d)", "Beispiel AG", "Berlin, BE, DE", True)
    row = db.get_job(r["id"])
    assert "Kubernetes" in row["raw_text"] and "Berlin" in row["location"]


def test_browser_fallback_failure_keeps_the_original_reason_and_the_paste_hint(temp_db, monkeypatch):
    monkeypatch.setattr(linkimport, "check_url", lambda url, **kw: url)

    def render(url):
        raise RuntimeError("no chromium installed")

    with pytest.raises(LinkUnavailable) as e:
        import_job_link("https://jobs.example.com/devops/1", fetch=_fetch(200, JS_ONLY_PAGE), render=render)
    msg = str(e.value)
    assert "no readable job description" in msg and "no chromium installed" in msg and "--add-text" in msg
    assert db.get_all_jobs() == []


def test_refusals_never_launch_the_browser(temp_db, monkeypatch):
    monkeypatch.setattr(linkimport, "check_url", lambda url, **kw: url)

    def render(url):
        pytest.fail("a refused page must not be rendered")

    with pytest.raises(LinkUnavailable, match="HTTP 403"):
        linkimport.fetch_posting("https://jobs.example.com/jobs/1",
                                 fetch=_fetch(403, "<html>denied</html>"), render=render)


def test_job_boards_get_no_browser_fallback(temp_db):
    with pytest.raises(LinkUnavailable, match="no readable job description"):
        import_job_link("https://www.linkedin.com/jobs/view/3912345681", fetch=_fetch(200, JS_ONLY_PAGE),
                        render=lambda url: pytest.fail("boards must not be rendered"))


def test_itemprops_are_read_when_a_page_has_no_jsonld(temp_db, monkeypatch):
    monkeypatch.setattr(linkimport, "check_url", lambda url, **kw: url)
    page = (f'<html><body><h1 itemprop="title">Platform Engineer</h1>'
            f'<div itemprop="hiringOrganization" itemscope itemtype="https://schema.org/Organization">'
            f'<span itemprop="name">Nordcloud AG</span></div>'
            f'<div itemprop="jobLocation" itemscope itemtype="https://schema.org/Place">'
            f'<span itemprop="addressLocality">Essen</span></div>'
            f'<div class="job-description"><p>{DESC}</p></div></body></html>')
    r = import_job_link("https://jobs.example.com/platform-engineer", fetch=_fetch(html=page))
    assert (r["title"], r["company"], r["location"]) == ("Platform Engineer", "Nordcloud AG", "Essen")


def test_location_override_wins_and_is_stored(temp_db):
    r = import_job_link("https://www.stepstone.de/stellenangebote--x--123-inline.html",
                        location="Köln", fetch=_fetch(html=_jsonld_page()))
    assert r["location"] == "Köln" and db.get_job(r["id"])["location"] == "Köln"


def test_already_tracked_link_returns_the_stored_metadata_without_fetching(temp_db):
    first = import_job_link("https://www.stepstone.de/stellenangebote--x--123-inline.html",
                            fetch=_fetch(html=_jsonld_page()))

    def boom(url, **kw):
        raise AssertionError("must not fetch an already tracked posting")

    again = import_job_link("https://www.stepstone.de/stellenangebote--x--123-inline.html?utm_source=x", fetch=boom)
    assert again == {"id": first["id"], "new": False, "title": "DevOps Engineer (m/w/d)", "company": "Beispiel AG",
                     "location": "Berlin, BE, DE", "source": "stepstone",
                     "url": "https://www.stepstone.de/stellenangebote--x--123-inline.html"}
