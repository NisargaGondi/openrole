"""Persist parsed jobs and companies."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.orm import joinedload

from openrole.db.models import (
    Application,
    Company,
    Contact,
    JOB_STATUS_LABELS,
    Job,
    JobStatus,
    Outreach,
    OutreachChannel,
    OutreachStatus,
    Resume,
)
from openrole.db.session import session_scope
from openrole.schemas.contact import is_cmuniverse_only_contact
from openrole.schemas.job import ParsedJob
from openrole.util.contact_jobs import contact_job_ids, contact_linked_to_job, link_contact_to_job_metadata
from openrole.util.contact_match import contacts_are_same_person, linkedin_slug
from openrole.util.json_safe import json_safe_dict


def _vault_sync_after_save(*, job_id: str | None = None, company_id: str | None = None, contact_id: str | None = None) -> None:
    try:
        from openrole.vault.sync import after_repository_save

        after_repository_save(job_id=job_id, company_id=company_id, contact_id=contact_id)
    except Exception:
        pass


def upsert_company(
    session,
    *,
    name: str,
    domain: str | None = None,
) -> Company:
    company: Company | None = None
    if domain:
        company = session.scalar(select(Company).where(Company.domain == domain).limit(1))
    if company is None:
        company = session.scalar(
            select(Company).where(Company.name == name).limit(1)
        )
    if company is None:
        company = Company(name=name, domain=domain)
        session.add(company)
        session.flush()
    else:
        if domain and not company.domain:
            company.domain = domain
    return company


def save_parsed_job(parsed: ParsedJob) -> tuple[Job, Company]:
    with session_scope() as session:
        company = upsert_company(
            session,
            name=parsed.company_name,
            domain=parsed.company_domain,
        )
        existing: Job | None = find_existing_job(session, parsed)
        if existing:
            _apply_parsed_to_job(existing, parsed, company.id)
            job = existing
        else:
            job = Job(
                company_id=company.id,
                status=JobStatus.DISCOVERED,
                **_sanitize_job_db_dict(parsed.to_db_dict()),
            )
            session.add(job)
            session.flush()
            _index_job(job, company.name)
        # Sessions run with autoflush=False, so refresh() without a flush threw
        # away every update made to an existing job (and its company) above.
        session.flush()
        session.refresh(job)
        session.refresh(company)
        return job, company


def save_discovered_contacts(
    session,
    *,
    company_id: str,
    contacts: list,
    source_job_id: str,
) -> list[Contact]:
    """Upsert ranked contacts for a company (from people discovery)."""
    from openrole.schemas.contact import DiscoveredContact

    discovery_run_id = str(uuid.uuid4())
    saved: list[Contact] = []
    for item in contacts:
        if not isinstance(item, DiscoveredContact):
            raise TypeError("contacts must be DiscoveredContact instances")
        payload = item.to_db_dict(company_id=company_id, source_job_id=source_job_id)
        meta = payload.get("metadata_json") or {}
        meta["discovery_run_id"] = discovery_run_id
        meta["latest_discovery_run_id"] = discovery_run_id
        meta["discovered_at"] = datetime.now(timezone.utc).isoformat()
        meta["stale_for_job"] = False
        payload["metadata_json"] = meta
        apollo_id = (payload.get("metadata_json") or {}).get("apollo_person_id")
        careershift_id = (payload.get("metadata_json") or {}).get("careershift_contact_id")
        existing = _find_existing_contact(
            session,
            company_id=company_id,
            apollo_id=apollo_id,
            careershift_id=careershift_id,
            linkedin_url=payload.get("linkedin_url"),
            email=payload.get("email"),
            full_name=payload.get("full_name"),
        )
        if existing is None:
            meta = link_contact_to_job_metadata(meta, source_job_id, discovery_run_id=discovery_run_id)
            payload["metadata_json"] = meta
            existing = Contact(**payload)
            session.add(existing)
        else:
            for key, value in payload.items():
                if key == "metadata_json" and value:
                    from openrole.schemas.contact import compute_discovery_source

                    merged = {**(existing.metadata_json or {}), **value}
                    merged = link_contact_to_job_metadata(
                        merged, source_job_id, discovery_run_id=discovery_run_id
                    )
                    merged["discovery_source"] = compute_discovery_source(merged)
                    merged["stale_for_job"] = False
                    existing.metadata_json = merged
                elif value is not None:
                    setattr(existing, key, value)
        session.flush()
        session.refresh(existing)
        saved.append(existing)

    mark_stale_contacts_for_job(
        session, company_id=company_id, source_job_id=source_job_id, current_run_id=discovery_run_id
    )
    for c in saved:
        _vault_sync_after_save(job_id=source_job_id, company_id=company_id, contact_id=c.id)
    return saved


def mark_stale_contacts_for_job(session, *, company_id: str, source_job_id: str, current_run_id: str) -> None:
    """Mark older contacts from the same job as stale."""
    rows = session.scalars(
        select(Contact).where(Contact.company_id == company_id)
    ).all()
    for contact in rows:
        meta = dict(contact.metadata_json or {})
        if not contact_linked_to_job(meta, source_job_id):
            continue
        runs = dict(meta.get("job_discovery_runs") or {})
        run_for_job = runs.get(source_job_id) or meta.get("discovery_run_id")
        if run_for_job == current_run_id:
            meta["stale_for_job"] = False
        elif meta.get("source_job_id") == source_job_id:
            meta["stale_for_job"] = True
        else:
            # Linked from another role at this company — keep visible for this job.
            meta["stale_for_job"] = False
        contact.metadata_json = meta


def _job_ids_for_same_person_at_company(session, contact: Contact) -> set[str]:
    """Job IDs from metadata plus duplicate rows for the same person at this company."""
    ids = set(contact_job_ids(contact.metadata_json or {}))
    if not contact.company_id:
        return ids
    peers = session.scalars(
        select(Contact).where(Contact.company_id == contact.company_id)
    ).all()
    for peer in peers:
        if peer.id == contact.id:
            continue
        if not contacts_are_same_person(contact, peer):
            continue
        ids.update(contact_job_ids(peer.metadata_json or {}))
    return ids


def _peer_contacts_for_same_person(session, contact: Contact) -> list[Contact]:
    if not contact.company_id:
        return [contact]
    peers = session.scalars(
        select(Contact).where(Contact.company_id == contact.company_id)
    ).all()
    cluster = [contact]
    for peer in peers:
        if peer.id == contact.id:
            continue
        if contacts_are_same_person(contact, peer):
            cluster.append(peer)
    return cluster


def get_contact_shared_jobs(
    session,
    contact: Contact,
    *,
    current_job_id: str,
    job_titles: dict[str, str] | None = None,
) -> list[dict[str, str | bool]]:
    """Other company job roles this contact is also linked to."""
    peers = _peer_contacts_for_same_person(session, contact)
    out: list[dict[str, str | bool]] = []
    for jid in sorted(_job_ids_for_same_person_at_company(session, contact)):
        if jid == current_job_id:
            continue
        title = (job_titles or {}).get(jid)
        if not title:
            job = session.get(Job, jid)
            title = (job.title if job else None) or jid[:8]
        peer_ids = [p.id for p in peers]
        sent = bool(
            session.scalar(
                select(Outreach.id)
                .where(
                    Outreach.contact_id.in_(peer_ids),
                    Outreach.job_id == jid,
                    Outreach.status == OutreachStatus.SENT,
                )
                .limit(1)
            )
        )
        out.append({"id": jid, "title": title, "outreach_sent": sent})
    return out


def backfill_contact_job_links(session, *, company_id: str | None = None) -> dict[str, int]:
    """Sync source_job_ids across duplicate contact rows at the same company."""
    query = select(Contact)
    if company_id:
        query = query.where(Contact.company_id == company_id)
    rows = list(session.scalars(query))
    rows = [c for c in rows if not is_cmuniverse_only_contact(c.metadata_json or {})]

    by_company: dict[str, list[Contact]] = {}
    for contact in rows:
        if not contact.company_id:
            continue
        by_company.setdefault(contact.company_id, []).append(contact)

    updated = 0
    clusters_linked = 0
    for company_contacts in by_company.values():
        clusters: list[list[Contact]] = []
        for contact in company_contacts:
            placed = False
            for cluster in clusters:
                if contacts_are_same_person(cluster[0], contact):
                    cluster.append(contact)
                    placed = True
                    break
            if not placed:
                clusters.append([contact])

        for cluster in clusters:
            if len(cluster) < 2:
                continue
            clusters_linked += 1
            all_job_ids = set()
            for member in cluster:
                all_job_ids.update(contact_job_ids(member.metadata_json or {}))
            for member in cluster:
                meta = dict(member.metadata_json or {})
                before = set(contact_job_ids(meta))
                if before >= all_job_ids:
                    continue
                meta["source_job_ids"] = sorted(all_job_ids)
                if not meta.get("source_job_id"):
                    meta["source_job_id"] = sorted(all_job_ids)[0]
                member.metadata_json = meta
                updated += 1

    return {"contacts_updated": updated, "duplicate_clusters": clusters_linked}


def _outreach_contact_ids_for_job(session, job_id: str | None) -> set[str]:
    if not job_id:
        return set()
    return {
        str(cid)
        for cid in session.scalars(
            select(Outreach.contact_id).where(
                Outreach.job_id == job_id,
                Outreach.contact_id.isnot(None),
            )
        )
        if cid
    }


def _contact_display_sort_key(
    contact: Contact,
    *,
    source_job_id: str | None,
    outreach_contact_ids: set[str] | None = None,
) -> tuple:
    meta = contact.metadata_json or {}
    has_outreach = 0 if contact.id in (outreach_contact_ids or set()) else 1
    primary_for_job = 0 if source_job_id and meta.get("source_job_id") == source_job_id else 1
    has_research = 0 if contact.research_brief else 1
    has_email = 0 if contact.email else 1
    rank = contact.priority_rank if contact.priority_rank is not None else 999
    return (has_outreach, primary_for_job, has_research, has_email, rank, contact.full_name or "")


def sibling_contact_ids(session, contact: Contact) -> list[str]:
    """All DB row IDs for the same person at this company (legacy duplicates)."""
    return [p.id for p in _peer_contacts_for_same_person(session, contact)]


def dedupe_contacts_for_display(
    contacts: list[Contact],
    *,
    source_job_id: str | None = None,
    outreach_contact_ids: set[str] | None = None,
) -> list[Contact]:
    """One list row per person — legacy duplicate DB rows collapse here."""
    if not contacts:
        return contacts

    def sort_key(c: Contact) -> tuple:
        return _contact_display_sort_key(
            c,
            source_job_id=source_job_id,
            outreach_contact_ids=outreach_contact_ids,
        )

    sorted_contacts = sorted(contacts, key=sort_key)
    clusters: list[list[Contact]] = []
    for contact in sorted_contacts:
        for cluster in clusters:
            if contacts_are_same_person(cluster[0], contact):
                cluster.append(contact)
                break
        else:
            clusters.append([contact])
    return sorted(
        [min(cluster, key=sort_key) for cluster in clusters],
        key=sort_key,
    )


def list_contacts_for_job(
    session,
    *,
    company_id: str,
    source_job_id: str | None = None,
    include_stale: bool = False,
    include_all_company: bool = False,
) -> list[Contact]:
    rows = list(
        session.scalars(
            select(Contact)
            .where(Contact.company_id == company_id)
            .order_by(Contact.priority_rank.asc(), Contact.full_name.asc())
        )
    )
    rows = [c for c in rows if not is_cmuniverse_only_contact(c.metadata_json or {})]
    outreach_ids = _outreach_contact_ids_for_job(session, source_job_id)
    if include_all_company or not source_job_id:
        return dedupe_contacts_for_display(rows, outreach_contact_ids=outreach_ids)
    filtered: list[Contact] = []
    for contact in rows:
        meta = contact.metadata_json or {}
        if not contact_linked_to_job(meta, source_job_id):
            continue
        if not include_stale and meta.get("stale_for_job"):
            runs = meta.get("job_discovery_runs") or {}
            if source_job_id in runs or meta.get("source_job_id") == source_job_id:
                continue
        filtered.append(contact)
    return dedupe_contacts_for_display(
        filtered,
        source_job_id=source_job_id,
        outreach_contact_ids=outreach_ids,
    )


def list_companies_for_network(session, *, limit: int = 500) -> list[Company]:
    """Companies with visible jobs, contacts, and/or outreach drafts."""
    from openrole.agents.scout_rotation import is_junk_scout_company

    company_ids: set[str] = set()

    for job in session.scalars(select(Job).where(Job.company_id.isnot(None))):
        if job.company_id and job_is_ui_visible(job):
            company_ids.add(job.company_id)

    for row in session.execute(
        select(Contact.company_id).where(Contact.company_id.isnot(None)).distinct()
    ):
        if row[0]:
            company_ids.add(row[0])

    for row in session.execute(
        select(Contact.company_id)
        .join(Outreach, Outreach.contact_id == Contact.id)
        .where(Contact.company_id.isnot(None))
        .distinct()
    ):
        if row[0]:
            company_ids.add(row[0])

    for row in session.execute(
        select(Job.company_id)
        .join(Outreach, Outreach.job_id == Job.id)
        .where(Job.company_id.isnot(None))
        .distinct()
    ):
        if row[0]:
            company_ids.add(row[0])

    if not company_ids:
        return []

    cap = max(1, min(limit, 2000))
    companies = list(
        session.scalars(
            select(Company)
            .where(Company.id.in_(company_ids))
            .order_by(Company.name.asc())
            .limit(cap * 2)
        )
    )
    out = [c for c in companies if not is_junk_scout_company(c)]
    return out[:cap]


def list_contacts_for_company_network(session, company_id: str) -> list[Contact]:
    """All contacts at a company for the Network tab (includes stale / other jobs)."""
    return list_contacts_for_job(session, company_id=company_id, include_all_company=True)


def list_outreach_drafts_for_company(session, company_id: str) -> list[Outreach]:
    """All outreach drafts tied to a company via contact or job."""
    contact_ids = select(Contact.id).where(Contact.company_id == company_id)
    job_ids = select(Job.id).where(Job.company_id == company_id)
    return list(
        session.scalars(
            select(Outreach)
            .where(
                or_(
                    Outreach.contact_id.in_(contact_ids),
                    Outreach.job_id.in_(job_ids),
                )
            )
            .order_by(Outreach.created_at.desc())
        )
    )


def list_visible_jobs_for_company(session, company_id: str, *, limit: int = 100) -> list[Job]:
    rows = list(
        session.scalars(
            select(Job)
            .where(Job.company_id == company_id)
            .order_by(Job.updated_at.desc(), Job.created_at.desc())
            .limit(max(limit, 1) * 3)
        )
    )
    visible = [job for job in rows if job_is_ui_visible(job)]
    return visible[:limit]


def delete_junk_scout_companies(session) -> dict[str, int]:
    """Remove test placeholder companies (Acme, etc.) with no real visible jobs."""
    from sqlalchemy import delete

    from openrole.agents.scout_rotation import is_junk_scout_company

    deleted_companies = 0
    deleted_contacts = 0
    deleted_outreach = 0
    deleted_jobs = 0

    for company in list(session.scalars(select(Company))):
        if not is_junk_scout_company(company):
            continue
        jobs = list(session.scalars(select(Job).where(Job.company_id == company.id)))
        if any(job_is_ui_visible(j) for j in jobs):
            continue

        contact_ids = list(
            session.scalars(select(Contact.id).where(Contact.company_id == company.id))
        )
        if contact_ids:
            deleted_outreach += (
                session.execute(delete(Outreach).where(Outreach.contact_id.in_(contact_ids))).rowcount
                or 0
            )
            deleted_contacts += (
                session.execute(delete(Contact).where(Contact.id.in_(contact_ids))).rowcount or 0
            )

        job_ids = [j.id for j in jobs]
        if job_ids:
            deleted_outreach += (
                session.execute(delete(Outreach).where(Outreach.job_id.in_(job_ids))).rowcount or 0
            )
            deleted_jobs += session.execute(delete(Job).where(Job.id.in_(job_ids))).rowcount or 0

        session.delete(company)
        deleted_companies += 1

    session.flush()
    return {
        "companies": deleted_companies,
        "contacts": deleted_contacts,
        "outreach": deleted_outreach,
        "jobs": deleted_jobs,
    }


def update_company_domain(session, company_id: str, domain: str) -> Company:
    from openrole.tools import apollo_client

    company = session.get(Company, company_id)
    if company is None:
        raise ValueError("Company not found")
    company.domain = apollo_client.normalize_domain(domain)
    session.flush()
    return company


def save_research_brief(session, contact_id: str, brief: dict) -> Contact:
    contact = session.get(Contact, contact_id)
    if contact is None:
        raise ValueError("Contact not found")
    contact.research_brief = brief
    session.flush()
    _vault_sync_after_save(company_id=contact.company_id, contact_id=contact.id, job_id=(contact.metadata_json or {}).get("source_job_id"))
    return contact


def save_outreach_draft(
    session,
    *,
    contact_id: str,
    job_id: str | None,
    channel: str,
    subject: str | None,
    body: str,
    quality: dict | None = None,
    preserve_existing: bool = False,
) -> Outreach:
    """Save or replace the DRAFT for (contact, job, channel).

    ``quality`` carries the voice check (``{"issues": [...], "needs_review": bool}``)
    and any machine markers; it lives in ``validation_notes`` so nothing
    machine-made ever ends up inside the message body.
    """
    channel_enum = OutreachChannel.LINKEDIN if channel == "linkedin" else OutreachChannel.EMAIL
    notes = {"ai_generated": True, "generator": "openrole-llm", **(quality or {})}
    if preserve_existing and job_id:
        job_for_payload_update(session, job_id)
    query = (
        select(Outreach)
        .where(Outreach.contact_id == contact_id)
        .where(Outreach.job_id == job_id)
        .where(Outreach.channel == channel_enum)
        .limit(1)
    )
    if not preserve_existing:
        query = query.where(Outreach.status == OutreachStatus.DRAFT)
    existing = session.scalar(query)
    if existing and preserve_existing:
        return existing
    if existing:
        existing.subject = subject
        existing.body = body
        existing.validation_notes = notes
        outreach = existing
    else:
        outreach = Outreach(
            contact_id=contact_id,
            job_id=job_id,
            channel=channel_enum,
            subject=subject,
            body=body,
            status=OutreachStatus.DRAFT,
            validation_notes=notes,
        )
        session.add(outreach)
    session.flush()
    _vault_sync_after_save(job_id=job_id, contact_id=contact_id)
    return outreach


def list_outreach_drafts(session, *, job_id: str | None = None, limit: int = 50) -> list[Outreach]:
    q = select(Outreach).order_by(Outreach.created_at.desc()).limit(limit)
    if job_id:
        q = q.where(Outreach.job_id == job_id)
    return list(session.scalars(q))


def batch_pipeline_counts_for_jobs(
    session,
    jobs: list[Job],
) -> dict[str, dict[str, int]]:
    """One-shot contact + draft + researched counts for list enrichment (avoids N+1).

    Returns ``{job_id: {contact_count, draft_count, researched_count, sent_email_count}}``.
    """
    from sqlalchemy import func

    empty = {"contact_count": 0, "draft_count": 0, "researched_count": 0, "sent_email_count": 0}
    if not jobs:
        return {}

    out: dict[str, dict[str, int]] = {j.id: dict(empty) for j in jobs}
    job_ids = [j.id for j in jobs]

    # Draft counts by job_id (pending outreach drafts only)
    for job_id, cnt in session.execute(
        select(Outreach.job_id, func.count())
        .where(Outreach.job_id.in_(job_ids))
        .where(Outreach.status == OutreachStatus.DRAFT)
        .group_by(Outreach.job_id)
    ):
        if job_id in out:
            out[job_id]["draft_count"] = int(cnt)

    # Keep the email metric separate from role completion across both channels.
    for job_id, channel, status, cnt in session.execute(
        select(Outreach.job_id, Outreach.channel, Outreach.status, func.count())
        .where(Outreach.job_id.in_(job_ids))
        .where(Outreach.status.in_((OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE)))
        .group_by(Outreach.job_id, Outreach.channel, Outreach.status)
    ):
        out[job_id]["outreach_sent"] = 1
        if channel == OutreachChannel.EMAIL and status != OutreachStatus.NO_RESPONSE:
            out[job_id]["sent_email_count"] += int(cnt)

    company_ids = {j.company_id for j in jobs if j.company_id}
    if not company_ids:
        return out

    contacts_by_company: dict[str, list[tuple[dict, object]]] = {cid: [] for cid in company_ids}
    for company_id, meta, research_brief in session.execute(
        select(Contact.company_id, Contact.metadata_json, Contact.research_brief).where(
            Contact.company_id.in_(list(company_ids))
        )
    ):
        if company_id in contacts_by_company:
            contacts_by_company[company_id].append((meta or {}, research_brief))

    for job in jobs:
        if not job.company_id:
            continue
        matched_research = 0
        matched = 0
        for meta, research_brief in contacts_by_company.get(job.company_id) or []:
            if is_cmuniverse_only_contact(meta):
                continue
            if meta.get("source_job_id") != job.id:
                continue
            if meta.get("stale_for_job"):
                continue
            matched += 1
            if research_brief:
                matched_research += 1
        out[job.id]["contact_count"] = matched
        out[job.id]["researched_count"] = matched_research

    return out


def sync_resumes_from_env(session) -> list[Resume]:
    """Upsert Resume rows from CANDIDATE_RESUME_PATHS in .env; drop stale DB rows."""
    from openrole.tools.candidate_profile import load_candidate_profile

    profile = load_candidate_profile(fetch_links=False)
    env_items = profile.get("resumes") or []
    env_paths = {item.get("path") for item in env_items if item.get("path")}
    env_labels = {item.get("label") for item in env_items if item.get("label")}

    for row in list(session.scalars(select(Resume))):
        path = row.file_path
        if path and path not in env_paths:
            session.delete(row)
        elif not path and row.label not in env_labels:
            session.delete(row)
    session.flush()

    synced: list[Resume] = []
    for idx, item in enumerate(env_items):
        path = item.get("path")
        label = item.get("label") or f"resume_{idx + 1}"
        text = item.get("text") or ""
        existing: Resume | None = None
        if path:
            existing = session.scalar(select(Resume).where(Resume.file_path == path).limit(1))
        if existing is None:
            existing = session.scalar(select(Resume).where(Resume.label == label).limit(1))
        if existing is None:
            existing = Resume(
                label=label,
                file_path=path,
                content_text=text,
                is_default=False,
            )
            session.add(existing)
        else:
            existing.label = label
            existing.file_path = path
            existing.content_text = text
        session.flush()
        synced.append(existing)

    for row in session.scalars(select(Resume)):
        row.is_default = False
    if synced:
        synced[0].is_default = True
        session.flush()

    return synced


def list_resumes(session) -> list[Resume]:
    return sync_resumes_from_env(session)


def job_for_payload_update(session, job_id: str) -> Job | None:
    """Lock and reload a job before modifying its shared JSON payload."""
    session.flush()
    if session.get_bind().dialect.name == "sqlite":
        # SQLite has no row-level FOR UPDATE. Acquire its write lock before
        # reading the JSON, and avoid changing the job's timestamp on lock.
        session.execute(
            update(Job)
            .where(Job.id == job_id)
            .values(raw_payload=Job.raw_payload, updated_at=Job.updated_at)
            .execution_options(synchronize_session=False)
        )
        return session.get(Job, job_id, populate_existing=True)
    return session.get(Job, job_id, populate_existing=True, with_for_update=True)


def save_job_resume_analysis(session, *, job_id: str, report: dict) -> Job:
    job = job_for_payload_update(session, job_id)
    if job is None:
        raise ValueError("Job not found")
    payload = dict(job.raw_payload or {})
    analyses = dict(payload.get("resume_analyses") or {})
    label = report.get("resume_label") or "default"
    analyses[label] = report
    payload["resume_analyses"] = analyses
    payload["resume_report"] = max(
        analyses.values(),
        key=lambda r: int(r.get("match_score") or 0),
    )
    job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)
    return job


def save_job_liveness(session, *, job_id: str, liveness: dict) -> Job:
    """Persist career-ops bridge liveness under job.raw_payload['liveness']."""
    job = job_for_payload_update(session, job_id)
    if job is None:
        raise ValueError("Job not found")
    payload = dict(job.raw_payload or {})
    payload["liveness"] = liveness
    job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)
    return job


def save_job_evaluation(session, *, job_id: str, evaluation: dict) -> Job:
    """Persist A–G / Machine Summary under job.raw_payload['evaluation']."""
    job = job_for_payload_update(session, job_id)
    if job is None:
        raise ValueError("Job not found")
    payload = dict(job.raw_payload or {})
    payload["evaluation"] = evaluation
    job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)
    return job


def save_job_documents(session, *, job_id: str, documents: dict) -> Job:
    """Persist tailored PDF / cover letter meta under job.raw_payload['documents']."""
    job = job_for_payload_update(session, job_id)
    if job is None:
        raise ValueError("Job not found")
    payload = dict(job.raw_payload or {})
    payload["documents"] = documents
    job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)
    return job


def save_job_interview_prep(session, *, job_id: str, interview_prep: dict) -> Job:
    """Persist interview prep pack under job.raw_payload['interview_prep']."""
    job = job_for_payload_update(session, job_id)
    if job is None:
        raise ValueError("Job not found")
    payload = dict(job.raw_payload or {})
    payload["interview_prep"] = interview_prep
    job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)
    return job


def save_job_followups(session, *, job_id: str, followups: dict) -> Job:
    """Persist follow-up cadence drafts under job.raw_payload['followups']."""
    job = job_for_payload_update(session, job_id)
    if job is None:
        raise ValueError("Job not found")
    payload = dict(job.raw_payload or {})
    payload["followups"] = followups
    job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)
    return job


def best_resume_report(raw_payload: dict | None) -> dict:
    """Primary resume report for API display — highest match_score across variants."""
    payload = raw_payload or {}
    analyses = payload.get("resume_analyses") or {}
    primary = payload.get("resume_report") or {}
    if not analyses:
        return primary if isinstance(primary, dict) else {}
    best = max(analyses.values(), key=lambda r: int(r.get("match_score") or 0))
    if not primary:
        return best
    if int(best.get("match_score") or 0) >= int(primary.get("match_score") or 0):
        return best
    return primary


def save_application_draft(
    session,
    *,
    job_id: str,
    resume_id: str | None,
    answers_json: dict,
    preserve_existing: bool = False,
) -> Application:
    job = job_for_payload_update(session, job_id)
    existing = session.scalar(
        select(Application).where(Application.job_id == job_id).order_by(Application.created_at.desc())
    )
    if existing is not None and preserve_existing and (existing.answers_json or existing.submitted_at):
        return existing
    if existing is None:
        existing = Application(job_id=job_id, resume_id=resume_id, answers_json=answers_json)
        session.add(existing)
    else:
        existing.resume_id = resume_id
        existing.answers_json = answers_json
    session.flush()
    # Mirror onto job.raw_payload so pipeline_state apply_assist can mark done.
    if job is not None:
        payload = dict(job.raw_payload or {})
        payload["application_draft"] = {
            **(answers_json if isinstance(answers_json, dict) else {}),
            "application_id": getattr(existing, "id", None),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        job.raw_payload = payload
    session.flush()
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id if job else None)
    return existing


def get_application_for_job(session, job_id: str) -> Application | None:
    return session.scalar(
        select(Application).where(Application.job_id == job_id).order_by(Application.created_at.desc())
    )


def save_pipeline_run(session, *, job_id: str, run_meta: dict) -> None:
    """Append pipeline run metadata to job.raw_payload (newest first)."""
    job = job_for_payload_update(session, job_id)
    if job is None:
        return
    payload = dict(job.raw_payload or {})
    runs = list(payload.get("pipeline_runs") or [])
    runs.insert(0, run_meta)
    payload["pipeline_runs"] = runs[:25]
    job.raw_payload = payload
    _vault_sync_after_save(job_id=job_id, company_id=job.company_id)


def get_pipeline_runs(session, job_id: str) -> list[dict]:
    job = session.get(Job, job_id)
    if job is None or not job.raw_payload:
        return []
    return list(job.raw_payload.get("pipeline_runs") or [])


def record_pipeline_attempt(
    job_id: str, attempt: dict, *, new: bool = False, replaces: str | None = None,
) -> bool:
    """Record the active run independently of the graph's finalization."""
    with session_scope() as session:
        job = job_for_payload_update(session, job_id)
        if job is None:
            return False
        payload = dict(job.raw_payload or {})
        previous = payload.get("pipeline_attempt") or {}
        if replaces is not None and (
            previous.get("id") != replaces or previous.get("status") not in {"failed", "running"}
        ):
            return False
        if not new and previous.get("id") != attempt["id"]:
            return False
        payload["pipeline_attempt"] = dict(attempt) if new else {**previous, **attempt}
        job.raw_payload = payload
        return True


