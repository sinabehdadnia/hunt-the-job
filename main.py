"""
Hunt-the-Job CLI — CareerOS-optimized local pipeline runner.

Usage:
  python main.py --run-all
  python main.py --hunt [--limit N] [--sources S ...] [--min-score 75] [--no-tailor] [--workers N]
                                               # discover → evaluate → tailor → ranked digest, in one go
  python main.py --search [--query "Software Engineer" --location Remote --limit 20 --sources ats_boards remotive]
  python main.py --discover <URL> [--title "Role" --company "Co." --location "City"]   # one job link: title/company/location/description are read from the page
  python main.py --gui [--port 8765] [--no-browser]  # local web GUI: paste a posting + hints for CV / cover letter, generate, review
  python main.py --paste [--go] [--url <URL>] [--title/--company/--location ...]
                                               # paste a job description (Ctrl-D to finish); title/company are detected
  python main.py --clipboard [--go] [--url <URL>]
                                               # same, from the clipboard; --go also evaluates + tailors it right away
  python main.py --add-text posting.txt --title "Role" --company "Co." [--url <label>] [--location "Remote"]
                                               # import a posting you copied (also from LinkedIn/Indeed/Glassdoor; '-' = stdin)
  python main.py --add-samples
  python main.py --evaluate [--force]          # --force re-scores jobs after rubric changes
  python main.py --tailor [--force]            # tailors evaluated jobs; --force regenerates (and overwrites) existing output
  python main.py --status
  python main.py --track <ID> <STATUS> [--note "text"]   # applied|interviewing|offer|rejected|withdrawn|skipped
  python main.py --history <ID>
  python main.py --outreach <ID> [--kind initial|followup|thankyou] [--contact "Name"] [--email addr]
  python main.py --followups [--days 7]
"""

import argparse
import json
import sys
from pathlib import Path

from rich import box
from rich.table import Table

from src.ui import console, esc, log

# ─────────────────────────── Sample job data ───────────────────────────────

SAMPLE_JOBS = [
    {
        "title": "Senior Software Engineer – Backend & Cloud",
        "company": "Acme Cloud Systems",
        "location": "Remote (Hybrid optional)",
        "url": None,
        "source": "sample",
        "raw_text": """
We are looking for a Senior Software Engineer to join our core platform team.

Your responsibilities:
- Design and maintain scalable backend services and APIs in Python and TypeScript
- Build automated CI/CD workflows, container builds, and deployment pipelines
- Collaborate with product and design teams in an agile environment
- Improve observability, reliability, and developer tooling across services

Your profile:
- 3+ years of software engineering experience
- Strong proficiency in Python, SQL, and modern web APIs
- Experience with Docker, automated testing, and cloud infrastructure
- Clear written and verbal communication skills

We offer:
- Compensation: 95,000–120,000 USD/year
- Flexible remote work policy
- Learning budget and collaborative team culture
        """,
    },
    {
        "title": "Mobile iOS Developer (On-Site Only)",
        "company": "MobileFirst Corp",
        "location": "San Francisco, CA (5 days on-site, no remote)",
        "url": None,
        "source": "sample",
        "raw_text": """
We are looking for a Senior iOS developer to join our office full-time, on-site.

Your responsibilities:
- Build and maintain native iOS applications in Swift/SwiftUI
- Collaborate with designers and backend teams
- Code reviews and mentoring of junior developers
- App Store submission and release management

Your profile:
- 5+ years of iOS / Swift development
- Strong knowledge of UIKit and SwiftUI
- Experience with Xcode, TestFlight, and mobile release workflows
- On-site office presence mandatory 5 days/week
- Salary: 70,000–85,000 USD

This role focuses exclusively on native iOS mobile development.
        """,
    },
]


# ───────────────────────────── Helpers ─────────────────────────────────────

