"""Archive stale discovered jobs without touching pipeline statuses."""

from datetime import datetime, timedelta, timezone

import openrole.db.session as db_session
from openrole.config import clear_settings_cache
from openrole.db.models import Company, Job, JobStatus
from openrole.db.repository import archive_stale_discovered_jobs
from openrole.db.session import session_scope


def test_archive_stale_discovered_keeps_applied_and_unknown(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'stale.db'}")
    clear_settings_cache()
    db_session._engine = None
    db_session._SessionLocal = None
    from openrole.db.migrate import main as migrate

    migrate()

    now = datetime(2026, 8, 18, tzinfo=timezone.utc)
    old = now - timedelta(days=45)
    fresh = now - timedelta(days=5)

    with session_scope() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        session.add(
            Job(
                company_id=co.id,
                title="Old SWE",
                status=JobStatus.DISCOVERED,
                posted_at=old,
                source_url="https://example.com/old",
            )
        )
        session.add(
            Job(
                company_id=co.id,
                title="Applied old SWE",
                status=JobStatus.APPLIED,
                posted_at=old,
                source_url="https://example.com/applied",
            )
        )
        session.add(
            Job(
                company_id=co.id,
                title="Unknown date SWE",
                status=JobStatus.DISCOVERED,
                posted_at=None,
                source_url="https://example.com/unknown",
            )
        )
        session.add(
            Job(
                company_id=co.id,
                title="Fresh SWE",
                status=JobStatus.DISCOVERED,
                posted_at=fresh,
                source_url="https://example.com/fresh",
            )
        )
        session.flush()

    result = archive_stale_discovered_jobs(max_age_days=30, now=now)
    assert result["archived"] == 1

    with session_scope() as session:
        from sqlalchemy import select

        jobs = list(session.scalars(select(Job)))
        by_title = {j.title: j.status for j in jobs}

    assert by_title["Old SWE"] == JobStatus.ARCHIVED
    assert by_title["Applied old SWE"] == JobStatus.APPLIED
    assert by_title["Unknown date SWE"] == JobStatus.DISCOVERED
    assert by_title["Fresh SWE"] == JobStatus.DISCOVERED
