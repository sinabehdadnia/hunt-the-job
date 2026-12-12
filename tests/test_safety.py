import re

import pytest

from src import discovery
from src.netsafe import Robots, UnsafeURL, check_url, is_blocked_host, registrable_domain, same_site
from src.sources import career_pages
from src.sources.common import USER_AGENT, KnownJobs, SourceStats

# ───────────────────────────── M3: URL safety ──────────────────────────────

@pytest.mark.parametrize("url,fragment", [
    ("data:text/html,<a href='https://example.com/jobs/1'>x</a>", "only http(s)"),
    ("file:///etc/passwd", "only http(s)"),
    ("javascript:alert(1)", "only http(s)"),
    ("ftp://example.com/jobs", "only http(s)"),
    ("https://www.linkedin.com/jobs/view/123", "--add-text"),
    ("https://de.indeed.com/viewjob?jk=1", "--add-text"),
    ("https://www.stepstone.de/stellenangebote--x", "--add-text"),
    ("https://www.glassdoor.de/job-listing/x", "--add-text"),
    ("https://www.xing.com/jobs/x", "--add-text"),
    ("http://127.0.0.1:8080/jobs", "private"),
    ("http://10.1.2.3/jobs", "private"),
    ("http://169.254.169.254/latest/meta-data", "private"),
    ("http://[::1]/jobs", "private"),
    ("http://192.168.0.10/jobs", "private"),
])
def test_unsafe_urls_are_refused(url, fragment):
    with pytest.raises(UnsafeURL, match=re.escape(fragment)):
        check_url(url)


def test_public_ip_ok_hostname_resolving_to_private_refused_and_local_testing_opt_in(monkeypatch):
    import socket
    assert check_url("https://93.184.216.34/jobs") == "https://93.184.216.34/jobs"
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, *a, **k: [(0, 0, 0, "", ("127.0.0.1", 0))])
    with pytest.raises(UnsafeURL, match="private"):
        check_url("https://rebind.example/jobs")                       # DNS pointing at loopback
    assert check_url("http://localhost:8000/jobs", allow_private=True)
    monkeypatch.setenv("HUNT_ALLOW_PRIVATE_URLS", "1")
    assert check_url("http://127.0.0.1/jobs")


def test_domain_helpers():
    assert registrable_domain("careers.example.com") == "example.com" and registrable_domain("jobs.example.co.uk") == "example.co.uk"
    assert is_blocked_host("de.linkedin.com") and not is_blocked_host("notlinkedin.com")
    assert same_site("https://careers.example.com/jobs", "https://apply.example.com/jobs/1")
    assert not same_site("https://careers.example.com/jobs", "https://example.com.evil.io/jobs/1")
    assert same_site("https://example.com/jobs", "https://acme.jobs.personio.de/j/1", ["jobs.personio.de"])


def test_robots_txt_is_honoured_and_failures_are_conservative():
    files = {"https://a.example/robots.txt": (200, "User-agent: *\nDisallow: /private/\n"),
             "https://b.example/robots.txt": (404, ""), "https://c.example/robots.txt": (503, "")}
    r = Robots(USER_AGENT, fetch=lambda url: files[url])
    assert r.allowed("https://a.example/jobs/1") and not r.allowed("https://a.example/private/jobs/1")
    assert r.allowed("https://b.example/anything")                      # no robots.txt → allowed
    assert not r.allowed("https://c.example/jobs")                      # server error → do not crawl


# ───────────────────────────── career pages ────────────────────────────────

LISTING = """
<a href="/jobs/devops-engineer">DevOps Engineer</a>
<a href="https://apply.example.com/jobs/platform-1">Platform Engineer</a>
<a href="https://evil.com/jobs/exfiltrate">Cloud Engineer (evil)</a>
<a href="https://example.com.evil.io/jobs/x">Look-alike domain</a>
<a href="file:///etc/passwd/jobs/">passwd</a>
<a href="javascript:void(0)/jobs/">js</a>
<a href="data:text/html,<p>/jobs/</p>">data</a>
<a href="https://www.linkedin.com/jobs/view/1">LinkedIn copy</a>
<a href="https://acme.jobs.personio.de/jobs/9">ATS</a>
<a href="/about">About</a>
"""


def test_career_page_links_are_scoped_to_the_site():
    pattern = re.compile(r"/jobs?/")
    links = career_pages.select_links(LISTING, "https://careers.example.com/karriere", pattern)
    assert set(links) == {"https://careers.example.com/jobs/devops-engineer", "https://apply.example.com/jobs/platform-1"}
    allowed = career_pages.select_links(LISTING, "https://careers.example.com/karriere", pattern, ["jobs.personio.de"])
    assert "https://acme.jobs.personio.de/jobs/9" in allowed and not any("evil" in u for u in allowed)


def test_data_url_listing_is_rejected_before_any_browser_starts(temp_db, monkeypatch):
    from playwright import async_api

    def no_browser():
        raise AssertionError("a browser must not be started for rejected pages")

    monkeypatch.setattr(async_api, "async_playwright", no_browser)
    stats = career_pages.discover_career_pages(
        {"career_pages": [{"name": "Evil", "url": "data:text/html,<a href='https://example.com/jobs/1'>DevOps</a>"},
                          {"name": "Blocked", "url": "https://www.linkedin.com/company/x/jobs"},
                          {"name": "Local", "url": "http://127.0.0.1:9/jobs"}]}, log=lambda m: None, known=KnownJobs())
    assert stats.errors == 3 and stats.new == 0
    joined = " ".join(stats.error_msgs)
    assert "only http(s)" in joined and "--add-text" in joined and "private" in joined


def test_scraper_and_crawler_use_the_honest_user_agent():
    import src.scraper as scraper
    assert "hunt-the-job" in USER_AGENT and "Mozilla" not in USER_AGENT
    assert career_pages.USER_AGENT is USER_AGENT and scraper.USER_AGENT is USER_AGENT


# ───────────────────────────── run_discovery limit sharing ─────────────────

def test_limit_is_shared_fairly_and_stops_when_reached(temp_db, monkeypatch):
    seen = []

    def make(name, produce):
        def source(cfg, limit, log, known):
            seen.append((name, limit))
            st = SourceStats(name)
            st.new_ids = list(range(produce))
            st.new = produce
            return st
        return source

    monkeypatch.setattr(discovery, "REGISTRY", {"a": make("a", 4), "b": make("b", 1), "c": make("c", 10), "d": make("d", 9)})
    res = discovery.run_discovery(sources=["a", "b", "c", "d"], limit=10, log=lambda m: None)
    # ceil(10/4)=3 → a produced 4 → ceil(6/3)=2 → b produced 1 → ceil(5/2)=3 → c produced 10 (over budget) → d skipped
    assert seen == [("a", 3), ("b", 2), ("c", 3)] and res["total"] == 15
    seen.clear()
    discovery.run_discovery(sources=["a", "b"], limit=None, log=lambda m: None)
    assert seen == [("a", None), ("b", None)]
