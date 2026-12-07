"""Load candidate + scout role-set context for Job Scout."""

from __future__ import annotations

from typing import Any

from openrole.agents.resume_scout_profile import ScoutResumeProfile, build_scout_resume_profile
from openrole.agents.scout_filter import default_scout_search_terms
from openrole.config import Settings, get_settings
from openrole.db.repository import list_resumes
from openrole.db.session import session_scope
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.tools.scout_roles import load_scout_roles


def list_scout_resume_options() -> list[dict[str, Any]]:
    """Resume labels available for pipeline / optional resume analysis (not scout discovery)."""
    settings = get_settings()
    with session_scope() as session:
        rows = list_resumes(session)
    if rows:
        labels = [r.label for r in rows]
        pipeline = set(settings.resolve_pipeline_resume_labels(labels))
        return [
            {
                "label": r.label,
                "path": r.file_path or "",
                "is_default": bool(r.is_default),
                "pipeline_default": r.label in pipeline,
            }
            for r in rows
        ]
    profile = load_candidate_profile(fetch_links=False)
    items = profile.get("resumes") or []
    labels = [str(r.get("label") or "resume") for r in items]
    pipeline = set(settings.resolve_pipeline_resume_labels(labels))
    return [
        {
            "label": label,
            "path": (items[idx].get("path") if idx < len(items) else None) or "",
            "is_default": idx == 0,
            "pipeline_default": label in pipeline,
        }
        for idx, label in enumerate(labels)
    ]


def _profile_sources(base: dict[str, Any]) -> list[str]:
    sources = ["scout_roles"]
    if base.get("linkedin_summary"):
        sources.append("linkedin")
    if base.get("github_summary"):
        sources.append("github")
    if base.get("website_summary"):
        sources.append("website")
    return sources


def _supplementary_profile_text(base: dict[str, Any]) -> str:
    """GitHub / website / LinkedIn excerpts merged into optional resume analysis."""
    chunks: list[str] = []
    if base.get("linkedin_summary"):
        chunks.append(f"LinkedIn:\n{base['linkedin_summary']}")
    if base.get("github_summary"):
        chunks.append(f"GitHub:\n{base['github_summary']}")
    if base.get("website_summary"):
        chunks.append(f"Website:\n{base['website_summary']}")
    return "\n\n".join(chunks)


def load_scout_context(
    *,
    resume_label: str | None = None,
    fetch_links: bool = True,
) -> dict[str, Any]:
    """Profile dict for scout — role set first; resume only if explicitly requested."""
    base = load_candidate_profile(fetch_links=fetch_links)
    roles = load_scout_roles()
    base["scout_roles"] = roles
    base["profile_sources"] = _profile_sources(base)
    base["scout_resume_profile"] = None
    base["selected_resume_label"] = None

    if not resume_label:
        return base

    options = list_scout_resume_options()
    if not options:
        base["warnings"] = list(base.get("warnings") or []) + [
            "No resumes found — set CANDIDATE_RESUME_PATHS in .env"
        ]
        return base

    chosen_label = resume_label
    text = ""
    with session_scope() as session:
        for row in list_resumes(session):
            if row.label == chosen_label:
                text = row.content_text or ""
                break

    if not text:
        for item in base.get("resumes") or []:
            if item.get("label") == chosen_label:
                text = item.get("text") or ""
                break

    if not text:
        base["warnings"] = list(base.get("warnings") or []) + [
            f"Could not read resume `{chosen_label}`"
        ]
        return base

    extra = _supplementary_profile_text(base)
    combined = f"{text}\n\n{extra}" if extra else text
    scout_profile: ScoutResumeProfile = build_scout_resume_profile(
        text=combined,
        label=chosen_label,
    )
    base["resumes"] = [{"label": chosen_label, "text": text}]
    base["scout_resume_profile"] = scout_profile
    base["selected_resume_label"] = chosen_label
    sources = list(base.get("profile_sources") or ["scout_roles"])
    if "resume" not in sources:
        sources.append("resume")
    base["profile_sources"] = sources
    return base


def scout_context_preview(
    *,
    resume_label: str | None = None,
    fetch_links: bool = True,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """UI/API payload: search terms + focus from scout_roles.yml."""
    settings = settings or get_settings()
    roles = load_scout_roles()
    ctx = load_scout_context(resume_label=resume_label, fetch_links=fetch_links)
    terms = default_scout_search_terms(ctx, settings)
    focus = roles.focus_summary()
    return {
        "resume_label": None,
        "search_terms": terms,
        "focus_summary": focus,
        "profile_sources": ctx.get("profile_sources") or ["scout_roles"],
        "warnings": ctx.get("warnings") or [],
        "location_default": settings.scout_search_location,
        "roles_path": roles.source_path,
        "title_positive": list(roles.title_positive),
        "title_negative": list(roles.title_negative),
    }
