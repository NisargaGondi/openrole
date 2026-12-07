"""Prepare apply-ready resume: strongest base + JD keyword delta + onpage-ml PDF.

Produces a side-by-side comparison pack on job.raw_payload['apply_resume']:
  - strongest resume (source + score)
  - updated resume (HTML/PDF + projected score)
  - delta (reformulations / cannot_add)
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any

from openrole.agents.document_factory import (
    DocumentFactoryError,
    _compute_skill_gap,
    documents_dir_for_job,
    onpage_ml_template_path,
    tailor_documents_for_job,
)
from openrole.agents.resume_delta import build_resume_delta
from openrole.agents.resume_optimizer import (
    ResumeOptimizerError,
    _analyze_with_llm,
    _pick_resume,
    optimize_all_resumes_for_job,
)
from openrole.agents.resume_selection import select_strongest_analysis
from openrole.db.models import Job
from openrole.db.repository import sync_resumes_from_env
from openrole.db.session import session_scope
from openrole.tools.candidate_profile import load_candidate_profile


class ApplyResumeError(Exception):
    pass


def prepare_apply_resume(
    job_id: str,
    *,
    resume_label: str | None = None,
    prefer_resume_label: bool = False,
    reanalyze: bool = False,
    skip_pdf: bool = False,
    use_path_a: bool = True,
) -> dict[str, Any]:
    """End-to-end apply resume. Default Path A: Profile-revamp deep rewrite in-process."""
    if use_path_a and not skip_pdf:
        from openrole.agents.path_a_deep_rewrite import PathARewriteError, prepare_path_a_apply_resume

        with session_scope() as session:
            job = session.get(Job, job_id)
            if job is None:
                raise ApplyResumeError("Job not found")
            analyses = dict((job.raw_payload or {}).get("resume_analyses") or {})
        if reanalyze or not analyses:
            try:
                optimize_all_resumes_for_job(job_id)
            except ResumeOptimizerError:
                pass
        try:
            return prepare_path_a_apply_resume(
                job_id,
                resume_label=resume_label,
                prefer_resume_label=prefer_resume_label,
            )
        except PathARewriteError as exc:
            raise ApplyResumeError(str(exc)) from exc

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ApplyResumeError("Job not found")
        if not (job.description or "").strip():
            raise ApplyResumeError("Job has no description — re-ingest first.")
        company = job.company.name if job.company else "Company"
        role = job.title or "Role"
        jd = job.description or ""
        analyses = dict((job.raw_payload or {}).get("resume_analyses") or {})

    if reanalyze or not analyses:
        try:
            out = optimize_all_resumes_for_job(job_id)
            analyses = {
                (r.get("resume_label") or f"resume_{i}"): r
                for i, r in enumerate(out.get("reports") or [])
            }
        except ResumeOptimizerError as exc:
            raise ApplyResumeError(str(exc)) from exc

    strongest = select_strongest_analysis(
        analyses,
        resume_label,
        prefer_label=prefer_resume_label,
    )
    if strongest is None:
        raise ApplyResumeError("No resume analysis available — run Analyze resume first.")

    base_label = strongest["resume_label"]
    base_score = int(strongest.get("match_score") or 0)
    source = _load_base_resume(base_label)
    resume_text = source.get("text") or ""
    if not resume_text.strip():
        raise ApplyResumeError(f"Could not load text for resume `{base_label}`.")

    skill_gap = _compute_skill_gap(jd, resume_text)
    delta = build_resume_delta(
        resume_text=resume_text,
        resume_label=base_label,
        jd_text=jd,
        missing_keywords=list(strongest.get("missing_keywords") or []),
        skill_gap=skill_gap,
        company=company,
        role=role,
        job_id=job_id,
    )
    updated_text, applied = delta.apply_to_text(resume_text)

    # Persist updated text for tailor to consume via override.
    out_dir = documents_dir_for_job(job_id)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    file_stem = _apply_filename_stem(company=company, role=role, date=stamp)
    updated_md = out_dir / f"{file_stem}.md"
    updated_md.write_text(updated_text, encoding="utf-8")

    try:
        docs_result = tailor_documents_for_job(
            job_id,
            include_cover=False,
            skip_pdf=skip_pdf,
            resume_text_override=updated_text,
            resume_label_override=f"{base_label}→apply",
            resume_path_override=str(updated_md),
            output_stem=file_stem,
            template_path=onpage_ml_template_path(),
            inject_target_line=False,
        )
    except DocumentFactoryError as exc:
        raise ApplyResumeError(str(exc)) from exc

    documents = docs_result.get("documents") or {}

    # Score the updated text with the same analyzer (no persist as a variant).
    profile = load_candidate_profile(fetch_links=False)
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ApplyResumeError("Job not found")
        try:
            updated_report = _analyze_with_llm(
                job=job,
                resume_label=f"{base_label} (apply-ready)",
                resume_text=updated_text,
                profile=profile,
            )
            updated_score = int(updated_report.match_score)
            updated_summary = updated_report.summary
        except Exception as exc:  # noqa: BLE001
            updated_score = min(100, base_score + max(2, len(applied) * 2))
            updated_summary = f"Projected score (analyzer fallback): {exc}"

    pack = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "company": company,
        "role": role,
        "file_stem": file_stem,
        "strongest": {
            "resume_label": base_label,
            "match_score": base_score,
            "summary": strongest.get("summary"),
            "gaps": strongest.get("gaps") or [],
            "missing_keywords": strongest.get("missing_keywords") or [],
            "source": source.get("source"),
            "path": source.get("path"),
            "text_preview": resume_text[:4000],
        },
        "updated": {
            "match_score": updated_score,
            "summary": updated_summary,
            "html_path": documents.get("html_path"),
            "pdf_path": documents.get("tailored_pdf_path"),
            "download_name": f"{file_stem}.pdf",
            "keywords_applied": applied,
            "text_preview": updated_text[:4000],
        },
        "delta": delta.model_dump(mode="json"),
        "skill_gap": {
            "existing": skill_gap.get("existing") or [],
            "supportedByResume": skill_gap.get("supportedByResume") or [],
            "gap": skill_gap.get("gap") or [],
            "via": skill_gap.get("via"),
        },
        "warnings": list(delta.warnings) + list(docs_result.get("warnings") or []),
        "template": "onpage-ml",
    }

    with session_scope() as session:
        from openrole.db.repository import job_for_payload_update  # locks before reading the JSON
        job = job_for_payload_update(session, job_id)
        if job is None:
            raise ApplyResumeError("Job not found")
        payload = dict(job.raw_payload or {})
        payload["apply_resume"] = pack
        # Keep documents in sync with job-tagged filenames.
        docs = dict(payload.get("documents") or {})
        docs.update(documents)
        docs["apply_file_stem"] = file_stem
        docs["apply_resume_ready"] = True
        payload["documents"] = docs
        job.raw_payload = payload
        session.commit()

    try:
        from openrole.agents.evidence_pack import build_evidence_pack
        from openrole.vault.export import export_evidence_snapshot

        evidence = build_evidence_pack(prefer_resume_label=base_label)
        export_evidence_snapshot(
            job_id,
            sources=list(evidence.get("sources") or []),
            text=str(evidence.get("text") or updated_text[:12_000]),
            method="apply_delta",
            company=company,
            title=role,
        )
    except Exception:  # noqa: BLE001
        pass

    from openrole.vault.sync import trigger_vault_export

    trigger_vault_export(job_id=job_id)

    return {"status": "ok", "job_id": job_id, "apply_resume": pack}


def get_apply_resume_pack(job_id: str) -> dict[str, Any]:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ApplyResumeError("Job not found")
        pack = (job.raw_payload or {}).get("apply_resume")
        if not isinstance(pack, dict) or not pack:
            raise ApplyResumeError("No apply-ready resume yet — run Prepare apply resume.")
        return pack


def _load_base_resume(resume_label: str) -> dict[str, Any]:
    # Prefer career-ops cv.md — markdown parses into onpage-ml. PDF text dumps break the template.
    from openrole.integrations.career_ops_bridge import career_ops_root

    root = career_ops_root()
    if root is not None:
        cv_path = root / "cv.md"
        if cv_path.is_file():
            text = cv_path.read_text(encoding="utf-8", errors="replace").strip()
            if text:
                return {
                    "label": resume_label or "cv.md",
                    "path": str(cv_path),
                    "text": text,
                    "source": "career_ops_cv_md",
                }

    with session_scope() as session:
        resumes = sync_resumes_from_env(session)
        session.commit()
        chosen = _pick_resume(resumes, resume_label)
        if chosen is None:
            raise ApplyResumeError(f"Resume `{resume_label}` not found in CANDIDATE_RESUME_PATHS.")
        return {
            "label": chosen.label,
            "path": chosen.file_path,
            "text": chosen.content_text or "",
            "source": "local_pdf",
        }


def _apply_filename_stem(*, company: str, role: str, date: str) -> str:
    company_slug = _slug(company) or "Company"
    role_slug = _slug(role) or "Role"
    return f"NisargaGondi_{company_slug}_{role_slug}_{date}"


def _slug(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", (value or "").strip())
    return cleaned[:40]
