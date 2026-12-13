"""Serialize DB models for JSON API responses."""

from __future__ import annotations

import html
import re
from typing import Any

from openrole.db.models import Contact, Job, Outreach, JOB_STATUS_LABELS
from openrole.db.repository import best_resume_report
from openrole.agents.job_rank_signals import job_rank_signals


def visa_summary_for_job(job: Job) -> dict[str, Any]:
    raw = job.raw_payload or {}
    visa_meta: dict[str, Any] = raw.get("llm_enrich") or {}
    scout: dict[str, Any] = raw.get("scout") or {}

    visa_status = visa_meta.get("visa_status") or scout.get("opt_status")
    if visa_status not in (None, "eligible", "ineligible", "unknown"):
        visa_status = None

    return {
        "visa_status": visa_status,
        "accepts_opt": visa_meta.get("accepts_opt"),
        "accepts_cpt": visa_meta.get("accepts_cpt"),
        "stem_opt_eligible": visa_meta.get("stem_opt_eligible"),
        "will_sponsor": visa_meta.get("will_sponsor"),
        "work_auth_us_only": visa_meta.get("work_auth_us_only"),
        "visa_notes": visa_meta.get("visa_notes"),
        "visa_confidence": visa_meta.get("visa_confidence"),
    }


def _slim_resume_analyses(analyses: Any) -> dict[str, dict[str, Any]] | None:
    """Keep score/label only — full summaries live on GET /jobs/{id}."""
    if not isinstance(analyses, dict) or not analyses:
        return None
    out: dict[str, dict[str, Any]] = {}
    for label, report in analyses.items():
        if not isinstance(report, dict):
            continue
        out[str(label)] = {
            "resume_label": report.get("resume_label") or label,
            "match_score": report.get("match_score"),
        }
    return out or None


def _slim_evaluation(evaluation: Any) -> dict[str, Any] | None:
    """What the Jobs list reads from Qualify: the score, dealbreakers and the decision.

    The list sorts dealbreakers last and names the first one on the score badge.
    A score or dealbreakers that only exist in the machine summary count too, the
    same fallback the web client applies to the full evaluation.
    """
    if not isinstance(evaluation, dict) or not evaluation:
        return None
    summary = evaluation.get("machine_summary")
    summary = summary if isinstance(summary, dict) else {}
    score = evaluation.get("score")
    if score is None:
        score = summary.get("score")
    decision = summary.get("final_decision")
    return {
        "score": score,
        "hard_stops": list(evaluation.get("hard_stops") or summary.get("hard_stops") or [])[:3],
        "machine_summary": {"final_decision": decision} if decision else None,
    }


def _slim_interview_prep(prep: Any) -> dict[str, Any] | None:
    if not isinstance(prep, dict) or not prep:
        return None
    return {
        "generated_at": prep.get("generated_at"),
        "markdown": bool(prep.get("markdown")),
    }


def _slim_followups(followups: Any) -> dict[str, Any] | None:
    if not isinstance(followups, dict) or not followups:
        return None
    items = followups.get("items") or []
    return {"item_count": len(items) if isinstance(items, list) else 0}


# Rank signals the Jobs list sorts and filters on (web/src/lib/jobSort.ts) plus the
# posted-age label. The full set is on GET /jobs/{id}.
_LIST_RANK_KEYS = (
    "age_days",
    "date_unknown",
    "comp_label",
    "company_tier",
    "grad_years",
    "new_grad_friendly",
    "startup_target",
    "relevance",
)
# Visa notes are only a tooltip in the list; the full text is on GET /jobs/{id}.
_LIST_VISA_NOTES_LIMIT = 200
# The list's keyword search reads the start of the JD.
_LIST_SNIPPET_LIMIT = 800
_TAG_RE = re.compile(r"<[^>]+>")


def _is_empty(value: Any) -> bool:
    """None, False, "", [] and {}: the web client reads a missing key the same way."""
    return value is None or value is False or (isinstance(value, (str, list, dict)) and not value)


def _without_empty(data: dict[str, Any] | None) -> dict[str, Any]:
    return {key: value for key, value in (data or {}).items() if not _is_empty(value)}


