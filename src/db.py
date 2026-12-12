"""Database schema, migrations, and CRUD for hunt-the-job."""

import json
import re
import sqlite3
from datetime import UTC, date, datetime
from pathlib import Path

DB_PATH = Path(__file__).parent.parent / "data" / "jobs.db"


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    """Create tables if they don't exist."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id                    INTEGER PRIMARY KEY AUTOINCREMENT,
                title                 TEXT NOT NULL,
                company               TEXT NOT NULL,
                location              TEXT,
                url                   TEXT UNIQUE,
                source                TEXT DEFAULT 'manual',
                raw_text              TEXT NOT NULL,
                scraped_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                -- Evaluation fields
                fit_score             INTEGER,
                grade                 TEXT,
                match_summary         TEXT,
                pros                  TEXT,  -- JSON list
                cons                  TEXT,  -- JSON list
                red_flags             TEXT,  -- JSON list
                dealbreaker_triggered INTEGER DEFAULT 0,
                evaluated_at          TIMESTAMP,
                -- Tailoring fields
                tailored_resume_md    TEXT,
                tailored_resume_pdf   TEXT,
                cover_letter_md       TEXT,
                cover_letter_pdf      TEXT,
                tailored_at           TIMESTAMP,
                -- Lifecycle
                status                TEXT DEFAULT 'discovered'
                -- discovered -> evaluated -> tailored -> applied -> interviewing -> offer
                -- terminal: rejected | withdrawn | skipped
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS status_events (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id    INTEGER NOT NULL REFERENCES jobs(id),
                status    TEXT NOT NULL,
                note      TEXT,
                at        TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS job_links (
                job_id INTEGER NOT NULL REFERENCES jobs(id),
                url TEXT NOT NULL UNIQUE,
                fetched INTEGER NOT NULL DEFAULT 0
            )
        """)
        conn.execute("INSERT OR IGNORE INTO job_links (job_id, url) SELECT id, url FROM jobs WHERE url IS NOT NULL AND url != ''")
        # Lightweight migrations for databases created by earlier versions
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
        for col, ddl in {
            "applied_at": "TIMESTAMP",
            "expected_salary": "TEXT",
            "contact_name": "TEXT",
            "contact_email": "TEXT",
            "outreach_md": "TEXT",
            "outreach_at": "TIMESTAMP",
            "cover_verified": "INTEGER",
            "cover_analysis_path": "TEXT",
            "resume_verified": "INTEGER",
            "resume_analysis_path": "TEXT",
            "cv_hints": "TEXT",
            "letter_hints": "TEXT",
            "evaluation_stale": "INTEGER NOT NULL DEFAULT 0",
            "triage_state": "TEXT NOT NULL DEFAULT 'saved'",
            "dismiss_reason": "TEXT",
            "interview_at": "TEXT",
            "interview_stage": "TEXT",
            "offer_amount": "TEXT",
            "offer_deadline": "TEXT",
        }.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {ddl}")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS memory_items (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                kind           TEXT NOT NULL,  -- 'fact' | 'style_sample' | 'preference'
                topic          TEXT NOT NULL,
                content        TEXT NOT NULL,
                tags           TEXT,           -- JSON list of strings
                pinned         INTEGER NOT NULL DEFAULT 0,
                source         TEXT DEFAULT 'manual',
                embedding_json TEXT,
                created_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS triage_feedback (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id        INTEGER,
                action        TEXT NOT NULL,   -- 'approve' | 'dismiss'
                title         TEXT NOT NULL,
                company       TEXT NOT NULL,
                location      TEXT,
                remote        INTEGER DEFAULT 0,
                fit_score     INTEGER,
                keywords_json TEXT,
                reason        TEXT,
                created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS app_settings (
                key        TEXT PRIMARY KEY,
                value      TEXT NOT NULL,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS apply_runs (
                id                        INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id                    INTEGER NOT NULL REFERENCES jobs(id),
                mode                      TEXT NOT NULL,  -- 'dry_run' | 'guided' | 'auto_submit'
                target_url                TEXT,
                ats_detected              TEXT,
                status                    TEXT NOT NULL,  -- 'running' | 'ready_for_review' | 'submitted' | 'dry_run_ok' | 'blocked' | 'failed'
                filled_fields_json        TEXT,
                unanswered_questions_json TEXT,
                uploaded_files_json       TEXT,
                screenshot_path           TEXT,
                message                   TEXT,
                created_at                TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                finished_at               TIMESTAMP
            )
        """)
        conn.commit()


VALID_STATUSES = (
    "discovered", "evaluated", "tailored", "applied", "interviewing",
    "offer", "rejected", "withdrawn", "skipped",
)
ACTIVE_STATUSES = ("applied", "interviewing", "offer")
VALID_TRIAGE_STATES = ("inbox", "saved", "dismissed")


def job_id_for_url(url: str) -> int | None:
    with get_conn() as conn:
        row = conn.execute("SELECT job_id FROM job_links WHERE url = ?", (url,)).fetchone()
        if row:
            return row["job_id"]
        row = conn.execute("SELECT id FROM jobs WHERE url = ?", (url,)).fetchone()
        return row["id"] if row else None


def insert_job(title: str, company: str, raw_text: str,
               url: str | None = None, location: str | None = None, source: str = "manual",
               triage_state: str = "saved") -> int:
    if triage_state not in VALID_TRIAGE_STATES:
        raise ValueError(f"Invalid triage_state '{triage_state}'")
    with get_conn() as conn:
        try:
            if url:
                row = conn.execute("SELECT job_id FROM job_links WHERE url = ?", (url,)).fetchone()
                if row:
                    return row["job_id"]
            cur = conn.execute(
                """INSERT INTO jobs (title, company, location, url, source, raw_text, triage_state)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (title, company, location, url, source, raw_text, triage_state)
            )
            if url:
                conn.execute("INSERT INTO job_links (job_id, url) VALUES (?, ?)", (cur.lastrowid, url))
            conn.commit()
            return cur.lastrowid
        except sqlite3.IntegrityError:
            conn.rollback()
            if url is not None:
                row = conn.execute("SELECT job_id FROM job_links WHERE url = ?", (url,)).fetchone()
                if row:
                    return row["job_id"]
                row = conn.execute("SELECT id FROM jobs WHERE url = ?", (url,)).fetchone()
                if row:
                    return row["id"]
            raise


def add_job_link(job_id: int, url: str) -> None:
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
            raise ValueError("unknown job")
        row = conn.execute("SELECT job_id FROM job_links WHERE url = ?", (url,)).fetchone()
        if row and row["job_id"] != job_id:
            raise ValueError("This link is already associated with another job.")
        conn.execute("INSERT OR IGNORE INTO job_links (job_id, url) VALUES (?, ?)", (job_id, url))
        conn.execute("UPDATE jobs SET url = ? WHERE id = ? AND (url IS NULL OR url = '')", (url, job_id))


def get_job_links(job_id: int) -> list:
    with get_conn() as conn:
        return conn.execute("SELECT url, fetched FROM job_links WHERE job_id = ? ORDER BY rowid", (job_id,)).fetchall()


def get_known_job_links() -> list:
    with get_conn() as conn:
        return conn.execute("SELECT job_id, url FROM job_links").fetchall()


def save_linked_context(job_id: int, url: str, body: str) -> bool:
    with get_conn() as conn:
        cursor = conn.execute("UPDATE job_links SET fetched = 1 WHERE job_id = ? AND url = ? AND fetched = 0",
                              (job_id, url))
        if not cursor.rowcount:
            return False
        first, rest = body[:4000], body[4000:]
        suffix = f"\n\n## Linked posting continued\n{rest}" if rest else ""
        conn.execute("UPDATE jobs SET raw_text = ? || raw_text || ? WHERE id = ?",
                     (f"## Linked job posting\n{first}\n\n## Original saved posting\n", suffix, job_id))
        return True


def mark_link_fetched(job_id: int, url: str) -> None:
    """Flag a stored job link as already read (its content is in raw_text) so enrichment will not fetch it again."""
    with get_conn() as conn:
        conn.execute("UPDATE job_links SET fetched = 1 WHERE job_id = ? AND url = ?", (job_id, url))


def update_job_title(job_id: int, title: str) -> bool:
    return update_job_fields(job_id, title=title)["content_changed"]


def update_job_fields(
    job_id: int,
    *,
    title: str | None = None,
    company: str | None = None,
    location: str | None = None,
    url: str | None = None,
    raw_text: str | None = None,
    cv_hints: str | None = None,
    letter_hints: str | None = None,
) -> dict:
    """Update editable job fields. Marks evaluation/verification stale when posting content changes."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise LookupError("unknown job")

        new_title = row["title"] if title is None else title
        new_company = row["company"] if company is None else company
        new_location = row["location"] if location is None else (location or None)
        new_url = row["url"] if url is None else (url or None)
        new_raw = row["raw_text"] if raw_text is None else raw_text
        new_cv_hints = row["cv_hints"] if cv_hints is None else (cv_hints or None)
        new_letter_hints = row["letter_hints"] if letter_hints is None else (letter_hints or None)

        if raw_text is None:
            if new_title != row["title"]:
                pattern = rf"(?m)^Title:[ \t]*{re.escape(row['title'])}[ \t]*$"
                new_raw = re.sub(pattern, lambda _: f"Title: {new_title}", new_raw, count=1)
            if new_company and (new_company != row["company"] or re.search(r"(?im)^Company:[ \t]*Unknown(?: Company)?[ \t]*$", new_raw)):
                if new_company != row["company"]:
                    c_pat = rf"(?m)^Company:[ \t]*{re.escape(row['company'])}[ \t]*$"
                    new_raw = re.sub(c_pat, lambda _: f"Company: {new_company}", new_raw, count=1)
                if new_company.lower() not in ("unknown", "unknown company"):
                    new_raw = re.sub(r"(?im)^Company:[ \t]*Unknown(?: Company)?[ \t]*$", lambda _: f"Company: {new_company}", new_raw)
            if new_location and new_location != row["location"] and row["location"]:
                l_pat = rf"(?m)^Location:[ \t]*{re.escape(row['location'])}[ \t]*$"
                new_raw = re.sub(l_pat, lambda _: f"Location: {new_location}", new_raw, count=1)
            if new_url and new_url != row["url"] and row["url"]:
                u_pat = rf"(?m)^Source URL:[ \t]*{re.escape(row['url'])}[ \t]*$"
                new_raw = re.sub(u_pat, lambda _: f"Source URL: {new_url}", new_raw, count=1)

        if new_url and new_url != row["url"]:
            other = conn.execute("SELECT job_id FROM job_links WHERE url = ?", (new_url,)).fetchone()
            if other and other["job_id"] != job_id:
                raise ValueError("This link is already associated with another job.")
            other_job = conn.execute("SELECT id FROM jobs WHERE url = ? AND id != ?", (new_url, job_id)).fetchone()
            if other_job:
                raise ValueError("This link is already associated with another job.")
            conn.execute("INSERT OR IGNORE INTO job_links (job_id, url) VALUES (?, ?)", (job_id, new_url))

        content_changed = (
            new_title != row["title"]
            or new_company != row["company"]
            or new_location != row["location"]
            or new_raw != row["raw_text"]
        )
        if content_changed:
            conn.execute(
                """UPDATE jobs SET title = ?, company = ?, location = ?, url = ?, raw_text = ?,
                   cv_hints = ?, letter_hints = ?, evaluation_stale = 1,
                   resume_verified = CASE WHEN resume_verified IS NULL THEN NULL ELSE 0 END,
                   cover_verified = CASE WHEN cover_verified IS NULL THEN NULL ELSE 0 END
                   WHERE id = ?""",
                (new_title, new_company, new_location, new_url, new_raw, new_cv_hints, new_letter_hints, job_id),
            )
        else:
            conn.execute(
                "UPDATE jobs SET url = ?, cv_hints = ?, letter_hints = ? WHERE id = ?",
                (new_url, new_cv_hints, new_letter_hints, job_id),
            )
        conn.commit()
        return {"content_changed": content_changed, "url_changed": new_url != row["url"]}


def update_evaluation(job_id: int, fit_score: int, grade: str, summary: str,
                      pros: list, cons: list, red_flags: list, dealbreaker: bool):
    with get_conn() as conn:
        conn.execute("""
            UPDATE jobs SET
                fit_score = ?, grade = ?, match_summary = ?,
                pros = ?, cons = ?, red_flags = ?,
                dealbreaker_triggered = ?,
                status = CASE WHEN status IN ('discovered', 'evaluated')
                              THEN 'evaluated' ELSE status END,
                evaluated_at = ?,
                evaluation_stale = 0
            WHERE id = ?
        """, (
            fit_score, grade, summary,
            json.dumps(pros, ensure_ascii=False),
            json.dumps(cons, ensure_ascii=False),
            json.dumps(red_flags, ensure_ascii=False),
            int(dealbreaker),
            datetime.now(UTC).isoformat(timespec="seconds"),
            job_id
        ))
        conn.commit()


def save_hints(job_id: int, cv_hints: str | None, letter_hints: str | None) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE jobs SET cv_hints = ?, letter_hints = ? WHERE id = ?",
                     (cv_hints or None, letter_hints or None, job_id))
        conn.commit()


def update_tailoring(job_id: int, resume_md: str | None, resume_pdf: str | None,
                     cover_md: str | None, cover_pdf: str | None,
                     cover_verified: bool | None = None, cover_analysis_path: str | None = None,
                     resume_verified: bool | None = None, resume_analysis_path: str | None = None):
    with get_conn() as conn:
        conn.execute("""
            UPDATE jobs SET
                tailored_resume_md = COALESCE(?, tailored_resume_md),
                tailored_resume_pdf = COALESCE(?, tailored_resume_pdf),
                cover_letter_md = COALESCE(?, cover_letter_md),
                cover_letter_pdf = COALESCE(?, cover_letter_pdf),
                cover_verified = COALESCE(?, cover_verified),
                cover_analysis_path = COALESCE(?, cover_analysis_path),
                resume_verified = COALESCE(?, resume_verified),
                resume_analysis_path = COALESCE(?, resume_analysis_path),
                status = CASE WHEN status IN ('discovered', 'evaluated', 'tailored')
                              THEN 'tailored' ELSE status END,
                tailored_at = ?
            WHERE id = ?
        """, (resume_md, resume_pdf, cover_md, cover_pdf,
              None if cover_verified is None else int(cover_verified), cover_analysis_path,
              None if resume_verified is None else int(resume_verified), resume_analysis_path,
              datetime.now(UTC).isoformat(timespec="seconds"), job_id))
        conn.commit()


def get_unevaluated_jobs(force: bool = False) -> list:
    """Jobs awaiting evaluation; with force, also re-score everything not yet closed out."""
    with get_conn() as conn:
        status_clause = (
            "status IN ('discovered', 'evaluated', 'tailored')" if force
            else "(status = 'discovered' OR (evaluation_stale = 1 AND status IN ('evaluated', 'tailored')))"
        )
        return conn.execute(
            f"SELECT * FROM jobs WHERE {status_clause} ORDER BY scraped_at ASC"
        ).fetchall()


def get_tailorable_jobs(force: bool = False, min_score: int = 75) -> list:
    with get_conn() as conn:
        status_clause = "status IN ('evaluated', 'tailored')" if force else "status = 'evaluated'"
        return conn.execute(
            f"""SELECT * FROM jobs
               WHERE {status_clause}
                 AND COALESCE(triage_state, 'saved') = 'saved'
                 AND evaluation_stale = 0
                 AND fit_score >= ?
                 AND dealbreaker_triggered = 0
               ORDER BY fit_score DESC""",
            (min_score,),
        ).fetchall()


def get_known_jobs() -> list:
    """(id, url, company, title, location) of every tracked job, for cross-source duplicate detection."""
    with get_conn() as conn:
        return conn.execute("SELECT id, url, company, title, location FROM jobs").fetchall()


def update_location(job_id: int, location: str | None):
    """Replace a job's location (used when a duplicate from another board adds more sites)."""
    with get_conn() as conn:
        conn.execute("UPDATE jobs SET location = ? WHERE id = ?", (location, job_id))
        conn.commit()


def get_jobs_for_report(since_utc: str, ids: list[int]) -> list:
    """Jobs scraped at/after `since_utc` ('YYYY-MM-DD HH:MM:SS') or touched in this run, best first."""
    marks = ",".join("?" * len(ids)) or "NULL"
    with get_conn() as conn:
        return conn.execute(
            f"""SELECT * FROM jobs WHERE scraped_at >= ? OR id IN ({marks})
                ORDER BY fit_score DESC NULLS LAST, scraped_at DESC""",
            (since_utc, *ids),
        ).fetchall()


def get_all_jobs() -> list:
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM jobs ORDER BY fit_score DESC NULLS LAST, scraped_at DESC"
        ).fetchall()


