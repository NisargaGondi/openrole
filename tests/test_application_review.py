"""Advisory application age. These checks never change a job's status."""

from datetime import date

from openrole.agents.application_review import application_review
from openrole.db.models import JobStatus


class _Job:
    def __init__(self, status, raw):
        self.status = JobStatus(status)
        self.raw_payload = raw


TODAY = date(2026, 12, 16)


def _review(status, raw):
    return application_review(_Job(status, raw), TODAY)


def test_age_labels_stay_advisory():
    recent = _review("applied", {"tracker": {"applied_at": "2026-12-14"}})
    window = _review("applied", {"tracker": {"applied_at": "2026-11-20"}})
    dormant = _review("applied", {"tracker": {"applied_at": "2026-10-01"}})
    unknown = _review("applied", {})
    assert recent["state"] == "recent" and recent["paused"] is False
    assert window["state"] == "follow_up" and window["days"] == 26
    assert dormant["state"] == "dormant" and dormant["paused"] is True
    assert unknown["state"] == "unknown" and unknown["applied_on"] is None


def test_employer_outcome_beats_age_and_a_possible_rejection_does_not():
    closed = _review("applied", {
        "tracker": {"applied_at": "2026-12-01"},
        "email_signals": [{"kind": "closure", "confidence": "strong", "at": "2026-12-10T15:00:00+00:00"}],
    })
    possible = _review("applied", {
        "tracker": {"applied_at": "2026-12-01"},
        "email_signals": [{"kind": "rejection", "confidence": "possible", "at": "2026-12-10T15:00:00+00:00"}],
    })
    rejected = _review("rejected", {"tracker": {"applied_at": "2026-12-01"}})
    assert closed["state"] == "closed" and closed["paused"] is True
    assert possible["state"] == "follow_up"
    assert rejected["state"] == "rejected"
