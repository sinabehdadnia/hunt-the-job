"""Shared plumbing for job sources: polite HTTP, per-source stats, cross-source dedupe, ingestion."""

import json
import time
import urllib.error
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from src.db import add_job_link, get_known_job_links, get_known_jobs, insert_job, update_location
from src.normalize import (
    build_raw_text,
    dedupe_key,
    detect_language,
    location_verdict,
    locations_overlap,
    merge_locations,
    title_passes_filter,
)

USER_AGENT = "hunt-the-job/1.0 (local-first job search)"
MIN_RAW_TEXT_CHARS = 300


class SourceError(RuntimeError):
    pass


def http_get(url: str, headers: dict | None = None, timeout: int = 30, retries: int = 2,
             delay: float = 0.3) -> bytes:
    """GET with retries/backoff on network errors, 429 and 5xx; sleeps `delay` afterwards to stay polite."""
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json, application/xml, text/html;q=0.8, */*;q=0.5"}
    hdrs.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout) as resp:
                body = resp.read()
            time.sleep(delay)
            return body
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise SourceError(f"GET {url} failed: {last}")


def get_json(url: str, **kw):
    try:
        return json.loads(http_get(url, **kw))
    except json.JSONDecodeError as e:
        raise SourceError(f"GET {url}: invalid JSON ({e})") from e


@dataclass
class SourceStats:
    source: str
    found: int = 0
    filtered: int = 0
    duplicates: int = 0
    new: int = 0
    errors: int = 0
    reasons: Counter = field(default_factory=Counter)
    new_ids: list[int] = field(default_factory=list)
    error_msgs: list[str] = field(default_factory=list)

    def reject(self, reason: str) -> None:
        self.filtered += 1
        self.reasons[reason] += 1

    def fail(self, msg: str) -> None:
        self.errors += 1
        self.error_msgs.append(msg)

    def line(self) -> str:
        top = ", ".join(f"{k}: {v}" for k, v in self.reasons.most_common(4))
        return (f"found {self.found} · filtered {self.filtered}" + (f" ({top})" if top else "") +
                f" · duplicates {self.duplicates} · new {self.new}" +
                (f" · errors {self.errors}" if self.errors else ""))


class KnownJobs:
    """URLs and normalized company+title keys already in the DB (plus those added during this run).

    The same company+title is only a duplicate when the locations overlap: two sites of one company are different jobs.
    """

    def __init__(self):
        self.urls: dict[str, int] = {}
        self.keys: dict[str, list[tuple[int, str]]] = {}
        self.locations: dict[int, str] = {}
        for r in get_known_jobs():
            self.add(r["url"], r["company"], r["title"], r["location"], r["id"])
        for r in get_known_job_links():
            self.urls[r["url"]] = r["job_id"]

    def add(self, url, company, title, location=None, job_id: int = 0) -> None:
        if url:
            self.urls[url] = job_id
        key = dedupe_key(company, title)
        if key:
            self.keys.setdefault(key, []).append((job_id, location or ""))
        self.locations[job_id] = location or ""

    def find(self, url, company, title, location=None) -> int | None:
        """Job id of the tracked duplicate (same URL, or same company+title at an overlapping site), else None."""
        if url and url in self.urls:
            return self.urls[url]
        key = dedupe_key(company, title)
        for job_id, loc in self.keys.get(key or "", []):
            if locations_overlap(loc, location):
                return job_id
        return None

    def has(self, url, company, title, location=None) -> bool:
        return self.find(url, company, title, location) is not None

    def add_link(self, job_id: int, url: str | None) -> None:
        if url:
            add_job_link(job_id, url)
            self.urls[url] = job_id

    def merge_location(self, job_id: int, location: str | None, preferred_terms: list[str] | None = None) -> None:
        """A duplicate from another board may list more sites: store the union (preferred sites first)."""
        current = self.locations.get(job_id)
        if not job_id or current is None or not location:
            return
        merged = merge_locations(current, location, preferred_terms)
        if merged != current:
            update_location(job_id, merged)
            self.locations[job_id] = merged


def too_old(published: datetime | None, cfg: dict) -> bool:
    if not published:
        return False
    return published < datetime.now(UTC) - timedelta(days=int(cfg.get("max_age_days", 30)))


def ingest(postings, cfg: dict, limit: int | None, log, known: KnownJobs,
           stats: SourceStats, insert=insert_job) -> SourceStats:
    """Filter, dedupe and store postings. Gate order is cheapest first; details are fetched lazily."""
    preferred_locs = list(cfg.get("locations") or [])
    region_terms = list(cfg.get("region_terms") or []) or None
    region_label = str(cfg.get("region_label") or "target region")
    remote_regions = list(cfg.get("remote_eligible_regions") or []) or None
    for p in postings:
        if limit is not None and stats.new >= limit:
            break
        stats.found += 1
        if not title_passes_filter(p.title, cfg, p.tags):
            stats.reject("title")
            continue
        if too_old(p.published, cfg):
            stats.reject("too old")
            continue
        dup = known.find(p.url, p.company, p.title, p.location)
        if dup is not None:
            stats.duplicates += 1
            known.add_link(dup, p.url)
            known.merge_location(dup, p.location, preferred_locs)
            continue
        if p.pregate_location:
            keep, why = location_verdict(p.location, p.title, "", p.remote, preferred_locs, region_terms, region_label,
                                         remote_eligible_regions=remote_regions)
            if not keep:
                stats.reject(f"location: {why}")
                continue
        if p.fetch_detail:
            try:
                p.fetch_detail(p)
            except Exception as e:
                stats.fail(f"{p.url}: {e}")
                log(f"  ⚠️  details for {p.title} @ {p.company}: {e}")
                continue
            dup = known.find(p.url, p.company, p.title, p.location)
            if dup is not None:
                stats.duplicates += 1
                known.add_link(dup, p.url)
                known.merge_location(dup, p.location, preferred_locs)
                continue
        raw_text = build_raw_text(p)
        if len(raw_text) < MIN_RAW_TEXT_CHARS:
            stats.reject("too short")
            continue
        if detect_language(p.body) == "other":
            stats.reject("language")
            continue
        keep, why = location_verdict(p.location, p.title, p.body, p.remote, preferred_locs, region_terms, region_label,
                                     remote_eligible_regions=remote_regions)
        if not keep:
            stats.reject(f"location: {why}")
            continue
        job_id = insert(title=p.title, company=p.company, raw_text=raw_text, url=p.url,
                        location=p.location or None, source=p.source, triage_state="inbox")
        known.add(p.url, p.company, p.title, p.location, job_id)
        stats.new += 1
        stats.new_ids.append(job_id)
        log(f"  ➕ {p.title} @ {p.company} ({p.location or 'location n/a'}) [{p.source}]")
    return stats
