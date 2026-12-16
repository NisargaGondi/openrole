"""Apply-stage nodes: resume optimization and application Q&A workers."""

from __future__ import annotations

from openrole.api.pipeline_cancel import PipelineCancelled, check_cancelled
from openrole.agents.app_assistant import ApplicationAssistantError, draft_application_answers
from openrole.agents.apply_knockouts import ApplyKnockoutError, scan_knockouts
from openrole.agents.resume_optimizer import (
    ResumeOptimizerError,
    optimize_all_resumes_for_job,  # noqa: F401 — re-exported for older callers/tests
    optimize_resume_for_job,  # noqa: F401
    optimize_resumes_for_job,
)
from openrole.graph.state import AppAnswerWorkerState, OpenRoleState
from openrole.schemas.pipeline import PipelineOptions


def _resolve_resume_targets(opts: PipelineOptions) -> str | list[str | None]:
    """Which resume variants to score in the apply stage.

    Explicit ``resume_label`` / ``resume_labels`` win. Otherwise use
    ``PIPELINE_RESUME_LABELS`` (ML / SDE / AISec by default).
    """
    if opts.resume_labels:
        if len(opts.resume_labels) == 1 and opts.resume_labels[0] == "__all__":
            return "__all__"
        return list(opts.resume_labels)
    if opts.resume_label == "__all__":
        return "__all__"
    if opts.resume_label:
        return [opts.resume_label]

    from openrole.config import get_settings
    from openrole.tools.scout_context import list_scout_resume_options

    available = [str(r.get("label") or "") for r in list_scout_resume_options() if r.get("label")]
    resolved = get_settings().resolve_pipeline_resume_labels(available)
    if not resolved:
        return "__all__"
    if available and len(resolved) >= len(available):
        return "__all__"
    return resolved


class _SkipBasicCv(Exception):
    """The tailored resume exists, so the career-ops CV fallback is not built."""


def optimize_resume_node(state: OpenRoleState) -> dict:
    job_id = state.get("job_id")
    if not job_id:
        return {"errors": ["job_id required for resume optimization"]}
    opts = PipelineOptions.from_state(state.get("pipeline_options"))
    targets = _resolve_resume_targets(opts)
    warnings: list[str] = []
    errors: list[str] = []

    try:
        # All variants are scored concurrently (they used to run one after another).
        try:
            result = optimize_resumes_for_job(
                job_id=job_id,
                labels=None if targets == "__all__" else list(targets),
            )
            reports = result.get("reports") or []
            warnings.extend(result.get("warnings") or [])
        except ResumeOptimizerError as exc:
            reports = []
            errors.append(str(exc))

        if not reports:
            return {
                "errors": errors or ["No resume analysis completed"],
                "pipeline_stage": "resume_failed",
            }

        best = max(reports, key=lambda r: int(r.get("match_score") or 0))
        # Tailored resume (the deep rewrite shown under Resume analysis) is what
        # applications upload. The career-ops CV is only a fallback.
        docs_note = None
        try:
            from openrole.agents.path_a_deep_rewrite import prepare_path_a_apply_resume

            pack = prepare_path_a_apply_resume(job_id, resume_label=best.get("resume_label")).get("apply_resume") or {}
            if (pack.get("cursor_rewrite") or {}).get("status") == "needs_review":
                warnings.append("The tailored resume needs review: the fact check flagged a claim.")
            else:
                docs_note = (pack.get("updated") or {}).get("pdf_path")
        except PipelineCancelled:
            raise  # a pause is not a failure: never build the fallback CV for it
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Tailored resume failed, using the basic CV instead: {exc}")
        try:
            if docs_note:
                raise _SkipBasicCv
            check_cancelled()
            from openrole.agents.document_factory import (
                DocumentFactoryError,
                onpage_ml_template_path,
                tailor_documents_for_job,
            )

            result = tailor_documents_for_job(
                job_id,
                include_cover=False,
                skip_pdf=False,
                resume_label_override=best.get("resume_label"),
                template_path=onpage_ml_template_path(),
                inject_target_line=False,
            )
            docs = result.get("documents") or {}
            docs_note = docs.get("tailored_pdf_path") or docs.get("html_path")
            if (docs.get("pdf_meta") or {}).get("error"):
                warnings.append("Tailored PDF could not be rendered. The HTML preview is available.")
        except _SkipBasicCv:
            pass
        except PipelineCancelled:
            raise
        except DocumentFactoryError as exc:
            warnings.append(f"Tailored CV skipped: {exc}")
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"Tailored CV skipped: {exc}")

        return {
            "resume_report": best,
            "resume_analyses": {r.get("resume_label") or "default": r for r in reports},
            "pipeline_stage": "resume_analyzed",
            "stages_completed": ["optimize_resume"],
            "warnings": warnings,
            "progress_log": (
                ["Tailored resume ready"] if docs_note else []
            ),
            **({"errors": errors} if errors else {}),
        }
    except ResumeOptimizerError as exc:
        return {"errors": [str(exc)], "pipeline_stage": "resume_failed"}


