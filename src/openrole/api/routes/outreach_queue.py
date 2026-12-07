"""Send queue: every ready outreach draft across active jobs, best fits first.

Nothing is sent from here. Each email draft carries a Gmail compose link the
candidate opens and sends herself; LinkedIn drafts carry the profile URL. She
marks a message sent from its card (per message, never in bulk).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select, update

from openrole.db.models import Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import session_scope
from openrole.integrations.gmail_client import gmail_compose_url

router = APIRouter(tags=["outreach"])

_ACTIVE = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)
_PURSUED = (JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)


def _job_rank(job: Job) -> float:
    raw = job.raw_payload or {}
    evaluation = raw.get("evaluation") or {}
    scout = raw.get("scout") or {}
    if evaluation.get("score") is not None:
        try:
            return float(evaluation["score"]) * 20
        except (TypeError, ValueError):
            pass
    try:
        return float(scout.get("relevance_score") or 0)
    except (TypeError, ValueError):
        return 0.0


_WARMTH_BONUS = {0: 30, 1: 20, 2: 10, 3: 5, 4: 0, 5: 0}
TOP_PICKS = 8


def warmth(meta: dict[str, Any] | None, title: str | None) -> tuple[int, str]:
    """(rank, label): lower rank = more likely to answer.

    Measured on his sends (Dec 2026): a recruiter for the role answered 1 of 4,
    an executive 1 of 21, team engineers 0 of 66. CMU alumni share his school.
    """
    from openrole.agents.warm_contacts import recruiter_kind

    meta = meta or {}
    tier = str(meta.get("tier") or "")
    alum = bool(meta.get("is_cmu_alumni"))
    kind = meta.get("recruiter_kind") or recruiter_kind(title)
    if kind or tier in ("ROLE_RECRUITER", "GENERAL_RECRUITER"):
        label = {"early_career": "University recruiter", "technical": "Technical recruiter"}.get(kind or "", "Recruiter")
        rank = 0 if kind in ("early_career", "technical") or tier == "ROLE_RECRUITER" else 1
        return rank, label + (" · CMU alum" if alum else "")
    if alum:
        return 0, "CMU alum"
    return {
        "HIRING_MANAGER": (2, "Hiring manager"),
        "EXECUTIVE": (3, "Executive"),
        "TEAM_ENGINEER": (4, "Engineer"),
    }.get(tier, (5, ""))


def top_picks(groups: list[dict[str, Any]], limit: int = TOP_PICKS) -> list[dict[str, Any]]:
    """The few drafts to send first: warm people on the best-fit roles, one per person."""
    scored = []
    for g in groups:
        if g.get("recommendable") is False:
            continue
        for d in g["drafts"]:
            if d["needs_review"] or d.get("legacy_template") or not d.get("employment_evidence"):
                continue
            score = float(g["rank"]) + _WARMTH_BONUS.get(d["warmth_rank"], 0)
            # A verified address or a LinkedIn note beats a guessed address.
            prefer = 0 if (d["channel"] == "email" and not d["email_guessed"]) else 1 if d["channel"] == "linkedin" else 2
            scored.append((-score, prefer, d["contact_name"] or "", g, d))
    scored.sort(key=lambda row: row[:3])
    picks: list[dict[str, Any]] = []
    seen: set[str] = set()
    per_company: dict[str, int] = {}
    recruiter_at: set[str] = set()
    for _neg, _prefer, _name, g, d in scored:
        company = (g.get("company") or g["job_id"]).lower()
        is_recruiter = "recruiter" in (d.get("warmth") or "").lower()
        # One recruiter and two people per company: three recruiters at the
        # same company getting the same note reads as spam.
        if d["contact_id"] in seen or per_company.get(company, 0) >= 2 or (is_recruiter and company in recruiter_at):
            continue
        seen.add(d["contact_id"])
        per_company[company] = per_company.get(company, 0) + 1
        if is_recruiter:
            recruiter_at.add(company)
        picks.append({
            "draft_id": d["id"], "job_id": g["job_id"], "company": g["company"], "title": g["title"],
            "contact_name": d["contact_name"], "contact_title": d["contact_title"], "channel": d["channel"],
            "warmth": d["warmth"],
            "employment_evidence": d["employment_evidence"],
        })
        if len(picks) >= limit:
            break
    return picks


@router.get("/outreach/queue")
def outreach_queue(
    include_unsendable: bool = False,
    limit_jobs: Annotated[int, Query(ge=1, le=500)] = 40,
) -> dict[str, Any]:
    """Drafts ready to send, grouped by job. Drafts without an address are hidden by default."""
    from openrole.agents.shortlist import assess_shortlist

    with session_scope() as session:
        rows = session.execute(
            select(Outreach, Contact, Job)
            .join(Contact, Contact.id == Outreach.contact_id)
            .join(Job, Job.id == Outreach.job_id)
            .where(Outreach.status == OutreachStatus.DRAFT)
            .where(Job.status.in_(_ACTIVE))
        ).all()
        contacted = set(
            session.scalars(
                select(Outreach.contact_id).where(
                    Outreach.status.in_([OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE])
                )
            )
        )
        from openrole.agents.employment_verify import EXCLUDED_EMPLOYMENT

        groups: dict[str, dict[str, Any]] = {}
        from openrole.tools.mail_domain import has_mx

        hidden = {"no_address": 0, "already_contacted": 0, "not_at_company": 0, "undeliverable": 0}
        for outreach, contact, job in rows:
            is_email = outreach.channel == OutreachChannel.EMAIL
            meta = contact.metadata_json or {}
            email = (contact.email or "").strip()
            email_ok = bool(email) and meta.get("email_actionable", True) is not False
            address = email if is_email else (contact.linkedin_url or "")
            sendable = email_ok if is_email else bool(contact.linkedin_url)
            if (outreach.validation_notes or {}).get("kind") in {"nudge", "followup", "reply"}:
                continue  # shown in the Follow-ups section
            if contact.id in contacted:
                hidden["already_contacted"] += 1
                continue
            if (contact.metadata_json or {}).get("employment_status") in EXCLUDED_EMPLOYMENT:
                # LinkedIn shows them elsewhere, or never ties them to this company.
                hidden["not_at_company"] += 1
                continue
            if not sendable and not include_unsendable:
                hidden["no_address"] += 1
                continue
            bounced = bool((contact.metadata_json or {}).get("email_bounced")) if contact is not None else False
            if is_email and not include_unsendable and (
                bounced or has_mx(email.rsplit("@", 1)[-1].lower()) is False
            ):
                # A bounce seen in his inbox (inbox_sync) or no mail server at all.
                # notion.so, googledeepmind.com: no mail server, the email would bounce.
                hidden["undeliverable"] += 1
                continue
            notes = outreach.validation_notes or {}
            voice_issues = list(notes.get("voice_issues") or [])
            low_confidence = bool(notes.get("low_confidence_research")) and not notes.get("edited_by_candidate")
            if not is_email and len(outreach.body) > 200 and not any("char" in issue for issue in voice_issues):
                voice_issues.append(f"Too long: {len(outreach.body)} characters, keep it at 200 or fewer.")
            if job.id not in groups:
                raw = job.raw_payload or {}
                live = (raw.get("liveness") or {}).get("status") != "expired" and (
                    (raw.get("source_refresh") or {}).get("status") != "closed"
                )
                eligible = job.status in _PURSUED or assess_shortlist(
                    title=job.title, description=job.description, locations=job.locations, raw=raw,
                    source_platform=job.source_platform,
                ).status == "shortlist"
                groups[job.id] = {
                    "job_id": job.id,
                    "title": job.title,
                    "company": job.company.name if job.company else None,
                    "rank": round(_job_rank(job), 1),
                    "status": job.status.value,
                    "recommendable": live and eligible,
                    "drafts": [],
                }
            group = groups[job.id]
            warm_rank, warm_label = warmth(meta, contact.title)
            evidence = next((str(value).strip() for value in (
                meta.get("search_evidence"), meta.get("employment_reason"),
            ) if value and str(value).strip()), "")
            group["drafts"].append(
                {
                    "id": outreach.id,
                    "warmth_rank": warm_rank,
                    "warmth": warm_label,
                    "employment_evidence": evidence[:240] if meta.get("employment_status") == "current" else None,
                    "channel": "email" if is_email else "linkedin",
                    "contact_id": contact.id,
                    "contact_name": contact.full_name,
                    "contact_title": contact.title,
                    "to": address,
                    "email_guessed": is_email and bool(meta.get("email_ai_generated")) and not meta.get("careershift_email"),
                    "subject": outreach.subject,
                    "body": outreach.body,
                    "needs_review": bool(notes.get("needs_review") or voice_issues or low_confidence),
                    "low_confidence_research": low_confidence,
                    # Drafts saved before the Dec 2026 voice rewrite carry no voice check.
                    "legacy_template": "voice_issues" not in notes and not notes.get("edited_by_candidate"),
                    "voice_issues": voice_issues,
                    "compose_url": gmail_compose_url(
                        to=email, subject=outreach.subject or "", body=outreach.body or ""
                    )
                    if is_email and email_ok
                    else None,
                    "linkedin_url": contact.linkedin_url,
                    "created_at": outreach.created_at.isoformat() if outreach.created_at else None,
                }
            )
    ordered = sorted(groups.values(), key=lambda g: (-g["rank"], g["job_id"]))[:limit_jobs]
    for g in ordered:
        g["drafts"].sort(
            key=lambda d: (d["warmth_rank"], d["needs_review"], d["channel"] != "email", d["contact_name"] or "")
        )
    return {
        "jobs": ordered,
        "top_picks": top_picks(ordered),
        "draft_count": sum(len(g["drafts"]) for g in ordered),
        "total_jobs": len(groups),
        "hidden": hidden,
    }


@router.get("/outreach/outcomes")
def outreach_outcomes(days: Annotated[int, Query(ge=7, le=90)] = 30) -> dict[str, Any]:
    """Count dated sends and their recorded outcomes, without estimating missing dates."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=days)
    channels = {
        channel.value: {"sent": 0, "replies": 0, "bounces": 0, "confirmed_by_gmail": 0, "undated": 0}
        for channel in OutreachChannel
    }
    with session_scope() as session:
        rows = session.execute(
            select(Outreach.channel, Outreach.status, Outreach.validation_notes).where(
                Outreach.status.in_((OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE))
            )
        )
        for channel, status, notes in rows:
            count = channels[channel.value]
            notes = notes or {}
            try:
                sent = datetime.fromisoformat(str(notes.get("sent_at") or "").replace("Z", "+00:00"))
            except ValueError:
                count["undated"] += 1
                continue
            sent = sent.replace(tzinfo=timezone.utc) if sent.tzinfo is None else sent
            if not cutoff <= sent <= now:
                continue
            count["sent"] += 1
            count["replies"] += status == OutreachStatus.REPLIED
            count["bounces"] += bool(notes.get("bounced_at"))
            count["confirmed_by_gmail"] += notes.get("sent_at_source") == "gmail"
        by_warmth = outcomes_by_warmth(session)
    return {"window_days": days, "channels": channels, "by_warmth": by_warmth}


