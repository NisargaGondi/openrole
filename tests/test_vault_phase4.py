"""Phase 4 vault mega-batch tests."""

from __future__ import annotations

import json
from pathlib import Path


from openrole.vault.audit import append_import_audit
from openrole.vault.context import agent_char_budget, expand_query
from openrole.vault.health import generate_health_md
from openrole.vault.lint import lint_vault
from openrole.vault.phase4_export import Phase4Exporter
from openrole.vault.phase4_import import (
    import_contacts,
    import_followups,
    import_hub_user_notes,
    import_job_status_frontmatter,
    import_star_bank,
)
from openrole.vault.search import search_similar_jobs, _chunk_text, _wikilink_neighbors
from openrole.vault.token_budget import allocate_snippets
from openrole.vault.util import wrap_editable_block, wrap_user_notes_section


def test_agent_char_budgets():
    assert agent_char_budget("evaluate") == 14_000
    assert agent_char_budget("outreach") == 10_000
    assert agent_char_budget(None) >= 12_000


def test_expand_query_without_job():
    assert expand_query("security", job_id=None) == "security"


def test_token_budget_allocator_drops_low_scores():
    snippets = [
        ("low relevance", 0.1),
        ("high relevance detailed context", 0.9),
        ("medium", 0.5),
    ]
    out = allocate_snippets(snippets, char_budget=200)
    assert "high relevance" in out
    assert len(out) <= 200


def test_chunk_text_splits_long_documents():
    text = "word " * 500
    chunks = _chunk_text(text, chunk_size=100)
    assert len(chunks) > 1
    assert all(len(c) <= 100 for c in chunks)


def test_wikilink_neighbors_from_hub(tmp_path: Path):
    job_id = "abc12345-1111-2222-3333-444444444444"
    folder = tmp_path / "04-Jobs" / f"{job_id[:8]}-acme-engineer"
    folder.mkdir(parents=True)
    (folder / "Hub.md").write_text(
        "# Hub\n\n- [[Evaluation]]\n- [[03-Companies/acme|Acme]]\n",
        encoding="utf-8",
    )
    neighbors = _wikilink_neighbors(tmp_path, job_id)
    assert "evaluation" in str(neighbors).lower() or neighbors


def test_search_similar_jobs(tmp_path: Path):
    a = tmp_path / "04-Jobs" / "abc12345-acme-role-a"
    b = tmp_path / "04-Jobs" / "def67890-acme-role-b"
    for d in (a, b):
        d.mkdir(parents=True)
        (d / "Hub.md").write_text("# Role", encoding="utf-8")
    hits = search_similar_jobs("abc12345-0000-0000-0000-000000000000", root=tmp_path)
    assert hits


def test_import_audit_log_append(tmp_path: Path):
    from openrole.vault.paths import import_log_path

    append_import_audit(file_rel="09-People/test.md", fields=["user_notes"], root=tmp_path)
    log = import_log_path(tmp_path)
    assert log.is_file()
    line = json.loads(log.read_text(encoding="utf-8").strip())
    assert line["file"] == "09-People/test.md"
    assert "user_notes" in line["fields"]


def test_star_bank_import_whitelist(tmp_path: Path, monkeypatch):
    star = tmp_path / "02-Profile"
    star.mkdir(parents=True)
    body = (
        "# STAR Bank\n\n## Red team win\n"
        "Tags: security, ai\n"
        "**Situation:** Legacy infra\n"
        "**Action:** Built detector\n"
        "**Result:** 40% fewer incidents\n"
    )
    (star / "STAR Bank.md").write_text(f"---\ntype: star_bank\n---\n\n{body}", encoding="utf-8")
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "star_bank.json").write_text('{"stories": []}', encoding="utf-8")

    monkeypatch.setattr("openrole.vault.phase4_import._REPO_ROOT", tmp_path)
    monkeypatch.setattr("openrole.vault.phase4_import.star_bank_note_path", lambda r=None: star / "STAR Bank.md")

    count, changes = import_star_bank(dry_run=False, root=tmp_path)
    assert count >= 1
    saved = json.loads((data_dir / "star_bank.json").read_text(encoding="utf-8"))
    assert any(s.get("title") == "Red team win" for s in saved.get("stories", []))


