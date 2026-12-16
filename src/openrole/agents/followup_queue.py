"""Follow-ups that are due now, across every job, ready to send by hand.

Two kinds:

* Application follow-ups: the cadence items seeded on a job when it moved to
  Applied (job.raw_payload.followups). They were drafted and then never shown
  anywhere: all 186 items in the DB were overdue, unsent drafts.
* Nudges: an email the candidate sent 5 to 21 days ago that got no reply. A short
  reply in the same thread is the follow-up that most often gets an answer.

Nothing here sends anything. Each item carries a Gmail compose link; the
candidate reviews it, sends it from Gmail and marks it sent (one at a time).
Items older than the window are counted as lapsed and not shown.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import select

from openrole.db.models import Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import session_scope
from openrole.integrations.gmail_client import gmail_compose_url

WINDOW_DAYS = 21
NUDGE_AFTER_DAYS = 5
REPLY_WINDOW_DAYS = 14
_FOLLOWUP_JOB_STATUSES = (JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)
_OPEN_ITEM_STATUSES = {"", "planned", "draft", "pending"}


class FollowupQueueError(RuntimeError):
    pass


def _local_today() -> date:
    return datetime.now().astimezone().date()


def _as_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone().date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value:
        try:
            if len(value) == 10:
                return date.fromisoformat(value)
            return _as_date(datetime.fromisoformat(value.replace("Z", "+00:00")))
        except ValueError:
            return None
    return None


def _sent_at(row: Outreach) -> date | None:
    notes = row.validation_notes or {}
    return _as_date(notes.get("sent_at")) or _as_date(row.updated_at)


def _latest_sent_to_job(session, job_id: str) -> tuple[Outreach, Contact] | None:
    rows = session.execute(
        select(Outreach, Contact)
        .join(Contact, Contact.id == Outreach.contact_id)
        .where(Outreach.job_id == job_id)
        .where(Outreach.status.in_([OutreachStatus.SENT, OutreachStatus.REPLIED]))
        .where(Outreach.channel == OutreachChannel.EMAIL)
    ).all()
    rows = [(o, c) for o, c in rows if (c.email or "").strip()]
    if not rows:
        return None
    rows.sort(key=lambda oc: _sent_at(oc[0]) or date.min, reverse=True)
    return rows[0]


def _recipient(session, job: Job) -> dict[str, Any]:
    """Who an application follow-up goes to: the person already emailed about this
    job if any (reply to them), otherwise the best contact with an email."""
    from openrole.agents.followup_cadence import _pick_followup_contact

    prior = _latest_sent_to_job(session, job.id)
    if prior is not None:
        outreach, contact = prior
        return {
            "contact_id": contact.id,
            "contact_name": contact.full_name,
            "contact_title": contact.title,
            "to": (contact.email or "").strip(),
            "prior_subject": outreach.subject,
            "prior_body": outreach.body,
        }
    contact = _pick_followup_contact(session, job.id)
    if contact is None:
        return {"contact_id": None, "contact_name": None, "contact_title": None, "to": ""}
    return {
        "contact_id": contact.id,
        "contact_name": contact.full_name,
        "contact_title": contact.title,
        "to": (contact.email or "").strip(),
    }


def due_followups(*, window_days: int = WINDOW_DAYS, nudge_after_days: int = NUDGE_AFTER_DAYS) -> dict[str, Any]:
    from openrole.agents.application_review import application_review

    today = _local_today()
    oldest = today - timedelta(days=window_days)
    due: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    lapsed = 0
    superseded = 0

    with session_scope() as session:
        jobs = session.scalars(select(Job).where(Job.status.in_(_FOLLOWUP_JOB_STATUSES))).all()
        for job in jobs:
            review = application_review(job, today)
            if review["paused"]:
                continue
            followups = (job.raw_payload or {}).get("followups") or {}
            items = followups.get("items") if isinstance(followups, dict) else None
            if not items:
                continue
            recipient: dict[str, Any] | None = None
            shown = False
            for item in sorted(items, key=lambda i: str(i.get("due_at") or "")):
                if (item.get("status") or "").lower() not in _OPEN_ITEM_STATUSES:
                    continue
                # "Following up on my application" is wrong once they've answered:
                # NOSO was offered one while he was in founder interviews.
                if job.status != JobStatus.APPLIED and str(item.get("kind") or "applied_first").startswith("applied_"):
                    superseded += 1
                    continue
                due_on = _as_date(item.get("due_at"))
                if due_on is None:
                    continue
                if due_on < oldest:
                    lapsed += 1
                    continue
                if shown:
                    break  # one at a time: the second follow-up waits for the first
                shown = True
                if recipient is None:
                    recipient = _recipient(session, job)
                row = {
                    "type": "application",
                    "key": f"app:{job.id}:{item.get('id')}",
                    "job_id": job.id,
                    "item_id": item.get("id"),
                    "company": job.company.name if job.company else None,
                    "title": job.title,
                    "job_status": job.status.value,
                    "kind": item.get("kind"),
                    "channel": item.get("channel") or "email",
                    "due_at": due_on.isoformat(),
                    "days_overdue": (today - due_on).days,
                    "subject": item.get("subject") or "",
                    "body": item.get("body") or "",
                    # Drafts written before the Dec 2026 voice rewrite ("Hi team, ...
                    # a concrete fit point") must be rewritten before sending.
                    "legacy_template": bool(item.get("body")) and item.get("voice_version") != 2,
                    **{k: recipient.get(k) for k in ("contact_id", "contact_name", "contact_title", "to")},
                    "replying_to": recipient.get("prior_subject"),
                }
                row["compose_url"] = (
                    gmail_compose_url(to=row["to"], subject=row["subject"], body=row["body"])
                    if row["body"] and row["channel"] == "email"
                    else None
                )
                if due_on > today:
                    if (due_on - today).days <= 7:
                        upcoming.append(row)
                    continue
                due.append(row)

        # Nudges: emails sent 5-21 days ago, no reply from that person yet.
        replied_contacts = set(
            session.scalars(select(Outreach.contact_id).where(Outreach.status == OutreachStatus.REPLIED))
        )
        sent_rows = session.execute(
            select(Outreach, Contact, Job)
            .join(Contact, Contact.id == Outreach.contact_id)
            .join(Job, Job.id == Outreach.job_id)
            .where(Outreach.status == OutreachStatus.SENT)
            .where(Outreach.channel == OutreachChannel.EMAIL)
            .where(Job.status.notin_([JobStatus.REJECTED, JobStatus.ARCHIVED]))
        ).all()
        nudge_drafts = {
            (o.validation_notes or {}).get("nudge_of"): o
            for o in session.scalars(select(Outreach).where(Outreach.status == OutreachStatus.DRAFT))
            if (o.validation_notes or {}).get("kind") == "nudge"
        }
        seen_contacts: set[str] = set()
        sent_rows = sorted(sent_rows, key=lambda r: _sent_at(r[0]) or date.min, reverse=True)
        for outreach, contact, job in sent_rows:
            if application_review(job, today)["paused"]:
                continue
            notes = outreach.validation_notes or {}
            if contact.id in replied_contacts or contact.id in seen_contacts:
                continue
            if notes.get("nudge_skipped") or notes.get("nudge_sent_id"):
                continue
            sent_on = _sent_at(outreach)
            if sent_on is None:
                continue
            age = (today - sent_on).days
            if age > window_days:
                continue
            seen_contacts.add(contact.id)  # one nudge per person, for their latest email
            if age < nudge_after_days:
                continue
            draft = nudge_drafts.get(outreach.id)
            to = (contact.email or "").strip()
            due.append(
                {
                    "type": "nudge",
                    "key": f"nudge:{outreach.id}",
                    "outreach_id": outreach.id,
                    "draft_id": draft.id if draft else None,
                    "job_id": job.id,
                    "company": job.company.name if job.company else None,
                    "title": job.title,
                    "job_status": job.status.value,
                    "kind": "nudge",
                    "channel": "email",
                    "due_at": (sent_on + timedelta(days=nudge_after_days)).isoformat(),
                    "days_overdue": age - nudge_after_days,
                    "sent_on": sent_on.isoformat(),
                    "subject": draft.subject if draft else "",
                    "body": draft.body if draft else "",
                    "legacy_template": False,
                    "contact_id": contact.id,
                    "contact_name": contact.full_name,
                    "contact_title": contact.title,
                    "to": to,
                    "replying_to": outreach.subject,
                    "compose_url": gmail_compose_url(to=to, subject=draft.subject or "", body=draft.body or "")
                    if draft
                    else None,
                }
            )

        due.extend(_reply_items(session, today))

    # Someone who answered comes first: a fast reply matters more than any nudge.
    due.sort(key=lambda r: (r["type"] != "reply", r["days_overdue"] < 0, -min(r["days_overdue"], 60),
                            r["company"] or ""))
    upcoming.sort(key=lambda r: r["due_at"])
    return {
        "due": due,
        "upcoming": upcoming,
        "lapsed": lapsed,
        "superseded": superseded,
        "window_days": window_days,
        "today": today.isoformat(),
    }


def _reply_items(session, today: date) -> list[dict[str, Any]]:
    """People who answered in the last two weeks and haven't been written back to."""
    rows = session.execute(
        select(Outreach, Contact, Job)
        .join(Contact, Contact.id == Outreach.contact_id)
        .join(Job, Job.id == Outreach.job_id)
        .where(Outreach.status == OutreachStatus.REPLIED)
    ).all()
    drafts = {
        (o.validation_notes or {}).get("reply_of"): o
        for o in session.scalars(select(Outreach).where(Outreach.status == OutreachStatus.DRAFT))
        if (o.validation_notes or {}).get("kind") == "reply"
    }

    def got_on(row: Outreach) -> date | None:
        notes = row.validation_notes or {}
        return _as_date((notes.get("reply") or {}).get("at") or notes.get("replied_at"))

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for outreach, contact, job in sorted(rows, key=lambda r: got_on(r[0]) or date.min, reverse=True):
        notes = outreach.validation_notes or {}
        got = got_on(outreach)
        if got is None or contact.id in seen:
            continue
        seen.add(contact.id)  # their latest answer only
        if notes.get("reply_answered_at") or notes.get("reply_answered_id") or notes.get("reply_skipped"):
            continue
        age = (today - got).days
        if age > REPLY_WINDOW_DAYS:
            continue
        reply = notes.get("reply") or {}
        draft = drafts.get(outreach.id)
        to = (contact.email or "").strip()
        subject = draft.subject if draft else ""
        body = draft.body if draft else ""
        out.append({
            "type": "reply",
            "key": f"reply:{outreach.id}",
            "outreach_id": outreach.id,
            "draft_id": draft.id if draft else None,
            "job_id": job.id,
            "company": job.company.name if job.company else None,
            "title": job.title,
            "job_status": job.status.value,
            "kind": "reply",
            "channel": "email",
            "due_at": got.isoformat(),
            "days_overdue": age,
            "replied_on": got.isoformat(),
            "reply_snippet": str(reply.get("snippet") or "")[:200],
            "subject": subject,
            "body": body,
            "legacy_template": False,
            "contact_id": contact.id,
            "contact_name": contact.full_name,
            "contact_title": contact.title,
            "to": to,
            "replying_to": reply.get("subject") or outreach.subject,
            "compose_url": gmail_compose_url(to=to, subject=subject, body=body) if draft else None,
        })
    return out