def outcomes_by_warmth(session) -> list[dict[str, Any]]:
    """Per kind of person, all time: how many he wrote to and how many answered.

    Counted per person, not per message, and undated sends count too, so this
    checks the warm-first order on the Send page against his own results.
    """
    rows = session.execute(
        select(Outreach.contact_id, Outreach.status, Contact.metadata_json, Contact.title)
        .join(Contact, Contact.id == Outreach.contact_id)
        .where(Outreach.status.in_((OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE)))
    ).all()
    people: dict[str, tuple[int, str, bool]] = {}
    for contact_id, status, meta, title in rows:
        rank, label = warmth(meta, title)
        label = (label or "Other").split(" · ")[0]
        _r, _l, replied = people.get(contact_id, (rank, label, False))
        people[contact_id] = (rank, label, replied or status == OutreachStatus.REPLIED)
    groups: dict[str, dict[str, Any]] = {}
    for rank, label, replied in people.values():
        g = groups.setdefault(label, {"warmth": label, "rank": rank, "people": 0, "replied": 0})
        g["people"] += 1
        g["replied"] += replied
    return sorted(groups.values(), key=lambda g: (g["rank"], g["warmth"]))


class DraftEdit(BaseModel):
    subject: str | None = Field(default=None, max_length=300)
    body: str = Field(min_length=1, max_length=8000)


