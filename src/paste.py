"""Paste-a-posting import: turn a job description you copied from ANY site into a tracked job.

The text is cleaned, title / company / location / contact person are extracted (LLM, with a conservative regex
fallback), and every extracted value must appear verbatim in the pasted text — a model can never invent the company.
`--title` / `--company` / `--location` always win. Explicit or unambiguous links can be stored and read separately.
"""

import re
import shutil
import subprocess
import sys
import urllib.error

from src import llm as llm_client
from src.db import add_job_link, get_job, get_job_links, insert_job, save_linked_context, set_contact
from src.linkimport import LinkUnavailable, fetch_posting, links_in_text, valid_link
from src.netsafe import UnsafeURL
from src.normalize import Posting, build_raw_text, title_has_url, without_title_urls
from src.scraper import clean_text
from src.sources.common import KnownJobs
from src.untrusted import with_rule, wrap

MIN_CHARS = 200
MAX_PROMPT_CHARS = 12000

EXTRACT_SYSTEM = """You read a pasted job posting and extract its basic facts. Return JSON only:
{"title": "<exact job title as written in the posting, or null>",
 "company": "<hiring company as written in the posting, or null>",
 "location": "<work location(s) as written, or null>",
 "contact_name": "<named recruiter/hiring manager as written, or null>"}
Copy values character-for-character from the posting. Use null when the posting does not state it; never guess a
company from the style of the text and never use a job board's name (LinkedIn, StepStone, Indeed, …) as the company."""

TITLE_HINT = re.compile(r"engineer|developer|entwickler|admin|architect|consultant|berater|sre\b|devops|mlops|platform|"
                        r"manager|specialist|expert|techniker|m/w/d|w/m/d|\(f/m/d\)|\(m/f/d\)|all genders", re.I)
COMPANY_RE = re.compile(r"\b([A-ZÄÖÜ][\w&.\-]*(?: [\w&.\-]+){0,3} (?:GmbH(?: & Co\. ?KG)?|AG|SE|KG|UG|Ltd\.?|Inc\.?|B\.V\.|S\.A\.))")
BOARD_NAMES = re.compile(r"linkedin|stepstone|indeed|glassdoor|xing|monster|kimeta", re.I)


def clipboard_text() -> str:
    """Text from the system clipboard (wl-paste, xclip, xsel or pbpaste); ValueError if none is available."""
    for cmd in (["wl-paste", "--no-newline"], ["xclip", "-o", "-selection", "clipboard"], ["xsel", "-bo"], ["pbpaste"]):
        if shutil.which(cmd[0]):
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if out.returncode == 0 and out.stdout.strip():
                return out.stdout
    raise ValueError("clipboard is empty or no clipboard tool (wl-paste, xclip, xsel, pbpaste) is installed")


def read_pasted(stream=None, prompt=print) -> str:
    """Pasted text from stdin: interactive (ends with Ctrl-D) when attached to a terminal, otherwise a pipe."""
    stream = stream or sys.stdin
    if stream.isatty():
        prompt("Paste the job description now, then press Ctrl-D on an empty line to finish:")
    return stream.read()


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().lower()


def _verbatim(value, text_norm: str) -> str | None:
    v = str(value).strip() if value not in (None, "") else ""
    return v if v and v.lower() not in ("null", "none", "unknown") and _norm(v) in text_norm else None


def heuristic_metadata(text: str) -> dict:
    lines = [line.strip() for line in without_title_urls(text).splitlines() if line.strip()]
    title = next((line for line in lines[:6] if len(line) <= 120 and TITLE_HINT.search(line)), None)
    m = COMPANY_RE.search(text)
    company = m.group(1) if m and not BOARD_NAMES.search(m.group(1)) else None
    return {"title": title, "company": company, "location": None, "contact_name": None}


