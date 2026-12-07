"""Tests for document path resolution and HTML iframe serving."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from openrole.agents.document_paths import (
    ensure_tailored_pdf_synced,
    resolve_job_html_path,
)
from openrole.agents.html_serve import prepare_html_for_iframe


def test_resolve_job_html_path_prefers_onpage_ml(tmp_path: Path) -> None:
    job_dir = tmp_path / "docs"
    job_dir.mkdir()
    fallback = job_dir / "tailored-cv.html"
    onpage = job_dir / "acme-swe.html"
    fallback.write_text(
        '<html><head><style>body{font-size:11px}</style></head><body><p class="target">dump</p></body></html>',
        encoding="utf-8",
    )
    onpage.write_text(
        '<html><head><style>.section-title{font-size:11px}</style></head>'
        '<body><div class="section-title">Education</div>'
        '<div class="job-company">Ericsson</div>'
        + ("x" * 500)
        + "</body></html>",
        encoding="utf-8",
    )
    payload = {
        "documents": {"html_path": str(fallback), "apply_file_stem": "acme-swe"},
        "apply_resume": {
            "file_stem": "acme-swe",
            "updated": {"html_path": str(onpage)},
        },
    }
    resolved = resolve_job_html_path(payload)
    assert resolved == onpage


def test_prepare_html_for_iframe_injects_viewport_and_preview_css() -> None:
    raw = '<html><head><title>CV</title></head><body><div class="page">ok</div></body></html>'
    out = prepare_html_for_iframe(raw)
    assert "viewport" in out.lower()
    assert "openrole-iframe-preview" in out


def test_prepare_html_for_iframe_injects_onpage_styles_when_missing(tmp_path, monkeypatch) -> None:
    # The style block comes from his on-page résumé template, which lives outside the repo.
    template = tmp_path / "onpage-ml.html"
    template.write_text("<html><head><style>:root { --font-family: Calibri, sans-serif; }</style></head></html>")
    monkeypatch.setattr("openrole.agents.html_serve.onpage_ml_template_path", lambda: template)
    raw = (
        '<html><head><title>CV</title></head><body>'
        '<div class="section-title">Education</div>'
        '<div class="job-company">Ericsson</div>'
        + ("Carnegie Mellon " * 40)
        + "</body></html>"
    )
    out = prepare_html_for_iframe(raw)
    assert "--font-family" in out or "Calibri" in out
    assert "openrole-iframe-preview" in out


def test_ensure_tailored_pdf_synced_regenerates_when_html_newer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    job_dir = tmp_path / "docs"
    job_dir.mkdir()
    html = job_dir / "acme-swe.html"
    pdf = job_dir / "acme-swe.pdf"
    html.write_text(
        '<html><body><div class="section-title">Education</div>' + ("x" * 500) + "</body></html>",
        encoding="utf-8",
    )
    pdf.write_bytes(b"old-pdf")
    time.sleep(0.02)
    html.write_text(
        html.read_text(encoding="utf-8") + "<div class='tagline'>NEW</div>",
        encoding="utf-8",
    )

    rendered: list[tuple[Path, Path]] = []

    def _fake_render(html_path: Path, pdf_path: Path) -> dict:
        rendered.append((html_path, pdf_path))
        pdf_path.write_bytes(b"%PDF-fresh")
        return {"ok": True}

    monkeypatch.setattr(
        "openrole.agents.document_factory.render_pdf_from_html",
        _fake_render,
    )

    payload = {
        "documents": {
            "html_path": str(html),
            "tailored_pdf_path": str(pdf),
            "apply_file_stem": "acme-swe",
        },
        "apply_resume": {"file_stem": "acme-swe"},
    }
    resolved = ensure_tailored_pdf_synced(payload)
    assert resolved == pdf
    assert rendered and rendered[0][0] == html
    assert pdf.read_bytes() == b"%PDF-fresh"
