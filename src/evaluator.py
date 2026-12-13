"""
Job Fit Evaluator — CareerOS-style multi-dimensional scoring via the configured LLM provider
(local llama.cpp or Google Cloud, see llm.providers in preferences.yaml).

Scoring dimensions (weights and the salary floor come from preferences.yaml; defaults shown):
  - Tech Stack Alignment (35%)
  - Seniority & Scope (20%)
  - Location & Work Style (25%)
  - Growth & AI Relevance (20%)
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

from src import llm as llm_client
from src.cv import experience_years, parse_cv, parse_period
from src.db import get_unevaluated_jobs, update_evaluation
from src.normalize import location_verdict, title_passes_filter
from src.strengths import load_strengths
from src.techterms import find_terms, nice_only
from src.untrusted import with_rule, wrap

RESUME_PATH = Path(__file__).parent.parent / "data" / "master_resume.md"
PREFS_PATH = Path(__file__).parent.parent / "data" / "preferences.yaml"

SYSTEM_PROMPT = """You are a CareerOS-style senior recruitment analyst and career coach.
Your job is to evaluate a job posting against a candidate's CV and preferences.

YOU MUST RESPOND WITH VALID JSON ONLY. No markdown fences, no preamble, no explanation.

Return exactly this JSON structure:
{
  "fit_score": <integer 1-100>,
  "grade": "<A|B|C|D|F>",
  "recommendation": "<HIGH_MATCH|MODERATE_MATCH|LOW_MATCH|NO_MATCH>",
  "dealbreaker_detected": <true|false>,
  "dealbreaker_reason": "<string or null>",
  "red_flags": ["<string>", ...],
  "pros": ["<string>", ...],
  "cons": ["<string>", ...],
  "summary": "<2-3 sentence rationale>"
}

Grading scale: A=90-100, B=75-89, C=60-74, D=40-59, F=0-39
Dealbreakers trigger automatic score cap at 20 regardless of other factors.

SCORING RUBRIC (weights: {WEIGHTS}):
- Tech stack: reward alignment between the posting's stack and the candidate's CV skills.
  Judge only against skills actually in the CV.
- Candidate's differentiators — weigh these heavily when present in the posting:
{DIFFERENTIATORS}
- Seniority: {EXPERIENCE}. Judge the fit honestly; roles well above the candidate's level or
  demanding people leadership are a stretch (note it in cons).
- Location: judge against the target locations and dealbreakers in preferences. The candidate's
  stated search area is ideal; apply location dealbreakers exactly as the preferences define them.
- Salary: stated pay below {MIN_SALARY} is a con; if no salary is stated, do not penalize.
- Red flags: employer not disclosed (staffing agency), vague duties, "rockstar/ninja" language,
  excessive unrelated tech demands, German C2 required.
- Be calibrated: most postings are C or D; reserve A for near-perfect fits.
- Pros/cons must cite concrete evidence from the posting and the CV. A pro may only name a tool, technology or
  amount of experience that literally appears in the CV; tools the posting wants that the CV lacks are cons.
  Do not invent CV facts.
