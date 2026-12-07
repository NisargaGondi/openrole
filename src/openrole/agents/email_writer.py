"""Draft cold email and LinkedIn notes from research briefs."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from openrole.db.models import Contact, Job
from openrole.db.repository import get_contact_shared_jobs, save_outreach_draft
from openrole.db.session import session_scope
from openrole.agents.outreach_prompts import (
    build_draft_system_prompt,
    max_words_for_tier,
    resolve_contact_tier,
    short_role_title,
    tier_label,
)
from openrole.agents.voice import fit_linkedin_note, lint_message, scrub_subject, scrub_text
from openrole.llm import get_chat_model
from openrole.llm.parse import LLMJSONError, extract_llm_text, parse_json_object
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.vault.context import inject_vault_context


class EmailWriterError(Exception):
    pass


def draft_outreach_for_contact(*, contact_id: str, job_id: str) -> dict[str, Any]:
    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        job = session.get(Job, job_id)
        if contact is None or job is None:
            raise EmailWriterError("Contact or job not found")
        if not contact.research_brief:
            raise EmailWriterError("Run research on this contact first.")

        profile = load_candidate_profile()
        saved = _save_drafts_for_contact(
            session,
            contact=contact,
            job=job,
            brief=contact.research_brief,
            profile=profile,
        )
        session.commit()
        return {"status": "ok", "drafts": saved, "profile_warnings": profile.get("warnings") or []}


def draft_outreach_for_job(*, job_id: str, auto_research: bool = True) -> dict[str, Any]:
    """Research (if needed) and draft outreach for every contact found for this job."""
    from openrole.agents.person_research import build_research_brief
    from openrole.db.repository import list_contacts_for_job, save_research_brief

    profile = load_candidate_profile()
    drafted: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or not job.company_id:
            raise EmailWriterError("Job not found")
        contacts = list_contacts_for_job(
            session,
            company_id=job.company_id,
            source_job_id=job_id,
        )
        if not contacts:
            raise EmailWriterError("No contacts for this job — run **Find people** on the Jobs tab.")

        for contact in contacts:
            try:
                if not contact.research_brief:
                    if not auto_research:
                        skipped.append(
                            {
                                "contact_id": contact.id,
                                "name": contact.full_name,
                                "reason": "no research brief",
                            }
                        )
                        continue
                    company_name = contact.company.name if contact.company else "Unknown"
                    brief = build_research_brief(
                        contact=contact,
                        job=job,
                        company_name=company_name,
                    )
                    save_research_brief(session, contact.id, brief.to_db_dict())
                    session.refresh(contact)

                saved = _save_drafts_for_contact(
                    session,
                    contact=contact,
                    job=job,
                    brief=contact.research_brief or {},
                    profile=profile,
                )
                drafted.append(
                    {
                        "contact_id": contact.id,
                        "full_name": contact.full_name,
                        "drafts": saved,
                    }
                )
            except Exception as exc:
                errors.append(
                    {
                        "contact_id": contact.id,
                        "name": contact.full_name,
                        "error": str(exc),
                    }
                )

        session.commit()

    return {
        "status": "ok" if drafted and not errors else ("partial" if drafted else "failed"),
        "contact_count": len(contacts),
        "drafted_count": len(drafted),
        "drafted": drafted,
        "skipped": skipped,
        "errors": errors,
        "profile_warnings": profile.get("warnings") or [],
    }


def _save_drafts_for_contact(
    session,
    *,
    contact: Contact,
    job: Job,
    brief: dict[str, Any],
    profile: dict[str, Any],
) -> list[dict[str, str]]:
    shared_roles = get_contact_shared_jobs(session, contact, current_job_id=job.id)
    payloads = _generate_drafts(
        contact=contact,
        job=job,
        brief=brief,
        profile=profile,
        also_interested_roles=shared_roles,
    )
    return save_draft_payloads(session, contact=contact, job=job, payloads=payloads)


def save_draft_payloads(
    session,
    *,
    contact: Contact,
    job: Job,
    payloads: dict[str, Any],
    preserve_existing: bool = False,
) -> list[dict[str, str]]:
    """Persist email + LinkedIn drafts with their voice-check notes."""
    saved: list[dict[str, str]] = []
    lint = payloads.get("lint") or {}
    for channel in ("email", "linkedin"):
        draft = payloads.get(channel) or {}
        if not draft.get("body"):
            continue
        issues = list(lint.get(channel) or [])
        row = save_outreach_draft(
            session,
            contact_id=contact.id,
            job_id=job.id,
            channel=channel,
            subject=draft.get("subject") if channel == "email" else None,
            body=str(draft.get("body") or ""),
            preserve_existing=preserve_existing,
            quality={
                "voice_issues": issues,
                "needs_review": bool(issues) or bool(payloads.get("low_confidence")),
                "low_confidence_research": bool(payloads.get("low_confidence")),
            },
        )
        saved.append({"id": row.id, "channel": channel, "contact_id": contact.id})
    return saved


def load_user_profile() -> dict[str, Any]:
    """Backward-compatible alias for draft writers."""
    return load_candidate_profile()


# --- Writer input -------------------------------------------------------------------

_REQ_HEADER_RE = re.compile(
    r"(what you'?ll do|what you will do|responsibilities|about the role|the role|"
    r"what we'?re looking for|requirements|qualifications|you have|you might be|"
    r"minimum qualifications|basic qualifications|who you are)",
    re.I,
)
_UNRELIABLE_SIGNAL_RE = re.compile(
    r"(unreliable|name collision|different person|may not be|unclear|unverified|possible departure)",
    re.I,
)
MIN_RESEARCH_CONFIDENCE = 0.5


def role_brief(job: Job, *, limit: int = 1600) -> str:
    """The part of the posting that describes the work, not the company pitch.

    Writers used to get the first 3,000 characters of raw HTML, which is mostly
    "About us" marketing: that is where the flattery and mission-mapping came from.
    """
    raw = job.description or ""
    if "<" in raw and ">" in raw:
        from openrole.scrapers.universal import _html_to_text

        text = _html_to_text(raw)
    else:
        text = raw
    text = re.sub(r"[ \t]+", " ", text).strip()
    match = _REQ_HEADER_RE.search(text)
    start = match.start() if match and match.start() < max(0, len(text) - 300) else 0
    return text[start : start + limit].strip()


def recipient_facts(brief: dict[str, Any]) -> tuple[list[dict[str, str]], float]:
    """Sourced, checkable facts about the recipient — never pre-written hooks."""
    try:
        confidence = float(brief.get("confidence") or 0.5)
    except (TypeError, ValueError):
        confidence = 0.5
    facts: list[dict[str, str]] = []
    if confidence >= MIN_RESEARCH_CONFIDENCE:
        for sig in brief.get("public_signals") or []:
            if not isinstance(sig, dict):
                continue
            summary = str(sig.get("summary") or "").strip()
            url = str(sig.get("url") or "").strip()
            if not summary or not url or _UNRELIABLE_SIGNAL_RE.search(summary):
                continue
            facts.append({"fact": summary[:300], "source": url, "kind": str(sig.get("type") or "other")})
    return facts[:3], confidence


def _writer_context(
    *,
    contact: Contact,
    job: Job,
    brief: dict[str, Any],
    profile: dict[str, Any],
    also_interested_roles: list[dict[str, str]] | None,
) -> tuple[dict[str, Any], list[dict[str, str]], float]:
    tier = resolve_contact_tier(contact)
    facts, confidence = recipient_facts(brief)
    full_name = str(profile.get("name") or "").strip()
    first_name = full_name.split()[0] if full_name else ""
    context = {
        "recipient": {
            "name": contact.full_name,
            "first_name": (contact.full_name or "").split()[0] if contact.full_name else "",
            "title": contact.title,
            "contact_type": tier_label(tier),
        },
        "role": {
            "title": short_role_title(job.title),
            "full_title": job.title,
            "company": contact.company.name if contact.company else None,
            "team_or_department": job.department,
            "locations": job.locations,
            "what_the_job_involves": role_brief(job),
        },
        "also_interested_roles": also_interested_roles or [],
        "application": application_context(job),
        "research": {
            "recipient_facts": facts,
            "note": (
                "No reliable facts about this person. Do not mention anything about them beyond "
                "their title and team."
                if not facts
                else "Use at most one of these facts, only if it fits naturally."
            ),
        },
        "candidate_profile": {
            "name": full_name,
            "first_name": first_name,
            "linkedin_url": profile.get("linkedin_url"),
            "website_url": profile.get("website_url"),
            "graduation": profile.get("graduation"),
            "role_search": profile.get("role_search"),
            "visa_status": profile.get("visa_status"),
            "full_context": profile.get("prompt_context"),
        },
    }
    return context, facts, confidence


def role_phrases(job: Job, company: str | None) -> tuple[str, ...]:
    """Phrases every note about this role contains; not evidence of a template."""
    from openrole.agents.outreach_prompts import short_role_title

    return tuple(p for p in (job.title, short_role_title(job.title), company) if p)


def application_context(job: Job) -> dict[str, Any]:
    """Whether he has applied, so a draft never claims an application that doesn't exist."""
    status = getattr(job.status, "value", job.status) or ""
    applied = str(status).lower() in {"applied", "assessment", "interviewing", "offer"}
    tracker = (job.raw_payload or {}).get("tracker") or {}
    when = str(tracker.get("applied_at") or "")[:10] or None
    if applied:
        note = f"He has applied to this role{f' (on {when})' if when else ''}. It is fine to say so."
    else:
        note = (
            "He has NOT applied yet. Never say or imply he applied. "
            "Say he is applying or about to apply, or just ask about the role."
        )
    return {"applied": applied, "applied_on": when if applied else None, "note": note}


