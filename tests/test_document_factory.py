"""Tests for Phase 2 document factory + career-ops PDF bridge helpers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from openrole.agents import document_factory as df
from openrole.db.models import Company, Job
from openrole.db.session import init_db, session_scope
from openrole.integrations import career_ops_bridge as bridge
from openrole.schemas.career_ops import DocumentsPayload, EvaluationPayload


_SAMPLE_CV = """# CV -- Test Candidate

**Email:** test@example.com

## Professional Summary

Engineer with Python and FastAPI experience.

## Skills

- **Languages:** Python, Go, TypeScript
- **Infra:** Docker, Kubernetes

## Work Experience

### Acme Corp

**Software Engineer**
2024 – 2025

- Built FastAPI services in Python serving 10,000 requests
"""

_SAMPLE_JD = """# Backend Engineer

## Requirements
- Python and FastAPI experience
- Kubernetes and Docker
- Rust systems programming
"""


def test_should_auto_pdf_threshold(monkeypatch):
    monkeypatch.setenv("AUTO_PDF_SCORE_THRESHOLD", "3.5")
    from openrole.config import get_settings

    get_settings.cache_clear()
    assert df.should_auto_pdf({"score": 4.0, "hard_stops": []}) is True
    assert df.should_auto_pdf({"score": 3.0, "hard_stops": []}) is False
    assert df.should_auto_pdf({"score": 4.5, "hard_stops": ["expired"]}) is False
    assert df.should_auto_pdf(None) is False
    assert df.should_auto_pdf(EvaluationPayload(score=3.5, hard_stops=[])) is True


def test_documents_payload_shape():
    payload = DocumentsPayload(
        skill_gap={"gap": ["Rust"], "existing": ["Python"]},
        tailored_pdf_path="/tmp/x.pdf",
        keyword_coverage={"coverage_ratio": 0.5},
    )
    raw = payload.model_dump()
    assert raw["skill_gap"]["gap"] == ["Rust"]
    assert DocumentsPayload.model_validate(raw).tailored_pdf_path == "/tmp/x.pdf"


def test_build_tailored_html_never_injects_gaps():
    skill_gap = {
        "existing": ["Python"],
        "supportedByResume": ["FastAPI"],
        "gap": ["Rust", "InventedFramework"],
    }
    html_doc = df.build_tailored_html(
        resume_text=_SAMPLE_CV,
        company="Acme",
        role="Backend Engineer",
        skill_gap=skill_gap,
        candidate_name="Test Candidate",
    )
    assert "Python" in html_doc
    assert "FastAPI" in html_doc
    assert "InventedFramework" not in html_doc
    assert "Rust" not in html_doc or "Rust" in _SAMPLE_CV  # only if already in CV
    assert "InventedFramework" not in _SAMPLE_CV
    assert "Core Competencies" in html_doc
    assert "Test Candidate" in html_doc


def test_lightweight_fact_gate_blocks_invented_metric():
    source = "Built services handling 100 requests"
    target = "Scaled to 10,000,000 users with 99.9% uptime"
    result = bridge.lightweight_fact_gate(target, source)
    assert result["verdict"] == "block"
    assert result["invented"]


def test_lightweight_fact_gate_passes_grounded_text():
    source = _SAMPLE_CV
    target = "Engineer with Python and FastAPI experience serving 10,000 requests"
    result = bridge.lightweight_fact_gate(target, source)
    assert result["verdict"] == "pass"


def test_keyword_coverage():
    cov = df.keyword_coverage(
        {
            "existing": ["Python"],
            "supportedByResume": ["Docker"],
            "gap": ["Rust"],
            "jd_skills": ["Python", "Docker", "Rust"],
        }
    )
    assert cov["coverage_ratio"] == pytest.approx(2 / 3, rel=1e-3)
    assert "Rust" in cov["gaps"]


def test_load_resume_prefers_career_ops_cv(tmp_path, monkeypatch):
    root = tmp_path / "career-ops"
    root.mkdir()
    (root / "liveness-api.mjs").write_text("// stub\n", encoding="utf-8")
    (root / "cv.md").write_text(_SAMPLE_CV, encoding="utf-8")
    monkeypatch.setenv("CAREER_OPS_ROOT", str(root))
    from openrole.config import get_settings

    get_settings.cache_clear()
    with patch.object(bridge, "career_ops_root", return_value=root):
        src = df.load_resume_source()
    assert src["source"] == "career_ops_cv_md"
    assert "Python" in src["text"]


def test_run_skill_gap_parses_wrapper(tmp_path):
    fake = tmp_path / "skill_gap_json.mjs"
    fake.write_text("// stub\n", encoding="utf-8")
    root = tmp_path / "career-ops"
    root.mkdir()
    (root / "liveness-api.mjs").write_text("//", encoding="utf-8")

    payload = {
        "ok": True,
        "existing": ["Python"],
        "supportedByResume": ["FastAPI"],
        "gap": ["Rust"],
        "jd_skills": ["Python", "FastAPI", "Rust"],
        "diagnosis": None,
    }
    completed = type("P", (), {})()
    completed.stdout = __import__("json").dumps(payload)
    completed.stderr = ""
    completed.returncode = 0

    with (
        patch.object(bridge, "career_ops_root", return_value=root),
        patch.object(bridge, "_BRIDGE_DIR", tmp_path),
        patch("openrole.integrations.career_ops_bridge.shutil.which", return_value="/usr/bin/node"),
        patch("openrole.integrations.career_ops_bridge.subprocess.run", return_value=completed),
    ):
        result = bridge.run_skill_gap(jd_text=_SAMPLE_JD, cv_text=_SAMPLE_CV)

    assert result["existing"] == ["Python"]
    assert "Rust" in result["gap"]


def test_tailor_documents_skip_pdf(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'docs.db'}")
    monkeypatch.setenv("AUTO_PDF_SCORE_THRESHOLD", "3.5")
    from openrole.config import get_settings
    import openrole.db.session as db_session

    get_settings.cache_clear()
    db_session._engine = None
    db_session._SessionLocal = None
    init_db()

    cv = tmp_path / "cv.md"
    cv.write_text(_SAMPLE_CV, encoding="utf-8")
    root = tmp_path / "career-ops"
    root.mkdir()
    (root / "liveness-api.mjs").write_text("//", encoding="utf-8")
    (root / "cv.md").write_text(_SAMPLE_CV, encoding="utf-8")

    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        job = Job(
            title="Backend Engineer",
            company_id=co.id,
            description=_SAMPLE_JD,
            source_url="https://example.com/jobs/1",
        )
        session.add(job)
        session.commit()
        job_id = job.id

    skill_payload = {
        "ok": True,
        "existing": ["Python"],
        "supportedByResume": ["FastAPI", "Docker"],
        "gap": ["Rust"],
        "jd_skills": ["Python", "FastAPI", "Docker", "Rust"],
        "diagnosis": None,
        "via": "career_ops_jd_skill_gap",
    }

    docs_root = tmp_path / "documents"
    with (
        patch.object(df, "_DOCUMENTS_ROOT", docs_root),
        patch.object(bridge, "career_ops_root", return_value=root),
        patch.object(df, "career_ops_root", return_value=root),
        patch.object(df, "bridge_status", return_value={"configured": True, "jd_skill_gap_present": True, "verify_cv_facts_present": False, "generate_pdf_present": False}),
        patch.object(df, "run_skill_gap", return_value=skill_payload),
        patch.object(df, "fact_gate_document", return_value={"verdict": "pass", "invented": [], "warnings": [], "source": "test"}),
    ):
        out = df.tailor_documents_for_job(job_id, include_cover=True, skip_pdf=True)

    assert out["status"] == "ok"
    docs = out["documents"]
    assert docs["skill_gap"]["gap"] == ["Rust"]
    assert docs["cover_letter_text"]
    html_path = Path(docs["html_path"])
    assert html_path.is_file()
    html_body = html_path.read_text(encoding="utf-8")
    assert "InventedFramework" not in html_body
    assert "Python" in html_body
    # Gap skills must not appear in the competency band (only in skill_gap payload).
    assert "InventedFramework" not in html_body
    assert docs["tailored_pdf_path"] is None  # skip_pdf
    assert docs["cover_letter_path"]
    assert Path(docs["cover_letter_path"]).is_file()

    with session_scope() as session:
        job = session.get(Job, job_id)
        assert job is not None
        persisted = (job.raw_payload or {}).get("documents") or {}
        assert persisted.get("skill_gap", {}).get("gap") == ["Rust"]


def test_render_pdf_skips_when_browsers_missing(tmp_path):
    html = tmp_path / "cv.html"
    html.write_text("<html><body><h1>Test</h1></body></html>", encoding="utf-8")
    pdf = tmp_path / "cv.pdf"

    with (
        patch.object(
            df,
            "bridge_status",
            return_value={"configured": False, "generate_pdf_present": False},
        ),
        patch(
            "openrole.scrapers.handshake_client.patchright_browser_ready",
            return_value=False,
        ),
    ):
        with pytest.raises(df.DocumentFactoryError, match="browser|Chromium|patchright|Playwright"):
            df.render_pdf_from_html(html, pdf)


@pytest.mark.skipif(
    not Path("/Users/nisargagondi/Documents/JobSearch'27/career-ops/jd-skill-gap.mjs").is_file(),
    reason="career-ops not available for live skill-gap",
)
def test_live_skill_gap_wrapper_optional():
    """Optional integration: real career-ops jd-skill-gap via OpenRole wrapper."""
    root = Path("/Users/nisargagondi/Documents/JobSearch'27/career-ops")
    if not (root / "cv.md").is_file():
        pytest.skip("career-ops cv.md missing")
    with patch.object(bridge, "career_ops_root", return_value=root):
        try:
            result = bridge.run_skill_gap(
                jd_text=_SAMPLE_JD,
                cv_text=(root / "cv.md").read_text(encoding="utf-8"),
            )
        except bridge.CareerOpsBridgeError as exc:
            pytest.skip(f"bridge unavailable: {exc}")
    assert "ok" not in result or result.get("ok", True)
    assert isinstance(result.get("gap"), list)


def test_document_source_preserves_pdf_sections(monkeypatch, tmp_path):
    pdf = tmp_path / "resume.pdf"
    monkeypatch.setattr(df, "load_candidate_profile", lambda **kw: {
        "resumes": [{"label": "ML", "path": str(pdf), "text": "Flat PDF text"}],
    })
    monkeypatch.setattr(df, "_extract_pdf_text", lambda path, *, preserve_layout: (
        "EXPERIENCE\n   - Built a test harness\nSKILLS\n   Python" if preserve_layout else "Flat PDF text"
    ))
    resume = df.load_resume_source(prefer_label="ML")
    rendered = df.build_tailored_html(resume_text=resume["text"], company="", role="", skill_gap={})
    assert df._html_has_resume_body(rendered)
    assert "<li>Built a test harness</li>" in rendered
