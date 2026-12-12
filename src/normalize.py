"""Shared job-posting normalization: HTML→text, filters, dedupe keys, location/language gates."""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from bs4 import BeautifulSoup

UNDISCLOSED_EMPLOYER = "Undisclosed employer"
TITLE_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"']+", re.I)


def title_has_url(title: str) -> bool:
    return bool(TITLE_URL.search(title or ""))


def without_title_urls(text: str) -> str:
    return TITLE_URL.sub("", text or "")


@dataclass
class Posting:
    """A job posting in the common shape every source is normalized into."""
    title: str
    company: str
    url: str | None
    source: str
    location: str = ""
    body: str = ""
    published: datetime | None = None
    remote: bool | None = None          # True = FULLY remote (not "hybrid possible"), False = explicitly on-site, None = unknown
    work_style: str = "Not stated"
    contract: str = "n/a"
    salary: str = "not stated"
    company_note: str = ""
    tags: str = ""                      # extra text (board categories/tags) usable by the title filter
    pregate_location: bool = False      # list data already has an authoritative location/remote flag
    fetch_detail: Callable[["Posting"], None] | None = field(default=None, repr=False)


# ───────────────────────────── text cleanup ────────────────────────────────

_BLOCK_TAGS = ("p", "div", "br", "ul", "ol", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "table")


def fix_mojibake(text: str) -> str:
    """Repair UTF-8 text that was mis-decoded as Latin-1 (e.g. 'â\x80\x99' → '’')."""
    if "Ã" in text or "â\x80" in text:
        try:
            return text.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return text
    return text


_TAG_LEFTOVER = re.compile(r"</?[a-zA-Z][a-zA-Z0-9-]*(?:\s[^<>]{0,200})?/?>|&(?:lt|gt|amp|nbsp|quot|#\d+);", re.I)


def _html_once(raw: str) -> str:
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for li in soup.find_all("li"):
        li.insert(0, "- ")
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.insert_before("\n")
        tag.insert_after("\n")
    return soup.get_text().replace("\xa0", " ").replace("\u200b", "")


def html_to_text(raw: str | None) -> str:
    """HTML → clean plain text with '- ' bullets.

    Some APIs return entity-escaped HTML, or escaped HTML nested inside literal tags (`<p>&lt;p&gt;&lt;strong&gt;…`).
    The text is therefore re-parsed until no tag or entity remains (bounded to 4 rounds); anything still tag-like
    after that is stripped.
    """
    if not raw:
        return ""
    text = fix_mojibake(raw)
    for _ in range(4):
        text = _html_once(text)
        if not _TAG_LEFTOVER.search(text):
            break
    else:
        text = _TAG_LEFTOVER.sub(" ", text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for i, ln in enumerate(lines) if not (
        ln == "" and i and lines[i - 1].startswith("- ") and (lines[i + 1:] or [""])[0].startswith("- "))]
    text = "\n".join(lines)
    text = re.sub(r"\n- *\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def parse_date(value) -> datetime | None:
    """ISO strings, 'YYYY-MM-DD HH:MM:SS UTC', or epoch seconds/milliseconds → aware UTC datetime."""
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, (int, float)) or re.fullmatch(r"\d{9,13}", str(value)):
            num = float(value)
            return datetime.fromtimestamp(num / 1000 if num > 1e11 else num, tz=UTC)
        s = str(value).strip().replace(" UTC", "+00:00").replace("Z", "+00:00")
        s = re.sub(r"^(\d{4}-\d{2}-\d{2}) (\d)", r"\1T\2", s)
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def format_salary(low=None, high=None, currency: str = "EUR", period: str = "") -> str:
    def num(v):
        try:
            f = float(v)
            return f"{f:,.0f}".replace(",", ".") if f else None
        except (TypeError, ValueError):
            return None
    lo, hi = num(low), num(high)
    if not lo and not hi:
        return "not stated"
    span = lo if lo == hi or not hi else (hi if not lo else f"{lo}–{hi}")
    return f"{span} {currency or ''}{('/' + period) if period else ''}".strip()


def build_raw_text(p: Posting) -> str:
    """Header block + body: the text the evaluator and tailor read."""
    published = p.published.date().isoformat() if p.published else "n/a"
    header = [
        f"Title: {p.title}",
        f"Company: {p.company}" + (f"  ({p.company_note})" if p.company_note else ""),
        f"Location: {p.location or 'Unknown'}",
        f"Work style: {'Remote' if p.remote and p.work_style.lower().startswith('not stated') else p.work_style}",
        f"Contract: {p.contract}",
        f"Salary information: {p.salary}",
        f"Published: {published}",
        f"Source URL: {p.url or 'n/a'}",
        "",
    ]
    return "\n".join(header) + p.body.strip()


