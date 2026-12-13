"""Tests for Job Scout agent (mocked discovery)."""

import pytest
from unittest.mock import patch

import openrole.db.session as db_session
from openrole.agents.job_scout import run_job_scout
from openrole.agents.scout_intelligence import ScoutSkipIndex
from openrole.agents.resume_scout_profile import build_scout_resume_profile
from openrole.config import clear_settings_cache
from openrole.schemas.job import ParsedJob


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'scout.db'}")
    # Don't pull live career-ops pipeline into unit tests unless a test opts in.
    monkeypatch.setenv("SCOUT_INCLUDE_CAREER_OPS", "false")
    clear_settings_cache()
    db_session._engine = None
    db_session._SessionLocal = None
    from openrole.db.migrate import main as migrate

    migrate()
    yield tmp_path


def _scout_profile(text: str, label: str = "ml.pdf") -> dict:
    scout = build_scout_resume_profile(text=text, label=label)
    return {
        "resumes": [{"label": label, "text": text}],
        "scout_resume_profile": scout,
        "selected_resume_label": label,
        "role_search": "machine learning engineer",
    }


def _sample_job(title: str = "ML Engineer", desc: str | None = None) -> ParsedJob:
    description = desc or (
        "PyTorch machine learning and LLM inference. "
        "STEM OPT and visa sponsorship available for F-1 students."
    )
    return ParsedJob(
        title=title,
        company_name="Acme",
        description=description,
        source_url=f"https://example.com/jobs/{title.replace(' ', '-').lower()}",
        source_platform="indeed",
    )


from openrole.agents.scout_job_prepare import ScoutBatchPrepareResult


def _mock_batch_prepare(pending, **kwargs):
    prepared = [
        (item.parsed, [], item.source, item.search_term) for item in pending
    ]
    return ScoutBatchPrepareResult(prepared=prepared, llm_jobs=0, llm_batches=0)


def _indeed_only(mock):
    """JobSpy runs one call per (term, site); return the canned rows for Indeed only."""
    rows = mock.return_value
    mock.side_effect = lambda **kw: list(rows) if tuple(kw.get("sites") or ()) == ("indeed",) else []
    return mock


def _indeed_only_fn(fn):
    return lambda **kw: fn(**kw) if tuple(kw.get("sites") or ()) == ("indeed",) else []


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
@patch("openrole.agents.job_scout.load_scout_skip_index")
def test_scout_skips_known_urls(mock_skip, mock_context, mock_search, mock_batch, isolated_db):
    mock_batch.side_effect = _mock_batch_prepare
    mock_skip.return_value = ScoutSkipIndex(
        urls={"https://example.com/jobs/machine-learning-engineer"},
        canonical_keys=set(),
        title_company_keys=set(),
        deleted_count=0,
    )
    mock_context.return_value = _scout_profile(
        "Machine Learning Engineer. PyTorch, deep learning, NLP, LLM."
    )
    mock_search.return_value = [
        _sample_job("Machine Learning Engineer"),
    ]

    _indeed_only(mock_search)
    report = run_job_scout(
        search_terms=["machine learning engineer"],
        min_score=0,
        include_ats_boards=False,
        include_handshake=False,
        include_tavily=False,
        include_career_ops=False,
        sync_notion=False,
        sync_sheets=False,
        require_opt_mention=False,
    )
    assert report.skipped_already_seen == 1
    assert report.ingested_new == 0


