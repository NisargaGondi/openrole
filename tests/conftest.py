"""Shared pytest fixtures — keep unit tests off the developer's local .env."""

from __future__ import annotations

import pytest

import openrole.config as config_mod
import openrole.db.session as db_session


# Settings also reads the repo .env file directly (pydantic env_file), so without
# this the suite used the developer's real keys: unit tests made live, billed
# Tavily/Apollo/LLM calls and their results depended on what the web returned.
# Tests that need a key set it explicitly with monkeypatch.setenv.
_PAID_API_KEYS = (
    "TAVILY_API_KEY",
    "APOLLO_API_KEY",
    "FIREWORKS_API_KEY",
    "OPENAI_API_KEY",
    "NOTION_API_KEY",
)


@pytest.fixture(autouse=True)
def _isolate_env_from_dotenv(monkeypatch, tmp_path):
    """Keep every test off the developer's real data, vault and API keys.

    The repo .env points DATABASE_URL at ./data/openrole.db, so any test that did
    not set its own database wrote fixture rows ("Acme", "Role A", ...) into the
    real job tracker, and vault sync exported them into the real Obsidian vault.
    Each test now gets a throwaway SQLite file and vault directory; tests that
    need something else still override with monkeypatch.setenv.
    """
    monkeypatch.setattr(config_mod, "load_dotenv", lambda *_a, **_k: None)
    for key in _PAID_API_KEYS:
        monkeypatch.setenv(key, "")
    # His personal standing answers (work authorization, sponsorship, relocation)
    # stay unset unless a test sets them.
    for key in ("CANDIDATE_WORK_AUTHORIZED_US", "CANDIDATE_NEEDS_SPONSORSHIP", "CANDIDATE_OPEN_TO_RELOCATION",
                "CANDIDATE_SPONSORSHIP_DETAIL"):
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("DAILY_INBOX_SYNC", "false")
    monkeypatch.setenv("OPENROLE_SKIP_RECOVERY", "1")  # no restart-recovery thread against test DBs
    monkeypatch.setenv("EMPLOYER_SEARCH_PER_RUN", "0")  # no web searches from Scout runs in tests
    monkeypatch.setenv("SCOUT_AUTO_CLEAN", "false")  # tests/test_role_cleanup.py covers it
    monkeypatch.setenv("SCOUT_COMPANY_RADAR", "false")  # tests/test_company_radar.py
    monkeypatch.setenv("SCOUT_AUTO_EVALUATE", "false")  # test_evaluate_batch.py, test_job_scout.py
    monkeypatch.setenv("INBOX_AUTO_ADD_APPLICATIONS", "false")  # test_inbox_sync.py turns it on
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'test-openrole.db'}")
    monkeypatch.setenv("OBSIDIAN_VAULT_PATH", str(tmp_path / "vault"))
    monkeypatch.setenv("OBSIDIAN_VAULT_SYNC", "false")
    # Module-level data files under data/ (scout runs evicted real history: 45 of
    # the 50 retained scout-log entries were test runs).
    import openrole.agents.scout_intelligence as scout_intelligence
    import openrole.agents.star_bank as star_bank
    import openrole.scheduler.scout_log as scout_log
    import openrole.sync.sheets as sheets

    monkeypatch.setattr(scout_log, "_LOG_PATH", tmp_path / "scout_run_log.json")
    monkeypatch.setattr(scout_intelligence, "_INTEL_PATH", tmp_path / "scout_intelligence.json")
    monkeypatch.setattr(star_bank, "_STAR_BANK_PATH", tmp_path / "star_bank.json")
    import openrole.agents.company_radar as company_radar

    monkeypatch.setattr(company_radar, "_CACHE_PATH", tmp_path / "company_radar.json")
    monkeypatch.setattr(sheets, "_CSV_PATH", tmp_path / "job_tracker.csv")
    import openrole.agents.inbox_sync as inbox_sync

    monkeypatch.setattr(inbox_sync, "_state_path", lambda: tmp_path / "inbox_sync_state.json")
    import openrole.api.activity_store as activity_store

    monkeypatch.setattr(activity_store, "_PATH", tmp_path / "activity.jsonl")
    import openrole.scheduler.daily as daily

    monkeypatch.setattr(daily, "_digest_path", lambda: tmp_path / "daily_digest.json")
    monkeypatch.setattr(daily, "_lock_path", lambda: tmp_path / "daily.lock")
    monkeypatch.setattr(daily, "_notify", lambda *_a, **_k: None)  # never pop real notifications in tests
    monkeypatch.setattr(daily, "_stay_awake", lambda: None)  # no caffeinate from tests
    monkeypatch.setattr(daily, "wait_for_network", lambda *_a, **_k: True)
    monkeypatch.setattr(daily, "_RETRY_WAITS", (0, 0))
    # No DNS lookups from tests: unknown MX keeps the website domain.
    import openrole.tools.mail_domain as mail_domain

    monkeypatch.setattr(mail_domain, "has_mx", lambda _d: None)
    # No ATS board probing from tests (scout runs look up missing descriptions).
    import openrole.agents.jd_enrich as jd_enrich

    monkeypatch.setattr(jd_enrich, "_company_board", lambda _company: None)
    # No employer-board fetches from tests either.
    import openrole.agents.source_refresh as source_refresh

    monkeypatch.setattr(source_refresh, "fetch_source_posting", lambda *_a, **_k: None)
    config_mod.get_settings.cache_clear()
    db_session._engine = None
    db_session._SessionLocal = None
    yield
    config_mod.get_settings.cache_clear()
    db_session._engine = None
    db_session._SessionLocal = None
