"""Tests for career-ops-style deep evaluate report assembly."""

from __future__ import annotations

from openrole.agents.deep_evaluate import attach_career_ops_style_report


def test_deep_evaluate_requires_existing_eval(monkeypatch):
    class _Job:
        title = "SE"
        source_url = "https://example.com"
        apply_url = None
        description = "Build things"
        raw_payload = {}
        company = type("C", (), {"name": "Acme"})()

    class _Sess:
        def get(self, *_a, **_k):
            return _Job()

        def commit(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    import openrole.agents.deep_evaluate as de

    monkeypatch.setattr(de, "session_scope", lambda: _Sess())
    try:
        attach_career_ops_style_report("x", evaluation={"error": "boom"})
        assert False, "expected DeepEvaluateError"
    except de.DeepEvaluateError:
        pass


def test_deep_evaluate_builds_blocks(monkeypatch):
    saved = {}

    class _Job:
        title = "SE"
        source_url = "https://linkedin.com/jobs/view/1"
        apply_url = "https://boards.greenhouse.io/x/jobs/1"
        description = "Python FastAPI role"
        raw_payload = {
            "liveness": {"status": "active", "results": [{"reason": "ok"}]},
            "ats": {"vendor": "greenhouse", "confidence": "confirmed"},
        }
        company = type("C", (), {"name": "Acme"})()

    class _Sess:
        def get(self, *_a, **_k):
            return _Job()

        def commit(self):
            return None

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    import openrole.agents.deep_evaluate as de

    monkeypatch.setattr(de, "session_scope", lambda: _Sess())

    def _save(_session, *, job_id, evaluation):
        saved["evaluation"] = evaluation

    monkeypatch.setattr(de, "save_job_evaluation", _save)

    out = attach_career_ops_style_report(
        "x",
        evaluation={
            "score": 4.2,
            "triage": "PASS",
            "legitimacy_tier": "High Confidence",
            "work_auth": "unstated",
            "hard_stops": [],
            "machine_summary": {
                "final_decision": "Apply",
                "top_strengths": ["Python"],
                "soft_gaps": ["No sponsorship stated"],
                "score": 4.2,
            },
        },
    )
    assert "Block A" in (out.get("report_markdown") or "")
    assert out.get("source") == "openrole_deep_evaluate"
    assert saved["evaluation"]["score"] == 4.2
