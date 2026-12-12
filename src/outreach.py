"""
Outreach drafting — personalized emails to hiring managers / recruiters.

Grounded strictly in data/master_resume.md, like the tailor. Drafts are saved to the DB and to
output/<id>_<company>_<title>/outreach_<kind>.md; nothing is ever sent automatically.
"""

from pathlib import Path

from src import llm as llm_client
from src.db import add_note, get_job, save_outreach, set_contact
from src.outdir import job_output_dir
from src.untrusted import with_rule, wrap

RESUME_PATH = Path(__file__).parent.parent / "data" / "master_resume.md"
OUTPUT_DIR = Path(__file__).parent.parent / "output"

KINDS = {
    "initial": "A short first-contact email to the hiring manager or recruiter, sent together with or "
               "right before the formal application. Goal: get the application read and a short call.",
    "followup": "A polite follow-up on an application submitted already about 1-2 weeks ago. Goal: confirm "
                "receipt, restate one concrete fit point, ask about next steps.",
    "thankyou": "A thank-you email after an interview. Goal: thank them, reference one concrete topic "
                "discussed in the posting, reaffirm interest, ask about next steps.",
}

SYSTEM_PROMPT = """You are a career coach writing outreach emails for the professional in the MASTER CV.

STRICT RULES:
1. ONLY use facts, employers, dates and technologies present in the MASTER CV. Never invent achievements,
   metrics, mutual contacts, or conversations that did not happen.
2. Write in the language of the job posting (German -> formal "Sie" form, English otherwise).
3. Maximum 150 words in the body. No filler, no flattery, no buzzword lists.
4. Reference exactly ONE or TWO concrete overlaps between the posting and the CV.
5. Address the contact by name if provided; otherwise use a neutral formal greeting.
6. End with a clear, low-friction call to action and sign with the sender's full name exactly as given in the CV.
7. Return JSON only: {"subject": "<string>", "body": "<string with \\n line breaks>"}
"""


def draft_outreach(job_id: int, kind: str = "initial", contact_name: str | None = None,
                   contact_email: str | None = None) -> dict:
    """Generate an outreach draft for a job. Returns {subject, body, path}."""
    if kind not in KINDS:
        raise ValueError(f"Unknown outreach kind '{kind}'. Choose from: {', '.join(KINDS)}")
    job = get_job(job_id)
    if not job:
        raise ValueError(f"No job with id {job_id}")
    if contact_name or contact_email:
        set_contact(job_id, contact_name, contact_email)
        job = get_job(job_id)

    resume = RESUME_PATH.read_text()
    name = job["contact_name"] or "unknown (use a neutral formal greeting)"
    user_prompt = f"""## MASTER CV (only source of facts)
{resume}

## TARGET JOB: {job['title']} at {job['company']}
{wrap(job['raw_text'], 8000)}

## CONTACT PERSON
{name}

## EMAIL TYPE
{kind}: {KINDS[kind]}

Write the email now. Return JSON only."""

    result = llm_client.chat_json(with_rule(SYSTEM_PROMPT), user_prompt, task="outreach")
    subject = str(result.get("subject", "")).strip()
    body = str(result.get("body", "")).strip()
    if not subject or not body:
        raise ValueError("Model returned an incomplete email draft; try again.")

    to_line = f"**To:** {job['contact_email']}\n" if job["contact_email"] else ""
    md = f"{to_line}**Subject:** {subject}\n\n{body}\n"

    out_dir = job_output_dir(OUTPUT_DIR, job)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"outreach_{kind}.md"
    path.write_text(md)

    save_outreach(job_id, md)
    add_note(job_id, f"Drafted {kind} outreach email → {path.name}")
    return {"subject": subject, "body": body, "path": str(path)}