_REPLY_RULES = (
    "\nREPLY RULES:\n"
    "- 40 to 110 words. Address them by first name. Thank them in a few words, once.\n"
    "- Answer exactly what they wrote. If they offered a call, say yes and ask what times suit them; "
    "never invent his availability. If they asked for a resume, say it is attached. If they pointed "
    "him to someone, thank them and ask whether they would be comfortable making an introduction. If "
    "it is a no, thank them, accept it, and at most ask to stay in touch.\n"
    "- Facts about him come only from the resume excerpt and the facts given. If they ask something "
    "you cannot answer from those (salary, start date, location preferences, availability), write a "
    "[bracketed placeholder] for him to fill. Never answer demographic or legal questions.\n"
    "- Do not restate the earlier email.\n"
)


def draft_reply(outreach_id: str) -> dict[str, Any]:
    """Draft his answer to someone who replied (saved as a draft; nothing is sent).

    Their email is read read-only from Gmail for this prompt and not stored;
    the stored 200-character snippet is the fallback.
    """
    from openrole.agents.interview_prep import _scrub, stage_email_text
    from openrole.agents.voice import HONESTY_RULES, STUDENT_VOICE, lint_message, scrub_subject, scrub_text
    from openrole.llm import get_chat_model
    from openrole.llm.parse import extract_llm_text, parse_json_object
    from openrole.tools.candidate_profile import load_candidate_profile

    with session_scope() as session:
        replied = session.get(Outreach, outreach_id)
        if replied is None or replied.status != OutreachStatus.REPLIED:
            raise FollowupQueueError("Only an email that got a reply can be answered")
        contact = session.get(Contact, replied.contact_id)
        job = session.get(Job, replied.job_id) if replied.job_id else None
        notes = replied.validation_notes or {}
        reply = dict(notes.get("reply") or {})
        their_name = contact.full_name if contact else ""
        company = job.company.name if job and job.company else ""
        title = job.title if job else ""
        status = job.status.value if job else ""
        mine = (replied.subject or "", replied.body or "")
        contact_id, job_id = replied.contact_id, replied.job_id

    text = ""
    if reply.get("message_id"):
        text = stage_email_text([{"message_id": reply["message_id"], "account": reply.get("account")}],
                                limit=1).get(str(reply["message_id"]), "")
    text = _scrub(text or str(reply.get("snippet") or ""))
    if not text:
        raise FollowupQueueError("Their reply could not be read; open it in Gmail")

    profile = load_candidate_profile(fetch_links=False)
    first_name = (profile.get("name") or "").split()[0] if profile.get("name") else ""
    resume = ((profile.get("resumes") or [{}])[0].get("text") or "")[:2500]
    facts = {k: profile.get(k) for k in ("graduation", "visa_status") if profile.get(k)}
    system = SystemMessage(content=(
        "You write the candidate's answer to someone who replied to his email. It is a DRAFT; "
        "never claim anything was sent.\n\n" + STUDENT_VOICE + "\n" + HONESTY_RULES + _REPLY_RULES
        + f"- Sign off: 'Thanks,\\n{first_name or 'the candidate first name'}'.\n"
        'Return ONLY JSON: {"body": str, "attach_resume": bool}'
    ))
    human = HumanMessage(content=(
        f"They are: {their_name} at {company}. Role: {title} (his status: {status or 'unknown'}).\n"
        f"His email (subject: {mine[0]}):\n<<<\n{mine[1][:1200]}\n>>>\n"
        f"Their reply:\n<<<\n{text[:2500]}\n>>>\n"
        f"Facts: {facts}\nResume excerpt:\n{resume}\n"
    ))
    model = get_chat_model(writing=True, temperature=0.5, max_tokens=700)
    data = parse_json_object(extract_llm_text(model.invoke([system, human])), error_label="Reply")
    body = scrub_text(str(data.get("body") or "").strip())
    if not body:
        raise FollowupQueueError("The writer returned an empty reply")
    issues = lint_message(body=body, channel="email", max_words=130)
    if "[" in body and "]" in body:
        issues.append("Fill in the [bracketed] parts before sending.")
    if data.get("attach_resume") or "attached" in body.lower():
        issues.append("Attach your resume in Gmail before sending.")
    base = reply.get("subject") or mine[0]
    subject = scrub_subject(base if base.lower().startswith("re:") else f"Re: {base}")
    new_notes = {"ai_generated": True, "generator": "openrole-llm", "kind": "reply", "reply_of": outreach_id,
                 "voice_issues": issues, "needs_review": True}
    with session_scope() as session:
        row = next((o for o in session.scalars(select(Outreach).where(
            Outreach.contact_id == contact_id, Outreach.status == OutreachStatus.DRAFT))
            if (o.validation_notes or {}).get("reply_of") == outreach_id), None)
        if row is None:
            row = Outreach(contact_id=contact_id, job_id=job_id, channel=OutreachChannel.EMAIL,
                           status=OutreachStatus.DRAFT)
            session.add(row)
        row.subject, row.body, row.validation_notes = subject, body, new_notes
        session.flush()
        session.commit()
        return {"draft_id": row.id, "subject": subject, "body": body, "voice_issues": issues}