def _search_snippet(description: str | None, *, limit: int = _LIST_SNIPPET_LIMIT) -> str | None:
    """Plain-text start of the JD for keyword search (markup would match searches)."""
    if not description:
        return None
    text = description[: limit * 4]
    if "<" in text:
        text = _TAG_RE.sub(" ", text)
    if "&" in text:
        text = html.unescape(text)
    text = " ".join(text.split())
    return text[:limit] or None


def _list_visa(job: Job) -> dict[str, Any]:
    """Visa flags for the list. Only unknowns are dropped: False is meaningful here."""
    visa = {
        key: value
        for key, value in visa_summary_for_job(job).items()
        if value is not None and key != "visa_confidence"
    }
    notes = visa.get("visa_notes")
    if isinstance(notes, str) and len(notes) > _LIST_VISA_NOTES_LIMIT:
        cut = notes[:_LIST_VISA_NOTES_LIMIT].rsplit(" ", 1)[0]
        visa["visa_notes"] = cut.rstrip(" ,;:.") + "…"
    return visa


def job_to_dict(job: Job, *, list_view: bool = False) -> dict[str, Any]:
    """Serialize a job. list_view=True returns the slim list card (see job_to_list_dict)."""
    if list_view:
        return job_to_list_dict(job)
    raw = job.raw_payload or {}
    scout = raw.get("scout") or {}
    resume_report = best_resume_report(job.raw_payload)
    analyses_raw = raw.get("resume_analyses") or {}
    resume_analyses = analyses_raw if isinstance(analyses_raw, dict) else {}
    company = job.company
    score = scout.get("relevance_score")
    liveness = raw.get("liveness") if isinstance(raw.get("liveness"), dict) else None
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else None
    interview_prep = (
        raw.get("interview_prep") if isinstance(raw.get("interview_prep"), dict) else None
    )
    followups = raw.get("followups") if isinstance(raw.get("followups"), dict) else None
    documents = raw.get("documents") if isinstance(raw.get("documents"), dict) else None
    apply_resume = raw.get("apply_resume") if isinstance(raw.get("apply_resume"), dict) else None
    ats = raw.get("ats") if isinstance(raw.get("ats"), dict) else None
    application_form = (
        raw.get("application_form") if isinstance(raw.get("application_form"), dict) else None
    )
    application_draft = (
        raw.get("application_draft") if isinstance(raw.get("application_draft"), dict) else None
    )
    if application_draft:
        from openrole.agents.app_assistant import job_locations, reviewable_application_draft

        application_draft = reviewable_application_draft(application_draft, locations=job_locations(job))

    base: dict[str, Any] = {
        "id": job.id,
        "title": job.title,
        "company": company.name if company else None,
        "company_id": job.company_id,
        "company_domain": company.domain if company else None,
        "department": job.department,
        "locations": job.locations or [],
        "source_url": job.source_url,
        "source_platform": job.source_platform,
        "apply_url": job.apply_url,
        "status": job.status.value,
        "status_label": JOB_STATUS_LABELS.get(job.status.value, job.status.value),
        "posted_at": iso_utc(job.posted_at),
        "created_at": iso_utc(job.created_at),
        "scout_score": score,
        "fit_reasons": list(((scout.get("fit") or {}).get("reasons") or []))[:6],
        "fit_reject_reason": (scout.get("fit") or {}).get("reject_reason"),
        # Source gave no real description (Handshake placeholder); fit is title-only.
        "jd_missing": _jd_placeholder(job),
        "jd_recovered_from": ((job.raw_payload or {}).get("jd_enriched") or {}).get("url"),
        "scout_source": scout.get("source"),
        "scout_opt": scout.get("opt_status") or scout.get("accepts_opt"),
        "visa": visa_summary_for_job(job),
        "resume_score": resume_report.get("match_score"),
        "resume_label": resume_report.get("resume_label"),
        "resume_skills": resume_report.get("skills_match_pct", score and min(score + 5, 98)),
        "resume_experience": resume_report.get("experience_match_pct", score and max(score - 3, 70)),
        "resume_culture": resume_report.get("culture_match_pct", score and max(score - 9, 65)),
        "ats": (
            {
                "vendor": ats.get("vendor"),
                "apply_url": ats.get("apply_url"),
                "confidence": ats.get("confidence"),
            }
            if isinstance(ats, dict) and ats
            else None
        ),
        "rank": job_rank_signals(job),
    }

    from openrole.agents.shortlist import assess_shortlist
    from openrole.api.pipeline_retry import retry_options
    from openrole.api.pipeline_run_store import is_running

    stored_attempt = raw.get("pipeline_attempt") or {}
    attempt = {
        key: stored_attempt[key] for key in ("id", "status", "step", "node", "started_at", "finished_at")
        if key in stored_attempt
    }
    from openrole.api.pipeline_recovery import owner_alive

    # Running here, or in another live process (the scheduler's autopilot).
    active = is_running(job.id) or bool(stored_attempt.get("status") == "running" and owner_alive(stored_attempt))
    if attempt.get("status") == "running" and not active:
        attempt["status"] = "interrupted"
    if stored_attempt.get("resumed_after_restart"):
        attempt["resumed_after_restart"] = True
    if attempt:
        attempt["can_retry"] = not active and retry_options(job, stored_attempt) is not None
    base.update(
        {
            "description": job.description,
            "pipeline_attempt": attempt or None,
            "shortlist": assess_shortlist(
                title=job.title, description=job.description, locations=job.locations, raw=raw,
                source_platform=job.source_platform,
            ).to_dict(),
            "resume_report": resume_report or None,
            "resume_analyses": resume_analyses or None,
            "liveness": liveness or None,
            "evaluation": evaluation or None,
            "interview_prep": interview_prep or None,
            "followups": followups or None,
            "documents": documents or None,
            "apply_resume": apply_resume or None,
            "ats": ats or None,
            "application_form": application_form or None,
            "application_package": raw.get("application_package") or None,
            "application_draft": application_draft or None,
        }
    )
    return base


