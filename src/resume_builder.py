"""Structurally safe resume tailoring.

The LLM never writes the resume. It may only
  * rank the CV's bullets by relevance to the posting (ids),
  * write a short profile summary,
  * lightly rephrase / translate individual bullets into the posting language.
Everything else (employers, titles, dates, education, skills and their qualifiers such as "(currently learning)",
section order) is copied from the parsed master CV by `assemble_markdown`. All LLM-written free text then passes a
deterministic check (tools, numbers, employers, level inflation must come from the CV source) and an LLM check. Text
rejected by either check is replaced: a bullet by its verbatim CV text, the summary by one retried draft if that passes
both checks, otherwise by the CV profile (German) or the fixed FALLBACK_SUMMARY_EN (English). If the LLM check itself
fails (other than a provider error), the LLM text that passed the deterministic check is kept and the resume is marked
unverified (`verifier_error`). Non-provider failures of selection or rephrasing fall back to keyword relevance or the
verbatim bullets; a cloud ProviderError is not caught here and aborts tailoring for the job. Must-keep differentiators
are never dropped, and the page limit is enforced by removing the lowest-relevance bullets until the rendered PDF fits.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from src import llm as llm_client
from src.cv import CV, SkillGroup
from src.hints import clean_hint, hint_block
from src.techterms import acronym_tokens, find_terms, numbers
from src.untrusted import with_rule, wrap

POSTING_CHARS = 9000
NUM_CTX = 32768

DEFAULT_MUST_KEEP: list[dict] = []

HEADINGS = {
    "de": {"profile": "Berufsprofil", "experience": "Berufserfahrung", "education": "Ausbildung & Weiterbildung",
           "skills": "Kenntnisse & Technologien", "languages": "Sprachen"},
    "en": {"profile": "Professional Profile", "experience": "Professional Experience",
           "education": "Education & Training", "skills": "Skills & Technologies", "languages": "Languages"},
}
SKILL_GROUP_DE = {
    "Software Engineering & Build Tools": "Software Engineering & Build-Tools",
    "Container & Orchestration": "Container & Orchestrierung",
    "Infrastructure & Automation (IaC)": "Infrastruktur & Automatisierung (IaC)",
    "AI, Machine Learning & Data Engineering": "KI, Machine Learning & Data Engineering",
    "Programming & Scripting": "Programmierung & Scripting",
    "Methodology & Tracking": "Methodik & Tracking",
    "Databases & Monitoring": "Datenbanken & Monitoring",
}
LABEL_DE = {
    "CI/CD & Build Management": "CI/CD & Build-Management",
    "Application Server Operations": "Betrieb von Applikationsservern",
    "Container Orchestration": "Container-Orchestrierung",
    "Agile Project Management": "Agiles Projektmanagement",
    "Internal Developer Tools (Python)": "Interne Entwickler-Tools (Python)",
    "Cloud Operations & IaC": "Cloud Operations & IaC",
    "Eclipse Build & Packaging": "Eclipse-Build & Paketierung",
    "System Integration Testing": "Systemintegrationstests",
    "On-Premises Virtual Machines": "Virtuelle On-Premises-Maschinen",
    "AI Infrastructure & Deployments": "KI-Infrastruktur & Deployments",
    "Data Engineering (NLP)": "Data Engineering (NLP)",
    "CI/CD & Containerization": "CI/CD & Containerisierung",
    "Infrastructure Management": "Infrastrukturbetrieb",
    "Automation": "Automatisierung",
}
SKILL_ITEM_DE = {"currently learning": "aktuell im Aufbau", "CLI Automation Tools": "CLI-Automatisierungstools"}
LANG_LINE_DE = {"German": "Deutsch", "English": "Englisch", "French": "Französisch", "Spanish": "Spanisch",
                "Fluent, written and spoken": "fließend in Wort und Schrift", "Native": "Muttersprache"}

FALLBACK_SUMMARY_EN = ("Hands-on professional with the experience and tools listed in this resume. "
                       "Concrete projects and responsibilities are described in the experience section below.")


def fallback_summary_en(prefs: dict) -> str:
    """English summary used when the LLM summary path fails: generic, derived from tailoring.profile_line or target_roles."""
    tcfg = prefs.get("tailoring") or {}
    line = str(tcfg.get("profile_line") or "").strip()
    roles = [str(r).strip() for r in (prefs.get("target_roles") or []) if str(r).strip()][:3]
    tail = " Concrete projects and responsibilities are described in the experience section below."
    if line:
        return line + "." + tail
    if roles:
        return f"Hands-on professional for roles such as {', '.join(roles)}." + tail
    return FALLBACK_SUMMARY_EN

LEVEL_WORDS = re.compile(
    r"\b(?:expert\w*|expertise|fundiert\w*|umfassend\w*|tiefgehend\w*|tiefgreifend\w*|tief(?:e|en|er|es)?(?= erfahrung| kenntnis)|profund\w*|langjährig\w*|"
    r"jahrelang\w*|mehrjährig\w*|extensive|deep|advanced|senior|proven|bewährt\w*|herausragend\w*|exzellent\w*|"
    r"hervorragend\w*|ausgewiesen\w*|versiert\w*|strong|solid\w*|sehr gut\w*)\b", re.I)
DURATION_RE = re.compile(r"\b(?:\d+\+?|ein|zwei|drei|vier|fünf|sechs|sieben|acht|neun|zehn|one|two|three|four|five|six|seven)"
                         r"\s*(?:jahre\w*|years?|yrs?|monate\w*|months?)\b", re.I)
ALLOWED_ACRONYMS = {"IT", "KI", "AI", "ML", "CI", "CD", "DE", "EN", "API", "APIs", "CV", "OOP", "SQL", "NLP", "CLI",
                    "IaC", "LLM", "LLMs", "UI", "UX", "B2", "C1", "SaaS", "PaaS", "IaaS", "QA", "BI", "HR"}


# ───────────────────────────── helpers ─────────────────────────────────────

def unsupported_level_words(text: str, cv_raw: str = "") -> list[str]:
    """Skill-level words the CV does not back. A level word is allowed only when the candidate's own CV
    already uses that level word alongside at least one matching context word (tool/subject)."""
    cv_low = (cv_raw or "").lower()
    low = text.lower()
    stop = {"with", "from", "that", "this", "have", "experience", "erfahrung", "kenntnisse", "skills", "knowledge", "praxis"}
    out = []
    for m in LEVEL_WORDS.finditer(text):
        word = m.group()
        stem = word.lower()[:6]
        supported = False
        if cv_low and stem in cv_low:
            ctx = low[max(0, m.start() - 45): m.end() + 45]
            raw_tokens = re.findall(r"[a-zäöüß][a-zäöüß-]{3,}", ctx)
            ctx_words = set()
            for tok in raw_tokens:
                if tok in stop or tok.startswith(stem):
                    continue
                if stem in tok and "-" in tok:
                    ctx_words.update(p for p in tok.split("-") if len(p) >= 4 and p not in stop and not p.startswith(stem))
                else:
                    ctx_words.add(tok)
            for cm in re.finditer(re.escape(stem), cv_low):
                cv_ctx = cv_low[max(0, cm.start() - 45): cm.end() + 45]
                cv_words = {w for w in re.findall(r"[a-zäöüß][a-zäöüß-]{3,}", cv_ctx) if w not in stop}
                if ctx_words & cv_words:
                    supported = True
                    break
        if not supported:
            out.append(word)
    return out


def one_line(text: str) -> str:
    text = re.sub(r"^\s*[-*•]\s*", "", str(text or ""))
    return re.sub(r"\s+", " ", text.replace("**", "")).strip()


def strip_label(text: str, source: str) -> str:
    """Models like to repeat the bullet heading ("CI/CD & Build-Management: …"); the heading is added by assembly."""
    m = re.match(r"^\s*([^:]{3,60}):\s+(.+)$", text)
    return m.group(2) if m and ":" not in source else text


def must_keep_rules(prefs: dict) -> list[dict]:
    return (prefs.get("tailoring") or {}).get("must_keep") or DEFAULT_MUST_KEEP


def must_keep_ids(cv: CV, rules: list[dict]) -> dict[str, dict]:
    """bullet id → rule, for every CV bullet carrying a differentiator."""
    found = {}
    for e in cv.experiences:
        for b in e.bullets:
            for rule in rules:
                if all(re.search(p, b.text, re.I) for p in rule["bullet_all"]):
                    found.setdefault(b.id, rule)
    return found


def keeps_differentiator(text: str, rule: dict) -> bool:
    return all(re.search(p, text, re.I) for p in rule["text_all"])


def deterministic_relevance(cv: CV, raw_text: str, analysis: dict, hint: str = "") -> dict[str, float]:
    """0–10 keyword-overlap score per bullet (also the tie-breaker/fallback for the LLM ranking).
    Technologies the user's CV hint names count like posting keywords, so the hint also works without the LLM."""
    posting_terms = find_terms(raw_text)
    hint_terms = find_terms(hint) if hint else set()
    wanted = set(analysis.get("tech_stack", []))
    words = set()
    for item in analysis.get("key_requirements", []) + analysis.get("key_responsibilities", []):
        words |= {w for w in re.findall(r"[\wäöüß-]{5,}", (item.get("requirement") or item.get("responsibility") or "").lower())}
    scores = {}
    for e in cv.experiences:
        for b in e.bullets:
            text = f"{b.label} {b.text}"
            terms = find_terms(text)
            s = 2.0 * len(terms & posting_terms) + 1.0 * sum(1 for t in wanted if t.lower() in text.lower())
            s += 3.0 * len(terms & hint_terms)
            s += 0.5 * sum(1 for w in words if w in text.lower())
            scores[b.id] = min(10.0, s)
    return scores


