"""Data view builders and request payload validators for the local Web GUI."""

from __future__ import annotations

import json
import re
from pathlib import Path

from src import db, discovery, llm, memory, tailor
from src.hints import MAX_HINT_CHARS
from src.techterms import find_terms

MAX_BODY = 400_000
MAX_UPLOAD_BODY = 12_000_000
MAX_FIELD = 300

FILE_COLUMNS = {
    "resume_pdf": ("tailored_resume_pdf", "application/pdf"),
    "cover_pdf": ("cover_letter_pdf", "application/pdf"),
    "resume_md": ("tailored_resume_md", "text/plain; charset=utf-8"),
    "cover_md": ("cover_letter_md", "text/plain; charset=utf-8"),
    "cover_analysis": ("cover_analysis_path", "application/json"),
    "resume_analysis": ("resume_analysis_path", "application/json"),
}


def _read_json(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}


def _json_list(value) -> list:
    try:
        data = json.loads(value) if value else []
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def safe_file(path: str | None) -> Path | None:
    """Return `path` only if it resolves inside `tailor.OUTPUT_DIR`."""
    if not path:
        return None
    root = Path(tailor.OUTPUT_DIR).resolve()
    raw = Path(path)
    p = raw.resolve()
    if p.is_file() and p.is_relative_to(root):
        return p
    parts = raw.parts
    if "output" in parts:
        idx = len(parts) - 1 - parts[::-1].index("output")
        rel = parts[idx + 1:]
        if len(rel) == 2 and all(seg not in ("", ".", "..") for seg in rel):
            candidate = (root / rel[0] / rel[1]).resolve()
            if candidate.is_file() and candidate.is_relative_to(root):
                return candidate
    return None


def list_jobs(limit: int | None = 60, q: str = "", triage: str = "saved", status: str = "") -> list[dict]:
    cols = (
        "id, title, company, location, status, triage_state, fit_score, grade, dealbreaker_triggered, "
        "cover_verified, resume_verified, tailored_at, applied_at, source, url"
    )
    clauses: list[str] = []
    params: list = []
    if triage and triage != "all":
        clauses.append("COALESCE(triage_state, 'saved') = ?")
        params.append(triage)
    if status:
        clauses.append("status = ?")
        params.append(status)
    term = q.strip()
    if term:
        escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{escaped}%"
        id_term = term.lstrip("#").replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append(
            "(title LIKE ? ESCAPE '\\' OR company LIKE ? ESCAPE '\\'"
            " OR COALESCE(location, '') LIKE ? ESCAPE '\\' OR status LIKE ? ESCAPE '\\'"
            " OR COALESCE(url, '') LIKE ? ESCAPE '\\' OR CAST(id AS TEXT) LIKE ? ESCAPE '\\')"
        )
        params.extend([like, like, like, like, like, f"%{id_term}%"])
    sql = f"SELECT {cols} FROM jobs"
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY id DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    with db.get_conn() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def list_inbox_cards(q: str = "", limit: int = 100) -> dict:
    """Rich cards for the Discovery Inbox triage view."""
    rows = db.get_jobs_by_triage("inbox", q=q, limit=limit)
    cards = []
    for r in rows:
        raw = r["raw_text"] or ""
        loc = r["location"] or ""
        remote = "remote" in loc.lower() or "work style: remote" in raw.lower()
        body_lines = [
            ln.strip()
            for ln in raw.splitlines()
            if ln.strip()
            and not re.match(
                r"^(Title|Company|Location|Work style|Contract|Salary|Published|Source URL):", ln, re.I
            )
        ]
        preview = " ".join(body_lines)[:420]
        affinity = memory.score_affinity(r)
        cards.append({
            "id": r["id"],
            "title": r["title"],
            "company": r["company"],
            "location": loc,
            "remote": remote,
            "url": r["url"] or "",
            "source": r["source"] or "",
            "status": r["status"],
            "score": r["fit_score"],
            "grade": r["grade"],
            "dealbreaker": bool(r["dealbreaker_triggered"]),
            "summary": r["match_summary"] or "",
            "pros": _json_list(r["pros"])[:4],
            "cons": _json_list(r["cons"])[:3],
            "red_flags": _json_list(r["red_flags"])[:3],
            "preview": preview,
            "scraped_at": r["scraped_at"],
            "affinity": affinity,
        })
    return {"jobs": cards, "counts": db.get_triage_counts()}