def extract_metadata(text: str, chat_json=None) -> dict:
    """{title, company, location, contact_name}: LLM first, regex for what it did not find. Values are verbatim-only."""
    chat_json = chat_json or llm_client.chat_json
    norm = _norm(text)
    found: dict = {}
    try:
        data = chat_json(with_rule(EXTRACT_SYSTEM), f"{wrap(text[:MAX_PROMPT_CHARS])}\n\nReturn the JSON now.",
                         task="analysis", reasoning="none", max_tokens=400, temperature=0.0)
        found = {k: _verbatim(data.get(k), norm) for k in ("title", "company", "location", "contact_name")}
        if found.get("title") and (title_has_url(found["title"]) or
                                   _norm(found["title"]) not in _norm(without_title_urls(text))):
            found["title"] = None
        if found.get("company") and BOARD_NAMES.search(found["company"]):
            found["company"] = None
    except llm_client.ProviderError:
        raise
    except Exception:
        found = {}
    fallback = heuristic_metadata(text)
    return {k: found.get(k) or fallback.get(k) for k in ("title", "company", "location", "contact_name")}


def recover_posting_title(raw_text: str) -> str | None:
    """Recover a URL-titled legacy job only when the original posting repeats one unambiguous title."""
    original = raw_text.split("## Original saved posting\n", 1)[-1]
    lines = original.splitlines()
    if lines and lines[0].startswith("Title:"):
        source = next((i for i, line in enumerate(lines[:12]) if line.startswith("Source URL:")), None)
        if source is not None:
            lines = lines[source + 1:]
    candidates = [line.strip() for line in lines[:30] if line.strip() and len(line.strip()) <= 120
                  and not title_has_url(line) and TITLE_HINT.search(line)]
    repeated = list(dict.fromkeys(line for line in candidates if candidates.count(line) >= 2))
    return repeated[0] if len(repeated) == 1 else None


def _import_from_link(link: str, title: str | None, company: str | None, location: str | None) -> dict:
    """The paste is (just) a job link: read title, company, location and the full description from the page —
    exactly like `--discover`. The link is stored as already fetched, so enrichment will not read it twice."""
    from src.linkimport import import_job_link
    r = import_job_link(link, title=title, company=company, location=location)
    return {"id": r["id"], "new": r["new"], "title": r["title"], "company": r["company"], "location": r["location"],
            "contact_name": None, "guessed": {}, "url": r["url"], "ambiguous_links": False, "from_link": True}


def import_pasted(text: str, title: str | None = None, company: str | None = None, url: str | None = None,
                  location: str | None = None, ask=None, chat_json=None) -> dict:
    """Store a pasted posting. A paste that is (just) a job link is read from the page instead. `ask(question) -> str`
    fills a missing title/company interactively (terminal only).
    Returns {id, new, title, company, location, contact_name, guessed, url, ambiguous_links, from_link}."""
    body = clean_text(text or "")
    if title and title_has_url(title):
        raise ValueError("The job title cannot contain a URL; put the link in the job link field.")
    if url and not valid_link(url):
        raise ValueError("The job link must be a valid http(s) URL without credentials.")
    found_links = links_in_text(body)
    link = url or (found_links[0] if len(found_links) == 1 else None)
    if len(body) < MIN_CHARS:
        if not link:
            raise ValueError(f"The pasted text is too short ({len(body)} chars) — paste the complete job description "
                             "or a job link.")
        return _import_from_link(link, title, company, location)
    url = link
    meta = extract_metadata(body, chat_json)
    guessed = {k: v for k, v in meta.items() if v}
    title = (title or meta["title"] or "").strip()
    company = (company or meta["company"] or "").strip()
    location = (location or meta["location"] or "").strip()
    if ask:
        title = title or ask("Job title? ").strip()
        company = company or ask("Company? ").strip()
    title, company = title or "Unknown Role", company or "Unknown Company"

    known = KnownJobs()
    dup = known.find(url, company if company != "Unknown Company" else "", title, location)
    if dup is not None:
        if url:
            add_job_link(dup, url)
        return {"id": dup, "new": False, "title": title, "company": company, "location": location,
                "contact_name": meta["contact_name"], "guessed": guessed, "url": url,
                "ambiguous_links": not url and len(found_links) > 1, "from_link": False}
    raw = build_raw_text(Posting(title=title, company=company, url=url, source="paste", location=location, body=body))
    job_id = insert_job(title=title, company=company, raw_text=raw, url=url, location=location or None, source="paste")
    if meta["contact_name"]:
        set_contact(job_id, meta["contact_name"], None)
    return {"id": job_id, "new": True, "title": title, "company": company, "location": location,
            "contact_name": meta["contact_name"], "guessed": guessed, "url": url,
            "ambiguous_links": not url and len(found_links) > 1, "from_link": False}


