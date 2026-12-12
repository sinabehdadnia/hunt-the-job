"""Candidate-confirmed strengths (data/strengths.yaml) for the cover-letter pipeline.

They are appended to the master CV text the letter stages see, so the planner, writer and fact-checker all treat them
as supported facts; the master CV file itself stays untouched. `depth: contact` items may only be presented as exposure.
"""

import re
from pathlib import Path

import yaml

STRENGTHS_PATH = Path(__file__).parent.parent / "data" / "strengths.yaml"
SECTION_TITLE = "Confirmed strengths (stated by the candidate)"


def load_strengths(path: Path | None = None) -> dict:
    p = path or STRENGTHS_PATH
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text()) or {}
    data["strengths"] = [s for s in data.get("strengths") or [] if isinstance(s, dict) and s.get("fact")]
    data["traits"] = [str(t) for t in data.get("traits") or [] if str(t).strip()]
    return data


def strengths_section(strengths: dict | None) -> str:
    """Markdown block appended to the CV text for the letter stages ('' when there is nothing to add)."""
    if not strengths or not (strengths.get("strengths") or strengths.get("traits")):
        return ""
    lines = [f"\n\n---\n\n## {SECTION_TITLE}"]
    for s in strengths.get("strengths", []):
        suffix = " (exposure only, not production experience)" if s.get("depth") == "contact" else ""
        lines.append(f"- **{s.get('topic', '')}**: {s['fact']}{suffix}")
    lines += [f"- **Trait**: {t}" for t in strengths.get("traits", [])]
    return "\n".join(lines) + "\n"


def _mentions(anchor: str, text: str) -> bool:
    return re.search(rf"(?<![\w]){re.escape(anchor.lower())}(?![\w])", text) is not None


def matching_strengths(strengths: dict | None, posting_text: str) -> list[dict]:
    """Strengths whose anchor words occur in the posting/analysis text, in the order of the file."""
    low = posting_text.lower()
    return [s for s in (strengths or {}).get("strengths", [])
            if any(_mentions(a, low) for a in s.get("anchors", []))]


def strength_sources(strengths: dict | None) -> list[str]:
    """Single-word names a plan may cite instead of an employer (e.g. 'Prometheus')."""
    words = []
    for s in (strengths or {}).get("strengths", []):
        words += [a for a in s.get("anchors", []) if re.fullmatch(r"[\w-]{5,}", a)]
    return list(dict.fromkeys(words))


def strengths_emphasis(strengths: dict | None, posting_text: str) -> str:
    """Prompt block: the confirmed strengths that match the posting (to emphasise), '' when none match."""
    lines = []
    for s in matching_strengths(strengths, posting_text):
        tag = "EXPOSURE ONLY — never present as production experience" if s.get("depth") == "contact" else "hands-on"
        lines.append(f"- {s.get('topic')}: {s['fact']} [{tag}]")
    return ("## CONFIRMED STRENGTHS THAT MATCH THIS POSTING (emphasise these, state them exactly as listed)\n"
            + "\n".join(lines)) if lines else ""


def traits_block(strengths: dict | None) -> str:
    traits = (strengths or {}).get("traits", [])
    return ("## SELF-DESCRIPTION (first person; at most ONE short sentence in total, no anecdotes, never a substitute "
            "for a missing skill)\n" + "\n".join(f"- {t}" for t in traits)) if traits else ""
