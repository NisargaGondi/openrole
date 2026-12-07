"""Phase 3 vault tests: hybrid search, bidirectional sync, watcher debounce."""

from __future__ import annotations

import importlib
import time
from pathlib import Path


from openrole.vault.search import (
    search_vault,
    search_vault_path_hints,
    search_vault_tfidf,
)
from openrole.vault.util import (
    OPENROLE_EDITABLE_START,
    extract_editable_by_heading,
    wrap_editable_block,
)
from openrole.vault.watcher import detect_vault_changes, trigger_vault_import

_vault_import = importlib.import_module("openrole.vault.import")
import_from_vault = _vault_import.import_from_vault
import_application_drafts = _vault_import.import_application_drafts
import_interview_debriefs = _vault_import.import_interview_debriefs
_parse_application_draft_note = _vault_import._parse_application_draft_note


def test_hybrid_search_falls_back_to_tfidf(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_VECTOR_SEARCH", "false")
    from openrole.config import clear_settings_cache

    clear_settings_cache()

    jobs = tmp_path / "04-Jobs" / "abc12345-acme-ml-engineer"
    jobs.mkdir(parents=True)
    (jobs / "Hub.md").write_text("# ML Engineer\n\nPyTorch LLM fine-tuning security", encoding="utf-8")

    hits = search_vault("PyTorch security", root=tmp_path, top_k=3, hybrid=False)
    assert hits
    assert "Hub.md" in str(hits[0][0])


def test_hybrid_search_path_hint_last_resort(tmp_path: Path):
    jobs = tmp_path / "04-Jobs" / "deadbeef-unrelated-folder"
    jobs.mkdir(parents=True)
    (jobs / "Notes.md").write_text("# Notes\n\nnothing relevant here", encoding="utf-8")

    tfidf = search_vault_tfidf("xyzzyplugh", root=tmp_path, top_k=3)
    assert not tfidf

    hints = search_vault_path_hints("deadbeef", root=tmp_path, job_id="deadbeef-0000-0000", top_k=3)
    assert hints
    assert "Notes.md" in str(hints[0][0])


def test_vector_search_with_hash_embeddings(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("OBSIDIAN_VAULT_VECTOR_SEARCH", "true")
    from openrole.config import clear_settings_cache

    clear_settings_cache()

    profile = tmp_path / "02-Profile"
    profile.mkdir(parents=True)
    (profile / "Profile.md").write_text("# Profile\n\nAI security red team experience", encoding="utf-8")
    jobs = tmp_path / "04-Jobs" / "abc12345-acme-role"
    jobs.mkdir(parents=True)
    (jobs / "Hub.md").write_text("# Role\n\nunrelated finance content", encoding="utf-8")

    hits = search_vault("AI security red team", root=tmp_path, top_k=2, hybrid=True)
    assert hits
    assert "Profile.md" in str(hits[0][0])


def test_application_draft_round_trip_markers():
    body = (
        "# Application Draft\n\n"
        "## Form Answers\n\n"
        "### Q: Why this role?\n"
        f"{wrap_editable_block('User-edited answer about mission fit.')}"
        "## Tone Notes\n\n"
        f"{wrap_editable_block('Concise, no buzzwords.')}"
    )
    parsed = _parse_application_draft_note(body)
    assert len(parsed["answers"]) == 1
    assert parsed["answers"][0]["answer"] == "User-edited answer about mission fit."
    assert parsed["tone_notes"] == "Concise, no buzzwords."
    assert OPENROLE_EDITABLE_START in body


def test_import_application_draft_merges_payload(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    vault = tmp_path / "vault"
    job_id = "62b09516-80ee-4dac-82f3-91f0390aa86c"
    draft_dir = vault / "05-Pipeline" / job_id
    draft_dir.mkdir(parents=True)
    (draft_dir / "Application Draft.md").write_text(
        "---\ntype: application_draft\n---\n\n"
        f"# Application Draft\n\n**Job ID:** `{job_id}`\n\n"
        "## Form Answers\n\n"
        "### Q: Why OpenAI?\n"
        f"{wrap_editable_block('Edited in Obsidian — authentic motivation.')}\n",
        encoding="utf-8",
    )

    with Session() as session:
        company = Company(name="OpenAI", domain="openai.com")
        session.add(company)
        session.flush()
        job = Job(
            id=job_id,
            title="Security Researcher",
            company_id=company.id,
            raw_payload={
                "application_draft": {
                    "answers": [{"question": "Why OpenAI?", "answer": "Auto draft."}],
                    "tone_notes": "",
                }
            },
        )
        session.add(job)
        session.commit()

    def _fake_session_scope():
        from contextlib import contextmanager

        @contextmanager
        def _scope():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _scope()

    monkeypatch.setattr(_vault_import, "vault_root", lambda: vault)
    monkeypatch.setattr(_vault_import, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(_vault_import, "session_scope", _fake_session_scope)

    count, changes = import_application_drafts(dry_run=False, root=vault, job_id=job_id)
    assert count == 1
    assert any("Merged application draft" in c for c in changes)

    with Session() as session:
        job = session.get(Job, job_id)
        draft = job.raw_payload["application_draft"]
        assert draft["answers"][0]["answer"] == "Edited in Obsidian — authentic motivation."


def test_interview_debrief_import(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job
    from openrole.vault.paths import job_dir
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    vault = tmp_path / "vault"
    job_id = "62b09516-80ee-4dac-82f3-91f0390aa86c"
    company = "OpenAI"
    title = "Security Researcher"
    job_folder = job_dir(job_id, company, title, vault)
    job_folder.mkdir(parents=True)
    debrief_text = "Round 1: recruiter focused on agentic threat models. I asked about red team scope."
    prep_body = (
        "# Interview Prep\n\n## Process Overview\n\nTwo rounds.\n\n"
        "## Interview Debrief\n\n"
        f"{wrap_editable_block(debrief_text)}"
    )
    (job_folder / "Interview Prep.md").write_text(prep_body, encoding="utf-8")

    with Session() as session:
        company = Company(name="OpenAI", domain="openai.com")
        session.add(company)
        session.flush()
        job = Job(
            id=job_id,
            title=title,
            company_id=company.id,
            raw_payload={"interview_prep": {"markdown": "## Process Overview\n\nTwo rounds."}},
        )
        session.add(job)
        session.commit()

    def _fake_session_scope():
        from contextlib import contextmanager

        @contextmanager
        def _scope():
            s = Session()
            try:
                yield s
            finally:
                s.close()

        return _scope()

    monkeypatch.setattr(_vault_import, "vault_root", lambda: vault)
    monkeypatch.setattr(_vault_import, "_REPO_ROOT", tmp_path)
    monkeypatch.setattr(_vault_import, "session_scope", _fake_session_scope)
    monkeypatch.setattr(_vault_import, "career_ops_root", lambda: None)

    count, changes = import_interview_debriefs(dry_run=False, root=vault, job_id=job_id)
    assert count == 1

    with Session() as session:
        job = session.get(Job, job_id)
        prep = job.raw_payload["interview_prep"]
        assert debrief_text in prep["debrief_notes"]

    out_file = tmp_path / "data" / "interview_prep" / f"{job_id}.md"
    assert out_file.is_file()
    assert debrief_text in out_file.read_text(encoding="utf-8")


def test_watcher_debounce_logic(tmp_path: Path, monkeypatch):
    profile = tmp_path / "02-Profile"
    profile.mkdir(parents=True)
    profile_file = profile / "Profile.md"
    profile_file.write_text("# Profile\n\nv1", encoding="utf-8")

    detect_vault_changes(tmp_path)

    imported: list[bool] = []

    def _fake_import(**kwargs):
        imported.append(kwargs.get("dry_run", True))
        return _vault_import.ImportResult(dry_run=kwargs.get("dry_run", True))

    monkeypatch.setattr("openrole.vault.watcher.import_from_vault", _fake_import)
    monkeypatch.setattr("openrole.vault.watcher.vault_watch_enabled", lambda: True)
    monkeypatch.setattr("openrole.vault.watcher._DEBOUNCE_SECONDS", 0.05)

    profile_file.write_text("# Profile\n\nv2 edited", encoding="utf-8")
    assert detect_vault_changes(tmp_path) is True

    trigger_vault_import(debounce=True, dry_run=True)
    time.sleep(0.02)
    assert not imported

    time.sleep(0.08)
    assert imported

    trigger_vault_import(debounce=False, dry_run=True)
    time.sleep(0.05)
    assert len(imported) >= 2


def test_extract_editable_by_heading():
    text = "## Interview Debrief\n\n" + wrap_editable_block("My debrief notes.")
    assert extract_editable_by_heading(text, "Interview Debrief") == "My debrief notes."