def mark_reply(outreach_id: str, status: str, *, draft_id: str | None = None) -> dict[str, Any]:
    """sent: his answer went out (the draft becomes SENT); skipped: stop offering one."""
    from openrole.db.repository import update_outreach_status

    if status not in {"sent", "skipped"}:
        raise FollowupQueueError("status must be sent or skipped")
    with session_scope() as session:
        original = session.get(Outreach, outreach_id)
        if original is None:
            raise FollowupQueueError("Email not found")
        notes = dict(original.validation_notes or {})
        if status == "sent":
            if draft_id:
                update_outreach_status(session, draft_id, OutreachStatus.SENT)
            notes["reply_answered_id"] = draft_id or "outside_openrole"
            notes["reply_answered_at"] = datetime.now(timezone.utc).isoformat()
        else:
            notes["reply_skipped"] = True
            if draft_id:
                draft = session.get(Outreach, draft_id)
                if draft is not None and draft.status == OutreachStatus.DRAFT:
                    session.delete(draft)
        original.validation_notes = notes
        session.commit()
    return {"outreach_id": outreach_id, "status": status}


def draft_application_followup(job_id: str, item_id: str) -> dict[str, Any]:
    """(Re)write one application follow-up addressed to its recipient."""
    from openrole.agents.followup_cadence import regenerate_followup_draft

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise FollowupQueueError("Job not found")
        recipient = _recipient(session, job)
    prior = None
    if recipient.get("prior_body"):
        prior = f"Subject: {recipient.get('prior_subject') or ''}\n\n{recipient['prior_body']}"
    out = regenerate_followup_draft(
        job_id, item_id, recipient_name=recipient.get("contact_name"), prior_message=prior
    )
    return out.get("followup") or {}


