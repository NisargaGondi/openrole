"""Follow-up cadence seeding + draft email/LinkedIn bodies.

Inspired by career-ops followup-cadence.mjs / followup-seed.mjs / modes/followup.md.
SoR: job.raw_payload['followups']. Also mirrors drafts into Outreach when a contact
with email exists. Gmail: compose URLs always; optional SMTP send when enabled.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from langchain_core.messages import HumanMessage, SystemMessage

from openrole.config import get_settings
from openrole.db.models import Contact, Job
from openrole.db.repository import save_job_followups
from openrole.db.session import session_scope
from openrole.llm import get_chat_model
from openrole.llm.parse import LLMJSONError, extract_llm_text, parse_json_object
from openrole.schemas.interview import FollowupItem, FollowupsPayload
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.vault.context import inject_vault_context
from sqlalchemy import select

# Mirrors career-ops followup-cadence.mjs DEFAULT_CADENCE
DEFAULT_CADENCE: dict[str, int] = {
    "applied_first": 7,
    "applied_subsequent": 7,
    "applied_max_followups": 2,
    "responded_initial": 1,
    "responded_subsequent": 3,
    "interview_thankyou": 1,
}

_APPLIED_DATE_RE = re.compile(r"\bapplied\s+~?(\d{4}-\d{2}-\d{2})(?![\w-])", re.I)

# Statuses that warrant follow-up seeding (normalized form)
# applied | responded | interview — see resolve_tracker_status / _normalize_status


class FollowupCadenceError(Exception):
    pass


def resolve_cadence(overrides: dict[str, int] | None = None) -> dict[str, int]:
    cadence = dict(DEFAULT_CADENCE)
    if overrides:
        for key, value in overrides.items():
            if key in cadence and isinstance(value, int) and value >= 0:
                cadence[key] = value
    return cadence


def add_days_iso(start: str | date, days: int) -> str:
    if isinstance(start, str):
        d = date.fromisoformat(start)
    else:
        d = start
    return (d + timedelta(days=days)).isoformat()


def today_iso() -> str:
    # The candidate's local calendar day. UTC made every follow-up created after
    # 7-8 pm Eastern land a day late (a "1 day after the interview" thank-you
    # was scheduled two local days out).
    return datetime.now().astimezone().date().isoformat()


def parse_applied_date_from_notes(notes: str | None) -> str | None:
    if not notes:
        return None
    for m in _APPLIED_DATE_RE.finditer(str(notes)):
        candidate = m.group(1)
        if _is_real_calendar_date(candidate):
            return candidate
    return None


def _is_real_calendar_date(iso: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", iso or ""):
        return False
    try:
        y, mo, d = map(int, iso.split("-"))
        parsed = date(y, mo, d)
        return parsed.isoformat() == iso
    except ValueError:
        return False


def resolve_tracker_status(job: Job) -> str:
    """Prefer raw_payload.tracker career-ops status; fall back to JobStatus."""
    tracker = dict((job.raw_payload or {}).get("tracker") or {})
    raw = (
        tracker.get("career_ops_status")
        or tracker.get("status")
        or tracker.get("canonical_status")
        or ""
    )
    if isinstance(raw, str) and raw.strip():
        return _normalize_status(raw)
    status = job.status.value if hasattr(job.status, "value") else str(job.status)
    return _normalize_status(status)


def _normalize_status(raw: str) -> str:
    clean = re.sub(r"\*\*", "", str(raw)).strip().lower()
    clean = re.sub(r"\s+\d{4}-\d{2}-\d{2}.*$", "", clean).strip()
    aliases = {
        "applied": "applied",
        "sent": "applied",
        "responded": "responded",
        "respondido": "responded",
        "interview": "interview",
        "interviewing": "interview",
        "entrevista": "interview",
        "assessment": "interview",
        "offer": "offer",
        "rejected": "rejected",
        "discarded": "discarded",
        "archived": "discarded",
        "skip": "skip",
        "evaluated": "evaluated",
        "reviewing": "evaluated",
        "discovered": "evaluated",
        "waitlist": "responded",
    }
    return aliases.get(clean, clean)


def applied_date_known(job: Job, tracker: dict[str, Any] | None = None) -> bool:
    """True when the application date comes from the tracker or notes, not a fallback."""
    tracker = tracker if tracker is not None else dict((job.raw_payload or {}).get("tracker") or {})
    for key in ("applied_at", "applied_date", "application_date"):
        val = tracker.get(key)
        if isinstance(val, str) and _is_real_calendar_date(val[:10]):
            return True
    return bool(parse_applied_date_from_notes(str(tracker.get("notes") or "")))


def resolve_applied_date(job: Job, tracker: dict[str, Any] | None = None) -> str:
    """Priority: tracker.applied_at / notes Applied YYYY-MM-DD / today.

    Never use evaluation date as a silent measured apply date.
    """
    tracker = tracker if tracker is not None else dict((job.raw_payload or {}).get("tracker") or {})
    for key in ("applied_at", "applied_date", "application_date"):
        val = tracker.get(key)
        if isinstance(val, str) and _is_real_calendar_date(val[:10]):
            return val[:10]
    notes = tracker.get("notes") or ""
    from_notes = parse_applied_date_from_notes(str(notes))
    if from_notes:
        return from_notes
    return today_iso()


def seed_followups_for_job(
    job_id: str,
    *,
    force: bool = False,
    draft_bodies: bool = True,
    cadence_overrides: dict[str, int] | None = None,
) -> dict[str, Any]:
    """Seed follow-up schedule on raw_payload.followups (idempotent unless force)."""
    cadence = resolve_cadence(cadence_overrides)
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise FollowupCadenceError("Job not found")
        company = job.company.name if job.company else ""
        title = job.title or ""
        tracker = dict((job.raw_payload or {}).get("tracker") or {})
        existing = (job.raw_payload or {}).get("followups")
        status = resolve_tracker_status(job)
        applied_date = resolve_applied_date(job, tracker)
        evaluation = (job.raw_payload or {}).get("evaluation") or {}

        if isinstance(existing, dict) and existing.get("items") and not force:
            return {
                "job_id": job_id,
                "seeded": False,
                "reason": "followups already present (pass force=true to re-seed)",
                "followups": existing,
            }

        if status not in ("applied", "responded", "interview") and not force:
            raise FollowupCadenceError(
                f"Status '{status}' is not actionable for follow-ups "
                "(need applied / responded / interview). Pass force=true to override."
            )

        items = _plan_items(status=status, applied_date=applied_date, cadence=cadence)
        payload = FollowupsPayload(
            items=items,
            cadence=cadence,
            tracker_status=status,
            applied_date=applied_date,
            seeded_at=datetime.now(timezone.utc).isoformat(),
            source="openrole_followup_cadence",
        )
        data = payload.model_dump()
        # Scheduling still needs a date, but drafts must not claim one we guessed.
        data["applied_date_known"] = applied_date_known(job, tracker)
        # stash context for drafts
        data["_draft_context"] = {
            "company": company,
            "title": title,
            "evaluation_score": evaluation.get("score") if isinstance(evaluation, dict) else None,
            "report_excerpt": ((evaluation.get("report_markdown") or "")[:2000])
            if isinstance(evaluation, dict)
            else "",
        }
        save_job_followups(session, job_id=job_id, followups={k: v for k, v in data.items() if not k.startswith("_")})
        session.commit()

    if draft_bodies:
        return draft_all_pending(job_id)
    with session_scope() as session:
        job = session.get(Job, job_id)
        followups = (job.raw_payload or {}).get("followups") if job else None
    return {"job_id": job_id, "seeded": True, "followups": followups}


def followup_plan_for_job(job_id: str, **kwargs: Any) -> dict[str, Any]:
    """Alias — plan + seed follow-ups for a job."""
    return seed_followups_for_job(job_id, **kwargs)


def get_followups(job_id: str) -> dict[str, Any] | None:
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise FollowupCadenceError("Job not found")
        raw = job.raw_payload or {}
        followups = raw.get("followups")
        return dict(followups) if isinstance(followups, dict) else None


def draft_all_pending(job_id: str) -> dict[str, Any]:
    """Generate draft bodies for every item still without body text."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise FollowupCadenceError("Job not found")
        followups = dict((job.raw_payload or {}).get("followups") or {})
        items = list(followups.get("items") or [])
        if not items:
            raise FollowupCadenceError("No follow-ups seeded — call seed first.")
        company = job.company.name if job.company else ""
        title = job.title or ""
        evaluation = (job.raw_payload or {}).get("evaluation") or {}
        applied_date = followups.get("applied_date") or resolve_applied_date(job)
        if followups.get("applied_date_known") is False or (
            "applied_date_known" not in followups and not applied_date_known(job)
        ):
            applied_date = ""  # unknown: never state a guessed date in a message
        status = followups.get("tracker_status") or resolve_tracker_status(job)

    profile = load_candidate_profile(fetch_links=False)
    updated: list[dict[str, Any]] = []
    for item in items:
        entry = dict(item)
        if entry.get("body") and entry.get("status") != "draft":
            updated.append(entry)
            continue
        if entry.get("body") and not entry.get("_needs_redraft"):
            updated.append(entry)
            continue
        drafted = _draft_one(
            item=entry,
            company=company,
            title=title,
            applied_date=applied_date,
            status=status,
            evaluation=evaluation if isinstance(evaluation, dict) else {},
            profile=profile,
            job_id=job_id,
        )
        entry.update(drafted)
        entry["status"] = "draft"
        entry["drafted_at"] = datetime.now(timezone.utc).isoformat()
        entry.pop("_needs_redraft", None)
        updated.append(entry)

    followups["items"] = updated
    with session_scope() as session:
        save_job_followups(session, job_id=job_id, followups=followups)
        session.commit()
    _attach_gmail_compose_urls(job_id)
    # Follow-ups are no longer copied into Outreach rows: save_outreach_draft keeps one
    # draft per (contact, job, channel), so each copy overwrote the contact's real draft.
    mirrored = {"mirrored": 0, "reason": "sent from the Follow-ups queue"}
    followups = get_followups(job_id) or followups
    return {
        "job_id": job_id,
        "seeded": True,
        "followups": followups,
        "outreach_mirrored": mirrored,
    }