def get_job(job_id: int):
    with get_conn() as conn:
        return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()


def update_status(job_id: int, status: str, note: str | None = None):
    """Set a job's lifecycle status and append it to the status history."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Choose from: {', '.join(VALID_STATUSES)}")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
            raise ValueError(f"No job with id {job_id}")
        _write_status(conn, job_id, status, note, now)
        conn.commit()


def _write_status(conn: sqlite3.Connection, job_id: int, status: str, note: str | None, now: str) -> None:
    conn.execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))
    if status == "applied":
        conn.execute("UPDATE jobs SET applied_at = COALESCE(applied_at, ?) WHERE id = ?", (now, job_id))
    conn.execute("INSERT INTO status_events (job_id, status, note, at) VALUES (?, ?, ?, ?)",
                 (job_id, status, note, now))


def save_application(job_id: int, applied_date: str, expected_salary: str, *, mark_applied: bool) -> None:
    """Save the submitted salary verbatim and the application date; optionally record an applied transition."""
    if not isinstance(applied_date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", applied_date):
        raise ValueError("Application date must be YYYY-MM-DD.")
    try:
        submitted = date.fromisoformat(applied_date)
    except ValueError as e:
        raise ValueError("Enter a valid application date.") from e
    if submitted > date.today():
        raise ValueError("Application date cannot be in the future.")
    if not isinstance(expected_salary, str) or len(expected_salary.strip()) > 300:
        raise ValueError("Expected salary must be text (maximum 300 characters).")
    if not isinstance(mark_applied, bool):
        raise ValueError("'mark_applied' must be true or false.")
    with get_conn() as conn:
        job = conn.execute("SELECT applied_at FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise LookupError("unknown job")
        if not mark_applied and not job["applied_at"]:
            raise ValueError("Mark the job as applied before saving application details.")
        previous_date = (job["applied_at"] or "")[:10]
        stamp = job["applied_at"] if previous_date == applied_date else applied_date
        conn.execute("UPDATE jobs SET applied_at = ?, expected_salary = ? WHERE id = ?",
                     (stamp, expected_salary.strip() or None, job_id))
        if mark_applied:
            _write_status(conn, job_id, "applied", None, datetime.now(UTC).isoformat(timespec="seconds"))


def save_stage_details(
    job_id: int,
    *,
    status: str | None = None,
    interview_at: str | None = None,
    interview_stage: str | None = None,
    offer_amount: str | None = None,
    offer_deadline: str | None = None,
    note: str | None = None,
) -> None:
    """Save interview / offer tracking details and optionally transition the job's lifecycle stage."""
    if status is not None and status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Choose from: {', '.join(VALID_STATUSES)}")
    for label, val in (("Interview date", interview_at), ("Offer deadline", offer_deadline)):
        if val and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", val.strip()):
            raise ValueError(f"{label} must be YYYY-MM-DD.")
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise LookupError("unknown job")
        new_iat = row["interview_at"] if interview_at is None else (interview_at.strip() or None)
        new_ist = row["interview_stage"] if interview_stage is None else (interview_stage.strip()[:160] or None)
        new_oam = row["offer_amount"] if offer_amount is None else (offer_amount.strip()[:200] or None)
        new_odl = row["offer_deadline"] if offer_deadline is None else (offer_deadline.strip() or None)
        conn.execute(
            """UPDATE jobs
               SET interview_at = ?, interview_stage = ?, offer_amount = ?, offer_deadline = ?
               WHERE id = ?""",
            (new_iat, new_ist, new_oam, new_odl, job_id),
        )
        if status:
            _write_status(conn, job_id, status, (note or "").strip()[:300] or None, now)
        elif note and note.strip():
            conn.execute(
                "INSERT INTO status_events (job_id, status, note, at) VALUES (?, ?, ?, ?)",
                (job_id, row["status"], note.strip()[:300], now),
            )
        conn.commit()