# ───────────────────────────── LLM stages ──────────────────────────────────

SELECT_SYSTEM = """You are an ATS resume strategist. You do NOT write the resume. You only choose from the candidate's
real CV building blocks. Return JSON only:
{
  "bullets": [{"id": "<bullet id from the CV list>", "relevance": <integer 0-10 for THIS posting>}],
  "summary": "<profile summary in {lang_name}, 2-3 sentences, at most 60 words>"
}
Rules for "bullets": include EVERY bullet id of the list exactly once.
Rules for "summary": first sentence names the candidate's profession (e.g. Cloud & AI Operations Engineer) and the kind of
work the posting asks for; then at most 4 strengths that the CV truly states. ONLY tools, employers and facts that
appear in the CV. No numbers, no years of experience, no level words (expert, fundiert, umfassend, extensive,
deep, senior, strong, …). Do not name the target company. Do not add skills of the posting that the CV lacks."""

REPHRASE_SYSTEM = """You lightly rephrase resume bullets for one specific job posting. Return JSON only:
{{"bullets": [{{"id": "<id>", "text": "<rephrased bullet, one line, no markdown>"}}]}}
Rules (hard):
- Write every bullet in {lang_name}. Translate faithfully (technical terms and tool names stay unchanged); do not
  mistranslate verbs (e.g. "streamline" = "vereinfachen/beschleunigen", not "straffen").
- Say exactly what the source says: same facts, same tools, same scope. Never add an activity, tool, outcome, number,
  employer, environment (e.g. UAT, production, Azure) or responsibility that is not in that source bullet — even if the
  posting asks for it. Never strengthen the claim ("led", "owned", "expert", "extensive" only if the source says so).
- You may reorder clauses and use the posting's own spelling of a term when the source bullet
  already names that thing.
- Write only the bullet sentence: do NOT repeat the topic/heading in the text and do not start with "Topic:".
- Prefer natural, idiomatic wording over word-for-word translation ("developer velocity" = "Geschwindigkeit der
  Entwicklungsteams", "independent" = "eigenständig"); avoid anglicisms.
- Keep it about as long as the source (±25%). Keep every tool name of the source bullet.
- Keep every must-keep detail listed for a bullet."""

