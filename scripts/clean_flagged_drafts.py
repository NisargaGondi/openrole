"""Fix outreach drafts the voice check flagged, without sending anything.

1. Clears stale "repeats a colleague" flags (no model calls).
2. Rewrites the rest one company at a time, people in order, so each rewrite
   sees the ones before it. A rewrite replaces a draft only if it has fewer
   problems; drafts he edited are never touched.

  python scripts/clean_flagged_drafts.py --relint-only
  python scripts/clean_flagged_drafts.py --max-pairs 6
  python scripts/clean_flagged_drafts.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openrole.agents.draft_cleanup import clean_flagged_drafts, flagged_pairs, relint_sibling_repeats  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--max-pairs", type=int, default=None, help="stop after this many (person, role) pairs")
    parser.add_argument("--workers", type=int, default=4, help="companies rewritten in parallel")
    parser.add_argument("--relint-only", action="store_true", help="only clear stale repeat flags")
    args = parser.parse_args()

    print("relint:", json.dumps(relint_sibling_repeats()), flush=True)
    print("flagged pairs:", sum(len(p) for _c, p in flagged_pairs()), flush=True)
    if args.relint_only:
        return 0
    summary = clean_flagged_drafts(max_pairs=args.max_pairs, workers=args.workers,
                                   on_line=lambda line: print(line, flush=True))
    print(json.dumps(summary, indent=1), flush=True)
    print("flagged pairs after:", sum(len(p) for _c, p in flagged_pairs()), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