def _generate_drafts(
    *,
    contact: Contact,
    job: Job,
    brief: dict[str, Any],
    profile: dict[str, Any],
    revision_feedback: str | None = None,
    also_interested_roles: list[dict[str, str]] | None = None,
    sibling_bodies: list[str] | None = None,
) -> dict[str, Any]:
    """Write one email + LinkedIn note, voice-check them, and fix once if needed.

    Returns ``{"email": {...}, "linkedin": {...}, "lint": {"email": [...],
    "linkedin": [...]}, "low_confidence": bool}``.
    """
    try:
        model = get_chat_model(writing=True, temperature=0.6, max_tokens=1400)
    except RuntimeError as exc:
        raise EmailWriterError(str(exc)) from exc

    tier = resolve_contact_tier(contact)
    context, facts, confidence = _writer_context(
        contact=contact,
        job=job,
        brief=brief,
        profile=profile,
        also_interested_roles=also_interested_roles,
    )
    company_name = contact.company.name if contact.company else None
    system = build_draft_system_prompt(
        tier=tier,
        revision_feedback=revision_feedback,
        graduation=profile.get("graduation"),
        role_search=profile.get("role_search"),
        company=company_name,
        role_title=job.title,
    )
    messages = [
        SystemMessage(content=system),
        HumanMessage(content=json.dumps(context, ensure_ascii=False)[:60_000]),
    ]
    messages = inject_vault_context(messages, job_id=job.id, query=f"{job.title} outreach")

    data = _invoke_json(model, messages)
    drafts = _clean_payload(data)
    shared_phrases = role_phrases(job, company_name)
    lint = _lint_payload(drafts, tier=tier, cited=bool(facts), siblings=sibling_bodies or [], ignore=shared_phrases)

    if lint["email"] or lint["linkedin"]:
        fixes = "\n".join(
            [f"- email: {p}" for p in lint["email"]] + [f"- linkedin: {p}" for p in lint["linkedin"]]
        )
        retry = list(messages) + [
            AIMessage(content=json.dumps(drafts, ensure_ascii=False)),
            HumanMessage(
                content=(
                    "Rewrite both messages fixing exactly these problems, keep everything else "
                    "that was good, and return the same JSON shape:\n" + fixes
                )
            ),
        ]
        try:
            fixed = _clean_payload(_invoke_json(model, retry))
            fixed_lint = _lint_payload(fixed, tier=tier, cited=bool(facts), siblings=sibling_bodies or [],
                                       ignore=shared_phrases)
            if len(fixed_lint["email"]) + len(fixed_lint["linkedin"]) <= len(lint["email"]) + len(lint["linkedin"]):
                drafts, lint = fixed, fixed_lint
        except EmailWriterError:
            pass

    return {
        **drafts,
        "lint": lint,
        "low_confidence": confidence < MIN_RESEARCH_CONFIDENCE,
    }


