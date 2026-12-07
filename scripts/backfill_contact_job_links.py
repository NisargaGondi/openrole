#!/usr/bin/env python3
"""Backfill source_job_ids for duplicate contacts at the same company."""

from __future__ import annotations

import argparse

from openrole.db.repository import backfill_contact_job_links
from openrole.db.session import init_db, session_scope


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--company-id", help="Limit to one company UUID")
    args = parser.parse_args()

    init_db()
    with session_scope() as session:
        result = backfill_contact_job_links(session, company_id=args.company_id)
        session.commit()
    print(
        f"Updated {result['contacts_updated']} contact(s) "
        f"across {result['duplicate_clusters']} duplicate cluster(s)."
    )


if __name__ == "__main__":
    main()
