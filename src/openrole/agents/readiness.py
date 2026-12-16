"""Where a role is in the apply pipeline, what is blocking it, and what to do next.

One function answers this for both the role page and the Jobs list, so every
screen explains a role the same way. See docs/pipeline-stages.md.
"""

from __future__ import annotations

from typing import Any

from openrole.db.models import Job, JobStatus

_AFTER_APPLY = {
    JobStatus.APPLIED, JobStatus.INTERVIEWING, JobStatus.OFFER, JobStatus.REJECTED, JobStatus.ASSESSMENT, JobStatus.WAITLIST,
}


def friendly_prep_error(error: str | None, apply_url: str | None = None) -> str | None:
    """Turn an application-prep failure into a sentence the user can act on."""
    if not error:
        return None
    text = str(error)
    url = (apply_url or "").lower()
    if "linkedin.com" in url or "HTTP 999" in text:
        return ("LinkedIn blocks automated reading, so the form could not be prepared. "
                "Paste the company's own application link in Apply, or apply on LinkedIn yourself.")
    if "myworkdayjobs" in url or "workday" in url:
        return ("Workday forms can't be prepared automatically yet. Your tailored resume is ready: "
                "apply on Workday yourself, or paste a Greenhouse, Lever or Ashby link in Apply.")
    if "Rate-limited" in text or "429" in text:
        return "The job site asked us to slow down. Try again in a few minutes."
    if "Could not open the application form" in text or "could not be verified" in text:
        return ("The application form didn't load. The posting may be closed: open it to check, "
                "or paste the right application link in Apply.")
    if text.startswith("apply URL"):
        return "No application link was found. Paste one in Apply."
    if "Saved answers were kept" in text:
        return "The form changed since your answers were saved. Review the new questions in Apply."
    if "No LLM configured" in text or "GOOGLE_APPLICATION_CREDENTIALS" in text:
        return "The AI model isn't set up or its key stopped working, so answers couldn't be drafted. Check AI models in Settings, then run it again."
    if "quota" in text.lower() or "RESOURCE_EXHAUSTED" in text:
        return "The AI model's usage limit was reached. Try again later."
    if "timed out" in text.lower() or "Timeout" in text:
        return "The job site or AI model took too long to answer. Try again."
    first = text.strip().splitlines()[0] if text.strip() else text
    return first[:240]


def submission_state(raw: dict[str, Any]) -> dict[str, Any] | None:
    unconfirmed = raw.get("submit_unconfirmed")
    if isinstance(unconfirmed, dict) and unconfirmed:
        return {"state": "unconfirmed", "at": unconfirmed.get("at"), "note": unconfirmed.get("note"),
                "url": unconfirmed.get("url")}
    if raw.get("auto_submitted_at"):
        return {"state": "confirmed", "at": raw.get("auto_submitted_at")}
    return None


def readiness(job: Job, *, running: bool = False, attempt_status: str | None = None) -> dict[str, Any]:
    from openrole.db.repository import dealbreaker_overridden, tailored_resume_state

    raw = job.raw_payload or {}
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    stops = [str(s) for s in (evaluation.get("hard_stops") or []) if s]
    override = dealbreaker_overridden(raw)
    liveness = raw.get("liveness") if isinstance(raw.get("liveness"), dict) else {}
    resume = tailored_resume_state(raw)
    package = raw.get("application_package") if isinstance(raw.get("application_package"), dict) else {}
    has_draft = isinstance(raw.get("application_draft"), dict) and bool(raw.get("application_draft"))
    prep_error = None if has_draft else friendly_prep_error(
        package.get("error"), package.get("apply_url") or job.apply_url or job.source_url,
    )
    application = "done" if has_draft else "failed" if prep_error else "missing"
    submission = submission_state(raw)
    open_questions = 0
    if has_draft:
        answers = (raw.get("application_draft") or {}).get("answers") or []
        open_questions = sum(1 for a in answers if isinstance(a, dict) and not str(a.get("answer") or "").strip())

    blockers: list[str] = []
    if not evaluation or evaluation.get("error"):
        blockers.append("Not qualified yet")
    if stops and not override:
        blockers.append("Dealbreaker: " + stops[0])
    if resume == "needs_review":
        blockers.append("Tailored resume needs review: the fact check flagged a claim")
    elif resume == "missing":
        blockers.append("Tailored resume not made yet")
    if application == "failed":
        blockers.append(prep_error or "Application form could not be prepared")
    elif application == "missing":
        blockers.append("Application answers not drafted yet")

    status = job.status
    if status in _AFTER_APPLY:
        stage, label, nxt = "applied", "Applied", "Track replies and follow-ups"
        if status != JobStatus.APPLIED:
            label = status.value.capitalize()
        if status == JobStatus.REJECTED:
            nxt = "No follow-up needed."
        elif status == JobStatus.APPLIED:
            from openrole.agents.application_review import application_review

            review = application_review(job)
            if review["paused"]:
                label, nxt = review["label"], review["reason"]
    elif status == JobStatus.ARCHIVED:
        stage, label, nxt = "archived", "Archived", "Restore it from Jobs if you change your mind"
    elif submission and submission["state"] == "unconfirmed":
        stage, label = "submit_unconfirmed", "Submitted, not confirmed"
        nxt = ("Check your email or the employer's portal. Mark it Applied if it went through, "
               "or allow a new attempt if it didn't.")
    elif running:
        stage, label, nxt = "preparing", "Preparing", "The pipeline is running. You can pause it any time."
    elif liveness.get("status") == "expired" and not override:
        stage, label, nxt = "closed", "Posting closed", "Archive it, or continue anyway if you know it's open"
    elif stops and not override:
        stage, label = "dealbreaker", "Dealbreaker"
        nxt = "Archive it, or continue anyway if the dealbreaker doesn't apply to you"
    elif status == JobStatus.REVIEWING:
        stage, label = "ready", "Ready to apply"
        nxt = (f"Open Apply: answer {open_questions} {'question' if open_questions == 1 else 'questions'} left for you, then submit"
               if open_questions else "Open Apply, review the answers, then submit")
    elif resume == "needs_review" or application == "failed":
        stage, label = "needs_attention", "Needs attention"
        nxt = (prep_error or "Application form could not be prepared") if application == "failed" else (
            "Review the tailored resume: the fact check flagged a claim")
    elif attempt_status in {"cancelled", "interrupted", "failed"} and blockers:
        stage, label = "paused", "Paused" if attempt_status == "cancelled" else "Stopped early"
        nxt = "Run the pipeline again: finished steps are kept and only the rest runs"
    elif not evaluation:
        stage, label, nxt = "found", "Found", "Run the pipeline to qualify and prepare it"
    else:
        stage, label, nxt = "qualified", "Qualified", "Run the pipeline to prepare the application"

    return {
        "stage": stage,
        "label": label,
        "next": nxt,
        "blockers": blockers if stage not in {"applied", "archived"} else [],
        "dealbreakers": stops,
        "dealbreaker_override": override,
        "resume": resume,
        "application": application,
        "application_error": prep_error,
        "open_questions": open_questions,
        "submission": submission,
    }