def test_known_hits_leave_room_and_need_distinct_posting_ids(monkeypatch, isolated_db):
    from openrole.db.models import Job
    from openrole.db.repository import save_parsed_job
    from openrole.db.session import session_scope

    def posting(job_key: str) -> ParsedJob:
        return _sample_job("Machine Learning Engineer").model_copy(
            update={"source_url": f"https://www.indeed.com/viewjob?jk={job_key}"}
        )

    known, first, second = (posting(key) for key in ("abc123", "abc456", "abc789"))
    saved, _ = save_parsed_job(known)
    repeated = known.model_copy(update={"source_url": known.source_url + "&from=share"})
    updated_requirements = "<h2>Requirements</h2><p>3+ years of engineering experience.</p>"
    resighted = known.model_copy(update={"raw_payload": {"source_job_description": updated_requirements}})
    monkeypatch.setattr(
        "openrole.agents.job_scout.load_scout_context",
        lambda **_: _scout_profile("Machine Learning Engineer. PyTorch, LLM."),
    )
    monkeypatch.setattr(
        "openrole.agents.job_scout.jobspy_client.search_jobs_bounded",
        _indeed_only_fn(lambda **_: [repeated] * 30 + [resighted, first, first, second]),
    )
    monkeypatch.setattr(
        "openrole.agents.job_scout.batch_prepare_scout_jobs", _mock_batch_prepare
    )

    report = run_job_scout(
        search_terms=["machine learning engineer"], results_per_term=2, min_score=0,
        include_ats_boards=False, include_career_sites=False, include_handshake=False,
        include_tavily=False, sync_notion=False, sync_sheets=False, require_opt_mention=False,
    )

    assert report.discovered == 34
    assert report.discovery_budget_used == 2
    assert report.skipped_already_seen == 32
    assert report.ingested_new == 2
    assert {row["url"] for row in report.top_hits} == {first.source_url, second.source_url}
    assert len({saved.id, *(row["job_id"] for row in report.top_hits)}) == 3
    with session_scope() as session:
        raw = session.get(Job, saved.id).raw_payload
        assert raw["source_job_description"] == updated_requirements
        assert raw["scout"]["last_seen_at"]


def test_scheduled_dry_run_skips_tracker_writes_and_autopilot(monkeypatch, isolated_db):
    from unittest.mock import Mock

    from openrole.config import get_settings
    from openrole.db.models import Company
    from openrole.db.session import session_scope
    from openrole.scheduler import runner

    with session_scope() as session:
        company = Company(name="Orbit Sensors", metadata_json={"greenhouse_token": "orbit"})
        session.add(company)
        session.flush()
        company_id = company.id

    archive = Mock()
    log = Mock()
    autopilot = Mock()
    monkeypatch.setenv("AUTOPILOT_AFTER_SCOUT", "true")
    get_settings.cache_clear()
    monkeypatch.setattr("openrole.agents.job_scout.archive_stale_discovered_jobs", archive)
    monkeypatch.setattr("openrole.scheduler.scout_log.append_scout_run", log)
    monkeypatch.setattr(runner, "run_autopilot_blocking", autopilot)
    monkeypatch.setattr(
        "openrole.agents.job_scout.discover_from_company_metadata",
        Mock(return_value=[]),
    )

    report = runner.run_scheduled_scout(
        search_terms=["machine learning engineer"], sites=(), dry_run=True,
        include_ats_boards=True, include_handshake=False, include_tavily=False,
        sync_notion=False, sync_sheets=False,
    )

    assert report["companies_scouted_ats"] == 1
    archive.assert_not_called()
    log.assert_not_called()
    autopilot.assert_not_called()
    with session_scope() as session:
        assert session.get(Company, company_id).metadata_json == {"greenhouse_token": "orbit"}


