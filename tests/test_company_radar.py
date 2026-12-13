"""Company radar: startups the target list misses; boards promoted or paused by Qualify."""

from datetime import UTC, datetime

from sqlalchemy import select

from openrole.agents import company_radar
from openrole.agents.scout_filter import is_software_role
from openrole.agents.scout_rotation import select_companies_for_ats_scout
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope

NOW = datetime(2026, 12, 13, 16, tzinfo=UTC)


def test_startup_titles_are_software_roles():
    jd = "python security agents"
    assert is_software_role("Member of Technical Staff - Security", jd)
    assert is_software_role("Member of the Technical Staff, Research", jd)
    assert is_software_role("Founding Engineer", jd)
    assert is_software_role("MCP Server Engineer", jd)
    assert not is_software_role("Delivery Driver", jd)
    assert not is_software_role("Restaurant Server", jd)


def test_name_variants_match():
    norm = company_radar.normalize_company_name
    assert norm("Palantir Technologies Inc.") == norm("Palantir")
    assert norm("Amazon.com") == norm("Amazon")
    assert norm("SF Data") == "sfdata"


def test_radar_adds_boards_from_job_links_and_news(monkeypatch):
    init_db()
    with session_scope() as s:
        s.add(Company(name="Prime Intellect", metadata_json={"ashby_org": "primeintellect"}))
        s.add(Company(name="Palantir Technologies"))

    def fake_search(query, **_):
        if "site:" in query:
            return [
                {
                    "title": "Member of Technical Staff - Security @ Runlayer",
                    "url": "https://jobs.ashbyhq.com/runlayer/9228ab1a",
                },
                {
                    "title": "MTS Agents @ Prime Intellect",
                    "url": "https://jobs.ashbyhq.com/primeintellect/1",
                },
                {"title": "Embed", "url": "https://boards.greenhouse.io/embed/job_app?for=x"},
            ]
        return [
            {
                "title": "SF Data launches",
                "content": "raised seed",
                "url": "https://news.example/sf",
            }
        ]

    probed = []

    def fake_probe(names):
        probed.extend(names)
        return [
            {"key": "ashby_org", "slug": "sfdata", "jobs": 7} if n == "SF Data" else None
            for n, _ in names
        ]

    monkeypatch.setattr("openrole.tools.web_search.is_configured", lambda: True)
    monkeypatch.setattr("openrole.tools.web_search.search_web", fake_search)
    monkeypatch.setattr(
        company_radar,
        "_extract_news_companies",
        lambda rows: [
            {"company": "SF Data", "domain": "sfdata.com"},
            {"company": "Palantir", "domain": None},  # a name variant of a known company
            {"company": "Quiet Co", "domain": None},
        ],
    )
    monkeypatch.setattr(company_radar, "_probe_many", fake_probe)

    out = company_radar.find_new_companies(board_queries_per_run=1, news_queries_per_run=1, now=NOW)
    assert sorted(out["added"]) == ["Runlayer", "SF Data"]
    assert [n for n, _ in probed] == ["SF Data", "Quiet Co"]
    with session_scope() as s:
        rows = {c.name: c.metadata_json or {} for c in s.scalars(select(Company))}
        assert rows["Runlayer"]["ashby_org"] == "runlayer" and rows["Runlayer"]["group"] == "radar"
        assert rows["SF Data"]["ashby_org"] == "sfdata"
        companies = list(s.scalars(select(Company)))
        picked, _, _ = select_companies_for_ats_scout(
            companies, max_per_run=10, min_hours_between=48
        )
        assert {"Runlayer", "SF Data"} <= {c.name for c in picked}

    probed.clear()  # a name with no board is not probed again for two weeks
    company_radar.find_new_companies(board_queries_per_run=0, news_queries_per_run=1, now=NOW)
    assert probed == []


def _job(s, company, title, score, stops=()):
    s.add(
        Job(
            company_id=company.id,
            title=title,
            description="x",
            status=JobStatus.DISCOVERED,
            raw_payload={"evaluation": {"score": score, "hard_stops": list(stops)}},
        )
    )


def test_company_list_promotes_strong_employers_and_pauses_failing_boards(monkeypatch):
    init_db()
    with session_scope() as s:
        defense = Company(
            name="Defense Co", metadata_json={"greenhouse_token": "defenseco", "tier": "startup"}
        )
        mixed = Company(name="Mixed Co", metadata_json={"ashby_org": "mixed"})
        strong = Company(name="Hyphenate Inc")
        s.add_all([defense, mixed, strong])
        s.flush()
        for i in range(6):
            _job(s, defense, f"Engineer {i}", 3.6, ["Requires an active TS/SCI clearance"])
        for i in range(5):
            _job(s, mixed, f"Engineer {i}", 2.5)
        _job(s, mixed, "New Grad ML", 4.3)
        _job(s, strong, "Software Engineer (New Grad)", 4.6)

    monkeypatch.setattr(
        company_radar,
        "_probe_many",
        lambda names: [{"key": "ashby_org", "slug": "hyphenate", "jobs": 4} for _ in names],
    )
    out = company_radar.update_company_list(now=NOW)
    assert out["paused"] == ["Defense Co"]  # Mixed Co has a strong role, so it stays
    assert out["promoted"] == ["Hyphenate Inc"]
    with session_scope() as s:
        rows = {c.name: c for c in s.scalars(select(Company))}
        assert "TS/SCI" in rows["Defense Co"].metadata_json["scout_paused_reason"]
        assert rows["Hyphenate Inc"].metadata_json["ashby_org"] == "hyphenate"
        assert company_radar.is_paused(rows["Defense Co"])
        picked, _, _ = select_companies_for_ats_scout(
            list(rows.values()), max_per_run=10, min_hours_between=48
        )
        assert "Defense Co" not in {c.name for c in picked}


def test_member_of_technical_staff_is_not_a_staff_level():
    from openrole.agents.experience_fit import title_experience_floor
    from openrole.agents.fit_model import score_fit
    from openrole.schemas.job import ParsedJob

    assert title_experience_floor("Member of Technical Staff - Security") == 0
    assert title_experience_floor("Staff Software Engineer") == 5
    mts = ParsedJob(
        title="Member of Technical Staff - Research",
        company_name="SF Data",
        description="Python, PyTorch, reinforcement learning environments for frontier models.",
        locations=["San Francisco"],
        source_url="https://jobs.ashbyhq.com/sfdata/1",
    )
    fit = score_fit(mts, candidate_years=2)
    assert not fit.rejected and "level: startup title" in fit.reasons
