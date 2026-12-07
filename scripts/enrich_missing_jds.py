"""Recover placeholder job descriptions from the company's own ATS board.

    python scripts/enrich_missing_jds.py            # dry run: what would be recovered
    python scripts/enrich_missing_jds.py --apply

Only active jobs (DISCOVERED / REVIEWING / APPLIED ...) with a placeholder or
near-empty description. Recovered jobs get the real description, the direct
apply link and a fresh fit score; their old evaluation moves to
raw_payload.evaluation_before_jd. The rest are marked raw_payload.jd_missing.
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from sqlalchemy import select  # noqa: E402

from openrole.agents.jd_enrich import enrich_job_description, jd_missing  # noqa: E402
from openrole.db.models import Job, JobStatus  # noqa: E402
from openrole.db.session import session_scope  # noqa: E402
from openrole.util.parallel import parallel_map  # noqa: E402

_ACTIVE = (JobStatus.DISCOVERED, JobStatus.REVIEWING, JobStatus.APPLIED, JobStatus.ASSESSMENT, JobStatus.INTERVIEWING)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    by_company: dict[str, list[str]] = defaultdict(list)
    with session_scope() as session:
        for job in session.scalars(select(Job).where(Job.status.in_(_ACTIVE))):
            if jd_missing(job.description) and job.company_id:
                by_company[job.company_id].append(job.id)
    print(f"{sum(map(len, by_company.values()))} job(s) with a missing description at {len(by_company)} companies")

    def run(company_jobs: tuple[str, list[str]]) -> list[tuple[str, str, dict]]:
        out = []
        with session_scope() as session:
            for job_id in company_jobs[1]:
                job = session.get(Job, job_id)
                before = (job.raw_payload or {}).get("scout", {}).get("relevance_score")
                result = enrich_job_description(session, job)
                result["fit_before"] = before
                result["fit_after"] = (job.raw_payload or {}).get("scout", {}).get("relevance_score")
                out.append((job.company.name if job.company else "?", job.title, result))
            if args.apply:
                session.commit()
            else:
                session.rollback()
        return out

    results = parallel_map(run, list(by_company.items()), max_workers=8,
                           on_error=lambda _c, e: [("?", "?", {"status": f"error: {e}"})], thread_name_prefix="jd")
    stats: Counter[str] = Counter()
    for company, title, res in (r for batch in results for r in batch):
        stats[res["status"].split(":")[0]] += 1
        if res["status"] == "enriched":
            print(f"  + {company} · {title}: fit {res['fit_before']} -> {res['fit_after']} ({res['url']}, match {res['match']})")
    print(dict(stats))
    print("applied" if args.apply else "dry run: nothing written (use --apply)")


if __name__ == "__main__":
    main()
