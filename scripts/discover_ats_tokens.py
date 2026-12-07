"""Probe Greenhouse/Ashby/Lever boards for scout targets that have no token.

Writes the found token into data/scout_targets.yaml (same line), then run
`python scripts/seed_companies.py data/scout_targets.yaml` to load it.
Free, read-only HTTP calls to public job-board APIs.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openrole.tools.ats_token_probe import probe_company_board  # noqa: E402
from openrole.util.parallel import parallel_map  # noqa: E402

TOKEN_KEYS = ("greenhouse_token", "ashby_org", "lever_slug", "greenhouse_board", "ashby_board", "lever_client")


def main() -> None:
    path = ROOT / "data" / "scout_targets.yaml"
    lines = path.read_text().splitlines()
    todo = []
    for idx, line in enumerate(lines):
        m = re.match(r"\s*-\s*\{name:\s*([^,}]+)(?:,\s*domain:\s*([^,}]+))?", line)
        if not m or any(k in line for k in TOKEN_KEYS):
            continue
        todo.append((idx, m.group(1).strip(), (m.group(2) or "").strip() or None))
    print(f"probing {len(todo)} companies without a board token…")
    results = parallel_map(lambda t: probe_company_board(t[1], t[2]), todo, max_workers=8,
                           on_error=lambda t, e: None, thread_name_prefix="ats-probe")
    found = 0
    for (idx, name, _domain), hit in zip(todo, results):
        if not hit:
            continue
        found += 1
        lines[idx] = re.sub(r"\}\s*$", f", {hit['key']}: {hit['slug']}}}", lines[idx])
        print(f"  {name}: {hit['key']}={hit['slug']} ({hit['jobs']} jobs)")
    path.write_text("\n".join(lines) + "\n")
    print(f"found {found}/{len(todo)}")


if __name__ == "__main__":
    main()