def add_note(job_id: int, note: str):
    """Record a free-text note in the history without changing the status."""
    job = get_job(job_id)
    if not job:
        raise ValueError(f"No job with id {job_id}")
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO status_events (job_id, status, note, at) VALUES (?, ?, ?, ?)",
            (job_id, job["status"], note, datetime.now(UTC).isoformat(timespec="seconds")),
        )
        conn.commit()


def get_history(job_id: int) -> list:
    with get_conn() as conn:
        return conn.execute(
            "SELECT * FROM status_events WHERE job_id = ? ORDER BY at, id", (job_id,)
        ).fetchall()


def set_contact(job_id: int, name: str | None, email: str | None):
    with get_conn() as conn:
        conn.execute(
            "UPDATE jobs SET contact_name = COALESCE(?, contact_name), "
            "contact_email = COALESCE(?, contact_email) WHERE id = ?",
            (name, email, job_id),
        )
        conn.commit()


def save_outreach(job_id: int, outreach_md: str):
    with get_conn() as conn:
        conn.execute(
            "UPDATE jobs SET outreach_md = ?, outreach_at = ? WHERE id = ?",
            (outreach_md, datetime.now(UTC).isoformat(timespec="seconds"), job_id),
        )
        conn.commit()


def get_stale_applications(days: int) -> list:
    """Active applications whose latest status event is at least `days` old."""
    placeholders = ",".join("?" * len(ACTIVE_STATUSES))
    with get_conn() as conn:
        return conn.execute(
            f"""SELECT j.*, MAX(e.at) AS last_event_at,
                       CAST(julianday('now') - julianday(MAX(e.at)) AS INTEGER) AS days_idle
                FROM jobs j JOIN status_events e ON e.job_id = j.id
                WHERE j.status IN ({placeholders})
                GROUP BY j.id
                HAVING days_idle >= ?
                ORDER BY days_idle DESC""",
            (*ACTIVE_STATUSES, days),
        ).fetchall()


