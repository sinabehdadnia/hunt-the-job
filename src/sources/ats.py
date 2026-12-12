"""Public ATS job feeds for a configurable list of companies (discovery.ats_boards).

Supported providers: greenhouse, lever, ashby, personio, recruitee, smartrecruiters. Each entry is
{provider, slug, name}; a board that 404s or fails is reported and skipped.
"""

import urllib.parse
import xml.etree.ElementTree as ET

from src.normalize import Posting, format_salary, html_to_text, parse_date
from src.sources.common import KnownJobs, SourceStats, get_json, http_get, ingest

SR_API = "https://api.smartrecruiters.com/v1/companies/{slug}/postings"


def _remote(*texts: str) -> bool | None:
    return True if any("remote" in (t or "").lower() or "homeoffice" in (t or "").lower() for t in texts) else None


# ───────────────────────────── Greenhouse ──────────────────────────────────

def normalize_greenhouse(item: dict, entry: dict) -> Posting:
    loc = (item.get("location") or {}).get("name", "")
    offices = [o.get("location") or o.get("name") for o in item.get("offices") or []]
    depts = " ".join(d.get("name", "") for d in item.get("departments") or [])
    return Posting(
        title=(item.get("title") or "").strip(), company=item.get("company_name") or entry["name"],
        url=item.get("absolute_url"), source="greenhouse",
        location="; ".join(dict.fromkeys(filter(None, [loc, *offices]))),
        body=html_to_text(item.get("content", "")),
        published=parse_date(item.get("first_published") or item.get("updated_at")),
        remote=_remote(loc), work_style="Remote" if _remote(loc) else "Not stated", tags=depts,
    )


def fetch_greenhouse(entry: dict, cfg: dict) -> list[Posting]:
    data = get_json(f"https://boards-api.greenhouse.io/v1/boards/{entry['slug']}/jobs?content=true",
                    delay=cfg.get("request_delay_s", 0.3))
    return [normalize_greenhouse(j, entry) for j in data.get("jobs", [])]


# ───────────────────────────── Lever ───────────────────────────────────────

def normalize_lever(item: dict, entry: dict) -> Posting:
    cats = item.get("categories") or {}
    locs = cats.get("allLocations") or [cats.get("location")]
    loc = "; ".join(dict.fromkeys(filter(None, locs)))
    parts = [item.get("descriptionBody") or item.get("description") or ""]
    for lst in item.get("lists") or []:
        parts.append(f"<h3>{lst.get('text', '')}</h3><ul>{lst.get('content', '')}</ul>")
    parts.append(item.get("additional") or "")
    wp = (item.get("workplaceType") or "").lower()
    return Posting(
        title=(item.get("text") or "").strip(), company=entry["name"], url=item.get("hostedUrl"),
        source="lever", location=loc, body=html_to_text("".join(parts)),
        published=parse_date(item.get("createdAt")),
        remote=True if wp == "remote" else (False if wp == "on-site" else _remote(loc)),
        work_style={"remote": "Remote", "hybrid": "Hybrid", "on-site": "On-site"}.get(wp, "Not stated"),
        contract=cats.get("commitment") or "n/a", tags=f"{cats.get('team', '')} {cats.get('department', '')}",
    )


def fetch_lever(entry: dict, cfg: dict) -> list[Posting]:
    data = get_json(f"https://api.lever.co/v0/postings/{entry['slug']}?mode=json", delay=cfg.get("request_delay_s", 0.3))
    return [normalize_lever(j, entry) for j in data]


# ───────────────────────────── Personio ────────────────────────────────────

