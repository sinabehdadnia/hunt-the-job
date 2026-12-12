"""Remote-job boards with public JSON APIs: Remotive and Remote OK.

Both ask for attribution: every stored posting keeps its source URL (link back to the board).
Remotive currently ignores its category/search parameters and serves only its ~16 newest postings;
we make a single polite request per run and filter client-side.
"""

import re

from src.normalize import Posting, fix_mojibake, format_salary, html_to_text, parse_date, remote_region_ok
from src.sources.common import KnownJobs, SourceStats, get_json, ingest

REMOTIVE_URL = "https://remotive.com/api/remote-jobs"
REMOTEOK_URL = "https://remoteok.com/api"


def normalize_remotive(item: dict) -> Posting:
    loc = (item.get("candidate_required_location") or "").strip()
    body = html_to_text(item.get("description", ""))
    return Posting(
        title=(item.get("title") or "").strip(), company=(item.get("company_name") or "Unknown").strip(),
        url=item.get("url"), source="remotive", location=f"Remote — {loc}" if loc else "Remote",
        body=body, published=parse_date(item.get("publication_date")), remote=True,
        work_style=f"Remote (eligible: {loc or 'not stated'})",
        contract=(item.get("job_type") or "n/a").replace("_", " "),
        salary=item.get("salary") or "not stated", tags=" ".join(item.get("tags") or []),
    )


def normalize_remoteok(item: dict) -> Posting:
    loc = fix_mojibake((item.get("location") or "").strip())
    return Posting(
        title=fix_mojibake((item.get("position") or "").strip()),
        company=fix_mojibake((item.get("company") or "Unknown").strip()),
        url=item.get("url") or item.get("apply_url"), source="remoteok",
        location=f"Remote — {loc}" if loc else "Remote", body=html_to_text(item.get("description", "")),
        published=parse_date(item.get("epoch") or item.get("date")), remote=True,
        work_style=f"Remote (eligible: {loc or 'not stated'})",
        salary=format_salary(item.get("salary_min"), item.get("salary_max"), "USD", "year"),
        tags=" ".join(item.get("tags") or []),
    )


def _eligible(p: Posting, cfg: dict | None = None) -> bool:
    regions = list((cfg or {}).get("remote_eligible_regions") or [])
    regions += list((cfg or {}).get("region_terms") or [])
    regions += list((cfg or {}).get("locations") or [])
    return remote_region_ok(re.sub(r"^Remote\s*—\s*", "", p.location), eligible_regions=regions or None)


def _run(name: str, fetch, normalize, cfg, limit, log, known) -> SourceStats:
    stats, known = SourceStats(name), known or KnownJobs()
    try:
        items = fetch()
    except Exception as e:
        stats.fail(str(e))
        log(f"  ⚠️  {name}: {e}")
        return stats
    log(f"  🔎 {name} → {len(items)} postings")
    postings = []
    for item in items:
        p = normalize(item)
        if _eligible(p, cfg):
            postings.append(p)
        else:
            stats.found += 1
            stats.reject("remote region ineligible")
    return ingest(postings, cfg, limit, log, known, stats)


def discover_remotive(cfg: dict, limit: int | None = None, log=print,
                      known: KnownJobs | None = None) -> SourceStats:
    fetch = lambda: get_json(REMOTIVE_URL, delay=cfg.get("request_delay_s", 0.3)).get("jobs", [])  # noqa: E731
    return _run("remotive", fetch, normalize_remotive, cfg, limit, log, known)


def discover_remoteok(cfg: dict, limit: int | None = None, log=print,
                      known: KnownJobs | None = None) -> SourceStats:
    def fetch():
        data = get_json(REMOTEOK_URL, delay=cfg.get("request_delay_s", 0.3))
        return [d for d in data if isinstance(d, dict) and d.get("position")]  # first element is a legal notice
    return _run("remoteok", fetch, normalize_remoteok, cfg, limit, log, known)
