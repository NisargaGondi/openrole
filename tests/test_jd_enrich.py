"""Placeholder descriptions are filled from the company's own ATS board."""

from __future__ import annotations

from openrole.agents import jd_enrich as je
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import init_db, session_scope

_PLACEHOLDER = (
    "<h2>Software Engineer (New Grad)</h2><p>Warning: The full job description was not available from "
    "the source at the time of ingestion. The raw content returned was unrelated platform content.</p>"
)
_REAL = "Build agent evaluation tooling in Python. " * 30


def test_detects_placeholders():
    assert je.is_placeholder_jd(_PLACEHOLDER)
    assert je.jd_missing(_PLACEHOLDER)
    assert not je.jd_missing(_REAL)


def test_title_match_ignores_req_ids_and_grad_wording():
    assert je.title_match("(#JR-2604100) Software Engineer (2027 New College Graduate)",
                          "Software Engineer, 2027 New Grad") == 1.0
    assert je.title_match("Software Engineer, New Grad", "Senior Staff Software Engineer, Payments") < 0.5


def test_enrich_copies_board_posting_and_drops_stale_evaluation(monkeypatch):
    init_db()
    with session_scope() as s:
        co = Company(name="Perpay", domain="perpay.com", metadata_json={"greenhouse_token": "perpay"})
        s.add(co)
        s.flush()
        job = Job(company_id=co.id, title="Software Engineer, New Grad", description=_PLACEHOLDER,
                  status=JobStatus.DISCOVERED, apply_url="https://app.joinhandshake.com/stu/jobs/1",
                  raw_payload={"evaluation": {"score": 3.9}, "scout": {"relevance_score": 59}})
        s.add(job)
        s.commit()
        job_id = job.id

    monkeypatch.setattr(je, "_company_board", lambda _c: {"key": "greenhouse_token", "slug": "perpay"})
    monkeypatch.setattr(je, "_list_board", lambda key, slug: [
        {"title": "Senior Engineer", "url": "https://x/1", "content": _REAL, "locations": []},
        {"title": "Software Engineer, New Grad", "url": "https://job-boards.greenhouse.io/perpay/jobs/9",
         "content": _REAL, "locations": ["Philadelphia, PA"]},
    ])
    with session_scope() as s:
        out = je.enrich_job_description(s, s.get(Job, job_id))
        s.commit()
    assert out["status"] == "enriched"
    with session_scope() as s:
        job = s.get(Job, job_id)
        assert job.description == _REAL
        assert job.apply_url == "https://job-boards.greenhouse.io/perpay/jobs/9"
        assert job.locations == ["Philadelphia, PA"]
        raw = job.raw_payload
        assert "evaluation" not in raw and raw["evaluation_before_jd"]["score"] == 3.9
        assert raw["scout"]["fit"]["scored_at"]


def test_unfound_role_is_marked_missing(monkeypatch):
    init_db()
    with session_scope() as s:
        co = Company(name="Tiny", domain="tiny.dev")
        s.add(co)
        s.flush()
        job = Job(company_id=co.id, title="AI Engineer", description=_PLACEHOLDER, status=JobStatus.DISCOVERED,
                  raw_payload={})
        s.add(job)
        s.flush()
        out = je.enrich_job_description(s, job)  # conftest: no board
        assert out["status"] == "missing"
        assert job.raw_payload["jd_missing"]["reason"] == "no public ATS board found"


def test_similar_postings_require_a_unique_match(monkeypatch):
    title = "Software Engineer, New Grad"
    postings = [
        {"title": title, "url": "https://x/one", "content": _REAL, "locations": ["New York, NY"]},
        {"title": title, "url": "https://x/two", "content": _REAL, "locations": ["San Francisco, CA"]},
    ]
    monkeypatch.setattr(je, "_list_board", lambda *_a: postings)
    board = {"key": "greenhouse_token", "slug": "example"}
    assert je.find_on_board(board, title) is None
    assert je.find_on_board(board, title, locations=["Boston, MA"]) is None
    assert je.find_on_board(board, title, locations=["San Francisco, California"])["url"] == "https://x/two"
