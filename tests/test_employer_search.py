"""Job-board copies (Handshake placeholders, LinkedIn copies) get the employer's own posting."""

from __future__ import annotations

from types import SimpleNamespace

from openrole.agents import source_refresh as sr
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope

_TITLE = "Machine Learning Engineer Graduate (TikTok Trust and Safety) - 2027 Start"
_PAGE = "Responsibilities: build models that keep people safe. " + "Python, PyTorch and large-scale data. " * 40


def _company(name="TikTok", domain="tiktok.com", meta=None):
    return SimpleNamespace(name=name, domain=domain, metadata_json=dict(meta or {}))


def _fake_search(results: dict[str, list[dict]]):
    calls: list[str] = []

    def search(query, **_kw):
        calls.append(query)
        for needle, rows in results.items():
            if needle in query:
                return rows
        return []

    return search, calls


def test_same_role_title_ignores_years_but_not_level_or_other_roles():
    clean = "Machine Learning Engineer Graduate (TikTok Trust and Safety)"
    assert sr.same_role_title(clean, _TITLE)
    assert sr.same_role_title(clean, "Machine Learning Engineer Graduate (TikTok Trust and Safety) - 2027 St...")
    assert not sr.same_role_title(clean, "Senior Machine Learning Engineer (TikTok Trust and Safety)")
    assert not sr.same_role_title(clean, "Data Scientist Graduate (TikTok Trust and Safety)")
    assert not sr.same_role_title("Software Engineer, New Grad", "Software Engineer II")


def test_employer_boards_and_pages_must_be_the_employers_own():
    lyra = _company("Lyra Health", "lyrahealth.com")
    rows = [{"url": "https://jobs.lever.co/lyrahealth/abc"}, {"url": "https://jobs.lever.co/lyratechgroup/xyz"}]
    assert sr.boards_in_results(rows, lyra) == [{"key": "lever_slug", "slug": "lyrahealth"}]

    tiktok = _company()
    assert sr.employer_page("https://lifeattiktok.com/search/123", tiktok)
    assert not sr.employer_page("https://www.linkedin.com/jobs/view/1", tiktok)
    assert not sr.employer_page("https://careers.cmu.edu/tiktok-ml", tiktok)
    assert not sr.employer_page("https://speedyapply.com/tiktok-ml", tiktok)
    assert sr.employer_page("https://jobs.smartrecruiters.com/TikTok/744000", tiktok)
    assert not sr.employer_page("https://jobs.smartrecruiters.com/OtherCo/744000", tiktok)


def test_employer_site_match_is_learned_and_searched_first_next_time():
    company = _company()
    job = SimpleNamespace(company=company, title=_TITLE, locations=["San Jose, CA"])
    other = "Machine Learning Engineer Graduate (E-Commerce Recommendation)"
    search, calls = _fake_search({
        "careers jobs": [],
        f'"{other}" site:lifeattiktok.com': [{"url": "https://lifeattiktok.com/search/7500", "title": other}],
        "careers": [
            {"url": "https://www.linkedin.com/jobs/view/1", "title": _TITLE},
            {"url": "https://ourtiktok.com/", "title": "TikTok Job"},
            {"url": "https://lifeattiktok.com/search/7400", "title": _TITLE},
        ],
    })
    found = sr.find_employer_posting(job, search=search, extract=lambda url: {"raw_content": _PAGE})
    assert found and found["url"] == "https://lifeattiktok.com/search/7400" and found["via"] == "employer_site"
    assert company.metadata_json["careers_host"] == "lifeattiktok.com"

    calls.clear()
    second = SimpleNamespace(company=company, title=other, locations=[])
    found = sr.find_employer_posting(second, search=search, extract=lambda url: {"raw_content": _PAGE})
    assert found and found["url"].endswith("/7500")
    assert calls == [f'"{other}" site:lifeattiktok.com']  # board probe done once; the site went first


def test_closed_or_senior_postings_are_not_attached():
    company = _company(meta={"board_probed_at": "2026-12-07", "careers_host": "lifeattiktok.com"})
    job = SimpleNamespace(company=company, title=_TITLE, locations=[])
    search, _ = _fake_search({
        "site:lifeattiktok.com": [{"url": "https://lifeattiktok.com/search/1", "title": _TITLE}],
    })
    closed = {"raw_content": "This position has been filled. " + _PAGE}
    assert sr.find_employer_posting(job, search=search, extract=lambda url: closed) is None

    search, _ = _fake_search({
        "site:lifeattiktok.com": [{"url": "https://lifeattiktok.com/search/2",
                                   "title": "Senior Machine Learning Engineer (TikTok Trust and Safety)"}],
    })
    assert sr.find_employer_posting(job, search=search, extract=lambda url: {"raw_content": _PAGE}) is None