def test_jobspy_timeout_skips_only_that_term(monkeypatch, isolated_db):
    """A slow term is skipped; the other terms still run (they used to be abandoned)."""
    from unittest.mock import Mock

    def fake(search_term, sites=(), **_kwargs):
        if tuple(sites) == ("linkedin",):
            return None  # LinkedIn stalls; Indeed results for the same term must survive
        if search_term == "machine learning engineer":
            return None  # timed out
        return [_sample_job(f"Machine Learning Engineer ({search_term})")]

    bounded = Mock(side_effect=fake)
    monkeypatch.setattr("openrole.agents.job_scout.jobspy_client.search_jobs_bounded", bounded)
    monkeypatch.setattr("openrole.agents.job_scout.load_scout_context", lambda **_: {})
    monkeypatch.setattr("openrole.agents.job_scout.batch_prepare_scout_jobs", _mock_batch_prepare)

    report = run_job_scout(
        search_terms=["ml engineer", "machine learning engineer", "AI engineer"], min_score=0,
        include_ats_boards=False, include_career_sites=False, include_handshake=False,
        include_tavily=False, sync_notion=False, sync_sheets=False, dry_run=True,
    )

    assert bounded.call_count == 6  # 3 terms x (Indeed, LinkedIn)
    assert all(call.kwargs.get("fetch_descriptions") is False for call in bounded.call_args_list)
    assert report.ingested_new == 2
    assert any("timed out" in error for error in report.errors)


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
def test_scout_ingests_above_threshold(mock_context, mock_search, mock_batch, isolated_db):
    mock_batch.side_effect = _mock_batch_prepare
    mock_context.return_value = _scout_profile(
        "Machine Learning Engineer. PyTorch, deep learning, NLP, LLM."
    )
    mock_search.return_value = [
        _sample_job("Machine Learning Engineer"),
        _sample_job(
            "Manager, Wealth Operations",
            "Operations role. STEM OPT.",
        ),
    ]

    _indeed_only(mock_search)
    report = run_job_scout(
        search_terms=["machine learning engineer"],
        min_score=30,
        include_ats_boards=False,
        include_handshake=False,
        include_tavily=False,
        sync_notion=False,
        sync_sheets=False,
        require_opt_mention=False,
    )

    assert report.discovered == 2
    assert report.skipped_not_software + report.skipped_role_mismatch >= 1
    assert report.ingested_new + report.updated_existing >= 1
    assert report.top_hits


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
def test_scout_syncs_csv_with_detached_jobs(mock_context, mock_search, mock_batch, isolated_db):
    mock_batch.side_effect = _mock_batch_prepare
    mock_context.return_value = _scout_profile(
        "Machine Learning Engineer. PyTorch, deep learning, NLP."
    )
    mock_search.return_value = [_sample_job("Machine Learning Engineer")]

    _indeed_only(mock_search)
    report = run_job_scout(
        search_terms=["machine learning engineer"],
        min_score=0,
        include_ats_boards=False,
        include_handshake=False,
        include_tavily=False,
        sync_notion=False,
        sync_sheets=True,
        require_opt_mention=False,
    )
    assert report.sheets_synced == 1
    assert report.ingested_new + report.updated_existing == 1


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
def test_scout_dry_run_no_persist(mock_context, mock_search, mock_batch, isolated_db):
    mock_batch.side_effect = _mock_batch_prepare
    mock_context.return_value = _scout_profile("Software Engineer. Python, Kubernetes, backend.")
    mock_search.return_value = [
        _sample_job("Software Engineer", "Python Kubernetes distributed systems. STEM OPT.")
    ]

    _indeed_only(mock_search)
    report = run_job_scout(
        search_terms=["software engineer"],
        min_score=0,
        include_ats_boards=False,
        include_handshake=False,
        include_tavily=False,
        sync_notion=False,
        sync_sheets=False,
        dry_run=True,
        require_opt_mention=False,
    )
    assert report.ingested_new == 1
    assert report.top_hits[0]["job_id"] is None


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.tavily_job_discovery.discover_jobs_via_tavily")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
@patch("openrole.agents.job_scout.load_scout_skip_index")
@patch("openrole.tools.web_search.is_configured", return_value=True)
def test_scout_includes_tavily_hits(
    _mock_tavily_cfg,
    mock_skip,
    mock_context,
    mock_search,
    mock_tavily,
    mock_batch,
    isolated_db,
):
    mock_batch.side_effect = _mock_batch_prepare
    from openrole.agents.tavily_job_discovery import TavilyJobHit

    mock_skip.return_value = ScoutSkipIndex(urls=set(), canonical_keys=set(), title_company_keys=set(), deleted_count=0)
    mock_context.return_value = _scout_profile(
        "Machine Learning Engineer. PyTorch, deep learning, NLP, LLM."
    )
    mock_search.return_value = []
    mock_tavily.return_value = (
        [
            TavilyJobHit(
                parsed=_sample_job("ML Engineer — Tavily"),
                source="tavily_ats_boards",
                search_term="machine learning engineer",
                query_type="ats_boards",
            )
        ],
        ["Tavily jobs [ats_boards]: +1"],
    )

    _indeed_only(mock_search)
    report = run_job_scout(
        search_terms=["machine learning engineer"],
        min_score=30,
        include_ats_boards=False,
        include_handshake=False,
        include_tavily=True,
        sync_notion=False,
        sync_sheets=False,
        require_opt_mention=False,
    )
    assert report.companies_scouted_tavily >= 0
    assert report.discovered >= 1
    assert any(h.get("source", "").startswith("tavily") for h in report.top_hits)