_SHORTLIST_CACHE: dict[tuple[str, bytes], str] = {}
# Every payload field assess_shortlist reads (shortlist.source_description,
# has_verified_employer_text, the location check).
_SHORTLIST_RAW_KEYS = (
    "source_job_description", "descriptionHtml", "content", "descriptionPlain", "description", "llm_enrich",
    "jd_missing", "source_refresh", "jd_enriched", "source_job_employer_verified", "source_job_locations",
)


def list_shortlist_status(job: Job, raw: dict[str, Any]) -> str:
    """Shortlist status for list views, cached by a hash of everything it depends on.

    Assessing every role on each GET /api/jobs was 0.84 s of a 1.0 s request
    (regex checks over 400 descriptions); hashing the inputs costs a few ms.
    The key covers the job's text, locations and source, the payload fields
    above, the graduation and experience settings, and config/scout_fit.yml.
    """
    import hashlib
    import json

    from openrole.agents.fit_model import _CONFIG_PATH
    from openrole.agents.shortlist import assess_shortlist
    from openrole.config import get_settings

    settings = get_settings()
    try:
        config_mtime = _CONFIG_PATH.stat().st_mtime
    except OSError:
        config_mtime = None
    inputs = json.dumps(
        [job.title, job.description, job.locations, str(job.source_platform), settings.candidate_graduation,
         settings.candidate_years_experience, config_mtime, {k: raw.get(k) for k in _SHORTLIST_RAW_KEYS}],
        sort_keys=True, default=str,
    )
    key = (job.id, hashlib.blake2b(inputs.encode(), digest_size=16).digest())
    status = _SHORTLIST_CACHE.get(key)
    if status is None:
        status = assess_shortlist(
            title=job.title, description=job.description, locations=job.locations, raw=raw,
            source_platform=job.source_platform, settings=settings,
        ).status
        if len(_SHORTLIST_CACHE) > 20_000:
            _SHORTLIST_CACHE.clear()
        _SHORTLIST_CACHE[key] = status
    return status


