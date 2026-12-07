"""Connect a Gmail account to OpenRole, read-only (gmail.readonly).

    python scripts/connect_gmail.py --label cmu
    python scripts/connect_gmail.py --list

Needs data/secrets/gmail_oauth_client.json (a "Desktop app" OAuth client from
your own Google Cloud project). Opens Google's consent page; you sign in and
allow "Read your email". The token stays in data/secrets/ on this Mac.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openrole.integrations.gmail_reader import client_file, connect_account, connected_accounts  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="primary", help="name for this mailbox, e.g. cmu or personal")
    ap.add_argument("--list", action="store_true", help="show connected mailboxes")
    ap.add_argument("--no-browser", action="store_true", help="print the consent URL instead of opening it")
    ap.add_argument("--timeout", type=int, default=900, help="seconds to wait for you to finish in the browser")
    args = ap.parse_args()
    if args.list:
        for account in connected_accounts():
            print(f"{account['label']}: {account['email']}")
        return
    if not client_file().is_file():
        sys.exit(f"Missing {client_file()}. Create a Desktop OAuth client in Google Cloud and save its JSON there.")
    account = connect_account(args.label, open_browser=not args.no_browser, timeout=args.timeout)
    print(f"Connected {account['email']} as '{account['label']}' (read-only).")


if __name__ == "__main__":
    main()