@router.patch("/outreach/{outreach_id}")
def edit_outreach(outreach_id: str, edit: DraftEdit) -> dict[str, Any]:
    """Save the candidate's own edits to a draft (it then counts as reviewed)."""
    with session_scope() as session:
        row = session.get(Outreach, outreach_id)
        if row is None:
            raise HTTPException(404, "Draft not found")
        if row.status != OutreachStatus.DRAFT:
            raise HTTPException(409, "Only drafts can be edited")
        if not edit.body.strip():
            raise HTTPException(422, "Enter a draft before saving.")
        if row.channel == OutreachChannel.LINKEDIN and len(edit.body.strip()) > 200:
            raise HTTPException(422, "LinkedIn connection notes must be 200 characters or fewer.")
        row.body = edit.body.strip()
        if edit.subject is not None and row.channel == OutreachChannel.EMAIL:
            row.subject = edit.subject
        notes = dict(row.validation_notes or {})
        notes["edited_by_candidate"] = True
        notes["needs_review"] = False
        notes["voice_issues"] = []
        row.validation_notes = notes
        return {"id": row.id, "subject": row.subject, "body": row.body}


@router.get("/outreach/rewrite-legacy")
def rewrite_legacy_status() -> dict[str, Any]:
    """Progress of the background rewrite of old-template drafts."""
    from openrole.agents.outreach_refresh import legacy_rewrite_status

    return legacy_rewrite_status()