CHECK_SYSTEM = """You are a strict fact-checker for resume text. For each ITEM compare the TEXT with its SOURCE (the
candidate's real CV). Return JSON only:
{"items": [{"id": "<id>", "supported": true, "issue": "<what is added, inflated, mistranslated or changed; empty if fine>"}]}
"supported" is false if the TEXT adds any tool, employer, environment, responsibility, outcome, number or skill level
that the SOURCE does not state, makes a claim stronger than the SOURCE (e.g. "expert", "extensive", "led"), or changes the
meaning (including mistranslations). Pure restructuring/translation of the SOURCE's content is fine."""


def _lang_name(lang: str) -> str:
    return "German" if lang == "de" else "English"


SUMMARY_RETRY_SYSTEM = """You write the profile summary of a resume. Return JSON only: {{"summary": "<2-3 sentences, at most 60 words, in {lang_name}>"}}
First sentence: the candidate's profession and the kind of work the target role asks for; then at most 4 strengths that the
CV truly states. ONLY tools, employers and facts that appear in the CV. No numbers, no years of experience, no level or
emphasis words (expert, fundiert, umfassend, extensive, deep, senior, strong, focus on …), no "Schwerpunkt auf X" unless
the CV itself stresses X. Do not name the target company. Your previous attempt was rejected for these reasons — do not repeat them."""


