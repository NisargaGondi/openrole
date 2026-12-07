"""Tests for cross-job contact linking at the same company."""

import openrole.db.session as db_session
from openrole.config import get_settings
from sqlalchemy import select

from openrole.db.models import Company, Contact, Job, JobStatus
from openrole.db.repository import (
    backfill_contact_job_links,
    get_contact_shared_jobs,
    list_contacts_for_job,
    save_discovered_contacts,
)
from openrole.db.session import init_db, session_scope
from openrole.schemas.contact import DiscoveredContact
from openrole.util.contact_jobs import contact_job_ids, contact_linked_to_job, link_contact_to_job_metadata
from openrole.util.contact_match import contacts_are_same_person


def _setup():
    db_session._engine = None
    db_session._SessionLocal = None
    get_settings.cache_clear()
    init_db()


def test_link_contact_to_job_metadata_accumulates_roles():
    meta = link_contact_to_job_metadata({"source_job_id": "job-a"}, "job-b", discovery_run_id="run-1")
    assert set(contact_job_ids(meta)) == {"job-a", "job-b"}
    assert meta["source_job_id"] == "job-b"
    assert meta["job_discovery_runs"]["job-b"] == "run-1"


def test_contacts_are_same_person_by_name():
    left = {"full_name": "Morgan Hale", "metadata_json": {}}
    right = {"full_name": "Morgan Hale", "metadata_json": {}}
    assert contacts_are_same_person(left, right)


def test_save_discovered_contacts_links_same_person_across_jobs():
    _setup()
    with session_scope() as session:
        co = Company(name="Google", domain="google.com")
        session.add(co)
        session.flush()
        job_a = Job(company_id=co.id, title="SWE ML", status=JobStatus.DISCOVERED)
        job_b = Job(company_id=co.id, title="SWE Infra", status=JobStatus.DISCOVERED)
        session.add_all([job_a, job_b])
        session.flush()

        c1 = DiscoveredContact(full_name="Morgan Hale", title="Director, ML")
        save_discovered_contacts(session, company_id=co.id, contacts=[c1], source_job_id=job_a.id)

        c2 = DiscoveredContact(full_name="Morgan Hale", title="Director, ML")
        saved = save_discovered_contacts(
            session, company_id=co.id, contacts=[c2], source_job_id=job_b.id
        )
        session.commit()

        assert len(saved) == 1
        meta = saved[0].metadata_json or {}
        assert contact_linked_to_job(meta, job_a.id)
        assert contact_linked_to_job(meta, job_b.id)

        all_rows = session.scalars(select(Contact).where(Contact.company_id == co.id)).all()
        assert len(all_rows) == 1

        for_a = list_contacts_for_job(session, company_id=co.id, source_job_id=job_a.id)
        for_b = list_contacts_for_job(session, company_id=co.id, source_job_id=job_b.id)
        assert len(for_a) == 1
        assert len(for_b) == 1
        assert for_a[0].id == for_b[0].id

        shared = get_contact_shared_jobs(session, for_b[0], current_job_id=job_b.id)
        assert len(shared) == 1
        assert shared[0]["id"] == job_a.id
        assert shared[0]["title"] == "SWE ML"


def test_get_contact_shared_jobs_detects_duplicate_rows():
    """Legacy duplicate rows (pre-linking) still surface shared roles in the UI."""
    _setup()
    with session_scope() as session:
        co = Company(name="Anthropic", domain="anthropic.com")
        session.add(co)
        session.flush()
        job_a = Job(company_id=co.id, title="Cybersecurity RL", status=JobStatus.DISCOVERED)
        job_b = Job(company_id=co.id, title="Interpretability", status=JobStatus.DISCOVERED)
        session.add_all([job_a, job_b])
        session.flush()

        session.add_all(
            [
                Contact(
                    company_id=co.id,
                    full_name="Nolan Chi-Ming Chen",
                    title="Research Scientist",
                    metadata_json={"source_job_id": job_a.id},
                ),
                Contact(
                    company_id=co.id,
                    full_name="Nolan Chi-Ming Chen",
                    title="Research Scientist",
                    metadata_json={"source_job_id": job_b.id},
                ),
            ]
        )
        session.commit()

        rows = session.scalars(select(Contact).where(Contact.company_id == co.id)).all()
        assert len(rows) == 2
        for row in rows:
            shared = get_contact_shared_jobs(
                session,
                row,
                current_job_id=row.metadata_json["source_job_id"],
            )
            assert len(shared) == 1


def test_backfill_contact_job_links():
    _setup()
    with session_scope() as session:
        co = Company(name="Anthropic", domain="anthropic.com")
        session.add(co)
        session.flush()
        job_a = Job(company_id=co.id, title="Role A", status=JobStatus.DISCOVERED)
        job_b = Job(company_id=co.id, title="Role B", status=JobStatus.DISCOVERED)
        session.add_all([job_a, job_b])
        session.flush()

        session.add_all(
            [
                Contact(
                    company_id=co.id,
                    full_name="Nolan Chi-Ming Chen",
                    metadata_json={"source_job_id": job_a.id},
                ),
                Contact(
                    company_id=co.id,
                    full_name="Nolan Chi-Ming Chen",
                    metadata_json={"source_job_id": job_b.id},
                ),
            ]
        )
        session.commit()

        with session_scope() as session2:
            result = backfill_contact_job_links(session2)
            session2.commit()
            assert result["duplicate_clusters"] >= 1
            rows = session2.scalars(select(Contact).where(Contact.company_id == co.id)).all()
            for row in rows:
                assert len(contact_job_ids(row.metadata_json or {})) >= 2


def test_list_contacts_for_job_dedupes_same_person():
    _setup()
    with session_scope() as session:
        co = Company(name="Anthropic", domain="anthropic.com")
        session.add(co)
        session.flush()
        job = Job(company_id=co.id, title="Cybersecurity RL", status=JobStatus.DISCOVERED)
        session.add(job)
        session.flush()

        for email in ("nolan@anthropic.com", "nolan.chen@anthropic.com", None):
            session.add(
                Contact(
                    company_id=co.id,
                    full_name="Nolan Chi-Ming Chen",
                    title="Research Scientist",
                    email=email,
                    metadata_json={
                        "source_job_id": job.id,
                        "source_job_ids": [job.id],
                    },
                )
            )
        session.commit()

        listed = list_contacts_for_job(session, company_id=co.id, source_job_id=job.id)
        assert len(listed) == 1
        assert listed[0].full_name == "Nolan Chi-Ming Chen"
        assert listed[0].email in ("nolan@anthropic.com", "nolan.chen@anthropic.com")


def test_list_contacts_for_job_scoped():
    _setup()
    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        c1 = DiscoveredContact(full_name="Pat", metadata_json={"source_job_id": "job-a"})
        c2 = DiscoveredContact(full_name="Sam", metadata_json={"source_job_id": "job-b"})
        save_discovered_contacts(session, company_id=co.id, contacts=[c1], source_job_id="job-a")
        save_discovered_contacts(session, company_id=co.id, contacts=[c2], source_job_id="job-b")
        session.commit()
        scoped = list_contacts_for_job(session, company_id=co.id, source_job_id="job-a")
        assert len(scoped) == 1
        assert scoped[0].full_name == "Pat"