@router.post("/outreach/rewrite-legacy")
def rewrite_legacy_start(limit: int | None = None) -> dict[str, Any]:
    """Rewrite every old-template draft in the current voice (drafts only, nothing is sent)."""
    from openrole.agents.outreach_refresh import start_legacy_rewrite

    return start_legacy_rewrite(limit=limit)


@router.post("/outreach/{outreach_id}/rewrite")
def rewrite_outreach(outreach_id: str) -> dict[str, Any]:
    """Rewrite one draft without changing its companion or a newer edit."""
    from openrole.agents.email_writer import EmailWriterError, _generate_drafts
    from openrole.db.repository import get_contact_shared_jobs
    from openrole.tools.candidate_profile import load_candidate_profile

    with session_scope() as session:
        row = session.get(Outreach, outreach_id)
        if row is None or row.job_id is None:
            raise HTTPException(404, "Draft not found")
        if row.status != OutreachStatus.DRAFT:
            raise HTTPException(409, "Only drafts can be rewritten")
        job, contact = row.job, row.contact
        if job is None or contact is None:
            raise HTTPException(404, "Contact or job not found")
        _ = job.company, contact.company
        shared_roles = get_contact_shared_jobs(session, contact, current_job_id=job.id)
        siblings = list(session.scalars(
            select(Outreach.body).join(Job, Job.id == Outreach.job_id).where(
                Job.company_id == job.company_id,
                Outreach.channel == OutreachChannel.EMAIL,
                Outreach.contact_id != contact.id,
                Outreach.status.in_((OutreachStatus.DRAFT, OutreachStatus.SENT, OutreachStatus.REPLIED)),
            ).order_by(Outreach.updated_at.desc()).limit(40)
        ))

    try:
        payloads = _generate_drafts(
            contact=contact,
            job=job,
            brief=contact.research_brief or {},
            profile=load_candidate_profile(),
            also_interested_roles=shared_roles,
            sibling_bodies=siblings,
        )
    except EmailWriterError as exc:
        raise HTTPException(502, str(exc)) from exc

    channel = row.channel.value
    draft = (payloads.get(channel) or {})
    if not draft.get("body"):
        raise HTTPException(502, "The writer returned an empty draft.")
    lint = (payloads.get("lint") or {}).get(channel) or []
    low_confidence = bool(payloads.get("low_confidence"))
    notes = {
        **(row.validation_notes or {}),
        "ai_generated": True,
        "generator": "openrole-llm",
        "edited_by_candidate": False,
        "voice_issues": lint,
        "low_confidence_research": low_confidence,
        "needs_review": bool(lint or low_confidence),
    }
    with session_scope() as session:
        if session.get_bind().dialect.name == "sqlite":
            # Lock before re-reading the draft. Compare dates as loaded values,
            # since SQLite stores timestamps with different precision.
            session.execute(
                update(Outreach).where(Outreach.id == outreach_id)
                .values(updated_at=Outreach.updated_at)
            )
            current = session.get(Outreach, outreach_id)
        else:
            current = session.get(Outreach, outreach_id, with_for_update=True)
        if current is None or any(
            getattr(current, key) != getattr(row, key)
            for key in ("status", "body", "subject", "validation_notes", "updated_at")
        ):
            raise HTTPException(409, "The draft changed while rewriting. Refresh to see the latest version.")
        current.subject = draft.get("subject")
        current.body = draft["body"]
        current.validation_notes = notes
    return {
        "saved": [{"id": outreach_id, "channel": channel, "contact_id": contact.id}],
        "lint": {channel: lint},
        "low_confidence_research": low_confidence,
        channel: draft,
    }


