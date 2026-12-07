"""Compare candidate resume(s) against a job description — ATS gaps and edit suggestions."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from openrole.config import get_settings
from openrole.db.models import Job
from openrole.db.repository import save_job_resume_analysis, sync_resumes_from_env
from openrole.db.session import session_scope
from openrole.llm import get_chat_model
from openrole.schemas.resume_analysis import ResumeEditSuggestion, ResumeOptimizationReport
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.vault.context import inject_vault_context


class ResumeOptimizerError(Exception):
    pass


def optimize_resume_for_job(
    *,
    job_id: str,
    resume_label: str | None = None,
) -> dict[str, Any]:
    """Analyze one resume against a saved job; persist report on the job."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ResumeOptimizerError("Job not found")
        if not job.description:
            raise ResumeOptimizerError("Job has no description — re-ingest or paste the JD.")

        resumes = sync_resumes_from_env(session)
        session.commit()
        if not resumes:
            raise ResumeOptimizerError(
                "No resumes configured. Set CANDIDATE_RESUME_PATHS in .env "
                "(comma-separated .pdf/.md/.txt paths)."
            )

        chosen = _pick_resume(resumes, resume_label)
        if chosen is None:
            labels = ", ".join(r.label for r in resumes)
            raise ResumeOptimizerError(f"Resume not found. Available: {labels}")

        text = chosen.content_text or ""
        if not text.strip():
            raise ResumeOptimizerError(f"Resume `{chosen.label}` has no extractable text.")

        profile = load_candidate_profile(fetch_links=True)
        report = _analyze_with_llm(job=job, resume_label=chosen.label, resume_text=text, profile=profile)
        report = report.model_copy(
            update={
                "job_id": job_id,
                "resume_label": chosen.label,
                "resume_path": chosen.file_path,
            }
        )
        save_job_resume_analysis(session, job_id=job_id, report=report.to_db_dict())
        session.commit()
        return {"status": "ok", "report": report.to_db_dict(), "profile_warnings": profile.get("warnings")}


def optimize_all_resumes_for_job(job_id: str) -> dict[str, Any]:
    """Run optimization for every configured resume; useful when holding multiple variants."""
    return optimize_resumes_for_job(job_id=job_id, labels=None)


def optimize_resumes_for_job(*, job_id: str, labels: list[str] | None) -> dict[str, Any]:
    """Score several resume variants against one job concurrently.

    Shared inputs (job, resumes, candidate profile) load once; the LLM analyses
    run in parallel; reports are saved one at a time because each save rewrites
    ``job.raw_payload`` (concurrent saves would drop each other's updates).
    Previously every variant re-parsed all resume PDFs, re-fetched the
    candidate's LinkedIn/GitHub/site and ran back to back.
    """
    from openrole.config import get_settings
    from openrole.util.parallel import parallel_map

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ResumeOptimizerError("Job not found")
        if not job.description:
            raise ResumeOptimizerError("Job has no description — re-ingest or paste the JD.")
        resumes = sync_resumes_from_env(session)
        session.commit()
        if not resumes:
            raise ResumeOptimizerError("No resumes in CANDIDATE_RESUME_PATHS.")
        if labels:
            wanted = [label for label in labels if label]
            chosen = [r for label in wanted for r in resumes if r.label == label]
            missing = [label for label in wanted if not any(r.label == label for r in resumes)]
        else:
            chosen, missing = list(resumes), []
        # Load everything the workers read while the session is open.
        _ = (job.title, job.department, job.locations, job.description, job.id)
        _ = job.company.name if job.company else None
        targets = [
            (r.label, r.file_path, r.content_text or "")
            for r in chosen
        ]

    warnings = [f"Resume not found: {label}" for label in missing]
    profile = load_candidate_profile(fetch_links=True)
    warnings.extend(profile.get("warnings") or [])

    def _analyze(target: tuple[str, str | None, str]) -> ResumeOptimizationReport | str:
        label, path, text = target
        if not text.strip():
            return f"{label}: resume has no extractable text"
        report = _analyze_with_llm(job=job, resume_label=label, resume_text=text, profile=profile)
        return report.model_copy(update={"job_id": job_id, "resume_label": label, "resume_path": path})

    results = parallel_map(
        _analyze,
        targets,
        max_workers=max(1, int(get_settings().pipeline_parallel_workers)),
        on_error=lambda target, exc: f"{target[0]}: {exc}",
        thread_name_prefix="resume-score",
    )

    reports: list[dict[str, Any]] = []
    with session_scope() as session:
        for result in results:
            if isinstance(result, str):
                warnings.append(result)
                continue
            payload = result.to_db_dict()
            save_job_resume_analysis(session, job_id=job_id, report=payload)
            reports.append(payload)
        session.commit()
    if not reports:
        raise ResumeOptimizerError("; ".join(warnings) or "No reports generated.")
    return {"status": "ok", "reports": reports, "warnings": warnings}