# ───────────────────────────── title filter ────────────────────────────────

def _term_matches(term: str, text: str) -> bool:
    """Substring match; short tokens (<=3 chars, e.g. 'ios', 'sre') and terms written 'word:xyz' must be whole words."""
    term = term.lower()
    whole = term.startswith("word:")
    term = term.removeprefix("word:")
    if whole or len(term) <= 3:
        return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text) is not None
    return term in text


def title_passes_filter(title: str, cfg: dict, extra_text: str = "") -> bool:
    """Exclusions apply to the title only. Inclusions match the title, or board tags/categories
    but only for the narrower `tag_keywords` list (generic tags like 'AI' or 'Cloud' are too noisy)."""
    t = title.lower()
    if any(_term_matches(x, t) for x in cfg.get("title_exclude", [])):
        return False
    includes = cfg.get("title_must_match_any", [])
    if not includes or any(_term_matches(x, t) for x in includes):
        return True
    tags = extra_text.lower()
    return bool(tags) and any(_term_matches(x, tags) for x in cfg.get("tag_keywords", []))


# ───────────────────────────── dedupe keys ─────────────────────────────────

_GENDER_PAREN = re.compile(
    r"[(\[{][^)\]}]{0,40}?(?:\b[mwfd]\s*[/|\\,]\s*[mwfdxi]\b|\bgn\b|all genders|alle geschlechter|divers)[^)\]}]{0,40}?[)\]}]",
    re.I)
_GENDER_BARE = re.compile(r"(?<!\w)(?:[mwfd]\s*[/|]\s*[mwfdxi](?:\s*[/|]\s*[mwfdxi])?|gn)(?!\w)", re.I)
_GENDER_SUFFIX = re.compile(r"(?<=\w)(?:[*:_]|/)in(?:nen)?\b", re.I)
_LEGAL_FORMS = {"gmbh", "ag", "se", "kg", "kgaa", "co", "mbh", "inc", "ltd", "llc", "limited", "corp",
                "corporation", "plc", "sa", "bv", "nv", "ug", "ohg", "und", "and", "the",
                "international", "global", "europe", "uk", "us", "usa", "france", "deutschland", "germany"}


def _fold(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in text if not unicodedata.combining(c))


def normalize_title(title: str) -> str:
    """Lowercase, strip gender markers (m/w/d, :in, *), punctuation and accents."""
    t = _GENDER_PAREN.sub(" ", title)
    t = _GENDER_BARE.sub(" ", t)
    t = _GENDER_SUFFIX.sub("", t)
    t = _fold(t).replace("*", " ")
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", t)).strip()


def normalize_company(company: str) -> str:
    c = re.sub(r"[^\w]+", " ", _fold(company))
    tokens = [w for w in c.split() if w not in _LEGAL_FORMS]
    return " ".join(tokens)


def dedupe_key(company: str, title: str) -> str | None:
    """Stable company+title key shared across boards; None when the employer is undisclosed."""
    if not company or company == UNDISCLOSED_EMPLOYER:
        return None
    nc, nt = normalize_company(company), normalize_title(title)
    return f"{nc}|{nt}" if nc and nt else None


_LOC_NOISE = {"remote", "home", "office", "hybrid", "unknown", "n/a", "worldwide", "europe", "eu", "emea", "dach",
              "und", "and", "oder", "or", "kein", "tage", "days", "on", "site", "onsite", "vor", "ort", "mobil",
              "mobiles", "arbeiten", "only", "global", "anywhere"}


def location_tokens(location: str | None) -> set[str]:
    """City-level tokens of a location string (accent-folded; country/region/remote words dropped)."""
    words = re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", _fold(location or ""))
    return {_CITY_ALIAS.get(w, w) for w in words if w not in _LOC_NOISE and len(w) > 2}


def _primary_city(location: str | None) -> str | None:
    """First city-like token before comma/semicolon, accent-folded, if not noise."""
    if not location:
        return None
    head = re.split(r"[,;|(/]", location)[0].strip()
    words = re.findall(r"[^\W\d_]+(?:[-'][^\W\d_]+)*", _fold(head))
    kept = [_CITY_ALIAS.get(w, w) for w in words if w not in _LOC_NOISE and len(w) > 2]
    return kept[0] if kept else None


