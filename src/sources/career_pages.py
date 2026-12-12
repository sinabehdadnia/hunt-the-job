"""Company career pages: schema.org JobPosting JSON-LD first, generic link scraping as a fallback (Playwright)."""

import asyncio
import json
import re
from datetime import UTC, datetime
from urllib.parse import urldefrag, urljoin

from bs4 import BeautifulSoup

from src.netsafe import Robots, UnsafeURL, check_url, same_site
from src.normalize import Posting, format_salary, html_to_text, parse_date, title_passes_filter
from src.sources.common import USER_AGENT, KnownJobs, SourceStats, ingest

# ───────────────────────────── JSON-LD ─────────────────────────────────────

def _walk(node, out: list[dict]) -> None:
    if isinstance(node, list):
        for n in node:
            _walk(n, out)
    elif isinstance(node, dict):
        types = node.get("@type")
        types = [types] if isinstance(types, str) else (types or [])
        if "JobPosting" in types:
            out.append(node)
        for key in ("@graph", "itemListElement", "item", "mainEntity"):
            if key in node:
                _walk(node[key], out)


def extract_jobpostings(html: str) -> list[dict]:
    """All schema.org JobPosting objects embedded as JSON-LD (handles @graph, lists and ItemList)."""
    found: list[dict] = []
    for tag in BeautifulSoup(html, "html.parser").find_all("script", type=re.compile("ld\\+json", re.I)):
        try:
            _walk(json.loads(tag.string or tag.get_text(), strict=False), found)
        except (json.JSONDecodeError, TypeError):
            continue
    return found


def _name(v) -> str:
    if isinstance(v, dict):
        return str(v.get("name") or v.get("addressCountry") or "")
    return str(v or "")


def _jsonld_location(jp: dict) -> str:
    parts: list[str] = []
    locs = jp.get("jobLocation") or []
    for loc in locs if isinstance(locs, list) else [locs]:
        addr = loc.get("address", loc) if isinstance(loc, dict) else loc
        if isinstance(addr, dict):
            parts.append(", ".join(filter(None, [addr.get("addressLocality"), addr.get("addressRegion"),
                                                 _name(addr.get("addressCountry"))])))
        elif isinstance(addr, str):
            parts.append(addr)
    return "; ".join(dict.fromkeys(filter(None, parts)))


def jobposting_to_posting(jp: dict, source: str = "career_page", fallback_company: str = "Unknown Company",
                          fallback_url: str | None = None) -> Posting | None:
    """Map a JobPosting to a Posting; None if it has expired (validThrough in the past)."""
    valid = parse_date(jp.get("validThrough"))
    if valid and valid < datetime.now(UTC):
        return None
    location = _jsonld_location(jp)
    telecommute = str(jp.get("jobLocationType", "")).upper() == "TELECOMMUTE"
    reqs = jp.get("applicantLocationRequirements") or []
    req_names = ", ".join(filter(None, (_name(r) for r in (reqs if isinstance(reqs, list) else [reqs]))))
    if telecommute:
        location = "; ".join(filter(None, [location, f"Remote — {req_names}" if req_names else "Remote"]))
    emp = jp.get("employmentType")
    salary = "not stated"
    base = jp.get("baseSalary")
    if isinstance(base, dict):
        val = base.get("value") if isinstance(base.get("value"), dict) else {"value": base.get("value")}
        salary = format_salary(val.get("minValue") or val.get("value"), val.get("maxValue") or val.get("value"),
                               base.get("currency") or "EUR", str(val.get("unitText", "")).lower())
    return Posting(
        title=html_to_text(jp.get("title", "")).strip(),
        company=_name(jp.get("hiringOrganization")) or fallback_company,
        url=jp.get("url") or fallback_url, source=source, location=location,
        body=html_to_text(jp.get("description", "")), published=parse_date(jp.get("datePosted")),
        remote=True if telecommute else None, work_style="Remote" if telecommute else "Not stated",
        contract=", ".join(emp) if isinstance(emp, list) else (str(emp) if emp else "n/a"), salary=salary,
    )


# ───────────────────────────── crawler ─────────────────────────────────────

def select_links(html: str, base_url: str, pattern: re.Pattern,
                 allowed_domains: list[str] | None = None) -> dict[str, str]:
    """Candidate detail links of a listing page: http(s) only, same registrable domain as the listing (or on the
    allow list), not a blocked job-board host, matching `pattern`. {absolute_url: link text}"""
    links: dict[str, str] = {}
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
        href = urldefrag(urljoin(base_url, a["href"]))[0]
        text = a.get_text(" ", strip=True)
        if href == base_url or not text or href in links or not pattern.search(href):
            continue
        if not same_site(base_url, href, allowed_domains):
            continue
        try:
            check_url(href, allow_private=True)   # scheme + blocked hosts here; private ranges are enforced when fetching
        except UnsafeURL:
            continue
        links[href] = text
    return links