def _find_existing_contact(
    session,
    *,
    company_id: str,
    apollo_id: str | None,
    careershift_id: str | None,
    linkedin_url: str | None,
    email: str | None,
    full_name: str | None = None,
) -> Contact | None:
    candidates = session.scalars(select(Contact).where(Contact.company_id == company_id)).all()
    probe: dict[str, Any] = {
        "full_name": full_name or "",
        "linkedin_url": linkedin_url,
        "email": email,
        "metadata_json": {
            "apollo_person_id": apollo_id,
            "careershift_contact_id": careershift_id,
        },
    }
    for contact in candidates:
        meta = contact.metadata_json or {}
        if apollo_id and meta.get("apollo_person_id") == apollo_id:
            return contact
        if careershift_id and meta.get("careershift_contact_id") == careershift_id:
            return contact
        if linkedin_url and contact.linkedin_url:
            if linkedin_slug(contact.linkedin_url) == linkedin_slug(linkedin_url):
                return contact
        if email and contact.email and str(contact.email).lower() == str(email).lower():
            return contact
    if full_name and full_name.strip():
        for contact in candidates:
            if contacts_are_same_person(contact, probe):
                return contact
    return None


_JOB_INDEX: dict[str, Any] = {"built_at": 0.0, "db": None, "keys": {}}
_JOB_INDEX_TTL_S = 300.0