def locations_overlap(a: str | None, b: str | None) -> bool:
    """Same job if the sites share a city, or if either side names no city (empty / remote-only is ambiguous)."""
    ta, tb = location_tokens(a), location_tokens(b)
    if not ta or not tb:
        return True
    cities_a = {t for t in ta if t in _CITY_FOLDED}
    cities_b = {t for t in tb if t in _CITY_FOLDED}
    if cities_a and cities_b:
        return bool(cities_a & cities_b)
    ca, cb = _primary_city(a), _primary_city(b)
    if ca and cb and ca != cb and ";" not in (a or "") and ";" not in (b or ""):
        return False
    return bool(ta & tb)


def merge_locations(a: str | None, b: str | None, preferred_terms: list[str] | None = None) -> str:
    """Union of two location strings, preferred sites first; keeps the original spelling."""
    parts = [p.strip() for p in re.split(r"[;|]", f"{a or ''};{b or ''}") if p.strip() and p.strip().lower() not in ("unknown", "n/a")]
    seen, out = set(), []
    for p in parts:
        if p.lower() not in seen:
            seen.add(p.lower())
            out.append(p)
    pref = [t.lower() for t in (preferred_terms or []) if t]
    if pref:
        out.sort(key=lambda p: not _has_term(p.lower(), pref))
    return "; ".join(out)


# ───────────────────────────── language gate ───────────────────────────────

_DE_WORDS = set("und der die das mit für wir du sie ein eine einen bei ist von zu auf nicht deine dein dich uns "
                "oder im den dem des als auch werden sind aus nach über ihre ihr unser unsere aufgaben "
                "profil bieten bist wenn kannst haben".split())
_EN_WORDS = set("and the with for you we of to in our will is are as on your be an or at by from this that "
                "have has team experience work role".split())


def detect_language(text: str) -> str:
    """'de', 'en', or 'other' from stop-word density of the first ~2500 chars."""
    words = re.findall(r"[a-zäöüß]+", text[:2500].lower())
    if len(words) < 30:
        return "unknown"
    de = sum(w in _DE_WORDS for w in words) / len(words)
    en = sum(w in _EN_WORDS for w in words) / len(words)
    if max(de, en) < 0.08:
        return "other"
    return "de" if de >= en else "en"


# ───────────────────────────── location gate ───────────────────────────────

_CITY_ALIAS = {
    "muenchen": "munchen", "munich": "munchen", "koeln": "koln", "cologne": "koln",
    "nuernberg": "nurnberg", "nuremberg": "nurnberg", "hanover": "hannover", "muenster": "munster",
    "wuerzburg": "wurzburg", "luebeck": "lubeck", "vienna": "wien", "zurich": "zurich",
    "warschau": "warsaw", "prag": "prague", "lissabon": "lisbon", "mailand": "milan",
}

# Neutral global gazetteer of major cities, states/provinces, and countries used purely to recognize
# when a posting names a specific geographic location (so we can distinguish "named place outside the
# user's configured target region" from "no location stated / unclear"). No country is treated as default.
KNOWN_PLACES = [
    # Europe
    "berlin", "münchen", "muenchen", "munich", "hamburg", "frankfurt", "stuttgart", "karlsruhe",
    "nürnberg", "nuernberg", "nuremberg", "hannover", "hanover", "leipzig", "dresden", "bremen",
    "mannheim", "heidelberg", "freiburg", "ulm", "augsburg", "wiesbaden", "mainz", "darmstadt",
    "kiel", "rostock", "potsdam", "erfurt", "jena", "magdeburg", "kassel", "würzburg", "regensburg",
    "ingolstadt", "saarbrücken", "braunschweig", "wolfsburg", "lübeck", "koblenz", "trier",
    "oldenburg", "osnabrück", "göttingen", "chemnitz", "köln", "koeln", "cologne", "essen",
    "dortmund", "bochum", "duisburg", "bonn", "wuppertal", "bielefeld", "münster", "muenster",
    "aachen", "paderborn", "leverkusen", "bayern", "bavaria", "baden-württemberg", "hessen",
    "niedersachsen", "sachsen", "thüringen", "brandenburg", "schleswig", "mecklenburg",
    "rheinland-pfalz", "saarland",
    "uk", "united kingdom", "london", "manchester", "edinburgh", "bristol", "cambridge", "oxford",
    "ireland", "dublin", "france", "paris", "lyon", "bordeaux", "marseille", "toulouse", "nantes",
    "lille", "netherlands", "amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague", "den haag",
    "belgium", "brussels", "brüssel", "antwerp", "luxembourg", "switzerland", "schweiz", "zürich",
    "zurich", "geneva", "genf", "basel", "bern", "lausanne", "zug", "austria", "wien", "vienna",
    "graz", "salzburg", "innsbruck", "linz", "spain", "madrid", "barcelona", "valencia", "portugal",
    "lisbon", "lissabon", "porto", "italy", "milan", "mailand", "rome", "turin", "poland", "warsaw",
    "warschau", "krakow", "krakau", "wroclaw", "gdansk", "czech", "prague", "prag", "hungary",
    "budapest", "romania", "bucharest", "cluj", "bulgaria", "sofia", "greece", "athens", "sweden",
    "stockholm", "gothenburg", "denmark", "copenhagen", "norway", "oslo", "finland", "helsinki",
    "estonia", "tallinn", "latvia", "riga", "lithuania", "vilnius", "serbia", "ukraine", "turkey",
    "istanbul",
    # Americas
    "usa", "u.s.", "united states", "new york", "san francisco", "seattle", "austin", "boston",
    "chicago", "atlanta", "dallas", "denver", "los angeles", "miami", "washington", "portland",
    "california", "texas", "massachusetts", "north carolina", "south carolina", "virginia",
    "florida", "ohio", "michigan", "new jersey", "pennsylvania", "illinois", "colorado", "oregon",
    "arizona", "minnesota", "maryland", "utah", "nevada", "canada", "toronto", "vancouver",
    "montreal", "ottawa", "ontario", "quebec", "british columbia", "alberta", "mexico", "brazil",
    "sao paulo", "argentina", "colombia", "chile", "latam", "americas", "north america", "south america",
    # APAC & MEA
    "india", "bangalore", "bengaluru", "hyderabad", "pune", "mumbai", "delhi", "singapore",
    "australia", "sydney", "melbourne", "new south wales", "new zealand", "japan", "tokyo",
    "south korea", "seoul", "china", "shanghai", "beijing", "apac", "asia", "philippines",
    "pakistan", "vietnam", "thailand", "malaysia", "indonesia", "israel", "tel aviv",
    "united arab emirates", "uae", "dubai", "saudi arabia", "qatar", "egypt", "kenya",
    "nigeria", "south africa",
]

