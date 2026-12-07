#!/usr/bin/env python3
"""Clear the saved ATS apply Chrome profile (~/.openrole/apply/profile)."""

from __future__ import annotations

import argparse

from openrole.scrapers.apply_browser import APPLY_PROFILE_DIR, clear_apply_profile


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip confirmation prompt.",
    )
    args = parser.parse_args()
    if not args.yes:
        reply = input(f"Delete apply profile at {APPLY_PROFILE_DIR}? [y/N] ").strip().lower()
        if reply not in ("y", "yes"):
            print("Cancelled.")
            return
    clear_apply_profile()
    print(f"Cleared {APPLY_PROFILE_DIR}")


if __name__ == "__main__":
    main()