def ensure_local_llm(tasks: tuple[str, ...] = ("evaluation",)):
    from src import llm
    if not llm.ensure_local_server(tasks, log=console.print):
        console.print("\n[bold red]⚠️  The configured LLM server is not reachable or a model is missing![/bold red]")
        console.print("  [cyan]Start your local llama-server or OpenAI-compatible server (e.g. Ollama / LM Studio)[/cyan]")
        console.print("\nCheck `llm` settings in data/preferences.yaml (or Profile & Settings in the GUI) and re-run.\n")
        return False
    return True


def cmd_add_samples():
    """Insert 2 sample jobs for dry-run testing."""
    from src.scraper import scrape_text
    console.print("\n[bold cyan]📥 Adding sample job postings...[/bold cyan]")
    for s in SAMPLE_JOBS:
        job_id = scrape_text(
            title=s["title"], company=s["company"],
            raw_text=s["raw_text"].strip(), url=s["url"], source=s["source"]
        )
        console.print(f"  ✅ [green]{esc(s['title'])}[/green] @ {esc(s['company'])} → id={job_id}")


def cmd_discover(urls: list[str], title: str | None, company: str | None, location: str | None = None) -> bool:
    """Import one or more job links — from a link alone the title, company, location and description are read from
    the page (JSON-LD or markup, one headless-browser retry for JavaScript-only pages). Job-board links are read as
    single pages (no login, no crawling); --title/--company/--location override what was found; if a site refuses,
    use --add-text."""
    from src.linkimport import LinkUnavailable, import_job_link
    from src.netsafe import UnsafeURL
    console.print(f"\n[bold cyan]🌐 Importing {len(urls)} job link(s)...[/bold cyan]")
    ok = True
    for url in urls:
        try:
            r = import_job_link(url, title=title, company=company, location=location)
            verb = "Imported" if r["new"] else "Already tracked"
            console.print(f"  ✅ {verb}: [green]{esc(r['title'] or url)}[/green] @ {esc(r['company'])}"
                          f"{' — ' + esc(r['location']) if r.get('location') else ''} [dim]({r['source']})[/dim] → id={r['id']}")
            if r.get("possible_duplicate"):
                console.print("  ⚠️  [yellow]a job with the same company and title was already tracked[/yellow]")
        except UnsafeURL as e:
            ok = False
            console.print(f"  🚫 [red]{esc(url)}[/red]: {esc(e)}")
        except LinkUnavailable as e:
            ok = False
            console.print(f"  ⚠️  [yellow]{esc(url)}[/yellow]\n     {esc(e)}")
        except Exception as e:
            ok = False
            console.print(f"  ❌ Failed to import [red]{esc(url)}[/red]: {esc(e)}")
    return ok


def cmd_add_text(source: str, title: str | None, company: str | None, url: str | None, location: str | None) -> bool:
    """Import a copied posting and, if possible, read its linked posting."""
    from src.scraper import import_posting_text
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
        job_id = import_posting_text(text, title or "Unknown Role", company or "Unknown Company", url, location)
    except (OSError, ValueError) as e:
        console.print(f"  ❌ [red]{esc(e)}[/red]")
        return False
    console.print(f"  ✅ Imported [green]{esc(title or 'Unknown Role')}[/green] → id={job_id}. "
                  "Run [cyan]--evaluate[/cyan] to score it.")
    return True