def _invoke_json(model, messages: list) -> dict[str, Any]:
    last_error: str | None = None
    attempt_messages = list(messages)
    for attempt in range(2):
        response = model.invoke(attempt_messages)
        try:
            data = parse_json_object(extract_llm_text(response), error_label="Draft writer")
        except LLMJSONError as exc:
            last_error = str(exc)
            if attempt == 0:
                attempt_messages = attempt_messages + [
                    HumanMessage(
                        content=(
                            "Your previous reply was not valid JSON. Return ONLY a single JSON "
                            'object with keys "email" and "linkedin", no markdown, no prose.'
                        )
                    )
                ]
                continue
            raise EmailWriterError(last_error) from exc
        if isinstance(data, dict):
            return data
        last_error = "Draft writer returned a non-object"
    raise EmailWriterError(last_error or "Draft writer returned invalid JSON")


def _clean_payload(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    email = data.get("email") if isinstance(data.get("email"), dict) else {}
    linkedin = data.get("linkedin") if isinstance(data.get("linkedin"), dict) else {}
    return {
        "email": {
            "subject": scrub_subject(str(email.get("subject") or "")) or None,
            "body": scrub_text(str(email.get("body") or "")),
        },
        "linkedin": {"subject": None, "body": fit_linkedin_note(scrub_text(str(linkedin.get("body") or "")))},
    }


def _lint_payload(
    drafts: dict[str, dict[str, Any]],
    *,
    tier,
    cited: bool,
    siblings: list[str],
    ignore: tuple[str, ...] = (),
) -> dict[str, list[str]]:
    email = drafts.get("email") or {}
    linkedin = drafts.get("linkedin") or {}
    return {
        "email": lint_message(
            body=str(email.get("body") or ""),
            subject=email.get("subject"),
            channel="email",
            max_words=max_words_for_tier(tier),
            cited_signals=cited,
            sibling_bodies=siblings,
            ignore_phrases=ignore,
        )
        if email.get("body")
        else ["Email body is empty."],
        "linkedin": lint_message(
            body=str(linkedin.get("body") or ""),
            channel="linkedin",
            max_chars=200,
            cited_signals=cited,
        )
        if linkedin.get("body")
        else [],
    }