def test_known_board_is_listed_directly(monkeypatch):
    import openrole.agents.jd_enrich as jd_enrich

    monkeypatch.setattr(jd_enrich, "_list_board", lambda key, slug: [
        {"title": "Software Engineer, New Grad 2027", "url": "https://boards.greenhouse.io/acme/jobs/1",
         "content": "<p>" + _PAGE + "</p>", "locations": ["New York, NY"]},
        {"title": "Senior Software Engineer", "url": "https://boards.greenhouse.io/acme/jobs/2",
         "content": "<p>" + _PAGE + "</p>", "locations": ["New York, NY"]},
    ])
    company = _company("Acme", "acme.com", meta={"greenhouse_token": "acme"})
    job = SimpleNamespace(company=company, title="Software Engineer, New Grad", locations=["New York, NY"])
    search, calls = _fake_search({})
    found = sr.find_employer_posting(job, search=search, extract=lambda url: None)
    assert found and found["url"].endswith("/jobs/1") and found["via"] == "board"
    assert calls == []  # no search needed


def test_recover_board_copies_verifies_a_handshake_placeholder_once():
    from openrole.agents.shortlist import has_verified_employer_text

    init_db()
    with session_scope() as s:
        co = Company(name="TikTok", domain="tiktok.com",
                     metadata_json={"board_probed_at": "2026-12-07", "careers_host": "lifeattiktok.com"})
        s.add(co)
        s.flush()
        job = Job(company_id=co.id, status=JobStatus.DISCOVERED, title=_TITLE,
                  source_url="https://app.joinhandshake.com/jobs/123",
                  description="The full job description was not available from the source.",
                  raw_payload={"scout": {"relevance_score": 70}, "evaluation": {"score": 2.0}})
        s.add(job)
        s.commit()
        job_id = job.id

    search, _ = _fake_search({
        "site:lifeattiktok.com": [{"url": "https://lifeattiktok.com/search/7400", "title": _TITLE}],
    })
    out = sr.recover_board_copies(search=search, extract=lambda url: {"raw_content": _PAGE}, max_workers=1)
    assert out == {"verified": 1}
    with session_scope() as s:
        job = s.get(Job, job_id)
        raw = job.raw_payload
        assert has_verified_employer_text(raw)
        assert raw["source_refresh"]["via"] == "employer_site"
        assert "evaluation" not in raw and raw["evaluation_before_jd"] == {"score": 2.0}
        assert job.description.startswith("Responsibilities") and job.apply_url == "https://lifeattiktok.com/search/7400"
        assert raw["employer_search"]["url"] == "https://lifeattiktok.com/search/7400"

    assert sr.recover_board_copies(search=search, extract=lambda url: {"raw_content": _PAGE}) == {}


def test_ats_result_titles_with_the_company_suffix_still_match(monkeypatch):
    url = "https://job-boards.greenhouse.io/wehrtyou/jobs/8052122"
    title = "Software Engineer (C++ or Python) – 2027 Grads"
    monkeypatch.setattr(sr, "fetch_source_posting", lambda u, c=None: {
        "title": title, "html": "<p>Hudson River Trading is hiring. " + _PAGE + "</p>",
        "locations": ["New York, NY"], "url": u, "closed": False})
    company = _company("Hudson River Trading", "hudsonrivertrading.com", meta={"board_probed_at": "2026-12-07"})
    job = SimpleNamespace(company=company, title=f"(#8052122) {title}", locations=[])
    search, calls = _fake_search({"site:myworkdayjobs.com": [
        {"url": "https://startup.jobs/software-engineering-internship-c-or-python", "title": "Internship"},
        {"url": url, "title": f"{title} | Hudson River Trading"},
    ]})
    found = sr.find_employer_posting(job, search=search, extract=lambda u: None)
    assert found and found["url"] == url and found["via"] == "ats_search"
    assert "#8052122" not in calls[0]  # requisition numbers are not searched as part of the title