def _job_keys(*, source_url: str | None, apply_url: str | None, title: str | None, company: str | None) -> list[str]:
    from openrole.agents.scout_intelligence import posting_keys, title_company_dedupe_key

    keys = sorted(posting_keys(source_url, apply_url), key=lambda key: (key.startswith("canon:"), key))
    tc = title_company_dedupe_key(title or "", company or "")
    if tc != "::":
        keys.append(f"tc:{tc}")
    return keys


def _build_job_index(session) -> dict[str, str]:
    index: dict[str, str] = {}
    rows = session.execute(
        select(Job.id, Job.source_url, Job.apply_url, Job.title, Company.name)
        .join(Company, Company.id == Job.company_id, isouter=True)
        .order_by(Job.created_at)
    ).all()
    for job_id, source_url, apply_url, title, company in rows:
        for key in _job_keys(source_url=source_url, apply_url=apply_url, title=title, company=company):
            index.setdefault(key, job_id)
    return index


def _job_index(session) -> dict[str, str]:
    import time as _time

    db_url = str(session.get_bind().url)
    now = _time.monotonic()
    if _JOB_INDEX["db"] != db_url or now - _JOB_INDEX["built_at"] > _JOB_INDEX_TTL_S:
        _JOB_INDEX["keys"] = _build_job_index(session)
        _JOB_INDEX["db"] = db_url
        _JOB_INDEX["built_at"] = now
    return _JOB_INDEX["keys"]