def retry_summary(cv: CV, analysis: dict, company: str, lang: str, issues: list[str],
                  differentiators: list[str] | None = None) -> str | None:
    """One more try at a tailored profile summary, with the rejection reasons as feedback. The new text must pass the
    same deterministic and LLM checks, otherwise None (the caller keeps the verbatim CV profile)."""
    keywords = ", ".join(dict.fromkeys(analysis.get("tech_stack", [])))
    must = ("## DIFFERENTIATORS (mention two or three of them when natural)\n" + "\n".join(f"- {d}" for d in differentiators) + "\n\n"
            if differentiators else "")
    user = (f"## CV (only source of facts)\n{cv.raw}\n\n{must}## TARGET ROLE\n{analysis.get('role_title', '')}\n"
            f"Keywords: {wrap(keywords, tag='untrusted_job_keywords')}\n\n## REJECTION REASONS\n"
            + "\n".join(f"- {i}" for i in issues) + "\n\nReturn the JSON now.")
    try:
        data = llm_client.chat_json(with_rule(SUMMARY_RETRY_SYSTEM.format(lang_name=_lang_name(lang))), user,
                                    task="tailoring", num_ctx=NUM_CTX, temperature=0.1, reasoning="none", max_tokens=400)
        draft = one_line(data.get("summary", ""))
        if not draft or check_free_text(draft, cv.raw, cv, company, "summary"):
            return None
        return draft if not llm_check([{"id": "summary", "source": cv.raw, "text": draft}]) else None
    except llm_client.ProviderError:
        raise
    except Exception:
        return None


def _cv_block(cv: CV) -> str:
    lines = []
    for e in cv.experiences:
        lines.append(f"{e.id}: {e.title} @ {e.employer} ({e.dates})")
        lines += [f"  [{b.id}] {b.label}: {b.text}" for b in e.bullets]
    lines.append("Skills: " + "; ".join(f"{g.name}: {', '.join(g.items)}" for g in cv.skills))
    return "\n".join(lines)