def test_hub_user_notes_import(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    job_id = "62b09516-80ee-4dac-82f3-91f0390aa86c"
    vault = tmp_path / "vault"
    hub_dir = vault / "04-Jobs" / f"{job_id[:8]}-openai-role"
    hub_dir.mkdir(parents=True)
    (hub_dir / "Hub.md").write_text(
        f"---\njob_id: \"{job_id}\"\n---\n\n# Role\n\n{wrap_user_notes_section('My Obsidian strategy notes.')}",
        encoding="utf-8",
    )

    with Session() as session:
        co = Company(name="OpenAI", domain="openai.com")
        session.add(co)
        session.flush()
        job = Job(id=job_id, title="Role", company_id=co.id, raw_payload={})
        session.add(job)
        session.commit()

    def _scope():
        from contextlib import contextmanager

        @contextmanager
        def _s():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _s()

    monkeypatch.setattr("openrole.vault.phase4_import.session_scope", _scope)
    count, _ = import_hub_user_notes(dry_run=False, root=vault)
    assert count == 1


def test_followups_import(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    job_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    vault = tmp_path / "vault"
    pipe = vault / "05-Pipeline" / job_id
    pipe.mkdir(parents=True)
    (pipe / "Follow-ups.md").write_text(
        f"---\njob_id: \"{job_id}\"\n---\n\n# Follow-ups\n\n## Recruiter ping\n{wrap_editable_block('Edited follow-up body.')}\n",
        encoding="utf-8",
    )

    with Session() as session:
        co = Company(name="Co", domain="co.com")
        session.add(co)
        session.flush()
        session.add(Job(id=job_id, title="T", company_id=co.id, raw_payload={}))
        session.commit()

    def _scope():
        from contextlib import contextmanager

        @contextmanager
        def _s():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _s()

    monkeypatch.setattr("openrole.vault.phase4_import.session_scope", _scope)
    count, changes = import_followups(dry_run=False, root=vault)
    assert count == 1


def test_contact_notes_import(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Contact
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    cid = "cccccccc-dddd-eeee-ffff-000000000001"
    vault = tmp_path / "vault"
    people = vault / "09-People"
    people.mkdir(parents=True)
    (people / f"{cid[:8]}-jane-doe.md").write_text(
        f'---\ncontact_id: "{cid}"\n---\n\n# Jane\n\n## Outreach notes\n{wrap_editable_block("Met at conference.")}\n',
        encoding="utf-8",
    )

    with Session() as session:
        co = Company(name="Co", domain="co.com")
        session.add(co)
        session.flush()
        session.add(Contact(id=cid, company_id=co.id, full_name="Jane Doe", metadata_json={}))
        session.commit()

    def _scope():
        from contextlib import contextmanager

        @contextmanager
        def _s():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _s()

    monkeypatch.setattr("openrole.vault.phase4_import.session_scope", _scope)
    count, _ = import_contacts(dry_run=False, root=vault)
    assert count == 1


def test_job_status_import_skips_invalid(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job, JobStatus
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    job_id = "11111111-2222-3333-4444-555555555555"
    vault = tmp_path / "vault"
    hub_dir = vault / "04-Jobs" / f"{job_id[:8]}-co-role"
    hub_dir.mkdir(parents=True)
    (hub_dir / "Hub.md").write_text(
        f'---\njob_id: "{job_id}"\nstatus: "not_a_real_status"\n---\n\n# Hub',
        encoding="utf-8",
    )

    with Session() as session:
        co = Company(name="Co", domain="co.com")
        session.add(co)
        session.flush()
        session.add(Job(id=job_id, title="T", company_id=co.id, status=JobStatus.DISCOVERED, raw_payload={}))
        session.commit()

    def _scope():
        from contextlib import contextmanager

        @contextmanager
        def _s():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _s()

    monkeypatch.setattr("openrole.vault.phase4_import.session_scope", _scope)
    count, _ = import_job_status_frontmatter(dry_run=False, root=vault)
    assert count == 0


def test_job_status_import_valid_enum(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job, JobStatus
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    job_id = "22222222-3333-4444-5555-666666666666"
    vault = tmp_path / "vault"
    hub_dir = vault / "04-Jobs" / f"{job_id[:8]}-co-role"
    hub_dir.mkdir(parents=True)
    (hub_dir / "Hub.md").write_text(
        f'---\njob_id: "{job_id}"\nstatus: "applied"\nsynced_status: "discovered"\n---\n\n# Hub',
        encoding="utf-8",
    )

    with Session() as session:
        co = Company(name="Co", domain="co.com")
        session.add(co)
        session.flush()
        session.add(Job(id=job_id, title="T", company_id=co.id, status=JobStatus.DISCOVERED, raw_payload={}))
        session.commit()

    def _scope():
        from contextlib import contextmanager

        @contextmanager
        def _s():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _s()

    monkeypatch.setattr("openrole.vault.phase4_import.session_scope", _scope)
    count, _ = import_job_status_frontmatter(dry_run=False, root=vault)
    assert count == 1
    with Session() as session:
        assert session.get(Job, job_id).status == JobStatus.APPLIED


def test_job_status_import_keeps_openrole_status_for_stale_notes(tmp_path: Path, monkeypatch):
    """Old exports and notes OpenRole changed since must not revive archived or rejected roles."""
    from contextlib import contextmanager

    from openrole.db.models import Base, Company, Job, JobStatus
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    engine = create_engine(f"sqlite:///{tmp_path / 'test.db'}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    notes = {
        # Exported before synced_status existed; the role was archived later.
        "33333333-4444-5555-6666-777777777777": ('status: "discovered"', JobStatus.ARCHIVED),
        # Exported while applied; OpenRole recorded the rejection later. He changed nothing.
        "44444444-5555-6666-7777-888888888888": ('status: "applied"\nsynced_status: "applied"', JobStatus.REJECTED),
        # He marked it applied in Obsidian, but OpenRole archived it after that export: OpenRole wins.
        "55555555-6666-7777-8888-999999999999": ('status: "applied"\nsynced_status: "discovered"', JobStatus.ARCHIVED),
    }
    with Session() as session:
        co = Company(name="Co", domain="co.com")
        session.add(co)
        session.flush()
        for job_id, (fm, db_status) in notes.items():
            hub = tmp_path / "vault" / "04-Jobs" / f"{job_id[:8]}-co-role" / "Hub.md"
            hub.parent.mkdir(parents=True)
            hub.write_text(f'---\njob_id: "{job_id}"\n{fm}\n---\n\n# Hub', encoding="utf-8")
            session.add(Job(id=job_id, title="T", company_id=co.id, status=db_status, raw_payload={}))
        session.commit()

    @contextmanager
    def _scope():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr("openrole.vault.phase4_import.session_scope", _scope)
    count, changes = import_job_status_frontmatter(dry_run=False, root=tmp_path / "vault")
    assert count == 0
    assert any("Kept OpenRole's status for 2 role(s)" in c for c in changes)
    with Session() as session:
        for job_id, (_, db_status) in notes.items():
            assert session.get(Job, job_id).status == db_status


def test_lint_detects_broken_wikilink(tmp_path: Path):
    (tmp_path / "04-Jobs").mkdir(parents=True)
    (tmp_path / "04-Jobs" / "note.md").write_text("See [[missing-page]]", encoding="utf-8")
    report = lint_vault(tmp_path)
    assert report.broken_links


def test_health_md_generated(tmp_path: Path):
    (tmp_path / "99-System").mkdir(parents=True)
    (tmp_path / "99-System" / "sync-manifest.json").write_text(
        '{"version":1,"updated_at":"2026-01-01T00:00:00Z","files":{}}', encoding="utf-8"
    )
    md = generate_health_md(tmp_path)
    assert "Vault Health" in md


def test_phase4_exporter_jd_cap():
    long_jd = "x" * 10_000
    capped = Phase4Exporter.cap_jd(long_jd)
    assert len(capped) < len(long_jd)
    assert "SQLite" in capped


def test_vector_search_default_true(monkeypatch):
    monkeypatch.delenv("OBSIDIAN_VAULT_VECTOR_SEARCH", raising=False)
    from openrole.config import clear_settings_cache

    clear_settings_cache()
    from openrole.vault.embeddings import vector_search_enabled

    assert vector_search_enabled() is True


def test_phase4_export_contacts_dry(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Contact
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from openrole.vault.export import VaultExporter

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    vault = tmp_path / "vault"
    vault.mkdir()

    with Session() as session:
        co = Company(name="Acme", domain="acme.com")
        session.add(co)
        session.flush()
        c = Contact(
            id="aabbccdd-1111-2222-3333-444444444444",
            company_id=co.id,
            full_name="Pat Lee",
            title="Recruiter",
            email="pat@acme.com",
            priority_rank=1,
        )
        session.add(c)
        session.commit()

    def _scope():
        from contextlib import contextmanager

        @contextmanager
        def _s():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _s()

    monkeypatch.setattr("openrole.vault.phase4_export.session_scope", _scope)
    monkeypatch.setattr("openrole.vault.export.session_scope", _scope)

    exporter = VaultExporter(root=vault, dry_run=True)
    Phase4Exporter(exporter).export_contact_by_id("aabbccdd-1111-2222-3333-444444444444")
    assert exporter.stats.written >= 1
