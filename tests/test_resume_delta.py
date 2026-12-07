"""Tests for JD-keyword resume delta (no fabrication)."""

from __future__ import annotations

from openrole.agents.resume_delta import (
    KeywordReformulation,
    ResumeDelta,
    _introduces_forbidden_claims,
    build_resume_delta,
)


_RESUME = """
Nisarga Gondi
Skills
Programming Languages: Python, Kotlin, Java, SQL
Machine Learning: TensorFlow, PyTorch, Scikit-learn, Random Forest, ONNX
Experience
Built FastAPI services in Python for internal tooling
"""


def test_apply_to_text_replaces_once():
    delta = ResumeDelta(
        base_resume_label="ml.pdf",
        reformulations=[
            KeywordReformulation(
                find="Random Forest",
                replace="supervised classification (Random Forest)",
                keyword="supervised classification",
            )
        ],
    )
    text, applied = delta.apply_to_text(_RESUME)
    assert "supervised classification (Random Forest)" in text
    assert applied == ["supervised classification"]


def test_forbidden_claims_blocks_new_metric():
    assert _introduces_forbidden_claims(
        find="Built FastAPI services in Python",
        replace="Built FastAPI services in Python with 99.9% uptime",
        resume_text=_RESUME,
    )


def test_build_resume_delta_without_llm_when_no_targets(monkeypatch):
    # No missing keywords and empty skill gap → early return, no model call
    delta = build_resume_delta(
        resume_text=_RESUME,
        resume_label="ml.pdf",
        jd_text="Python FastAPI engineer",
        missing_keywords=[],
        skill_gap={"existing": ["Python", "FastAPI"], "supportedByResume": [], "gap": []},
    )
    assert delta.reformulations == []
    assert "Python" in delta.already_covered or delta.jd_keywords == []


def test_build_resume_delta_filters_invalid_find(monkeypatch):
    class FakeModel:
        def invoke(self, _messages):
            class R:
                content = """{
                  "reformulations": [
                    {"find": "NOT IN RESUME", "replace": "Rust systems", "keyword": "Rust"},
                    {"find": "Random Forest", "replace": "supervised ML (Random Forest)", "keyword": "supervised ML", "reason": "JD wording"}
                  ],
                  "cannot_add": ["Rust"],
                  "section_hints": ["Keep Skills section ATS-plain"]
                }"""

            return R()

    monkeypatch.setattr(
        "openrole.agents.resume_delta.get_chat_model",
        lambda **_kwargs: FakeModel(),
    )
    delta = build_resume_delta(
        resume_text=_RESUME,
        resume_label="ml.pdf",
        jd_text="Need supervised ML and Rust",
        missing_keywords=["supervised ML", "Rust"],
        skill_gap={"gap": ["Rust"], "existing": ["Python"], "supportedByResume": []},
    )
    assert len(delta.reformulations) == 1
    assert delta.reformulations[0].find == "Random Forest"
    assert "Rust" in delta.cannot_add


def test_select_strongest_picks_highest_score():
    from openrole.agents.resume_selection import select_strongest_analysis

    analyses = {
        "a.pdf": {"resume_label": "a.pdf", "match_score": 40},
        "b.pdf": {"resume_label": "b.pdf", "match_score": 72},
        "c.pdf": {"resume_label": "c.pdf", "match_score": 55},
    }
    best = select_strongest_analysis(analyses, None)
    assert best is not None
    assert best["resume_label"] == "b.pdf"
    assert best["match_score"] == 72
    forced = select_strongest_analysis(analyses, "c.pdf", prefer_label=True)
    assert forced is not None
    assert forced["resume_label"] == "c.pdf"


def test_apply_filename_stem_includes_company_role():
    from openrole.agents.apply_resume import _apply_filename_stem

    stem = _apply_filename_stem(company="SpaceX AI", role="Software Engineer - Datacenter", date="2026-08-21")
    assert stem.startswith("NisargaGondi_")
    assert "SpaceXAI" in stem or "SpaceX" in stem
    assert "2026-08-21" in stem
