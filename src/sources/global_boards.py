"""International & global public job-board sources:
  - Himalayas       (public JSON API, worldwide remote & international roles, no key)
  - Jobicy          (public JSON API, worldwide remote roles across all fields, no key)
  - WeWorkRemotely  (public RSS feed, worldwide remote roles across all fields, no key)
  - The Muse        (public JSON API, global/US/UK/EU roles across all fields, no key)
  - Adzuna          (multi-country API covering 16+ countries: US, GB, CA, AU, DE, FR, NL, SG, IN, BR, etc.;
                     uses optional free app_id/app_key from discovery.source_options.adzuna or ADZUNA_APP_ID/ADZUNA_APP_KEY)
  - Jooble          (60+ countries worldwide; uses optional free api_key from discovery.source_options.jooble or JOOBLE_API_KEY)
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from src.normalize import Posting, fix_mojibake, format_salary, html_to_text, parse_date, remote_region_ok
from src.sources.common import USER_AGENT, KnownJobs, SourceStats, get_json, http_get, ingest

HIMALAYAS_URL = "https://himalayas.app/jobs/api"
JOBICY_URL = "https://jobicy.com/api/v2/remote-jobs"
WWR_RSS_URL = "https://weworkremotely.com/remote-jobs.rss"
THEMUSE_URL = "https://www.themuse.com/api/public/jobs"
ADZUNA_URL = "https://api.adzuna.com/v1/api/jobs/{country}/search/1"
JOOBLE_URL = "https://jooble.org/api/{api_key}"

ADZUNA_COUNTRIES = ("us", "gb", "ca", "au", "de", "fr", "nl", "sg", "in", "br", "at", "ch", "es", "it", "pl", "nz")


def _eligible_regions(cfg: dict) -> list[str] | None:
    regions = list(cfg.get("remote_eligible_regions") or [])
    regions += list(cfg.get("region_terms") or [])
    regions += list(cfg.get("locations") or [])
    return regions or None


# ───────────────────────────── Himalayas ───────────────────────────────────

def normalize_himalayas(item: dict) -> Posting:
    locs = item.get("locationRestrictions") or []
    loc_str = ", ".join(str(x) for x in locs if x) if isinstance(locs, list) else str(locs or "")
    cats = item.get("categories") or []
    tags = " ".join(str(c) for c in cats if c) if isinstance(cats, list) else ""
    sal = format_salary(item.get("minSalary"), item.get("maxSalary"), item.get("currency") or "USD", "year")
    return Posting(
        title=fix_mojibake((item.get("title") or "").strip()),
        company=fix_mojibake((item.get("companyName") or "Unknown").strip()),
        url=item.get("applicationLink") or item.get("guid"),
        source="himalayas",
        location=f"Remote — {loc_str}" if loc_str else "Remote — Worldwide",
        body=html_to_text(item.get("description") or item.get("excerpt") or ""),
        published=parse_date(item.get("pubDate")),
        remote=True,
        work_style=f"Remote (eligible: {loc_str or 'Worldwide'})",
        contract=(item.get("employmentType") or "n/a"),
        salary=sal,
        tags=tags,
    )


def discover_himalayas(cfg: dict, limit: int | None = None, log=print,
                       known: KnownJobs | None = None) -> SourceStats:
    stats, known = SourceStats("himalayas"), known or KnownJobs()
    opts = (cfg.get("source_options") or {}).get("himalayas") or {}
    fetch_limit = min(int(opts.get("fetch_limit", 50)), 100)
    try:
        data = get_json(f"{HIMALAYAS_URL}?limit={fetch_limit}", delay=cfg.get("request_delay_s", 0.3))
        items = data.get("jobs", []) if isinstance(data, dict) else []
    except Exception as e:
        stats.fail(str(e))
        log(f"  ⚠️  himalayas: {e}")
        return stats
    log(f"  🔎 himalayas → {len(items)} postings")
    regions = _eligible_regions(cfg)
    postings = []
    for item in items:
        p = normalize_himalayas(item)
        locs = item.get("locationRestrictions") or []
        req_loc = ", ".join(str(x) for x in locs if x) if isinstance(locs, list) else ""
        if not req_loc or remote_region_ok(req_loc, regions):
            postings.append(p)
        else:
            stats.found += 1
            stats.reject("remote region ineligible")
    return ingest(postings, cfg, limit, log, known, stats)


# ───────────────────────────── Jobicy ──────────────────────────────────────

def normalize_jobicy(item: dict) -> Posting:
    geo = (item.get("jobGeo") or "").strip()
    sal = format_salary(item.get("annualSalaryMin"), item.get("annualSalaryMax"), item.get("salaryCurrency") or "USD", "year")
    ind = item.get("jobIndustry") or []
    tags = " ".join(str(x) for x in ind) if isinstance(ind, list) else str(ind)
    job_type = item.get("jobType") or []
    contract = ", ".join(str(x) for x in job_type) if isinstance(job_type, list) else str(job_type or "n/a")
    return Posting(
        title=fix_mojibake((item.get("jobTitle") or "").strip()),
        company=fix_mojibake((item.get("companyName") or "Unknown").strip()),
        url=item.get("url"),
        source="jobicy",
        location=f"Remote — {geo}" if geo else "Remote — Anywhere",
        body=html_to_text(item.get("jobDescription") or item.get("jobExcerpt") or ""),
        published=parse_date(item.get("pubDate")),
        remote=True,
        work_style=f"Remote (eligible: {geo or 'Anywhere'})",
        contract=contract or "n/a",
        salary=sal,
        tags=tags,
    )


def discover_jobicy(cfg: dict, limit: int | None = None, log=print,
                    known: KnownJobs | None = None) -> SourceStats:
    stats, known = SourceStats("jobicy"), known or KnownJobs()
    opts = (cfg.get("source_options") or {}).get("jobicy") or {}
    count = min(int(opts.get("count", 50)), 50)
    params = {"count": count}
    if opts.get("geo"):
        params["geo"] = str(opts["geo"])
    if opts.get("tag"):
        params["tag"] = str(opts["tag"])
    try:
        url = f"{JOBICY_URL}?{urllib.parse.urlencode(params)}"
        data = get_json(url, delay=cfg.get("request_delay_s", 0.3))
        items = data.get("jobs", []) if isinstance(data, dict) else []
    except Exception as e:
        stats.fail(str(e))
        log(f"  ⚠️  jobicy: {e}")
        return stats
    log(f"  🔎 jobicy → {len(items)} postings")
    regions = _eligible_regions(cfg)
    postings = []
    for item in items:
        p = normalize_jobicy(item)
        geo = (item.get("jobGeo") or "").strip()
        if not geo or geo.lower() == "anywhere" or remote_region_ok(geo, regions):
            postings.append(p)
        else:
            stats.found += 1
            stats.reject("remote region ineligible")
    return ingest(postings, cfg, limit, log, known, stats)


# ───────────────────────────── We Work Remotely (RSS) ──────────────────────

def parse_wwr_rss(xml_bytes: bytes) -> list[Posting]:
    root = ET.fromstring(xml_bytes)
    postings: list[Posting] = []
    for item in root.findall(".//item"):
        raw_title = (item.findtext("title") or "").strip()
        if ":" in raw_title:
            company, title = [s.strip() for s in raw_title.split(":", 1)]
        else:
            company, title = "Unknown", raw_title
        region = (item.findtext("region") or "").strip()
        cat = (item.findtext("category") or "").strip()
        desc = html_to_text(item.findtext("description") or "")
        postings.append(Posting(
            title=fix_mojibake(title),
            company=fix_mojibake(company),
            url=(item.findtext("link") or item.findtext("guid") or "").strip() or None,
            source="weworkremotely",
            location=f"Remote — {region}" if region else "Remote — Worldwide",
            body=desc,
            published=parse_date(item.findtext("pubDate")),
            remote=True,
            work_style=f"Remote (eligible: {region or 'Worldwide'})",
            tags=cat,
        ))
    return postings


def discover_weworkremotely(cfg: dict, limit: int | None = None, log=print,
                            known: KnownJobs | None = None) -> SourceStats:
    stats, known = SourceStats("weworkremotely"), known or KnownJobs()
    try:
        raw_xml = http_get(WWR_RSS_URL, delay=cfg.get("request_delay_s", 0.3))
        items = parse_wwr_rss(raw_xml)
    except Exception as e:
        stats.fail(str(e))
        log(f"  ⚠️  weworkremotely: {e}")
        return stats
    log(f"  🔎 weworkremotely → {len(items)} postings")
    regions = _eligible_regions(cfg)
    postings = []
    for p in items:
        reg = p.location.removeprefix("Remote — ").strip()
        if not reg or remote_region_ok(reg, regions):
            postings.append(p)
        else:
            stats.found += 1
            stats.reject("remote region ineligible")
    return ingest(postings, cfg, limit, log, known, stats)


# ───────────────────────────── Adzuna (16+ Countries) ──────────────────────

def normalize_adzuna(item: dict, country: str) -> Posting:
    loc_obj = item.get("location") or {}
    loc = loc_obj.get("display_name") or country.upper()
    comp = (item.get("company") or {}).get("display_name") or "Unknown"
    cat = (item.get("category") or {}).get("label") or ""
    sal = format_salary(item.get("salary_min"), item.get("salary_max"), "", "year")
    return Posting(
        title=fix_mojibake((item.get("title") or "").strip()),
        company=fix_mojibake(comp.strip()),
        url=item.get("redirect_url"),
        source="adzuna",
        location=loc,
        body=html_to_text(item.get("description") or ""),
        published=parse_date(item.get("created")),
        remote=True if "remote" in loc.lower() else None,
        contract=(item.get("contract_time") or "n/a").replace("_", " "),
        salary=sal,
        tags=cat,
    )


def discover_adzuna(cfg: dict, limit: int | None = None, log=print,
                    known: KnownJobs | None = None) -> SourceStats:
    """Multi-country job board (US, UK, CA, AU, DE, FR, NL, SG, IN, BR, etc.).

    Requires optional free API credentials (`discovery.source_options.adzuna.app_id` / `app_key`
    or environment variables `ADZUNA_APP_ID` / `ADZUNA_APP_KEY`).
    """
    stats, known = SourceStats("adzuna"), known or KnownJobs()
    opts = (cfg.get("source_options") or {}).get("adzuna") or {}
    app_id = str(opts.get("app_id") or os.environ.get("ADZUNA_APP_ID") or "").strip()
    app_key = str(opts.get("app_key") or os.environ.get("ADZUNA_APP_KEY") or "").strip()
    if not app_id or not app_key:
        log("  ℹ️  adzuna skipped (set ADZUNA_APP_ID and ADZUNA_APP_KEY or discovery.source_options.adzuna for 16+ country search).")
        return stats
    countries = opts.get("countries") or [opts.get("country") or "us"]
    if isinstance(countries, str):
        countries = [countries]
    queries = list(cfg.get("queries") or [""])
    postings: list[Posting] = []
    for raw_c in countries:
        country = str(raw_c).strip().lower()
        if country not in ADZUNA_COUNTRIES:
            log(f"  ⚠️  adzuna: unsupported country '{country}'")
            continue
        for q in queries[:5]:
            params = {
                "app_id": app_id,
                "app_key": app_key,
                "results_per_page": min(int(cfg.get("per_query_limit", 25)), 50),
                "max_days_old": int(cfg.get("max_age_days", 30)),
            }
            if q:
                params["what"] = q
            try:
                url = f"{ADZUNA_URL.format(country=country)}?{urllib.parse.urlencode(params)}"
                data = get_json(url, delay=cfg.get("request_delay_s", 0.3))
                items = data.get("results", []) if isinstance(data, dict) else []
                postings.extend(normalize_adzuna(it, country) for it in items)
            except Exception as e:
                stats.fail(f"{country}/{q}: {e}")
                log(f"  ⚠️  adzuna ({country}, {q!r}): {e}")
    log(f"  🔎 adzuna → {len(postings)} postings")
    return ingest(postings, cfg, limit, log, known, stats)


# ───────────────────────────── The Muse (Global, No Key) ───────────────────

def normalize_themuse(item: dict) -> Posting:
    locs = [str(x.get("name") or "").strip() for x in (item.get("locations") or []) if isinstance(x, dict)]
    loc = "; ".join(filter(None, locs)) or "Unknown"
    cats = [str(x.get("name") or "").strip() for x in (item.get("categories") or []) if isinstance(x, dict)]
    levels = [str(x.get("name") or "").strip() for x in (item.get("levels") or []) if isinstance(x, dict)]
    refs = item.get("refs") or {}
    comp = (item.get("company") or {}).get("name") or "Unknown"
    is_remote = any("flexible / remote" in x.lower() or "remote" in x.lower() for x in locs)
    return Posting(
        title=fix_mojibake((item.get("name") or "").strip()),
        company=fix_mojibake(comp.strip()),
        url=refs.get("landing_page"),
        source="themuse",
        location=loc,
        body=html_to_text(item.get("contents") or ""),
        published=parse_date(item.get("publication_date")),
        remote=True if is_remote else None,
        work_style="Remote / Flexible" if is_remote else "Not stated",
        tags=" ".join([*cats, *levels]),
    )


def discover_themuse(cfg: dict, limit: int | None = None, log=print,
                     known: KnownJobs | None = None) -> SourceStats:
    stats, known = SourceStats("themuse"), known or KnownJobs()
    opts = (cfg.get("source_options") or {}).get("themuse") or {}
    max_pages = min(int(opts.get("max_pages", 2)), 5)
    postings: list[Posting] = []
    for page in range(1, max_pages + 1):
        params: dict = {"page": page}
        if opts.get("category"):
            params["category"] = str(opts["category"])
        if opts.get("location"):
            params["location"] = str(opts["location"])
        try:
            url = f"{THEMUSE_URL}?{urllib.parse.urlencode(params)}"
            data = get_json(url, delay=cfg.get("request_delay_s", 0.3))
            items = data.get("results", []) if isinstance(data, dict) else []
            postings.extend(normalize_themuse(it) for it in items)
            if not items:
                break
        except Exception as e:
            stats.fail(f"page {page}: {e}")
            log(f"  ⚠️  themuse (page {page}): {e}")
            break
    log(f"  🔎 themuse → {len(postings)} postings")
    return ingest(postings, cfg, limit, log, known, stats)


# ───────────────────────────── Jooble (60+ Countries) ──────────────────────

def normalize_jooble(item: dict) -> Posting:
    loc = (item.get("location") or "").strip() or "Unknown"
    return Posting(
        title=fix_mojibake((item.get("title") or "").strip()),
        company=fix_mojibake((item.get("company") or "Unknown").strip()),
        url=item.get("link"),
        source="jooble",
        location=loc,
        body=html_to_text(item.get("snippet") or ""),
        published=parse_date(item.get("updated")),
        remote=True if "remote" in loc.lower() else None,
        contract=(item.get("type") or "n/a"),
        salary=(item.get("salary") or "not stated").strip() or "not stated",
    )


def _jooble_post(api_key: str, payload: dict, timeout: int = 20) -> dict:
    url = JOOBLE_URL.format(api_key=urllib.parse.quote(api_key, safe=""))
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def discover_jooble(cfg: dict, limit: int | None = None, log=print,
                    known: KnownJobs | None = None) -> SourceStats:
    """Global multi-country aggregator (60+ countries) via free Jooble API key."""
    stats, known = SourceStats("jooble"), known or KnownJobs()
    opts = (cfg.get("source_options") or {}).get("jooble") or {}
    api_key = str(opts.get("api_key") or os.environ.get("JOOBLE_API_KEY") or "").strip()
    if not api_key:
        log("  ℹ️  jooble skipped (set JOOBLE_API_KEY or discovery.source_options.jooble.api_key for 60+ country search).")
        return stats
    queries = list(cfg.get("queries") or [""])
    locations = list(cfg.get("locations") or [""])
    postings: list[Posting] = []
    for q in queries[:4]:
        for loc in locations[:3]:
            try:
                data = _jooble_post(api_key, {"keywords": q, "location": loc, "page": 1})
                items = data.get("jobs", []) if isinstance(data, dict) else []
                postings.extend(normalize_jooble(it) for it in items)
            except Exception as e:
                stats.fail(f"{q}/{loc}: {e}")
                log(f"  ⚠️  jooble ({q!r} @ {loc!r}): {e}")
    log(f"  🔎 jooble → {len(postings)} postings")
    return ingest(postings, cfg, limit, log, known, stats)
