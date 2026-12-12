"""Master CV as structured building blocks.

data/master_resume.md is parsed into contact data, profile, employers with bullets, education, skill groups and
languages. Every bullet/skill gets a stable id so the tailor can SELECT / ORDER / lightly rephrase and then assemble the
resume deterministically: employers, titles, dates, skills and their qualifiers (e.g. "Go (currently learning)")
are copied from here and can never be invented by a model.
"""

import re
from dataclasses import dataclass, field
from datetime import date


@dataclass
class Bullet:
    id: str
    label: str
    text: str


@dataclass
class Experience:
    id: str
    title: str
    employer: str
    dates: str
    bullets: list[Bullet] = field(default_factory=list)


@dataclass
class SkillGroup:
    id: str
    name: str
    items: list[str]


@dataclass
class EducationItem:
    line: str
    details: list[str] = field(default_factory=list)


@dataclass
class CV:
    contact: dict[str, str]
    profile: str
    experiences: list[Experience]
    education: list[EducationItem]
    skills: list[SkillGroup]
    languages: list[str]
    raw: str

    def bullet(self, bullet_id: str) -> Bullet | None:
        return next((b for e in self.experiences for b in e.bullets if b.id == bullet_id), None)

    def employer_of(self, bullet_id: str) -> Experience | None:
        return next((e for e in self.experiences if any(b.id == bullet_id for b in e.bullets)), None)

    @property
    def employers(self) -> list[str]:
        return [e.employer for e in self.experiences]


def split_top_level(text: str) -> list[str]:
    """Split a comma separated list but keep commas inside parentheses ("Python (Expert / OOP, CLI Tools)")."""
    items, depth, cur = [], 0, []
    for ch in text:
        depth += ch == "("
        depth -= ch == ")"
        if ch == "," and depth <= 0:
            items.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    items.append("".join(cur).strip())
    return [i for i in items if i]


def _sections(raw: str) -> dict[str, str]:
    parts = re.split(r"(?m)^## +(.+)$", raw)
    return {parts[i].strip().lower(): parts[i + 1] for i in range(1, len(parts) - 1, 2)}


def _find(sections: dict[str, str], *needles: str) -> str:
    for key, body in sections.items():
        if any(n in key for n in needles):
            return body
    return ""


def parse_cv(raw: str) -> CV:
    sec = _sections(raw)

    contact = {}
    for m in re.finditer(r"(?m)^- \*\*(.+?)\*\*:\s*(.+)$", _find(sec, "contact")):
        contact[m.group(1).strip().lower()] = m.group(2).strip()

    profile = " ".join(_find(sec, "profile").replace("---", "").split())

    experiences: list[Experience] = []
    exp_body = _find(sec, "experience")
    for ei, block in enumerate(re.split(r"(?m)^### +", exp_body)[1:], start=1):
        head, _, rest = block.partition("\n")
        cols = [c.strip() for c in head.split("|")]
        exp = Experience(id=f"e{ei}", title=cols[0], employer=cols[1] if len(cols) > 1 else "",
                         dates=cols[2] if len(cols) > 2 else "")
        for bi, m in enumerate(re.finditer(r"(?m)^- (.+)$", rest), start=1):
            line = m.group(1).strip()
            lm = re.match(r"\*\*(.+?)\*\*:?\s*(.*)$", line)
            label, text = (lm.group(1).strip().rstrip(":"), lm.group(2).strip()) if lm else ("", line)
            exp.bullets.append(Bullet(id=f"e{ei}b{bi}", label=label, text=text))
        experiences.append(exp)

    education: list[EducationItem] = []
    for line in _find(sec, "education").splitlines():
        if re.match(r"^- ", line):
            education.append(EducationItem(line[2:].strip()))
        elif re.match(r"^\s+- ", line) and education:
            education[-1].details.append(line.strip()[2:].strip())

    skills: list[SkillGroup] = []
    comp = _find(sec, "competenc", "tech stack", "skills")
    for si, block in enumerate(re.split(r"(?m)^### +", comp)[1:], start=1):
        name, _, rest = block.partition("\n")
        text = " ".join(rest.replace("---", "").split())
        skills.append(SkillGroup(id=f"s{si}", name=name.strip(), items=split_top_level(text)))

    languages = [m.group(1).strip() for m in re.finditer(r"(?m)^- (.+)$", _find(sec, "language"))]
    return CV(contact=contact, profile=profile, experiences=experiences, education=education, skills=skills,
              languages=languages, raw=raw)


# ───────────────────────────── experience arithmetic ───────────────────────

def _month_index(mm_yyyy: str, today: date) -> int | None:
    m = re.fullmatch(r"(\d{1,2})\.(\d{4})", mm_yyyy.strip())
    if m:
        return int(m.group(2)) * 12 + int(m.group(1)) - 1
    if re.fullmatch(r"present|heute|aktuell|current|now", mm_yyyy.strip(), re.I):
        return today.year * 12 + today.month - 1
    return None


def parse_period(dates: str, today: date | None = None) -> tuple[int, int] | None:
    """'06.2025 – Present' → (start_month_index, end_month_index), both inclusive."""
    today = today or date.today()
    parts = re.split(r"\s*[–-]\s*", dates.strip())
    if len(parts) != 2:
        return None
    start, end = _month_index(parts[0], today), _month_index(parts[1], today)
    return (start, end) if start is not None and end is not None and end >= start else None


def experience_years(cv: CV, today: date | None = None,
                     role_keywords: list[str] | None = None) -> dict[str, float]:
    """Years of professional experience derived from the CV dates (inclusive months).

    When `role_keywords` are provided, `primary` sums roles whose title matches any keyword and
    `other` sums the remaining roles. Otherwise `primary` equals `total`.
    """
    kws = [k.strip().lower() for k in (role_keywords or []) if k and k.strip()]
    primary = other = total = 0.0
    for e in cv.experiences:
        period = parse_period(e.dates, today)
        if not period:
            continue
        years = (period[1] - period[0] + 1) / 12
        total += years
        if not kws or any(k in e.title.lower() for k in kws):
            primary += years
        else:
            other += years
    return {"primary": round(primary, 1), "other": round(other, 1), "total": round(total, 1)}