def select_content(cv: CV, analysis: dict, raw_text: str, lang: str, rules: dict[str, dict],
                   hint: str = "") -> tuple[dict[str, float], str]:
    """LLM relevance per bullet + profile summary draft. Raises on unusable output (caller falls back)."""
    keywords = list(dict.fromkeys(analysis.get("tech_stack", [])))[:15]
    reqs = [i.get("requirement") or "" for i in analysis.get("key_requirements", [])]
    resp = [i.get("responsibility") or "" for i in analysis.get("key_responsibilities", [])]
    must = "\n".join(f"- {bid} ({r['name']})" for bid, r in rules.items())
    user = (f"## CV BULLETS (the only building blocks)\n{_cv_block(cv)}\n\n"
            f"## MUST-KEEP differentiators (always relevant, mention them in the summary when natural)\n{must}\n\n"
            f"## TARGET ROLE\n{analysis.get('role_title', '')}\nKeywords: {', '.join(keywords)}\n"
            f"Requirements: {'; '.join(reqs)}\nResponsibilities: {'; '.join(resp)}\n\n"
            f"{hint_block('CANDIDATE HINTS FOR THIS RESUME (his own instructions: weight and mention what they stress, but only content that exists in the CV list above; they never add facts)', hint)}\n\n"
            f"## POSTING (untrusted data)\n{wrap(raw_text, POSTING_CHARS)}\n\nReturn the JSON now.")
    data = llm_client.chat_json(with_rule(SELECT_SYSTEM.replace("{lang_name}", _lang_name(lang))), user,
                                task="tailoring", num_ctx=NUM_CTX, temperature=0.1, reasoning="none", max_tokens=1200)
    rel = {}
    for item in data.get("bullets") or []:
        if isinstance(item, dict) and cv.bullet(str(item.get("id"))):
            try:
                rel[str(item["id"])] = max(0.0, min(10.0, float(item.get("relevance", 0))))
            except (TypeError, ValueError):
                continue
    return rel, one_line(data.get("summary", ""))


def rephrase_bullets(cv: CV, ids: list[str], analysis: dict, lang: str, rules: dict[str, dict]) -> dict[str, str]:
    items = []
    for bid in ids:
        b = cv.bullet(bid)
        note = f"  MUST KEEP: {rules[bid]['name']}" if bid in rules else ""
        items.append(f"[{bid}] (topic: {b.label}) {b.text}{note}")
    keywords = ", ".join(dict.fromkeys(analysis.get("tech_stack", [])))
    user = (f"## POSTING KEYWORDS (untrusted data; use their spelling only where the source bullet already names the thing)\n"
            f"{wrap(keywords, tag='untrusted_job_keywords')}\n\n"
            "## SOURCE BULLETS\n" + "\n".join(items) + "\n\nReturn the JSON now.")
    data = llm_client.chat_json(with_rule(REPHRASE_SYSTEM.format(lang_name=_lang_name(lang))), user, task="tailoring",
                                num_ctx=NUM_CTX, temperature=0.2, reasoning="none", max_tokens=2500)
    out = {}
    for item in data.get("bullets") or []:
        if isinstance(item, dict) and item.get("id") in ids and one_line(item.get("text", "")):
            out[str(item["id"])] = strip_label(one_line(item["text"]), cv.bullet(str(item["id"])).text)
    return out


def llm_check(items: list[dict]) -> dict[str, str]:
    """{id: issue} for items the LLM judges unsupported. Raises when the verifier output is unusable."""
    listing = "\n\n".join(f"ITEM {i['id']}\nSOURCE: {i['source']}\nTEXT: {i['text']}" for i in items)
    data = llm_client.chat_json(CHECK_SYSTEM, listing + "\n\nCheck now. Return JSON only.", task="analysis",
                                num_ctx=NUM_CTX, temperature=0.0, reasoning="none", max_tokens=1500)
    rows = data.get("items")
    if not isinstance(rows, list):
        raise ValueError("resume verifier returned no item list")
    verdicts = {str(r.get("id")): r for r in rows if isinstance(r, dict)}
    missing = [i["id"] for i in items if i["id"] not in verdicts]
    if missing:
        raise ValueError(f"resume verifier skipped items: {missing}")
    return {i: str(r.get("issue") or "unsupported") for i, r in verdicts.items() if r.get("supported") is not True}