# ISO 3166 alpha-2 country codes appearing as "City, XX" (case-sensitive uppercase tokens;
# ambiguous English words like IN/IT/NO/OR are excluded).
COUNTRY_CODES = set("""DE US CA GB UK FR ES PT NL BE LU IE CH AT PL CZ SK HU RO BG GR SE DK FI IS EE LV LT HR SI RS UA TR
IL AE SA QA EG KE NG ZA AU NZ JP CN KR SG BR MX AR CO CL PE PH PK ID VN TH MY""".split())

_CITY_FOLDED = {_CITY_ALIAS.get(_fold(t), _fold(t)) for t in KNOWN_PLACES if " " not in t}
_REMOTE_LOC_RE = re.compile(
    r"remote|work from home|telecommut|anywhere|überall|distributed|"
    r"(?:100\s?%|fully|voll(?:ständig)?|komplett)\s*(?:home\s?-?office|mobil)", re.I,
)
_REMOTE_ONLY_RE = re.compile(r"^\W*(?:remote|home\s?-?office|mobile?s? (?:arbeiten|office))\W*$", re.I)
_REMOTE_BODY_RE = re.compile(
    r"(?:100\s?%|fully|voll(?:ständig)?|komplett|full)[\s-]*remote|remote[\s-]*(?:first|only)|work from anywhere|"
    r"(?:bundes|nation)weit(?:es?)?\s+(?:remote|home\s?-?office|mobil)|"
    r"(?:vollständig|komplett|zu 100\s?%)\s+(?:im\s+)?(?:home\s?-?office|mobil)|^work style:\s*remote",
    re.I | re.M,
)
_GLOBAL_REMOTE_TERMS = ("worldwide", "anywhere", "global")
_NEGATED_REMOTE_RE = re.compile(
    r"\b(?:kein(?:e|en|er)?|ohne|no|not|nicht|without)\s+(?:\w+\s+){0,2}?(?:remote|home\s?-?office|mobile?s? arbeiten)"
    r"|(?:remote|home\s?-?office)\s+(?:is\s+)?(?:nicht|not)\s+(?:möglich|possible|offered|available)", re.I,
)


def _has_term(text: str, terms) -> bool:
    return any(re.search(rf"(?<![\w-]){re.escape(t)}(?![\w-])", text) for t in terms if t)


def _country_codes(segment: str) -> set[str]:
    return {tok for tok in re.findall(r"(?<![\w.])[A-Z]{2}(?![\w.])", segment) if tok in COUNTRY_CODES}


