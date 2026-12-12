"""
One-command pipeline: discover → evaluate → tailor → ranked digest.

Resumable and idempotent: every stage works off DB status ('discovered' → 'evaluated' → 'tailored'), so a re-run
skips finished jobs and retries the ones that failed (e.g. an LLM timeout). Per-job failures never stop the run.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import yaml

from src import tailor
from src.db import approve_job, get_jobs_for_report, get_tailorable_jobs, get_unevaluated_jobs
from src.discovery import run_discovery
from src.evaluator import SIGNAL_PREFIX, evaluate_pending

PREFS_PATH = Path(__file__).parent.parent / "data" / "preferences.yaml"


def _local_midnight_utc() -> str:
    midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")


def _first_sentence(text: str, width: int = 150) -> str:
    text = " ".join((text or "").split())
    cut = text.split(". ")[0].rstrip(".") + ("." if ". " in text else "")
    return cut if len(cut) <= width else cut[: width - 1] + "…"


def summarize_job(job) -> dict:
    """Flatten a DB row into what the terminal table and the Markdown digest show."""
    pros = json.loads(job["pros"]) if job["pros"] else []
    cons = json.loads(job["cons"]) if job["cons"] else []
    organic = [p for p in pros if not p.startswith(SIGNAL_PREFIX)]
    if (job["dealbreaker_triggered"] or (job["fit_score"] or 0) < 60) and cons:
        reason = cons[0]
    else:
        signals = [p.removeprefix(SIGNAL_PREFIX).lstrip(": ") for p in pros if p.startswith(SIGNAL_PREFIX)]
        reason = (f"⭐ {signals[0]}" if signals else "") or (organic[0] if organic else "") or _first_sentence(
            job["match_summary"] or "")
    pdf = job["tailored_resume_pdf"] or job["cover_letter_pdf"]
    return {
        "id": job["id"], "score": job["fit_score"], "grade": job["grade"] or "—", "company": job["company"],
        "title": job["title"], "location": job["location"] or "", "source": job["source"] or "",
        "url": job["url"] or "", "status": job["status"], "dealbreaker": bool(job["dealbreaker_triggered"]),
        "folder": Path(pdf).parent.name if pdf else "", "reason": reason, "pros": pros[:3], "cons": cons[:3],
        "cover_verified": job["cover_verified"], "resume_verified": job["resume_verified"],
    }


def verified_mark(v) -> str:
    return "—" if v is None else ("✓" if v else "✗ review")


def write_report(rows: list[dict], disc: dict, failures: list[dict], min_score: int, out_dir: Path) -> Path:
    today = datetime.now().strftime("%Y-%m-%d")
    path = out_dir / f"hunt_report_{today}.md"
    out_dir.mkdir(parents=True, exist_ok=True)
    esc = lambda t: str(t).replace("|", "\\|").replace("\n", " ")  # noqa: E731
    lines = [f"# Hunt report — {today}", "",
             f"Generated {datetime.now().strftime('%H:%M')} · {len(rows)} job(s) from today · "
             f"tailoring threshold {min_score}", ""]
    if disc and disc.get("stats"):
        lines += ["## Discovery", "", "| Source | Found | Filtered | Duplicates | New | Errors |", "|---|---|---|---|---|---|"]
        for name, st in disc["stats"].items():
            lines.append(f"| {name} | {st.found} | {st.filtered} | {st.duplicates} | {st.new} | {st.errors} |")
        lines.append("")
    lines += ["## Ranked jobs", "",
              "| # | Score | Grade | Company | Role | Location | Output | Resume check | Letter check | Top reason |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        score = "—" if r["score"] is None else r["score"]
        flag = " ⛔" if r["dealbreaker"] else ""
        title = f"[{esc(r['title'])}]({r['url']})" if r["url"] else esc(r["title"])
        lines.append(f"| {r['id']} | {score}{flag} | {r['grade']} | {esc(r['company'])} | {title} | {esc(r['location'])[:40]} "
                     f"| {esc(r['folder'])} | {verified_mark(r['resume_verified']) if r['folder'] else ''} "
                     f"| {verified_mark(r['cover_verified']) if r['folder'] else ''} | {esc(r['reason'])} |")
    tailored = [r for r in rows if r["folder"]]
    if tailored:
        lines += ["", "## Ready to apply", ""]
        for r in tailored:
            lines += [f"### {r['company']} — {r['title']} ({r['score']}/{r['grade']})", "",
                      f"- Files: `output/{r['folder']}/` (resume.pdf, cover_letter.pdf, resume_analysis.json, "
                      "cover_letter_analysis.json)",
                      f"- Resume verification: {verified_mark(r['resume_verified'])}",
                      f"- Cover letter verification: {verified_mark(r['cover_verified'])}",
                      f"- Posting: {r['url'] or 'n/a'}"]
            lines += [f"- ✓ {p}" for p in r["pros"]] + [f"- ✗ {c}" for c in r["cons"]] + [""]
    if failures:
        lines += ["", "## Failures (retried on the next --hunt)", ""]
        lines += [f"- job #{f['job_id']} [{f['stage']}]: {f['error']}" for f in failures]
    path.write_text("\n".join(lines) + "\n")
    return path


def run_hunt(sources: list[str] | None = None, limit: int | None = None, min_score: int | None = None,
             tailor_docs: bool = True, workers: int | None = None, log=print,
             query: str | None = None, location: str | None = None,
             auto_approve: bool | None = None) -> dict:
    prefs = yaml.safe_load(PREFS_PATH.read_text()) or {}
    hcfg = prefs.get("hunt") or {}
    # --min-score → hunt.min_score → tailoring.threshold_score
    min_score = min_score if min_score is not None else hcfg.get("min_score", tailor.tailoring_threshold(prefs))
    workers = max(1, workers or hcfg.get("workers", 1))
    if auto_approve is None:
        auto_approve = hcfg.get("auto_approve", tailor_docs)
    failures: list[dict] = []

    log("\n[1/3] Discovery (into Inbox)")
    disc = run_discovery(sources=sources, query=query, location=location, limit=limit, log=log)

    log("\n[2/3] Evaluation")
    pending = get_unevaluated_jobs(force=False)
    eval_results: list[dict] = []
    if pending:
        eval_results, eval_failures = evaluate_pending(pending, prefilter=True, workers=workers, log=log)
        failures += eval_failures
    else:
        log("  ℹ️  Nothing to evaluate.")

    if auto_approve:
        approved = 0
        for res in eval_results:
            ev = res.get("evaluation")
            if ev and not ev.dealbreaker_detected and ev.fit_score >= min_score:
                approve_job(res["job_id"])
                approved += 1
        if approved:
            log(f"  ✅ Auto-approved {approved} qualifying job(s) (score ≥ {min_score}) from Inbox to Pipeline.")

    tailored: list[dict] = []
    if tailor_docs:
        log(f"\n[3/3] Tailoring (score ≥ {min_score}, no dealbreaker)")
        todo = get_tailorable_jobs(force=False, min_score=min_score)

        def one(job):
            try:
                tailored.append({"job_id": job["id"], **tailor.tailor_job(
                    job["id"], job["company"], job["title"], job["raw_text"], log=log)})
            except Exception as e:
                failures.append({"job_id": job["id"], "stage": "tailoring", "error": str(e)[:300]})
                log(f"  ❌ Tailoring failed for #{job['id']}: {str(e)[:200]}")

        if not todo:
            log("  ℹ️  No evaluated jobs waiting for tailoring.")
        elif workers > 1:
            with ThreadPoolExecutor(workers) as pool:
                list(pool.map(one, todo))
        else:
            for job in todo:
                one(job)
    else:
        log("\n[3/3] Tailoring skipped (--no-tailor)")

    touched = [*disc["new_ids"], *(j["id"] for j in pending), *(t["job_id"] for t in tailored)]
    rows = [summarize_job(j) for j in get_jobs_for_report(_local_midnight_utc(), touched)]
    report = write_report(rows, disc, failures, min_score, tailor.OUTPUT_DIR)
    return {"rows": rows, "report": report, "failures": failures, "discovery": disc,
            "tailored": tailored, "min_score": min_score}