def cmd_paste(from_clipboard: bool, go: bool, title, company, url, location) -> bool:
    """Import a pasted/copied job description (terminal paste, pipe or clipboard); --go evaluates and tailors it."""
    from src.paste import clipboard_text, import_pasted, process_job, read_pasted
    try:
        text = clipboard_text() if from_clipboard else read_pasted(prompt=console.print)
        if go and not ensure_local_llm(("evaluation", "tailoring", "analysis")):
            return False
        ask = (lambda q: input(q)) if sys.stdin.isatty() and not from_clipboard else None
        r = import_pasted(text, title, company, url, location, ask=ask)
    except (OSError, ValueError, EOFError) as e:
        console.print(f"  ❌ [red]{esc(e)}[/red]")
        return False
    verb = "Imported" if r["new"] else "Already tracked"
    console.print(f"  ✅ {verb}: [green]{esc(r['title'])}[/green] @ {esc(r['company'])}"
                  f"{' — ' + esc(r['location']) if r['location'] else ''} → id={r['id']}")
    from src.paste import enrich_job
    enrich_job(r["id"], r["url"], log=log)
    if r["contact_name"]:
        console.print(f"     contact person: {esc(r['contact_name'])}")
    if r["company"] == "Unknown Company" or r["title"] == "Unknown Role":
        console.print("  ⚠️  [yellow]title/company not found in the text — pass --title/--company for a better letter[/yellow]")
    if not go:
        console.print("     Next: [cyan]--evaluate[/cyan] to score it, or re-run with [cyan]--go[/cyan] to also tailor it.")
        return True
    res = process_job(r["id"], log=log)
    if res.get("error"):
        console.print(f"  ❌ [red]evaluation failed: {esc(res['error'])}[/red]")
        return False
    console.print(f"  📊 Score [bold]{res['score']}/100[/bold] (Grade {res['grade']})")
    if res["dealbreaker"]:
        console.print(f"  ⛔ [red]Dealbreaker: {esc(res['dealbreaker_reason'])} — no documents generated.[/red]")
        return True
    if res["below_threshold"]:
        console.print("  ℹ️  below the usual tailoring threshold; generated anyway because you pasted it explicitly")
    t = res["tailored"]

    def mark(verified):
        return "✓" if verified else "✗ review"

    console.print(f"  📄 {esc(t['out_dir'])}\n     resume {mark(t.get('resume_verified'))} · cover letter {mark(t.get('verified'))}")
    return True


def cmd_search(sources, query, location, limit):
    """Automated discovery across configured job sources."""
    from src.discovery import run_discovery
    console.print("\n[bold cyan]📡 Searching for new jobs...[/bold cyan]")
    result = run_discovery(sources=sources, query=query, location=location, limit=limit, log=log)
    print_discovery_stats(result["stats"])
    console.print(f"\n[bold green]✅ {result['total']} new job(s) added.[/bold green] "
                  "Run [cyan]--evaluate[/cyan] to score them (or use [cyan]--hunt[/cyan] for the whole pipeline).")


def print_discovery_stats(stats: dict):
    table = Table(title="📡 Discovery per source", box=box.SIMPLE_HEAD)
    for col in ("Source", "Found", "Filtered", "Duplicates", "New", "Errors"):
        table.add_column(col, justify="left" if col == "Source" else "right")
    for name, st in stats.items():
        table.add_row(name, str(st.found), str(st.filtered), str(st.duplicates), f"[bold green]{st.new}[/bold green]",
                      f"[red]{st.errors}[/red]" if st.errors else "0")
    console.print(table)