def _matches_eligible(seg: str, low: str, eligible_terms: list[str]) -> bool:
    if _has_term(low, eligible_terms):
        return True
    upper_eligible = {t.upper() for t in eligible_terms if len(t) == 2 and t.isalpha()}
    return bool(upper_eligible and (_country_codes(seg) & upper_eligible))


KNOWN_COUNTRIES_REGIONS = [
    "uk", "united kingdom", "ireland", "france", "netherlands", "belgium", "luxembourg", "switzerland", "schweiz",
    "austria", "spain", "portugal", "italy", "poland", "czech", "hungary", "romania", "bulgaria", "greece",
    "sweden", "denmark", "norway", "finland", "estonia", "latvia", "lithuania", "serbia", "ukraine", "turkey",
    "usa", "u.s.", "united states", "canada", "mexico", "brazil", "argentina", "colombia", "chile", "latam",
    "americas", "north america", "south america", "india", "singapore", "australia", "new zealand", "japan",
    "south korea", "china", "apac", "asia", "philippines", "pakistan", "vietnam", "thailand", "malaysia",
    "indonesia", "israel", "united arab emirates", "uae", "saudi arabia", "qatar", "egypt", "kenya",
    "nigeria", "south africa",
]

def _segment_verdict(seg: str, target_terms: list[str], remote_global: bool, label: str,
                     eligible_terms: list[str], has_remote_filter: bool) -> tuple[bool, str]:
    low = seg.lower()
    if target_terms and _has_term(low, target_terms):
        return True, label.lower()
    seg_remote = bool(_REMOTE_LOC_RE.search(low)) or bool(_REMOTE_ONLY_RE.match(low))
    remote_signal = remote_global or seg_remote
    codes = _country_codes(seg)
    target_codes = {t.upper() for t in target_terms if len(t) == 2 and t.isalpha()}
    other_place = _has_term(low, KNOWN_PLACES) or bool(codes - target_codes)
    other_country = _has_term(low, KNOWN_COUNTRIES_REGIONS) or bool(codes - target_codes)
    eligible = _matches_eligible(seg, low, eligible_terms)
    if remote_signal:
        if seg_remote and other_country and not eligible and (has_remote_filter or target_terms):
            return False, f"remote restricted outside {label}"
        return True, "remote"
    if not target_terms:
        return True, "no region filter"
    if other_place:
        return False, f"on-site outside {label}"
    return True, "unclear — kept for evaluation"


def location_verdict(
    location: str,
    title: str = "",
    body: str = "",
    remote: bool | None = None,
    preferred_locations: list[str] | None = None,
    region_terms: list[str] | None = None,
    region_label: str = "target region",
    remote_eligible_regions: list[str] | None = None,
) -> tuple[bool, str]:
    """Cheap, region-agnostic location gate: (keep?, reason).

    Postings matching `region_terms` or `preferred_locations`, or eligible fully-remote postings,
    pass; clear on-site postings outside the configured target region are rejected. When neither
    `region_terms` nor `preferred_locations` is configured, postings are kept for the evaluator.
    """
    target_terms = [t.strip().lower() for t in (region_terms or []) if t and t.strip()]
    target_terms += [t.strip().lower() for t in (preferred_locations or []) if t and t.strip()]
    has_remote_filter = bool(remote_eligible_regions)
    eligible_terms = list(_GLOBAL_REMOTE_TERMS)
    eligible_terms += [t.strip().lower() for t in (remote_eligible_regions or []) if t and t.strip()]
    eligible_terms += target_terms

    title_low = _NEGATED_REMOTE_RE.sub(" ", title.lower())
    body_clean = _NEGATED_REMOTE_RE.sub(" ", body[:4000])
    posting_remote = (
        remote is True
        or bool(_REMOTE_LOC_RE.search(title_low))
        or bool(_REMOTE_BODY_RE.search(body_clean))
    )
    loc_clean = _NEGATED_REMOTE_RE.sub(" ", location)
    segments = [x for x in re.split(r"[;|]", loc_clean) if x.strip()] or [""]
    verdicts = [
        _segment_verdict(seg, target_terms, posting_remote, region_label, eligible_terms, has_remote_filter)
        for seg in segments
    ]
    for ok, why in verdicts:
        if ok:
            return True, why
    return False, verdicts[0][1]


def remote_region_ok(candidate_location: str, eligible_regions: list[str] | None = None) -> bool:
    """For worldwide remote boards: does the required location match the candidate's eligible regions?"""
    loc = (candidate_location or "").strip()
    if not loc:
        return True
    terms = list(_GLOBAL_REMOTE_TERMS) + [t.strip().lower() for t in (eligible_regions or []) if t and t.strip()]
    return _matches_eligible(loc, loc.lower(), terms)
