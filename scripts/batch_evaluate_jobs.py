"""Score visible jobs that do not yet have a qualify fit score.

Skips liveness. The score is the same model call as Qualify, without
rechecking whether each posting is still open.
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from openrole.agents.job_evaluate import JobEvaluateError, evaluate_job
from openrole.db.models import Job, JobStatus
from openrole.db.repository import job_is_ui_visible
from openrole.db.session import session_scope

WORKERS = 2


def _has_score(raw: dict | None) -> bool:
    evaluation = (raw or {}).get("evaluation")
    if not isinstance(evaluation, dict) or evaluation.get("error"):
        return False
    score = evaluation.get("score")
    summary = evaluation.get("machine_summary")
    if score is None and isinstance(summary, dict):
        score = summary.get("score")
    try:
        return score is not None and float(score) == float(score)
    except (TypeError, ValueError):
        return False


def _pending_ids() -> list[tuple[str, str, str]]:
    with session_scope() as session:
        jobs = list(session.scalars(select(Job).options(selectinload(Job.company))))
        pending: list[tuple[str, str, str]] = []
        for job in jobs:
            if job.status == JobStatus.ARCHIVED or not job_is_ui_visible(job):
                continue
            if _has_score(job.raw_payload):
                continue
            if not (job.description or "").strip():
                continue
            company = job.company.name if job.company else ""
            pending.append((job.id, company, job.title or ""))
        return pending


def _score_one(item: tuple[str, str, str]) -> str:
    job_id, company, title = item
    try:
        data = evaluate_job(job_id)
        score = data.get("score")
        return f"ok {score} {company} | {title}"
    except JobEvaluateError as exc:
        return f"skip {company} | {title} — {exc}"
    except Exception as exc:
        return f"err {company} | {title} — {exc}"


def main() -> None:
    pending = _pending_ids()
    print(f"to evaluate: {len(pending)}", flush=True)
    done = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(_score_one, item) for item in pending]
        for fut in as_completed(futures):
            done += 1
            print(f"[{done}/{len(pending)}] {fut.result()}", flush=True)
    print("batch evaluate finished", flush=True)


if __name__ == "__main__":
    main()
