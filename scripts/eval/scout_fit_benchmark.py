"""Benchmark scout relevance scoring against LLM evaluations already in the DB.

Positives: evaluation score >= 4.0, or the job reached APPLIED.
Negatives: evaluation score < 3.5.
Reports AUC (chance of ranking a random positive above a random negative),
precision of the top-K, and how many positives a pass threshold would keep.
Read-only.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from openrole.schemas.job import ParsedJob  # noqa: E402


def load_labeled(db: Path):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    rows = con.execute(
        """select j.title, j.description, j.locations, j.department, j.status,
                  json_extract(j.raw_payload,'$.evaluation.score'), co.name
           from jobs j left join companies co on co.id = j.company_id
           where json_extract(j.raw_payload,'$.evaluation.score') is not null or j.status='APPLIED'"""
    ).fetchall()
    import json

    out = []
    for title, desc, locs, dept, status, score, company in rows:
        if status == "APPLIED" or (score is not None and score >= 4.0):
            label = 1
        elif score is not None and score < 3.5:
            label = 0
        else:
            continue
        try:
            locations = json.loads(locs) if locs else []
        except Exception:
            locations = []
        out.append(
            (ParsedJob(title=title or "", company_name=company or "", description=desc or "",
                       locations=locations or [], department=dept), label)
        )
    return out


def auc(scores, labels) -> float:
    pos = [s for s, y in zip(scores, labels) if y]
    neg = [s for s, y in zip(scores, labels) if not y]
    if not pos or not neg:
        return float("nan")
    wins = 0.0
    for p in pos:
        for n in neg:
            wins += 1.0 if p > n else 0.5 if p == n else 0.0
    return wins / (len(pos) * len(neg))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scorer", choices=["legacy", "fit"], default="fit")
    ap.add_argument("--threshold", type=float, default=None)
    args = ap.parse_args()
    data = load_labeled(ROOT / "data" / "openrole.db")
    from openrole.tools.candidate_profile import load_candidate_profile

    profile = load_candidate_profile(fetch_links=False)
    if args.scorer == "legacy":
        from openrole.agents.job_scorer import legacy_score_job_relevance as fn
    else:
        from openrole.agents.job_scorer import score_job_relevance as fn
    scores = [fn(j, profile=profile) for j, _ in data]
    labels = [y for _, y in data]
    print(f"{args.scorer}: n={len(labels)} positives={sum(labels)} AUC={auc(scores, labels):.3f}")
    ranked = sorted(zip(scores, labels), key=lambda t: -t[0])
    for k in (25, 50, 100):
        top = ranked[:k]
        print(f"  precision@{k}: {sum(y for _, y in top) / len(top):.2f}")
    if args.threshold is not None:
        kept = [(s, y) for s, y in zip(scores, labels) if s >= args.threshold]
        print(f"  threshold {args.threshold}: keeps {len(kept)}/{len(labels)}; "
              f"positives kept {sum(y for _, y in kept)}/{sum(labels)}; "
              f"precision {sum(y for _, y in kept) / max(1, len(kept)):.2f}")


if __name__ == "__main__":
    main()