def hint_suggestions(job_id: int) -> dict | None:
    """Smart hint chips for a job: posting terms, saved memory facts, and presets."""
    job = db.get_job(job_id)
    if not job:
        return None
    raw = job["raw_text"] or ""
    terms = sorted(find_terms(f"{job['title']}\n{raw}"))[:14]
    mem_facts = memory.retrieve(f"{job['title']}\n{raw}", kind="fact", top_k=6)
    presets = [
        {"label": "Mention availability", "target": "letter", "text": "Mention my availability / notice period clearly."},
        {"label": "Concise & direct tone", "target": "letter", "text": "Keep the cover letter especially concise and direct."},
        {"label": "Highlight leadership", "target": "cv", "text": "Prioritize bullets showing ownership, mentoring, or technical leadership."},
        {"label": "Emphasize hands-on impact", "target": "cv", "text": "Lead with concrete production outcomes and measurable results."},
    ]
    return {"terms": terms, "memory_facts": mem_facts, "presets": presets}


def job_view(job_id: int) -> dict | None:
    from src.linkimport import links_in_text, valid_link
    from src.normalize import title_has_url
    from src.paste import recover_posting_title

    job = db.get_job(job_id)
    if not job:
        return None
    files = {name: f"/files/{job_id}/{name}" for name, (col, _) in FILE_COLUMNS.items() if safe_file(job[col])}
    cover = safe_file(job["cover_letter_md"])
    resume_file = safe_file(job["tailored_resume_md"])
    analysis = _read_json(job["cover_analysis_path"]) if safe_file(job["cover_analysis_path"]) else {}
    resume_analysis = _read_json(job["resume_analysis_path"]) if safe_file(job["resume_analysis_path"]) else {}
    raw_links = []
    if job["url"] and valid_link(job["url"]):
        raw_links.append(job["url"])
    raw_links.extend(row["url"] for row in db.get_job_links(job_id) if valid_link(row["url"]))
    if not raw_links:
        found = links_in_text(job["raw_text"])
        raw_links = found if len(found) == 1 else []
    seen_links: set[str] = set()
    links: list[str] = []
    for u in raw_links:
        norm = u.strip().rstrip("/")
        if norm.lower() not in seen_links:
            seen_links.add(norm.lower())
            links.append(u)
    history = [dict(h) for h in db.get_history(job_id)]
    keys = job.keys()
    return {
        "id": job["id"],
        "title": job["title"],
        "company": job["company"],
        "location": job["location"] or "",
        "raw_text": job["raw_text"] or "",
        "status": job["status"],
        "triage_state": job["triage_state"] if "triage_state" in keys else "saved",
        "dismiss_reason": job["dismiss_reason"] if "dismiss_reason" in keys else None,
        "source": job["source"],
        "url": job["url"] or "",
        "links": links,
        "applied_at": job["applied_at"],
        "expected_salary": job["expected_salary"] or "",
        "interview_at": (job["interview_at"] if "interview_at" in keys else None) or "",
        "interview_stage": (job["interview_stage"] if "interview_stage" in keys else None) or "",
        "offer_amount": (job["offer_amount"] if "offer_amount" in keys else None) or "",
        "offer_deadline": (job["offer_deadline"] if "offer_deadline" in keys else None) or "",
        "contact_name": job["contact_name"] or "",
        "contact_email": job["contact_email"] or "",
        "outreach_md": job["outreach_md"] or "",
        "outreach_at": job["outreach_at"],
        "history": history,
        "score": job["fit_score"],
        "grade": job["grade"],
        "evaluation_stale": bool(job["evaluation_stale"]),
        "suggested_title": recover_posting_title(job["raw_text"]) if title_has_url(job["title"]) else None,
        "dealbreaker": bool(job["dealbreaker_triggered"]),
        "summary": job["match_summary"],
        "pros": _json_list(job["pros"]),
        "cons": _json_list(job["cons"]),
        "red_flags": _json_list(job["red_flags"]),
        "cv_hints": job["cv_hints"] or "",
        "letter_hints": job["letter_hints"] or "",
        "resume_verified": None if job["resume_verified"] is None else bool(job["resume_verified"]),
        "cover_verified": None if job["cover_verified"] is None else bool(job["cover_verified"]),
        "cover_problems": analysis.get("remaining_problems", []),
        "resume_problems": resume_analysis.get("problems", {}),
        "hint_terms": analysis.get("hint_terms_not_in_cv", []),
        "resume_pages": resume_analysis.get("pages"),
        "cover_letter": cover.read_text(encoding="utf-8") if cover else "",
        "resume_md": resume_file.read_text(encoding="utf-8") if resume_file else "",
        "apply_runs": db.get_apply_runs(job_id, limit=5),
        "files": files,
    }


def parse_search_payload(data: dict) -> dict:
    """Validate a `POST /api/search` body."""
    def opt_str(key: str) -> str | None:
        v = data.get(key)
        if v is None:
            return None
        if not isinstance(v, str):
            raise ValueError(f"'{key}' must be text")
        s = v.strip()[:MAX_FIELD]
        return s or None

    limit = data.get("limit")
    if limit in (None, ""):
        parsed_limit = None
    elif isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("'limit' must be an integer between 1 and 500")
    else:
        parsed_limit = limit

    raw_sources = data.get("sources")
    if raw_sources is None:
        sources = None
    else:
        if not isinstance(raw_sources, list) or not all(isinstance(s, str) for s in raw_sources):
            raise ValueError("'sources' must be a list of source names")
        bad = [s for s in raw_sources if s not in discovery.SOURCES]
        if bad:
            raise ValueError(f"Unknown source(s): {', '.join(bad)}")
        sources = raw_sources or None

    return {
        "query": opt_str("query"),
        "location": opt_str("location"),
        "limit": parsed_limit,
        "sources": sources,
    }