def enrich_job(job_id: int, url: str | None = None, log=print) -> bool:
    """Save a link and add readable linked posting text once; keep the stored text on a refusal."""
    job = get_job(job_id)
    if not job:
        raise ValueError("unknown job")
    if url:
        if not valid_link(url):
            raise ValueError("The job link must be a valid http(s) URL without credentials.")
        add_job_link(job_id, url)
    else:
        links = get_job_links(job_id)
        if not links:
            found = links_in_text(job["raw_text"])
            if len(found) > 1:
                log("Multiple links found in the posting; enter the job link explicitly to use it.")
            if len(found) == 1:
                add_job_link(job_id, found[0])
    changed = False
    for link in get_job_links(job_id):
        if link["fetched"]:
            continue
        url = link["url"]
        if not valid_link(url):
            log("Stored job link is invalid; it was not fetched.")
            continue
        try:
            posting = fetch_posting(url)
        except (LinkUnavailable, UnsafeURL, urllib.error.URLError, OSError, TimeoutError) as e:
            log(f"Could not read the linked posting: {e}. Using the saved text; the link remains available.")
            continue
        if save_linked_context(job_id, url, posting.body):
            changed = True
            log("Added readable linked posting to the saved job context.")
    return changed


def process_job(job_id: int, log=print, hints: dict | None = None, make_resume: bool = True, make_letter: bool = True,
                ignore_dealbreaker: bool = False, reevaluate: bool = True,
                force_stale_reeval: bool = True) -> dict:
    """Evaluate one job and, unless it triggers a dealbreaker, generate its resume + cover letter (no pre-filter or
    score threshold: the user handed this job over explicitly).

    `hints` = {"cv", "letter"} are saved on the job and used for the generation; `reevaluate=False` reuses an existing
    score (regenerating with new hints does not need a second evaluation); `ignore_dealbreaker` generates anyway."""
    from src.db import save_hints
    from src.evaluator import evaluate_pending
    from src.tailor import tailor_job, tailoring_threshold
    job = get_job(job_id)
    if hints is not None:
        save_hints(job_id, hints.get("cv"), hints.get("letter"))
    should_eval = reevaluate or job["fit_score"] is None or (force_stale_reeval and bool(job["evaluation_stale"]))
    if should_eval:
        results, failures = evaluate_pending([job], prefilter=False, log=log)
        if failures:
            return {"id": job_id, "error": failures[0]["error"]}
        ev = results[0]["evaluation"]
        score, grade, dealbreaker, reason = ev.fit_score, ev.grade, ev.dealbreaker_detected, ev.dealbreaker_reason
    else:
        score, grade, dealbreaker = job["fit_score"], job["grade"], bool(job["dealbreaker_triggered"])
        reason = "dealbreaker recorded in an earlier evaluation" if dealbreaker else None
    out = {"id": job_id, "score": score, "grade": grade, "dealbreaker": dealbreaker, "dealbreaker_reason": reason,
           "tailored": None, "below_threshold": score < tailoring_threshold()}
    if (dealbreaker and not ignore_dealbreaker) or not (make_resume or make_letter):
        return out
    job = get_job(job_id)
    out["tailored"] = tailor_job(job_id, job["company"], job["title"], job["raw_text"], log=log, job=job,
                                 make_resume=make_resume, make_letter=make_letter)
    return out
