"""Tests for career-ops CLI bridge (Approach B)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from openrole.integrations import career_ops_bridge as bridge
from openrole.schemas.career_ops import EvaluationPayload, LivenessPayload, MachineSummary
from openrole.schemas.pipeline import PipelineOptions


def test_pipeline_options_include_career_ops_flags():
    opts = PipelineOptions.full_run()
    assert opts.run_liveness is True
    assert opts.run_evaluate is True
    assert opts.run_tailor_pdf is False
    assert opts.run_form_fill is False


def test_machine_summary_roundtrip():
    ms = MachineSummary(
        company="Anthropic",
        role="Fellows",
        score=4.3,
        hard_stops=[],
        work_auth="not_needed",
    )
    ev = EvaluationPayload(score=4.3, machine_summary=ms, source="test")
    raw = ev.model_dump()
    assert raw["machine_summary"]["company"] == "Anthropic"
    assert EvaluationPayload.model_validate(raw).score == 4.3


def test_bridge_status_sibling_detection():
    status = bridge.bridge_status()
    assert "configured" in status
    assert "career_ops_root" in status


def test_check_liveness_parses_json(tmp_path):
    fake_script = tmp_path / "check_liveness_json.mjs"
    fake_script.write_text("// stub\n", encoding="utf-8")
    root = tmp_path / "career-ops"
    root.mkdir()
    (root / "liveness-api.mjs").write_text("// stub\n", encoding="utf-8")

    payload = {
        "ok": True,
        "results": [
            {
                "url": "https://example.com/job/1",
                "result": "active",
                "reason": "ok",
                "code": "greenhouse_api_ok",
                "via": "api",
            }
        ],
    }

    completed = MagicMock()
    completed.stdout = __import__("json").dumps(payload)
    completed.stderr = ""
    completed.returncode = 0

    with (
        patch.object(bridge, "career_ops_root", return_value=root),
        patch.object(bridge, "_BRIDGE_DIR", tmp_path),
        patch("openrole.integrations.career_ops_bridge.shutil.which", return_value="/usr/bin/node"),
        patch("openrole.integrations.career_ops_bridge.subprocess.run", return_value=completed),
    ):
        result = bridge.check_liveness(["https://example.com/job/1"])

    assert isinstance(result, LivenessPayload)
    assert result.status == "active"
    assert result.results[0].via == "api"


def test_check_liveness_requires_urls():
    with pytest.raises(bridge.CareerOpsBridgeError, match="No URLs"):
        bridge.check_liveness([])


def test_bridge_status_includes_document_wrappers():
    status = bridge.bridge_status()
    assert "wrappers" in status
    assert "skill_gap" in status["wrappers"]
    assert "verify_facts" in status["wrappers"]
    assert "render_pdf" in status["wrappers"]
    assert "jd_skill_gap_present" in status
    assert "cv_md_present" in status


def test_run_career_ops_scan_passes_since():
    completed = MagicMock()
    completed.stdout = ""
    completed.stderr = ""
    completed.returncode = 0
    with patch.object(bridge, "run_career_ops_script", return_value=completed) as mock_run:
        bridge.run_career_ops_scan(dry_run=True, since_days=30)
    args = mock_run.call_args[0][1]
    assert "--since" in args
    assert "30" in args


def test_lightweight_fact_gate_export():
    ok = bridge.lightweight_fact_gate("Python experience", "Python experience at Acme")
    assert ok["verdict"] == "pass"
    bad = bridge.lightweight_fact_gate("Grew revenue 999%", "Python experience")
    assert bad["verdict"] == "block"


def test_lightweight_fact_gate_matches_whole_numbers_only():
    from openrole.integrations.career_ops_bridge import lightweight_fact_gate

    src = "Built a classifier on 10,000+ notifications at 93.15% accuracy in 2015; cut latency 3x."
    assert lightweight_fact_gate("93% accuracy on 10,000+ notifications, 3x faster", src)["invented"] == []
    out = lightweight_fact_gate("Improved recall 15% and saved $2M across 40 teams", src)
    assert out["verdict"] == "block"
    assert "15%" in out["invented"] and "40" in out["invented"]


def test_liveness_prefers_the_employer_posting_to_a_linkedin_mirror(monkeypatch):
    from openrole.agents import job_evaluate
    from openrole.db.models import Job
    from openrole.db.session import init_db, session_scope
    from openrole.schemas.career_ops import LivenessResult

    source = "https://www.linkedin.com/jobs/view/12345"
    employer = "https://jobs.ashbyhq.com/example/00000000-0000-0000-0000-000000000001"
    init_db()
    with session_scope() as session:
        job = Job(title="ML Engineer", source_url=source, apply_url=employer)
        session.add(job)
        session.flush()
        job_id = job.id

    def check(urls, *, use_browser):
        assert urls == [employer]
        assert not use_browser
        return LivenessPayload(status="active", results=[LivenessResult(url=employer, result="active")])

    monkeypatch.setattr(job_evaluate, "check_liveness", check)
    data = job_evaluate.run_liveness_for_job(job_id, use_browser=True)
    assert data["status"] == "active"
    assert data["results"][0]["url"] == employer
