"""Conservative removal of a job, its output folders and generated report entries."""

import os
import re
import secrets
import shutil
import sqlite3
import stat
from pathlib import Path

from src import db
from src.outdir import slugify

FILES = {
    "tailored_resume_md": "resume.md",
    "tailored_resume_pdf": "resume.pdf",
    "cover_letter_md": "cover_letter.md",
    "cover_letter_pdf": "cover_letter.pdf",
    "cover_analysis_path": "cover_letter_analysis.json",
    "resume_analysis_path": "resume_analysis.json",
}
LIMITATION = ("Unrecorded legacy folders, copies, backups and SQLite remnants are not erased; "
              "other processes and incidental references in free text are not covered.")


class UnsafeDeletion(ValueError):
    pass


def _recorded_path(value, root):
    path = Path(value)
    if ".." in path.parts:
        raise UnsafeDeletion("Recorded output path contains traversal; resolve it manually.")
    path = Path(os.path.abspath(path))
    if not path.is_relative_to(root) or path == root:
        raise UnsafeDeletion("Recorded output path is outside the output directory.")
    relative = path.relative_to(root)
    if len(relative.parts) != 2:
        raise UnsafeDeletion("Recorded output path is not in a job folder.")
    for candidate in (root / relative.parts[0], path):
        if candidate.is_symlink():
            raise UnsafeDeletion("Recorded output path contains a symlink.")
    return path


RANK_HEADER = "| # | Score | Grade | Company | Role | Location | Output | Resume check | Letter check | Top reason |\n"
RANK_RULE = "|---|---|---|---|---|---|---|---|---|---|\n"
FAILURES = "## Failures (retried on the next --hunt)\n"


