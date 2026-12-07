"""GET /api/jobs must stay slim — no full JD / report blobs on the list endpoint."""

from __future__ import annotations

from openrole.api.serialize import job_to_dict, job_to_list_dict
from openrole.db.models import Job, JobStatus


def _fake_job() -> Job:
    job = Job(
        id="test-job-id",
        title="ML Engineer",
        status=JobStatus.DISCOVERED,
        description="<p>" + ("long jd " * 5000) + "</p>",
        locations=["Remote"],
        raw_payload={
            "evaluation": {
                "score": 4.2,
                "evaluated_at": "2026-01-01",
                "report_markdown": "# huge\n" + ("x" * 20000),
            },
            "resume_analyses": {
                "ML": {
                    "match_score": 88,
                    "resume_label": "ML",
                    "summary": "long summary " * 200,
                    "strengths": ["a"] * 50,
                }
            },
            "application_draft": {"answers": {"q1": "a" * 5000}},
            "interview_prep": {"markdown": "# prep\n" * 500, "generated_at": "2026-01-02"},
            "followups": {"items": [{"id": "1", "due_at": "2026-01-03"}], "seeded_at": "2026-01-02"},
            "documents": {"tailored_pdf_path": "/tmp/x.pdf", "html_path": "/tmp/x.html"},
            "liveness": {"status": "active", "results": [{"url": "https://x"}] * 20},
        },
    )
    return job


def test_list_dict_is_much_smaller_than_full():
    job = _fake_job()
    full = job_to_dict(job)
    slim = job_to_list_dict(job)
    assert len(str(slim["description"])) < 1000
    assert "report_markdown" not in (slim.get("evaluation") or {})
    assert slim["evaluation"]["score"] == 4.2
    analyses = slim.get("resume_analyses") or {}
    assert "summary" not in analyses["ML"]
    assert analyses["ML"]["match_score"] == 88
    assert slim["application_draft"] is True
    assert slim["interview_prep"]["markdown"] is True
    assert slim["followups"]["item_count"] == 1
    assert "items" not in slim["followups"]
    assert len(str(slim)) < len(str(full)) // 5
