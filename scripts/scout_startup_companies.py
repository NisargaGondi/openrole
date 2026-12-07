"""Scout only the startup target list (Forbes 30 Under 30 + other startups).

ATS boards are matched against the full scout role list. Companies without a
Greenhouse/Lever/Ashby token get one Tavily query per role family, not the
open-web Indeed/LinkedIn search.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from openrole.agents.job_scout import run_job_scout

# One query per role family. Near-duplicate titles still match on ATS boards
# via the full term list in config/scout_roles.yml.
TAVILY_ROLE_FAMILIES = [
    "new grad software engineer",
    "new grad machine learning engineer",
    "software engineer",
    "backend engineer",
    "machine learning engineer",
    "AI engineer",
    "research engineer",
    "mlops engineer",
    "security engineer",
    "AI security engineer",
    "forward deployed engineer",
    "member of technical staff",
    "quantitative developer",
    "AI red team engineer",
]


def _log(msg: str) -> None:
    print(msg, flush=True)


def main() -> None:
    report = run_job_scout(
        sites=(),
        results_per_term=0,
        include_handshake=False,
        include_tavily=True,
        include_ats_boards=True,
        include_career_ops=False,
        company_groups=("forbes_30u30", "startup"),
        tavily_search_terms=TAVILY_ROLE_FAMILIES,
        tavily_company_only=True,
        sync_notion=False,
        sync_sheets=False,
        trigger="startup-list",
        on_progress=_log,
    )
    print(
        f"done ingested_new={report.ingested_new} discovered={report.discovered} "
        f"ats={report.companies_scouted_ats} tavily={report.companies_scouted_tavily} "
        f"errors={len(report.errors)}"
    )


if __name__ == "__main__":
    main()