def _index_job(job: Job, company_name: str | None) -> None:
    keys = _JOB_INDEX.get("keys")
    if keys is None or _JOB_INDEX.get("db") is None:
        return
    for key in _job_keys(source_url=job.source_url, apply_url=job.apply_url, title=job.title, company=company_name):
        keys.setdefault(key, job.id)


def find_existing_job(session, parsed: ParsedJob) -> Job | None:
    """Find an existing row for the same posting (URL, ATS key, or title+company).

    Uses an in-memory key index (one joined query, refreshed every 5 minutes and
    updated on save). The old version loaded up to 5,000 jobs plus each one's
    company on every save (about 8 minutes for 565 saves) and silently stopped
    deduplicating past 5,000 rows. Title+company is a fallback when a
    posting has no URL.
    """
    index = _job_index(session)
    keys = _job_keys(
        source_url=parsed.source_url,
        apply_url=parsed.apply_url,
        title=parsed.title,
        company=parsed.company_name,
    )
    for key in keys:
        if key.startswith("tc:"):
            continue
        job_id = index.get(key)
        if job_id:
            job = session.get(Job, job_id)
            if job is not None:
                return job
    for key in keys:
        if not key.startswith("tc:"):
            continue
        job_id = index.get(key)
        job = session.get(Job, job_id) if job_id else None
        if job is None:
            continue
        new_url = parsed.source_url or parsed.apply_url
        old_url = job.source_url or job.apply_url
        if new_url and old_url:
            if _cross_source_same_posting(job, parsed, old_url=old_url, new_url=new_url):
                return job
            continue  # Same title is not enough to merge two identified postings.
        return job
    return None


def _jd_word_set(text: str | None) -> set[str]:
    import re as _re

    return set(_re.findall(r"[a-z0-9]{3,}", (text or "")[:3000].lower()))


_MIRROR_HOSTS = ("linkedin.com", "indeed.com", "glassdoor.com", "joinhandshake.com", "wellfound.com")


def _is_job_mirror(url: str | None) -> bool:
    """A job board that re-lists other companies' postings (not their own ATS)."""
    from urllib.parse import urlparse as _urlparse

    from openrole.agents.scout_intelligence import is_job_aggregator_url

    host = _urlparse((url or "").strip()).netloc.lower()
    return is_job_aggregator_url(url) or any(host == h or host.endswith("." + h) for h in _MIRROR_HOSTS)


def _cross_source_same_posting(job: Job, parsed: ParsedJob, *, old_url: str, new_url: str) -> bool:
    """A job-board mirror (LinkedIn/Indeed) and the company's own ATS posting.

    Applied Intuition's new-grad role was saved from LinkedIn in October and
    again from its Ashby board in December. Merge only when exactly one side is
    a mirror and the descriptions match; two direct postings stay separate.
    """
    if _is_job_mirror(old_url) == _is_job_mirror(new_url):
        return False
    a, b = _jd_word_set(job.description), _jd_word_set(parsed.description)
    if len(a) < 40 or len(b) < 40:
        return False
    return len(a & b) / len(a | b) >= 0.6


def save_scout_discovered_job(
    parsed: ParsedJob,
    *,
    scout_meta: dict[str, Any],
) -> tuple[Job, Company, bool]:
    """Persist a scout hit; merge scout metadata into raw_payload. Returns (job, company, is_new)."""
    from openrole.tools.domain_resolver import enrich_parsed_job_domain

    parsed, domain_warnings = enrich_parsed_job_domain(parsed)
    scout_meta = dict(scout_meta)
    if domain_warnings:
        scout_meta["domain_warnings"] = domain_warnings

    with session_scope() as session:
        company = upsert_company(
            session,
            name=parsed.company_name,
            domain=parsed.company_domain,
        )
        existing: Job | None = find_existing_job(session, parsed)
        is_new = existing is None
        if existing:
            _apply_parsed_to_job(existing, parsed, company.id)
            payload = json_safe_dict(dict(existing.raw_payload or {}))
            scout = dict((payload or {}).get("scout") or {})
            scout.update(scout_meta)
            payload = dict(payload or {})
            payload["scout"] = scout
            existing.raw_payload = payload
            job = existing
        else:
            payload = json_safe_dict(dict(parsed.raw_payload or {}))
            payload = dict(payload or {})
            payload["scout"] = scout_meta
            db = _sanitize_job_db_dict(parsed.to_db_dict())
            db["raw_payload"] = payload
            job = Job(company_id=company.id, status=JobStatus.DISCOVERED, **db)
            session.add(job)
            session.flush()
            _index_job(job, company.name)
        session.flush()  # autoflush is off: keep the merge above before refresh()
        session.refresh(job)
        session.refresh(company)
        _vault_sync_after_save(job_id=job.id, company_id=company.id)
        return job, company, is_new


_PIPELINE_STATUSES = frozenset(
    {
        JobStatus.APPLIED,
        JobStatus.ASSESSMENT,
        JobStatus.INTERVIEWING,
        JobStatus.WAITLIST,
        JobStatus.OFFER,
        JobStatus.REJECTED,
    }
)
_STALE_ARCHIVE_STATUSES = frozenset({JobStatus.DISCOVERED, JobStatus.REVIEWING})