def _report_changes(path, job):
    """Return edited bytes, or None, only for a fully recognizable generated report."""
    if path.is_symlink() or not path.is_file():
        raise UnsafeDeletion(f"Report {path.name} is not a regular file.")
    try:
        text = path.read_bytes().decode("utf-8")
    except UnicodeError as exc:
        raise UnsafeDeletion(f"Report {path.name} is not UTF-8.") from exc
    lines = text.splitlines(keepends=True)

    def unsafe():
        raise UnsafeDeletion(f"Cannot safely identify entries in report {path.name}; inspect it manually.")

    date_match = re.fullmatch(r"hunt_report_(\d{4}-\d{2}-\d{2})\.md", path.name)
    summary = re.fullmatch(r"Generated \d\d:\d\d · (\d+) job\(s\) from today · tailoring threshold \d+\n",
                           lines[2]) if len(lines) > 2 else None
    if (not date_match or len(lines) < 7 or
            lines[0] != f"# Hunt report — {date_match.group(1)}\n" or lines[1] != "\n" or
            not summary or
            lines[3] != "\n" or any(not line.endswith("\n") or "\r" in line for line in lines)):
        unsafe()
    headings = [(i, line) for i, line in enumerate(lines) if line.startswith("## ")]
    allowed = {"## Discovery\n", "## Ranked jobs\n", "## Ready to apply\n", FAILURES}
    if (not headings or any(line not in allowed for _, line in headings) or
            len({line for _, line in headings}) != len(headings)):
        unsafe()
    names = [line for _, line in headings]
    if (names.count("## Ranked jobs\n") != 1 or
            names != sorted(names, key=lambda x: ["## Discovery\n", "## Ranked jobs\n",
                                                  "## Ready to apply\n", FAILURES].index(x)) or
            headings[0][0] != 4):
        unsafe()
    sections = {name: (idx, headings[n + 1][0] if n + 1 < len(headings) else len(lines))
                for n, (idx, name) in enumerate(headings)}
    if "## Discovery\n" in sections:
        start, end = sections["## Discovery\n"]
        if (lines[start + 1:start + 4] != ["\n", "| Source | Found | Filtered | Duplicates | New | Errors |\n",
                                           "|---|---|---|---|---|---|\n"] or
                any(line != "\n" and not re.fullmatch(
                    r"\| [^|\n]+ \| \d+ \| \d+ \| \d+ \| \d+ \| \d+ \|\n", line)
                    for line in lines[start + 4:end])):
            unsafe()
    start, end = sections["## Ranked jobs\n"]
    if lines[start + 1:start + 4] != ["\n", RANK_HEADER, RANK_RULE]:
        unsafe()
    rows = {}
    remove = set()
    for i in range(start + 4, end):
        line = lines[i]
        if line == "\n":
            continue
        parts = re.split(r"(?<!\\)\|", line.rstrip("\n"))
        if len(parts) != 12 or parts[0] or parts[-1]:
            unsafe()
        fields = [part.strip() for part in parts[1:-1]]
        if not fields[0].isdigit() or int(fields[0]) in rows:
            unsafe()
        rows[int(fields[0])] = (i, fields)
    if int(summary.group(1)) != len(rows):
        unsafe()

    blocks = {}
    if "## Ready to apply\n" in sections:
        start, end = sections["## Ready to apply\n"]
        if start + 1 >= end or lines[start + 1] != "\n":
            unsafe()
        i = start + 2
        while i < end:
            if not lines[i].startswith("### ") or i + 2 >= end or lines[i + 1] != "\n":
                unsafe()
            match = re.fullmatch(r"- Files: `output/([a-z0-9_-]+)/` \(resume\.pdf, cover_letter\.pdf, "
                                 r"resume_analysis\.json, cover_letter_analysis\.json\)\n", lines[i + 2])
            if not match:
                unsafe()
            folder = match.group(1)
            if (i + 5 >= end or not re.fullmatch(r"- Resume verification: (?:—|✓|✗ review)\n", lines[i + 3]) or
                    not re.fullmatch(r"- Cover letter verification: (?:—|✓|✗ review)\n", lines[i + 4]) or
                    not lines[i + 5].startswith("- Posting: ")):
                unsafe()
            j = i + 6
            while j < end and not lines[j].startswith("### "):
                if lines[j] != "\n" and not lines[j].startswith(("- ✓ ", "- ✗ ")):
                    unsafe()
                j += 1
            if folder in blocks:
                unsafe()
            blocks[folder] = (i, j)
            i = j
    folders = [fields[6] for _, fields in rows.values() if fields[6]]
    if len(folders) != len(set(folders)) or set(folders) != set(blocks):
        unsafe()
    target = rows.get(job["id"])
    if target:
        row_index, fields = target
        escaped_company = job["company"].replace("|", "\\|").replace("\n", " ")
        escaped_title = job["title"].replace("|", "\\|").replace("\n", " ")
        role = fields[4]
        if fields[3] != escaped_company or not (role == escaped_title or
                (role.startswith("[" + escaped_title + "](") and role.endswith(")"))):
            unsafe()
        if fields[6]:
            expected = f"{slugify(job['company'])}_{slugify(job['title'])}"
            if fields[6] not in (expected, f"{job['id']}_{expected}"):
                unsafe()
            first, last = blocks[fields[6]]
            score = fields[1].removesuffix(" ⛔")
            score = "None" if score == "—" else score
            if lines[first] != f"### {job['company']} — {job['title']} ({score}/{fields[2]})\n":
                unsafe()
            remove.update(range(first, last))
        remove.add(row_index)
        lines[2] = lines[2][:summary.start(1)] + str(len(rows) - 1) + lines[2][summary.end(1):]
    if FAILURES in sections:
        start, end = sections[FAILURES]
        if start + 1 >= end or lines[start + 1] != "\n":
            unsafe()
        for i in range(start + 2, end):
            match = re.fullmatch(r"- job #(\d+) \[[^\]\n]+\]: [^\n]*\n", lines[i])
            if not match:
                unsafe()
            if int(match.group(1)) == job["id"]:
                remove.add(i)
    return "".join(line for i, line in enumerate(lines) if i not in remove).encode("utf-8") if remove else None


