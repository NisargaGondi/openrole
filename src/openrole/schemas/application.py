"""Application question drafts, knock-out warnings, STAR bank, Greenhouse fill."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


KnockoutCategory = Literal[
    "degree",
    "years_experience",
    "work_authorization",
    "sponsorship",
    "salary",
    "other",
]


class ApplicationAnswer(BaseModel):
    question: str
    answer: str
    notes: str | None = None
    star_story_id: str | None = None
    star_score: float | None = None


class KnockoutWarning(BaseModel):
    """Warn-only signal — never a hard block (HITL 2026-08-05 for sponsorship/visa)."""

    category: KnockoutCategory
    severity: Literal["info", "warn"] = "warn"
    source: Literal["jd", "question", "form"] = "jd"
    text: str
    profile_signal: str | None = None
    message: str
    hard_block: bool = False  # always False in Phase 3; reserved for future HITL


class KnockoutScanResult(BaseModel):
    job_id: str
    warnings: list[KnockoutWarning] = Field(default_factory=list)
    scanned_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class StarStory(BaseModel):
    id: str
    title: str
    theme: str = ""
    source: str = ""
    situation: str = ""
    task: str = ""
    action: str = ""
    result: str = ""
    reflection: str = ""
    tags: list[str] = Field(default_factory=list)

    def prose(self) -> str:
        parts = [
            p
            for p in (self.situation, self.task, self.action, self.result, self.reflection)
            if p
        ]
        return " ".join(parts).strip()


class StarMatch(BaseModel):
    question: str
    story_id: str
    title: str
    score: float
    tags: list[str] = Field(default_factory=list)
    prose: str = ""


class StarBank(BaseModel):
    stories: list[StarStory] = Field(default_factory=list)
    synced_at: str | None = None
    source: str = "openrole"

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class GreenhouseFilledField(BaseModel):
    label: str
    selector_hint: str = ""
    value: str
    field_type: str = "text"
    filled: bool = False
    skipped_reason: str | None = None


class GreenhouseFillResult(BaseModel):
    job_id: str
    url: str
    dry_run: bool = False
    headless: bool = True
    filled_fields: list[GreenhouseFilledField] = Field(default_factory=list)
    uploaded_resume: str | None = None
    screenshot_path: str | None = None
    limitations: list[str] = Field(default_factory=list)
    submit_clicked: bool = False  # True only after an explicit guarded submit (submit=true)
    status: str = "ok"

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")


class ApplicationDraft(BaseModel):
    job_id: str
    resume_label: str | None = None
    answers: list[ApplicationAnswer] = Field(default_factory=list)
    tone_notes: str = ""
    knockout_warnings: list[KnockoutWarning] = Field(default_factory=list)
    star_matches: list[StarMatch] = Field(default_factory=list)
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    def to_db_dict(self) -> dict[str, Any]:
        return self.model_dump(mode="json")

    def to_answers_json(self) -> dict[str, Any]:
        return {
            "resume_label": self.resume_label,
            "tone_notes": self.tone_notes,
            "created_at": self.created_at,
            "answers": [a.model_dump() for a in self.answers],
            "knockout_warnings": [w.model_dump() for w in self.knockout_warnings],
            "star_matches": [m.model_dump() for m in self.star_matches],
        }
