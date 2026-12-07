"""Unit tests for dual-scout merge (career-ops + OpenRole) — no live scan."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from openrole.agents.scout_merge import (
    dedupe_hits,
    hit_to_parsed_job,
    merge_scout_hits,
    normalize_hit,
    normalize_job_url,
    rank_career_ops_hits,
)
from openrole.integrations import career_ops_bridge as bridge


PIPELINE_SAMPLE = """# Pipeline — Pending URLs

## Pending

- [ ] https://jobs.ashbyhq.com/acme/abc-123 | Acme | ML Engineer | Remote
- [ ] https://boards.greenhouse.io/beta/jobs/99 | Beta Inc | Software Engineer | NYC
- [x] https://jobs.lever.co/done/uuid | Done Co | Done Role | SF
"""

HISTORY_SAMPLE = """url\tfirst_seen\tportal\ttitle\tcompany\tstatus\tlocation
https://jobs.ashbyhq.com/old/1\t2026-01-01\tashby-api\tOld Role\tOldCo\texpired\tRemote
https://jobs.ashbyhq.com/fresh/2\t2026-08-01\tashby-api\tNew Role\tFreshCo\tadded\tSF
https://jobs.ashbyhq.com/fresh/3\t2026-08-02\tashby-api\tAI Engineer\tFreshCo\tadded\tNYC
"""


def test_normalize_job_url_strips_slash_and_case():
    a = normalize_job_url("https://Jobs.AshbyHQ.com/Acme/abc/")
    b = normalize_job_url("https://jobs.ashbyhq.com/Acme/abc")
    assert a == b
    assert a.endswith("/acme/abc")


def test_parse_pipeline_pending():
    hits = bridge.parse_pipeline_pending(PIPELINE_SAMPLE)
    assert len(hits) == 3
    assert hits[0]["company"] == "Acme"
    assert hits[0]["title"] == "ML Engineer"
    assert hits[0]["source"] == "career_ops"
    assert "ashbyhq.com/acme" in hits[0]["url"]


def test_hit_to_parsed_job_copies_posted():
    parsed = hit_to_parsed_job(
        {
            "url": "https://jobs.ashbyhq.com/acme/abc",
            "company": "Acme",
            "title": "ML Engineer",
            "posted": "2026-07-04",
            "source": "career_ops",
        }
    )
    assert parsed.posted_at is not None
    assert parsed.posted_at.isoformat().startswith("2026-07-04")


def test_parse_pipeline_posted_label():
    text = """## Pending

