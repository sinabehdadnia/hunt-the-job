"""
Resume & Cover Letter Tailor

Resume: structurally safe (src/resume_builder.py) — the model only ranks / rephrases CV building blocks, the document is
assembled from the parsed master CV, verified, and trimmed to `tailoring.max_resume_pages`.
Cover letter: staged and verified (src/letter.py).
Only facts from data/master_resume.md are used — never fabricated experience.

Per-application hints (GUI / DB columns cv_hints, letter_hints) steer emphasis; see src/hints.py.
"""

import contextlib
import json
from datetime import UTC, datetime
from pathlib import Path

import yaml

from src import llm as llm_client
from src import memory, resume_builder
from src.cv import parse_cv
from src.db import get_job, get_tailorable_jobs, update_tailoring
from src.hints import clean_hint
from src.letter import analyze_job, generate_cover_letter
from src.normalize import title_has_url
from src.outdir import job_output_dir
from src.pdf_engine import pdf_page_count, render_cover_pdf, render_resume_pdf
from src.strengths import load_strengths

RESUME_PATH = Path(__file__).parent.parent / "data" / "master_resume.md"
PREFS_PATH = Path(__file__).parent.parent / "data" / "preferences.yaml"
OUTPUT_DIR = Path(__file__).parent.parent / "output"
DEFAULT_THRESHOLD = 75


def output_language(prefs: dict, detected: str) -> str:
    """tailoring.output_language: 'auto' (default) follows the posting; 'de' / 'en' forces a language."""
    forced = str((prefs.get("tailoring") or {}).get("output_language", "auto")).strip().lower()
    return forced if forced in ("de", "en") else (detected if detected in ("de", "en") else "de")


