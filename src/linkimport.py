"""Import ONE job posting from a link the user hands over (LinkedIn, StepStone, Glassdoor, Indeed, Xing, or any site).

This is deliberately not a crawler: one explicit link → one page request, like a link preview.
  * no login, no cookies, no account, no search or listing pages, no pagination
  * honest user agent; no captcha / login-wall / bot-protection circumvention — if the site refuses, the tool says so
    and points to the paste import (`--add-text`)
  * redirects are checked too (public http(s) addresses only)

Extraction order: schema.org JobPosting JSON-LD (most boards embed it) → page markup (LinkedIn-style card,
schema.org items, generic description containers). A page that loads but renders its description with
JavaScript is retried once in a headless browser. `--title` / `--company` / `--location` override whatever
was found.
"""

import re
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup

from src.db import get_job, insert_job, job_id_for_url, mark_link_fetched
from src.netsafe import Robots, UnsafeURL, check_url, host_of, is_blocked_host
from src.normalize import Posting, build_raw_text, html_to_text, title_has_url
from src.sources.career_pages import extract_jobpostings, jobposting_to_posting
from src.sources.common import KnownJobs

MIN_DESCRIPTION_CHARS = 300
BLOCK_STATUS = {401, 403, 429, 451, 999}
BLOCK_MARKERS = re.compile(r"captcha|unusual traffic|access denied|pardon our interruption|authwall|are you a robot|"
                           r"verify you are human|cf-chl|datadome|enable javascript and cookies", re.I)
LOGIN_PATHS = re.compile(r"/(?:authwall|login|signin|sign-in|uas/login|checkpoint)\b", re.I)
TRACKING_PARAMS = re.compile(r"^(utm_.*|trk.*|tracking.*|refid|ref|currentjobid|position|pagenum|origin|src|from|fbclid|"
                             r"gclid|mc_.*|lipi|licu|eba|trkemail)$", re.I)
URL_IN_TEXT = re.compile(r"https?://[^\s<>\"']+", re.I)
SOURCE_BY_HOST = {"linkedin.com": "linkedin", "stepstone.de": "stepstone", "stepstone.com": "stepstone",
                  "glassdoor.com": "glassdoor", "glassdoor.de": "glassdoor", "indeed.com": "indeed",
                  "indeed.de": "indeed", "xing.com": "xing"}
LINK_USER_AGENT = "hunt-the-job/0.2 (personal job search)"


class LinkUnavailable(ValueError):
    """The page could not be read (blocked, login wall, expired, no job description)."""


class UnreadablePosting(LinkUnavailable):
    """The page loaded but carries no readable description — a JavaScript-only page the browser fallback
    in fetch_posting can still try to render."""


def valid_link(url: str) -> bool:
    if not url or len(url) > 4096 or re.search(r"[\s\x00-\x1f\x7f]", url):
        return False
    try:
        parsed = urlparse(url)
        return bool(parsed.scheme.lower() in ("http", "https") and parsed.hostname and not parsed.username
                    and not parsed.password and (parsed.port is None or parsed.port > 0))
    except ValueError:
        return False


def links_in_text(text: str) -> list[str]:
    links = []
    for match in URL_IN_TEXT.finditer(text or ""):
        url = match.group().rstrip(".,;:!?")
        for closing, opening in ((")", "("), ("]", "["), ("}", "{")):
            while url.endswith(closing) and url.count(closing) > url.count(opening):
                url = url[:-1]
        if valid_link(url) and url not in links:
            links.append(url)
    return links


def source_for(url: str) -> str:
    host = host_of(url)
    return next((name for dom, name in SOURCE_BY_HOST.items() if host == dom or host.endswith("." + dom)), "link")