# --- Follow-ups due ----------------------------------------------------------


class FollowupMark(BaseModel):
    status: str = Field(pattern="^(sent|skipped)$")
    draft_id: str | None = None


@router.get("/followups/due")
def followups_due(window_days: int = 21) -> dict[str, Any]:
    """Application follow-ups and reply nudges that are due now (nothing is sent)."""
    from openrole.agents.followup_queue import due_followups

    return due_followups(window_days=max(7, min(int(window_days), 60)))


@router.post("/followups/application/{job_id}/{item_id}/draft")
def followup_application_draft(job_id: str, item_id: str) -> dict[str, Any]:
    from openrole.agents.followup_queue import FollowupQueueError, draft_application_followup

    try:
        return draft_application_followup(job_id, item_id)
    except FollowupQueueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, str(exc)) from exc


@router.post("/followups/application/{job_id}/{item_id}/mark")
def followup_application_mark(job_id: str, item_id: str, body: FollowupMark) -> dict[str, Any]:
    from openrole.agents.followup_queue import FollowupQueueError, mark_application_followup

    try:
        return mark_application_followup(job_id, item_id, body.status)
    except FollowupQueueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/followups/nudge/{outreach_id}/draft")
def followup_nudge_draft(outreach_id: str) -> dict[str, Any]:
    from openrole.agents.followup_queue import FollowupQueueError, draft_nudge

    try:
        return draft_nudge(outreach_id)
    except FollowupQueueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/followups/nudge/{outreach_id}/mark")
def followup_nudge_mark(outreach_id: str, body: FollowupMark) -> dict[str, Any]:
    from openrole.agents.followup_queue import FollowupQueueError, mark_nudge

    try:
        return mark_nudge(outreach_id, body.status, draft_id=body.draft_id)
    except FollowupQueueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/followups/reply/{outreach_id}/draft")
def followup_reply_draft(outreach_id: str) -> dict[str, Any]:
    """Draft his answer to someone who replied (their email is read from Gmail, not stored)."""
    from openrole.agents.followup_queue import FollowupQueueError, draft_reply

    try:
        return draft_reply(outreach_id)
    except FollowupQueueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.post("/followups/reply/{outreach_id}/mark")
def followup_reply_mark(outreach_id: str, body: FollowupMark) -> dict[str, Any]:
    from openrole.agents.followup_queue import FollowupQueueError, mark_reply

    try:
        return mark_reply(outreach_id, body.status, draft_id=body.draft_id)
    except FollowupQueueError as exc:
        raise HTTPException(400, str(exc)) from exc
