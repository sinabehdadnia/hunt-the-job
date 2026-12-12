"""Optional Assisted & Automated Job Application Engine (100% opt-in, LLM-assisted, safety-first).

Three transparent modes chosen explicitly by the user:
  1. `dry_run`     — Inspects the application form headlessly, auto-opens an "Apply / Jetzt bewerben"
                     tab/button if needed, maps verified candidate profile & tailored documents,
                     optionally uses the user's chosen LLM to answer screening questions strictly
                     from verified CV/profile/memory facts, and saves a preview screenshot without
                     submitting anything.
  2. `guided`      — Opens a visible browser window, fills all verified & LLM-assisted fields safely
                     (text, email, tel, number, date, textarea, select, radio groups, and hidden
                     file dropzones), attaches tailored `resume.pdf` and `cover_letter.pdf`,
                     highlights any remaining required fields in amber, captures a screenshot, and
                     keeps the browser open so the user can review and click Submit manually.
  3. `auto_submit` — Explicit opt-in per job (`allow_submit=True`). Enforces a strict Pre-Flight
                     Safety Gate (verified tailored resume, no dealbreaker, no CAPTCHA/login wall,
                     zero unanswered required questions). If ANY safety check fails, automatically
                     downgrades to `blocked` and NEVER submits blindly.

All filled data comes strictly from `master_resume.md`, `preferences.yaml`, `strengths.yaml`,
confirmed `memory_items`, and verified job documents — zero fabricated answers, and legal/privacy
consent checkboxes always remain for explicit human confirmation.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import threading
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from src import config, db, llm, memory, netsafe, tailor
from src.cv import parse_cv
from src.outdir import job_output_dir
from src.strengths import load_strengths, strengths_section
from src.untrusted import with_rule, wrap

VALID_MODES = ("dry_run", "guided", "auto_submit")

_ATS_PATTERNS = (
    ("greenhouse", re.compile(r"greenhouse\.io|gh_jid=", re.I)),
    ("lever", re.compile(r"jobs\.lever\.co|lever\.co", re.I)),
    ("ashby", re.compile(r"ashbyhq\.com", re.I)),
    ("workable", re.compile(r"workable\.com", re.I)),
    ("personio", re.compile(r"personio\.(de|com)", re.I)),
    ("smartrecruiters", re.compile(r"smartrecruiters\.com", re.I)),
    ("recruitee", re.compile(r"recruitee\.com|/o/[a-z0-9-]+", re.I)),
    ("workday", re.compile(r"myworkdayjobs\.com", re.I)),
)

_MAJOR_BOARD_ATS = (
    ("linkedin", re.compile(r"(?:^|\.)linkedin\.com$", re.I)),
    ("indeed", re.compile(r"(?:^|\.)indeed\.[a-z.]+$", re.I)),
    ("glassdoor", re.compile(r"(?:^|\.)glassdoor\.[a-z.]+$", re.I)),
    ("stepstone", re.compile(r"(?:^|\.)stepstone\.[a-z.]+$", re.I)),
    ("xing", re.compile(r"(?:^|\.)xing\.com$", re.I)),
)

_BOARD_NAMES = {
    "linkedin": "LinkedIn",
    "indeed": "Indeed",
    "glassdoor": "Glassdoor",
    "stepstone": "StepStone",
    "xing": "Xing",
}

_CAPTCHA_RE = re.compile(r"recaptcha|hcaptcha|cf-turnstile|turnstile|g-recaptcha|captcha", re.I)
_LOGIN_WALL_RE = re.compile(r"sign in to apply|log in to apply|create an account to apply|please sign in", re.I)
_CONSENT_RE = re.compile(
    r"consent|agreement|privacy|datenschutz|einwillig|gdpr|dsgvo|terms|bedingungen|talent\s*pool|newsletter",
    re.I,
)
_APPLY_TAB_RE = re.compile(
    r"^\s*(?:apply(?:\s+now|\s+for\s+this\s+(?:job|role|position))?|bewerben|jetzt\s+bewerben|"
    r"bewerbung|online\s+bewerben|application(?:\s+form)?)\s*$",
    re.I,
)

FORM_LLM_SYSTEM = """You are a truthful, careful job application assistant filling out an employer's application form.
You ONLY answer questions that are directly supported by the CANDIDATE PROFILE, MASTER CV, CONFIRMED FACTS,
PREFERENCES, or TAILORED COVER LETTER provided below.