@patch("openrole.agents.job_scout.batch_prepare_scout_jobs")
@patch("openrole.agents.job_scout.jobspy_client.search_jobs_bounded")
@patch("openrole.agents.job_scout.load_scout_context")
def test_scout_skips_stale_before_llm(mock_context, mock_search, mock_batch, isolated_db):
    from datetime import datetime, timedelta, timezone

    mock_batch.side_effect = _mock_batch_prepare
    mock_context.return_value = _scout_profile(
        "Machine Learning Engineer. PyTorch, deep learning, NLP, LLM."
    )
    stale = _sample_job("Machine Learning Engineer")
    stale.posted_at = datetime.now(timezone.utc) - timedelta(days=45)
    mock_search.return_value = [stale]

    _indeed_only(mock_search)
    report = run_job_scout(
        search_terms=["machine learning engineer"],
        min_score=0,
        include_ats_boards=False,
        include_handshake=False,
        include_tavily=False,
        include_career_ops=False,
        sync_notion=False,
        sync_sheets=False,
        require_opt_mention=False,
        max_age_days=30,
    )
    mock_batch.assert_not_called()
    assert report.skipped_stale == 1
    assert report.ingested_new == 0


def test_same_role_posted_per_location_becomes_one_job(monkeypatch, isolated_db):
    def posting(job_key: str, city: str) -> ParsedJob:
        return _sample_job("Machine Learning Engineer").model_copy(
            update={
                "source_url": f"https://www.indeed.com/viewjob?jk={job_key}",
                "locations": [city],
            }
        )

    nyc, seattle, nyc_again = posting("k1", "New York, NY"), posting("k2", "Seattle, WA"), posting("k3", "New York, NY")
    monkeypatch.setattr(
        "openrole.agents.job_scout.load_scout_context",
        lambda **_: _scout_profile("Machine Learning Engineer. PyTorch, LLM."),
    )
    monkeypatch.setattr(
        "openrole.agents.job_scout.jobspy_client.search_jobs_bounded",
        _indeed_only_fn(lambda **_: [nyc, seattle, nyc_again]),
    )
    monkeypatch.setattr("openrole.agents.job_scout.batch_prepare_scout_jobs", _mock_batch_prepare)

    report = run_job_scout(
        search_terms=["machine learning engineer"], results_per_term=5, min_score=0,
        include_ats_boards=False, include_career_sites=False, include_handshake=False,
        include_tavily=False, sync_notion=False, sync_sheets=False, require_opt_mention=False,
    )

    # Seattle merged into the NYC job; the second NYC posting is a distinct posting.
    assert report.ingested_new == 2
    from openrole.db.models import Job
    from openrole.db.session import session_scope

    with session_scope() as session:
        locations = [set(session.get(Job, row["job_id"]).locations or []) for row in report.top_hits]
    assert {"New York, NY", "Seattle, WA"} in locations


def test_linkedin_mirror_and_ats_posting_merge_into_one_job(isolated_db):
    from openrole.db.repository import save_parsed_job
    from openrole.schemas.job import ParsedJob

    jd = " ".join(f"word{i} robotics perception simulation" for i in range(80))
    mirror = ParsedJob(
        company_name="Applied Intuition", title="Research Engineer - New Grad (2027)",
        description=jd, source_url="https://www.linkedin.com/jobs/view/4453756652",
        apply_url="https://www.linkedin.com/jobs/view/4453756652", locations=["Sunnyvale, CA"],
    )
    direct = mirror.model_copy(update={
        "source_url": "https://jobs.ashbyhq.com/applied/45fc41cd",
        "apply_url": "https://jobs.ashbyhq.com/applied/45fc41cd",
    })
    other_team = mirror.model_copy(update={
        "source_url": "https://jobs.ashbyhq.com/applied/99999999",
        "apply_url": "https://jobs.ashbyhq.com/applied/99999999",
        "description": " ".join(f"tok{i} payments ledger billing" for i in range(80)),
    })
    first, _ = save_parsed_job(mirror)
    second, _ = save_parsed_job(direct)
    third, _ = save_parsed_job(other_team)
    assert second.id == first.id
    assert second.apply_url == "https://jobs.ashbyhq.com/applied/45fc41cd"
    assert third.id != first.id