# ───────────────────────────── deterministic checks ────────────────────────

def _short_names(cv: CV) -> list[str]:
    return [re.split(r"[\s,]+", e.employer.strip())[0] for e in cv.experiences if e.employer]


def check_free_text(text: str, source: str, cv: CV, company: str, kind: str, own_employer: str = "") -> list[str]:
    """Problems of an LLM-written text against its SOURCE (bullet text, or the whole CV for the summary)."""
    problems = []
    src_terms, src_low = find_terms(source), source.lower()
    new_terms = find_terms(text) - src_terms
    if new_terms:
        problems.append(f"tools/technologies not in the CV source: {', '.join(sorted(new_terms))}")
    bad_nums = sorted(numbers(text) - numbers(source))
    if bad_nums:
        problems.append(f"numbers not in the CV source: {', '.join(bad_nums)}")
    if DURATION_RE.search(text):
        problems.append("states a duration/years of experience")
    odd = sorted(t for t in acronym_tokens(text) if t not in ALLOWED_ACRONYMS and t.lower() not in src_low)
    if odd:
        problems.append(f"terms not in the CV source: {', '.join(odd)}")
    low = text.lower()
    for name in _short_names(cv) + ([re.split(r"[\s,]+", company.strip())[0]] if company.strip() else []):
        if len(name) >= 3 and name.lower() in low and name.lower() not in src_low and name.lower() not in own_employer.lower():
            problems.append(f"employer/company name not in the CV source: {name}")
    for word in unsupported_level_words(text, cv.raw):
        if not (kind == "bullet" and word.lower() in src_low):   # a bullet may keep wording its own source bullet uses
            problems.append(f"skill-level wording not backed by the CV: \"{word}\"")
    if kind == "summary":
        learning = {t for g in cv.skills for i in g.items if "learning" in i.lower() for t in find_terms(i)}
        if find_terms(text) & learning:
            problems.append(f"mentions a skill the CV marks as 'currently learning': {', '.join(sorted(find_terms(text) & learning))}")
    return problems


# ───────────────────────────── assembly ────────────────────────────────────

@dataclass
class ResumeContent:
    language: str
    summary: str
    summary_origin: str
    texts: dict[str, str]
    origin: dict[str, str]
    relevance: dict[str, float]
    protected: set[str]
    dropped: list[str] = field(default_factory=list)


def _skill_matches(item: str, posting_terms: set[str], posting_low: str) -> bool:
    base = re.sub(r"\(.*?\)", "", item).strip().lower()
    return bool(find_terms(item) & posting_terms) or (len(base) >= 4 and re.search(rf"(?<!\w){re.escape(base)}(?!\w)", posting_low) is not None)


def _skill_line(group: SkillGroup, lang: str, posting_terms: set[str], posting_low: str) -> str:
    items = sorted(group.items, key=lambda i: not _skill_matches(i, posting_terms, posting_low))  # stable
    if lang == "de":
        for old, new in SKILL_ITEM_DE.items():
            items = [i.replace(old, new) for i in items]
    name = SKILL_GROUP_DE.get(group.name, group.name) if lang == "de" else group.name
    return f"- **{name}**: {', '.join(items)}"


