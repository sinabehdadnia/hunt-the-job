"""Output folder naming: one folder per job, collision-free."""

import re
from pathlib import Path


def slugify(text: str, width: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:width]


def job_output_dir(base: Path, job) -> Path:
    """`<id>_<company>_<title>` — the id keeps undisclosed-employer and same-title jobs apart.

    A folder already recorded in the DB for this job is reused ONLY inside `base` (so copying or
    moving the repository never writes back into an old directory outside `base`).
    """
    base_resolved = base.resolve()
    for col in ("tailored_resume_pdf", "cover_letter_pdf", "cover_analysis_path", "tailored_resume_md"):
        try:
            stored = job[col]
        except (KeyError, IndexError):
            stored = None
        if not stored:
            continue
        parent = Path(stored).parent
        try:
            if parent.exists() and parent.resolve().is_relative_to(base_resolved):
                return parent
        except OSError:
            pass
        relocated = base / parent.name
        if parent.name and parent.name not in (".", "..", "output") and relocated.exists():
            return relocated
    return base / f"{job['id']}_{slugify(job['company'])}_{slugify(job['title'])}"


_JOB_FILE_COLS = (
    "tailored_resume_md",
    "tailored_resume_pdf",
    "cover_letter_md",
    "cover_letter_pdf",
    "cover_analysis_path",
    "resume_analysis_path",
)


def sync_job_output_dir(base: Path, job_id: int) -> Path | None:
    """Rename a job's output folder inside `base` to match its updated company/title and rewrite DB file paths.

    Only operates on folders strictly inside `base`; safely skips if the target folder already exists.
    """
    from src import db

    job = db.get_job(job_id)
    if not job:
        return None
    base_resolved = base.resolve()
    desired = base_resolved / f"{job['id']}_{slugify(job['company'])}_{slugify(job['title'])}"

    current: Path | None = None
    for col in _JOB_FILE_COLS:
        stored = job[col]
        if not stored:
            continue
        parent = Path(stored).parent
        try:
            pres = parent.resolve()
            if pres != base_resolved and pres.is_dir() and pres.is_relative_to(base_resolved):
                current = pres
                break
        except OSError:
            pass
        if parent.name and parent.name not in (".", "..", "output"):
            candidate = (base_resolved / parent.name).resolve()
            if candidate != base_resolved and candidate.is_dir() and candidate.is_relative_to(base_resolved):
                current = candidate
                break

    if current is None:
        # Also catch an existing `<id>_*` folder inside `base` even if no paths were recorded yet
        matches = [
            p for p in base_resolved.glob(f"{job['id']}_*")
            if p.is_dir() and p.resolve() != base_resolved and p.resolve().is_relative_to(base_resolved)
        ]
        if len(matches) == 1:
            current = matches[0].resolve()

    if current is None or current == base_resolved or not current.is_dir():
        return None

    target = current
    if current != desired and not desired.exists():
        current.rename(desired)
        target = desired

    # Update all stored file paths in `jobs` and `apply_runs` to point inside `target`
    updates: dict[str, str] = {}
    for col in _JOB_FILE_COLS:
        stored = job[col]
        if not stored:
            continue
        fname = Path(stored).name
        new_path = target / fname
        if new_path.is_file() and str(new_path) != stored:
            updates[col] = str(new_path)

    with db.get_conn() as conn:
        if updates:
            clause = ", ".join(f"{col} = ?" for col in updates)
            conn.execute(f"UPDATE jobs SET {clause} WHERE id = ?", (*updates.values(), job_id))
        for r in conn.execute("SELECT id, screenshot_path FROM apply_runs WHERE job_id = ? AND screenshot_path IS NOT NULL", (job_id,)):
            new_shot = target / Path(r["screenshot_path"]).name
            if new_shot.is_file() and str(new_shot) != r["screenshot_path"]:
                conn.execute("UPDATE apply_runs SET screenshot_path = ? WHERE id = ?", (str(new_shot), r["id"]))
        conn.commit()
    return target