"""

DEFAULT_WEIGHTS = {"tech_stack_alignment": 0.35, "seniority_and_scope": 0.20,
                   "location_and_work_style": 0.25, "growth_and_ai_relevance": 0.20}
WEIGHT_LABELS = {"tech_stack_alignment": "tech", "seniority_and_scope": "seniority",
                 "location_and_work_style": "location", "growth_and_ai_relevance": "growth/AI"}
DEFAULT_MIN_SALARY = 60000
DEFAULT_CURRENCY = "EUR"

SIGNAL_PREFIX = "⭐ Priority signal"
UNDISCLOSED_CAP = 70            # staffing-agency / undisclosed-employer postings never reach the tailoring threshold
YEARS_PENALTY_PER_YEAR = 5      # score points per year the posting demands beyond the candidate's relevant years
YEARS_PENALTY_MAX = 20
MISSING_TOOL_PENALTY = 2        # per required tool/technology absent from the CV
MISSING_TOOL_PENALTY_MAX = 10

_YEARS_RE = re.compile(
    r"(?:mindestens|min\.?|mind\.?|at least|minimum(?: of)?|über|more than|over)?\s*(\d{1,2})\s*(\+)?\s*(?:[-–]\s*(\d{1,2})\s*)?"
    r"(?:jahre[n]?|years?|yrs?)\b", re.I)
_EXPERIENCE_WORD = re.compile(r"erfahrung|experience|praxis|background|expertise|hands-on|tätigkeit|berufserfahrung", re.I)
_COMPANY_HISTORY = re.compile(r"seit\s*$|since\s*$|gegründet|founded|vor\s*$", re.I)


def _experience_field(prefs: dict) -> str:
    return str((prefs.get("evaluation") or {}).get("experience_field") or "").strip()


def _role_keywords(prefs: dict) -> list[str]:
    ev_cfg = prefs.get("evaluation") or {}
    explicit = [str(k).strip() for k in (ev_cfg.get("role_keywords") or []) if str(k).strip()]
    if explicit:
        return explicit
    field = _experience_field(prefs)
    if field:
        return [tok.strip() for tok in re.split(r"[/,|]+", field) if len(tok.strip()) >= 2]
    return []


def candidate_experience_line(cv, today: date | None = None, field: str = "",
                              role_keywords: list[str] | None = None) -> str:
    """Prompt sentence derived from the CV dates (never hard-coded). `field` names the candidate's main field."""
    years = experience_years(cv, today, role_keywords=role_keywords)
    roles = [f"{e.employer.split(',')[0]} {e.dates}" for e in cv.experiences if parse_period(e.dates, today)]
    label = f" of professional {field} experience" if field else " of professional experience"
    line = f"the candidate has about {years['primary']:.1f} years{label} ({', '.join(roles)})"
    if years["other"] > 0:
        line += f" plus about {years['other']:.1f} years in earlier roles"
    return line


def required_years(text: str) -> tuple[int, str] | None:
    """Highest minimum years of experience the posting demands → (years, matching snippet), or None.

    A range ("3-5 Jahre") counts its lower bound; "seit 25 Jahren"/"founded"-style company history is ignored.
    """
    best: tuple[int, str] | None = None
    for m in _YEARS_RE.finditer(text):
        years = int(m.group(1))
        window = text[max(0, m.start() - 70): m.end() + 70]
        if not 1 <= years <= 15 or not _EXPERIENCE_WORD.search(window):
            continue
        if _COMPANY_HISTORY.search(text[max(0, m.start() - 25): m.start()]):
            continue
        if best is None or years > best[0]:
            line_start = text.rfind("\n", 0, m.start()) + 1
            line_end = text.find("\n", m.end())
            best = (years, " ".join(text[line_start: line_end if line_end != -1 else None].split())[:110])
    return best


def years_penalty(required: int | None, have: float) -> int:
    """−5 points per year demanded beyond the candidate's relevant years (grace 0.5 y), capped at 20."""
    if required is None or required - have <= 0.5:
        return 0
    return min(YEARS_PENALTY_MAX, round(YEARS_PENALTY_PER_YEAR * (required - have)))


def missing_tools(raw_text: str, resume_text: str) -> tuple[list[str], list[str]]:
    """(required, nice_to_have) tools/technologies named in the posting but absent from the CV — computed in code."""
    absent = find_terms(raw_text) - find_terms(resume_text)
    nice = sorted(t for t in absent if nice_only(t, raw_text))
    return sorted(absent - set(nice)), nice


_CLAIM_PREFIX = re.compile(r"^\s*(?:relevant |strong |solid )?(?:experience (?:with|in)|knowledge of|skills? in|erfahrung (?:mit|in)|"
                           r"kenntnisse (?:in|von))\s+(.+)$", re.I)
_NEGATIVE_CON = re.compile(r"\bno (?:explicit )?(?:mention|experience|evidence)|\blacks?\b|\bmissing\b|not (?:mentioned|listed)|"
                           r"\bfehl", re.I)
_STEM = 6


def _unsupported_claim(pro: str, cv_lower: str) -> bool:
    """'Experience with X' where a distinctive word of X (>=5 letters) is nowhere in the CV."""
    m = _CLAIM_PREFIX.match(pro)
    if not m:
        return False
    words = [w for w in re.findall(r"[a-zäöüß]{5,}", m.group(1).lower()) if w not in ("with", "using", "tools", "based")]
    return any(w[:_STEM] not in cv_lower for w in words)