def canonical_url(url: str) -> str:
    """Stable URL for de-duplication: tracking parameters dropped, LinkedIn/Indeed reduced to the posting id."""
    p = urlparse(url.strip())
    host = p.netloc.lower()
    query = dict(parse_qsl(p.query))
    if host.endswith("linkedin.com"):
        m = re.search(r"/jobs/view/(?:[^/?#]*-)?(\d{6,})", p.path)
        job_id = m.group(1) if m else (query.get("currentJobId") if "/jobs/" in p.path else None)
        if job_id and re.fullmatch(r"\d{6,}", job_id):
            return f"https://www.linkedin.com/jobs/view/{job_id}/"
    if "indeed." in host and query.get("jk"):
        return urlunparse((p.scheme, p.netloc, p.path, "", urlencode({"jk": query["jk"]}), ""))
    kept = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    return urlunparse((p.scheme, p.netloc, p.path, p.params, urlencode(kept), ""))


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def __init__(self, redirect_policy=None):
        super().__init__()
        self.redirect_policy = redirect_policy

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl, allow_boards=True)
        if self.redirect_policy and not self.redirect_policy(newurl):
            raise LinkUnavailable("the redirect target is disallowed by robots.txt")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_html(url: str, timeout: int = 20, redirect_policy=None) -> tuple[int, str, str]:
    """One GET. Returns (status, html, final_url); HTTP errors are returned, not raised."""
    opener = urllib.request.build_opener(_CheckedRedirects(redirect_policy))
    req = urllib.request.Request(url, headers={"User-Agent": LINK_USER_AGENT, "Accept": "text/html,application/xhtml+xml",
                                               "Accept-Language": "de,en;q=0.8"})
    try:
        with opener.open(req, timeout=timeout) as resp:
            charset = resp.headers.get_content_charset() or "utf-8"
            try:
                body = resp.read(3_000_000).decode(charset, "replace")
            except LookupError:
                raise LinkUnavailable("the page uses an unsupported character encoding") from None
            return resp.status, body, resp.geturl()
    except urllib.error.HTTPError as e:
        try:
            body = e.read(300_000).decode("utf-8", "replace")
        except Exception:
            body = ""
        return e.code, body, url


def _first_text(soup: BeautifulSoup, selectors: list[str], min_chars: int = 0) -> str:
    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            text = html_to_text(str(el)).strip()
            if len(text) >= min_chars:
                return text
    return ""


_GENERIC_SITE_NAMES = re.compile(
    r"^(?:greenhouse|lever|ashby|workday|personio|recruitee|smartrecruiters|linkedin|indeed|glassdoor|"
    r"careers?|jobs?|karriere|stellenangebote|join|bamboohr|teamtailor|icims|taleo|successfactors)$",
    re.I,
)
_CAREER_SUFFIX_RE = re.compile(
    r"\s*(?:[-–—|·:]\s*)?\b(?:careers?|jobs?|karriere|stellenangebote|hiring|recruiting|job\s*board)\b.*$",
    re.I,
)
_DNS_COMPANY_RE = re.compile(r"^(?:https?://)?(?:www\.|jobs\.|careers\.|karriere\.)?[a-z0-9-]+\.[a-z]{2,}(?:/.*)?$", re.I)


def _clean_company_candidate(raw: str, title: str = "") -> str:
    val = re.sub(r"\s+", " ", (raw or "")).strip(" |-–—·:,")
    if not val or len(val) > 120:
        return ""
    val = _CAREER_SUFFIX_RE.sub("", val).strip(" |-–—·:,")
    if not val or _GENERIC_SITE_NAMES.fullmatch(val) or _DNS_COMPANY_RE.fullmatch(val):
        return ""
    if title and val.lower() == title.strip().lower():
        return ""
    return val


