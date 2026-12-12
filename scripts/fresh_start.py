#!/usr/bin/env python3
"""Fresh start: remove the roles that aren't in play, from the database and the Obsidian vault.

Keeps:
  - applied / assessment / interviewing / waitlist / offer / rejected roles
  - roles with an application record, or a message he reviewed or sent (network reached)
  - Discovered roles with work started (contacts, drafts, application draft, prepared package)
  - Discovered roles on the shortlist (employer-verified)
Removes everything else (archived, unverified, stretch…) with their unsent drafts, their job notes
and document files. People and companies stay.

Backs up first, into data/fresh-start-<stamp>/:
  openrole.db (SQLite online backup) · vault-04-Jobs/ (removed job notes, moved out of the vault)
  documents/ (removed document files) · removed.csv
Then re-exports the vault so dashboards, company and people notes only link to kept roles.

  .venv/bin/python scripts/fresh_start.py            # dry run
  .venv/bin/python scripts/fresh_start.py --apply
Restore: stop the API, copy the backup openrole.db over data/openrole.db, move the notes back.
"""

from __future__ import annotations

import argparse
import csv
import re
import shutil
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

KEEP_STATUSES = {"applied", "assessment", "interviewing", "waitlist", "offer", "rejected"}
REACHED = {"reviewed", "sent", "replied", "no_response"}
_JOB_ID = re.compile(r'(?m)^job_id:\s*"?([0-9a-f-]{36})')


def plan() -> dict:
    from sqlalchemy import select

    from openrole.agents.role_cleanup import list_rows, work_started
    from openrole.db.models import Application, Job, Outreach
    from openrole.db.session import session_scope

    rows = {r["id"]: r for r in list_rows()}
    with session_scope() as session:
        jobs = [
            (
                j.id,
                j.status.value,
                j.title,
                j.company.name if j.company else "",
                dict(j.raw_payload or {}),
            )
            for j in session.scalars(select(Job))
        ]
        applied = set(session.scalars(select(Application.job_id)))
        outreach = list(session.execute(select(Outreach.job_id, Outreach.status)))
    reached = {jid for jid, status in outreach if jid and status.value in REACHED}
    keep: dict[str, str] = {}
    remove: list[tuple[str, str, str, str, dict]] = []
    for job in jobs:
        jid, status = job[0], job[1]
        row = rows.get(jid) or {}
        if status in KEEP_STATUSES:
            keep[jid] = status
        elif jid in applied:
            keep[jid] = "application record"
        elif jid in reached:
            keep[jid] = "network reached"
        elif status == "discovered" and work_started(row):
            keep[jid] = "work started"
        elif status == "discovered" and row.get("shortlist_status") == "shortlist":
            keep[jid] = "shortlisted"
        else:
            remove.append(job)
    gone = {j[0] for j in remove}
    drafts = sum(1 for jid, status in outreach if jid in gone and status.value not in REACHED)
    return {"keep": keep, "remove": remove, "drafts": drafts, "all_ids": {j[0] for j in jobs}}


def vault_moves(gone: set[str], all_ids: set[str]) -> list[tuple[Path, str]]:
    from openrole.vault.paths import vault_root

    jobs_dir = vault_root() / "04-Jobs"
    moves = []
    for folder in sorted(p for p in jobs_dir.iterdir() if p.is_dir()) if jobs_dir.is_dir() else []:
        hub = folder / "Hub.md"
        match = (
            _JOB_ID.search(hub.read_text(encoding="utf-8", errors="replace"))
            if hub.is_file()
            else None
        )
        if not match:
            continue
        jid = match.group(1)
        if jid in gone:
            moves.append((folder, "removed role"))
        elif jid not in all_ids:
            moves.append((folder, "orphan (role no longer in the database)"))
    return moves


def duplicate_folders() -> list[Path]:
    """Older copies of a kept role's notes (renamed role): the folder without ``synced_status``."""
    from openrole.vault.paths import vault_root

    by_id: dict[str, list[Path]] = {}
    for hub in (vault_root() / "04-Jobs").glob("*/Hub.md"):
        match = _JOB_ID.search(hub.read_text(encoding="utf-8", errors="replace"))
        if match:
            by_id.setdefault(match.group(1), []).append(hub)
    stale = []
    for hubs in by_id.values():
        current = [
            h for h in hubs if "synced_status:" in h.read_text(encoding="utf-8", errors="replace")
        ]
        if current:
            stale += [h.parent for h in hubs if h not in current]
    return stale


