"""Batch outreach: one personalized draft per contact, written in parallel.

Previous design: all contacts of one tier went into a single JSON call that had
to end every email with the same required sentence ("adapt only names"), and
every draft was stamped ``grade: good`` without any check. Colleagues at the
same company received near-identical notes.

Now each contact gets its own writer call (concurrently), every draft passes
the voice check in ``openrole.agents.voice``, and a draft that repeats a
sentence already used for a colleague at the same company is rewritten.
"""

from __future__ import annotations

from typing import Any, Callable

from sqlalchemy import select

from openrole.agents.email_writer import EmailWriterError, _generate_drafts, role_phrases, save_draft_payloads
from openrole.agents.voice import lint_message
from openrole.config import get_settings
from openrole.db.models import Contact, Job, Outreach, OutreachChannel
from openrole.db.repository import get_contact_shared_jobs
from openrole.db.session import session_scope
from openrole.llm.tracking import llm_usage_context, model_label_for_role
from openrole.tools.candidate_profile import load_candidate_profile
from openrole.util.parallel import parallel_map

ProgressCallback = Callable[[str], None]


def draft_contacts_batch(
    *,
    job_id: str,
    contact_ids: list[str],
    on_progress: ProgressCallback | None = None,
    preserve_existing: bool = False,
) -> dict[str, Any]:
    if not contact_ids:
        return {"status": "ok", "drafts": [], "draft_evaluations": []}

    from openrole.api.pipeline_cancel import check_cancelled

    def _log(msg: str) -> None:
        check_cancelled()
        if on_progress:
            on_progress(msg)

    saved_all: list[dict[str, Any]] = []
    evaluations: list[dict[str, Any]] = []
    errors: list[str] = []
    workers = max(1, int(get_settings().pipeline_parallel_workers))

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            raise EmailWriterError("Job not found")

        existing: dict[str, set[str]] = {}
        accepted_bodies: list[str] = []
        accepted_subjects: set[str] = set()
        if preserve_existing:
            rows = session.scalars(select(Outreach).where(Outreach.job_id == job_id))
            for row in rows:
                existing.setdefault(row.contact_id, set()).add(row.channel.value)
                if row.channel == OutreachChannel.EMAIL and row.body:
                    accepted_bodies.append(row.body)
                    if row.subject:
                        accepted_subjects.add(" ".join(row.subject.lower().split()))

        missing_ids = [
            cid for cid in contact_ids
            if not {"email", "linkedin"}.issubset(existing.get(cid, ()))
        ]
        if not missing_ids:
            _log("Kept the saved outreach drafts.")
            return {"status": "ok", "drafts": [], "draft_evaluations": []}

        profile = load_candidate_profile()
        contacts: list[Contact] = []
        for cid in missing_ids:
            contact = session.get(Contact, cid)
            if contact and contact.research_brief:
                contacts.append(contact)
            elif contact:
                errors.append(f"{contact.full_name}: no research brief")
        if not contacts:
            raise EmailWriterError("No researched contacts to draft for")

        # Resolve lazy relationships on this thread; workers only read loaded fields.
        shared_roles = {
            c.id: get_contact_shared_jobs(session, c, current_job_id=job_id) for c in contacts
        }
        for contact in contacts:
            _ = contact.company.name if contact.company else None
        _ = (job.title, job.description, job.department, job.locations, job.id)

        model_label = model_label_for_role(writing=True)
        _log(f"[{model_label}] writing {len(contacts)} personalized draft(s) in parallel…")

        def _write(contact: Contact) -> dict[str, Any]:
            return _generate_drafts(
                contact=contact,
                job=job,
                brief=contact.research_brief or {},
                profile=profile,
                also_interested_roles=shared_roles.get(contact.id) or [],
            )

        with llm_usage_context(job_id=job_id, detail="outreach draft", log_activity=False):
            payloads = parallel_map(
                _write,
                contacts,
                max_workers=workers,
                on_error=lambda contact, exc: {"error": str(exc)},
                thread_name_prefix="outreach-draft",
            )

            # Colleagues compare notes: no two emails at one company may share a
            # sentence. Greedy pass keeps the first of any near-duplicates, then
            # every collider is rewritten concurrently against the kept set.
            colliders: list[int] = []
            for idx, payload in enumerate(payloads):
                if payload.get("error") or "email" in existing.get(contacts[idx].id, ()):
                    continue
                email = payload.get("email") or {}
                body = str(email.get("body") or "")
                subject_key = " ".join(str(email.get("subject") or "").lower().split())
                repeats = lint_message(body=body, channel="email", sibling_bodies=accepted_bodies,
                                       ignore_phrases=role_phrases(job, job.company.name if job.company else None))
                if any("Repeats a sentence" in p for p in repeats) or (
                    subject_key and subject_key in accepted_subjects
                ):
                    colliders.append(idx)
                else:
                    accepted_bodies.append(body)
                    if subject_key:
                        accepted_subjects.add(subject_key)

            if colliders:
                _log(f"Rewriting {len(colliders)} draft(s) that repeated a colleague's wording…")
                kept = list(accepted_bodies)

                def _rewrite(idx: int) -> dict[str, Any]:
                    contact = contacts[idx]
                    return _generate_drafts(
                        contact=contact,
                        job=job,
                        brief=contact.research_brief or {},
                        profile=profile,
                        also_interested_roles=shared_roles.get(contact.id) or [],
                        sibling_bodies=kept,
                        revision_feedback=(
                            "Other people at this company already got notes from you. Use a "
                            "different subject line, a different opening, describe your project "
                            "in different words, and word the ask differently. Subjects already "
                            "used: " + "; ".join(sorted(accepted_subjects))
                        ),
                    )

                rewritten = parallel_map(
                    _rewrite,
                    colliders,
                    max_workers=workers,
                    on_error=lambda idx, exc: {"error": str(exc)},
                    thread_name_prefix="outreach-rewrite",
                )
                for idx, payload in zip(colliders, rewritten):
                    if payload.get("error"):
                        # Keep the original draft (flagged by its own lint) rather than nothing.
                        continue
                    payloads[idx] = payload

        for contact, payload in zip(contacts, payloads):
            if payload.get("error"):
                errors.append(f"{contact.full_name}: {payload['error']}")
                continue
            saved_channels = existing.get(contact.id, ())
            missing_channels = {**payload, **{channel: None for channel in saved_channels}}
            saved_all.extend(
                save_draft_payloads(
                    session, contact=contact, job=job, payloads=missing_channels,
                    preserve_existing=preserve_existing,
                )
            )
            lint = payload.get("lint") or {}
            issues = [
                issue
                for channel in ("email", "linkedin")
                if channel not in saved_channels
                for issue in (lint.get(channel) or [])
            ]
            evaluations.append(
                {
                    "contact_id": contact.id,
                    "grade": "needs_review" if issues or payload.get("low_confidence") else "good",
                    "issues": issues,
                    "low_confidence_research": bool(payload.get("low_confidence")),
                    "attempts": 1,
                }
            )

        session.commit()

    flagged = sum(1 for e in evaluations if e["grade"] != "good")
    _log(
        f"Drafts saved: {len(saved_all)} message(s) for {len(evaluations)} contact(s)"
        + (f", {flagged} flagged for review" if flagged else "")
    )
    return {
        "status": "ok",
        "drafts": saved_all,
        "draft_evaluations": evaluations,
        "errors": errors,
        "profile_warnings": profile.get("warnings") or [],
    }