def _extract_company_from_soup(soup: BeautifulSoup, title: str = "") -> str:
    """Extract the real hiring company name from markup, JSON-LD Organization, OG/meta tags, or `<title>`."""
    direct = _first_text(
        soup,
        [
            "a.topcard__org-name-link",
            "[itemprop='hiringOrganization'] [itemprop='name']",
            "[itemprop='hiringOrganization']",
            ".topcard__flavor:not(.topcard__flavor--bullet)",
            "[data-at='header-company-name']",
            "[data-testid='company-name']",
            ".company-name",
            "[class*='companyName']",
        ],
    )
    cleaned = _clean_company_candidate(direct, title)
    if cleaned:
        return cleaned

    # Check JSON-LD Organization / WebSite blocks
    import json

    for script in soup.find_all("script", attrs={"type": re.compile(r"ld\+json", re.I)}):
        try:
            payload = json.loads(script.string or "")
        except Exception:
            continue
        nodes = payload if isinstance(payload, list) else (payload.get("@graph") if isinstance(payload, dict) and isinstance(payload.get("@graph"), list) else [payload])
        for node in nodes:
            if not isinstance(node, dict):
                continue
            ntype = str(node.get("@type") or "").lower()
            if ntype in ("organization", "corporation", "website") and isinstance(node.get("name"), str):
                cleaned = _clean_company_candidate(node["name"], title)
                if cleaned:
                    return cleaned

    # OpenGraph / meta site name
    for attrs in ({"property": "og:site_name"}, {"name": "application-name"}, {"name": "author"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and tag.get("content"):
            cleaned = _clean_company_candidate(str(tag["content"]), title)
            if cleaned:
                return cleaned

    # Page <title> patterns: "Role - Company", "Role | Company", "Role at/bei Company"
    if soup.title and soup.title.string:
        pt = re.sub(r"\s+", " ", soup.title.string).strip()
        m_at = re.search(r"\b(?:at|bei|@)\s+([^|–—-]{2,80})", pt, re.I)
        if m_at:
            cleaned = _clean_company_candidate(m_at.group(1), title)
            if cleaned:
                return cleaned
        parts = [p.strip() for p in re.split(r"\s*[|–—]\s*|\s+-\s+", pt) if p.strip()]
        for part in reversed(parts):
            cleaned = _clean_company_candidate(part, title)
            if cleaned and (not title or title.lower() not in cleaned.lower()):
                return cleaned

    # Header/nav logo alt text
    for img in soup.select("header img[alt], nav img[alt]")[:4]:
        alt = re.sub(r"\b(?:logo|icon|brand)\b", "", str(img.get("alt") or ""), flags=re.I).strip()
        cleaned = _clean_company_candidate(alt, title)
        if cleaned:
            return cleaned

    return ""


def posting_from_markup(html: str, url: str, source: str) -> Posting | None:
    """Fallback when the page has no JobPosting JSON-LD: LinkedIn-style top card, schema.org items and generic
    description containers."""
    soup = BeautifulSoup(html, "html.parser")
    body = _first_text(soup, [".show-more-less-html__markup", ".description__text", "[data-at='job-ad-content']",
                              "[class*='job-description']", "[class*='jobDescription']", "[class*='job-details']",
                              "article", "main"], MIN_DESCRIPTION_CHARS)
    if not body and soup.select_one("h1"):
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside", "form"]):
            tag.decompose()
        body = _first_text(soup, ["body"], MIN_DESCRIPTION_CHARS)
        if BLOCK_MARKERS.search(body) or re.search(r"\b(?:sign in|log in|anmelden)\b", body, re.I):
            body = ""
    if not body:
        return None
    title = _first_text(soup, ["h1.top-card-layout__title", "[itemprop='title']", "h1"]) or ""
    company = _extract_company_from_soup(soup, title)
    location = _first_text(soup, [".topcard__flavor--bullet", "[itemprop='jobLocation'] [itemprop='addressLocality']"]) or ""
    return Posting(title=title, company=company, url=url, source=source, location=location, body=body)


def extract_posting(html: str, url: str, source: str) -> Posting:
    """JobPosting JSON-LD first, page markup second. Raises LinkUnavailable if there is no usable description."""
    for jp in extract_jobpostings(html):
        posting = jobposting_to_posting(jp, source=source, fallback_company="", fallback_url=url)
        if posting is None:
            raise LinkUnavailable("this posting has expired (validThrough is in the past)")
        if len(posting.body) >= MIN_DESCRIPTION_CHARS:
            posting.url = url
            if not posting.company or _DNS_COMPANY_RE.fullmatch(posting.company) or _GENERIC_SITE_NAMES.fullmatch(posting.company):
                soup = BeautifulSoup(html, "html.parser")
                better = _extract_company_from_soup(soup, posting.title)
                if better:
                    posting.company = better
            return posting
    posting = posting_from_markup(html, url, source)
    if posting is None:
        raise UnreadablePosting("the page contains no readable job description (login wall or JavaScript-only page)")
    return posting


def explain_block(status: int, final_url: str) -> str | None:
    """A reason string if the response is a refusal / login wall / not-found page, else None."""
    if status in BLOCK_STATUS:
        return f"the site refused the request (HTTP {status})"
    if status in (404, 410):
        return f"the posting was not found or has been removed (HTTP {status})"
    if status >= 400:
        return f"the site answered HTTP {status}"
    if LOGIN_PATHS.search(urlparse(final_url).path):
        return "the site redirected to a login wall"
    return None


def _paste_hint(url: str) -> str:
    return (f"Open the posting in your browser, copy its text into a file and run: "
            f"python main.py --add-text FILE --title \"…\" --company \"…\" --url \"{url}\"")


def _browser_render(url: str) -> str:
    from src.scraper import render_page_html
    return render_page_html(url)


DEFAULT_RENDER = _browser_render


def _with_bot_hint(error: LinkUnavailable, html: str) -> LinkUnavailable:
    suspicious = BLOCK_MARKERS.search(html or "") and "not found" not in str(error)
    return LinkUnavailable(f"{error}" + (" (bot protection detected)" if suspicious else ""))


def fetch_posting(url: str, fetch=None, render=DEFAULT_RENDER) -> Posting:
    """Read one explicitly provided posting without storing it. Company sites must allow robots.txt.

    A page that loads but carries no readable description (JavaScript-only) is retried once in a headless
    browser; refusals are never worked around."""
    fetch = fetch or fetch_html
    check_url(url, allow_boards=True)

    def fetch_robots(robots_url):
        check_url(robots_url, allow_boards=True)
        status, text, final_url = fetch(robots_url)
        check_url(final_url, allow_boards=True)
        return status, text

    robots = Robots(LINK_USER_AGENT, fetch=fetch_robots)

    def allowed(target):
        return is_blocked_host(host_of(target)) or robots.allowed(target)

    if not allowed(url):
        raise LinkUnavailable("the page is disallowed by robots.txt")
    status, html, final_url = fetch(url, redirect_policy=allowed)
    check_url(final_url, allow_boards=True)
    if not allowed(final_url):
        raise LinkUnavailable("the redirect target is disallowed by robots.txt")
    reason = explain_block(status, final_url)
    if reason:
        raise LinkUnavailable(reason)
    try:
        return extract_posting(html, url, source_for(url))
    except UnreadablePosting as unreadable:
        if render is None or is_blocked_host(host_of(url)):
            raise _with_bot_hint(unreadable, html) from None
        try:
            return extract_posting(render(url), url, source_for(url))
        except UnsafeURL:
            raise
        except Exception as e:   # browser unavailable, timeout, … — keep the original reason
            raise LinkUnavailable(f"{unreadable}; the browser fallback failed: {e}") from None


def import_job_link(url: str, title: str | None = None, company: str | None = None, location: str | None = None,
                    fetch=fetch_html, render=DEFAULT_RENDER) -> dict:
    """Fetch one posting page and store it — title, company and location are read from the page unless
    overridden. Returns {id, new, title, company, location, source, url}. Raises LinkUnavailable (with the
    paste-import hint) when the page cannot be read, UnsafeURL for non-public addresses."""
    if title and title_has_url(title):
        raise ValueError("The job title cannot contain a URL.")
    check_url(url, allow_boards=True)
    canon = canonical_url(url)
    existing = job_id_for_url(canon)
    source = source_for(url)
    if existing:
        job = get_job(existing)
        return {"id": existing, "new": False, "title": title or job["title"], "company": company or job["company"],
                "location": location or job["location"] or "", "source": source, "url": canon}
    try:
        posting = fetch_posting(canon, fetch=fetch, render=render)
    except LinkUnavailable as e:
        raise LinkUnavailable(f"{e}. {_paste_hint(url)}") from None
    posting.title = (title or posting.title or "").strip()
    posting.company = (company or posting.company or "").strip()
    posting.location = (location or posting.location or "").strip()
    if not posting.title:
        raise LinkUnavailable(f"no job title found on the page; pass --title. {_paste_hint(url)}")
    if title_has_url(posting.title):
        raise LinkUnavailable(f"the page returned a URL instead of a job title; pass --title. {_paste_hint(url)}")
    if not posting.company or _DNS_COMPANY_RE.fullmatch(posting.company) or _GENERIC_SITE_NAMES.fullmatch(posting.company):
        from src import paste as paste_mod

        guessed = paste_mod.heuristic_metadata(posting.body).get("company")
        posting.company = guessed or "Unknown Company"
    posting.url = canon
    dup = posting.company != "Unknown Company" and KnownJobs().find(
        canon, posting.company, posting.title, posting.location) is not None
    job_id = insert_job(title=posting.title, company=posting.company, raw_text=build_raw_text(posting), url=canon,
                        location=posting.location or None, source=source)
    mark_link_fetched(job_id, canon)   # the description is already stored; enrichment must not read this link twice
    return {"id": job_id, "new": True, "title": posting.title, "company": posting.company,
            "location": posting.location, "source": source, "url": canon, "possible_duplicate": dup}
