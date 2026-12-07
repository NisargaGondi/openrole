"""Recover preparation from artifacts committed to the tracker."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from openrole.db.models import Job, JobStatus
from openrole.db.repository import list_contacts_for_job
from openrole.schemas.pipeline import PipelineOptions


class PipelineRetryConflict(ValueError):
    """The selected attempt can no longer be retried."""


_TERMINAL_STATUSES = {JobStatus.ARCHIVED, JobStatus.REJECTED, JobStatus.OFFER}
STAGE_OPTIONS = {
    "persist_contacts": "run_people",
    "optimize_resume": "run_resume",
    "application_package": "run_application_prep",
    "interview_prep": "run_interview_prep",
}


def retry_options(job: Job, attempt: dict) -> PipelineOptions | None:
    if (
        not attempt.get("id")
        or attempt.get("status") not in {"running", "failed"}
        or job.status in _TERMINAL_STATUSES
        or not isinstance(attempt.get("options"), dict)
        or not attempt["options"]
    ):
        return None
    try:
        opts = PipelineOptions.model_validate(attempt["options"])
    except ValidationError:
        return None
    return None if opts.run_form_fill else opts


def completed_stage(node: str, update: dict) -> str | None:
    if node not in STAGE_OPTIONS or update.get("errors") or node not in (update.get("stages_completed") or []):
        return None
    if node == "interview_prep" and not update.get("interview_prep"):
        return None
    return node


def retry_plan(session, job: Job, attempt: dict) -> PipelineOptions:
    opts = retry_options(job, attempt)
    if opts is None:
        raise PipelineRetryConflict("This preparation attempt cannot be retried.")
    raw = job.raw_payload or {}
    done = set(attempt.get("completed") or ())
    skip: dict[str, bool] = {"preserve_saved_work": True}

    if "persist_contacts" in done and job.company_id and list_contacts_for_job(
        session, company_id=job.company_id, source_job_id=job.id,
    ):
        skip["run_people"] = False
    if "optimize_resume" in done and raw.get("resume_analyses"):
        pdf_path = (raw.get("documents") or {}).get("tailored_pdf_path")
        if pdf_path and Path(pdf_path).is_file():
            skip["run_resume"] = False
    if "interview_prep" in done and raw.get("interview_prep"):
        skip["run_interview_prep"] = False
    # Draft batches recheck the current contact set and reuse each saved channel.
    # Application preparation also checks the saved draft at its write boundary.
    if "application_package" in done and (
        (raw.get("application_package") or {}).get("ready")
        and (raw.get("application_form") or {}).get("fields")
    ):
        form = raw["application_form"]
        if not form.get("questions") or (raw.get("application_draft") or {}).get("answers"):
            skip["run_application_prep"] = False
    if job.status not in {JobStatus.DISCOVERED, JobStatus.REVIEWING}:
        skip.update(run_application=False, run_application_prep=False)
    return opts.model_copy(update=skip)