def sanitize_pros(pros: list[str], resume_text: str) -> tuple[list[str], list[str]]:
    """Drop LLM 'pros' that name a tool absent from the CV, an unsupported amount of experience, or an
    'experience with X' claim whose subject words appear nowhere in the CV."""
    cv_terms, cv_lower = find_terms(resume_text), resume_text.lower()
    kept, removed = [], []
    for pro in pros:
        bad = find_terms(pro) - cv_terms
        years = [m.group() for m in _YEARS_RE.finditer(pro) if m.group().lower() not in cv_lower]
        if pro.startswith(SIGNAL_PREFIX):
            kept.append(pro)
        elif bad or years or _unsupported_claim(pro, cv_lower):
            removed.append(pro)
        else:
            kept.append(pro)
    return kept, removed


def sanitize_cons(cons: list[str], resume_text: str) -> list[str]:
    """Drop self-contradicting cons ('No explicit mention of X' when the CV actually has X)."""
    cv_terms = find_terms(resume_text)
    return [c for c in cons if not (_NEGATIVE_CON.search(c) and find_terms(c) and find_terms(c) <= cv_terms)]


_GAP_SENTENCE = re.compile(r"\bgaps?\b|\black|\bmissing\b|\bno (?:explicit |specific )?(?:experience|mention)|\bnot (?:in|mentioned)|"
                           r"\bfehl|\bkeine? (?:erfahrung|kenntnisse)", re.I)


def sanitize_summary(summary: str, resume_text: str) -> str:
    """Drop summary sentences that call something a gap although they also name a tool the CV does have
    ("gap in … Azure administration"): the model mixes real and imagined gaps, and the cons list carries the real ones."""
    cv_terms = find_terms(resume_text)
    sentences = re.split(r"(?<=[.!?])\s+", (summary or "").strip())
    return " ".join(s for s in sentences if not (_GAP_SENTENCE.search(s) and find_terms(s) & cv_terms))


def adjust_evaluation(ev: "JobEvaluation", title: str, company: str, raw_text: str, prefs: dict, cv,
                      today: date | None = None) -> "JobEvaluation":
    """Deterministic post-processing of the LLM verdict (see module docs): dealbreaker cap, priority bonus,
    years/missing-tool penalties, undisclosed-employer cap, removal of unsupported pros."""
    resume_text = cv.raw
    notes: list[str] = []
    ev.pros, removed = sanitize_pros(ev.pros, resume_text)
    if removed:
        notes.append(f"removed {len(removed)} unsupported pro(s)")
    ev.cons = sanitize_cons(ev.cons, resume_text)
    cleaned = sanitize_summary(ev.summary, resume_text)
    if cleaned != ev.summary:
        notes.append("removed a summary sentence naming a gap in a skill the CV has")
        ev.summary = cleaned or "See the pros and cons below."
    required, nice = missing_tools(f"{title}\n{raw_text}", resume_text)
    if required:
        ev.cons = [f"Posting asks for {', '.join(required)} — not in your CV"] + ev.cons
    if nice:
        ev.cons.append(f"Nice-to-have, not in your CV: {', '.join(nice)}")
    have = experience_years(cv, today, role_keywords=_role_keywords(prefs))["primary"]
    field = _experience_field(prefs)
    req_years = required_years(raw_text)
    years_pen = years_penalty(req_years[0] if req_years else None, have)
    if years_pen:
        ev.cons = [f"Posting demands {req_years[0]}+ years of experience (\"{req_years[1]}\"); your CV shows "
                   f"~{have:.1f} years {field or 'relevant'} experience"] + ev.cons

    bonus, signal_labels = compute_signal_bonus(f"{title}\n{raw_text}", prefs)
    if ev.dealbreaker_detected:
        ev.fit_score = min(ev.fit_score, 20)
    else:
        tool_pen = min(MISSING_TOOL_PENALTY_MAX, MISSING_TOOL_PENALTY * len(required))
        ev.fit_score = max(0, min(100, ev.fit_score + bonus - years_pen - tool_pen))
        ev.pros = signal_labels + ev.pros
        if years_pen:
            notes.append(f"-{years_pen} requires {req_years[0]}+ years")
        if tool_pen:
            notes.append(f"-{tool_pen} missing {', '.join(required)}")
        if bonus:
            notes.append(f"+{bonus} priority signals")
        if company.lower().startswith("undisclosed"):
            if not any(re.search(r"disclos|undisclos|staffing|personaldienst", f, re.I) for f in ev.red_flags):
                ev.red_flags = ["Employer not disclosed (staffing agency / ghost listing?)"] + ev.red_flags
            if ev.fit_score > UNDISCLOSED_CAP:
                notes.append(f"capped at {UNDISCLOSED_CAP}: undisclosed employer")
                ev.fit_score = UNDISCLOSED_CAP
    if notes:
        ev.summary = f"{ev.summary} [Score adjustments: {'; '.join(notes)}]".strip()
    ev.grade = grade_for(ev.fit_score)
    ev.recommendation = recommendation_for(ev.grade)
    return ev


