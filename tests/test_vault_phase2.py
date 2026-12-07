"""Phase 2 vault tests: user notes, search, resume export, import."""

from __future__ import annotations

import importlib
from pathlib import Path


from openrole.vault.export import VaultExporter
from openrole.vault.search import search_vault
from openrole.vault.util import (
    USER_NOTES_END,
    USER_NOTES_START,
    extract_user_notes,
    merge_user_notes,
    wrap_user_notes_section,
)

_vault_import = importlib.import_module("openrole.vault.import")
import_from_vault = _vault_import.import_from_vault


def test_user_notes_wrap_and_extract():
    notes = "Great team culture — ask about red team scope."
    wrapped = wrap_user_notes_section(notes)
    assert USER_NOTES_START in wrapped
    assert USER_NOTES_END in wrapped
    assert extract_user_notes(wrapped) == notes


def test_merge_user_notes_preserves_on_reexport(tmp_path: Path):
    hub = tmp_path / "Hub.md"
    hub.write_text(
        "# Job\n\n"
        + wrap_user_notes_section("My private note about comp band."),
        encoding="utf-8",
    )
    new_body = "# Job\n\n**Status:** `reviewing`\n" + wrap_user_notes_section()
    merged = merge_user_notes(hub, new_body)
    assert "My private note about comp band." in merged
    assert "**Status:** `reviewing`" in merged


def test_vault_search_ranks_job_content(tmp_path: Path):
    jobs = tmp_path / "04-Jobs" / "abc12345-acme-ml-engineer"
    jobs.mkdir(parents=True)
    (jobs / "Hub.md").write_text(
        "# ML Engineer\n\nPyTorch LLM fine-tuning security research",
        encoding="utf-8",
    )
    (tmp_path / "02-Profile").mkdir(parents=True)
    (tmp_path / "02-Profile" / "Profile.md").write_text("# Profile\n\nGeneric outreach notes", encoding="utf-8")

    hits = search_vault("PyTorch LLM security", root=tmp_path, top_k=3)
    assert hits
    assert "Hub.md" in str(hits[0][0])


def test_resume_export_writes_base_and_analysis(tmp_path: Path, monkeypatch):
    from openrole.db.models import Base, Company, Job, Resume
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)

    vault = tmp_path / "vault"
    vault.mkdir()

    with Session() as session:
        company = Company(name="Acme", domain="acme.com")
        session.add(company)
        session.flush()
        job = Job(
            title="ML Engineer",
            company_id=company.id,
            description="Build ML systems",
            raw_payload={
                "resume_analyses": {
                    "ml.pdf": {
                        "resume_label": "ml.pdf",
                        "match_score": 82,
                        "summary": "Strong PyTorch alignment",
                    }
                }
            },
        )
        session.add(job)
        session.flush()
        resume = Resume(label="ml.pdf", file_path="/tmp/ml.pdf", content_text="PyTorch experience", is_default=True)
        session.add(resume)
        session.commit()

    def _fake_session_scope():
        from contextlib import contextmanager

        @contextmanager
        def _scope():
            session = Session()
            try:
                yield session
            finally:
                session.close()

        return _scope()

    from sqlalchemy import select

    def _fake_sync(session):
        return list(session.scalars(select(Resume)).all())

    monkeypatch.setattr("openrole.vault.export.session_scope", _fake_session_scope)
    monkeypatch.setattr("openrole.db.repository.sync_resumes_from_env", _fake_sync)

    exporter = VaultExporter(root=vault)
    exporter.export_resumes()

    resume_dirs = list((vault / "07-Resumes").iterdir())
    assert resume_dirs, "expected 07-Resumes/{label}/"
    label_dir = resume_dirs[0]
    base = label_dir / "base.md"
    assert base.is_file()
    assert "PyTorch" in base.read_text(encoding="utf-8")

    analyses = list((label_dir / "analyses").glob("*.md"))
    assert analyses
    assert "82" in analyses[0].read_text(encoding="utf-8")


def test_import_dry_run_skips_eval_scores(tmp_path: Path, monkeypatch):
    vault = tmp_path / "vault"
    profile_dir = vault / "02-Profile"
    profile_dir.mkdir(parents=True)
    (profile_dir / "Profile.md").write_text(
        "---\ntype: profile\n---\n\n"
        "<!-- openrole:editable -->\n"
        "Updated outreach hook for AI security roles.\n"
        "<!-- /openrole:editable -->\n",
        encoding="utf-8",
    )

    data_dir = tmp_path / "data"
    data_dir.mkdir()
    dst = data_dir / "profile.md"
    dst.write_text("# Old profile\n", encoding="utf-8")

    monkeypatch.setattr(_vault_import, "vault_root", lambda: vault)
    monkeypatch.setattr(_vault_import, "_REPO_ROOT", tmp_path)

    result = import_from_vault(dry_run=True)
    assert result.profile_written
    assert "editable section" in " ".join(result.changes).lower()
    assert dst.read_text(encoding="utf-8") == "# Old profile\n"


def test_import_rejects_eval_score_patterns(tmp_path: Path, monkeypatch):
    vault = tmp_path / "vault"
    profile_dir = vault / "02-Profile"
    profile_dir.mkdir(parents=True)
    (profile_dir / "Profile.md").write_text(
        "---\n---\n\n**Eval score:** 4.5/5\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(_vault_import, "vault_root", lambda: vault)
    monkeypatch.setattr(_vault_import, "_REPO_ROOT", tmp_path)

    result = import_from_vault(dry_run=False)
    assert not result.profile_written
    assert any("evaluation" in s.lower() for s in result.skipped)