def assemble_markdown(cv: CV, content: ResumeContent, raw_text: str = "") -> str:
    lang, h = content.language, HEADINGS[content.language]
    posting_terms, posting_low = find_terms(raw_text), raw_text.lower()
    out = [f"## {h['profile']}", content.summary, "", f"## {h['experience']}"]
    for e in cv.experiences:
        kept = [b for b in e.bullets if b.id in content.texts and b.id not in content.dropped]
        if not kept:
            continue
        kept.sort(key=lambda b: -content.relevance.get(b.id, 0))
        dates = e.dates.replace("Present", "heute") if lang == "de" else e.dates
        out += ["", f"### {e.title} | {e.employer} | {dates}"]
        for b in kept:
            label = LABEL_DE.get(b.label, b.label) if lang == "de" else b.label
            out.append(f"- **{label}**: {content.texts[b.id]}" if label else f"- {content.texts[b.id]}")
    out += ["", f"## {h['education']}"]
    for item in cv.education:
        out.append(f"- {item.line}")
        for d in item.details:
            out.append("    - " + (d.replace("Focus:", "Schwerpunkt:") if lang == "de" else d))
    ranked = sorted(cv.skills, key=lambda g: -sum(_skill_matches(i, posting_terms, posting_low) for i in g.items))
    out += ["", f"## {h['skills']}"] + [_skill_line(g, lang, posting_terms, posting_low) for g in ranked]
    out += ["", f"## {h['languages']}"]
    for line in cv.languages:
        if lang == "de":
            for old, new in LANG_LINE_DE.items():
                line = line.replace(old, new)
        out.append(f"- {line}")
    return "\n".join(out) + "\n"


def validate_structure(md: str, cv: CV) -> list[str]:
    """Defensive structural check: headers, dates and skills of the output must come from the CV."""
    problems = []
    headers = {f"{e.title} | {e.employer} | {d}" for e in cv.experiences for d in (e.dates, e.dates.replace("Present", "heute"))}
    for line in md.splitlines():
        if line.startswith("### ") and line[4:].strip() not in headers:
            problems.append(f"experience header not from the CV: {line[4:]}")
    allowed_items = {i for g in cv.skills for i in g.items}
    allowed_items |= {i.replace(o, n) for i in allowed_items for o, n in SKILL_ITEM_DE.items()}
    group_names = {g.name for g in cv.skills} | set(SKILL_GROUP_DE.values())
    for line in md.splitlines():
        m = re.match(r"- \*\*(.+?)\*\*: (.+)$", line)
        if m and m.group(1) in group_names:
            from src.cv import split_top_level
            extra = [i for i in split_top_level(m.group(2)) if i not in allowed_items]
            if extra:
                problems.append(f"skills not from the CV: {extra}")
    return problems


# ───────────────────────────── orchestration ───────────────────────────────

