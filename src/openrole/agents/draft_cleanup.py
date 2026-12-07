"""Fix flagged outreach drafts in place, one company at a time.

Drafting writes everyone at a company in parallel, so colleagues' notes often
share a sentence ("I'm finishing my MS in ...") and the voice check flags them;
others run a few words long. Flagged drafts need a manual "Rewrite" and stay
out of "Start here". On Dec 7, 2026, 95 of 145 new recruiter/alumni emails
were flagged this way.

This pass rewrites each flagged draft with its own problems as feedback and
every other message at that company as siblings to avoid. Within a company it
runs one person at a time, so each rewrite sees the ones before it. A rewrite
replaces the draft only if it has fewer problems, and never if he edited the
draft or its status changed meanwhile. Nothing is sent.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable

from sqlalchemy import select

from openrole.db.models import Contact, Job, JobStatus, Outreach, OutreachChannel, OutreachStatus
from openrole.db.session import session_scope

_ACTIVE = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT,
           JobStatus.INTERVIEWING)
_SKIP_KINDS = {"nudge", "followup", "reply"}

Writer = Callable[..., dict[str, Any]]


def _issues(notes: dict[str, Any] | None) -> list[str]:
    return [str(i) for i in (notes or {}).get("voice_issues") or []]


def flagged_pairs() -> list[tuple[str, list[tuple[str, str]]]]:
    """[(company_id, [(contact_id, job_id), ...])], best-fit companies first."""
    from openrole.agents.employment_verify import EXCLUDED_EMPLOYMENT
    from openrole.api.routes.outreach_queue import _job_rank

    with session_scope() as session:
        contacted = set(session.scalars(
            select(Outreach.contact_id).where(Outreach.status.in_(
                [OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE]))
        ))
        rows = session.execute(
            select(Outreach, Contact, Job)
            .join(Contact, Contact.id == Outreach.contact_id)
            .join(Job, Job.id == Outreach.job_id)
            .where(Outreach.status == OutreachStatus.DRAFT, Job.status.in_(_ACTIVE))
        ).all()
        by_company: dict[str, dict[tuple[str, str], float]] = defaultdict(dict)
        for outreach, contact, job in rows:
            notes = outreach.validation_notes or {}
            if not _issues(notes) or notes.get("edited_by_candidate") or notes.get("kind") in _SKIP_KINDS:
                continue
            if contact.id in contacted or (contact.metadata_json or {}).get("employment_status") in EXCLUDED_EMPLOYMENT:
                continue
            by_company[job.company_id][(contact.id, job.id)] = _job_rank(job)
    ordered = sorted(by_company.items(), key=lambda item: -max(item[1].values()))
    return [(cid, sorted(pairs, key=lambda p: -pairs[p])) for cid, pairs in ordered]


def _siblings(session, company_id: str, contact_id: str) -> list[str]:
    return list(session.scalars(
        select(Outreach.body).join(Job, Job.id == Outreach.job_id).where(
            Job.company_id == company_id,
            Outreach.channel == OutreachChannel.EMAIL,
            Outreach.contact_id != contact_id,
            Outreach.status.in_((OutreachStatus.DRAFT, OutreachStatus.SENT, OutreachStatus.REPLIED)),
        ).limit(60)
    ))


def fix_pair(contact_id: str, job_id: str, *, profile: dict[str, Any], writer: Writer | None = None) -> dict[str, int]:
    """Rewrite this person's flagged drafts for this role; keep only improvements."""
    from openrole.db.repository import get_contact_shared_jobs

    if writer is None:
        from openrole.agents.email_writer import _generate_drafts as writer

    with session_scope() as session:
        contact = session.get(Contact, contact_id)
        job = session.get(Job, job_id)
        if contact is None or job is None:
            return {"improved": 0, "unchanged": 0}
        drafts = [
            row for row in session.scalars(select(Outreach).where(
                Outreach.contact_id == contact_id, Outreach.job_id == job_id, Outreach.status == OutreachStatus.DRAFT))
            if _issues(row.validation_notes) and not (row.validation_notes or {}).get("edited_by_candidate")
            and (row.validation_notes or {}).get("kind") not in _SKIP_KINDS
        ]
        if not drafts:
            return {"improved": 0, "unchanged": 0}
        before = {row.id: (row.channel.value.lower(), row.body, _issues(row.validation_notes)) for row in drafts}
        problems = sorted({issue for _ch, _b, issues in before.values() for issue in issues})
        siblings = _siblings(session, job.company_id, contact_id)
        _ = (contact.company.name if contact.company else None, job.title, job.description, job.department)
        shared = get_contact_shared_jobs(session, contact, current_job_id=job.id)
        payload = writer(
            contact=contact, job=job, brief=contact.research_brief or {}, profile=profile,
            also_interested_roles=shared, sibling_bodies=siblings,
            revision_feedback="Fix exactly these problems from the last draft:\n"
            + "\n".join(f"- {p}" for p in problems)
            + "\nOther people at this company already have notes from you: use your own opening, "
            "describe the project in different words, and keep the email inside the word limit.",
        )

    improved = unchanged = 0
    with session_scope() as session:
        for outreach_id, (channel, old_body, old_issues) in before.items():
            new = payload.get(channel) or {}
            new_issues = list((payload.get("lint") or {}).get(channel) or [])
            row = session.get(Outreach, outreach_id)
            if (
                row is None or row.status != OutreachStatus.DRAFT or row.body != old_body
                or not new.get("body") or len(new_issues) >= len(old_issues)
            ):
                unchanged += 1
                continue
            notes = dict(row.validation_notes or {})
            low = bool(payload.get("low_confidence"))
            notes.update(voice_issues=new_issues, low_confidence_research=low,
                         needs_review=bool(new_issues or low), rewritten_by="draft_cleanup",
                         previous_issues=old_issues)
            if channel == "email" and new.get("subject"):
                row.subject = new["subject"]
            row.body = new["body"]
            row.validation_notes = notes
            improved += 1
        session.commit()
    return {"improved": improved, "unchanged": unchanged}