def parse_job_update(data: dict) -> dict:
    """Validate a `POST /api/jobs/<id>` body."""
    from src.linkimport import valid_link
    from src.normalize import title_has_url

    def opt_text(key: str, limit: int = MAX_FIELD) -> str | None:
        if key not in data:
            return None
        v = data[key]
        if v is None:
            return ""
        if not isinstance(v, str):
            raise ValueError(f"'{key}' must be text")
        return v.strip()[:limit]

    if isinstance(data.get("url"), str) and len(data["url"].strip()) > 4096:
        raise ValueError("'url' is too long")

    title = opt_text("title")
    if title is not None:
        if not title:
            raise ValueError("Title cannot be empty.")
        if title_has_url(title):
            raise ValueError("The job title cannot contain a URL; enter the role title.")

    company = opt_text("company")
    if company is not None and not company:
        raise ValueError("Company cannot be empty.")

    url = opt_text("url", 4096)
    if url and not valid_link(url):
        raise ValueError("The job link must be a valid http(s) URL without credentials.")

    raw_text = opt_text("raw_text", MAX_BODY)
    if raw_text is None:
        raw_text = opt_text("text", MAX_BODY)
    if raw_text is not None and len(raw_text) < 200:
        raise ValueError("Paste the complete job description (at least a few sentences).")

    return {
        "title": title,
        "company": company,
        "location": opt_text("location"),
        "url": url,
        "raw_text": raw_text,
        "cv_hints": opt_text("cv_hints", MAX_HINT_CHARS),
        "letter_hints": opt_text("letter_hints", MAX_HINT_CHARS),
    }


def _has_posting_source(text_val: str, url_val: str) -> bool:
    from src.linkimport import links_in_text

    return bool(url_val) or len(text_val) >= 200 or bool(links_in_text(text_val))


def parse_delete_payload(data: dict) -> list[int]:
    """Validate a `POST /api/jobs/delete` body."""
    ids = data.get("ids")
    if not isinstance(ids, list) or not ids:
        raise ValueError("body needs a non-empty 'ids' list")
    unique: list[int] = []
    for value in ids:
        if not isinstance(value, int) or isinstance(value, bool):
            raise ValueError("job ids must be integers")
        if value not in unique:
            unique.append(value)
    return unique


def parse_run_payload(data: dict) -> dict:
    """Validate a `POST /api/runs` body."""
    def text(key, limit=MAX_FIELD):
        v = data.get(key)
        if v is None:
            return ""
        if not isinstance(v, str):
            raise ValueError(f"'{key}' must be text")
        return v.strip()[:limit]

    if isinstance(data.get("url"), str) and len(data["url"].strip()) > 4096:
        raise ValueError("'url' is too long")
    payload = {
        "title": text("title"),
        "company": text("company"),
        "location": text("location"),
        "url": text("url", 4096),
        "cv_hints": text("cv_hints", MAX_HINT_CHARS),
        "letter_hints": text("letter_hints", MAX_HINT_CHARS),
        "make_resume": bool(data.get("make_resume", True)),
        "make_letter": bool(data.get("make_letter", True)),
        "ignore_dealbreaker": bool(data.get("ignore_dealbreaker", False)),
        "reevaluate": bool(data.get("reevaluate", False)),
    }
    provider = data.get("provider") or ""
    if provider not in ("", *llm.PROVIDERS):
        raise ValueError(f"'provider' must be empty (use preferences) or one of: {', '.join(llm.PROVIDERS)}")
    payload["provider"] = provider
    payload["model"] = text("model", 200)
    job_id = data.get("job_id")
    if job_id is not None:
        if not isinstance(job_id, int) or isinstance(job_id, bool) or not db.get_job(job_id):
            raise ValueError("unknown job")
        payload["job_id"] = job_id
        payload["provided"] = set(data.keys())
        if "text" in data and data["text"] is not None:
            edited = text("text", MAX_BODY)
            if edited and len(edited) < 200:
                raise ValueError("Paste the complete job description (at least a few sentences).")
            payload["text"] = edited
    else:
        payload["job_id"] = None
        payload["text"] = text("text", MAX_BODY)
        if len(payload["text"]) < 200 and not _has_posting_source(payload["text"], payload["url"]):
            raise ValueError("Paste the complete job description (at least a few sentences), or a job link.")
    return payload
