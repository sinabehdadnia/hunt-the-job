"""Job page reading: a safe headless-Chromium renderer for JavaScript-only pages, plus text import helpers.

Job links are imported by src/linkimport.py (one explicit page, robots-aware); this module provides the
browser primitive it falls back to when a page renders its description with JavaScript, and the text
cleanup/import used by the copy-paste importers."""

import asyncio

from bs4 import BeautifulSoup
from playwright.async_api import BrowserContext, Page, async_playwright

from src.db import insert_job
from src.netsafe import Robots, check_url
from src.sources.common import USER_AGENT

# Resources to block to minimize RAM usage and speed up page loads
BLOCKED_TYPES = {"image", "media", "font", "stylesheet", "other"}
RENDER_TIMEOUT_MS = 30_000


async def _extract_text_from_page(page: Page) -> str:
    """Extract clean body text from the loaded page."""
    html = await page.content()
    soup = BeautifulSoup(html, "html.parser")

    # Remove noise elements
    for tag in soup(["script", "style", "noscript", "header", "footer",
                     "nav", "aside", "svg", "iframe", "form"]):
        tag.decompose()

    # Try common job-posting content containers first
    for selector in [
        "[class*='job-description']", "[class*='job-details']",
        "[class*='description']", "article", "main", ".content", "#content"
    ]:
        el = soup.select_one(selector)
        if el and len(el.get_text(strip=True)) > 200:
            return clean_text(el.get_text(separator="\n"))

    # Fallback: full body
    return clean_text(soup.get_text(separator="\n"))


def clean_text(text: str) -> str:
    """Strip every line and drop blank lines."""
    return "\n".join(line for line in (raw.strip() for raw in text.splitlines()) if line)


async def _guard_resources(route, request):
    """Block heavy resources and keep every sub-request on safe public http(s) targets."""
    if request.resource_type in BLOCKED_TYPES:
        await route.abort()
        return
    try:   # redirects and sub-requests must stay public http(s) too
        await asyncio.to_thread(check_url, request.url)
    except ValueError:
        await route.abort()
        return
    await route.continue_()


async def _render_html(url: str) -> str:
    """Load one page in headless Chromium and return its JavaScript-rendered HTML."""
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        context: BrowserContext = await browser.new_context(user_agent=USER_AGENT, java_script_enabled=True)
        await context.route("**/*", _guard_resources)
        page = await context.new_page()
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=RENDER_TIMEOUT_MS)
            await page.wait_for_timeout(2000)  # let JavaScript settle
            return await page.content()
        finally:
            await context.close()
            await browser.close()


def render_page_html(url: str) -> str:
    """Load one JavaScript-only page in headless Chromium and return its rendered HTML.

    Refuses non-http(s) addresses, private targets, job boards and pages disallowed by robots.txt, and
    identifies itself honestly (no browser user-agent spoofing)."""
    check_url(url)
    if not Robots(USER_AGENT).allowed(url):
        raise ValueError(f"{url} is disallowed by robots.txt — copy the posting text into a file and use --add-text")
    return asyncio.run(_render_html(url))


def scrape_text(title: str, company: str, raw_text: str,
                url: str | None = None, source: str = "manual", location: str | None = None) -> int:
    """Insert a raw job description directly (no browser needed)."""
    job_id = insert_job(
        title=title, company=company, raw_text=raw_text,
        url=url, source=source, location=location or None
    )
    print(f"  ✅ Inserted '{title}' @ {company} → job_id={job_id}")
    return job_id


def import_posting_text(text: str, title: str, company: str, url: str | None = None,
                        location: str | None = None) -> int:
    """Store a copied posting and try to read its job link."""
    from src.linkimport import links_in_text, valid_link
    from src.normalize import Posting, build_raw_text, title_has_url
    from src.paste import enrich_job
    body = clean_text(text)
    if len(body) < 200:
        raise ValueError(f"The posting text is too short ({len(body)} chars) — paste the complete job description.")
    if title_has_url(title):
        raise ValueError("The job title cannot contain a URL; put the link in --url.")
    if url and not valid_link(url):
        raise ValueError("The job link must be a valid http(s) URL without credentials.")
    found = links_in_text(body)
    if not url and len(found) > 1:
        print("  ⚠️ Multiple links found; pass --url to select the job posting.")
    url = url or (found[0] if len(found) == 1 else None)
    raw = build_raw_text(Posting(title=title, company=company, url=url, source="import", location=location or "",
                                 body=body))
    job_id = scrape_text(title=title, company=company, raw_text=raw, url=url, source="import", location=location)
    enrich_job(job_id, url)
    return job_id
