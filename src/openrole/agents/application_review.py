"""Read-only triage for one application. No side effects or archive transitions."""
from __future__ import annotations

from datetime import date, datetime


def local_day(value):
    if not value:
        return None
    try:
        if len(str(value)) == 10:
            return date.fromisoformat(str(value))
        return datetime.fromisoformat(str(value)).astimezone().date()
    except (TypeError, ValueError, OverflowError):
        return None


def strong_signals(raw):
    return [s for s in raw.get("email_signals") or []
            if isinstance(s, dict) and (s.get("confidence") == "strong"
            or (s.get("kind") == "confirmation" and not s.get("confidence"))) and local_day(s.get("at"))]


def application_review(job, today=None):
    today = today or datetime.now().astimezone().date()
    raw = job.raw_payload or {}
    signals = strong_signals(raw)
    from openrole.agents.followup_cadence import applied_date_known, resolve_applied_date

    applied = local_day(resolve_applied_date(job)) if applied_date_known(job) else None
    confirmations = [local_day(s["at"]) for s in signals if s.get("kind") == "confirmation"]
    start = max([d for d in [applied, *confirmations] if d and d <= today], default=None)
    source = "tracker" if start and start == applied else "confirmation" if start else None
    followups = raw.get("followups") or {}
    if not start and followups.get("applied_date_known") is True:
        start = local_day(followups.get("applied_date"))
        source = "followups" if start else None
    days = (today - start).days if start and start <= today else None

    def result(state, label, reason):
        return dict(state=state, label=label, reason=reason, days=days,
                    applied_on=start.isoformat() if start and days is not None else None, source=source,
                    paused=state in {"closed", "rejected", "dormant", "check_posting"})

    status = job.status.value
    if status == "rejected":
        return result("rejected", "Rejected", "The tracker records a rejection.")
    latest = max((s for s in signals if s.get("kind") in
                  {"confirmation", "assessment", "interview", "rejection", "closure"}
                  and (start or date.min) <= local_day(s["at"]) <= today),
                 key=lambda s: datetime.fromisoformat(s["at"]).timestamp(), default={})
    if latest.get("kind") == "closure":
        return result("closed", "Role closed", "The employer confirmed that this opening closed.")
    if latest.get("kind") == "rejection":
        return result("rejected", "Rejected", "The employer declined this application.")
    if status != "applied" or latest.get("kind") in {"assessment", "interview"}:
        return result("active", "In progress", "Check the latest hiring step.")
    if days is not None and days >= 56:
        return result("dormant", "Dormant", "Eight weeks without a new hiring step. Check for an update before reaching out.")
    if ((raw.get("liveness") or {}).get("status") == "expired"
            or (raw.get("source_refresh") or {}).get("status") == "closed"):
        return result("check_posting", "Check posting", "The listing looks closed. Your application outcome is unknown.")
    if days is None:
        return result("unknown", "Date unknown", "No confirmed application date. Check the receipt before following up.")
    if days < 7:
        return result("recent", "Recent", "Give the team a week before following up.")
    return result("follow_up", "Follow-up window", "Check for a reply before following up.")