def cmd_hunt(sources, limit, min_score, tailor_docs, workers, query=None, location=None,
             auto_approve: bool | None = None) -> bool:
    """Discover → evaluate → (optional auto-approve & tailor) → ranked summary + Markdown digest. Returns False when any job failed
    (the process then exits non-zero)."""
    tasks = ("evaluation", "tailoring", "analysis") if tailor_docs else ("evaluation",)
    if not ensure_local_llm(tasks):
        sys.exit(1)
    from src.hunt import run_hunt, verified_mark
    console.print("\n[bold cyan]🎯 Hunting...[/bold cyan]")
    result = run_hunt(sources=sources, limit=limit, min_score=min_score, tailor_docs=tailor_docs,
                      workers=workers, log=log, query=query, location=location, auto_approve=auto_approve)
    print_discovery_stats(result["discovery"]["stats"])

    rows = result["rows"]
    if rows:
        table = Table(title="🏆 Today's jobs, ranked", box=box.ROUNDED, show_lines=True)
        for col in ("#", "Score", "Grade", "Company", "Role", "Output folder", "Resume", "Letter", "Top reason"):
            table.add_column(col)
        for r in rows:
            sc = "—" if r["score"] is None else str(r["score"])
            color = "green" if (r["score"] or 0) >= result["min_score"] and not r["dealbreaker"] else (
                "yellow" if (r["score"] or 0) >= 60 else "red")
            table.add_row(str(r["id"]), f"[{color}]{sc}{' ⛔' if r['dealbreaker'] else ''}[/{color}]",
                          f"[{color}]{r['grade']}[/{color}]", esc(r["company"]), esc(r["title"][:45]), esc(r["folder"]),
                          verified_mark(r["resume_verified"]) if r["folder"] else "",
                          verified_mark(r["cover_verified"]) if r["folder"] else "", esc(r["reason"][:80]))
        console.print(table)
    else:
        console.print("[yellow]No jobs from today to report.[/yellow]")

    if result["failures"]:
        console.print(f"\n[bold red]⚠️  {len(result['failures'])} failure(s) — they will be retried on the next --hunt:[/bold red]")
        for f in result["failures"]:
            console.print(f"  #{f['job_id']} \\[{esc(f['stage'])}] {esc(f['error'][:160])}")
    console.print(f"\n[bold green]📝 Digest written to {esc(result['report'])}[/bold green]")
    return not result["failures"]


def cmd_evaluate(force: bool = False):
    """Evaluate all un-evaluated jobs (or re-score everything with --force)."""
    if not ensure_local_llm():
        sys.exit(1)
    from src.evaluator import run_evaluation_pass
    console.print("\n[bold cyan]🔍 Running evaluation pass...[/bold cyan]")
    run_evaluation_pass(force=force)


def cmd_tailor(force: bool = False):
    """Tailor resume + cover letter for all qualifying jobs."""
    if not ensure_local_llm(("tailoring", "analysis")):
        sys.exit(1)
    from src.tailor import run_tailoring_pass
    console.print("\n[bold cyan]✍️  Running tailoring pass...[/bold cyan]")
    run_tailoring_pass(force=force)


def cmd_track(job_id: int, status: str, note: str | None):
    """Move a job through the application lifecycle."""
    from src.db import get_job, update_status
    try:
        update_status(job_id, status, note)
    except ValueError as e:
        console.print(f"[red]❌ {esc(e)}[/red]")
        sys.exit(1)
    job = get_job(job_id)
    console.print(f"✅ #{job_id} [bold]{esc(job['company'])}[/bold] – {esc(job['title'])} → [cyan]{esc(status)}[/cyan]")
    if status == "applied":
        console.print(f"   💡 Draft outreach: [cyan]python main.py --outreach {job_id}[/cyan]")


def cmd_history(job_id: int):
    from src.db import get_history, get_job
    job = get_job(job_id)
    if not job:
        console.print(f"[red]❌ No job with id {job_id}[/red]")
        sys.exit(1)
    console.print(f"\n[bold]#{job_id} {esc(job['company'])} – {esc(job['title'])}[/bold]  (current: {esc(job['status'])})")
    if job["contact_name"] or job["contact_email"]:
        console.print(f"  Contact: {esc(job['contact_name'] or '')} {esc(job['contact_email'] or '')}")
    for ev in get_history(job_id):
        note = f" — {esc(ev['note'])}" if ev["note"] else ""
        console.print(f"  [dim]{ev['at'][:16].replace('T', ' ')}[/dim]  [cyan]{esc(ev['status'])}[/cyan]{note}")


def cmd_outreach(job_id: int, kind: str, contact: str | None, email: str | None):
    """Draft a personalized outreach email with the local LLM (never sent automatically)."""
    if not ensure_local_llm(("outreach",)):
        sys.exit(1)
    from src.outreach import draft_outreach
    console.print(f"\n[bold cyan]✉️  Drafting {kind} email for job #{job_id}...[/bold cyan]")
    try:
        result = draft_outreach(job_id, kind=kind, contact_name=contact, contact_email=email)
    except ValueError as e:
        console.print(f"[red]❌ {esc(e)}[/red]")
        sys.exit(1)
    console.print(f"\n[bold]Subject:[/bold] {esc(result['subject'])}\n\n{esc(result['body'])}\n")
    console.print(f"[dim]Saved to {esc(result['path'])}[/dim]")


