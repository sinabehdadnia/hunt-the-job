"""End-to-end link-only import: a real local HTTP server serves job pages and `main.py --discover <URL>`
reads them into a temp database — no mocked fetch path, from CLI argument to stored job row."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import main as cli
import src.db as db

DESC = ("Als DevOps Engineer betreust du unsere Kubernetes-Plattform, baust CI/CD-Pipelines mit GitLab CI und "
        "automatisierst den Betrieb mit Python und Terraform. Du arbeitest hybrid in Berlin im Team. ") * 2

_JSONLD = {"@context": "https://schema.org", "@type": "JobPosting", "title": "DevOps Engineer (m/w/d)",
           "description": f"<p>{DESC}</p>", "datePosted": "2026-11-10",
           "hiringOrganization": {"@type": "Organization", "name": "Beispiel AG"},
           "jobLocation": {"@type": "Place", "address": {"addressLocality": "Berlin", "addressRegion": "BE",
                                                         "addressCountry": "DE"}}}
JSONLD_PAGE = (f'<html><head><script type="application/ld+json">{json.dumps(_JSONLD)}</script></head>'
               f"<body><p>Karriereportal</p></body></html>")
JS_ONLY_PAGE = ("<html><head><title>Careers</title></head><body><div id='app'>Loading…</div><script>"
                "document.getElementById('app').innerHTML = '<h1>Site Reliability Engineer</h1><p>" + DESC + "</p>';"
                "</script></body></html>")
PAGES = {"/job-devops": JSONLD_PAGE, "/js-only": JS_ONLY_PAGE, "/blocked": JSONLD_PAGE}


@pytest.fixture
def job_server():
    """Local HTTP server; /robots.txt disallows /blocked, and every request path is counted."""
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append(self.path)
            if self.path == "/robots.txt":
                body, ctype = "User-agent: *\nDisallow: /blocked\n", "text/plain"
            elif self.path in PAGES:
                body, ctype = PAGES[self.path], "text/html; charset=utf-8"
            else:
                self.send_error(404)
                return
            data = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", requests
    server.shutdown()
    server.server_close()


@pytest.fixture
def private_ok(monkeypatch):
    monkeypatch.setenv("HUNT_ALLOW_PRIVATE_URLS", "1")   # the local test server is on purpose private


def test_discover_imports_a_link_only_job_end_to_end(job_server, temp_db, private_ok):
    base, requests = job_server
    assert cli.main(["--discover", f"{base}/job-devops?utm_source=newsletter"]) == 0
    job = db.get_all_jobs()[0]
    assert job["title"] == "DevOps Engineer (m/w/d)"
    assert job["company"] == "Beispiel AG"
    assert "Berlin" in job["location"] and "BE" in job["location"]
    assert job["url"] == f"{base}/job-devops"          # canonical URL: tracking parameter dropped
    assert job["source"] == "link"
    assert "Kubernetes" in job["raw_text"] and "<p>" not in job["raw_text"]
    assert requests == ["/robots.txt", "/job-devops"]  # one robots check, one page request

    assert cli.main(["--discover", f"{base}/job-devops"]) == 0          # re-supplying the link changes nothing
    assert len(db.get_all_jobs()) == 1 and len([p for p in requests if p.startswith("/job-devops")]) == 1


def test_discover_reads_a_javascript_only_page_via_the_browser_fallback(job_server, temp_db, private_ok):
    base, requests = job_server
    assert cli.main(["--discover", f"{base}/js-only"]) == 0
    job = db.get_all_jobs()[0]
    assert job["title"] == "Site Reliability Engineer"     # only visible after JavaScript ran
    assert "Kubernetes" in job["raw_text"]
    assert job["company"] == "Unknown Company"             # the page never reveals a company


def test_discover_respects_robots_txt_end_to_end(job_server, temp_db, private_ok):
    base, requests = job_server
    assert cli.main(["--discover", f"{base}/blocked"]) == 1
    assert "/blocked" not in requests                      # a disallowed page is never fetched
    assert db.get_all_jobs() == []