def job_to_list_dict(job: Job) -> dict[str, Any]:
    """Job card for GET /api/jobs: only what the list views read.

    Readers: the Jobs list (rows, search, filters, sort), Signal's role picker and
    header, the Analytics board and the search palette. Everything else (full JD,
    reports, drafts, fit reasons, liveness, documents) is on GET /jobs/{id}.
    Optional fields are left out when empty; the web client reads a missing key
    like null. At ~1,700 roles the full card was 5.8 MB.
    """
    raw = job.raw_payload or {}
    scout = raw.get("scout") if isinstance(raw.get("scout"), dict) else {}
    company = job.company
    rank = job_rank_signals(job)
    ats = raw.get("ats") if isinstance(raw.get("ats"), dict) else {}
    draft = raw.get("application_draft")
    card: dict[str, Any] = {
        "id": job.id,
        "title": job.title,
        "company": company.name if company else None,
        "company_domain": company.domain if company else None,
        "locations": job.locations or [],
        "status": job.status.value,
        "status_label": JOB_STATUS_LABELS.get(job.status.value, job.status.value),
        "created_at": iso_utc(job.created_at),
        "posted_at": iso_utc(job.posted_at),
        "source_url": job.source_url,
        "scout_score": scout.get("relevance_score"),
        "resume_score": best_resume_report(raw).get("match_score"),
        "shortlist_status": list_shortlist_status(job, raw),
        "description": _search_snippet(job.description),
        "visa": _list_visa(job),
        "rank": {key: rank[key] for key in _LIST_RANK_KEYS if not _is_empty(rank.get(key))},
    }
    # The row link takes the first usable of ats.apply_url, apply_url, source_url, so a
    # copy of the next URL in that order picks the same link and can be left out.
    ats_url = ats.get("apply_url") if ats.get("apply_url") != job.apply_url else None
    apply_url = job.apply_url
    if apply_url == job.source_url and not ats.get("apply_url"):
        apply_url = None
    evaluation = _without_empty(_slim_evaluation(raw.get("evaluation")))
    if evaluation.get("hard_stops"):
        # The list counts dealbreakers and names the first one.
        evaluation["hard_stops"] = evaluation["hard_stops"][:1]
    optional = {
        "apply_url": apply_url,
        "ats": {"apply_url": ats_url} if ats_url else None,
        "evaluation": evaluation,
        "resume_analyses": _slim_resume_analyses(raw.get("resume_analyses")),
        "interview_prep": _without_empty(_slim_interview_prep(raw.get("interview_prep"))),
        "followups": _slim_followups(raw.get("followups")),
        "application_draft": isinstance(draft, dict) and bool(draft),
    }
    card.update(_without_empty(optional))
    return card


def contact_to_dict(
    c: Contact,
    *,
    job_title_by_id: dict[str, str] | None = None,
    override_job_id: str | None = None,
    override_job_title: str | None = None,
    shared_jobs: list[dict[str, str]] | None = None,
    sibling_contact_ids: list[str] | None = None,
) -> dict[str, Any]:
    brief = c.research_brief or {}
    meta = c.metadata_json or {}
    is_alum = bool(meta.get("is_cmu_alumni"))
    ai_generated = bool(meta.get("email_ai_generated"))
    ai_guess = meta.get("email_ai_guess") or (c.email if ai_generated else None)
    cs_email = meta.get("careershift_email")
    if not cs_email and meta.get("careershift_email_fetched_at") and c.email and not ai_generated:
        cs_email = c.email
    job_id = override_job_id or meta.get("source_job_id")
    job_title = override_job_title
    if job_title is None and job_id and job_title_by_id:
        job_title = job_title_by_id.get(job_id)
    return {
        "id": c.id,
        "full_name": c.full_name,
        "title": c.title,
        "email": c.email,
        "email_ai_guess": ai_guess,
        "careershift_email": cs_email,
        "linkedin_url": c.linkedin_url,
        "location": c.location,
        "priority_rank": c.priority_rank,
        "has_research": bool(c.research_brief),
        "research_hook": brief.get("outreach_hook") or brief.get("summary"),
        "research_brief": brief if brief else None,
        "tier": meta.get("tier"),
        "is_cmu_alumni": is_alum,
        "employment_status": meta.get("employment_status"),
        "employment_reason": meta.get("employment_reason"),
        "email_ai_generated": ai_generated,
        "careershift_email_fetched": bool(meta.get("careershift_email_fetched_at")),
        "careershift_email_manual": bool(meta.get("careershift_email_manual")),
        "send_email_enabled": bool(meta.get("send_email_enabled")),
        "job_id": job_id,
        "job_title": job_title,
        "shared_jobs": shared_jobs or [],
        "linked_job_count": len(shared_jobs or []) + (1 if job_id else 0),
        "sibling_contact_ids": sibling_contact_ids or [],
    }