def cmd_followups(days: int):
    """List active applications that have had no activity for N days."""
    from src.db import get_stale_applications
    stale = get_stale_applications(days)
    if not stale:
        console.print(f"[green]✅ No applications idle for {days}+ days.[/green]")
        return
    table = Table(title=f"⏰ Applications idle ≥ {days} days", box=box.ROUNDED)
    for col in ("#", "Company", "Role", "Status", "Idle (days)", "Suggested"):
        table.add_column(col)
    for j in stale:
        suggestion = "thank-you / next steps" if j["status"] == "interviewing" else "follow-up email"
        table.add_row(str(j["id"]), esc(j["company"]), esc(j["title"][:50]), j["status"],
                      str(j["days_idle"]), f"--outreach {j['id']} --kind "
                      f"{'thankyou' if j['status'] == 'interviewing' else 'followup'}  ({suggestion})")
    console.print(table)


def print_funnel():
    from src.db import get_status_counts
    counts = get_status_counts()
    order = ["discovered", "evaluated", "tailored", "applied", "interviewing", "offer",
             "rejected", "withdrawn", "skipped"]
    parts = [f"{s}: [bold]{counts[s]}[/bold]" for s in order if counts.get(s)]
    if parts:
        console.print("\n📊 " + "  ·  ".join(parts))


def cmd_status():
    """Print a rich summary table of all tracked jobs."""
    from src.db import get_all_jobs
    jobs = get_all_jobs()

    if not jobs:
        console.print("[yellow]No jobs tracked yet. Run --add-samples or --discover first.[/yellow]")
        return

    table = Table(title="🎯 Hunt-the-Job Pipeline Status", box=box.ROUNDED, show_lines=True)
    table.add_column("#", style="dim", width=4)
    table.add_column("Company", style="bold cyan", no_wrap=True)
    table.add_column("Role", style="white")
    table.add_column("Score", justify="center", width=7)
    table.add_column("Grade", justify="center", width=6)
    table.add_column("Status", justify="center")
    table.add_column("Dealbreaker", justify="center", width=11)
    table.add_column("Output", style="dim")

    for job in jobs:
        score = str(job["fit_score"]) if job["fit_score"] else "—"
        grade = job["grade"] or "—"
        status = job["status"] or "discovered"
        db_flag = "⛔ Yes" if job["dealbreaker_triggered"] else ""
        output = ""
        if job["tailored_resume_pdf"]:
            output = esc(Path(job["tailored_resume_pdf"]).parent.name)
            if job["resume_verified"] is not None:
                output += "  ✓ resume verified" if job["resume_verified"] else "  ⚠ resume unverified"
            if job["cover_verified"] is not None:
                output += "  ✓ letter verified" if job["cover_verified"] else "  ⚠ letter unverified"

        # Color score
        if job["fit_score"] and job["fit_score"] >= 80:
            score_str = f"[green]{score}[/green]"
            grade_str = f"[green]{grade}[/green]"
        elif job["fit_score"] and job["fit_score"] >= 75:
            score_str = f"[yellow]{score}[/yellow]"
            grade_str = f"[yellow]{grade}[/yellow]"
        else:
            score_str = f"[red]{score}[/red]"
            grade_str = f"[red]{grade}[/red]"

        status_colors = {
            "discovered": "[dim]discovered[/dim]",
            "evaluated": "[cyan]evaluated[/cyan]",
            "tailored": "[green]tailored ✅[/green]",
            "applied": "[blue]applied[/blue]",
            "interviewing": "[bold magenta]interviewing[/bold magenta]",
            "offer": "[bold green]offer 🎉[/bold green]",
            "rejected": "[red]rejected[/red]",
            "withdrawn": "[dim]withdrawn[/dim]",
            "skipped": "[dim]skipped[/dim]",
        }
        status_str = status_colors.get(status, status)

        table.add_row(
            str(job["id"]),
            esc(job["company"]),
            esc(job["title"][:55]),
            score_str,
            grade_str,
            status_str,
            db_flag,
            output,
        )

    console.print(table)
    print_funnel()

    # Print pros/cons for evaluated jobs
    for job in jobs:
        if job["status"] not in ("evaluated", "tailored", "applied", "interviewing", "offer") or not job["pros"]:
            continue
        console.print(f"\n[bold]{esc(job['company'])} – {esc(job['title'])}[/bold]")
        try:
            pros = json.loads(job["pros"])
            cons = json.loads(job["cons"])
            for p in pros[:3]:
                console.print(f"  [green]✓[/green] {esc(p)}")
            for c in cons[:3]:
                console.print(f"  [red]✗[/red] {esc(c)}")
        except Exception:
            pass


