"""Tests for resume variant selection and document path resolution."""

from __future__ import annotations

from pathlib import Path

from openrole.agents.document_paths import resolve_job_html_path, resolve_job_pdf_path
from openrole.agents.resume_selection import select_strongest_analysis


ONPAGE_SNIPPET = """<!DOCTYPE html>
<!-- career-ops-template
name: Onepage ML
-->
<div class="section-title">Education</div>
<div class="job-company">CyLab</div>
<p>Carnegie Mellon University software development engineer research assistant self-evolving</p>
"""

FALLBACK_SNIPPET = """<!DOCTYPE html>
<html><body><header><h1>Name</h1><p class="target">Role</p></header>
<main><p>plain pdf dump text</p></main></body></html>
"""


def test_select_strongest_picks_highest_score_by_default():
    analyses = {
        "a.pdf": {"resume_label": "a.pdf", "match_score": 40},
        "b.pdf": {"resume_label": "b.pdf", "match_score": 72},
        "c.pdf": {"resume_label": "c.pdf", "match_score": 55},
    }
    best = select_strongest_analysis(analyses, "c.pdf", prefer_label=False)
    assert best is not None
    assert best["resume_label"] == "b.pdf"
    assert best["match_score"] == 72


def test_select_strongest_honors_explicit_choice():
    analyses = {
        "aisec.pdf": {"resume_label": "NisargaGondi_Resume_AISec.pdf", "match_score": 74},
        "infosec.pdf": {"resume_label": "NisargaGondi_Resume_InfoSec.pdf", "match_score": 65},
    }
    forced = select_strongest_analysis(
        analyses,
        "NisargaGondi_Resume_InfoSec.pdf",
        prefer_label=True,
    )
    assert forced is not None
    assert forced["resume_label"] == "NisargaGondi_Resume_InfoSec.pdf"


def test_resolve_job_html_path_prefers_onpage_ml(tmp_path: Path):
    onpage = tmp_path / "NisargaGondi_OpenAI_Role_2026-08-22.html"
    fallback = tmp_path / "tailored-cv.html"
    onpage.write_text(ONPAGE_SNIPPET, encoding="utf-8")
    fallback.write_text(FALLBACK_SNIPPET, encoding="utf-8")

    payload = {
        "documents": {
            "html_path": str(fallback),
            "source": "openrole_document_factory",
        },
        "apply_resume": {
            "file_stem": "NisargaGondi_OpenAI_Role_2026-08-22",
            "updated": {"html_path": str(onpage)},
        },
    }
    resolved = resolve_job_html_path(payload)
    assert resolved == onpage


def test_resolve_job_pdf_path_uses_apply_stem(tmp_path: Path):
    pdf = tmp_path / "NisargaGondi_OpenAI_Role_2026-08-22.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    payload = {
        "documents": {"tailored_pdf_path": str(tmp_path / "tailored-cv.pdf")},
        "apply_resume": {
            "file_stem": "NisargaGondi_OpenAI_Role_2026-08-22",
            "updated": {"pdf_path": str(pdf)},
        },
    }
    assert resolve_job_pdf_path(payload) == pdf