def get_status_counts() -> dict:
    with get_conn() as conn:
        return {r["status"]: r["n"] for r in conn.execute(
            "SELECT COALESCE(status, 'discovered') AS status, COUNT(*) AS n FROM jobs GROUP BY 1"
        )}


def get_triage_counts() -> dict[str, int]:
    counts = {"inbox": 0, "saved": 0, "dismissed": 0}
    with get_conn() as conn:
        for r in conn.execute("SELECT COALESCE(triage_state, 'saved') AS ts, COUNT(*) AS n FROM jobs GROUP BY 1"):
            if r["ts"] in counts:
                counts[r["ts"]] = r["n"]
    return counts


def get_jobs_by_triage(triage_state: str, q: str = "", status: str = "", limit: int | None = None) -> list:
    if triage_state not in VALID_TRIAGE_STATES:
        raise ValueError(f"Invalid triage_state '{triage_state}'")
    clauses = ["COALESCE(triage_state, 'saved') = ?"]
    params: list = [triage_state]
    if status:
        clauses.append("status = ?")
        params.append(status)
    if q:
        like = f"%{q.lower()}%"
        clauses.append("(LOWER(title) LIKE ? OR LOWER(company) LIKE ? OR LOWER(COALESCE(location, '')) LIKE ?)")
        params.extend([like, like, like])
    sql = f"SELECT * FROM jobs WHERE {' AND '.join(clauses)} ORDER BY fit_score DESC NULLS LAST, scraped_at DESC"
    if limit is not None:
        sql += " LIMIT ?"
        params.append(limit)
    with get_conn() as conn:
        return conn.execute(sql, params).fetchall()