# ───────────────────────────── Entry Point ─────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hunt-the-job",
        description="🎯 Local-first agentic job-hunting pipeline — CareerOS-style evaluation, tailoring and outreach",
    )
    parser.add_argument("--discover", metavar="URL", nargs="+",
                        help="Import one or more job links (LinkedIn, Indeed, Glassdoor, company career pages): "
                             "title, company, location and description are read from the posting. "
                             "Single pages only; if a site refuses, use --add-text")
    parser.add_argument("--add-text", "--import", dest="add_text", metavar="FILE",
                        help="Import a posting you copied into FILE ('-' reads stdin); use with --title/--company/--url/--location")
    parser.add_argument("--url", default=None, help="--add-text/--paste: job URL to save and read when available")
    parser.add_argument("--paste", action="store_true",
                        help="Paste a job description (Ctrl-D to finish, or pipe it in); title/company are detected")
    parser.add_argument("--clipboard", action="store_true", help="Like --paste, but read the system clipboard")
    parser.add_argument("--go", action="store_true", help="--paste/--clipboard: also evaluate and tailor the job right away")
    parser.add_argument("--gui", action="store_true",
                        help="Open the local web GUI (paste a posting, add hints for CV / cover letter, generate)")
    parser.add_argument("--port", type=int, default=8765, help="--gui: port on 127.0.0.1 (default 8765)")
    parser.add_argument("--no-browser", action="store_true", help="--gui: do not open the browser automatically")
    parser.add_argument("--title", default=None, help="Override the job title read from the page, for --discover / --add-text / --paste")
    parser.add_argument("--company", default=None, help="Override the company name read from the page, for --discover / --add-text / --paste")
    parser.add_argument("--add-samples", action="store_true", help="Insert 2 dry-run sample postings")
    parser.add_argument("--search", action="store_true", help="Auto-discover new jobs from configured sources")
    parser.add_argument("--hunt", action="store_true",
                        help="End to end: discover → evaluate → tailor → ranked digest (output/hunt_report_<date>.md)")
    parser.add_argument("--min-score", type=int, help="Tailoring threshold for --hunt (default: hunt.min_score, else tailoring.threshold_score)")
    parser.add_argument("--no-tailor", action="store_true", help="--hunt: stop after discovery + evaluation")
    parser.add_argument("--auto-approve", action=argparse.BooleanOptionalAction, default=None,
                        help="--hunt: auto-approve jobs scoring >= --min-score from Inbox to Pipeline")
    parser.add_argument("--workers", type=int, help="--hunt: parallel LLM jobs (default: hunt.workers)")
    parser.add_argument("--sources", nargs="+", metavar="SRC",
                        help="Sources for --search/--hunt (himalayas, jobicy, weworkremotely, themuse, remotive, remoteok, ats_boards, career_pages, jooble, adzuna)")
    parser.add_argument("--query", help="Override the job-title query for --search/--hunt")
    parser.add_argument("--location", help="Override the location: read from the page for --discover, given for --search/--hunt/--add-text/--paste")
    parser.add_argument("--limit", type=int, help="Max new jobs to add for --search/--hunt (shared across sources)")
    parser.add_argument("--evaluate", action="store_true", help="Evaluate all un-evaluated jobs")
    parser.add_argument("--tailor", action="store_true",
                        help="Tailor resume/cover letter for evaluated jobs that were not tailored yet (score >= tailoring.threshold_score)")
    parser.add_argument("--force", action="store_true",
                        help="With --evaluate/--tailor/--run-all: redo jobs that were already processed — re-tailoring "
                             "overwrites existing output files, including hand edits")
    parser.add_argument("--status", action="store_true", help="Show full pipeline status table")
    parser.add_argument("--run-all", action="store_true", help="Run: evaluate + tailor + status")
    parser.add_argument("--track", nargs=2, metavar=("ID", "STATUS"),
                        help="Set application status (applied, interviewing, offer, rejected, withdrawn, skipped)")
    parser.add_argument("--note", help="Note to attach to --track")
    parser.add_argument("--history", type=int, metavar="ID", help="Show status history of a job")
    parser.add_argument("--outreach", type=int, metavar="ID", help="Draft an outreach email for a job")
    parser.add_argument("--kind", choices=["initial", "followup", "thankyou"], default="initial",
                        help="Email type for --outreach")
    parser.add_argument("--contact", help="Contact person's name for --outreach")
    parser.add_argument("--email", help="Contact person's email for --outreach")
    parser.add_argument("--followups", action="store_true", help="List applications with no recent activity")
    parser.add_argument("--days", type=int, default=7, help="Idle threshold in days for --followups")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)     # --help exits here, before anything touches the database

    action_flags = ("discover", "add_text", "paste", "clipboard", "gui", "add_samples", "search", "hunt", "evaluate", "tailor", "status", "run_all",
                    "track", "history", "outreach", "followups")
    if not any(getattr(args, a) for a in action_flags):
        parser.print_help()
        return 0

    from src.db import init_db
    init_db()
    exit_code = 0
    try:
        if args.add_samples:
            cmd_add_samples()

        if args.discover:
            if not cmd_discover(args.discover, args.title, args.company, args.location):
                exit_code = 1

        if args.add_text:
            if not cmd_add_text(args.add_text, args.title, args.company, args.url, args.location):
                exit_code = 1

        if args.gui:
            from src.gui import serve
            serve(port=args.port, open_browser=not args.no_browser)
            return exit_code

        if args.paste or args.clipboard:
            if not cmd_paste(args.clipboard, args.go, args.title, args.company, args.url, args.location):
                exit_code = 1

        if args.search:
            cmd_search(args.sources, args.query, args.location, args.limit)

        if args.hunt:
            if not cmd_hunt(args.sources, args.limit, args.min_score, not args.no_tailor, args.workers,
                            query=args.query, location=args.location, auto_approve=args.auto_approve):
                exit_code = 1

        if args.evaluate or args.run_all:
            cmd_evaluate(force=args.force)

        if args.tailor or args.run_all:
            cmd_tailor(force=args.force)

        if args.track:
            try:
                job_id = int(args.track[0])
            except ValueError:
                parser.error("--track expects a numeric job ID, e.g. --track 3 applied")
            cmd_track(job_id, args.track[1].lower(), args.note)

        if args.history:
            cmd_history(args.history)

        if args.outreach:
            cmd_outreach(args.outreach, args.kind, args.contact, args.email)

        if args.followups:
            cmd_followups(args.days)

        if args.status or args.run_all:
            cmd_status()
        return exit_code
    finally:
        if "src.llm" in sys.modules:
            sys.modules["src.llm"].stop_local_server(log=lambda *_args: None, wait_release=False)


if __name__ == "__main__":
    sys.exit(main())