def regenerate_followup_draft(
    job_id: str,
    followup_id: str | None = None,
    *,
    recipient_name: str | None = None,
    prior_message: str | None = None,
) -> dict[str, Any]:
    """Regenerate one draft (by id) or the next empty/first draft."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise FollowupCadenceError("Job not found")
        followups = dict((job.raw_payload or {}).get("followups") or {})
        items = list(followups.get("items") or [])
        if not items:
            raise FollowupCadenceError("No follow-ups seeded — call seed first.")
        company = job.company.name if job.company else ""
        title = job.title or ""
        evaluation = (job.raw_payload or {}).get("evaluation") or {}
        applied_date = followups.get("applied_date") or resolve_applied_date(job)
        if followups.get("applied_date_known") is False or (
            "applied_date_known" not in followups and not applied_date_known(job)
        ):
            applied_date = ""
        status = followups.get("tracker_status") or resolve_tracker_status(job)

        target_idx = None
        if followup_id:
            for i, it in enumerate(items):
                if it.get("id") == followup_id:
                    target_idx = i
                    break
            if target_idx is None:
                raise FollowupCadenceError(f"Follow-up id not found: {followup_id}")
        else:
            for i, it in enumerate(items):
                if it.get("status") == "draft":
                    target_idx = i
                    break
            if target_idx is None:
                target_idx = 0

        profile = load_candidate_profile(fetch_links=False)
        entry = dict(items[target_idx])
        drafted = _draft_one(
            item=entry,
            company=company,
            title=title,
            applied_date=applied_date,
            status=status,
            evaluation=evaluation if isinstance(evaluation, dict) else {},
            profile=profile,
            job_id=job_id,
            recipient_name=recipient_name,
            prior_message=prior_message,
        )
        entry.update(drafted)
        entry["status"] = "draft"
        entry["drafted_at"] = datetime.now(timezone.utc).isoformat()
        items[target_idx] = entry
        followups["items"] = items
        save_job_followups(session, job_id=job_id, followups=followups)
        session.commit()
        entry_out = entry
    _attach_gmail_compose_urls(job_id)
    # Follow-ups are no longer copied into Outreach rows: save_outreach_draft keeps one
    # draft per (contact, job, channel), so each copy overwrote the contact's real draft.
    mirrored = {"mirrored": 0, "reason": "sent from the Follow-ups queue"}
    followups = get_followups(job_id) or {}
    # refresh entry from payload
    for it in followups.get("items") or []:
        if it.get("id") == entry_out.get("id"):
            entry_out = it
            break
    return {
        "job_id": job_id,
        "followup": entry_out,
        "followups": followups,
        "outreach_mirrored": mirrored,
    }


def _plan_items(*, status: str, applied_date: str, cadence: dict[str, int]) -> list[FollowupItem]:
    items: list[FollowupItem] = []
    if status == "applied":
        max_n = int(cadence.get("applied_max_followups") or 2)
        first_due = add_days_iso(applied_date, int(cadence["applied_first"]))
        items.append(
            FollowupItem(
                id=str(uuid4()),
                kind="applied_first",
                channel="email",
                due_at=first_due,
                sequence=1,
                status="draft",
                notes="First touch after Applied (career-ops default ~7d)",
            )
        )
        if max_n >= 2:
            second_due = add_days_iso(first_due, int(cadence["applied_subsequent"]))
            items.append(
                FollowupItem(
                    id=str(uuid4()),
                    kind="applied_subsequent",
                    channel="email",
                    due_at=second_due,
                    sequence=2,
                    status="draft",
                    notes="Second touch (~7d after first). Stop after max; no 3rd chase.",
                )
            )
    elif status == "responded":
        due = add_days_iso(today_iso(), int(cadence["responded_initial"]))
        items.append(
            FollowupItem(
                id=str(uuid4()),
                kind="responded",
                channel="email",
                due_at=due,
                sequence=1,
                status="draft",
                notes="Company responded — reply / nudge within ~1d",
            )
        )
    elif status == "interview":
        due = add_days_iso(today_iso(), int(cadence["interview_thankyou"]))
        items.append(
            FollowupItem(
                id=str(uuid4()),
                kind="interview_thankyou",
                channel="email",
                due_at=due,
                sequence=1,
                status="draft",
                notes="Interview thank-you (~1d after interview)",
            )
        )
    else:
        # force path — treat like applied first touch
        due = add_days_iso(applied_date, int(cadence["applied_first"]))
        items.append(
            FollowupItem(
                id=str(uuid4()),
                kind="custom",
                channel="email",
                due_at=due,
                sequence=1,
                status="draft",
                notes=f"Forced seed from status={status}",
            )
        )
    return items


def _draft_one(
    *,
    item: dict[str, Any],
    company: str,
    title: str,
    applied_date: str,
    status: str,
    evaluation: dict[str, Any],
    profile: dict[str, Any],
    job_id: str | None = None,
    recipient_name: str | None = None,
    prior_message: str | None = None,
) -> dict[str, str]:
    kind = item.get("kind") or "applied_first"
    sequence = int(item.get("sequence") or 1)
    channel = item.get("channel") or "email"
    name = profile.get("name") or get_settings().candidate_name or "Candidate"

    # Template fallback if the LLM is unavailable or fails. Short, honest, no
    # invented dates or claims (the old templates said "Hi team", used fake
    # "Re:" subjects and "maps to the posting").
    first = (name or "").split()[0] if name else ""
    greet = f"Hi {recipient_name.split()[0]}," if recipient_name else "Hi,"

    def _fallback() -> dict[str, str]:
        role = title or "the role"
        if kind == "interview_thankyou":
            subject = f"Thanks for the conversation about {role}"
            body = (
                f"{greet}\n\nThanks for taking the time to talk about the {role} role at {company}. "
                f"I enjoyed hearing how the team works.\n\nThanks,\n{first}\n"
            )
        elif sequence >= 2:
            subject = f"{role} at {company}"
            body = (
                f"{greet}\n\nChecking on my application for the {role} role at {company}. "
                f"Is there anything else I can send that would help?\n\nThanks,\n{first}\n"
            )
        else:
            when = f" on {applied_date}" if applied_date else ""
            subject = f"My application for {role}"
            body = (
                f"{greet}\n\nI applied to the {role} role at {company}{when}. "
                f"Who would be the right person to talk to about it?\n\nThanks,\n{first}\n"
            )
        if channel == "linkedin":
            body = _trim_linkedin(body)
        return {"subject": subject, "body": body}

    from openrole.agents.voice import HONESTY_RULES, STUDENT_VOICE, scrub_subject, scrub_text

    first_name = (name or "").split()[0] if name else ""
    system = SystemMessage(
        content=(
            "You draft one follow-up message for a job application. It is a DRAFT; never claim "
            "anything was sent.\n\n"
            + STUDENT_VOICE
            + "\n"
            + HONESTY_RULES
            + "\nFOLLOW-UP RULES:\n"
            "- Email: 40 to 80 words. LinkedIn: under 200 characters.\n"
            "- Add one new, true fact from the resume (something built or finished) and one short "
            "question. Do not restate the application.\n"
            "- Never use: just checking in, just following up, touching base, circling back, "
            "add context, would welcome, happy to share, since applying, I remain interested.\n"
            "- Address a person by first name if one is given; otherwise start with 'Hi,'. "
            "Never 'Hi {Company} team'.\n"
            "- Mention the application date only if it is given below. No 'Re:' in the subject.\n"
            f"- Sign off: 'Thanks,\\n{first_name or 'the candidate first name'}'.\n"
            'Return ONLY JSON: {"subject": str, "body": str}'
        )
    )
    resume_excerpt = ""
    for r in (profile.get("resumes") or [])[:1]:
        resume_excerpt = (r.get("text") or "")[:3000]
    human = HumanMessage(
        content=(
            f"Candidate name: {name}\n"
            f"Company: {company}\nRole: {title}\n"
            f"Applied date: {applied_date or 'not recorded (do not mention a date)'}\n"
            f"Tracker status: {status}\n"
            f"Follow-up kind: {kind}\nSequence: {sequence}\nChannel: {channel}\n"
            + (f"Recipient: {recipient_name} (address them by first name)\n" if recipient_name else "")
            + (
                "Earlier message the candidate sent this person (this follow-up replies to it; "
                f"do not repeat it):\n<<<\n{prior_message[:1500]}\n>>>\n"
                if prior_message
                else ""
            )
            + f"Resume excerpt:\n{resume_excerpt}\n"
        )
    )
    try:
        model = get_chat_model(writing=True, temperature=0.6, max_tokens=900)
        raw = model.invoke(
            inject_vault_context([system, human], job_id=job_id, query=f"followup {title}")
        )
        data = parse_json_object(extract_llm_text(raw), error_label="Follow-up draft")
        subject = scrub_subject(str(data.get("subject") or "").strip()) or _fallback()["subject"]
        body = scrub_text(str(data.get("body") or "").strip()) or _fallback()["body"]
        if channel == "linkedin":
            body = _trim_linkedin(body)
        return {"subject": subject, "body": body, "voice_version": 2}
    except (LLMJSONError, Exception):
        return {**_fallback(), "voice_version": 2}


def _trim_linkedin(body: str, limit: int = 300) -> str:
    text = re.sub(r"\s+", " ", body).strip()
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def _pick_followup_contact(session, job_id: str) -> Contact | None:
    """Best company contact with an email for follow-up mirroring."""
    job = session.get(Job, job_id)
    if job is None or not job.company_id:
        return None
    rows = list(session.scalars(select(Contact).where(Contact.company_id == job.company_id)))
    scored: list[tuple[int, Contact]] = []
    for c in rows:
        email = (c.email or "").strip()
        if not email or "@" not in email:
            continue
        score = 1
        if c.research_brief:
            score += 2
        if c.priority_rank is not None:
            score += max(0, 10 - int(c.priority_rank))
        scored.append((score, c))
    if not scored:
        return None
    scored.sort(key=lambda x: x[0], reverse=True)
    return scored[0][1]


def mirror_followups_to_outreach(job_id: str) -> dict[str, Any]:
    """Copy follow-up email drafts into Outreach rows when a contact with email exists."""
    from openrole.db.repository import save_outreach_draft

    created: list[str] = []
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return {"mirrored": 0, "reason": "job_not_found"}
        followups = dict((job.raw_payload or {}).get("followups") or {})
        items = list(followups.get("items") or [])
        contact = _pick_followup_contact(session, job_id)
        if contact is None:
            return {"mirrored": 0, "reason": "no_contact_with_email"}
        for item in items:
            body = (item.get("body") or "").strip()
            if not body:
                continue
            channel = "linkedin" if item.get("channel") == "linkedin" else "email"
            from openrole.agents.outreach_prompts import short_role_title
            from openrole.agents.voice import scrub_subject, scrub_text

            subject = scrub_subject(
                item.get("subject") or f"Following up on the {short_role_title(job.title) or 'role'} role"
            )
            # The follow-up id used to be appended to the body as an HTML comment,
            # and it went out inside 16 sent emails. It now lives in validation_notes.
            clean_body = re.sub(r"\s*<!--\s*followup:[^>]*-->\s*", "", body).strip()
            row = save_outreach_draft(
                session,
                contact_id=contact.id,
                job_id=job_id,
                channel=channel,
                subject=subject if channel == "email" else None,
                body=scrub_text(clean_body),
                quality={"followup_id": item.get("id"), "kind": "followup"},
            )
            item["outreach_id"] = row.id
            item["outreach_contact_id"] = contact.id
            created.append(row.id)
        followups["items"] = items
        save_job_followups(session, job_id=job_id, followups=followups)
        session.commit()
    return {"mirrored": len(created), "outreach_ids": created}


def _attach_gmail_compose_urls(job_id: str) -> None:
    from openrole.integrations.gmail_client import gmail_compose_url

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        followups = dict((job.raw_payload or {}).get("followups") or {})
        items = list(followups.get("items") or [])
        contact_email = ""
        contact = _pick_followup_contact(session, job_id)
        if contact is not None:
            contact_email = (contact.email or "").strip()
        changed = False
        for item in items:
            if item.get("channel") == "linkedin":
                continue
            body = item.get("body") or ""
            subject = item.get("subject") or ""
            if not body:
                continue
            url = gmail_compose_url(to=contact_email, subject=subject, body=body)
            if item.get("gmail_compose_url") != url:
                item["gmail_compose_url"] = url
                changed = True
        if changed:
            followups["items"] = items
            save_job_followups(session, job_id=job_id, followups=followups)
            session.commit()