def prepare_application_node(state: OpenRoleState) -> dict:
    """Collect questions and run knock-out pre-scan (warn-only)."""
    opts = PipelineOptions.from_state(state.get("pipeline_options"))
    questions = opts.application_questions
    job_id = state.get("job_id")
    if not questions:
        return {"application_questions": [], "pipeline_stage": "application_skipped"}

    warnings: list[str] = []
    knockout_payload: list[dict] = []
    if job_id:
        try:
            scan = scan_knockouts(job_id=job_id, questions=questions)
            knockout_payload = [w.model_dump() for w in scan.warnings]
            for w in scan.warnings:
                warnings.append(f"[knockout:{w.category}] {w.message}")
        except ApplyKnockoutError as exc:
            warnings.append(f"Knock-out scan skipped: {exc}")

    return {
        "application_questions": questions,
        "pipeline_stage": "application_prepared",
        "stages_completed": ["prepare_application"],
        "warnings": warnings,
        "application_knockouts": knockout_payload,
    }


def app_answer_worker_node(state: AppAnswerWorkerState) -> dict:
    job_id = state.get("job_id")
    question = state.get("question")
    if not job_id or not question:
        return {"errors": ["app_answer_worker missing job_id or question"]}
    try:
        result = draft_application_answers(
            job_id=job_id,
            questions=[question],
            resume_label=state.get("resume_label"),
        )
        draft = result.get("draft") or {}
        answers = draft.get("answers") or []
        answer_text = answers[0].get("answer") if answers else ""
        ko = result.get("knockout_warnings") or []
        warn_msgs = [f"[knockout:{w.get('category')}] {w.get('message')}" for w in ko]
        warn_msgs.extend(result.get("profile_warnings") or [])
        return {
            "application_answers": [
                {
                    "question": question,
                    "answer": answer_text,
                    "star_story_id": answers[0].get("star_story_id") if answers else None,
                    "star_score": answers[0].get("star_score") if answers else None,
                }
            ],
            "warnings": warn_msgs,
            "stages_completed": [f"app_q:{question[:40]}"],
        }
    except ApplicationAssistantError as exc:
        return {"errors": [f"Q '{question[:50]}': {exc}"]}


def finalize_application_node(state: OpenRoleState) -> dict:
    """Merge parallel app answers into application_draft shape."""
    answers = state.get("application_answers") or []
    if not answers:
        return {"pipeline_stage": "application_empty"}
    knockouts = state.get("application_knockouts") or []
    return {
        "application_draft": {
            "answers": answers,
            "job_id": state.get("job_id"),
            "knockout_warnings": knockouts,
        },
        "pipeline_stage": "application_drafted",
        "stages_completed": ["finalize_application"],
    }