async def _discover(pages_cfg: list[dict], cfg: dict, limit: int | None, log, known: KnownJobs,
                    stats: SourceStats) -> None:
    from playwright.async_api import async_playwright

    from src.scraper import BLOCKED_TYPES, _extract_text_from_page

    robots = Robots(USER_AGENT)
    delay_ms = int(float(cfg.get("request_delay_s", 0.3)) * 1000)

    # validate every configured page BEFORE a browser is started: scheme, blocked hosts, private addresses, robots.txt
    valid = []
    for entry in pages_cfg:
        name, url = entry.get("name", "Unknown Company"), str(entry.get("url", ""))
        try:
            check_url(url, allow_private=bool(entry.get("allow_private")))
        except UnsafeURL as e:
            stats.fail(f"{name}: {e}")
            log(f"  🚫 {name}: {e}")
            continue
        if not await asyncio.to_thread(robots.allowed, url):
            stats.fail(f"{name}: disallowed by robots.txt")
            log(f"  🚫 {name}: listing page disallowed by robots.txt")
            continue
        valid.append(entry)
    if not valid:
        return

    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        try:
            for entry in valid:
                if limit is not None and stats.new >= limit:
                    return
                name, url = entry.get("name", "Unknown Company"), entry["url"]
                allow_private = bool(entry.get("allow_private"))
                allowed_domains = list(entry.get("allowed_domains") or [])

                host_ok: dict[str, bool] = {}

                async def guard(route, request, url=url, allow_private=allow_private, allowed_domains=allowed_domains,
                                host_ok=host_ok):
                    target = request.url
                    host = target.split("/")[2] if "://" in target else target
                    try:
                        if request.resource_type in BLOCKED_TYPES:
                            raise UnsafeURL("blocked resource type")
                        if host not in host_ok:
                            await asyncio.to_thread(check_url, target, allow_private)
                            host_ok[host] = True
                        if request.is_navigation_request() and not same_site(url, target, allowed_domains):
                            raise UnsafeURL("navigation leaves the configured site")
                    except UnsafeURL:
                        await route.abort()
                        return
                    await route.continue_()

                context = await browser.new_context(user_agent=USER_AGENT)
                await context.route("**/*", guard)
                try:
                    await _crawl_entry(context, name, url, entry, cfg, limit, log, known, stats, robots,
                                       allowed_domains, allow_private, delay_ms, _extract_text_from_page)
                finally:
                    await context.close()
        finally:
            await browser.close()


async def _crawl_entry(context, name, url, entry, cfg, limit, log, known, stats, robots, allowed_domains,
                       allow_private, delay_ms, extract_text) -> None:
    pattern = re.compile(entry.get("link_pattern", r"/(jobs?|stellen|karriere|careers?)/"), re.I)
    page = await context.new_page()
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await page.wait_for_timeout(2500)
        html = await page.content()
    except Exception as e:
        stats.fail(f"{name}: {e}")
        log(f"  ⚠️  {name}: could not load listing page: {e}")
        return
    finally:
        await page.close()

    # 1) structured data on the listing page itself
    listed = [p for p in (jobposting_to_posting(jp, "career_page", name, url) for jp in extract_jobpostings(html)) if p]
    if listed:
        log(f"  🏢 {name}: {len(listed)} JobPosting JSON-LD entries on the listing page")
        ingest(listed, cfg, limit, log, known, stats)

    # 2) generic link scraping, preferring JSON-LD on each detail page
    links = select_links(html, url, pattern, allowed_domains)
    log(f"  🏢 {name}: {len(links)} candidate links (same site only)")

    for href, text in links.items():
        if limit is not None and stats.new >= limit:
            return
        if known.has(href, None, None):
            stats.found += 1
            stats.duplicates += 1
            continue
        if not title_passes_filter(text, cfg):
            stats.found += 1
            stats.reject("title")
            continue
        if not await asyncio.to_thread(robots.allowed, href):
            stats.found += 1
            stats.reject("robots.txt")
            continue
        jp_page = await context.new_page()
        try:
            await jp_page.goto(href, wait_until="domcontentloaded", timeout=30000)
            await jp_page.wait_for_timeout(delay_ms + 1500)
            if not same_site(url, jp_page.url, allowed_domains):
                raise UnsafeURL(f"redirected off-site to {jp_page.url}")
            detail_html = await jp_page.content()
            postings = [p for p in (jobposting_to_posting(jp, "career_page", name, href)
                                    for jp in extract_jobpostings(detail_html)) if p]
            if postings:
                for p in postings:
                    p.url = p.url or href
            else:
                body = await extract_text(jp_page)
                postings = [Posting(title=text[:120], company=name, url=href, source="career_page", body=body)]
        except Exception as e:
            stats.fail(f"{href}: {e}")
            log(f"  ⚠️  {href}: {e}")
            continue
        finally:
            await jp_page.close()
        ingest(postings, cfg, limit, log, known, stats)


def discover_career_pages(cfg: dict, limit: int | None = None, log=print,
                          known: KnownJobs | None = None) -> SourceStats:
    stats, known = SourceStats("career_pages"), known or KnownJobs()
    pages = cfg.get("career_pages") or []
    if not pages:
        log("  ℹ️  No career_pages configured in preferences.yaml (discovery.career_pages).")
        return stats
    try:
        asyncio.run(_discover(pages, cfg, limit, log, known, stats))
    except Exception as e:
        stats.fail(str(e))
        log(f"  ⚠️  career_pages: {e}")
    return stats
