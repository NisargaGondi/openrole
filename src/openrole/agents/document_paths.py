"""Resolve which tailored HTML/PDF paths to serve for a job."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openrole.agents.document_factory import _html_has_resume_body


def _is_onpage_ml_html(html: str) -> bool:
    raw = html or ""
    if "Onepage ML" in raw or 'class="section-title"' in raw:
        return True
    return _html_has_resume_body(raw)


def _is_fallback_dump(html: str) -> bool:
    raw = html or ""
    if 'class="target"' in raw and 'class="section-title"' not in raw:
        return True
    if "<main>" in raw and 'class="section-title"' not in raw:
        return True
    return False


def resolve_job_html_path(payload: dict[str, Any] | None) -> Path | None:
    """Prefer Path A / onpage-ml HTML over generic tailored-cv fallback."""
    payload = payload or {}
    docs = payload.get("documents") if isinstance(payload.get("documents"), dict) else {}
    apply = payload.get("apply_resume") if isinstance(payload.get("apply_resume"), dict) else {}
    updated = apply.get("updated") if isinstance(apply.get("updated"), dict) else {}

    candidates: list[str] = []
    stem = apply.get("file_stem") or docs.get("apply_file_stem")
    if stem and docs.get("html_path"):
        parent = Path(str(docs["html_path"])).parent
        candidates.append(str(parent / f"{stem}.html"))
    if updated.get("html_path"):
        candidates.append(str(updated["html_path"]))
    if docs.get("html_path"):
        candidates.append(str(docs["html_path"]))

    seen: set[str] = set()
    ordered: list[Path] = []
    for item in candidates:
        if not item or item in seen:
            continue
        seen.add(item)
        path = Path(item)
        if path.is_file():
            ordered.append(path)

    for path in ordered:
        try:
            html = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if _is_onpage_ml_html(html):
            return path

    for path in ordered:
        try:
            html = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if not _is_fallback_dump(html):
            return path

    return ordered[0] if ordered else None


def ensure_tailored_pdf_synced(payload: dict[str, Any] | None) -> Path | None:
    """Return PDF aligned with resolved HTML; regenerate when HTML is newer."""
    html_path = resolve_job_html_path(payload)
    pdf_path = resolve_job_pdf_path(payload)
    if html_path is None:
        return pdf_path if pdf_path and pdf_path.is_file() else None

    target_pdf = html_path.with_suffix(".pdf")
    if pdf_path is None:
        pdf_path = target_pdf
    elif target_pdf.resolve() != pdf_path.resolve() and target_pdf.is_file():
        # Same stem as onpage-ml HTML — prefer sibling over legacy tailored-cv.pdf.
        if not pdf_path.is_file() or html_path.stat().st_mtime >= pdf_path.stat().st_mtime:
            pdf_path = target_pdf

    if not html_path.is_file():
        return pdf_path if pdf_path.is_file() else None

    stale = not pdf_path.is_file() or html_path.stat().st_mtime > pdf_path.stat().st_mtime
    if stale:
        from openrole.agents.document_factory import DocumentFactoryError, render_pdf_from_html

        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            render_pdf_from_html(html_path, pdf_path)
        except DocumentFactoryError:
            fallback = resolve_job_pdf_path(payload)
            if fallback and fallback.is_file():
                return fallback
            return pdf_path if pdf_path.is_file() else None

    return pdf_path if pdf_path.is_file() else None


def resolve_job_pdf_path(payload: dict[str, Any] | None, *, require_rewrite: bool = False) -> Path | None:
    """Prefer Path A PDF aligned with resolved HTML stem."""
    payload = payload or {}
    docs = payload.get("documents") if isinstance(payload.get("documents"), dict) else {}
    apply = payload.get("apply_resume") if isinstance(payload.get("apply_resume"), dict) else {}
    blocked = (apply.get("cursor_rewrite") or {}).get("status") == "needs_review"
    # A rewrite the fact check blocked must never be handed to the form filler.
    updated = apply.get("updated") if isinstance(apply.get("updated"), dict) and not blocked else {}

    candidates: list[str] = []
    stem = None if blocked else apply.get("file_stem") or docs.get("apply_file_stem")
    if stem and docs.get("tailored_pdf_path"):
        parent = Path(str(docs["tailored_pdf_path"])).parent
        candidates.append(str(parent / f"{stem}.pdf"))
    if updated.get("pdf_path"):
        candidates.insert(0, str(updated["pdf_path"]))
    if not require_rewrite and docs.get("tailored_pdf_path"):
        candidates.append(str(docs["tailored_pdf_path"]))

    seen: set[str] = set()
    for item in candidates:
        if not item or item in seen:
            continue
        seen.add(item)
        path = Path(item)
        if path.is_file():
            return path
    return None