def grade_for(score: int) -> str:
    if score >= 90:
        return "A"
    if score >= 75:
        return "B"
    if score >= 60:
        return "C"
    if score >= 40:
        return "D"
    return "F"


def recommendation_for(grade: str) -> str:
    return {"A": "HIGH_MATCH", "B": "HIGH_MATCH", "C": "MODERATE_MATCH", "D": "LOW_MATCH"}.get(grade, "NO_MATCH")


def system_prompt_for(prefs: dict, cv) -> str:
    """The evaluator system prompt with weights, salary floor and experience taken from preferences and the CV."""
    weights = {**DEFAULT_WEIGHTS, **(prefs.get("scoring_weights") or {})}
    weight_text = ", ".join(f"{label} {float(weights[key]) * 100:g}%" for key, label in WEIGHT_LABELS.items())
    comp = prefs.get("compensation") or {}
    salary = f"{int(comp.get('minimum_base_salary', DEFAULT_MIN_SALARY)):,} {comp.get('currency', DEFAULT_CURRENCY)}"
    differentiators = [str(d).strip() for d in (prefs.get("evaluation") or {}).get("differentiators") or [] if str(d).strip()]
    diff_text = "\n".join(f"  * {d}" for d in differentiators) or "  * (none configured — judge on overall fit)"
    return (SYSTEM_PROMPT.replace("{WEIGHTS}", weight_text).replace("{MIN_SALARY}", salary)
            .replace("{EXPERIENCE}", candidate_experience_line(
                cv, field=_experience_field(prefs), role_keywords=_role_keywords(prefs)))
            .replace("{DIFFERENTIATORS}", diff_text))


def compute_signal_bonus(text: str, prefs: dict) -> tuple[int, list[str]]:
    """Deterministic bonus for postings matching the candidate's priority niches."""
    cfg = prefs.get("priority_signals") or {}
    lowered = text.lower()
    total, labels = 0, []
    for group in cfg.get("groups", []):
        if group.get("all"):
            hit = all(any(re.search(p, lowered) for p in alts) for alts in group["all"])
        else:
            hit = any(re.search(p, lowered) for p in group.get("any", []))
        if hit:
            total += group["points"]
            labels.append(f"{SIGNAL_PREFIX}: {group['name']} (+{group['points']})")
    return min(total, cfg.get("max_total_bonus", 15)), labels