def parse_personio_xml(xml_bytes: bytes) -> list[dict]:
    root = ET.fromstring(xml_bytes)
    out = []
    for pos in root.iter("position"):
        rec = {c.tag: (c.text or "").strip() for c in pos if len(c) == 0}
        rec["sections"] = [
            ((jd.findtext("name") or "").strip(), jd.findtext("value") or "")
            for jd in pos.iter("jobDescription")
        ]
        sal = pos.find("salaryInformation")
        if sal is not None:
            rec["salary"] = format_salary(sal.findtext("min"), sal.findtext("max"),
                                          sal.findtext("currencyCode") or "EUR",
                                          {"yearly": "year", "monthly": "month"}.get(sal.findtext("type") or "", ""))
        out.append(rec)
    return out


def normalize_personio(rec: dict, entry: dict) -> Posting:
    office = rec.get("office", "")
    body = html_to_text("".join(f"<h3>{n}</h3>{v}" for n, v in rec.get("sections", [])))
    return Posting(
        title=rec.get("name", "").strip(), company=rec.get("subcompany") or entry["name"],
        url=f"https://{entry['slug']}.jobs.personio.de/job/{rec.get('id')}", source="personio",
        location=office, body=body, published=parse_date(rec.get("createdAt")), remote=_remote(office),
        work_style="Remote" if _remote(office) else "Not stated",
        contract=" / ".join(x for x in (rec.get("employmentType"), rec.get("schedule")) if x) or "n/a",
        salary=rec.get("salary", "not stated"), tags=f"{rec.get('department', '')} {rec.get('keywords', '')}",
    )


def fetch_personio(entry: dict, cfg: dict) -> list[Posting]:
    xml = http_get(f"https://{entry['slug']}.jobs.personio.de/xml", delay=cfg.get("request_delay_s", 0.3))
    return [normalize_personio(r, entry) for r in parse_personio_xml(xml)]


# ───────────────────────────── Recruitee ───────────────────────────────────

def normalize_recruitee(item: dict, entry: dict) -> Posting:
    locs = [", ".join(filter(None, [x.get("name"), x.get("country")])) for x in item.get("locations") or []]
    loc = "; ".join(dict.fromkeys(filter(None, locs))) or ", ".join(
        filter(None, [item.get("city"), item.get("country")]))
    remote = True if item.get("remote") else (False if item.get("on_site") else None)
    sal = item.get("salary") or {}
    return Posting(
        title=(item.get("title") or "").strip(), company=item.get("company_name") or entry["name"],
        url=item.get("careers_url"), source="recruitee", location=loc,
        body=html_to_text((item.get("description") or "") + (item.get("requirements") or "")),
        published=parse_date(item.get("published_at") or item.get("created_at")), remote=remote,
        work_style="Remote possible" if item.get("remote") else ("Hybrid" if item.get("hybrid") else "Not stated"),
        contract=(item.get("employment_type_code") or "n/a").replace("_", " "),
        salary=format_salary(sal.get("min"), sal.get("max"), sal.get("currency") or "EUR", sal.get("period") or ""),
        tags=item.get("department") or "",
    )


def fetch_recruitee(entry: dict, cfg: dict) -> list[Posting]:
    data = get_json(f"https://{entry['slug']}.recruitee.com/api/offers", delay=cfg.get("request_delay_s", 0.3))
    return [normalize_recruitee(o, entry) for o in data.get("offers", [])]


# ───────────────────────────── SmartRecruiters ─────────────────────────────

def normalize_smartrecruiters(item: dict, entry: dict, delay: float = 0.3) -> Posting:
    loc = item.get("location") or {}
    remote = True if loc.get("remote") else None

    def fill(p: Posting) -> None:
        d = get_json(item["ref"], delay=delay)
        sections = (d.get("jobAd") or {}).get("sections") or {}
        p.body = html_to_text("".join(
            f"<h3>{s.get('title', '')}</h3>{s.get('text', '')}" for s in sections.values() if s.get("text")))
        p.url = d.get("postingUrl") or p.url

    return Posting(
        title=(item.get("name") or "").strip(), company=(item.get("company") or {}).get("name") or entry["name"],
        url=f"https://jobs.smartrecruiters.com/{entry['slug']}/{item.get('id')}", source="smartrecruiters",
        location=loc.get("fullLocation") or ", ".join(filter(None, [loc.get("city"), loc.get("country", "").upper()])),
        published=parse_date(item.get("releasedDate")), remote=remote,
        work_style="Remote" if remote else ("Hybrid" if loc.get("hybrid") else "Not stated"),
        contract=(item.get("typeOfEmployment") or {}).get("label", "n/a"),
        tags=(item.get("department") or {}).get("label", ""), pregate_location=True, fetch_detail=fill,
    )