def mark_application_followup(job_id: str, item_id: str, status: str) -> dict[str, Any]:
    from openrole.db.repository import save_job_followups

    if status not in {"sent", "skipped"}:
        raise FollowupQueueError("status must be sent or skipped")
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise FollowupQueueError("Job not found")
        followups = dict((job.raw_payload or {}).get("followups") or {})
        items = [dict(i) for i in followups.get("items") or []]
        target = next((i for i in items if i.get("id") == item_id), None)
        if target is None:
            raise FollowupQueueError("Follow-up not found")
        target["status"] = status
        target[f"{status}_at"] = datetime.now(timezone.utc).isoformat()
        followups["items"] = items
        save_job_followups(session, job_id=job_id, followups=followups)
        session.commit()
        return target


def draft_nudge(outreach_id: str) -> dict[str, Any]:
    """Write a short reply to an email the candidate already sent (saved as a draft)."""
    from openrole.agents.voice import HONESTY_RULES, STUDENT_VOICE, lint_message, scrub_subject, scrub_text
    from openrole.llm import get_chat_model
    from openrole.llm.parse import extract_llm_text, parse_json_object
    from openrole.tools.candidate_profile import load_candidate_profile

    with session_scope() as session:
        sent = session.get(Outreach, outreach_id)
        if sent is None or sent.status != OutreachStatus.SENT:
            raise FollowupQueueError("Only a sent email can get a nudge")
        contact = session.get(Contact, sent.contact_id)
        job = session.get(Job, sent.job_id) if sent.job_id else None
        prior_subject, prior_body = sent.subject or "", sent.body or ""
        recipient = contact.full_name if contact else ""
        company = job.company.name if job and job.company else ""
        title = job.title if job else ""
        contact_id, job_id = sent.contact_id, sent.job_id

    profile = load_candidate_profile(fetch_links=False)
    first_name = (profile.get("name") or "").split()[0] if profile.get("name") else ""
    resume = ((profile.get("resumes") or [{}])[0].get("text") or "")[:2500]
    system = SystemMessage(
        content=(
            "You write one short follow-up that replies to an email the candidate already sent and "
            "got no answer to. It is a DRAFT; never claim anything was sent.\n\n"
            + STUDENT_VOICE
            + "\n"
            + HONESTY_RULES
            + "\nNUDGE RULES:\n"
            "- 35 to 70 words. Address the recipient by first name.\n"
            "- Do not repeat or summarize the earlier email. Add one new, true, specific thing "
            "from the resume that is relevant to the role, then one easy question.\n"
            "- No apology for following up, no guilt, no 'just checking in', 'bumping this', "
            "'circling back', 'touching base', 'gentle reminder'.\n"
            f"- Sign off: 'Thanks,\\n{first_name or 'the candidate first name'}'.\n"
            'Return ONLY JSON: {"body": str}'
        )
    )
    human = HumanMessage(
        content=(
            f"Recipient: {recipient}\nCompany: {company}\nRole: {title}\n"
            f"Earlier email (subject: {prior_subject}):\n<<<\n{prior_body[:1500]}\n>>>\n"
            f"Resume excerpt:\n{resume}\n"
        )
    )
    body = ""
    issues: list[str] = []
    try:
        model = get_chat_model(writing=True, temperature=0.6, max_tokens=700)
        raw = model.invoke([system, human])
        body = scrub_text(str(parse_json_object(extract_llm_text(raw), error_label="Nudge").get("body") or "").strip())
        issues = lint_message(body=body, channel="email", max_words=90)
    except Exception:  # noqa: BLE001
        body = ""
    if not body:
        greet = f"Hi {recipient.split()[0]}," if recipient else "Hi,"
        body = (
            f"{greet}\n\nI wanted to make sure my note about the {title or 'role'} role reached you. "
            f"Would a short call in the next couple of weeks work?\n\nThanks,\n{first_name}\n"
        )
        issues = ["template fallback: edit before sending"]
    subject = scrub_subject(prior_subject if prior_subject.lower().startswith("re:") else f"Re: {prior_subject}")
    notes = {
        "ai_generated": True,
        "generator": "openrole-llm",
        "kind": "nudge",
        "nudge_of": outreach_id,
        "voice_issues": issues,
        "needs_review": bool(issues),
    }
    with session_scope() as session:
        # Own row per nudge: save_outreach_draft keeps one draft per
        # (contact, job, channel) and would overwrite any other draft.
        row = next(
            (
                o
                for o in session.scalars(
                    select(Outreach).where(
                        Outreach.contact_id == contact_id, Outreach.status == OutreachStatus.DRAFT
                    )
                )
                if (o.validation_notes or {}).get("nudge_of") == outreach_id
            ),
            None,
        )
        if row is None:
            row = Outreach(
                contact_id=contact_id,
                job_id=job_id,
                channel=OutreachChannel.EMAIL,
                status=OutreachStatus.DRAFT,
            )
            session.add(row)
        row.subject, row.body, row.validation_notes = subject, body, notes
        session.flush()
        session.commit()
        return {"draft_id": row.id, "subject": row.subject, "body": row.body, "voice_issues": issues}


def mark_nudge(outreach_id: str, status: str, *, draft_id: str | None = None) -> dict[str, Any]:
    """sent: the nudge draft becomes SENT; skipped: never suggest a nudge for that email."""
    from openrole.db.repository import update_outreach_status

    if status not in {"sent", "skipped"}:
        raise FollowupQueueError("status must be sent or skipped")
    with session_scope() as session:
        original = session.get(Outreach, outreach_id)
        if original is None:
            raise FollowupQueueError("Email not found")
        notes = dict(original.validation_notes or {})
        if status == "sent":
            if not draft_id:
                raise FollowupQueueError("Write the nudge first")
            update_outreach_status(session, draft_id, OutreachStatus.SENT)
            notes["nudge_sent_id"] = draft_id
        else:
            notes["nudge_skipped"] = True
            if draft_id:
                draft = session.get(Outreach, draft_id)
                if draft is not None and draft.status == OutreachStatus.DRAFT:
                    session.delete(draft)
        original.validation_notes = notes
        session.commit()
    return {"outreach_id": outreach_id, "status": status}