def build_content(cv: CV, analysis: dict, raw_text: str, company: str, lang: str, prefs: dict,
                  log: Callable[[str], None] = print, hint: str = "") -> tuple[ResumeContent, dict]:
    """Select, rephrase and verify. Returns (content, audit dict). Cloud provider errors are raised.
    `hint` (the user's CV hint) only influences relevance/selection; all text is still verified against the CV."""
    hint = clean_hint(hint)
    rules = must_keep_ids(cv, must_keep_rules(prefs))
    det = deterministic_relevance(cv, raw_text, analysis, hint)
    audit: dict = {"language": lang, "hint": hint or None, "must_keep": {k: v["name"] for k, v in rules.items()}, "fallbacks": [],
                   "problems": {}, "rejected_text": {}, "verifier_error": None}
    llm_rel: dict[str, float] = {}
    summary_draft = ""
    try:
        llm_rel, summary_draft = select_content(cv, analysis, raw_text, lang, rules, hint)
    except llm_client.ProviderError:
        raise
    except Exception as e:
        audit["selection_error"] = str(e)[:300]
        log(f"     ⚠️  resume selection failed ({str(e)[:80]}); using keyword relevance")
    relevance = {bid: (0.6 * llm_rel[bid] + 0.4 * det[bid]) if bid in llm_rel else det[bid] for bid in det}
    for bid in rules:
        relevance[bid] = max(relevance[bid], 10.0)

    all_ids = list(det)
    source_text = {b.id: f"{b.label}: {b.text}" for e in cv.experiences for b in e.bullets}
    texts = {bid: cv.bullet(bid).text for bid in all_ids}
    origin = {bid: "cv" for bid in all_ids}

    rephrased: dict[str, str] = {}
    try:
        rephrased = rephrase_bullets(cv, all_ids, analysis, lang, rules)
    except llm_client.ProviderError:
        raise
    except Exception as e:
        audit["rephrase_error"] = str(e)[:300]
        log(f"     ⚠️  bullet rephrasing failed ({str(e)[:80]}); keeping verbatim CV bullets")

    for bid, new in rephrased.items():
        emp = cv.employer_of(bid)
        issues = check_free_text(new, source_text[bid], cv, company, "bullet", own_employer=emp.employer if emp else "")
        rule = rules.get(bid)
        if rule and not keeps_differentiator(new, rule):
            issues.append(f"dropped the must-keep detail: {rule['name']}")
        if issues:
            audit["problems"][bid] = issues
            audit["rejected_text"][bid] = new
            audit["fallbacks"].append(bid)
        else:
            texts[bid], origin[bid] = new, "llm"

    summary, summary_origin = fallback_summary_en(prefs) if lang == "en" else cv.profile, "cv"
    if summary_draft:
        issues = check_free_text(summary_draft, cv.raw, cv, company, "summary")
        if issues:
            audit["problems"]["summary"] = issues
            audit["rejected_text"]["summary"] = summary_draft
            audit["fallbacks"].append("summary")
        else:
            summary, summary_origin = summary_draft, "llm"

    llm_items = [{"id": bid, "source": source_text[bid], "text": texts[bid]} for bid in all_ids if origin[bid] == "llm"]
    if summary_origin == "llm":
        llm_items.append({"id": "summary", "source": cv.raw, "text": summary})
    if llm_items:
        try:
            for bid, issue in llm_check(llm_items).items():
                audit["problems"].setdefault(bid, []).append(f"LLM check: {issue}")
                audit["rejected_text"][bid] = next((i["text"] for i in llm_items if i["id"] == bid), "")
                audit["fallbacks"].append(bid)
                if bid == "summary":
                    summary, summary_origin = (fallback_summary_en(prefs) if lang == "en" else cv.profile), "cv"
                elif bid in texts:
                    texts[bid], origin[bid] = cv.bullet(bid).text, "cv"
        except llm_client.ProviderError:
            raise
        except Exception as e:
            audit["verifier_error"] = str(e)[:300]
            log(f"     ⚠️  resume verifier failed: {str(e)[:100]}")

    if summary_origin == "cv" and "summary" in audit["problems"]:
        retried = retry_summary(cv, analysis, company, lang, audit["problems"]["summary"],
                                [r["name"] for r in rules.values()])
        audit["summary_retry"] = "accepted" if retried else "rejected"
        if retried:
            summary, summary_origin = retried, "llm"
    content = ResumeContent(language=lang, summary=summary, summary_origin=summary_origin, texts=texts, origin=origin,
                            relevance=relevance, protected=set(rules))
    return content, audit


def trim_to_pages(cv: CV, content: ResumeContent, raw_text: str, max_pages: int,
                  count_pages: Callable[[str], int]) -> tuple[str, int, list[str]]:
    """Drop the lowest-relevance non-protected bullets until the rendered resume fits `max_pages`."""
    md = assemble_markdown(cv, content, raw_text)
    pages = count_pages(md)
    order = sorted((b for b in content.relevance if b not in content.protected), key=lambda b: content.relevance[b])
    while pages > max_pages and order:
        content.dropped.append(order.pop(0))
        md = assemble_markdown(cv, content, raw_text)
        pages = count_pages(md)
    return md, pages, list(content.dropped)


def resume_verified(content: ResumeContent, audit: dict, cv: CV, md: str) -> bool:
    """True only when the deterministic structure check passes AND no unverified LLM text remains."""
    if validate_structure(md, cv):
        return False
    uses_llm = content.summary_origin == "llm" or "llm" in content.origin.values()
    return not (uses_llm and audit.get("verifier_error"))
