"""Application package: resolve apply URL → scrape the form → draft answers.

Runs headless and never submits anything. The result is stored on the job so
the candidate opens a role and finds the application form's answers drafted;
work-authorization, sponsorship and demographic questions are left blank for
her (see app_assistant.is_candidate_only_question). She fills and submits the
form herself (Apply assist opens it pre-filled, never clicking Submit).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from openrole.db.repository import job_for_payload_update
from openrole.db.session import session_scope


def _save_status(job_id: str, status: dict[str, Any]) -> None:
    status["finished_at"] = datetime.now(timezone.utc).isoformat()
    status.setdefault("ready", False)
    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is None:
            return
        payload = dict(job.raw_payload or {})
        payload["application_package"] = status
        job.raw_payload = payload


def prepare_application_package(
    job_id: str, *, on_progress=None, preserve_existing: bool = False,
) -> dict[str, Any]:
    def _log(msg: str) -> None:
        if on_progress:
            on_progress(msg)

    status: dict[str, Any] = {"started_at": datetime.now(timezone.utc).isoformat(), "steps": []}

    from openrole.tools.apply_url_resolver import resolve_and_persist_job_apply_url

    try:
        resolved = resolve_and_persist_job_apply_url(job_id, live=True, headless=True)
        status["apply_url"] = resolved.get("apply_url") or resolved.get("url")
        status["steps"].append("apply_url")
        _log(f"Apply URL: {status.get('apply_url') or 'not found'}")
    except Exception as exc:  # noqa: BLE001
        status["error"] = f"apply URL: {exc}"
        _save_status(job_id, status)
        return status

    from openrole.agents.greenhouse_fill import scrape_application_form

    try:
        form = scrape_application_form(
            job_id=job_id, headless=True, take_screenshot=False, use_drive=True,
            apply_url_override=status.get("apply_url"),
        )
        if not form.get("opened"):
            status["error"] = "Could not open the application form for a fresh scrape."
            status["form_status"] = form.get("status")
            status["form_notes"] = (form.get("notes") or [])[-5:]
            _log(status["error"])
            _save_status(job_id, status)
            return status
        questions = [q for q in (form.get("questions") or []) if str(q).strip()]
        status["question_count"] = len(questions)
        status["steps"].append("form_scraped")
        _log(f"Application form: {len(questions)} question(s)")
    except Exception as exc:  # noqa: BLE001
        detail = str(exc).partition("\n")[0][:300] or type(exc).__name__
        status["error"] = f"Form scrape failed: {detail}"
        _save_status(job_id, status)
        return status

    if questions:
        from openrole.agents.app_assistant import draft_application_answers

        try:
            draft = draft_application_answers(
                job_id=job_id, questions=questions,
                **({"preserve_existing": True} if preserve_existing else {}),
            )
            answers = ((draft.get("draft") or {}).get("answers")) or []
            answered_questions = {str(a.get("question") or "").strip() for a in answers}
            if preserve_existing and not set(questions).issubset(answered_questions):
                status["error"] = "Saved answers were kept. Review the current form for unanswered questions."
                _log(status["error"])
                _save_status(job_id, status)
                return status
            status["answered"] = sum(1 for a in answers if (a.get("answer") or "").strip())
            status["left_for_candidate"] = sum(1 for a in answers if not (a.get("answer") or "").strip())
            status["steps"].append("answers_drafted")
            _log(
                f"Drafted {status['answered']} answer(s); {status['left_for_candidate']} left for you "
                "(legal/demographic or unknown)"
            )
        except Exception as exc:  # noqa: BLE001
            status["error"] = f"answers: {exc}"

    status["ready"] = "answers_drafted" in status["steps"] or (
        "form_scraped" in status["steps"] and not questions
    )
    _save_status(job_id, status)
    return status
