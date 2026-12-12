"""Per-application hints from the user (GUI / DB): extra guidance for the CV and for the cover letter.

CV hints only steer WHICH existing CV content is emphasised and in what order; the resume is still assembled from
verified CV blocks. Cover-letter hints may also state extra facts and reasons: those are the user's own statements and are
treated as true by the letter pipeline (planner, writer and fact-checker) — which is why the GUI says so.
"""

import re

from src.techterms import find_terms
from src.untrusted import neutralize

MAX_HINT_CHARS = 1500
NOTES_TITLE = "Candidate notes for this application (stated by the candidate)"


def clean_hint(text: str | None) -> str:
    """Trimmed, delimiter-neutralised, length-limited hint text ('' when empty)."""
    text = neutralize(text or "")
    text = re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n"))
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:MAX_HINT_CHARS]


def hints_section(letter_hint: str) -> str:
    """Markdown block appended to the CV text the letter stages see, so the candidate's own statements count as facts."""
    letter_hint = clean_hint(letter_hint)
    return f"\n\n---\n\n## {NOTES_TITLE}\n{letter_hint}\n" if letter_hint else ""


def hint_block(heading: str, text: str) -> str:
    text = clean_hint(text)
    return f"## {heading}\n{text}" if text else ""


def terms_beyond_cv(hint: str, cv_text: str) -> list[str]:
    """Technologies named in the hint that the CV does not contain: the letter will present them as the user's experience."""
    return sorted(find_terms(clean_hint(hint)) - find_terms(cv_text))