class JobEvaluation(BaseModel):
    fit_score: int = Field(..., ge=0, le=100)
    grade: str
    recommendation: str
    dealbreaker_detected: bool
    dealbreaker_reason: str | None = None
    red_flags: list[str] = []
    pros: list[str] = []
    cons: list[str] = []
    summary: str = ""

    @field_validator("fit_score", mode="before")
    @classmethod
    def coerce_score(cls, v):
        try:
            return max(0, min(100, int(round(float(v)))))
        except (TypeError, ValueError):
            return 0

    @field_validator("dealbreaker_detected", mode="before")
    @classmethod
    def coerce_bool(cls, v):
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("true", "yes", "1")
        return bool(v)

    @field_validator("red_flags", "pros", "cons", mode="before")
    @classmethod
    def coerce_str_list(cls, v):
        if v is None:
            return []
        if isinstance(v, str):
            items = [re.sub(r"^[-*•▪]\s*", "", ln).strip() for ln in v.splitlines() if ln.strip()]
            return items or ([v.strip()] if v.strip() else [])
        if isinstance(v, list):
            return [str(x).strip() for x in v if x is not None and str(x).strip()]
        return [str(v).strip()] if str(v).strip() else []

    @field_validator("summary", mode="before")
    @classmethod
    def coerce_summary(cls, v):
        return "" if v is None else str(v)

    @field_validator("grade")
    @classmethod
    def valid_grade(cls, v):
        assert v in ("A", "B", "C", "D", "F"), f"Invalid grade: {v}"
        return v


def evaluate_job(job_id: int, title: str, company: str, raw_text: str) -> JobEvaluation:
    resume = RESUME_PATH.read_text()
    prefs = yaml.safe_load(PREFS_PATH.read_text())
    cv = parse_cv(resume)
    cv_text = re.sub(r"(?ms)^## Contact Information.*?(?=^## )", "", resume)   # home address must not drive the location score
    center = (load_strengths().get("search_center") or "").strip()
    location_line = (f"Search center: {center} (judge locations relative to {center})" if center
                     else "No search center configured; judge locations against the target locations above.")

    user_prompt = f"""## CANDIDATE CV
{cv_text}

## PREFERENCES & DEALBREAKERS
{location_line}
Target Roles: {prefs['target_roles']}
Target Locations: {prefs['target_locations']}
Role Preferences (interests, not evidence of skills or additional dealbreakers): {prefs.get('role_preferences', [])}
Minimum Salary: {prefs['compensation']['minimum_base_salary']} {prefs['compensation']['currency']}
Dealbreakers: {prefs['dealbreakers']}
Scoring Weights: {prefs['scoring_weights']}

## JOB POSTING: {title} at {company}
{wrap(raw_text, 12000)}

Evaluate this job posting strictly against the CV and preferences above. Return JSON only."""

    system = with_rule(system_prompt_for(prefs, cv))
    raw_result = llm_client.chat_json(system, user_prompt, task="evaluation")

    # Validate with Pydantic (lenient: fill defaults if minor fields missing)
    try:
        evaluation = JobEvaluation(**raw_result)
    except Exception as e:
        print(f"  ⚠️  Pydantic validation issue, using raw values: {e}")
        evaluation = JobEvaluation(
            fit_score=raw_result.get("fit_score", 0),
            grade=raw_result.get("grade", "F"),
            recommendation=raw_result.get("recommendation", "NO_MATCH"),
            dealbreaker_detected=raw_result.get("dealbreaker_detected", False),
            dealbreaker_reason=raw_result.get("dealbreaker_reason"),
            red_flags=raw_result.get("red_flags", []),
            pros=raw_result.get("pros", []),
            cons=raw_result.get("cons", []),
            summary=raw_result.get("summary", ""),
        )

    # Deterministic post-processing: caps, bonus, penalties, unsupported-pro removal (see adjust_evaluation)
    evaluation = adjust_evaluation(evaluation, title, company, raw_text, prefs, cv)

    # Persist to DB
    update_evaluation(
        job_id=job_id,
        fit_score=evaluation.fit_score,
        grade=evaluation.grade,
        summary=evaluation.summary,
        pros=evaluation.pros,
        cons=evaluation.cons,
        red_flags=evaluation.red_flags,
        dealbreaker=evaluation.dealbreaker_detected,
    )

    return evaluation


def run_evaluation_pass(force: bool = False) -> list[dict]:
    """Evaluate un-evaluated jobs (or re-score all open jobs with force). Returns results."""
    jobs = get_unevaluated_jobs(force=force)
    if not jobs:
        print("  ℹ️  No un-evaluated jobs found.")
        return []

    results = []
    for job in jobs:
        print(f"\n  🔍 Evaluating: {job['title']} @ {job['company']} (id={job['id']})")
        try:
            ev = evaluate_job(job["id"], job["title"], job["company"], job["raw_text"])
            grade_emoji = {"A": "🏆", "B": "✅", "C": "🟡", "D": "🔴", "F": "❌"}.get(ev.grade, "❓")
            print(f"     {grade_emoji} Score: {ev.fit_score}/100 (Grade {ev.grade}) — {ev.recommendation}")
            if ev.dealbreaker_detected:
                print(f"     ⛔ DEALBREAKER: {ev.dealbreaker_reason}")
            results.append({"job_id": job["id"], "evaluation": ev})
        except Exception as e:
            print(f"  ❌ Failed to evaluate job {job['id']}: {e}")

    return results