def tailor_job(job_id: int, company: str, title: str, raw_text: str, log=print, job=None, hints: dict | None = None,
               make_resume: bool = True, make_letter: bool = True) -> dict:
    """Generate tailored resume + grounded cover letter for a single job.

    `hints` = {"cv": ..., "letter": ...} (the user's guidance for this application); without it the hints stored on the
    job row are used. `make_resume` / `make_letter` allow generating only one document; the other keeps its old output."""
    if title_has_url(title):
        raise ValueError("The job title contains a URL; correct the title before generating documents.")
    resume = RESUME_PATH.read_text()
    cv = parse_cv(resume)
    prefs = yaml.safe_load(PREFS_PATH.read_text()) or {}
    tcfg = prefs.get("tailoring") or {}
    job = job or get_job(job_id) or {"id": job_id, "company": company, "title": title}
    out_dir = job_output_dir(OUTPUT_DIR, job)
    out_dir.mkdir(parents=True, exist_ok=True)
    if hints is None:
        keys = job.keys() if hasattr(job, "keys") else []
        hints = {"cv": job["cv_hints"] if "cv_hints" in keys else None,
                 "letter": job["letter_hints"] if "letter_hints" in keys else None}
    cv_hint, letter_hint = clean_hint(hints.get("cv")), clean_hint(hints.get("letter"))

    log(f"  ✍️  Tailoring: {title} @ {company}")
    if cv_hint or letter_hint:
        log("     💡 using your hints for " + " and ".join(
            n for n, h in (("the CV", cv_hint), ("the cover letter", letter_hint)) if h))
    log("     🔎 analysing the posting…")
    analysis = analyze_job(title, company, raw_text)
    lang = output_language(prefs, analysis["language"])
    analysis["language"] = lang

    resume_md_path = resume_pdf_path = resume_analysis_path = None
    resume_ok = pages = None

    if make_resume:
        # --- Tailored Resume (select / rephrase / verify / assemble / fit to the page limit) ---
        log("     📝 building resume from CV blocks…")
        content, audit = resume_builder.build_content(cv, analysis, raw_text, company, lang, prefs, log=log, hint=cv_hint)
        resume_pdf_path = out_dir / "resume.pdf"
        sender_name = (cv.contact or {}).get("name", "")
        resume_title = f"{title} — {sender_name}" if sender_name else title
        max_pages = int(tcfg.get("max_resume_pages", 2))

        def count_pages(md: str) -> int:
            render_resume_pdf(md, resume_pdf_path, title=resume_title, lang=lang)
            return pdf_page_count(resume_pdf_path)

        try:
            tailored_resume_md, pages, dropped = resume_builder.trim_to_pages(cv, content, raw_text, max_pages, count_pages)
            log(f"     📄 Resume PDF: {resume_pdf_path} ({pages} page(s), limit {max_pages}"
                f"{', dropped ' + str(len(dropped)) + ' low-relevance bullet(s)' if dropped else ''})")
        except Exception as e:
            log(f"     ⚠️  PDF generation failed: {e}")
            tailored_resume_md, pages, dropped = resume_builder.assemble_markdown(cv, content, raw_text), None, []
            resume_pdf_path = None
        resume_md_path = out_dir / "resume.md"
        resume_md_path.write_text(tailored_resume_md)
        resume_ok = resume_builder.resume_verified(content, audit, cv, tailored_resume_md)
        page_limit_ok = pages is not None and pages <= max_pages
        if pages is not None and not page_limit_ok:
            log(f"     ⚠️  resume still has {pages} pages (limit {max_pages}) — only must-keep bullets remain")
        resume_analysis_path = out_dir / "resume_analysis.json"
        resume_analysis_path.write_text(json.dumps({
            "job": {"id": job_id, "title": title, "company": company},
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "resume_verified": resume_ok, "pages": pages, "max_pages": max_pages, "page_limit_ok": page_limit_ok,
            "dropped_bullets": dropped,
            "summary_origin": content.summary_origin,
            "bullet_origin": content.origin, "relevance": {k: round(v, 1) for k, v in content.relevance.items()},
            **audit,
        }, ensure_ascii=False, indent=2))
        log(f"     {'✅' if resume_ok else '⚠️ '} resume verification "
            f"{'passed' if resume_ok else 'did NOT pass — review ' + resume_analysis_path.name}")

    # --- Cover Letter ---
    cover_md_path = cover_pdf_path = analysis_path = None
    letter = None
    if make_letter and tcfg.get("include_cover_letter", True):
        mem_facts = ""
        mem_styles = ""
        with contextlib.suppress(Exception):
            mem_facts = memory.memory_facts_section(raw_text)
            mem_styles = memory.style_samples_block(raw_text)
        letter = generate_cover_letter(title, company, raw_text, resume, prefs, analysis=analysis, log=log,
                                       strengths=load_strengths(), hint=letter_hint,
                                       memory_facts=mem_facts, style_samples=mem_styles)
        cover_md_path = out_dir / "cover_letter.md"
        cover_md_path.write_text(letter.markdown)

        analysis_path = out_dir / "cover_letter_analysis.json"
        analysis_path.write_text(json.dumps({
            "job": {"id": job_id, "title": title, "company": company},
            "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "models": {t: llm_client.resolve_model(t) for t in ("analysis", "tailoring")},
            "hints": {"cv": cv_hint or None, "letter": letter_hint or None},
            "hint_terms_not_in_cv": letter.hint_terms,
            "verification_passed": letter.passed,
            "remaining_problems": letter.problems,
            "subject": letter.subject,
            "analysis": letter.analysis,
            "evidence_map": letter.evidence,
            "verification_history": letter.history,
        }, ensure_ascii=False, indent=2))

        cover_pdf_path = out_dir / "cover_letter.pdf"
        try:
            render_cover_pdf(letter.markdown, cover_pdf_path, title=letter.subject, lang=lang)
            log(f"     📄 Cover Letter PDF: {cover_pdf_path}")
        except Exception as e:
            log(f"     ⚠️  Cover letter PDF failed: {e}")
            cover_pdf_path = None
        if letter.hint_terms:
            log(f"     ℹ️  your hint names {', '.join(letter.hint_terms)} (not in your CV): "
                "the letter presents it as your experience")
        log(f"     {'✅' if letter.passed else '⚠️ '} cover letter verification "
            f"{'passed' if letter.passed else 'did NOT pass — review ' + analysis_path.name}")

    update_tailoring(
        job_id=job_id,
        resume_md=str(resume_md_path) if resume_md_path else None,
        resume_pdf=(str(resume_pdf_path) if resume_pdf_path else "") if make_resume else None,
        cover_md=str(cover_md_path) if cover_md_path else None,
        cover_pdf=(str(cover_pdf_path) if cover_pdf_path else "") if letter else None,
        cover_verified=letter.passed if letter else None,
        cover_analysis_path=str(analysis_path) if analysis_path else None,
        resume_verified=resume_ok,
        resume_analysis_path=str(resume_analysis_path) if resume_analysis_path else None,
    )

    return {
        "resume_md": str(resume_md_path) if resume_md_path else None,
        "resume_pdf": str(resume_pdf_path) if resume_pdf_path else None,
        "cover_md": str(cover_md_path) if cover_md_path else None,
        "cover_pdf": str(cover_pdf_path) if cover_pdf_path else None,
        "analysis_json": str(analysis_path) if analysis_path else None,
        "resume_analysis_json": str(resume_analysis_path) if resume_analysis_path else None,
        "verified": letter.passed if letter else None,
        "resume_verified": resume_ok,
        "resume_pages": pages,
        "hint_terms": letter.hint_terms if letter else [],
        "out_dir": str(out_dir),
    }


def tailoring_threshold(prefs: dict | None = None) -> int:
    prefs = prefs if prefs is not None else (yaml.safe_load(PREFS_PATH.read_text()) or {})
    return int((prefs.get("tailoring") or {}).get("threshold_score", DEFAULT_THRESHOLD))


def run_tailoring_pass(force: bool = False, min_score: int | None = None, log=print) -> list[dict]:
    """Tailor evaluated jobs (score >= tailoring.threshold_score, no dealbreaker).

    Without `force` only jobs that were never tailored are processed, so existing (possibly hand-edited) output is
    left alone; `force` regenerates already tailored jobs as well. Applied/interviewing/… jobs are never touched.
    """
    min_score = tailoring_threshold() if min_score is None else min_score
    jobs = get_tailorable_jobs(force=force, min_score=min_score)
    if not jobs:
        log(f"  ℹ️  No jobs ready for tailoring (need score >= {min_score}, no dealbreaker, not tailored yet). "
            "Use --force to regenerate existing output.")
        return []

    results = []
    for job in jobs:
        try:
            results.append(tailor_job(job["id"], job["company"], job["title"], job["raw_text"], log=log, job=job))
        except Exception as e:
            log(f"  ❌ Tailoring failed for job {job['id']}: {e}")

    return results
