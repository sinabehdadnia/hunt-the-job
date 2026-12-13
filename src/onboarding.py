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
    """Extract complete text from PDF bytes using PyMuPDF (best for multi-column/tables/fonts),
    falling back to `pdftotext` (poppler) and `pypdf`."""
    try:
        import pymupdf  # type: ignore[import-not-found]

        pages: list[str] = []
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            for page in doc:
                # Extract text blocks to preserve multi-column paragraphs without interleaving columns
                blocks = page.get_text("blocks")
                text_blocks = [
                    str(b[4]).strip()
                    for b in blocks
                    if len(b) >= 5 and str(b[4]).strip() and (len(b) < 7 or b[6] == 0)
                ]
                page_txt = "\n\n".join(text_blocks).strip() or page.get_text("text").strip()
                if page_txt:
                    pages.append(page_txt)
        text = "\n\n".join(pages).strip()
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

    try:
        import io

        import pypdf  # type: ignore[import-not-found]
        reader = pypdf.PdfReader(io.BytesIO(data))
        text = "\n\n".join((p.extract_text() or "").strip() for p in reader.pages).strip()
        if text:
            return text
    except Exception:
        pass

    raise ValueError(
        "Could not extract text from PDF. If this is a scanned image PDF, paste your CV text directly."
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


_PLACEHOLDER_RE = re.compile(r"\|\s*(?:Employer|Company Name)\s*\||###\s*Role Title\b|Skill 1,\s*Skill 2", re.I)


def _is_already_structured(raw_text: str) -> bool:
    if _PLACEHOLDER_RE.search(raw_text):
        return False
    has_exp = bool(re.search(r"(?im)^##\s+.*(experience|berufserfahrung)", raw_text))
    has_role = bool(re.search(r"(?m)^###\s+.+\|.+\|", raw_text))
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
        "method": "heuristic",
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


_CV_FORMAT_SYSTEM = """You convert a candidate's raw resume/CV text into clean, structured Markdown for Hunt the Job.

STRICT RULES:
1. NEVER invent, embellish, or fabricate any job, employer, date, metric, skill, degree, or contact detail.
2. Preserve EVERY SINGLE job, internship, company name, date range, achievement, skill, education entry, and language from EVERY page of the input — do not skip, omit, or merge any employer.
3. Output ONLY the Markdown document — no commentary, no code fences.
4. Use this exact section structure:

# <Full Name>

## Contact Information
- **Name**: <Full Name>
- **Email**: <email if present>
- **Phone**: <phone if present>
- **LinkedIn**: <url if present>
- **GitHub**: <url if present>

## Professional Profile
<2-4 sentence summary based strictly on the resume>

## Experience

### <Role Title> | <Company Name> | <MM.YYYY – MM.YYYY or MM.YYYY – Present>
- **<Short Topic>**: <Faithful bullet describing real work/impact>

## Education
- **<Degree>** | <Institution> | <Years>

## Core Competencies

### <Skill Group Name>
Skill 1, Skill 2, Skill 3

## Languages
- **<Language>**: <Proficiency>
"""


def structure_cv_with_llm(
    raw_text: str,
    *,
    provider: str | None = None,
    model: str | None = None,
    force: bool = False,
    preserve_raw_on_fallback: bool = True,
) -> dict:
    """Use the configured LLM to convert raw PDF/pasted CV text into structured `master_resume.md`.

    When `force=True` (explicit 'Format CV with AI' click), always invokes the LLM instead of
    short-circuiting. When the LLM is unreachable and `preserve_raw_on_fallback=True`, returns
    the unmangled raw text instead of overwriting it with placeholder 'Employer' headings.
    """
    cleaned = raw_text.replace("\r\n", "\n").strip()
    if not force and _is_already_structured(cleaned):
        res = structure_cv_markdown(cleaned)
        res["method"] = "already_structured"
        return res

    from src import llm

    llm_error = None
    try:
        with llm.provider_override(provider or None), llm.model_override(model or None), llm.local_server_session():
            if not llm.ensure_local_server(("analysis",), log=lambda _m: None):
                raise llm.ProviderError("Local LLM server is not reachable or no model is configured.")
            out = llm.chat_text(
                _CV_FORMAT_SYSTEM,
                f"Convert this raw resume text into the exact structured Markdown format:\n\n{cleaned[:32000]}",
                task="analysis",
                temperature=0.0,
                max_tokens=8192,
            )
        md = re.sub(r"^```(?:markdown|md)?\s*\n?", "", out.strip(), flags=re.I)
        md = re.sub(r"\n?```\s*$", "", md).strip() + "\n"
        cv = parse_cv(md)
        if cv.experiences or cv.skills:
            warnings = []
            if not cv.experiences:
                warnings.append("No experience entries detected — check '### Role | Company | Dates' headings.")
            if not cv.skills:
                warnings.append("No skill groups detected — check '### Group' headings under ## Core Competencies.")
            return {
                "markdown": md,
                "method": "llm",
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
        llm_error = "LLM output did not contain recognizable experience or skill sections."
    except Exception as e:
        llm_error = str(e)[:200]

    if preserve_raw_on_fallback:
        cv = parse_cv(cleaned)
        return {
            "markdown": cleaned + "\n",
            "method": "raw",
            "llm_error": llm_error,
            "summary": {
                "name": cv.contact.get("name", ""),
                "email": cv.contact.get("email", ""),
                "experiences": len(cv.experiences),
                "bullets": sum(len(e.bullets) for e in cv.experiences),
                "skill_groups": len(cv.skills),
                "languages": len(cv.languages),
                "warnings": [f"AI formatting did not run ({llm_error}). Connect an AI provider in Step 3 and click Format CV with AI."],
            },
        }

    fallback = structure_cv_markdown(cleaned)
    fallback["llm_error"] = llm_error
    return fallback


_CURRENCY_ALIASES = {
    "€": "EUR", "eur": "EUR", "euro": "EUR", "euros": "EUR",
    "$": "USD", "usd": "USD", "us$": "USD", "dollar": "USD", "dollars": "USD",
    "£": "GBP", "gbp": "GBP", "pound": "GBP", "pounds": "GBP",
    "chf": "CHF", "cad": "CAD", "aud": "AUD", "sek": "SEK", "nok": "NOK", "dkk": "DKK", "pln": "PLN", "jpy": "JPY",
}


def _split_flexible_list(items: list[str] | str | None, *, split_commas: bool = True) -> list[str]:
    raw_list = [items] if isinstance(items, str) else list(items or [])
    out: list[str] = []
    seen: set[str] = set()
    sep_re = re.compile(r"[,;\n]+") if split_commas else re.compile(r"[;\n]+")
    for entry in raw_list:
        for part in sep_re.split(str(entry or "")):
            clean = part.strip(" \t•-*")
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                out.append(clean)
    return out


def normalize_preferences_flexible(prefs: dict) -> dict:
    """Deterministic cleanup for flexible user-typed preferences (works even offline)."""
    data = dict(prefs or {})
    if "target_roles" in data:
        data["target_roles"] = _split_flexible_list(data.get("target_roles"), split_commas=True)
    if "target_locations" in data:
        # Keep city+state like "Austin, TX" intact unless separated by semicolons/newlines
        data["target_locations"] = _split_flexible_list(data.get("target_locations"), split_commas=False)
    if "dealbreakers" in data:
        data["dealbreakers"] = _split_flexible_list(data.get("dealbreakers"), split_commas=False)

    comp = dict(data.get("compensation") or {})
    raw_cur = str(comp.get("currency") or "USD").strip()
    comp["currency"] = _CURRENCY_ALIASES.get(raw_cur.lower(), raw_cur.upper()[:10] or "USD")
    data["compensation"] = comp

    disc = dict(data.get("discovery") or {})
    if data.get("target_roles") and not disc.get("queries"):
        disc["queries"] = list(data["target_roles"][:5])
    if data.get("target_locations"):
        locs = [loc for loc in data["target_locations"] if "remote" not in loc.lower()]
        if locs and not disc.get("locations"):
            disc["locations"] = locs[:5]
    if "remote_eligible_regions" in disc:
        disc["remote_eligible_regions"] = [
            r.lower() for r in _split_flexible_list(disc.get("remote_eligible_regions"), split_commas=True)
        ]
    data["discovery"] = disc
    return data


_PREFS_NORM_SYSTEM = """You clean and normalize user-entered job search preferences into consistent, well-formatted JSON.

STRICT RULES:
1. Fix obvious typos, capitalization, and formatting in role titles, city/region names, currency codes (ISO 4217 like USD/EUR/GBP/CHF), and region terms.
2. NEVER invent dealbreakers or change the user's intent, target roles, or target locations.
3. Derive helpful lowercase `region_terms` (including English + local spelling, e.g. ["munich", "münchen", "bavaria"] or ["austin", "texas"]), `remote_eligible_regions` (lowercase), `discovery_locations` (clean city names without "Remote"), and `role_keywords` (lowercase keywords for experience matching) from the user's input.
4. Return ONLY valid JSON with these keys:
{
  "target_roles": ["..."],
  "target_locations": ["..."],
  "currency": "EUR",
  "region_label": "...",
  "region_terms": ["..."],
  "discovery_locations": ["..."],
  "remote_eligible_regions": ["..."],
  "experience_field": "...",
  "role_keywords": ["..."]
}"""


def normalize_preferences_with_llm(
    prefs: dict,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> tuple[dict, bool]:
    """Clean user preferences deterministically, then polish with LLM if reachable.

    Returns `(normalized_prefs, used_llm)`. Never raises if offline — falls back to deterministic cleanup.
    """
    cleaned = normalize_preferences_flexible(prefs)
    from src import llm

    try:
        with llm.provider_override(provider or None), llm.model_override(model or None):
            # Only run LLM normalization if a cloud provider is configured or local server is ALREADY running
            # (so saving preferences never blocks for 60s starting a cold local model).
            llm_cfg = cleaned.get("llm") or {}
            prov = llm.configured_provider("evaluation", llm_cfg)
            if prov in llm.LOCAL_PROVIDERS and not llm.check_local(("evaluation",)):
                return cleaned, False
            snapshot = {
                "target_roles": cleaned.get("target_roles") or [],
                "target_locations": cleaned.get("target_locations") or [],
                "currency": (cleaned.get("compensation") or {}).get("currency", "USD"),
                "region_label": (cleaned.get("discovery") or {}).get("region_label", ""),
                "remote_eligible_regions": (cleaned.get("discovery") or {}).get("remote_eligible_regions") or [],
                "experience_field": (cleaned.get("evaluation") or {}).get("experience_field", ""),
            }
            if not snapshot["target_roles"] and not snapshot["target_locations"]:
                return cleaned, False
            import json

            out = llm.chat_json(
                _PREFS_NORM_SYSTEM,
                f"Normalize these user preferences:\n{json.dumps(snapshot, ensure_ascii=False)}",
                task="evaluation",
                temperature=0.0,
                retries=1,
                max_tokens=1024,
            )
        if isinstance(out, dict):
            if isinstance(out.get("target_roles"), list) and out["target_roles"]:
                cleaned["target_roles"] = [str(x).strip() for x in out["target_roles"] if str(x).strip()]
            if isinstance(out.get("target_locations"), list) and out["target_locations"]:
                cleaned["target_locations"] = [str(x).strip() for x in out["target_locations"] if str(x).strip()]
            if isinstance(out.get("currency"), str) and out["currency"].strip():
                cleaned.setdefault("compensation", {})["currency"] = out["currency"].strip().upper()[:10]
            disc = cleaned.setdefault("discovery", {})
            if isinstance(out.get("region_label"), str) and out["region_label"].strip():
                disc["region_label"] = out["region_label"].strip()
            if isinstance(out.get("region_terms"), list) and out["region_terms"]:
                disc["region_terms"] = [str(x).strip().lower() for x in out["region_terms"] if str(x).strip()]
            if isinstance(out.get("discovery_locations"), list) and out["discovery_locations"]:
                disc["locations"] = [str(x).strip() for x in out["discovery_locations"] if str(x).strip()]
            if isinstance(out.get("remote_eligible_regions"), list) and out["remote_eligible_regions"]:
                disc["remote_eligible_regions"] = [
                    str(x).strip().lower() for x in out["remote_eligible_regions"] if str(x).strip()
                ]
            if cleaned.get("target_roles"):
                disc["queries"] = list(cleaned["target_roles"][:5])
            ev = cleaned.setdefault("evaluation", {})
            if isinstance(out.get("experience_field"), str) and out["experience_field"].strip():
                ev["experience_field"] = out["experience_field"].strip()
            if isinstance(out.get("role_keywords"), list) and out["role_keywords"]:
                ev["role_keywords"] = [str(x).strip().lower() for x in out["role_keywords"] if str(x).strip()]
            return cleaned, True
    except Exception:
        pass
    return cleaned, False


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
