"""Re-score saved jobs with the fit model (config/scout_fit.yml).

Writes raw_payload.scout.fit = {score, family, reasons, reject_reason, scored_at}
and sets scout.relevance_score to the fit score so Autopilot and list sorting
use it. With --hide-rejected, DISCOVERED jobs that fail a hard rule (senior
level, PhD, non-US, clearance, years) move to ARCHIVED with a reason; jobs with
an evaluation, contacts or drafts are never touched. Default is a dry run.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openrole.agents.fit_model import min_fit_score, score_fit  # noqa: E402
from openrole.schemas.job import ParsedJob  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--hide-rejected", action="store_true")
    ap.add_argument("--status", default="DISCOVERED,REVIEWING")
    args = ap.parse_args()

    con = sqlite3.connect(str(ROOT / "data" / "openrole.db"), timeout=30)
    statuses = [s.strip().upper() for s in args.status.split(",") if s.strip()]
    q = ",".join("?" * len(statuses))
    rows = con.execute(
        f"""select j.id, j.title, j.description, j.locations, j.department, j.status, j.raw_payload, co.name,
                   exists(select 1 from outreach o where o.job_id=j.id),
                   exists(select 1 from contacts c where json_extract(c.metadata_json,'$.source_job_id')=j.id)
            from jobs j left join companies co on co.id=j.company_id where j.status in ({q})""",
        statuses,
    ).fetchall()
    threshold = min_fit_score()
    stats: Counter = Counter()
    reasons: Counter = Counter()
    top: list[tuple[int, str, str]] = []
    now = datetime.now(timezone.utc).isoformat()
    for jid, title, desc, locs, dept, status, raw, company, has_out, has_contacts in rows:
        try:
            locations = json.loads(locs) if locs else []
        except Exception:
            locations = []
        fit = score_fit(ParsedJob(title=title or "", company_name=company or "", description=desc or "",
                                  locations=locations or [], department=dept))
        payload = json.loads(raw) if raw else {}
        engaged = bool(has_out or has_contacts or (payload.get("evaluation") or {}).get("score") is not None)
        if fit.rejected:
            stats["hard_reject"] += 1
            reasons[(fit.reject_reason or "").split(" (")[0].split(":")[0]] += 1
        elif fit.score >= threshold:
            stats["pass"] += 1
            top.append((fit.score, company or "", title or ""))
        else:
            stats["below_threshold"] += 1
        if not args.apply:
            continue
        scout = dict(payload.get("scout") or {})
        scout["fit"] = {"score": fit.score, "family": fit.family, "reasons": fit.reasons,
                        "reject_reason": fit.reject_reason, "scored_at": now}
        scout["relevance_score"] = fit.score
        payload["scout"] = scout
        new_status = status
        if args.hide_rejected and fit.rejected and status == "DISCOVERED" and not engaged:
            scout["fit_archived_at"] = now
            new_status = "ARCHIVED"
            stats["archived"] += 1
        con.execute("update jobs set raw_payload=?, status=? where id=?", (json.dumps(payload), new_status, jid))
    if args.apply:
        con.commit()
    print(f"jobs={len(rows)} threshold={threshold}", dict(stats))
    print("hard-reject reasons:", reasons.most_common(8))
    print("top fits:")
    for score, company, title in sorted(top, reverse=True)[:25]:
        print(f"  {score:3d}  {company} · {title}")


if __name__ == "__main__":
    main()