def iso_utc(value) -> str | None:
    """ISO timestamp with an explicit UTC offset.

    SQLite returns naive UTC datetimes; sent without an offset, browsers read
    them as local time and showed every created/posted time ~5 hours off.
    """
    if value is None:
        return None
    from datetime import timezone as _tz

    if getattr(value, "tzinfo", None) is None and hasattr(value, "replace") and hasattr(value, "hour"):
        value = value.replace(tzinfo=_tz.utc)
    return value.isoformat()

def outreach_to_dict(o: Outreach, contact: Contact | None = None) -> dict[str, Any]:
    notes = o.validation_notes or {}
    return {
        "id": o.id,
        "contact_id": o.contact_id,
        "contact_name": contact.full_name if contact else None,
        "contact_title": contact.title if contact else None,
        "job_id": o.job_id,
        "channel": o.channel.value if hasattr(o.channel, "value") else str(o.channel),
        "subject": o.subject,
        "body": o.body,
        "status": o.status.value if hasattr(o.status, "value") else str(o.status),
        "created_at": iso_utc(o.created_at),
        "ai_generated": notes.get("ai_generated", True),
        "generator": notes.get("generator", "openrole-llm"),
        "needs_review": bool(notes.get("needs_review")),
        "voice_issues": list(notes.get("voice_issues") or []),
        "low_confidence_research": bool(notes.get("low_confidence_research")),
        "kind": notes.get("kind") or "cold",
    }


def pipeline_state_for_job(
    job: Job,
    contacts: list[Contact] | None = None,
    *,
    draft_count: int,
    contact_count: int | None = None,
    researched_count: int | None = None,
) -> dict[str, str]:
    if contacts is not None:
        n_contacts = len(contacts)
        researched = sum(1 for c in contacts if c.research_brief)
    else:
        n_contacts = int(contact_count or 0)
        researched = int(researched_count or 0)
    raw = job.raw_payload or {}
    resume_report = best_resume_report(raw)
    resume_analyses = raw.get("resume_analyses") or {}
    has_resume = bool(resume_analyses) or bool(resume_report)
    has_evaluation = bool(raw.get("evaluation")) and not bool(
        (raw.get("evaluation") or {}).get("error")
        if isinstance(raw.get("evaluation"), dict)
        else False
    )
    has_documents = bool((raw.get("documents") or {}).get("tailored_pdf_path")) or bool(
        (raw.get("documents") or {}).get("html_path")
    )
    # Step 7: apply assist form draft only — interview prep is a separate artifact.
    has_apply_assist = bool(raw.get("application_draft"))
    return {
        "role": "done",
        "qualify": "done" if has_evaluation else "pending",
        "people": "done" if n_contacts else "pending",
        "research": "done" if n_contacts and researched >= n_contacts else "pending",
        "outreach": "done" if draft_count else "pending",
        # Step 6: resume analysis / tailored docs
        "apply": "done" if has_resume or has_documents else "pending",
        # Step 7: ATS form draft answers (interview prep does not complete this)
        "apply_assist": "done" if has_apply_assist else "pending",
    }


def _jd_placeholder(job) -> bool:
    from openrole.agents.jd_enrich import is_placeholder_jd

    return bool((job.raw_payload or {}).get("jd_missing")) or is_placeholder_jd(job.description)
