"""Onboarding & document import helpers (CV & past cover letter ingestion).

Supports PDF, Markdown, and plain-text uploads with zero required cloud dependencies.
Strictly distinguishes writing-style preferences from factual claims: uploaded cover letters
are stored as style inspiration only, never treated as verified CV facts unless the user
explicitly confirms a strength item.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from src.cv import parse_cv

MAX_UPLOAD_BYTES = 8 * 1024 * 1024  # 8 MB

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
_URL_RE = re.compile(r"https?://[^\s,]+|linkedin\.com/in/[^\s,]+|github\.com/[^\s,]+", re.I)

_SECTION_MAP = {
    "contact": ("contact", "kontakt", "personal info", "personal details"),
    "profile": ("profile", "summary", "about", "berufsprofil", "profil", "kurzprofil", "objective"),
    "experience": ("experience", "work history", "employment", "berufserfahrung", "career"),
    "education": ("education", "ausbildung", "studium", "weiterbildung", "academic"),
    "skills": ("skills", "competenc", "tech stack", "technologies", "kenntnisse", "fähigkeiten", "expertise"),
    "languages": ("languages", "sprachen"),
}


def extract_pdf_text(data: bytes) -> str:
    """Extract plain text from PDF bytes using pypdf or pdftotext."""
    try:
        import io

        import pypdf  # type: ignore[import-not-found]
        reader = pypdf.PdfReader(io.BytesIO(data))
        text = "\n".join((p.extract_text() or "") for p in reader.pages).strip()
        if text:
            return text
    except Exception:
        pass

    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "upload.pdf"
            dst = Path(td) / "upload.txt"
            src.write_bytes(data)
            res = subprocess.run([pdftotext, "-layout", str(src), str(dst)], capture_output=True, timeout=20)
            if res.returncode == 0 and dst.exists():
                text = dst.read_text(encoding="utf-8", errors="replace").strip()
                if text:
                    return text

    raise ValueError(
        "Could not extract text from PDF. Install `pdftotext` (poppler-utils) or `pypdf`, "
        "or upload your CV as Markdown (.md) or plain text (.txt)."
    )


def extract_document_text(filename: str, data: bytes) -> str:
    """Extract UTF-8 text from an uploaded .md, .txt, or .pdf document."""
    if not data:
        raise ValueError("Uploaded file is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("Uploaded file exceeds the 8 MB limit.")
    ext = Path(filename or "").suffix.lower()
    if ext == ".pdf" or data[:5] == b"%PDF-":
        text = extract_pdf_text(data)
    elif ext in ("", ".md", ".markdown", ".txt", ".text"):
        text = data.decode("utf-8", errors="replace").strip()
    else:
        raise ValueError(f"Unsupported file format '{ext}'. Please upload PDF, Markdown (.md), or TXT (.txt).")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) < 20:
        raise ValueError("Uploaded document contains too little readable text.")
    return text


def _detect_section(line: str) -> str | None:
    cleaned = re.sub(r"^[#*\s:–—-]+|[#*\s:–—-]+$", "", line).lower()
    if not cleaned or len(cleaned) > 45:
        return None
    for key, aliases in _SECTION_MAP.items():
        if any(cleaned == a or cleaned.startswith(a + " ") for a in aliases):
            return key
    return None


def _is_already_structured(raw_text: str) -> bool:
    has_exp = bool(re.search(r"(?im)^##\s+.*(experience|berufserfahrung)", raw_text))
    has_role = bool(re.search(r"(?m)^###\s+.+\|", raw_text))
    return has_exp and has_role


def structure_cv_markdown(raw_text: str) -> dict:
    """Convert raw CV text into structured `master_resume.md` format for user review.

    If `raw_text` already follows the structured `master_resume.md` conventions, it is preserved
    verbatim and parsed for preview metrics.
    """
    raw_text = raw_text.replace("\r\n", "\n").strip()
    if _is_already_structured(raw_text):
        md = raw_text
    else:
        lines = [ln.rstrip() for ln in raw_text.splitlines()]
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        name = re.sub(r"^#+\s*", "", non_empty[0]) if non_empty else "Candidate Name"
        email_m = _EMAIL_RE.search(raw_text)
        phone_m = _PHONE_RE.search(raw_text)
        links = _URL_RE.findall(raw_text)[:2]

        buckets: dict[str, list[str]] = {
            "profile": [], "experience": [], "education": [], "skills": [], "languages": [],
        }
        cur: str | None = None
        for ln in lines[1:]:
            s = ln.strip()
            if not s:
                continue
            sec = _detect_section(s)
            if sec and sec != "contact":
                cur = sec
                continue
            if cur is None:
                if _EMAIL_RE.search(s) or _PHONE_RE.search(s) or _URL_RE.search(s):
                    continue
                buckets["profile"].append(s)
            else:
                buckets[cur].append(s)

        out = [f"# {name}", "", "## Contact Information", f"- **Name**: {name}"]
        if email_m:
            out.append(f"- **Email**: {email_m.group(0)}")
        if phone_m:
            out.append(f"- **Phone**: {phone_m.group(0).strip()}")
        for idx, link in enumerate(links):
            label = "LinkedIn" if "linkedin" in link.lower() else ("GitHub" if "github" in link.lower() else f"Link {idx + 1}")
            out.append(f"- **{label}**: {link}")

        out += ["", "## Professional Profile"]
        out.append(" ".join(buckets["profile"][:4]) or "Add a concise 2-3 sentence summary of your professional background.")

        out += ["", "## Experience"]
        if buckets["experience"]:
            date_re = re.compile(r"(\d{1,2}[./]\d{4}|\d{4})\s*[–-]\s*(\d{1,2}[./]\d{4}|\d{4}|present|heute|current|now)", re.I)
            current_open = False
            for ln in buckets["experience"]:
                is_bullet = bool(re.match(r"^[-*•▪]\s+", ln))
                if not is_bullet and (date_re.search(ln) or "|" in ln):
                    dm = date_re.search(ln)
                    if "|" in ln:
                        out.append(f"\n### {ln.lstrip('#').strip()}")
                    elif dm:
                        title_part = date_re.sub("", ln).strip(" ,|–—-")
                        out.append(f"\n### {title_part or 'Role'} | Employer | {dm.group(0)}")
                    else:
                        out.append(f"\n### {ln} | Employer | Dates")
                    current_open = True
                else:
                    if not current_open:
                        out.append("\n### Role Title | Employer | MM.YYYY – Present")
                        current_open = True
                    clean_b = re.sub(r"^[-*•▪]\s+", "", ln).strip()
                    if clean_b:
                        out.append(f"- {clean_b}")
        else:
            out += [
                "",
                "### Role Title | Company Name | 01.2023 – Present",
                "- **Key Impact**: Describe a concrete responsibility or achievement.",
            ]

        out += ["", "## Education"]
        if buckets["education"]:
            for ln in buckets["education"][:8]:
                clean_ed = re.sub(r"^[-*•▪]\s+", "", ln)
                out.append(f"- {clean_ed}")
        else:
            out.append("- **Degree** | University | YYYY")

        out += ["", "## Core Competencies"]
        if buckets["skills"]:
            out.append("\n### Core Skills")
            items = [re.sub(r"^[-*•▪]\s+", "", ln) for ln in buckets["skills"] if ln.strip()]
            out.append(", ".join(items))
        else:
            out += ["", "### Core Skills", "Skill 1, Skill 2, Skill 3"]

        out += ["", "## Languages"]
        if buckets["languages"]:
            for ln in buckets["languages"][:6]:
                clean_lg = re.sub(r"^[-*•▪]\s+", "", ln)
                out.append(f"- {clean_lg}")
        else:
            out.append("- **English**: Fluent")

        md = "\n".join(out).strip() + "\n"

    cv = parse_cv(md)
    warnings = []
    if not cv.experiences:
        warnings.append("No experience entries detected. Use '### Role | Company | MM.YYYY – Present' under ## Experience.")
    if not cv.skills:
        warnings.append("No skill groups detected. Add '### Group Name' blocks under ## Core Competencies.")
    if not cv.contact.get("name"):
        warnings.append("Add '- **Name**: Your Name' under ## Contact Information.")

    return {
        "markdown": md,
        "summary": {
            "name": cv.contact.get("name", ""),
            "email": cv.contact.get("email", ""),
            "experiences": len(cv.experiences),
            "bullets": sum(len(e.bullets) for e in cv.experiences),
            "skill_groups": len(cv.skills),
            "languages": len(cv.languages),
            "warnings": warnings,
        },
    }


def analyze_cover_letter_sample(raw_text: str, filename: str = "") -> dict:
    """Extract writing-style observations from a past cover letter.

    Strictly separates style guidance from factual claims: nothing extracted here is treated
    as verified CV evidence unless the user explicitly confirms it.
    """
    text = raw_text.replace("\r\n", "\n").strip()
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if len(p.strip()) > 20]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if len(s.strip()) > 10]
    word_count = len(re.findall(r"\b\w+\b", text))
    avg_sentence = round(word_count / max(1, len(sentences)), 1)

    style_notes: list[str] = []
    if avg_sentence <= 18:
        style_notes.append("Keep sentences crisp and direct (concise phrasing, avoiding long nested clauses).")
    elif avg_sentence >= 24:
        style_notes.append("Use structured, well-developed sentences that connect context to concrete impact.")
    else:
        style_notes.append("Balance concise statements with clear, specific project examples.")

    if len(paragraphs) <= 4:
        style_notes.append("Keep the letter compact (3–4 focused paragraphs).")
    else:
        style_notes.append("Use clear paragraph breaks separating motivation, core evidence, and closing.")

    if re.search(r"\b(ich|my|i've|i have|meine)\b", text, re.I):
        style_notes.append("Write in a confident, natural first-person voice.")

    excerpt = "\n\n".join(paragraphs[:4])[:1800] if paragraphs else text[:1800]
    return {
        "filename": filename or "uploaded_cover_letter",
        "word_count": word_count,
        "paragraph_count": len(paragraphs),
        "avg_sentence_words": avg_sentence,
        "style_notes": style_notes,
        "excerpt": excerpt,
        "disclaimer": (
            "Saved as writing-style inspiration only. Factual claims in future cover letters "
            "are always verified exclusively against your Master CV and confirmed memory."
        ),
    }
