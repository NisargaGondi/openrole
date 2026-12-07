"""Structured payloads for career-ops bridge artifacts stored on Job.raw_payload."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


LivenessStatus = Literal["active", "expired", "uncertain"]
LegitimacyTier = Literal["High Confidence", "Proceed with Caution", "Suspicious"]
WorkAuthTier = Literal["sponsors", "not_needed", "unstated", "no_sponsorship"]


class LivenessResult(BaseModel):
    url: str
    result: LivenessStatus = "uncertain"
    reason: str = ""
    code: str = ""
    via: str = ""  # api | browser | bridge
    checked_at: str | None = None


class LivenessPayload(BaseModel):
    """Stored at job.raw_payload['liveness']."""

    status: LivenessStatus = "uncertain"
    checked_at: str | None = None
    results: list[LivenessResult] = Field(default_factory=list)
    source: str = "career_ops_bridge"


class MachineSummary(BaseModel):
    """career-ops Machine Summary YAML → structured fields."""

    company: str = ""
    role: str = ""
    score: float | None = None
    legitimacy_tier: str = ""
    archetype: str = ""
    final_decision: str = ""
    hard_stops: list[str] = Field(default_factory=list)
    soft_gaps: list[str] = Field(default_factory=list)
    top_strengths: list[str] = Field(default_factory=list)
    risk_level: str = ""
    confidence: str = ""
    next_action: str = ""
    work_auth: str = ""
    discard_reasons: list[str] = Field(default_factory=list)
    advertised_comp: str = ""
    risk_summary: dict[str, Any] = Field(default_factory=dict)
    extra: dict[str, Any] = Field(default_factory=dict)


class EvaluationPayload(BaseModel):
    """Stored at job.raw_payload['evaluation']."""

    score: float | None = None
    triage: str | None = None  # PASS | MARGINAL | FAIL | SKIP
    legitimacy_tier: str | None = None
    work_auth: str | None = None
    hard_stops: list[str] = Field(default_factory=list)
    machine_summary: MachineSummary | None = None
    report_markdown: str | None = None
    evaluated_at: str | None = None
    source: str = "openrole_evaluate"
    error: str | None = None


class DocumentsPayload(BaseModel):
    """Stored at job.raw_payload['documents']."""

    skill_gap: dict[str, Any] = Field(default_factory=dict)
    tailored_pdf_path: str | None = None
    cover_letter_path: str | None = None
    cover_letter_text: str | None = None
    keyword_coverage: dict[str, Any] = Field(default_factory=dict)
    generated_at: str | None = None
    source: str = "career_ops_bridge"


class ScoutMergeHit(BaseModel):
    url: str
    company: str = ""
    title: str = ""
    sources: list[str] = Field(default_factory=list)
    score: float | None = None


class ScoutMergePayload(BaseModel):
    """Stored at job.raw_payload['scout_merge'] or scout run meta."""

    sources: list[str] = Field(default_factory=list)
    openrole_count: int = 0
    career_ops_count: int = 0
    merged_count: int = 0
    kept_n: int = 0
    hits: list[ScoutMergeHit] = Field(default_factory=list)
    merged_at: str | None = None
