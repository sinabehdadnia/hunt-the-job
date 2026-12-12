"""Automated global job discovery orchestrator.

Sources (each in `src/sources/`, signature `(cfg, limit, log, known) -> SourceStats`):
  - Global & Remote (no key): himalayas, jobicy, weworkremotely, themuse, remotive, remoteok
  - Company ATS & Career Pages: ats_boards (Greenhouse, Lever, Ashby, Personio, Recruitee,
    SmartRecruiters), career_pages
  - Multi-Country Aggregators (optional free API key): jooble (60+ countries), adzuna (16+ countries)

Major boards like LinkedIn, Indeed, and Glassdoor block automated scraping in their terms of service,
so they are never crawled. Use the 1-Click Browser Clipper bookmarklet or `--discover <URL>` / `--add-text`.
"""

from __future__ import annotations

import math
from pathlib import Path

import yaml

from src.sources.ats import discover_ats_boards
from src.sources.career_pages import discover_career_pages
from src.sources.common import KnownJobs, SourceStats
from src.sources.global_boards import (
    discover_adzuna,
    discover_himalayas,
    discover_jobicy,
    discover_jooble,
    discover_themuse,
    discover_weworkremotely,
)
from src.sources.remote_boards import discover_remoteok, discover_remotive

PREFS_PATH = Path(__file__).parent.parent / "data" / "preferences.yaml"

REGISTRY = {
    "himalayas": discover_himalayas,
    "jobicy": discover_jobicy,
    "weworkremotely": discover_weworkremotely,
    "themuse": discover_themuse,
    "remotive": discover_remotive,
    "remoteok": discover_remoteok,
    "ats_boards": discover_ats_boards,
    "career_pages": discover_career_pages,
    "jooble": discover_jooble,
    "adzuna": discover_adzuna,
}
SOURCES = tuple(REGISTRY)

SOURCE_META = [
    {"id": "himalayas", "name": "Himalayas", "region": "Global & Remote", "desc": "Worldwide remote & international roles (all fields, no key)"},
    {"id": "jobicy", "name": "Jobicy", "region": "Global & Remote", "desc": "Global remote roles across tech, design, product & marketing"},
    {"id": "weworkremotely", "name": "We Work Remotely", "region": "Global & Remote", "desc": "Global remote job listings (RSS feed, no key)"},
    {"id": "themuse", "name": "The Muse", "region": "Global & Remote", "desc": "Global roles across engineering, design, product & business"},
    {"id": "remotive", "name": "Remotive", "region": "Global & Remote", "desc": "Curated worldwide remote listings"},
    {"id": "remoteok", "name": "Remote OK", "region": "Global & Remote", "desc": "Global remote tech & creative roles"},
    {"id": "ats_boards", "name": "Company ATS Boards", "region": "Companies & Career Pages", "desc": "Greenhouse, Lever, Ashby, Personio, Recruitee, SmartRecruiters"},
    {"id": "career_pages", "name": "Custom Career Pages", "region": "Companies & Career Pages", "desc": "Direct company career URLs you configure"},
    {"id": "jooble", "name": "Jooble (60+ Countries)", "region": "Multi-Country Aggregators", "desc": "Aggregates major boards worldwide (free API key in Settings)"},
    {"id": "adzuna", "name": "Adzuna (16+ Countries)", "region": "Multi-Country Aggregators", "desc": "US, UK, CA, AU, EU & more (free API key in Settings)"},
]


def run_discovery(
    sources: list[str] | None = None,
    query: str | None = None,
    location: str | None = None,
    limit: int | None = None,
    log=print,
) -> dict:
    """Run discovery across global sources; `--query`/`--location` override configured lists."""
    raw_prefs = yaml.safe_load(PREFS_PATH.read_text(encoding="utf-8")) if PREFS_PATH.exists() else {}
    cfg = dict((raw_prefs or {}).get("discovery", {}))
    if query:
        cfg["queries"] = [query]
    if location:
        cfg["locations"] = [location]
        cfg["include_remote"] = False
    sources = sources or cfg.get("default_sources", list(SOURCES))

    known = KnownJobs()
    all_stats: dict[str, SourceStats] = {}
    new_ids: list[int] = []
    runnable = [s for s in sources if s in REGISTRY]
    for s in sources:
        if s not in REGISTRY:
            log(f"  ⚠️  Unknown source '{s}'. Available: {', '.join(SOURCES)}")

    for i, src in enumerate(runnable):
        if limit is not None and len(new_ids) >= limit:
            break
        share = None if limit is None else math.ceil((limit - len(new_ids)) / (len(runnable) - i))
        log(f"\n📡 Source: {src}")
        try:
            stats = REGISTRY[src](cfg, limit=share, log=log, known=known)
        except Exception as e:
            stats = SourceStats(src)
            stats.fail(str(e))
            log(f"  ❌ {src} failed: {e}")
        all_stats[src] = stats
        new_ids += stats.new_ids
        log(f"  📊 {src}: {stats.line()}")
    return {"total": len(new_ids), "new_ids": new_ids, "stats": all_stats}