STRICT RULES:
1. NEVER invent, exaggerate, or guess facts, certifications, degrees, salaries, dates, or personal attributes not present in the candidate context.
2. Answer in the SAME language as the question (German question -> German answer, English question -> English answer).
3. For `type: "number"` fields (e.g., annual gross salary), return digits only (e.g. "75000") — no currency symbols or commas.
4. For `type: "date"` fields, return YYYY-MM-DD using Today's date + the candidate's notice period/availability if stated; otherwise set `needs_human: true` and `answer: null`.
5. For `type: "radio_group"`, `"checkbox_group"`, or `"select"`, `choice_label` (or `choice_labels` list for `checkbox_group`) MUST be copied VERBATIM from the provided `options` list. If none matches truthfully, set `choice_label: null` and `needs_human: true`.
6. For location choice questions (e.g. selecting an office), choose the office closest to the candidate's target locations / search area if clearly applicable; otherwise set `needs_human: true`.
7. For short motivation / open-text questions, write a concise 1–3 sentence grounded answer drawing from the tailored cover letter and CV.
8. NEVER answer legal/GDPR consent, demographic/EEO, disability, or unknown personal questions — always set `needs_human: true` for those.
9. Return VALID JSON ONLY in this exact schema:
{
  "answers": [
    {
      "id": "<exact field id>",
      "answer": "<string or null>",
      "choice_label": "<exact option string or null>",
      "confidence": "high" | "medium" | "low",
      "source": "<brief citation of which CV/profile/preference fact supports this>",
      "needs_human": true | false
    }
  ]
}
"""


def detect_ats(url: str | None) -> str:
    if not url:
        return "none"
    if url.strip().lower().startswith("mailto:"):
        return "email"
    host = (urlparse(url).hostname or "").lower()
    for name, pat in _MAJOR_BOARD_ATS:
        if pat.search(host):
            return name
    for name, pat in _ATS_PATTERNS:
        if pat.search(url):
            return name
    return "generic"


def resolve_candidate_profile(prefs: dict | None = None, resume_path: Path | None = None) -> dict:
    """Merge `preferences.apply` with verified contact details from `master_resume.md`."""
    prefs = prefs if prefs is not None else config.load_preferences()
    acfg = prefs.get("apply") or {}
    tcfg = prefs.get("tailoring") or {}
    pcfg = prefs.get("pdf") or {}
    comp = prefs.get("compensation") or {}

    rp = resume_path or config.RESUME_PATH
    contact: dict[str, str] = {}
    if rp.exists():
        try:
            contact = parse_cv(rp.read_text(encoding="utf-8")).contact
        except Exception:
            contact = {}

    full_name = (contact.get("name") or "").strip()
    parts = full_name.split()
    cv_first = parts[0] if parts else ""
    cv_last = " ".join(parts[1:]) if len(parts) > 1 else ""

    first_name = (acfg.get("first_name") or cv_first).strip()
    last_name = (acfg.get("last_name") or cv_last).strip()
    combined_name = f"{first_name} {last_name}".strip() or full_name

    def _norm_url(val: str) -> str:
        val = (val or "").strip()
        if val and not re.match(r"^https?://", val, re.I):
            return "https://" + val
        return val

    min_sal = comp.get("minimum_base_salary") or 0
    currency = comp.get("currency") or ""
    salary_text = f"{int(min_sal):,} {currency}".strip() if min_sal else ""
    salary_number = str(int(min_sal)) if min_sal else ""

    return {
        "first_name": first_name,
        "last_name": last_name,
        "full_name": combined_name,
        "email": (acfg.get("email") or contact.get("email") or "").strip(),
        "phone": (acfg.get("phone") or contact.get("phone") or "").strip(),
        "location": (acfg.get("location") or pcfg.get("location") or "").strip(),
        "linkedin_url": _norm_url(acfg.get("linkedin_url") or contact.get("linkedin") or ""),
        "github_url": _norm_url(acfg.get("github_url") or contact.get("github") or ""),
        "portfolio_url": _norm_url(acfg.get("portfolio_url") or contact.get("website") or contact.get("portfolio") or ""),
        "work_authorization": (acfg.get("work_authorization") or "").strip(),
        "requires_sponsorship": acfg.get("requires_sponsorship"),
        "notice_period": (acfg.get("notice_period") or tcfg.get("availability") or "").strip(),
        "salary_expectation": salary_text,
        "salary_number": salary_number,
        "photo_path": (acfg.get("photo_path") or "").strip(),
    }


def _resolve_output_file(path: str | None) -> Path | None:
    """Resolve a stored job document path, relocating `<old_root>/output/<job_dir>/<file>` if the repo moved."""
    if not path:
        return None
    raw = Path(path)
    root = Path(tailor.OUTPUT_DIR).resolve()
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
    return p if p.is_file() else None


def _markdown_to_plain(md: str) -> str:
    """Strip Markdown markers (**bold**, *italic*, # headings) so textareas receive clean plain prose."""
    text = (md or "").replace("\r\n", "\n")
    text = re.sub(r"(?m)^#{1,6}\s+", "", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"\1", text)
    text = re.sub(r"`([^`\n]+)`", r"\1", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def preflight_check(
    job_id: int,
    *,
    mode: str = "guided",
    target_url: str | None = None,
    ignore_verification: bool = False,
    prefs: dict | None = None,
    resume_path: Path | None = None,
) -> dict:
    """Evaluate readiness and safety checks before running auto-apply."""
    if mode not in VALID_MODES:
        raise ValueError(f"Invalid mode '{mode}'. Choose from: {', '.join(VALID_MODES)}")
    job = db.get_job(job_id)
    if not job:
        raise LookupError("unknown job")

    url = (target_url or job["url"] or "").strip()
    if not url:
        links = db.get_job_links(job_id)
        url = links[0]["url"] if links else ""

    ats = detect_ats(url)
    board_label = _BOARD_NAMES.get(ats, ats.title())
    profile = resolve_candidate_profile(prefs=prefs, resume_path=resume_path)

    resume_pdf = _resolve_output_file(job["tailored_resume_pdf"])
    cover_pdf = _resolve_output_file(job["cover_letter_pdf"])
    has_resume = bool(resume_pdf and resume_pdf.is_file())
    has_cover = bool(cover_pdf and cover_pdf.is_file())
    resume_verified = job["resume_verified"] == 1
    cover_verified = job["cover_verified"] == 1
    dealbreaker = bool(job["dealbreaker_triggered"])
    is_major_board = bool(url and netsafe.is_blocked_host(urlparse(url).hostname or ""))

    checks = [
        {"id": "url", "label": "Direct ATS / career URL" if is_major_board else "Application URL available",
         "ok": bool(url) and not is_major_board,
         "detail": (
             f"{board_label} requires logging in — paste the company's direct application URL (Greenhouse/Lever/Ashby/career page) to auto-fill, or apply in your browser."
             if is_major_board else (url or "No URL saved for this job")
         )},
        {"id": "profile", "label": "Name & email configured", "ok": bool(profile["full_name"] and profile["email"]),
         "detail": f"{profile['full_name']} <{profile['email']}>" if profile["email"] else "Complete your CV or Application Profile in Settings"},
        {"id": "resume", "label": "Tailored Resume PDF ready", "ok": has_resume,
         "detail": resume_pdf.name if has_resume else "Generate documents first"},
        {"id": "verified", "label": "Resume passed verification", "ok": resume_verified or ignore_verification,
         "detail": "Verified" if resume_verified else ("Override enabled" if ignore_verification else "Not verified yet")},
        {"id": "dealbreaker", "label": "No dealbreaker flagged", "ok": not dealbreaker,
         "detail": "Clear" if not dealbreaker else "Dealbreaker triggered on this role"},
    ]

    blocking: list[str] = []
    if not url:
        blocking.append("No application URL is saved for this job.")
    if is_major_board:
        blocking.append(
            f"This URL points to {board_label} (a login-walled job board). Paste the company's direct application link "
            "(e.g. Greenhouse, Lever, Ashby, Personio, or career page) into Application URL above to auto-fill, "
            "or open the posting in your browser and use the Download PDF / Copy Cover Letter buttons."
        )
    if not (profile["full_name"] and profile["email"]):
        blocking.append("Candidate name and email are required (configure in Setup & Settings).")
    if mode == "auto_submit":
        if not has_resume:
            blocking.append("Generate a tailored Resume PDF before using Full Auto-Submit.")
        if not (resume_verified or ignore_verification):
            blocking.append("Resume must pass verification before Full Auto-Submit.")
        if dealbreaker:
            blocking.append("Cannot auto-submit to a job with an active dealbreaker.")

    return {
        "job_id": job_id,
        "mode": mode,
        "target_url": url,
        "ats": ats,
        "is_major_board": is_major_board,
        "ready": bool(url and not is_major_board and profile["full_name"] and profile["email"]),
        "can_auto_submit": len(blocking) == 0,
        "has_resume_pdf": has_resume,
        "has_cover_pdf": has_cover,
        "resume_verified": resume_verified,
        "cover_verified": cover_verified,
        "profile": profile,
        "checks": checks,
        "blocking_reasons": blocking,
    }


def _coerce_for_input_type(value: str, field_type: str) -> str | None:
    """Format a verified value safely for HTML5 input types (number, date, etc.)."""
    ftype = (field_type or "text").lower()
    if ftype == "number":
        cleaned = re.sub(r"(?<=\d)[.,](?=\d{3}\b)", "", value)
        m = re.search(r"\d+(?:\.\d+)?", cleaned)
        return m.group(0) if m else None
    if ftype == "date":
        m = re.search(r"\d{4}-\d{2}-\d{2}", value)
        if m:
            return m.group(0)
        dm = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", value)
        if dm:
            return f"{int(dm.group(3)):04d}-{int(dm.group(2)):02d}-{int(dm.group(1)):02d}"
        low = value.lower()
        today = date.today()
        if re.search(r"\b(immediate|immediately|sofort|asap|now)\b", low):
            return today.isoformat()
        wm = re.search(r"(\d+)\s*(?:weeks?|wochen?)", low)
        if wm:
            return (today + timedelta(days=7 * int(wm.group(1)))).isoformat()
        mm = re.search(r"(\d+)\s*(?:months?|monat(?:e|en)?)", low)
        if mm:
            return (today + timedelta(days=30 * int(mm.group(1)))).isoformat()
        return None
    return value


def map_form_field(
    label: str,
    name: str,
    field_type: str,
    profile: dict,
    cover_text: str = "",
    accept: str = "",
) -> tuple[str | None, str]:
    """Deterministically map a standard form input to a verified candidate profile value.

    Returns `(value, field_key)` or `(None, 'unknown')` — never guesses or fabricates answers.
    """
    clean_label = re.sub(r"[\xa0\s*]+", " ", (label or "")).strip()
    sig = f"{clean_label} {name or ''}".lower().strip()
    ftype = (field_type or "text").lower()
    acc = (accept or "").lower()

    if ftype == "file":
        if re.search(r"\b(photo|foto|bild|portrait|avatar|picture|image)\b", sig) or (
            acc and "image/" in acc and "pdf" not in acc
        ):
            return ("__PHOTO__" if profile.get("photo_path") else None), "photo"
        if re.search(r"cover|letter|anschreiben|motivation", sig):
            return "__COVER_PDF__", "cover_pdf"
        if re.search(r"resume|cv|lebenslauf|curriculum", sig):
            return "__RESUME_PDF__", "resume_pdf"
        if re.search(r"zeugnis|certificate|diploma|transcript|referen|sonstig|weitere|other|additional", sig):
            return None, "other_attachment"
        return "__RESUME_PDF__", "resume_pdf"

    if ftype in ("checkbox", "radio", "radio_group"):
        return None, "choice"

    if ftype == "email" or re.search(r"\be-?mail\b", sig):
        return (profile.get("email") or None), "email"
    if ftype == "tel" or re.search(r"\b(phone|tel|mobile|telefon|telefonnummer|handy)\b", sig):
        return (profile.get("phone") or None), "phone"

    # Full name MUST be checked BEFORE first/last name ("Vor- und Nachname" contains "nachname"!)
    if re.search(
        r"vor-?\s*(?:und|&|/)\s*nachname|first\s*(?:and|&|/)\s*last\s*name|full[\s_-]*name|"
        r"your[\s_-]*name|candidate[\s_-]*name|complete[\s_-]*name|^name$",
        clean_label.lower(),
    ) or re.fullmatch(r"(?:candidate\.)?name|full_?name", (name or "").lower()):
        return (profile.get("full_name") or None), "full_name"

    if re.search(r"first[\s_-]*name|vorname|given[\s_-]*name", sig):
        return (profile.get("first_name") or None), "first_name"
    if re.search(r"last[\s_-]*name|nachname|family[\s_-]*name|surname", sig):
        return (profile.get("last_name") or None), "last_name"

    if re.search(r"linkedin", sig):
        return (profile.get("linkedin_url") or None), "linkedin_url"
    if re.search(r"github", sig):
        return (profile.get("github_url") or None), "github_url"
    if re.search(r"portfolio|website|personal[\s_-]*url|homepage", sig):
        return (profile.get("portfolio_url") or profile.get("github_url") or None), "portfolio_url"
    if re.search(r"\b(location|city|ort|wohnort|standort|address)\b", sig) and not re.search(r"e-?mail", sig):
        return (profile.get("location") or None), "location"
    if re.search(r"salary|compensation|gehalt|gehaltsvorstellung|vergütung|brutto", sig):
        raw = profile.get("salary_number") if ftype == "number" else profile.get("salary_expectation")
        val = _coerce_for_input_type(raw or "", ftype) if raw else None
        return val, "salary_expectation"
    if re.search(r"notice|availability|start[\s_-]*date|kündigungsfrist|eintritt|starten|verfügbar|frühestmöglich|when can you start", sig):
        raw = profile.get("notice_period") or ""
        val = _coerce_for_input_type(raw, ftype) if raw else None
        return val, "notice_period"
    if re.search(r"work[\s_-]*auth|authorized|eligible to work|arbeitserlaubnis", sig):
        return (profile.get("work_authorization") or None), "work_authorization"
    if re.search(r"sponsor|visa", sig):
        spon = profile.get("requires_sponsorship")
        if spon is not None:
            return ("Yes" if spon else "No"), "requires_sponsorship"
        return None, "requires_sponsorship"
    if ftype == "textarea" and re.search(r"cover[\s_-]*letter|anschreiben|motivation|additional|why|message", sig):
        return (cover_text[:4000] if cover_text else None), "cover_letter"

    return None, "unknown"


def solve_questions_with_llm(
    questions: list[dict],
    *,
    profile: dict,
    prefs: dict,
    job_title: str,
    job_company: str,
    cover_text: str = "",
    provider: str | None = None,
    model: str | None = None,
    resume_path: Path | None = None,
    log=print,
) -> dict[str, dict]:
    """Use the user's chosen LLM to answer custom screening/form questions strictly from verified candidate facts.

    Returns `{field_id: {answer, choice_label, confidence, source, needs_human}}`. Never raises on LLM outage.
    """
    if not questions:
        return {}
    rp = resume_path or config.RESUME_PATH
    cv_text = rp.read_text(encoding="utf-8") if rp.exists() else ""
    strengths_md = strengths_section(load_strengths())
    mem_md = ""
    with contextlib.suppress(Exception):
        q_blob = " ".join(f"{q.get('label', '')} {' '.join(q.get('options') or [])}" for q in questions)
        mem_md = memory.memory_facts_section(f"{job_title} {job_company} {q_blob}", top_k=6)

    prefs_summary = {
        "target_roles": prefs.get("target_roles") or [],
        "target_locations": prefs.get("target_locations") or [],
        "compensation": prefs.get("compensation") or {},
        "availability": (prefs.get("tailoring") or {}).get("availability") or profile.get("notice_period") or "",
        "work_authorization": profile.get("work_authorization") or "",
        "requires_sponsorship": profile.get("requires_sponsorship"),
    }

    user_prompt = (
        f"## TARGET APPLICATION\nRole: {job_title} at {job_company}\nToday's date: {date.today().isoformat()}\n\n"
        f"## CANDIDATE PROFILE & PREFERENCES\n{json.dumps(prefs_summary, ensure_ascii=False, indent=1)}\n\n"
        f"## MASTER CV (verified source of truth)\n{cv_text[:7000]}{strengths_md}{mem_md}\n\n"
        + (f"## TAILORED COVER LETTER FOR THIS ROLE\n{cover_text[:2500]}\n\n" if cover_text else "")
        + "## UNTRUSTED FORM QUESTIONS TO ANSWER\n"
        + wrap(json.dumps(questions, ensure_ascii=False, indent=1), tag="untrusted_form_fields")
        + "\n\nAnswer each field honestly from the candidate context above. Return JSON only."
    )

    try:
        with llm.provider_override(provider or None), llm.model_override(model or None), llm.local_server_session():
            if not llm.ensure_local_server(("analysis",), log=log):
                log("  AI assistant unavailable (LLM server not reachable) — using deterministic profile mapping only.")
                return {}
            log(f"  Asking AI ({llm.resolve_model('analysis')}) to answer {len(questions)} screening question(s)…")
            resp = llm.chat_json(
                with_rule(FORM_LLM_SYSTEM),
                user_prompt,
                task="analysis",
                temperature=0.1,
                reasoning="low",
                max_tokens=2000,
            )
    except Exception as e:
        log(f"  AI form-filling skipped ({str(e)[:120]}) — continuing with verified profile fields.")
        return {}

    out: dict[str, dict] = {}
    for item in (resp.get("answers") or []):
        if not isinstance(item, dict) or not item.get("id"):
            continue
        out[str(item["id"])] = {
            "answer": item.get("answer"),
            "choice_label": item.get("choice_label"),
            "choice_labels": item.get("choice_labels") if isinstance(item.get("choice_labels"), list) else [],
            "confidence": str(item.get("confidence") or "low").lower(),
            "source": str(item.get("source") or "").strip()[:180],
            "needs_human": bool(item.get("needs_human", False)),
        }
    return out


async def _maybe_open_apply_tab(page, log) -> bool:
    """If the page shows a job description tab with an 'Apply / Jetzt Bewerben' button, click it to reveal the form."""
    has_visible_inputs = await page.evaluate("""() => {
        const inputs = [...document.querySelectorAll('input[type="email"], input[type="text"], input[type="tel"], textarea')];
        return inputs.some(el => {
            const s = window.getComputedStyle(el);
            const r = el.getBoundingClientRect();
            return s.display !== 'none' && s.visibility !== 'hidden' && r.width > 10 && r.height > 10;
        });
    }""")
    if has_visible_inputs:
        return False

    candidates = page.locator("a, button, [role='tab']")
    count = min(await candidates.count(), 120)
    for i in range(count):
        el = candidates.nth(i)
        try:
            if not await el.is_visible():
                continue
            txt = (await el.inner_text() or "").strip()
            if txt and _APPLY_TAB_RE.match(txt):
                log(f"  Clicking '{txt}' to open application form…")
                await el.click(timeout=5000)
                try:
                    await page.wait_for_selector('input[type="email"], input[type="text"], textarea', state="visible", timeout=5000)
                except Exception:
                    await page.wait_for_timeout(1200)
                return True
        except Exception:
            continue
    return False


async def _dismiss_cookie_banner(page) -> None:
    """Politely dismiss common cookie banners so form fields underneath are clickable."""
    for sel in (
        'button:has-text("Alle akzeptieren")',
        'button:has-text("Accept all")',
        'button:has-text("Accept All")',
        'button:has-text("Akzeptieren")',
        'button:has-text("Agree")',
    ):
        try:
            btn = page.locator(sel).first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click(timeout=1500)
                await page.wait_for_timeout(300)
                return
        except Exception:
            continue


async def _collect_form_controls(page) -> list[dict]:
    """Collect visible form fields, grouping radio buttons and multi-option checkboxes into question controls."""
    return await page.evaluate("""() => {
        const out = [];
        const radioGroups = new Map();
        const checkboxGroups = new Map();
        const els = document.querySelectorAll('input, textarea, select');

        function clean(s) { return (s || '').replace(/\\s+/g, ' ').trim(); }

        function findQuestionHeading(el) {
            const fs = el.closest('fieldset, [role="radiogroup"], [role="group"]');
            if (fs) {
                const leg = fs.querySelector('legend, label, h3, h4, p');
                if (leg && !leg.contains(el)) return clean(leg.innerText);
            }
            let cur = el.parentElement;
            for (let depth = 0; depth < 6 && cur; depth++, cur = cur.parentElement) {
                const heading = cur.querySelector(':scope > label, :scope > legend, :scope > p, :scope > h3, :scope > h4');
                if (heading && !heading.contains(el)) {
                    const t = clean(heading.innerText);
                    if (t.length >= 4 && t.length <= 240) return t;
                }
            }
            return '';
        }

        els.forEach((el, idx) => {
            const style = window.getComputedStyle(el);
            const type = (el.getAttribute('type') || el.tagName.toLowerCase()).toLowerCase();
            if (type === 'hidden' || type === 'submit' || type === 'button' || type === 'reset' || type === 'search') return;
            const rect = el.getBoundingClientRect();
            const visible = style.display !== 'none' && style.visibility !== 'hidden' && (rect.width > 0 || rect.height > 0);
            if (type !== 'file' && !visible) return;
            if (el.disabled || el.readOnly) return;

            let label = '';
            if (el.id) {
                const lb = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
                if (lb) label = clean(lb.innerText);
            }
            if (!label && el.getAttribute('aria-labelledby')) {
                const ids = el.getAttribute('aria-labelledby').split(/\\s+/);
                label = clean(ids.map(id => { const n = document.getElementById(id); return n ? n.innerText : ''; }).join(' '));
            }
            if (!label && el.closest('label')) {
                label = clean(el.closest('label').innerText);
            }
            if (!label) {
                label = findQuestionHeading(el) || clean(el.getAttribute('aria-label')) || clean(el.getAttribute('placeholder'));
            }

            el.setAttribute('data-htj-idx', String(idx));
            const name = el.getAttribute('name') || el.id || '';
            const req = Boolean(el.required || el.getAttribute('aria-required') === 'true' || /\\*\\s*$/.test(label));

            if (type === 'radio' && name) {
                if (!radioGroups.has(name)) {
                    const qText = findQuestionHeading(el) || name;
                    const grp = {
                        id: 'rg_' + radioGroups.size,
                        idx,
                        tag: 'radio_group',
                        type: 'radio_group',
                        name,
                        label: qText.slice(0, 200),
                        required: req || /\\*\\s*$/.test(qText),
                        options: [],
                    };
                    radioGroups.set(name, grp);
                    out.push(grp);
                }
                const grp = radioGroups.get(name);
                grp.required = grp.required || req;
                grp.options.push({ idx, label: label || el.value || ('Option ' + (grp.options.length + 1)), value: el.value || '' });
                return;
            }

            // Group multi-choice checkboxes that share a question heading (e.g. preferred office locations)
            if (type === 'checkbox') {
                const qText = findQuestionHeading(el);
                const gKey = (name && name.replace(/\\.\\d+\\..*$/, '').replace(/\\[\\]$/, '')) || qText;
                if (qText && qText !== label && gKey && !/consent|agreement|datenschutz|privacy|gdpr/i.test(name + ' ' + label + ' ' + qText)) {
                    if (!checkboxGroups.has(gKey)) {
                        const grp = {
                            id: 'cg_' + checkboxGroups.size,
                            idx,
                            tag: 'checkbox_group',
                            type: 'checkbox_group',
                            name: gKey,
                            label: qText.slice(0, 200),
                            required: req || /\\*\\s*$/.test(qText),
                            options: [],
                        };
                        checkboxGroups.set(gKey, grp);
                        out.push(grp);
                    }
                    const grp = checkboxGroups.get(gKey);
                    grp.required = grp.required || req;
                    grp.options.push({ idx, label: label || el.value || ('Option ' + (grp.options.length + 1)), value: el.value || '' });
                    return;
                }
            }

            const options = el.tagName.toLowerCase() === 'select'
                ? [...el.options].map(o => clean(o.textContent)).filter(Boolean)
                : [];

            out.push({
                id: 'f_' + idx,
                idx,
                tag: el.tagName.toLowerCase(),
                type,
                name,
                accept: el.getAttribute('accept') || '',
                label: label.slice(0, 200),
                required: req,
                options,
            });
        });
        return out;
    }""")


def _match_option_text(wanted: str, options: list[str]) -> str | None:
    if not wanted or not options:
        return None
    w = wanted.strip().lower()
    for opt in options:
        if opt.strip().lower() == w:
            return opt
    for opt in options:
        if w in opt.strip().lower() or opt.strip().lower() in w:
            return opt
    return None


async def _execute_playwright_apply(
    *,
    url: str,
    mode: str,
    allow_submit: bool,
    use_llm: bool,
    provider: str | None,
    model: str | None,
    job_title: str,
    job_company: str,
    profile: dict,
    prefs: dict,
    resume_pdf: Path | None,
    cover_pdf: Path | None,
    cover_text: str,
    screenshot_file: Path | None,
    headless: bool,
    log,
) -> dict:
    from playwright.async_api import async_playwright

    filled: list[dict] = []
    unanswered: list[dict] = []
    uploaded: list[str] = []
    captcha_detected = False
    login_wall_detected = False
    submitted = False

    launch_headless = headless
    if not launch_headless and os.name != "nt" and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        log("  No desktop display detected — running form fill in headless preview mode.")
        launch_headless = True

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=launch_headless)
        try:
            ctx = await browser.new_context(viewport={"width": 1280, "height": 900})
            page = await ctx.new_page()
            log(f"  Opening application page: {url}")
            resp = await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            http_status = resp.status if resp else 200
            await page.wait_for_timeout(1000)
            await _dismiss_cookie_banner(page)
            await _maybe_open_apply_tab(page, log)

            # Pick the frame that actually holds the application form (supports Greenhouse/Personio/Ashby iframes!)
            target_frame = page.main_frame
            controls = await _collect_form_controls(target_frame)
            if not controls:
                for fr in page.frames:
                    if fr == page.main_frame:
                        continue
                    try:
                        fr_controls = await _collect_form_controls(fr)
                        if len(fr_controls) > len(controls):
                            controls = fr_controls
                            target_frame = fr
                    except Exception:
                        continue
                if target_frame != page.main_frame:
                    log(f"  Switched into embedded application iframe ({target_frame.url[:80]}).")

            html_content = await target_frame.content()
            body_text = (await target_frame.locator("body").inner_text())[:6000]

            if not controls and (http_status == 403 or re.search(r"access denied|403 forbidden|verify you are human", body_text, re.I)):
                if screenshot_file:
                    screenshot_file.parent.mkdir(parents=True, exist_ok=True)
                    with contextlib.suppress(Exception):
                        await page.screenshot(path=str(screenshot_file), full_page=True)
                return {
                    "status": "blocked",
                    "submitted": False,
                    "captcha_detected": True,
                    "login_wall_detected": False,
                    "filled_fields": [],
                    "unanswered_questions": [],
                    "uploaded_files": [],
                    "message": f"Site blocked automated browser access (HTTP {http_status} / WAF). Open the job posting in your normal browser and use your tailored PDFs.",
                }

            if _CAPTCHA_RE.search(html_content):
                captcha_detected = True
                log("  CAPTCHA script/widget detected — automatic submission will pause safely.")
            if _LOGIN_WALL_RE.search(body_text):
                login_wall_detected = True
                log("  Login wall detected — pausing safely for human sign-in.")

            log(f"  Detected {len(controls)} form field(s) on the page.")

            # Layer 1: Deterministic verified profile & document mapping
            pending_for_llm: list[dict] = []
            ctrl_by_id: dict[str, dict] = {}
            for ctrl in controls:
                ctrl_by_id[ctrl["id"]] = ctrl
                fname = ctrl["label"] or ctrl["name"] or f"Field #{ctrl['idx']}"
                sig = f"{ctrl['label']} {ctrl['name']}".lower()

                # Legal/privacy consents ALWAYS stay for explicit human confirmation
                if ctrl["type"] == "checkbox" and _CONSENT_RE.search(sig):
                    if ctrl["required"]:
                        unanswered.append({"field": fname, "reason": "Legal / privacy consent — confirm manually"})
                    continue

                val, key = map_form_field(
                    ctrl["label"], ctrl["name"], ctrl["type"], profile, cover_text, accept=ctrl.get("accept", "")
                )

                if ctrl["type"] == "file":
                    sel = f'[data-htj-idx="{ctrl["idx"]}"]'
                    if key == "photo":
                        fpath = Path(profile["photo_path"]) if profile.get("photo_path") else None
                        if fpath and fpath.is_file():
                            if mode != "dry_run":
                                try:
                                    await target_frame.locator(sel).set_input_files(str(fpath), timeout=5000)
                                except Exception as e:
                                    unanswered.append({"field": fname, "reason": f"Could not attach photo: {str(e)[:120]}"})
                                    continue
                            uploaded.append(f"{fname}: {fpath.name}")
                            filled.append({"field": fname, "mapped_to": "photo", "value": fpath.name, "source": "Profile photo"})
                        elif ctrl["required"]:
                            unanswered.append({"field": fname, "reason": "Photo upload required — attach manually"})
                        continue
                    if key == "other_attachment":
                        continue
                    fpath = cover_pdf if val == "__COVER_PDF__" else resume_pdf
                    if fpath and fpath.is_file():
                        if mode != "dry_run":
                            try:
                                await target_frame.locator(sel).set_input_files(str(fpath), timeout=5000)
                            except Exception as e:
                                log(f"  Skipped file field '{fname}': {str(e)[:100]}")
                                unanswered.append({"field": fname, "reason": f"Could not attach file: {str(e)[:120]}"})
                                continue
                        uploaded.append(f"{fname}: {fpath.name}")
                        filled.append({"field": fname, "mapped_to": key, "value": fpath.name, "source": "Tailored PDF"})
                    elif ctrl["required"]:
                        unanswered.append({"field": fname, "reason": "Required PDF not generated yet"})
                    continue

                if val:
                    sel = f'[data-htj-idx="{ctrl["idx"]}"]'
                    if mode != "dry_run":
                        try:
                            loc = target_frame.locator(sel)
                            if ctrl["tag"] == "select":
                                matched = _match_option_text(val, ctrl.get("options") or [])
                                if matched:
                                    await loc.select_option(label=matched, timeout=4000)
                                else:
                                    raise ValueError(f"option '{val}' not in select")
                            else:
                                await loc.fill(val, timeout=4000)
                        except Exception as e:
                            log(f"  Could not auto-fill '{fname}': {str(e)[:100]}")
                            unanswered.append({"field": fname, "reason": f"Manual input needed ({str(e).splitlines()[0][:100]})"})
                            continue
                    filled.append({"field": fname, "mapped_to": key, "value": val[:120], "source": "Verified CV / Profile"})
                else:
                    # Queue unmapped text/number/date/textarea/select/radio_group/checkbox_group for grounded LLM solving
                    if use_llm and ctrl["type"] in ("text", "textarea", "number", "date", "select", "radio_group", "checkbox_group"):
                        opts = (
                            [o["label"] for o in ctrl["options"]]
                            if ctrl["type"] in ("radio_group", "checkbox_group")
                            else (ctrl.get("options") or [])
                        )
                        pending_for_llm.append({
                            "id": ctrl["id"],
                            "label": fname,
                            "type": ctrl["type"],
                            "required": ctrl["required"],
                            "options": opts[:20],
                        })
                    elif ctrl["required"]:
                        unanswered.append({"field": fname, "reason": "Requires manual answer (not in verified profile)"})

            # Layer 2: Grounded LLM assistance for custom screening questions (using user's selected provider)
            if pending_for_llm:
                llm_answers = await asyncio.to_thread(
                    solve_questions_with_llm,
                    pending_for_llm,
                    profile=profile,
                    prefs=prefs,
                    job_title=job_title,
                    job_company=job_company,
                    cover_text=cover_text,
                    provider=provider,
                    model=model,
                    log=log,
                )
                for q in pending_for_llm:
                    ctrl = ctrl_by_id[q["id"]]
                    fname = q["label"]
                    ans = llm_answers.get(q["id"])
                    if not ans or ans.get("needs_human") or ans.get("confidence") == "low":
                        if ctrl["required"]:
                            why = (ans or {}).get("source") or "Requires manual answer (not verified in CV/profile)"
                            unanswered.append({"field": fname, "reason": why})
                        continue

                    if ctrl["type"] in ("radio_group", "checkbox_group"):
                        raw_choices = list(ans.get("choice_labels") or [])
                        if not raw_choices:
                            single = ans.get("choice_label") or ans.get("answer") or ""
                            if single:
                                raw_choices = [str(single)]
                        opt_labels = [o["label"] for o in ctrl["options"]]
                        picked = []
                        for ch in raw_choices:
                            m = _match_option_text(str(ch), opt_labels)
                            if m and m not in picked:
                                picked.append(m)
                            if ctrl["type"] == "radio_group" and picked:
                                break
                        if not picked:
                            if ctrl["required"]:
                                unanswered.append({"field": fname, "reason": "No matching option found — select manually"})
                            continue
                        for matched in picked:
                            opt_obj = next(o for o in ctrl["options"] if o["label"] == matched)
                            if mode != "dry_run":
                                try:
                                    await target_frame.locator(f'[data-htj-idx="{opt_obj["idx"]}"]').check(force=True, timeout=4000)
                                except Exception:
                                    with contextlib.suppress(Exception):
                                        await target_frame.locator(f'[data-htj-idx="{opt_obj["idx"]}"]').click(force=True, timeout=4000)
                        filled.append({
                            "field": fname,
                            "mapped_to": "ai_assisted",
                            "value": ", ".join(picked)[:120],
                            "source": f"AI ({ans.get('confidence', 'medium')}): {ans.get('source') or 'CV/Preferences'}",
                        })
                    elif ctrl["tag"] == "select":
                        choice = ans.get("choice_label") or ans.get("answer") or ""
                        matched = _match_option_text(str(choice), ctrl.get("options") or [])
                        if not matched:
                            if ctrl["required"]:
                                unanswered.append({"field": fname, "reason": "No matching dropdown option — select manually"})
                            continue
                        if mode != "dry_run":
                            try:
                                await target_frame.locator(f'[data-htj-idx="{ctrl["idx"]}"]').select_option(label=matched, timeout=4000)
                            except Exception as e:
                                unanswered.append({"field": fname, "reason": f"Could not select '{matched}': {str(e)[:80]}"})
                                continue
                        filled.append({
                            "field": fname,
                            "mapped_to": "ai_assisted",
                            "value": matched[:120],
                            "source": f"AI ({ans.get('confidence', 'medium')}): {ans.get('source') or 'CV/Preferences'}",
                        })
                    else:
                        raw_val = str(ans.get("answer") or "").strip()
                        coerced = _coerce_for_input_type(raw_val, ctrl["type"]) if raw_val else None
                        if not coerced:
                            if ctrl["required"]:
                                unanswered.append({"field": fname, "reason": "AI could not format a valid value — fill manually"})
                            continue
                        if mode != "dry_run":
                            try:
                                await target_frame.locator(f'[data-htj-idx="{ctrl["idx"]}"]').fill(coerced, timeout=4000)
                            except Exception as e:
                                unanswered.append({"field": fname, "reason": f"Manual input needed: {str(e).splitlines()[0][:90]}"})
                                continue
                        filled.append({
                            "field": fname,
                            "mapped_to": "ai_assisted",
                            "value": coerced[:120],
                            "source": f"AI ({ans.get('confidence', 'medium')}): {ans.get('source') or 'CV/Preferences'}",
                        })

            # Highlight any still-empty required inputs in amber so the user spots them immediately
            if mode == "guided" and not launch_headless:
                with contextlib.suppress(Exception):
                    await target_frame.evaluate("""() => {
                        document.querySelectorAll('[data-htj-idx]').forEach(el => {
                            if (el.required && !el.value && el.type !== 'file' && el.type !== 'radio' && el.type !== 'checkbox') {
                                el.style.outline = '2px solid #f59e0b';
                                el.style.outlineOffset = '2px';
                            }
                        });
                    }""")

            if screenshot_file:
                screenshot_file.parent.mkdir(parents=True, exist_ok=True)
                with contextlib.suppress(Exception):
                    await page.screenshot(path=str(screenshot_file), full_page=True)

            if mode == "auto_submit":
                if not allow_submit:
                    status = "blocked"
                    msg = "Auto-submit requires explicit opt-in confirmation."
                elif captcha_detected:
                    status = "blocked"
                    msg = "Paused safely: CAPTCHA detected on the application form."
                elif login_wall_detected:
                    status = "blocked"
                    msg = "Paused safely: site requires signing in to apply."
                elif unanswered:
                    status = "blocked"
                    msg = f"Paused safely: {len(unanswered)} required question(s) need your manual answer."
                else:
                    submit_btn = target_frame.locator(
                        'button[type="submit"], input[type="submit"], '
                        'button:has-text("Submit Application"), button:has-text("Submit"), '
                        'button:has-text("Bewerbung absenden"), button:has-text("Absenden"), '
                        'button:has-text("Senden"), button:has-text("Apply Now")'
                    ).first
                    if await submit_btn.count() == 0:
                        status = "blocked"
                        msg = "Paused safely: could not locate a clear Submit button."
                    else:
                        await submit_btn.click()
                        await page.wait_for_timeout(1200)
                        if screenshot_file:
                            with contextlib.suppress(Exception):
                                await page.screenshot(path=str(screenshot_file), full_page=True)
                        submitted = True
                        status = "submitted"
                        msg = f"Application submitted ({len(filled)} field(s) filled, {len(uploaded)} file(s) attached)."
            elif mode == "dry_run":
                if login_wall_detected:
                    status = "blocked"
                    msg = "Dry-run detected a login wall — apply directly in your browser."
                else:
                    note = " (CAPTCHA present — use Guided Auto-Fill)" if captcha_detected else ""
                    status = "dry_run_ok"
                    msg = f"Dry-run complete: mapped {len(filled)} field(s), {len(unanswered)} question(s) need manual input{note}."
            else:
                status = "ready_for_review"
                msg = (
                    f"Guided fill complete ({len(filled)} field(s) filled, {len(uploaded)} file(s) attached, "
                    f"{len(unanswered)} manual question(s)). Review the form and click Submit when ready."
                )
                if not launch_headless:
                    log("  Browser left open for your review — complete any highlighted fields, click Submit, and close the browser (or click Cancel) when done.")
                    closed = asyncio.Event()
                    page.on("close", lambda *_: closed.set())
                    ctx.on("close", lambda *_: closed.set())
                    browser.on("disconnected", lambda *_: closed.set())
                    deadline = time.monotonic() + 600
                    tid = threading.get_ident()
                    while time.monotonic() < deadline:
                        if closed.is_set() or page.is_closed() or not browser.is_connected():
                            log("  Browser closed — guided review finished.")
                            break
                        if tid in llm._cancelled:
                            log("  Cancelled by user — closing review browser.")
                            raise llm.Cancelled("stopped by the user")
                        try:
                            await asyncio.wait_for(closed.wait(), timeout=0.5)
                        except TimeoutError:
                            continue
                    else:
                        log("  Guided review window timed out after 10 minutes; closing browser.")

            return {
                "status": status,
                "submitted": submitted,
                "captcha_detected": captcha_detected,
                "login_wall_detected": login_wall_detected,
                "filled_fields": filled,
                "unanswered_questions": unanswered,
                "uploaded_files": uploaded,
                "message": msg,
            }
        finally:
            with contextlib.suppress(Exception):
                await browser.close()


def run_auto_apply(
    job_id: int,
    *,
    mode: str = "dry_run",
    target_url: str | None = None,
    allow_submit: bool = False,
    ignore_verification: bool = False,
    allow_private: bool = False,
    use_llm: bool = True,
    provider: str | None = None,
    model: str | None = None,
    headless: bool | None = None,
    log=print,
) -> dict:
    """Execute an opt-in, LLM-assisted application run (`dry_run`, `guided`, or `auto_submit`)."""
    prefs = config.load_preferences()
    check = preflight_check(
        job_id,
        mode=mode,
        target_url=target_url,
        ignore_verification=ignore_verification,
        prefs=prefs,
    )
    url = check["target_url"]
    ats = check["ats"]

    if not url:
        raise ValueError("No application URL is saved for this job.")
    if check.get("is_major_board"):
        raise ValueError(check["blocking_reasons"][0])
    if mode == "auto_submit" and not allow_submit:
        raise ValueError("Full Auto-Submit is opt-in: pass allow_submit=True to confirm.")
    if mode == "auto_submit" and check["blocking_reasons"]:
        raise ValueError("Pre-flight check failed: " + "; ".join(check["blocking_reasons"]))

    if ats != "email":
        netsafe.check_url(url, allow_private=allow_private)

    job = db.get_job(job_id)
    run_id = db.create_apply_run(job_id, mode, url, ats_detected=ats)

    if ats == "email":
        msg = f"Direct email target detected ({url}). Use 'Draft Recruiter Email' and attach your tailored PDFs."
        db.finish_apply_run(run_id, status="ready_for_review", message=msg)
        return {"run_id": run_id, "job_id": job_id, "mode": mode, "ats": ats, "status": "ready_for_review",
                "filled_fields": [], "unanswered_questions": [], "uploaded_files": [], "message": msg}

    resume_pdf = _resolve_output_file(job["tailored_resume_pdf"])
    cover_pdf = _resolve_output_file(job["cover_letter_pdf"])
    cover_md = _resolve_output_file(job["cover_letter_md"])
    cover_text = _markdown_to_plain(cover_md.read_text(encoding="utf-8")) if (cover_md and cover_md.is_file()) else ""

    out_dir = job_output_dir(tailor.OUTPUT_DIR, job)
    shot_path = out_dir / ("apply_submitted.png" if mode == "auto_submit" else "apply_preview.png")
    use_headless = True if headless is None else headless

    try:
        res = asyncio.run(
            _execute_playwright_apply(
                url=url,
                mode=mode,
                allow_submit=allow_submit,
                use_llm=use_llm,
                provider=provider,
                model=model,
                job_title=job["title"],
                job_company=job["company"],
                profile=check["profile"],
                prefs=prefs,
                resume_pdf=resume_pdf,
                cover_pdf=cover_pdf,
                cover_text=cover_text,
                screenshot_file=shot_path,
                headless=use_headless,
                log=log,
            )
        )
    except llm.Cancelled:
        db.finish_apply_run(run_id, status="blocked", message="Stopped by user.")
        raise
    except Exception as e:
        err_msg = f"Auto-apply failed: {str(e)[:400]}"
        db.finish_apply_run(run_id, status="failed", message=err_msg)
        raise RuntimeError(err_msg) from e

    db.finish_apply_run(
        run_id,
        status=res["status"],
        ats_detected=ats,
        filled_fields=res["filled_fields"],
        unanswered_questions=res["unanswered_questions"],
        uploaded_files=res["uploaded_files"],
        screenshot_path=str(shot_path) if shot_path.is_file() else None,
        message=res["message"],
    )

    if res["submitted"]:
        db.update_status(job_id, "applied", note=f"Auto-applied via {ats} ({len(res['filled_fields'])} fields)")
    elif res["status"] == "ready_for_review":
        db.add_note(job_id, f"Guided auto-fill completed ({len(res['filled_fields'])} fields) — ready for review")

    return {
        "run_id": run_id,
        "job_id": job_id,
        "mode": mode,
        "ats": ats,
        **res,
        "screenshot": str(shot_path) if shot_path.is_file() else None,
    }
