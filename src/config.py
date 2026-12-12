"""Unified, schema-validated configuration for hunt-the-job (Pydantic v2).

All user-specific profile settings, discovery filters, scoring weights, PDF styling, and LLM
provider routing live in `data/preferences.yaml` (human-readable YAML for CLI/power users and
editable through the Web UI). Missing files fall back to clean, domain-neutral defaults so the
first-run onboarding wizard can launch immediately.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

DATA_DIR = Path(__file__).parent.parent / "data"
PREFS_PATH = DATA_DIR / "preferences.yaml"
RESUME_PATH = DATA_DIR / "master_resume.md"
STRENGTHS_PATH = DATA_DIR / "strengths.yaml"


class CompensationConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    minimum_base_salary: int = Field(default=0, ge=0)
    currency: str = Field(default="USD", min_length=1, max_length=10)


class ScoringWeightsConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    tech_stack_alignment: float = Field(default=0.35, ge=0.0, le=1.0)
    seniority_and_scope: float = Field(default=0.20, ge=0.0, le=1.0)
    location_and_work_style: float = Field(default=0.25, ge=0.0, le=1.0)
    growth_and_ai_relevance: float = Field(default=0.20, ge=0.0, le=1.0)


class PrioritySignalGroup(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    points: int = Field(default=3, ge=0, le=50)
    any: list[str] = Field(default_factory=list)
    all: list[list[str]] = Field(default_factory=list)


class PrioritySignalsConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    max_total_bonus: int = Field(default=15, ge=0, le=50)
    groups: list[PrioritySignalGroup] = Field(default_factory=list)


class AtsBoardEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    provider: str
    slug: str
    name: str = ""


class CareerPageEntry(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    url: str
    link_pattern: str = ""
    allowed_domains: list[str] = Field(default_factory=list)
    allow_private: bool = False


class DiscoveryConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    default_sources: list[str] = Field(
        default_factory=lambda: ["himalayas", "jobicy", "weworkremotely", "themuse", "remotive", "remoteok", "ats_boards"]
    )
    max_age_days: int = Field(default=30, ge=1, le=365)
    request_delay_s: float = Field(default=0.3, ge=0.0, le=10.0)
    per_query_limit: int = Field(default=25, ge=1, le=200)
    radius_km: int = Field(default=50, ge=0, le=500)
    queries: list[str] = Field(default_factory=list)
    locations: list[str] = Field(default_factory=list)
    region_terms: list[str] = Field(default_factory=list)
    region_label: str = Field(default="target region")
    remote_eligible_regions: list[str] = Field(
        default_factory=lambda: ["worldwide", "anywhere", "global"]
    )
    include_remote: bool = True
    title_must_match_any: list[str] = Field(default_factory=list)
    title_exclude: list[str] = Field(default_factory=list)
    tag_keywords: list[str] = Field(default_factory=list)
    ats_boards: list[AtsBoardEntry] = Field(default_factory=list)
    career_pages: list[CareerPageEntry] = Field(default_factory=list)
    source_options: dict[str, dict[str, Any]] = Field(default_factory=dict)
    user_agent: str = ""


class PdfConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    subtitle: str = ""
    location: str = ""
    accent_color: str = ""
    font_family: str = ""


class EvaluationConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    experience_field: str = ""
    role_keywords: list[str] = Field(default_factory=list)
    differentiators: list[str] = Field(default_factory=list)


class MustKeepRule(BaseModel):
    model_config = ConfigDict(extra="allow")

    name: str
    bullet_all: list[str] = Field(default_factory=list)
    text_all: list[str] = Field(default_factory=list)


class TailoringConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    threshold_score: int = Field(default=75, ge=0, le=100)
    max_resume_pages: int = Field(default=2, ge=1, le=5)
    include_cover_letter: bool = True
    output_language: str = Field(default="auto")
    profile_line: str = ""
    availability: str = ""
    letter_style: list[str] = Field(
        default_factory=lambda: [
            "Use a direct, warm, confident first-person voice with natural professional language.",
            "Open with a concrete connection between the role and relevant experience, not a generic introduction.",
            "Use a small number of specific hands-on examples rather than repeating lists of skills.",
            "Explain why this particular role or product is attractive when the posting supports it.",
            "Acknowledge an important gap honestly and relate it to adjacent evidence without exaggeration.",
            "End with a simple invitation to discuss the work.",
        ]
    )
    must_keep: list[MustKeepRule] = Field(default_factory=list)

    @field_validator("output_language")
    @classmethod
    def check_language(cls, v: str) -> str:
        val = (v or "auto").strip().lower()
        if val not in ("auto", "en", "de"):
            raise ValueError("output_language must be 'auto', 'en', or 'de'")
        return val


class StrataConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    base_url: str = "http://127.0.0.1:8080/v1"
    api_key: str = "strata"
    auto_start: bool = True
    startup_timeout_s: int = Field(default=180, ge=5, le=600)
    strata_bin: str = ""
    profile: str = ""
    profile_dir: str = ""
    model: str = ""
    models: dict[str, str] = Field(default_factory=dict)
    server_args: list[str] = Field(default_factory=list)


class LlamaCppConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    base_url: str = "http://127.0.0.1:8080/v1"
    api_key: str = "llama"
    auto_start: bool = True
    startup_timeout_s: int = Field(default=120, ge=5, le=600)
    server_bin: str = ""
    model_path: str = ""
    model: str = ""
    models: dict[str, str] = Field(default_factory=dict)
    server_args: list[str] = Field(default_factory=list)


class VertexConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    project_id: str = ""
    location: str = "global"
    model: str = ""
    oauth_client_id: str = ""
    oauth_client_secret: str = ""


class OpenRouterConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    base_url: str = "https://openrouter.ai/api/v1"
    api_key: str = ""
    model: str = ""


class EmbeddingsConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    base_url: str = ""
    api_key: str = ""
    model: str = ""


class LlmConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    providers: dict[str, str] = Field(
        default_factory=lambda: {
            "evaluation": "llamacpp",
            "analysis": "llamacpp",
            "tailoring": "llamacpp",
            "outreach": "llamacpp",
        }
    )
    llamacpp: LlamaCppConfig = Field(default_factory=LlamaCppConfig)
    strata: StrataConfig = Field(default_factory=StrataConfig)
    vertex: VertexConfig = Field(default_factory=VertexConfig)
    openrouter: OpenRouterConfig = Field(default_factory=OpenRouterConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    reasoning_effort: str | None = "none"
    idle_shutdown_s: int = Field(default=300, ge=0, le=86400)
    num_predict: int = Field(default=3072, ge=256, le=32768)
    think_budget: int = Field(default=2048, ge=0, le=16384)
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_s: int = Field(default=900, ge=10, le=3600)


class PrefilterConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    enabled: bool = True
    min_keyword_hits: int = Field(default=2, ge=0, le=50)
    relevance_keywords: list[str] = Field(default_factory=list)


class HuntConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    min_score: int | None = Field(default=None, ge=0, le=100)
    workers: int = Field(default=1, ge=1, le=16)
    auto_approve: bool = False
    prefilter: PrefilterConfig = Field(default_factory=PrefilterConfig)


class ApplyConfig(BaseModel):
    """Optional automated / guided application profile (auto-falls back to Master CV contact fields)."""

    model_config = ConfigDict(extra="allow")

    enabled: bool = False
    default_mode: str = Field(default="guided")  # dry_run | guided | auto_submit
    first_name: str = ""
    last_name: str = ""
    email: str = ""
    phone: str = ""
    location: str = ""
    linkedin_url: str = ""
    github_url: str = ""
    portfolio_url: str = ""
    work_authorization: str = ""
    requires_sponsorship: bool | None = None
    notice_period: str = ""

    @field_validator("default_mode")
    @classmethod
    def check_mode(cls, v: str) -> str:
        val = (v or "guided").strip().lower()
        if val not in ("dry_run", "guided", "auto_submit"):
            raise ValueError("default_mode must be 'dry_run', 'guided', or 'auto_submit'")
        return val


class PreferencesConfig(BaseModel):
    """Top-level schema for data/preferences.yaml."""

    model_config = ConfigDict(extra="allow")

    target_roles: list[str] = Field(default_factory=list)
    role_preferences: list[str] = Field(default_factory=list)
    target_locations: list[str] = Field(default_factory=list)
    compensation: CompensationConfig = Field(default_factory=CompensationConfig)
    dealbreakers: list[str] = Field(default_factory=list)
    scoring_weights: ScoringWeightsConfig = Field(default_factory=ScoringWeightsConfig)
    priority_signals: PrioritySignalsConfig = Field(default_factory=PrioritySignalsConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    pdf: PdfConfig = Field(default_factory=PdfConfig)
    evaluation: EvaluationConfig = Field(default_factory=EvaluationConfig)
    tailoring: TailoringConfig = Field(default_factory=TailoringConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    hunt: HuntConfig = Field(default_factory=HuntConfig)
    apply: ApplyConfig = Field(default_factory=ApplyConfig)


def validate_preferences(data: dict[str, Any] | None) -> dict[str, Any]:
    """Validate and normalize a preferences dict against PreferencesConfig."""
    model = PreferencesConfig.model_validate(data or {})
    return model.model_dump(mode="python")


def load_preferences(path: Path | None = None) -> dict[str, Any]:
    """Load preferences YAML; returns validated defaults when the file is missing."""
    p = path or PREFS_PATH
    if not p.exists():
        return PreferencesConfig().model_dump(mode="python")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return validate_preferences(raw)


def save_preferences(data: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Validate and persist preferences YAML cleanly."""
    validated = validate_preferences(data)
    p = path or PREFS_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(validated, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return validated


def is_onboarded(resume_path: Path | None = None, prefs_path: Path | None = None) -> bool:
    """True when the user has both a non-empty master CV and at least one target role configured."""
    rp = resume_path or RESUME_PATH
    pp = prefs_path or PREFS_PATH
    if not rp.exists() or not pp.exists():
        return False
    if len(rp.read_text(encoding="utf-8").strip()) < 40:
        return False
    try:
        prefs = load_preferences(pp)
    except Exception:
        return False
    return bool(prefs.get("target_roles"))