def approve_job(job_id: int) -> None:
    """Move a discovered/dismissed job into the main saved Pipeline."""
    with get_conn() as conn:
        row = conn.execute("SELECT status FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise LookupError("unknown job")
        new_status = "discovered" if row["status"] == "skipped" else row["status"]
        conn.execute(
            "UPDATE jobs SET triage_state = 'saved', dismiss_reason = NULL, status = ? WHERE id = ?",
            (new_status, job_id),
        )
        conn.commit()


def dismiss_job(job_id: int, reason: str | None = None) -> None:
    """Dismiss a job from the Inbox; stays in DB so future searches never resurface it."""
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,)).fetchone():
            raise LookupError("unknown job")
        conn.execute(
            "UPDATE jobs SET triage_state = 'dismissed', dismiss_reason = ?, status = 'skipped' WHERE id = ?",
            ((reason or "").strip()[:300] or None, job_id),
        )
        conn.execute(
            "INSERT INTO status_events (job_id, status, note, at) VALUES (?, 'skipped', ?, ?)",
            (job_id, (reason or "Dismissed from Discovery Inbox").strip()[:300], now),
        )
        conn.commit()


def restore_job(job_id: int) -> None:
    """Return a dismissed job back to the Discovery Inbox."""
    with get_conn() as conn:
        row = conn.execute("SELECT status, fit_score FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise LookupError("unknown job")
        new_status = "evaluated" if row["fit_score"] is not None else "discovered"
        conn.execute(
            "UPDATE jobs SET triage_state = 'inbox', dismiss_reason = NULL, status = ? WHERE id = ?",
            (new_status if row["status"] == "skipped" else row["status"], job_id),
        )
        conn.commit()


def get_setting(key: str, default: str | None = None) -> str | None:
    with get_conn() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO app_settings (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (key, value, now),
        )
        conn.commit()


def get_or_create_clip_token(rotate: bool = False) -> str:
    """Persistent per-installation secret token for the 1-click browser clipper bookmarklet."""
    import secrets as _secrets
    if not rotate:
        existing = get_setting("clip_token")
        if existing:
            return existing
    tok = _secrets.token_urlsafe(24)
    set_setting("clip_token", tok)
    return tok


def create_apply_run(job_id: int, mode: str, target_url: str, ats_detected: str = "generic") -> int:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT INTO apply_runs (job_id, mode, target_url, ats_detected, status, created_at)
               VALUES (?, ?, ?, ?, 'running', ?)""",
            (job_id, mode, target_url, ats_detected, now),
        )
        conn.commit()
        return cur.lastrowid


def finish_apply_run(
    run_id: int,
    *,
    status: str,
    ats_detected: str | None = None,
    filled_fields: list[dict] | None = None,
    unanswered_questions: list[dict] | None = None,
    uploaded_files: list[str] | None = None,
    screenshot_path: str | None = None,
    message: str = "",
) -> None:
    now = datetime.now(UTC).isoformat(timespec="seconds")
    with get_conn() as conn:
        conn.execute(
            """UPDATE apply_runs
               SET status = ?,
                   ats_detected = COALESCE(?, ats_detected),
                   filled_fields_json = ?,
                   unanswered_questions_json = ?,
                   uploaded_files_json = ?,
                   screenshot_path = ?,
                   message = ?,
                   finished_at = ?
               WHERE id = ?""",
            (
                status,
                ats_detected,
                json.dumps(filled_fields or [], ensure_ascii=False),
                json.dumps(unanswered_questions or [], ensure_ascii=False),
                json.dumps(uploaded_files or [], ensure_ascii=False),
                screenshot_path,
                message[:1000],
                now,
                run_id,
            ),
        )
        conn.commit()


def get_apply_runs(job_id: int, limit: int = 10) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM apply_runs WHERE job_id = ? ORDER BY id DESC LIMIT ?",
            (job_id, limit),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        for col, key in (
            ("filled_fields_json", "filled_fields"),
            ("unanswered_questions_json", "unanswered_questions"),
            ("uploaded_files_json", "uploaded_files"),
        ):
            try:
                d[key] = json.loads(d.pop(col) or "[]")
            except Exception:
                d[key] = []
        out.append(d)
    return out