_REPEAT_PREFIX = "Repeats a sentence used for a colleague"


def relint_sibling_repeats() -> dict[str, int]:
    """Drop stale "repeats a colleague" flags; no model calls.

    Until Dec 7, 2026 the repeat check counted the role title as a shared
    phrase, so every note saying "I applied to the <long title> role" was
    flagged. This re-runs only that check, ignoring the role title and
    company, and removes the flag where no real overlap is left. Other flags
    stay until a rewrite fixes them.
    """
    from openrole.agents.email_writer import role_phrases
    from openrole.agents.voice import sibling_overlap

    cleared = kept = 0
    with session_scope() as session:
        rows = session.execute(
            select(Outreach, Job)
            .join(Job, Job.id == Outreach.job_id)
            .where(Outreach.status == OutreachStatus.DRAFT, Outreach.channel == OutreachChannel.EMAIL)
        ).all()
        for row, job in rows:
            notes = dict(row.validation_notes or {})
            issues = _issues(notes)
            repeat = [i for i in issues if i.startswith(_REPEAT_PREFIX)]
            if not repeat or notes.get("edited_by_candidate"):
                continue
            ignore = role_phrases(job, job.company.name if job.company else None)
            siblings = _siblings(session, job.company_id, row.contact_id)
            if any(sibling_overlap(row.body or "", other, ignore=ignore) for other in siblings if other):
                kept += 1
                continue
            rest = [i for i in issues if not i.startswith(_REPEAT_PREFIX)]
            notes.update(voice_issues=rest, needs_review=bool(rest or notes.get("low_confidence_research")),
                         relinted_repeat=repeat[0][:120])
            row.validation_notes = notes
            cleared += 1
        session.commit()
    return {"cleared": cleared, "kept": kept}


def clean_flagged_drafts(*, max_pairs: int | None = None, workers: int = 4, writer: Writer | None = None,
                         on_line: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run :func:`fix_pair` over flagged drafts: companies in parallel, people in order."""
    from openrole.tools.candidate_profile import load_candidate_profile
    from openrole.util.parallel import parallel_map

    plan = flagged_pairs()
    if max_pairs is not None:
        budget, trimmed = max_pairs, []
        for cid, pairs in plan:
            if budget <= 0:
                break
            trimmed.append((cid, pairs[:budget]))
            budget -= len(trimmed[-1][1])
        plan = trimmed
    profile = load_candidate_profile()

    def run_company(item: tuple[str, list[tuple[str, str]]]) -> dict[str, int]:
        _cid, pairs = item
        totals = {"improved": 0, "unchanged": 0, "failed": 0}
        for contact_id, job_id in pairs:
            try:
                out = fix_pair(contact_id, job_id, profile=profile, writer=writer)
                totals["improved"] += out["improved"]
                totals["unchanged"] += out["unchanged"]
            except Exception:  # noqa: BLE001 - one failed rewrite keeps its old draft
                totals["failed"] += 1
        if on_line:
            on_line(f"{_cid[:8]}: {totals}")
        return totals

    results = parallel_map(run_company, plan, max_workers=max(1, workers),
                           on_error=lambda _i, _e: {"improved": 0, "unchanged": 0, "failed": 1},
                           thread_name_prefix="draft-cleanup")
    summary = {"companies": len(plan), "pairs": sum(len(p) for _c, p in plan)}
    for key in ("improved", "unchanged", "failed"):
        summary[key] = sum(r.get(key, 0) for r in results)
    return summary
