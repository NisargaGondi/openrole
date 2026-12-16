"""Timestamped pipeline progress lines for the UI log monitor."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Callable

ProgressCallback = Callable[[str], None]


def stamp(message: str) -> str:
    ts = datetime.now().strftime("%H:%M:%S")
    return f"[{ts}] {message}"


def progress_entry(message: str) -> dict[str, list[str]]:
    """Return a state patch fragment for OpenRoleState.progress_log reducer."""
    return {"progress_log": [stamp(message)]}


# Plain-language labels for the activity feed; unknown codes fall back to "Some stage".
_STAGE_LABELS = {
    "context_extracted": "Read the posting",
    "candidates_ranked": "Ranked people to contact",
    "contacts_validated": "Checked contacts",
    "validate_empty": "No contacts passed the checks",
    "contacts_persisted": "Saved contacts",
    "persist_skipped": "No new contacts to save",
    "research_complete": "Researched contacts",
    "research_skipped": "Research skipped",
    "outreach_prepared": "Prepared outreach",
    "outreach_drafted": "Drafted outreach",
    "outreach_prep_empty": "No one to write to yet",
    "outreach_prep_waiting": "Outreach waiting on contacts",
    "drafts_skipped": "Drafts skipped",
    "resume_analyzed": "Analyzed resume fit",
    "resume_failed": "Resume analysis failed",
    "evaluated": "Qualified the role",
    "evaluate_failed": "Qualify failed",
    "evaluate_skipped": "Qualify skipped",
    "evaluate_skipped_expired": "Posting looks closed",
    "liveness_skipped": "Posting check skipped",
    "liveness_uncertain": "Couldn't confirm the posting is open",
    "interview_prep_done": "Wrote interview prep",
    "interview_prep_failed": "Interview prep failed",
    "interview_prep_skipped": "Interview prep skipped",
    "application_prepared": "Prepared the application",
    "application_drafted": "Drafted application answers",
    "application_empty": "No application questions found",
    "application_skipped": "Application prep skipped",
    "app_skipped": "Application prep skipped",
    "shortlist_blocked": "Stopped by a dealbreaker",
    "branches_started": "Started people, resume and application steps",
    "branches_joined": "All steps finished",
    "routing": "Checking saved results",
    "ingested": "Saved the posting",
    "ingest_failed": "Couldn't read the posting",
    "ingest_skipped": "Posting already saved",
    "complete": "Pipeline complete",
}


def stage_label(stage: str) -> str:
    return _STAGE_LABELS.get(stage) or stage.replace("_", " ").capitalize()


def format_node_update(node_name: str, update: dict[str, Any]) -> str:
    stage = update.get("pipeline_stage") or node_name
    parts = [stamp(stage_label(stage))]
    if update.get("contact_count") is not None:
        parts.append(stamp(f"   Saved {update['contact_count']} contact(s)"))
    if update.get("errors"):
        for err in update["errors"][:3]:
            parts.append(stamp(f"   Error: {err}"))
    completed = update.get("stages_completed") or []
    if completed:
        parts.append(stamp(f"   Done: {', '.join(stage_label(c).lower() for c in completed)}"))
    return "\n".join(parts)


def merge_stream_logs(node_name: str, update: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    if node_name == "__meta__":
        return lines
    for raw in update.get("progress_log") or []:
        if raw not in lines:
            lines.append(raw)
    lines.extend(format_node_update(node_name, update).splitlines())
    return lines
