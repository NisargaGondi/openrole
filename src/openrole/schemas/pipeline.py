"""Pipeline run configuration for LangGraph orchestration."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PipelineOptions(BaseModel):
    """Which stages to run in a full job pipeline."""

    run_people: bool = True
    run_research: bool = True
    run_outreach: bool = True
    run_resume: bool = True
    run_application: bool = False
    include_careershift: bool = False
    # career-ops Approach B stages (Qualify + Docs + Apply assist)
    run_liveness: bool = True
    run_evaluate: bool = True
    run_tailor_pdf: bool = False
    run_cover: bool = False
    run_interview_prep: bool = False
    run_form_fill: bool = False

    research_limit: int = Field(default=10, ge=1, le=15)
    max_draft_iterations: int = Field(default=3, ge=1, le=5)
    resume_label: str | None = None
    resume_labels: list[str] | None = None
    application_questions: list[str] = Field(default_factory=list)
    auto_approve: bool = False
    # Override work-auth / hard_stop gates (Fellows CPT pattern)
    override_hard_stops: bool = False
    # Stop after evaluation when the A-F score is below this (Autopilot uses it
    # so research and drafting are never spent on weak fits). None = no gate.
    min_eval_score: float | None = None
    require_shortlist: bool = False
    # Resolve the apply URL, scrape the ATS form headless and draft answers
    # (never submits). Autopilot turns this on.
    run_application_prep: bool = False
    preserve_saved_work: bool = False
    # Research and draft these people only, ignoring the per-role cap.
    focus_contact_ids: list[str] = Field(default_factory=list)

    @classmethod
    def full_run(cls, *, include_resume: bool = True) -> PipelineOptions:
        """Liveness → evaluate → people → research → outreach → optional resume."""
        return cls(
            run_liveness=True,
            run_evaluate=True,
            run_interview_prep=True,
            run_people=True,
            run_research=True,
            run_outreach=True,
            run_resume=include_resume,
            run_application=False,
            auto_approve=True,
        )

    @classmethod
    def people_only(cls) -> PipelineOptions:
        return cls(
            run_liveness=False,
            run_evaluate=False,
            run_people=True,
            run_research=False,
            run_outreach=False,
            run_resume=False,
            run_application=False,
        )

    @classmethod
    def outreach_prep(cls, *, limit: int = 5) -> PipelineOptions:
        return cls(
            run_liveness=False,
            run_evaluate=False,
            run_people=True,
            run_research=True,
            run_outreach=True,
            run_resume=False,
            run_application=False,
            research_limit=limit,
        )

    @classmethod
    def qualify_only(cls) -> PipelineOptions:
        """Liveness + A–G evaluate only (no people/outreach)."""
        return cls(
            run_liveness=True,
            run_evaluate=True,
            run_people=False,
            run_research=False,
            run_outreach=False,
            run_resume=False,
            run_application=False,
            auto_approve=True,
        )

    @classmethod
    def full_apply(
        cls,
        *,
        questions: list[str] | None = None,
        resume_label: str | None = None,
        limit: int = 5,
    ) -> PipelineOptions:
        return cls(
            run_people=True,
            run_research=True,
            run_outreach=True,
            run_resume=True,
            run_application=bool(questions),
            application_questions=list(questions or []),
            resume_label=resume_label,
            research_limit=limit,
        )

    def to_state_dict(self) -> dict:
        return self.model_dump()

    @classmethod
    def from_state(cls, raw: dict | None) -> PipelineOptions:
        if not raw:
            return cls()
        return cls.model_validate(raw)

    @classmethod
    def from_sse_flags(
        cls,
        *,
        run_people: bool,
        run_research: bool,
        run_outreach: bool,
        run_resume: bool,
        resume_label: str | None = None,
        resume_labels: list[str] | None = None,
        auto_approve: bool = False,
        include_qualify: bool = False,
    ) -> PipelineOptions:
        """Options for /pipeline/stream (and SSE-style POST).

        Single-stage re-runs must not re-run liveness/evaluate unless
        ``include_qualify`` is set (full pipeline uses evaluateJob or explicit qualify).
        """
        return cls(
            run_liveness=include_qualify,
            run_evaluate=include_qualify,
            run_interview_prep=False,
            run_people=run_people,
            run_research=run_research,
            run_outreach=run_outreach,
            run_resume=run_resume,
            run_application=False,
            resume_label=resume_label,
            resume_labels=resume_labels,
            auto_approve=auto_approve,
        )