def test_scout_skips_roles_already_applied_to(monkeypatch, isolated_db):
    from openrole.db.models import Job, JobStatus
    from openrole.db.repository import save_parsed_job
    from openrole.db.session import session_scope

    applied = _sample_job("Software Engineer - New Grad").model_copy(
        update={"source_url": "https://job-boards.greenhouse.io/acme/jobs/1"}
    )
    saved, _ = save_parsed_job(applied)
    with session_scope() as session:
        session.get(Job, saved.id).status = JobStatus.APPLIED
    repost = applied.model_copy(update={"source_url": "https://job-boards.greenhouse.io/acme/jobs/2"})
    monkeypatch.setattr("openrole.agents.job_scout.load_scout_context", lambda **_: {})
    monkeypatch.setattr(
        "openrole.agents.job_scout.jobspy_client.search_jobs_bounded", _indeed_only_fn(lambda **_: [repost])
    )
    monkeypatch.setattr("openrole.agents.job_scout.batch_prepare_scout_jobs", _mock_batch_prepare)

    report = run_job_scout(
        search_terms=["software engineer"], min_score=0, include_ats_boards=False,
        include_career_sites=False, include_handshake=False, include_tavily=False,
        sync_notion=False, sync_sheets=False, require_opt_mention=False,
    )
    assert report.skipped_already_applied == 1
    assert report.ingested_new == 0


def test_handshake_startup_failure_keeps_other_sources_results(monkeypatch, isolated_db):
    from contextlib import contextmanager
    from openrole.agents import job_scout
    from openrole.scrapers import daemon_manager, handshake_client

    @contextmanager
    def startup_failure(*_names):
        raise RuntimeError('Handshake daemon did not become ready')
        yield

    monkeypatch.setattr(daemon_manager, 'managed_daemons', startup_failure)
    monkeypatch.setattr(handshake_client, 'handshake_ready', lambda: True)
    monkeypatch.setattr(job_scout, 'load_scout_context', lambda **kw: _scout_profile('Machine learning and PyTorch'))
    monkeypatch.setattr(job_scout, 'batch_prepare_scout_jobs', _mock_batch_prepare)
    monkeypatch.setattr(job_scout.jobspy_client, 'search_jobs_bounded', lambda **kw: [_sample_job()])
    report = run_job_scout(
        search_terms=['machine learning engineer'], sites=('indeed',), min_score=0,
        include_ats_boards=False, include_tavily=False, include_handshake=True,
        include_career_ops=False, sync_notion=False, sync_sheets=False, require_opt_mention=False,
    )
    assert report.ingested_new == 1
    assert any('Handshake unavailable' in error for error in report.errors)


def test_scout_gives_its_new_roles_a_qualify_score_when_enabled(monkeypatch, isolated_db):
    from openrole.agents import job_evaluate

    scored = []

    def fake_evaluate(job_id):
        scored.append(job_id)
        return {"score": 4.1, "hard_stops": []}

    def posting(job_key: str) -> ParsedJob:
        return _sample_job("Machine Learning Engineer").model_copy(
            update={"source_url": f"https://www.indeed.com/viewjob?jk={job_key}"}
        )

    batches = iter([
        [posting("q1"), posting("q2")],
        [posting("q1"), posting("q2")],
        [posting("q3"), posting("q4")],
    ])
    monkeypatch.setattr(job_evaluate, "evaluate_job", fake_evaluate)
    monkeypatch.setattr(
        "openrole.agents.job_scout.load_scout_context",
        lambda **_: _scout_profile("Machine Learning Engineer. PyTorch, LLM."),
    )
    current = {"rows": []}
    monkeypatch.setattr(
        "openrole.agents.job_scout.jobspy_client.search_jobs_bounded",
        _indeed_only_fn(lambda **_: list(current["rows"])),
    )
    monkeypatch.setattr("openrole.agents.job_scout.batch_prepare_scout_jobs", _mock_batch_prepare)
    kwargs = dict(
        search_terms=["machine learning engineer"], min_score=0, include_ats_boards=False,
        include_career_sites=False, include_handshake=False, include_tavily=False,
        sync_notion=False, sync_sheets=False, require_opt_mention=False,
    )

    current["rows"] = next(batches)
    run_job_scout(**kwargs, dry_run=True)
    assert scored == []  # a dry run saves and scores nothing

    current["rows"] = next(batches)
    report = run_job_scout(**kwargs)  # SCOUT_AUTO_EVALUATE is off in tests
    assert report.ingested_new == 2 and report.evaluated == 0 and scored == []

    monkeypatch.setenv("SCOUT_AUTO_EVALUATE", "true")
    clear_settings_cache()
    current["rows"] = next(batches)
    progress = []
    report = run_job_scout(**kwargs, on_progress=progress.append)
    assert report.ingested_new == 2
    assert len(scored) == 2 and report.evaluated == 2  # both postings, not one per title
    assert "Qualify: scored 2 new role(s), 2 at 4.0+, 0 with a dealbreaker" in progress
