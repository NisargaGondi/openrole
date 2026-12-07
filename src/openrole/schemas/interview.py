"""Structured payloads for interview prep packs and follow-up cadence drafts.

Stored on Job.raw_payload['interview_prep'] and Job.raw_payload['followups'].
Draft-only — never implies Gmail/LinkedIn send.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


FollowupChannel = Literal["email", "linkedin", "other"]
FollowupStatus = Literal["draft", "scheduled", "sent", "skipped", "cancelled"]
FollowupKind = Literal[
    "applied_first",
    "applied_subsequent",
    "responded",
    "interview_thankyou",
    "custom",
]


class LikelyQuestion(BaseModel):
    audience: str = ""  # recruiter-screen | hiring-manager | peer-tech | panel-mixed
    question: str
    tag: str = "[inferred from JD]"  # or sourced citation
    answer_angle: str = ""


class StarMapping(BaseModel):
    audience: str = ""
    topic: str
    story_title: str = ""
    fit: Literal["strong", "partial", "none"] = "partial"
    gap_note: str = ""
    cv_anchor: str = ""


class InterviewPrepPayload(BaseModel):
    """Stored at job.raw_payload['interview_prep']."""

    company: str = ""
    role: str = ""
    process_overview: str = ""
    audience_map: list[str] = Field(default_factory=list)
    likely_questions: list[LikelyQuestion] = Field(default_factory=list)
    star_mapping: list[StarMapping] = Field(default_factory=list)
    gaps_to_address: list[str] = Field(default_factory=list)
    markdown: str = ""
    markdown_path: str | None = None
    generated_at: str | None = None
    source: str = "openrole_interview_prep"
    extra: dict[str, Any] = Field(default_factory=dict)


class FollowupItem(BaseModel):
    """One scheduled / drafted follow-up touch."""

    id: str
    kind: FollowupKind = "applied_first"
    channel: FollowupChannel = "email"
    due_at: str  # YYYY-MM-DD
    subject: str = ""
    body: str = ""
    status: FollowupStatus = "draft"
    sequence: int = 1  # 1-based touch number within kind family
    notes: str = ""
    drafted_at: str | None = None


class FollowupsPayload(BaseModel):
    """Stored at job.raw_payload['followups']."""

    items: list[FollowupItem] = Field(default_factory=list)
    cadence: dict[str, int] = Field(default_factory=dict)
    tracker_status: str = ""
    applied_date: str | None = None
    seeded_at: str | None = None
    source: str = "openrole_followup_cadence"