def unlink_moved(names: set[str]) -> int:
    """Turn wikilinks to moved job notes into plain text, so Obsidian shows no dead links."""
    from openrole.vault.paths import vault_root

    root = vault_root()
    pattern = re.compile(r"\[\[04-Jobs/([^/\]|#]+)[^\]|]*(?:\|([^\]]+))?\]\]")
    changed = 0

    def plain(match: re.Match) -> str:
        if match.group(1) not in names:
            return match.group(0)
        return match.group(2) or match.group(1).split("-", 1)[-1].replace("-", " ")

    for path in root.rglob("*.md"):
        if ".obsidian" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        new = pattern.sub(plain, text)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed += 1
    return changed


def document_files(remove: list) -> list[Path]:
    data = (ROOT / "data").resolve()
    files = set()

    def walk(value):
        if isinstance(value, dict):
            for v in value.values():
                walk(v)
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, str) and value.startswith("/"):
            path = Path(value)
            if path.is_file() and data in path.resolve().parents:
                files.add(path.resolve())

    for job in remove:
        walk(job[4].get("documents") or {})
    return sorted(files)


def _sqlite_path() -> Path:
    from openrole.config import get_settings

    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        raise SystemExit(f"Only SQLite is supported here, got {url.split(':')[0]}")
    return Path(url[len("sqlite:///") :])


def apply(p: dict, moves: list, docs: list[Path], export: bool) -> Path:
    from sqlalchemy import delete

    from openrole.db.models import Job, Outreach
    from openrole.db.session import session_scope

    backup = ROOT / "data" / f"fresh-start-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    backup.mkdir(parents=True)
    src = sqlite3.connect(_sqlite_path())
    dst = sqlite3.connect(backup / "openrole.db")
    src.backup(dst)
    dst.close()
    src.close()
    with (backup / "removed.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["job_id", "status", "company", "title"])
        for jid, status, title, company, _ in p["remove"]:
            writer.writerow([jid, status, company, title])
    print(f"Backed up the database and the list to {backup}")

    notes = backup / "vault-04-Jobs"
    notes.mkdir()
    for folder, _ in moves:
        shutil.move(str(folder), str(notes / folder.name))
    data = (ROOT / "data").resolve()
    for path in docs:
        target = backup / "documents" / path.relative_to(data)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))
    print(f"Moved {len(moves)} job note folder(s) and {len(docs)} document file(s) into the backup")

    ids = [j[0] for j in p["remove"]]
    with session_scope() as session:
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            session.execute(delete(Outreach).where(Outreach.job_id.in_(chunk)))
            session.execute(delete(Job).where(Job.id.in_(chunk)))
    print(f"Removed {len(ids)} role(s) and {p['drafts']} unsent draft(s) from the database")

    if export:
        from openrole.vault.export import export_vault

        stats = export_vault(full=True)
        errors = getattr(stats, "errors", [])
        print(f"Re-exported the vault ({len(errors)} error(s))")
        dupes = duplicate_folders()
        for folder in dupes:
            shutil.move(str(folder), str(notes / folder.name))
        files = unlink_moved(
            {folder.name for folder, _ in moves} | {folder.name for folder in dupes}
        )
        print(
            f"Moved {len(dupes)} duplicate job folder(s); unlinked removed roles in {files} note(s)"
        )
    return backup


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--apply", action="store_true", help="back up, then remove (default: dry run)"
    )
    parser.add_argument("--no-export", action="store_true", help="skip the vault re-export")
    args = parser.parse_args()

    p = plan()
    gone = {j[0] for j in p["remove"]}
    moves = vault_moves(gone, p["all_ids"])
    docs = document_files(p["remove"])
    print(f"Keep {len(p['keep'])} role(s): {dict(Counter(p['keep'].values()))}")
    print(f"Remove {len(p['remove'])} role(s): {dict(Counter(j[1] for j in p['remove']))}")
    print(f"  unsent drafts on them: {p['drafts']} | document files: {len(docs)}")
    print(f"  vault job folders to move out: {len(moves)} {dict(Counter(why for _, why in moves))}")
    if not args.apply:
        print("\nDry run. Add --apply to back up and remove.")
        return
    backup = apply(p, moves, docs, export=not args.no_export)
    print(f"\nDone. Backup: {backup}")


if __name__ == "__main__":
    main()