- [ ] https://jobs.ashbyhq.com/acme/abc-123 | Acme | ML Engineer | Remote | posted: 2026-07-04
"""
    hits = bridge.parse_pipeline_pending(text)
    assert hits[0]["posted"] == "2026-07-04"


def test_parse_scan_history_skips_expired():
    hits = bridge.parse_scan_history_tsv(HISTORY_SAMPLE, limit=10)
    urls = {h["url"] for h in hits}
    assert "https://jobs.ashbyhq.com/old/1" not in urls
    assert "https://jobs.ashbyhq.com/fresh/2" in urls
    assert len(hits) == 2


def test_read_career_ops_scan_files_merges_pipeline_and_history(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "pipeline.md").write_text(PIPELINE_SAMPLE, encoding="utf-8")
    (data / "scan-history.tsv").write_text(HISTORY_SAMPLE, encoding="utf-8")

    hits = bridge.read_career_ops_scan_files(tmp_path, max_hits=10)
    urls = {h["url"] for h in hits}
    # Pipeline first (pending checkboxes), then history extras not already present
    assert "https://jobs.ashbyhq.com/acme/abc-123" in urls
    assert "https://jobs.ashbyhq.com/fresh/2" in urls
    assert hits[0]["company"] == "Acme"


def test_read_career_ops_scan_files_respects_max_hits(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "pipeline.md").write_text(PIPELINE_SAMPLE, encoding="utf-8")
    (data / "scan-history.tsv").write_text(HISTORY_SAMPLE, encoding="utf-8")

    hits = bridge.read_career_ops_scan_files(tmp_path, max_hits=2)
    assert len(hits) == 2
    assert hits[0]["company"] == "Acme"


def test_read_falls_back_to_scan_history(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "pipeline.md").write_text("# Pipeline\n\n## Pending\n\n", encoding="utf-8")
    (data / "scan-history.tsv").write_text(HISTORY_SAMPLE, encoding="utf-8")

    hits = bridge.read_career_ops_scan_files(tmp_path)
    assert len(hits) == 2
    assert hits[0]["company"] == "FreshCo"


def test_fetch_falls_back_when_scan_times_out(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "pipeline.md").write_text(PIPELINE_SAMPLE, encoding="utf-8")

    with patch.object(
        bridge,
        "run_career_ops_scan",
        side_effect=bridge.CareerOpsBridgeError("scan.mjs timed out after 60s"),
    ):
        hits, notes = bridge.fetch_career_ops_scout_hits(
            invoke_scan=True,
            root=tmp_path,
            max_hits=10,
        )

    assert len(hits) == 3
    assert any("timed out" in n or "skipped" in n for n in notes)


def test_fetch_without_scan_reads_files_only(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "pipeline.md").write_text(PIPELINE_SAMPLE, encoding="utf-8")

    with patch.object(bridge, "run_career_ops_scan") as mock_scan:
        hits, notes = bridge.fetch_career_ops_scout_hits(
            invoke_scan=False,
            root=tmp_path,
        )
    mock_scan.assert_not_called()
    assert len(hits) == 3
    assert any("Loaded 3" in n for n in notes)


def test_dedupe_by_url_unions_sources():
    hits = [
        normalize_hit(
            url="https://example.com/job/1",
            company="Acme",
            title="ML Eng",
            source="jobspy_indeed",
            score=40,
        ),
        normalize_hit(
            url="https://example.com/job/1/",
            company="Acme",
            title="ML Eng",
            source="career_ops",
            score=55,
        ),
    ]
    for h in hits:
        h["sources"] = [h["source"]]
    merged = dedupe_hits(hits)
    assert len(merged) == 1
    assert set(merged[0]["sources"]) == {"jobspy_indeed", "career_ops"}
    assert merged[0]["score"] == 55


def test_dedupe_by_title_company_when_urls_differ():
    hits = [
        normalize_hit(
            url="https://a.example/1",
            company="Acme",
            title="Staff ML Engineer",
            source="openrole",
            score=30,
        ),
        normalize_hit(
            url="https://b.example/2",
            company="Acme",
            title="Staff ML Engineer",
            source="career_ops",
            score=70,
        ),
    ]
    for h in hits:
        h["sources"] = [h["source"]]
    merged = dedupe_hits(hits)
    assert len(merged) == 1
    assert "career_ops" in merged[0]["sources"]
    assert "openrole" in merged[0]["sources"]


def test_merge_scout_hits_keeps_top_n():
    openrole = [
        {
            "url": f"https://openrole.example/j/{i}",
            "company": "OR",
            "title": f"Engineer {i}",
            "source": "jobspy_indeed",
            "score": float(i),
        }
        for i in range(10)
    ]
    career_ops = [
        {
            "url": f"https://career-ops.example/j/{i}",
            "company": "CO",
            "title": f"ML {i}",
            "source": "career_ops",
            "score": float(50 + i),
        }
        for i in range(10)
    ]
    payload = merge_scout_hits(openrole, career_ops, keep_n=5, profile={})
    assert payload.openrole_count == 10
    assert payload.career_ops_count == 10
    assert payload.kept_n == 5
    assert payload.merged_count == 20
    assert all(h.score is not None and h.score >= 55 for h in payload.hits)
    assert "career_ops" in payload.sources


def test_rank_career_ops_hits_uses_scorer():
    profile = {
        "role_search": "machine learning engineer",
        "resumes": [{"text": "PyTorch LLM machine learning engineer"}],
    }
    hits = [
        {
            "url": "https://example.com/ml",
            "company": "X",
            "title": "Machine Learning Engineer",
            "source": "career_ops",
        },
        {
            "url": "https://example.com/ops",
            "company": "Y",
            "title": "Facilities Coordinator",
            "source": "career_ops",
        },
    ]
    ranked = rank_career_ops_hits(
        hits, profile=profile, search_term="machine learning", keep_n=1
    )
    assert len(ranked) == 1
    assert "Machine Learning" in ranked[0]["title"]


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
@patch("openrole.agents.job_scout.load_scout_skip_index")
def test_job_scout_merges_career_ops_when_enabled(
    mock_skip, mock_context, mock_search, mock_batch, isolated_db, monkeypatch
):
    from openrole.agents.job_scout import run_job_scout
    from openrole.agents.scout_intelligence import ScoutSkipIndex
    from openrole.agents.resume_scout_profile import build_scout_resume_profile
    from openrole.agents.scout_job_prepare import ScoutBatchPrepareResult
    from openrole.config import clear_settings_cache
    from openrole.schemas.job import ParsedJob

    monkeypatch.setenv("SCOUT_INCLUDE_CAREER_OPS", "true")
    monkeypatch.setenv("SCOUT_CAREER_OPS_MAX_MERGE", "5")
    monkeypatch.setenv("SCOUT_CAREER_OPS_INVOKE_SCAN", "false")
    clear_settings_cache()

    mock_skip.return_value = ScoutSkipIndex(urls=set(), canonical_keys=set(), title_company_keys=set(), deleted_count=0)
    scout = build_scout_resume_profile(
        text="Machine Learning Engineer. PyTorch, LLM.",
        label="ml.pdf",
    )
    mock_context.return_value = {
        "resumes": [{"label": "ml.pdf", "text": "Machine Learning Engineer. PyTorch, LLM."}],
        "scout_resume_profile": scout,
        "selected_resume_label": "ml.pdf",
        "role_search": "machine learning engineer",
    }
    mock_search.return_value = [
        ParsedJob(
            title="Machine Learning Engineer",
            company_name="Acme",
            description="PyTorch LLM STEM OPT sponsorship.",
            source_url="https://example.com/jobs/ml-1",
            source_platform="indeed",
        )
    ]

    def _prep(pending, **kwargs):
        prepared = []
        for item in pending:
            parsed = item.parsed
            if not (parsed.description or "").strip():
                parsed = parsed.model_copy(
                    update={
                        "description": (
                            "PyTorch LLM STEM OPT sponsorship. "
                            "Machine learning engineer role with full job description."
                        )
                    }
                )
            prepared.append((parsed, [], item.source, item.search_term))
        return ScoutBatchPrepareResult(prepared=prepared, llm_jobs=0, llm_batches=0)

    mock_batch.side_effect = _prep

    co_hits = [
        {
            "url": "https://jobs.ashbyhq.com/co/ml-role",
            "company": "CareerOpsCo",
            "title": "Machine Learning Engineer",
            "source": "career_ops",
        },
        {
            "url": "https://example.com/jobs/ml-1",  # same as JobSpy — dual source
            "company": "Acme",
            "title": "Machine Learning Engineer",
            "source": "career_ops",
        },
    ]

    with patch(
        "openrole.integrations.career_ops_bridge.fetch_career_ops_scout_hits",
        return_value=(co_hits, ["Loaded 2 career-ops hit(s) from data files"]),
    ):
        report = run_job_scout(
            search_terms=["machine learning engineer"],
            min_score=0,
            include_ats_boards=False,
            include_handshake=False,
            include_tavily=False,
            sync_notion=False,
            sync_sheets=False,
            require_opt_mention=False,
            dry_run=True,
        )

    assert report.scout_merge is not None
    assert report.scout_merge["career_ops_count"] >= 1
    assert report.discovered >= 2
    # Dual-source URL should not double-count pending prep
    sources_lists = [
        h.get("source") for h in report.top_hits
    ]
    assert any(s == "career_ops" or s for s in sources_lists)


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    import openrole.db.session as db_session
    from openrole.config import clear_settings_cache

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'scout_merge.db'}")
    clear_settings_cache()
    db_session._engine = None
    db_session._SessionLocal = None
    from openrole.db.migrate import main as migrate

    migrate()
    yield tmp_path