def archive_stale_discovered_jobs(
    *,
    max_age_days: int = 30,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Archive unevaluated jobs whose posted_at is older than max_age_days.

    Never touches Applied / Interview / Offer (or other pipeline statuses).
    Jobs with unknown posted dates are left alone.
    """
    if max_age_days <= 0:
        return {"archived": 0, "skipped_unknown_date": 0, "skipped_pipeline": 0}

    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    cutoff = clock - timedelta(days=int(max_age_days))
    archived = 0
    skipped_unknown = 0
    skipped_pipeline = 0

    with session_scope() as session:
        rows = list(
            session.scalars(
                select(Job).where(Job.status.in_(tuple(_STALE_ARCHIVE_STATUSES)))
            )
        )
        # Jobs with work in progress are never "stale": this used to archive 138
        # jobs that had passed evaluation, 21 of them with outreach drafted.
        engaged = set(session.scalars(select(Outreach.job_id).where(Outreach.job_id.is_not(None))))
        for job in rows:
            if job.status in _PIPELINE_STATUSES or job.status == JobStatus.REVIEWING:
                skipped_pipeline += 1
                continue
            evaluation = (job.raw_payload or {}).get("evaluation") or {}
            if job.id in engaged or (evaluation.get("score") is not None and not evaluation.get("error")):
                skipped_pipeline += 1
                continue
            if job.posted_at is None:
                skipped_unknown += 1
                continue
            posted = job.posted_at
            if posted.tzinfo is None:
                posted = posted.replace(tzinfo=timezone.utc)
            if posted > cutoff:
                continue
            payload = dict(job.raw_payload or {})
            scout = dict(payload.get("scout") or {})
            scout["stale_archived_at"] = clock.isoformat()
            scout["stale_reason"] = f"posted_at older than {max_age_days}d"
            payload["scout"] = scout
            job.raw_payload = payload
            job.status = JobStatus.ARCHIVED
            archived += 1
        session.flush()

    return {
        "archived": archived,
        "skipped_unknown_date": skipped_unknown,
        "skipped_pipeline": skipped_pipeline,
        "max_age_days": max_age_days,
        "cutoff": cutoff.isoformat(),
    }


def archive_discovered_jobs(*, now: datetime | None = None) -> dict[str, Any]:
    """Archive every job still in Discovered. Leaves Researching and later stages."""
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    archived = 0
    with session_scope() as session:
        rows = list(session.scalars(select(Job).where(Job.status == JobStatus.DISCOVERED)))
        for job in rows:
            payload = dict(job.raw_payload or {})
            scout = dict(payload.get("scout") or {})
            scout["stale_archived_at"] = clock.isoformat()
            scout["stale_reason"] = "cleared discovered board before a new scout"
            payload["scout"] = scout
            payload["ui_hidden"] = True
            payload["ui_hidden_at"] = clock.isoformat()
            job.raw_payload = payload
            job.status = JobStatus.ARCHIVED
            sync_kanban_column_from_job(session, job)
            archived += 1
        session.flush()
    return {"archived": archived}


def list_companies_with_scout_metadata(session, *, limit: int = 1000) -> list[Company]:
    """Scout-target companies (tier or ATS metadata), not the first N rows by name.

    The companies table also holds employers discovered from job posts. A name-ordered
    LIMIT dropped targets past the first page once the table grew past a few hundred.
    """
    from openrole.agents.scout_rotation import is_scout_target_company

    rows = session.scalars(select(Company).order_by(Company.name.asc())).all()
    targets = [company for company in rows if is_scout_target_company(company)]
    return targets[:limit]


def job_hints_for_url(source_url: str) -> tuple[str | None, str | None]:
    """Return (title, company_name) for a known job URL — helps Indeed re-ingest."""
    from openrole.db.models import Company

    with session_scope() as session:
        job = session.scalar(select(Job).where(Job.source_url == source_url).limit(1))
        if job is None:
            return None, None
        company = session.get(Company, job.company_id)
        return job.title, company.name if company else None


def load_known_job_urls(session) -> set[str]:
    """URLs already in the jobs table — skip re-filtering on repeat scout runs.

    Stores both raw and normalized forms so trailing-slash / host-case variants match.
    """
    from openrole.agents.scout_merge import normalize_job_url

    known: set[str] = set()
    for source_url, apply_url in session.execute(select(Job.source_url, Job.apply_url)):
        for url in (source_url, apply_url):
            if not url:
                continue
            raw = url.strip()
            if not raw:
                continue
            known.add(raw)
            norm = normalize_job_url(raw)
            if norm:
                known.add(norm)
    return known


def load_scout_skip_index(session):
    """URLs + canonical keys + title/company keys to skip during scout."""
    from openrole.agents.scout_intelligence import (
        ScoutSkipIndex,
        build_skip_index_from_intelligence,
        load_scout_intelligence,
        posting_keys,
        title_company_dedupe_key,
    )
    from openrole.agents.scout_merge import normalize_job_url

    intel = build_skip_index_from_intelligence(load_scout_intelligence(create=False))
    urls = set(intel.urls)
    canonical_keys = set(intel.canonical_keys)
    title_company_keys = set(intel.title_company_keys)

    rows = session.execute(
        select(Job.source_url, Job.apply_url, Job.title, Company.name)
        .join(Company, Company.id == Job.company_id, isouter=True)
    )
    for source_url, apply_url, title, company_name in rows:
        for url in (source_url, apply_url):
            if not url:
                continue
            raw = url.strip()
            if raw:
                urls.add(raw)
                norm = normalize_job_url(raw)
                if norm:
                    urls.add(norm)
                canonical_keys.update(
                    key.removeprefix("canon:") for key in posting_keys(raw) if key.startswith("canon:")
                )
        if not (source_url or apply_url):
            tc = title_company_dedupe_key(title or "", company_name or "")
            if tc != "::":
                title_company_keys.add(tc)

    return ScoutSkipIndex(
        urls=urls,
        canonical_keys=canonical_keys,
        title_company_keys=title_company_keys,
        deleted_count=intel.deleted_count,
    )


def job_is_ui_visible(job: Job) -> bool:
    return not bool((job.raw_payload or {}).get("ui_hidden"))


def list_jobs_for_tracker(
    session,
    *,
    status: str | None = None,
    limit: int = 100,
    include_hidden: bool = False,
) -> list[Job]:
    q = (
        select(Job)
        .options(joinedload(Job.company))
        .order_by(Job.updated_at.desc(), Job.created_at.desc())
        .limit(limit if include_hidden else limit * 3)
    )
    if status and status != "all":
        try:
            q = q.where(Job.status == JobStatus(status))
        except ValueError:
            pass
    rows = list(session.scalars(q).unique())
    if include_hidden:
        return rows[:limit]
    visible = [
        j for j in rows if job_is_ui_visible(j) and j.status != JobStatus.ARCHIVED
    ]
    return visible[:limit]


def get_job_with_company(session, job_id: str) -> Job | None:
    return session.scalar(
        select(Job).options(joinedload(Job.company)).where(Job.id == job_id).limit(1)
    )


def list_jobs_for_workflow(session, *, limit: int = 300) -> list[Job]:
    """Same ordering as dashboard tracker — keeps pipeline job picker in sync."""
    return list_jobs_for_tracker(session, status="all", limit=limit)


def delete_contact(session, contact_id: str) -> bool:
    """Delete one contact and its outreach drafts. Returns False if not found."""
    from sqlalchemy import delete

    contact = session.get(Contact, contact_id)
    if contact is None:
        return False
    session.execute(delete(Outreach).where(Outreach.contact_id == contact_id))
    session.delete(contact)
    session.flush()
    return True


def apply_careershift_email(
    session,
    contact_id: str,
    *,
    email: str,
    fields: dict[str, Any] | None = None,
    manual: bool = False,
) -> Contact | None:
    """Persist email fetched from CareerShift detail panel (or entered manually)."""
    from openrole.scrapers.email_utils import clean_email

    contact = session.get(Contact, contact_id)
    if contact is None:
        return None
    cleaned = clean_email(email)
    if not cleaned:
        return None
    meta = dict(contact.metadata_json or {})
    company_domain = (contact.company.domain if contact.company else "") or ""
    company_name = contact.company.name if contact.company else None
    if not manual and company_domain and not email_matches_company_domain(cleaned, company_domain, company_name):
        # CareerShift matches on partial names, so it sometimes returns a
        # different person (47 saved emails pointed at other employers, e.g.
        # gmail.com or capgemini.com for a Google contact). Keep it for
        # reference but never make it the contact's actionable address.
        meta["careershift_email_mismatch"] = cleaned
        meta["careershift_mismatch_at"] = datetime.now(timezone.utc).isoformat()
        contact.metadata_json = meta
        session.flush()
        return contact
    if meta.get("email_ai_generated") and contact.email:
        meta["email_ai_guess"] = contact.email
    elif contact.email and not meta.get("email_ai_guess"):
        meta["email_ai_guess"] = contact.email
    meta.pop("careershift_email_mismatch", None)
    meta.pop("careershift_mismatch_at", None)
    meta["careershift_email"] = cleaned
    meta["careershift_search"] = True
    meta["needs_email"] = False
    meta["email_actionable"] = True
    if manual:
        meta["careershift_email_manual"] = True
    else:
        meta.pop("careershift_email_manual", None)
    contact.email = cleaned
    if fields:
        cs_id = fields.get("careershift_id")
        if cs_id:
            meta["careershift_contact_id"] = cs_id
        if fields.get("location") and not contact.location:
            contact.location = fields["location"]
        if fields.get("title") and not contact.title:
            contact.title = fields["title"]
    meta["careershift_email_fetched_at"] = datetime.now(timezone.utc).isoformat()
    contact.metadata_json = meta
    session.flush()
    return contact


def update_contact_outreach_flags(
    session,
    contact_id: str,
    *,
    send_email_enabled: bool | None = None,
) -> Contact | None:
    """Toggle whether Cursor/automation should send email for this contact."""
    contact = session.get(Contact, contact_id)
    if contact is None:
        return None
    meta = dict(contact.metadata_json or {})
    if send_email_enabled is not None:
        meta["send_email_enabled"] = bool(send_email_enabled)
    contact.metadata_json = meta
    session.flush()
    return contact


def list_careershift_email_examples(
    session,
    *,
    company_id: str | None = None,
    company_domain: str | None = None,
    limit: int = 12,
) -> list[dict[str, str]]:
    """Verified CareerShift emails at this company — used to teach AI guessing patterns."""
    from sqlalchemy import select

    from openrole.db.models import Company, Contact
    from openrole.scrapers.email_utils import clean_email

    if not company_id and not company_domain:
        return []

    stmt = select(Contact, Company).join(Company, Contact.company_id == Company.id)
    if company_id:
        stmt = stmt.where(Contact.company_id == company_id)
    elif company_domain:
        domain = company_domain.lower().lstrip("@")
        stmt = stmt.where(Company.domain.ilike(f"%{domain}%"))

    examples: list[dict[str, str]] = []
    for contact, company in session.execute(stmt).all():
        meta = contact.metadata_json or {}
        raw = meta.get("careershift_email")
        if not raw and not meta.get("careershift_email_mismatch") and meta.get("careershift_email_fetched_at") and contact.email:
            raw = contact.email
        email = clean_email(str(raw or ""))
        if not email or not contact.full_name:
            continue
        pattern = meta.get("email_guess_pattern") or infer_email_local_pattern(
            contact.full_name, email, company.domain or email.split("@")[-1]
        )
        examples.append(
            {
                "full_name": contact.full_name,
                "email": email,
                "pattern": pattern or "unknown",
                "title": contact.title or "",
            }
        )
        if len(examples) >= limit:
            break
    return examples


def infer_email_local_pattern(full_name: str, email: str, domain: str) -> str | None:
    """Infer corporate email pattern label from a verified example."""
    from openrole.scrapers.email_utils import clean_email

    email = clean_email(email)
    if not email or "@" not in email:
        return None
    local, _, dom = email.partition("@")
    dom = dom.lower()
    domain = domain.lower().lstrip("@")
    if domain and not dom.endswith(domain):
        return None
    parts = [p for p in full_name.lower().split() if p]
    if not parts:
        return None
    first, last = parts[0], parts[-1]
    if local == first:
        return "first@domain"
    if local == f"{first}.{last}":
        return "first.last@domain"
    if local == f"{first[0]}{last}":
        return "flast@domain"
    if local == f"{first}{last[0]}":
        return "firstl@domain"
    if local == last:
        return "last@domain"
    if local == f"{first}_{last}":
        return "first_last@domain"
    return "other"


def delete_job(session, job_id: str) -> bool:
    """Delete one job, its unsent drafts and applications. Returns False if not found."""
    from sqlalchemy import delete

    from openrole.agents.scout_intelligence import record_deleted_job

    job = session.get(Job, job_id)
    if job is None:
        return False
    company_name = job.company.name if job.company else None
    record_deleted_job(
        job_id=job_id,
        title=job.title,
        company=company_name,
        source_url=job.source_url,
        apply_url=job.apply_url,
        reason="user_deleted",
    )
    # Messages he already sent stay (unlinked from the role): they are what stops
    # OpenRole from drafting to the same person again. Only unsent drafts go.
    from sqlalchemy import update

    history = (OutreachStatus.SENT, OutreachStatus.REPLIED, OutreachStatus.NO_RESPONSE)
    session.execute(
        update(Outreach).where(Outreach.job_id == job_id, Outreach.status.in_(history)).values(job_id=None)
    )
    session.execute(delete(Outreach).where(Outreach.job_id == job_id))
    session.execute(delete(Application).where(Application.job_id == job_id))
    session.delete(job)
    session.flush()
    return True


def delete_all_jobs(session) -> dict[str, int]:
    """Remove all jobs and related outreach/applications/contacts (fresh testing reset)."""
    from sqlalchemy import delete

    outreach_deleted = session.execute(delete(Outreach)).rowcount or 0
    apps_deleted = session.execute(delete(Application)).rowcount or 0
    contacts_deleted = session.execute(delete(Contact)).rowcount or 0
    jobs_deleted = session.execute(delete(Job)).rowcount or 0
    return {
        "outreach": outreach_deleted,
        "applications": apps_deleted,
        "contacts": contacts_deleted,
        "jobs": jobs_deleted,
    }


def update_job_status(session, job_id: str, status: JobStatus | str) -> Job:
    job = session.get(Job, job_id)
    if job is None:
        raise ValueError("Job not found")
    if isinstance(status, str):
        status = JobStatus(status)
    prev = job.status
    job.status = status
    if status == JobStatus.APPLIED and prev != JobStatus.APPLIED:
        from datetime import datetime

        _set_job_tracker_meta(
            session,
            job,
            application_submitted=True,
            applied_at=datetime.now().astimezone().date().isoformat(),  # local calendar day (UTC made evening applications land on tomorrow)
            status="Applied",
            followup_autoseed_pending=True,
        )
    if status != prev and status not in (JobStatus.DISCOVERED, JobStatus.REVIEWING):
        # Every caller (Jobs, Gmail sync, guarded submit) keeps the board in step.
        # Discovered/Reviewing columns depend on sent outreach, so callers with
        # that count sync those themselves. Writing the same status again leaves
        # the board alone: an applied role you moved to Reached out stays there.
        sync_kanban_column_from_job(session, job)
    session.flush()
    return job


def set_job_notion_page_id(session, job_id: str, page_id: str) -> None:
    job = session.get(Job, job_id)
    if job is None:
        return
    payload = dict(job.raw_payload or {})
    sync_meta = dict(payload.get("sync") or {})
    sync_meta["notion_page_id"] = page_id
    payload["sync"] = sync_meta
    job.raw_payload = payload
    session.flush()


def get_job_notion_page_id(job: Job) -> str | None:
    sync_meta = (job.raw_payload or {}).get("sync") or {}
    page_id = sync_meta.get("notion_page_id")
    return str(page_id) if page_id else None


def list_jobs_for_scout_sync(session, *, since_scout_run: str | None = None, limit: int = 100) -> list[Job]:
    """Jobs with scout metadata, newest first."""
    rows = list(
        session.scalars(
            select(Job)
            .options(joinedload(Job.company))
            .order_by(Job.created_at.desc())
            .limit(limit)
        ).unique()
    )
    if not since_scout_run:
        return [j for j in rows if (j.raw_payload or {}).get("scout")]
    return [
        j
        for j in rows
        if ((j.raw_payload or {}).get("scout") or {}).get("run_id") == since_scout_run
    ]


def count_contacts_for_jobs(session, job_ids: set[str] | frozenset[str]) -> int:
    """Contacts discovered for specific job(s) — matches Network / job detail views."""
    if not job_ids:
        return 0
    rows = list(session.scalars(select(Contact)))
    n = 0
    for contact in rows:
        meta = contact.metadata_json or {}
        if is_cmuniverse_only_contact(meta):
            continue
        if meta.get("source_job_id") in job_ids and not meta.get("stale_for_job"):
            n += 1
    return n


def get_dashboard_stats() -> dict[str, Any]:
    """Aggregate counts for the home dashboard."""
    from sqlalchemy import func, select

    with session_scope() as session:
        all_jobs = list(session.scalars(select(Job)))
        visible_jobs = [
            j
            for j in all_jobs
            if job_is_ui_visible(j) and j.status != JobStatus.ARCHIVED
        ]
        jobs_by_status: dict[str, int] = {}
        for j in visible_jobs:
            key = j.status.value if hasattr(j.status, "value") else str(j.status)
            jobs_by_status[key] = jobs_by_status.get(key, 0) + 1
        total_jobs = len(visible_jobs)
        scout_jobs = sum(1 for j in visible_jobs if (j.raw_payload or {}).get("scout"))
        visible_job_ids = {j.id for j in visible_jobs}
        if visible_job_ids:
            pending_outreach = (
                session.scalar(
                    select(func.count(func.distinct(Outreach.contact_id)))
                    .select_from(Outreach)
                    .where(Outreach.status == OutreachStatus.DRAFT)
                    .where(Outreach.job_id.in_(visible_job_ids))
                    .where(Outreach.contact_id.is_not(None))
                )
                or 0
            )
        else:
            pending_outreach = 0
        visible_company_ids = {j.company_id for j in visible_jobs if j.company_id}
        total_contacts = count_contacts_for_jobs(session, visible_job_ids)
        companies = (
            list(session.scalars(select(Company).where(Company.id.in_(visible_company_ids))))
            if visible_company_ids
            else []
        )
        companies_with_scout = sum(
            1
            for c in companies
            if (c.metadata_json or {}).get("greenhouse_token")
            or (c.metadata_json or {}).get("lever_slug")
            or (c.metadata_json or {}).get("ashby_org")
            or (c.metadata_json or {}).get("careers_url")
        )
        next_actions = _dashboard_next_actions(session, visible_jobs)

    return {
        "total_jobs": total_jobs,
        "jobs_by_status": jobs_by_status,
        "scout_jobs": scout_jobs,
        "pending_outreach": pending_outreach,
        "total_contacts": total_contacts,
        "companies_total": len(companies),
        "companies_with_scout_metadata": companies_with_scout,
        "next_actions": next_actions,
    }


_NEXT_ACTION_ORDER: list[tuple[str, str, str, str]] = [
    # step_key, title, cta, view
    ("qualify", "Qualify this role", "Open Qualify", "qualify"),
    ("people", "Find people", "Open People", "people"),
    ("research", "Research contacts", "Open Research", "people"),
    ("outreach", "Draft outreach", "Open Outreach", "people"),
    ("apply", "Tailor your resume", "Open Resume", "resume"),
    ("apply_assist", "Draft the application", "Open Apply", "application"),
]


def _dashboard_next_actions(session, visible_jobs: list[Job]) -> list[dict[str, Any]]:
    """Personal coach queue: follow-ups due + first incomplete pipeline step per role."""
    from datetime import datetime, timezone

    from openrole.api.serialize import pipeline_state_for_job

    now = datetime.now(timezone.utc)
    enrich = batch_pipeline_counts_for_jobs(session, visible_jobs)

    followup_actions: list[dict[str, Any]] = []
    pipeline_actions: list[dict[str, Any]] = []

    for job in visible_jobs:
        company_name = job.company.name if job.company else None
        raw = job.raw_payload or {}
        followups = raw.get("followups") if isinstance(raw.get("followups"), dict) else {}
        items = followups.get("items") if isinstance(followups.get("items"), list) else []
        for item in items:
            if not isinstance(item, dict):
                continue
            if str(item.get("status") or "").lower() in {"sent", "done", "cancelled"}:
                continue
            due_raw = item.get("due_at")
            if not due_raw:
                continue
            try:
                due = datetime.fromisoformat(str(due_raw).replace("Z", "+00:00"))
            except ValueError:
                continue
            if due.tzinfo is None:
                due = due.replace(tzinfo=timezone.utc)
            overdue = due <= now
            followup_actions.append(
                {
                    "kind": "followup",
                    "priority": 0 if overdue else 2,
                    "job_id": job.id,
                    "company": company_name,
                    "title": job.title,
                    "label": "Follow-up overdue" if overdue else "Follow-up due",
                    "detail": str(item.get("subject") or item.get("channel") or "Send follow-up yourself"),
                    "cta": "Open follow-ups",
                    "href": f"/jobs?job={job.id}&view=application",
                    "due_at": due.isoformat(),
                }
            )

        counts = enrich.get(job.id) or {}
        pipeline = pipeline_state_for_job(
            job,
            contacts=None,
            draft_count=int(counts.get("draft_count") or 0),
            contact_count=int(counts.get("contact_count") or 0),
            researched_count=int(counts.get("researched_count") or 0),
        )
        for step_key, label, cta, view in _NEXT_ACTION_ORDER:
            if pipeline.get(step_key) == "done":
                continue
            status_key = job.status.value if hasattr(job.status, "value") else str(job.status)
            priority = 1
            if status_key == "discovered" and step_key == "qualify":
                priority = 3
            elif status_key in {"reviewing", "applied", "interviewing", "assessment"}:
                priority = 1
            pipeline_actions.append(
                {
                    "kind": "pipeline",
                    "priority": priority,
                    "job_id": job.id,
                    "company": company_name,
                    "title": job.title,
                    "label": label,
                    "detail": f"{company_name or 'Role'} · {job.title}",
                    "cta": cta,
                    "href": f"/jobs?job={job.id}&view={view}",
                    "step": step_key,
                }
            )
            break  # one next step per job

    combined = followup_actions + pipeline_actions
    combined.sort(key=lambda a: (a.get("priority", 9), a.get("due_at") or "9999", a.get("company") or ""))
    # Dedupe by job for pipeline (keep first); followups can share job
    seen_pipeline_jobs: set[str] = set()
    out: list[dict[str, Any]] = []
    for a in combined:
        if a["kind"] == "pipeline":
            if a["job_id"] in seen_pipeline_jobs:
                continue
            seen_pipeline_jobs.add(a["job_id"])
        out.append(a)
        if len(out) >= 8:
            break
    return out


def _outreach_metrics_for_job(session, job_id: str) -> dict[str, int]:
    """Per-job outreach counts — one draft set per contact (email + LinkedIn combined)."""
    rows = list(session.scalars(select(Outreach).where(Outreach.job_id == job_id)))
    draft_contacts: set[str] = set()
    sent_contacts: set[str] = set()
    for row in rows:
        cid = row.contact_id
        if not cid:
            continue
        if row.status == OutreachStatus.DRAFT:
            draft_contacts.add(cid)
        elif row.status in (OutreachStatus.SENT, OutreachStatus.REPLIED):
            sent_contacts.add(cid)
    return {
        "draft_contacts": len(draft_contacts),
        "sent_contacts": len(sent_contacts),
        "draft_messages": sum(1 for r in rows if r.status == OutreachStatus.DRAFT),
    }


def _job_tracker_meta(job: Job) -> dict[str, Any]:
    return dict((job.raw_payload or {}).get("tracker") or {})


def _set_job_tracker_meta(session, job: Job, **updates: Any) -> dict[str, Any]:
    payload = dict(job.raw_payload or {})
    tracker = dict(payload.get("tracker") or {})
    for key, value in updates.items():
        if value is _TRACKER_META_UNSET:
            tracker.pop(key, None)
        else:
            tracker[key] = value
    payload["tracker"] = tracker
    job.raw_payload = payload
    session.flush()
    return tracker


_TRACKER_META_UNSET = object()

KANBAN_COLUMNS = frozenset({
    "discovered",
    "pipeline_complete",
    "applied",
    "networks_reached",
    "assessment",
    "interview",
    "rejected",
    "job_offered",
    "archived",
})


def _infer_kanban_column(job: Job, *, sent_email_count: int = 0) -> str:
    status = job.status.value if hasattr(job.status, "value") else str(job.status)
    if status == "archived":
        return "archived"
    if status == "offer":
        return "job_offered"
    if status == "rejected":
        return "rejected"
    if status in ("interviewing", "waitlist"):
        return "interview"
    if status == "assessment":
        return "assessment"
    if status == "applied":
        return "applied"
    tracker = _job_tracker_meta(job)
    outreach = bool(tracker.get("outreach_sent")) or sent_email_count > 0
    if outreach and status in ("discovered", "reviewing"):
        return "networks_reached"
    if status == "reviewing":
        return "pipeline_complete"
    if status == "discovered":
        return "discovered"
    return "discovered"


_STATUS_OWNS_COLUMN = {"rejected": "rejected", "offer": "job_offered"}
_EARLY_COLUMNS = {"discovered", "networks_reached", "pipeline_complete", "applied"}


def resolve_kanban_column(job: Job, *, sent_email_count: int = 0) -> str:
    """Effective kanban column for a job (stored preference or inferred from status)."""
    tracker = _job_tracker_meta(job)
    stored = tracker.get("kanban_column")
    status = job.status.value if hasattr(job.status, "value") else str(job.status)

    if status == "archived":
        return "archived"
    # Later statuses are facts (Gmail said rejected, you got an offer): a column
    # stored before that happened must not hide it.
    if status in _STATUS_OWNS_COLUMN:
        return _STATUS_OWNS_COLUMN[status]
    if status in ("interviewing", "waitlist", "assessment") and stored in _EARLY_COLUMNS:
        return "assessment" if status == "assessment" else "interview"

    if isinstance(stored, str) and stored in KANBAN_COLUMNS:
        if status == "applied" and stored == "pipeline_complete":
            return "applied"
        if status in ("discovered", "reviewing") and stored == "pipeline_complete":
            return _infer_kanban_column(job, sent_email_count=sent_email_count)
        return stored

    return _infer_kanban_column(job, sent_email_count=sent_email_count)


def sync_kanban_column_from_job(session, job: Job, *, sent_email_count: int = 0) -> str:
    """Keep stored kanban column aligned with job status (Jobs tab → Analytics)."""
    tracker = _job_tracker_meta(job)
    status = job.status
    if status == JobStatus.ARCHIVED:
        column = "archived"
    elif status == JobStatus.OFFER:
        column = "job_offered"
    elif status == JobStatus.REJECTED:
        column = "rejected"
    elif status in (JobStatus.INTERVIEWING, JobStatus.WAITLIST):
        column = "interview"
    elif status == JobStatus.ASSESSMENT:
        column = "assessment"
    elif status == JobStatus.APPLIED:
        column = "applied"
    elif status == JobStatus.REVIEWING:
        outreach = bool(tracker.get("outreach_sent")) or sent_email_count > 0
        column = "networks_reached" if outreach else "pipeline_complete"
    elif status == JobStatus.DISCOVERED:
        outreach = bool(tracker.get("outreach_sent")) or sent_email_count > 0
        column = "networks_reached" if outreach else "discovered"
    else:
        column = resolve_kanban_column(job, sent_email_count=sent_email_count)
    _set_job_tracker_meta(session, job, kanban_column=column)
    return column


def update_job_kanban_column(session, job_id: str, column: str) -> Job:
    """Move a job on the Analytics board — updates status + tracker for Jobs tab sync."""
    if column not in KANBAN_COLUMNS:
        raise ValueError(f"Invalid kanban column: {column}")

    job = session.get(Job, job_id)
    if job is None:
        raise ValueError("Job not found")

    _set_job_tracker_meta(session, job, kanban_column=column)

    if column == "discovered":
        if job.status not in (
            JobStatus.ASSESSMENT,
            JobStatus.INTERVIEWING,
            JobStatus.WAITLIST,
            JobStatus.OFFER,
            JobStatus.REJECTED,
        ):
            job.status = JobStatus.DISCOVERED
        _set_job_tracker_meta(session, job, pipeline_complete=False)
    elif column == "pipeline_complete":
        if job.status == JobStatus.DISCOVERED:
            job.status = JobStatus.REVIEWING
        _set_job_tracker_meta(session, job, pipeline_complete=True)
        if job.status != JobStatus.APPLIED:
            _set_job_tracker_meta(session, job, application_submitted=False)
    elif column == "applied":
        job.status = JobStatus.APPLIED
        _set_job_tracker_meta(
            session,
            job,
            pipeline_complete=True,
            application_submitted=True,
            followup_autoseed_pending=True,
        )
    elif column == "networks_reached":
        # Job-level flag only. This used to flip EVERY draft for the job to SENT
        # (205 of 301 "sent" rows were bulk-marked, many with no address), which
        # corrupted history and hid people from future outreach. Individual
        # messages are marked sent from their own card.
        _set_job_tracker_meta(session, job, outreach_sent=True, outreach_marked_ids=[])
        if job.status == JobStatus.DISCOVERED:
            job.status = JobStatus.REVIEWING
    elif column == "assessment":
        job.status = JobStatus.ASSESSMENT
    elif column == "interview":
        job.status = JobStatus.INTERVIEWING
    elif column == "rejected":
        job.status = JobStatus.REJECTED
    elif column == "job_offered":
        job.status = JobStatus.OFFER
    elif column == "archived":
        job.status = JobStatus.ARCHIVED

    session.flush()
    return job


def build_tracker_item(session, job: Job) -> dict[str, Any]:
    """One tracker row with reminders for Mission Control / Analytics."""
    company = job.company
    contacts = (
        list_contacts_for_job(session, company_id=job.company_id, source_job_id=job.id)
        if job.company_id
        else []
    )
    outreach = _outreach_metrics_for_job(session, job.id)
    tracker = _job_tracker_meta(job)
    scout = (job.raw_payload or {}).get("scout") or {}
    status_key = job.status.value if hasattr(job.status, "value") else str(job.status)

    application_submitted = bool(tracker.get("application_submitted"))
    outreach_marked_sent = bool(tracker.get("outreach_sent"))
    not_interested = bool(tracker.get("not_interested"))

    reminders: list[str] = []
    if not not_interested:
        if not application_submitted:
            reminders.append("application_not_submitted")
        if outreach["draft_contacts"] > 0 and outreach["sent_contacts"] == 0 and not outreach_marked_sent:
            reminders.append("outreach_not_sent")

    pipeline_ran = bool(contacts) or outreach["draft_messages"] > 0
    ingested_via = "scout" if scout else ("manual" if job.source_url else "unknown")

    return {
        "job_id": job.id,
        "title": job.title,
        "company": company.name if company else None,
        "company_id": job.company_id,
        "status": status_key,
        "status_label": JOB_STATUS_LABELS.get(status_key, status_key),
        "source_url": job.source_url,
        "updated_at": job.updated_at.isoformat() if job.updated_at else None,
        "created_at": job.created_at.isoformat() if job.created_at else None,
        "scout_score": scout.get("relevance_score"),
        "ingested_via": ingested_via,
        "pipeline_ran": pipeline_ran,
        "contact_count": len(contacts),
        "draft_contacts": outreach["draft_contacts"],
        "sent_contacts": outreach["sent_contacts"],
        "application_submitted": application_submitted,
        "outreach_marked_sent": outreach_marked_sent,
        "not_interested": not_interested,
        "reminders": reminders,
    }


def list_tracker_items(
    session,
    *,
    limit: int = 50,
    pipeline_only: bool = False,
    q: str | None = None,
    min_pipeline: int = 7,
) -> list[dict[str, Any]]:
    """List tracker rows; when pipeline_only, backfill older pipeline roles if recent count is low."""
    fetch_limit = 500 if pipeline_only else (limit * 5 if q else limit)
    jobs = list_jobs_for_tracker(session, status="all", limit=fetch_limit)
    items = [build_tracker_item(session, job) for job in jobs]
    if pipeline_only:
        items = [item for item in items if item["pipeline_ran"]]
    if q:
        needle = q.strip().lower()
        if needle:
            items = [
                item
                for item in items
                if needle in (item.get("company") or "").lower()
                or needle in (item.get("title") or "").lower()
            ]
    if pipeline_only and not q:
        display_cap = max(limit, min_pipeline)
        return items[:display_cap]
    return items[:limit]


def update_job_tracker(
    session,
    job_id: str,
    *,
    application_submitted: bool | None = None,
    outreach_sent: bool | None = None,
    not_interested: bool | None = None,
    delete_role: bool = False,
    status: JobStatus | str | None = None,
) -> Job | None:
    if delete_role:
        if not delete_job(session, job_id):
            raise ValueError("Job not found")
        return None

    job = session.get(Job, job_id)
    if job is None:
        raise ValueError("Job not found")

    tracker = _job_tracker_meta(job)

    if application_submitted is True:
        if job.status in (JobStatus.DISCOVERED, JobStatus.REVIEWING):
            _set_job_tracker_meta(
                session,
                job,
                application_submitted=True,
                status_before_applied=job.status.value,
            )
            job.status = JobStatus.APPLIED
        else:
            _set_job_tracker_meta(session, job, application_submitted=True)
    elif application_submitted is False:
        prev = tracker.get("status_before_applied")
        _set_job_tracker_meta(
            session,
            job,
            application_submitted=False,
            status_before_applied=_TRACKER_META_UNSET,
        )
        if job.status == JobStatus.APPLIED and prev:
            job.status = JobStatus(prev)

    if outreach_sent is True:
        # Job-level flag only (see the networks_reached column above).
        _set_job_tracker_meta(session, job, outreach_sent=True, outreach_marked_ids=[])
    elif outreach_sent is False:
        marked_ids = list(tracker.get("outreach_marked_ids") or [])
        for outreach_id in marked_ids:
            row = session.get(Outreach, outreach_id)
            if row and row.status == OutreachStatus.SENT:
                row.status = OutreachStatus.DRAFT
        _set_job_tracker_meta(
            session,
            job,
            outreach_sent=False,
            outreach_marked_ids=[],
        )

    if not_interested is True:
        _set_job_tracker_meta(session, job, not_interested=True)
    elif not_interested is False:
        _set_job_tracker_meta(session, job, not_interested=False)

    if status is not None:
        if isinstance(status, str):
            status = JobStatus(status)
        job.status = status

    session.flush()

    # Auto-seed follow-ups when newly marked Applied (HITL: best default).
    became_applied = application_submitted is True or (
        status is not None and job.status == JobStatus.APPLIED
    )
    if became_applied:
        try:

            # Commit-less side effect after flush — caller commits. Use nested call
            # after this function returns via hook; here we mark intent on tracker.
            _set_job_tracker_meta(session, job, followup_autoseed_pending=True)
        except Exception:
            pass

    return job


def maybe_autoseed_followups(job_id: str) -> dict | None:
    """Run after tracker update commit when Applied — idempotent seed."""
    from openrole.agents.followup_cadence import FollowupCadenceError, seed_followups_for_job
    from openrole.db.session import session_scope

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return None
        tracker = _job_tracker_meta(job)
        if not tracker.get("followup_autoseed_pending"):
            return None
        _set_job_tracker_meta(session, job, followup_autoseed_pending=False)
        session.commit()
    try:
        return seed_followups_for_job(job_id, force=False, draft_bodies=True)
    except FollowupCadenceError:
        return None
    except Exception:
        return None


def update_job_tracker_and_autoseed(
    session,
    job_id: str,
    **kwargs,
) -> Job | None:
    """update_job_tracker + follow-up auto-seed after Applied."""
    job = update_job_tracker(session, job_id, **kwargs)
    session.commit()
    if job is not None:
        maybe_autoseed_followups(job_id)
        session.refresh(job)
    return job


def update_outreach_status(session, outreach_id: str, status: OutreachStatus | str) -> Outreach:
    row = session.get(Outreach, outreach_id)
    if row is None:
        raise ValueError("Outreach not found")
    if isinstance(status, str):
        status = OutreachStatus(status)
    if status != row.status and status in (OutreachStatus.SENT, OutreachStatus.REPLIED):
        # Follow-up nudges are timed from the real send date, not updated_at
        # (which any later edit moves).
        notes = dict(row.validation_notes or {})
        event = status.value.lower()
        notes.setdefault(f"{event}_at", datetime.now(timezone.utc).isoformat())
        notes.setdefault(f"{event}_at_source", "manual")
        row.validation_notes = notes
    row.status = status
    session.flush()
    return row


def _sanitize_job_db_dict(db: dict[str, Any]) -> dict[str, Any]:
    out = dict(db)
    if out.get("raw_payload") is not None:
        out["raw_payload"] = json_safe_dict(out["raw_payload"])
    return out


# raw_payload keys a fresh scrape/scout may refresh. Every other key on an
# existing job (evaluation, resume_analyses, apply_resume, documents, followups,
# pipeline_runs, tracker, liveness, interview_prep, ui_hidden, ...) belongs to
# the pipeline and must survive re-ingest.
_REFRESHABLE_PAYLOAD_KEYS = frozenset(
    {"scout", "spa_hints", "fetch_source", "_openrole_tavily", "ats", "ats_payload", "jobspy", "handshake", "source_job_description", "source_job_locations"}
)


def _apply_parsed_to_job(job: Job, parsed: ParsedJob, company_id: str) -> None:
    """Refresh a saved job from a new scrape without destroying pipeline state.

    This used to setattr every field, replacing ``raw_payload`` wholesale and
    nulling locations/posted_at when the new scrape lacked them. Re-ingesting
    (which the app's own error messages suggest) or re-scouting a job silently
    wiped its evaluation, resume analyses, applied date, follow-ups and runs.
    """
    job.company_id = company_id
    fresh = _sanitize_job_db_dict(parsed.to_db_dict())
    new_payload = fresh.pop("raw_payload", None) or {}
    from openrole.agents.jd_enrich import is_placeholder_jd, jd_missing
    from openrole.tools.apply_url_resolver import extract_manual_apply_url

    existing_payload = dict(job.raw_payload or {})
    from openrole.agents.shortlist import JOB_BOARD_PLATFORMS, has_verified_employer_text

    if parsed.source_platform in JOB_BOARD_PLATFORMS and has_verified_employer_text(existing_payload):
        new_payload.pop("source_job_description", None)
        new_payload.pop("source_job_locations", None)
    new_description = fresh.get("description")
    if is_placeholder_jd(new_description) and not jd_missing(job.description):
        fresh.pop("description", None)
    elif new_description and not jd_missing(new_description) and (
        existing_payload.get("jd_missing") or is_placeholder_jd(job.description)
    ):
        existing_payload.pop("jd_missing", None)
        if existing_payload.get("evaluation"):
            existing_payload["evaluation_before_jd"] = existing_payload.pop("evaluation")
    if extract_manual_apply_url(existing_payload):
        fresh.pop("apply_url", None)
        new_payload.pop("ats", None)

    merged = dict(existing_payload)
    for key, value in new_payload.items():
        if key not in existing_payload or key in _REFRESHABLE_PAYLOAD_KEYS:
            merged[key] = value
    if merged or job.raw_payload is not None:
        job.raw_payload = merged
    for key, value in fresh.items():
        if value is None or value == "" or value == []:
            continue  # keep what we already know
        if key in ("source_url", "apply_url"):
            current = getattr(job, key, None)
            if current and current != value and _is_job_mirror(value) and not _is_job_mirror(current):
                continue  # never trade a company's own posting for a job-board mirror
        setattr(job, key, value)


def _registrable_domain(domain: str) -> str:
    parts = [p for p in (domain or "").lower().strip().strip(".").split(".") if p]
    if len(parts) >= 3 and parts[-2] in {"co", "com", "ac", "org", "net", "gov"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def email_matches_company_domain(email: str, company_domain: str, company_name: str | None = None) -> bool:
    """True when an email plausibly belongs to the company.

    Accepts the same registrable domain, the same brand on another TLD
    (fal.ai vs fal.com), or a brand that matches the company name
    (plymouthrock.com for "Plymouth Rock Assurance", carnival.com for
    "Carnival Corporation"). Rejects other employers and personal domains.
    """
    import re as _re

    if "@" not in (email or ""):
        return False
    email_domain = email.rsplit("@", 1)[1].lower()
    company = (company_domain or "").lower().removeprefix("www.")
    if not company:
        return True
    email_reg = _registrable_domain(email_domain)
    company_reg = _registrable_domain(company)
    if email_reg == company_reg:
        return True
    email_brand = email_reg.split(".")[0]
    if email_brand == company_reg.split(".")[0]:
        return True
    if company_name:
        tokens = [t for t in _re.findall(r"[a-z0-9]+", company_name.lower()) if t]
        squashed = "".join(tokens)
        if len(email_brand) >= 6 and squashed.startswith(email_brand):
            return True
        if tokens and len(tokens[0]) >= 5 and email_brand == tokens[0]:
            return True
    return False


def add_job_locations(job_id: str, locations: list[str]) -> None:
    """Merge extra locations into a saved job (same role posted per location)."""
    if not locations:
        return
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        current = list(job.locations or [])
        for loc in locations:
            if loc and loc not in current:
                current.append(loc)
        job.locations = current


def touch_jobs_last_seen(postings: dict[str, dict[str, Any]], *, seen_at: datetime) -> int:
    """Refresh last seen and any employer-supplied requirements for an exact URL."""
    from openrole.agents.shortlist import has_verified_employer_text

    urls = list(postings)
    if not urls:
        return 0
    stamp = seen_at.isoformat()
    touched = 0
    with session_scope() as session:
        for start in range(0, len(urls), 400):
            chunk = urls[start : start + 400]
            job_ids = session.scalars(
                select(Job.id).where(
                    Job.status.in_((JobStatus.DISCOVERED, JobStatus.REVIEWING)),
                    (Job.source_url.in_(chunk)) | (Job.apply_url.in_(chunk)),
                )
            ).all()
            for job_id in sorted(job_ids):
                job = job_for_payload_update(session, job_id)
                if job is None or job.status not in (JobStatus.DISCOVERED, JobStatus.REVIEWING):
                    continue
                if job.source_url not in chunk and job.apply_url not in chunk:
                    continue
                payload = dict(job.raw_payload or {})
                scout = dict(payload.get("scout") or {})
                scout["last_seen_at"] = stamp
                payload["scout"] = scout
                for url in (job.apply_url, job.source_url):
                    evidence = postings.get(url) if url else None
                    if evidence and evidence.get("source_job_description"):
                        if evidence.get("source_job_is_mirror") and has_verified_employer_text(payload):
                            continue
                        payload.update({key: value for key, value in evidence.items() if key != "source_job_is_mirror"})
                        payload.pop("jd_missing", None)
                job.raw_payload = payload
                touched += 1
    return touched


_APPLIED_STATUSES = (
    JobStatus.APPLIED,
    JobStatus.ASSESSMENT,
    JobStatus.INTERVIEWING,
    JobStatus.WAITLIST,
    JobStatus.OFFER,
    JobStatus.REJECTED,
)


def role_key_for(company: str | None, title: str | None) -> str:
    """Company + exact title (case/punctuation-insensitive; keeps level words)."""
    import re as _re

    norm = lambda s: " ".join(_re.findall(r"[a-z0-9]+", (s or "").lower()))  # noqa: E731
    return f"{norm(company)}::{norm(title)}"


def load_applied_role_keys(session) -> set[str]:
    rows = session.execute(
        select(Company.name, Job.title)
        .join(Company, Company.id == Job.company_id)
        .where(Job.status.in_(_APPLIED_STATUSES))
    ).all()
    return {role_key_for(company, title) for company, title in rows}


def tailored_resume_state(raw: dict | None) -> str:
    """``done`` (fact-checked tailored resume with a PDF), ``needs_review`` or ``missing``."""
    from openrole.agents.document_paths import resolve_job_pdf_path

    raw = raw or {}
    apply = raw.get("apply_resume") if isinstance(raw.get("apply_resume"), dict) else {}
    if apply.get("method") != "path_a_deep_rewrite":
        return "missing"
    status = (apply.get("cursor_rewrite") or {}).get("status")
    if status == "needs_review":
        return "needs_review"
    if status != "done":
        return "missing"
    pdf = resolve_job_pdf_path(raw, require_rewrite=True)
    return "done" if pdf is not None and pdf.is_file() else "missing"


def dealbreaker_overridden(raw: dict | None) -> bool:
    return bool((raw or {}).get("dealbreaker_override"))


def set_dealbreaker_override(job_id: str, on: bool) -> None:
    """Remember that the user chose to continue past this role's dealbreakers."""
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return
        raw = dict(job.raw_payload or {})
        if on:
            raw["dealbreaker_override"] = {"at": datetime.now(timezone.utc).isoformat()}
        else:
            raw.pop("dealbreaker_override", None)
        job.raw_payload = raw


def application_ready(job: Job) -> bool:
    """A tailored resume and drafted answers exist and Qualify found no dealbreaker
    (or the user chose to continue past it)."""
    raw = job.raw_payload or {}
    if tailored_resume_state(raw) != "done":
        return False  # only the reviewed tailored resume (not the basic CV) counts
    draft = raw.get("application_draft")
    evaluation = raw.get("evaluation") if isinstance(raw.get("evaluation"), dict) else {}
    return bool(
        isinstance(draft, dict) and draft
        and evaluation and (not evaluation.get("hard_stops") or dealbreaker_overridden(raw))
    )


def sync_ready_to_apply(job_id: str) -> str | None:
    """Move a role between Discovered and Ready to apply (status reviewing) as its package changes.

    Only touches roles that have not been applied to or moved further by hand.
    Returns the new status when it changed.
    """
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None or job.status not in (JobStatus.DISCOVERED, JobStatus.REVIEWING):
            return None
        raw = dict(job.raw_payload or {})
        if application_ready(job):
            target = JobStatus.REVIEWING
        else:
            # Step back when Qualify finds a dealbreaker, or when OpenRole moved the
            # role here and its package is no longer complete (tailored resume
            # blocked or missing). A role moved by hand stays where it was put.
            evaluation = raw.get("evaluation") or {}
            hard_stop = (isinstance(evaluation, dict) and bool(evaluation.get("hard_stops"))
                         and not dealbreaker_overridden(raw))
            target = JobStatus.DISCOVERED if hard_stop or raw.get("ready_auto") else job.status
        if job.status == target:
            return None
        raw["ready_auto"] = target == JobStatus.REVIEWING
        job.raw_payload = raw
        job.status = target
        sync_kanban_column_from_job(session, job)
        return target.value