# ───────────────── pre-evaluation heuristic gate (used by --hunt) ──────────────────

def prefilter_job(title: str, location: str | None, raw_text: str, prefs: dict) -> tuple[str, bool] | None:
    """Cheap checks that make an LLM call pointless. Returns (reason, is_dealbreaker) or None to continue."""
    cfg = (prefs.get("hunt") or {}).get("prefilter") or {}
    if not cfg.get("enabled", True):
        return None
    header_loc = re.search(r"(?im)^Location:\s*(.+)$", raw_text)
    loc = location or (header_loc.group(1) if header_loc else "")
    disc_cfg = prefs.get("discovery") or {}
    preferred_locs = disc_cfg.get("locations") or []
    keep, why = location_verdict(
        loc, title, raw_text,
        preferred_locations=preferred_locs,
        region_terms=disc_cfg.get("region_terms") or None,
        region_label=str(disc_cfg.get("region_label") or "target region"),
        remote_eligible_regions=disc_cfg.get("remote_eligible_regions") or None,
    )
    if not keep:
        return f"Location dealbreaker: {why} ({loc or 'n/a'})", True

    disc = prefs.get("discovery") or {}
    if not title_passes_filter(title, disc):
        lowered = raw_text.lower()
        hits = [k for k in cfg.get("relevance_keywords", []) if k.lower() in lowered]
        if len(hits) < cfg.get("min_keyword_hits", 2):
            return f"Not a target role (title off-topic, {len(hits)} relevant keywords)", False
    return None


def record_prefiltered(job_id: int, reason: str, dealbreaker: bool) -> None:
    """Store a skipped job as evaluated with a low score so it is never fetched or evaluated again."""
    score = 20 if dealbreaker else 15
    update_evaluation(
        job_id=job_id, fit_score=score, grade=grade_for(score),
        summary=f"Skipped before LLM evaluation: {reason}",
        pros=[], cons=[reason], red_flags=[f"pre-filter: {reason}"], dealbreaker=dealbreaker,
    )


def evaluate_pending(jobs: list, prefilter: bool = True, workers: int = 1, log=print) -> tuple[list[dict], list[dict]]:
    """Evaluate jobs (pre-filter first, LLM otherwise). Returns (results, failures); never raises per job."""
    prefs = yaml.safe_load(PREFS_PATH.read_text())

    def one(job) -> dict:
        if prefilter:
            skip = prefilter_job(job["title"], job["location"], job["raw_text"], prefs)
            if skip:
                record_prefiltered(job["id"], *skip)
                log(f"  ⏭️  #{job['id']} {job['title']} @ {job['company']}: {skip[0]}")
                return {"job_id": job["id"], "prefiltered": True, "reason": skip[0]}
        log(f"  🔍 Evaluating #{job['id']}: {job['title']} @ {job['company']}")
        ev = evaluate_job(job["id"], job["title"], job["company"], job["raw_text"])
        log(f"     → {ev.fit_score}/100 ({ev.grade}){' ⛔ ' + (ev.dealbreaker_reason or '') if ev.dealbreaker_detected else ''}")
        return {"job_id": job["id"], "prefiltered": False, "evaluation": ev}

    results, failures = [], []

    def safe(job):
        try:
            results.append(one(job))
        except Exception as e:
            failures.append({"job_id": job["id"], "stage": "evaluation", "error": str(e)[:300]})
            log(f"  ❌ Evaluation failed for #{job['id']}: {str(e)[:200]}")

    if workers > 1:
        with ThreadPoolExecutor(workers) as pool:
            list(pool.map(safe, jobs))
    else:
        for job in jobs:
            safe(job)
    return results, failures