def get_job_resume_analyses(job_id: str) -> dict[str, Any]:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise ResumeOptimizerError("Job not found")
        payload = job.raw_payload or {}
        return payload.get("resume_analyses") or {}


def _pick_resume(resumes, resume_label: str | None):
    if not resume_label:
        default = next((r for r in resumes if r.is_default), None)
        return default or resumes[0]
    for r in resumes:
        if r.label == resume_label or (r.file_path and r.file_path.endswith(resume_label)):
            return r
    return None


def _analyze_with_llm(
    *,
    job: Job,
    resume_label: str,
    resume_text: str,
    profile: dict[str, Any],
    early_career: bool | None = None,
) -> ResumeOptimizationReport:
    try:
        model = get_chat_model(writing=True, temperature=0.2)
    except RuntimeError as exc:
        raise ResumeOptimizerError(str(exc)) from exc

    settings = get_settings()
    if early_career is None:
        early_career = bool(settings.early_career_mode)

    context = {
        "job": {
            "title": job.title,
            "company": job.company.name if job.company else None,
            "department": job.department,
            "locations": job.locations,
            "description": (job.description or "")[:15000],
        },
        "resume_label": resume_label,
        "resume_text": resume_text[:12000],
        "candidate_links": {
            "linkedin": profile.get("linkedin_url"),
            "github": profile.get("github_url"),
            "website": profile.get("website_url"),
            "github_summary": profile.get("github_summary"),
        },
        "profile_notes": profile.get("profile_notes"),
        "early_career_mode": early_career,
        "candidate_years_experience": settings.candidate_years_experience,
        "graduation": settings.candidate_graduation,
    }
    system = (
        "You are an expert resume coach for technical roles (ML/AI, security, SWE). "
        "Compare the resume to the job description. Return ONLY valid JSON with keys: "
        "match_score (0-100 int), summary (string), strengths (array of strings), "
        "gaps (array), missing_keywords (array of ATS-relevant terms from JD missing on resume), "
        "ats_risks (array — formatting/keyword issues), "
        "suggested_edits (array of {section, issue, suggestion}), "
        "recommended_resume (null or string — if multiple variants exist, which to use). "
        "Be specific and actionable. Do not invent experience not on the resume.\n"
        "EARLY-CAREER POLICY (when early_career_mode is true):\n"
        "- The candidate is an MS student (~undergrad→MS, typically <5 YOE). "
        "Do NOT reduce match_score for lacking 2+/3+/5+ years of industry experience.\n"
        "- Score on skill/project/research alignment and JD keyword coverage after fair reading "
        "of reframed bullets. Tenure requirements should be noted in gaps as context, "
        "but must not dominate the score.\n"
        "- Prefer scoring 65–90 when evidence clearly maps to JD technical work; "
        "reserve <50 for true domain mismatch, not age/YOE.\n"
    )
    response = model.invoke(
        inject_vault_context(
            [SystemMessage(content=system), HumanMessage(content=json.dumps(context)[:100_000])],
            job_id=job.id,
        )
    )
    data = _parse_json(str(response.content))
    edits = [
        ResumeEditSuggestion(**e) if isinstance(e, dict) else ResumeEditSuggestion(suggestion=str(e))
        for e in data.get("suggested_edits") or []
    ]
    return ResumeOptimizationReport(
        job_id=job.id,
        resume_label=resume_label,
        match_score=int(data.get("match_score") or 0),
        summary=str(data.get("summary") or ""),
        strengths=_coerce_string_list(data.get("strengths")),
        gaps=_coerce_string_list(data.get("gaps")),
        missing_keywords=_coerce_string_list(data.get("missing_keywords")),
        ats_risks=_coerce_string_list(
            data.get("ats_risks"),
            keys=("risk", "issue", "description", "text", "title"),
        ),
        suggested_edits=edits,
        recommended_resume=data.get("recommended_resume"),
    )


def _coerce_string_list(
    items: Any,
    *,
    keys: tuple[str, ...] = ("text", "item", "gap", "strength", "keyword", "issue", "description"),
) -> list[str]:
    """Normalize LLM arrays that may be strings or {risk: ...} objects."""
    if not items:
        return []
    if not isinstance(items, list):
        return [str(items).strip()] if str(items).strip() else []

    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = ""
            for key in keys:
                val = item.get(key)
                if val:
                    text = str(val).strip()
                    break
            if not text:
                parts = [str(v).strip() for v in item.values() if v]
                text = " — ".join(parts)
        else:
            text = str(item).strip() if item is not None else ""
        if text:
            out.append(text)
    return out


def _parse_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ResumeOptimizerError("LLM returned invalid analysis JSON")
    return data
