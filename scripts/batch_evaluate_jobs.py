"""Give every role without a Qualify fit score one (a model call each, about 10 s).

Skips liveness: the score is the same model call as Qualify, without rechecking
whether each posting is still open. The most relevant roles go first, so a long run
is useful before it finishes; re-running only scores what is left. Scout scores its
own new roles (SCOUT_AUTO_EVALUATE).

    .venv/bin/python scripts/batch_evaluate_jobs.py                  # every unscored role
    .venv/bin/python scripts/batch_evaluate_jobs.py --status discovered --workers 8
    .venv/bin/python scripts/batch_evaluate_jobs.py --dry-run        # only count them
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openrole.agents.job_evaluate import evaluate_many, roles_to_evaluate  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Qualify-score roles that have no score yet.")
    parser.add_argument(
        "--workers",
        type=int,
        default=None,
        help="model calls at a time (default EVALUATE_WORKERS, 6)",
    )
    parser.add_argument(
        "--status",
        action="append",
        default=None,
        help="only this status, e.g. discovered (repeatable)",
    )
    parser.add_argument("--limit", type=int, default=None, help="score at most this many")
    parser.add_argument("--dry-run", action="store_true", help="only count the roles")
    args = parser.parse_args(argv)

    pending = roles_to_evaluate(statuses=args.status)
    if args.limit is not None:
        pending = pending[: max(0, args.limit)]
    print(f"to evaluate: {len(pending)}", flush=True)
    if args.dry_run or not pending:
        return 0
    result = evaluate_many(
        pending, workers=args.workers, on_progress=lambda line: print(line, flush=True)
    )
    print(
        f"batch evaluate finished: {result['scored']} scored, {result['strong']} at 4.0+, "
        f"{result['dealbreakers']} with a dealbreaker, {result['failed']} failed",
        flush=True,
    )
    for error in result["errors"][:10]:
        print(f"  failed {error}", flush=True)
    return 1 if result["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