def fetch_smartrecruiters(entry: dict, cfg: dict) -> list[Posting]:
    delay = cfg.get("request_delay_s", 0.3)
    found: dict[str, Posting] = {}
    country = (entry.get("country") or cfg.get("country") or "").strip().lower()
    for q in cfg.get("queries", []) or [""]:
        qparams: dict = {"q": q, "limit": 100}
        if country:
            qparams["country"] = country
        params = urllib.parse.urlencode(qparams)
        data = get_json(f"{SR_API.format(slug=entry['slug'])}?{params}", delay=delay)
        for item in data.get("content", []):
            if item["id"] not in found:
                found[item["id"]] = normalize_smartrecruiters(item, entry, delay)
    return list(found.values())


# ───────────────────────────── Ashby ───────────────────────────────────────

def normalize_ashby(item: dict, entry: dict) -> Posting:
    loc = (item.get("location") or "").strip()
    is_remote = item.get("isRemote")
    remote = True if is_remote is True else (_remote(loc) if is_remote is None else False)
    wt = (item.get("workplaceType") or "").strip()
    return Posting(
        title=(item.get("title") or "").strip(),
        company=entry["name"],
        url=item.get("jobUrl") or item.get("applyUrl"),
        source="ashby",
        location=loc or ("Remote" if remote else ""),
        body=html_to_text(item.get("descriptionHtml") or item.get("descriptionPlain") or ""),
        published=parse_date(item.get("publishedAt")),
        remote=remote,
        work_style=wt or ("Remote" if remote else "Not stated"),
        contract=(item.get("employmentType") or "n/a"),
        tags=f"{item.get('department') or ''} {item.get('team') or ''}".strip(),
    )


def fetch_ashby(entry: dict, cfg: dict) -> list[Posting]:
    data = get_json(
        f"https://api.ashbyhq.com/posting-api/job-board/{entry['slug']}?includeCompensation=true",
        delay=cfg.get("request_delay_s", 0.3),
    )
    return [normalize_ashby(j, entry) for j in (data.get("jobs") or [])]


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "ashby": fetch_ashby,
    "personio": fetch_personio,
    "recruitee": fetch_recruitee,
    "smartrecruiters": fetch_smartrecruiters,
}


def discover_ats_boards(cfg: dict, limit: int | None = None, log=print,
                        known: KnownJobs | None = None) -> SourceStats:
    stats, known = SourceStats("ats_boards"), known or KnownJobs()
    boards = cfg.get("ats_boards") or []
    if not boards:
        log("  ℹ️  No ats_boards configured in preferences.yaml (discovery.ats_boards).")
        return stats
    for entry in boards:
        entry = {"name": entry.get("slug", "?"), **entry}
        fetch = FETCHERS.get(entry.get("provider", ""))
        if not fetch or not entry.get("slug"):
            stats.fail(f"invalid ats_boards entry: {entry}")
            log(f"  ⚠️  Skipping invalid ats_boards entry {entry}")
            continue
        if limit is not None and stats.new >= limit:
            break
        try:
            postings = fetch(entry, cfg)
        except Exception as e:
            stats.fail(f"{entry['provider']}/{entry['slug']}: {e}")
            log(f"  ⚠️  {entry['name']} ({entry['provider']}): {e}")
            continue
        log(f"  🏢 {entry['name']} ({entry['provider']}): {len(postings)} postings")
        ingest(postings, cfg, limit, log, known, stats)
    return stats