def _replace_report(path, data):
    """Replace rather than write in-place, preserving any other hard links."""
    temporary = path.parent / (".hunt-delete-" + secrets.token_hex(16))
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, stat.S_IMODE(path.stat().st_mode))
    try:
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), stat.S_IMODE(path.stat().st_mode))
            stream.write(data)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def delete(job_id: int, output_dir: Path) -> None:
    """Preflight ownership and reports, remove outputs, then delete history and job.

    Filesystem changes already made remain on failure; the DB stays for retry.
    The caller must prevent concurrent GUI generation.
    """
    root = Path(output_dir).absolute()
    if root.is_symlink():
        raise UnsafeDeletion("Output directory is a symlink.")
    root = root.resolve()
    with db.get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not job:
            raise LookupError("unknown job")
        legacy = f"{slugify(job['company'])}_{slugify(job['title'])}"
        current = f"{job_id}_{legacy}"
        folders = set()
        for column, filename in FILES.items():
            value = job[column]
            if not value:
                continue
            path = _recorded_path(value, root)
            folder = path.parent
            if path.name != filename or (folder.name not in (current, legacy)
                                         and not folder.name.startswith(f"{job_id}_")):
                raise UnsafeDeletion("Recorded file or folder ownership is ambiguous.")
            folders.add(folder)

        if root.exists():
            for entry in root.iterdir():
                if entry.name.startswith(f"{job_id}_"):
                    if entry.name != current and entry not in folders:
                        raise UnsafeDeletion("Unexpected ID-based folder; ownership is ambiguous.")
                    if entry.is_symlink() or not entry.is_dir():
                        raise UnsafeDeletion("ID-based output folder is not a real directory.")
                    folders.add(entry)

        for other in conn.execute("SELECT * FROM jobs WHERE id != ?", (job_id,)):
            other_legacy = f"{slugify(other['company'])}_{slugify(other['title'])}"
            if root / other_legacy in folders:
                raise UnsafeDeletion("Another job could use this legacy folder; ownership is ambiguous.")
            for column in FILES:
                if not other[column]:
                    continue
                p = Path(other[column])
                absolute = Path(os.path.abspath(p))
                resolved = absolute.resolve()
                if any(absolute.is_relative_to(folder) or resolved.is_relative_to(folder) for folder in folders):
                    raise UnsafeDeletion("Another job references this output folder; ownership is ambiguous.")

        reports = []
        if root.exists():
            for path in sorted(root.glob("hunt_report_*.md")):
                edited = _report_changes(path, job)
                if edited is not None:
                    reports.append((path, edited))
        for folder in folders:
            if folder.is_symlink():
                raise UnsafeDeletion("Output folder is a symlink.")
            if folder.exists() and not folder.is_dir():
                raise UnsafeDeletion("Output folder is not a directory.")
        if not shutil.rmtree.avoids_symlink_attacks:
            raise UnsafeDeletion("Safe symlink-resistant folder removal is unavailable.")
        for path, data in reports:
            _replace_report(path, data)
        for folder in sorted(folders):
            if folder.exists():
                shutil.rmtree(folder)
        conn.execute("DELETE FROM status_events WHERE job_id = ?", (job_id,))
        conn.execute("DELETE FROM job_links WHERE job_id = ?", (job_id,))
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))


def delete_many(job_ids: list[int], output_dir: Path) -> tuple[list[int], tuple[int, Exception] | None]:
    """Delete jobs one by one with the same checks as delete(); stop at the first failure.

    Returns (deleted_ids, failure) where failure is (job_id, error) or None. Jobs after the
    failure stay untouched; each job already deleted is gone for good, like a single delete.
    """
    deleted: list[int] = []
    for job_id in job_ids:
        try:
            delete(job_id, output_dir)
        except (LookupError, UnsafeDeletion, OSError, sqlite3.Error) as e:
            return deleted, (job_id, e)
        deleted.append(job_id)
    return deleted, None