def test_role_missed_before_the_careers_site_was_known_is_retried():
    init_db()
    first = "Machine Learning Engineer Graduate (Applied ML)"
    second = "AI Engineer Graduate (Client Arch)"
    with session_scope() as s:
        co = Company(name="TikTok", domain="tiktok.com", metadata_json={"board_probed_at": "2026-12-07"})
        s.add(co)
        s.flush()
        ids = []
        for title, rel in ((first, 80), (second, 70)):
            job = Job(company_id=co.id, status=JobStatus.DISCOVERED, title=title,
                      description="The full job description was not available from the source.",
                      raw_payload={"scout": {"relevance_score": rel}})
            s.add(job)
            s.flush()
            ids.append(job.id)
        s.commit()

    search, calls = _fake_search({
        f'"{first}" site:lifeattiktok.com': [{"url": "https://lifeattiktok.com/search/1", "title": first}],
        f'"{second}" careers': [{"url": "https://lifeattiktok.com/search/2", "title": second}],
    })
    out = sr.recover_board_copies(search=search, extract=lambda url: {"raw_content": _PAGE}, max_workers=2)
    assert out == {"not_found": 1, "verified": 2}  # first missed, second taught the site, first retried
    with session_scope() as s:
        assert s.get(Job, ids[0]).raw_payload["employer_search"]["url"] == "https://lifeattiktok.com/search/1"
        assert s.get(Company, s.get(Job, ids[0]).company_id).metadata_json["careers_host"] == "lifeattiktok.com"
    assert sr.recover_board_copies(search=search, extract=lambda url: {"raw_content": _PAGE}) == {}


def test_a_more_specific_role_or_site_words_are_told_apart():
    generic = "Software Development Engineer, Early Career - 2027 (US)"
    assert not sr.same_role_title(generic, "Software Development Engineer (Embedded Systems) Early Career - 2027 (US)")
    assert sr.same_role_title(generic, "Software Development Engineer, Early Career - 2027 (US) - Amazon.jobs", "Amazon")
    assert sr.same_role_title("AI Engineer Graduate (Client Arch)",
                              "AI Engineer Graduate (Client Arch) - 2027 Start - We Are TikTok", "TikTok")
    assert sr.same_role_title("Software Engineer, New Grad", "Software Engineer, New Grad - Austin, TX")


def test_same_title_in_another_country_is_skipped_for_the_us_requisition():
    company = _company(meta={"board_probed_at": "2026-12-07", "careers_host": "lifeattiktok.com"})
    job = SimpleNamespace(company=company, title=_TITLE, locations=None)
    search, _ = _fake_search({"site:lifeattiktok.com": [
        {"url": "https://lifeattiktok.com/search/sydney", "title": _TITLE},
        {"url": "https://lifeattiktok.com/search/sanjose", "title": _TITLE},
    ]})
    pages = {
        "https://lifeattiktok.com/search/sydney": "Algorithm Location: Sydney Employment Type: Regular " + _PAGE,
        "https://lifeattiktok.com/search/sanjose": "Algorithm Location: San Jose Employment Type: Regular " + _PAGE,
    }
    found = sr.find_employer_posting(job, search=search, extract=lambda url: {"raw_content": pages[url]})
    assert found and found["url"].endswith("/sanjose") and found["locations"] == ["San Jose"]

    abroad = SimpleNamespace(company=company, title=_TITLE, locations=["Sydney, Australia"])
    found = sr.find_employer_posting(abroad, search=search, extract=lambda url: {"raw_content": pages[url]})
    assert found and found["url"].endswith("/sanjose")  # he searches US roles: the US requisition wins

    search, _ = _fake_search({"site:lifeattiktok.com": [{"url": "https://lifeattiktok.com/search/sydney", "title": _TITLE}]})
    found = sr.find_employer_posting(abroad, search=search, extract=lambda url: {"raw_content": pages[url]})
    assert found and found["url"].endswith("/sydney")  # a role saved as Sydney may still match Sydney


def test_of_two_same_title_requisitions_the_one_open_to_him_is_kept():
    company = _company(meta={"board_probed_at": "2026-12-07", "careers_host": "lifeattiktok.com"})
    job = SimpleNamespace(company=company, title=_TITLE, locations=None, description=None)
    search, _ = _fake_search({"site:lifeattiktok.com": [
        {"url": "https://lifeattiktok.com/search/phd", "title": _TITLE},
        {"url": "https://lifeattiktok.com/search/ms", "title": _TITLE},
    ]})
    phd = ("Location: Seattle Employment Type: Regular Minimum Qualifications: Individuals who are completing "
           "a PhD degree in Computer Science. ")
    pages = {"https://lifeattiktok.com/search/phd": phd + _PAGE,
             "https://lifeattiktok.com/search/ms": "Location: San Jose Employment Type: Regular " + _PAGE}
    found = sr.find_employer_posting(job, search=search, extract=lambda url: {"raw_content": pages[url]})
    assert found and found["url"].endswith("/ms")
