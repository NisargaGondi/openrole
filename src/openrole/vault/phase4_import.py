"""Phase 4 vault import extensions — contacts, STAR, follow-ups, hub notes, profile sync."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from openrole.config import _REPO_ROOT
from openrole.db.models import Contact, Job, JobStatus
from openrole.db.session import session_scope
from openrole.integrations.career_ops_bridge import career_ops_root
from openrole.vault.audit import append_import_audit
from openrole.vault.paths import (
    followups_path,
    star_bank_note_path,
    vault_root,
)
from openrole.vault.util import (
    extract_editable_by_heading,
    extract_editable_sections,
    extract_user_notes,
    read_text_file,
)

_STAR_WHITELIST = frozenset({"id", "title", "tags", "situation", "task", "action", "result", "reflection"})
_CANONICAL_STATUSES = {s.value for s in JobStatus}


@dataclass
class Phase4ImportResult:
    contacts_merged: int = 0
    star_stories_merged: int = 0
    followups_merged: int = 0
    hub_notes_merged: int = 0
    outreach_merged: int = 0
    pipeline_runs_merged: int = 0
    profile_cos_written: bool = False
    status_updates: int = 0
    conflicts: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    return parts[2].lstrip("\n") if len(parts) >= 3 else text


def _parse_frontmatter(text: str) -> dict[str, str]:
    if not text.startswith("---"):
        return {}
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}
    fm: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            fm[k.strip()] = v.strip().strip('"')
    return fm


def _check_conflict(path: Path, synced_at: str | None) -> bool:
    """True if local mtime is newer than synced_at (user edited after export)."""
    if not path.is_file() or not synced_at:
        return False
    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        synced = datetime.fromisoformat(synced_at.replace("Z", "+00:00"))
        return mtime > synced
    except (ValueError, OSError):
        return False


def import_contacts(*, dry_run: bool = True, root: Path | None = None) -> tuple[int, list[str]]:
    root = root or vault_root()
    people_dir = root / "09-People"
    if not people_dir.is_dir():
        return 0, []

    merged = 0
    changes: list[str] = []
    for path in people_dir.glob("*.md"):
        raw = path.read_text(encoding="utf-8", errors="replace")
        fm = _parse_frontmatter(raw)
        contact_id = fm.get("contact_id", "").strip('"')
        if not contact_id:
            m = re.search(r"contact_id:\s*\"([^\"]+)\"", raw)
            contact_id = m.group(1) if m else ""
        if not contact_id:
            continue
        body = _strip_frontmatter(raw)
        notes = extract_editable_by_heading(body, "Outreach notes") or (
            extract_editable_sections(body)[0] if extract_editable_sections(body) else ""
        )
        if not notes or notes.startswith("_"):
            continue

        with session_scope() as session:
            contact = session.get(Contact, contact_id)
            if contact is None:
                changes.append(f"Contact not found: {contact_id[:8]}")
                continue
            meta = dict(contact.metadata_json or {})
            if meta.get("user_notes") == notes:
                continue
            merged += 1
            rel = str(path.relative_to(root))
            changes.append(f"Merged contact notes for {contact.full_name}")
            if not dry_run:
                meta["user_notes"] = notes
                meta["obsidian_imported_at"] = datetime.now(timezone.utc).isoformat()
                contact.metadata_json = meta
                session.commit()
                append_import_audit(file_rel=rel, fields=["metadata_json.user_notes"], root=root)

    return merged, changes


def import_star_bank(*, dry_run: bool = True, root: Path | None = None) -> tuple[int, list[str]]:
    root = root or vault_root()
    path = star_bank_note_path(root)
    if not path.is_file():
        return 0, ["No STAR Bank note"]

    raw = path.read_text(encoding="utf-8", errors="replace")
    body = _strip_frontmatter(raw)
    dst = _REPO_ROOT / "data" / "star_bank.json"
    existing = {}
    if dst.is_file():
        try:
            existing = json.loads(dst.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}
    if not isinstance(existing, dict):
        existing = {"stories": []}

    stories: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in body.splitlines():
        if line.startswith("## "):
            if current:
                stories.append({k: v for k, v in current.items() if k in _STAR_WHITELIST})
            title = line[3:].strip()
            current = {"title": title, "id": re.sub(r"[^\w-]+", "-", title.lower())[:40]}
        elif current is not None and line.startswith("**") and ":**" in line:
            key = line.split("**")[1].lower()
            val = line.split(":**", 1)[-1].strip()
            if key in _STAR_WHITELIST:
                current[key] = val
        elif current is not None and line.startswith("Tags:"):
            tags = [t.strip() for t in line.replace("Tags:", "").split(",") if t.strip()]
            current["tags"] = tags

    if current:
        stories.append({k: v for k, v in current.items() if k in _STAR_WHITELIST})

    if not stories:
        return 0, ["No parseable STAR stories"]

    existing_stories = {s.get("id"): s for s in (existing.get("stories") or []) if isinstance(s, dict)}
    merged_count = 0
    for story in stories:
        sid = story.get("id") or story.get("title")
        if not sid:
            continue
        prev = existing_stories.get(sid, {})
        if prev == story:
            continue
        existing_stories[sid] = {**prev, **story}
        merged_count += 1

    if merged_count == 0:
        return 0, []

    if not dry_run:
        existing["stories"] = list(existing_stories.values())
        existing["obsidian_imported_at"] = datetime.now(timezone.utc).isoformat()
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        append_import_audit(
            file_rel=str(path.relative_to(root)),
            fields=["star_bank.stories"],
            root=root,
        )

    return merged_count, [f"Merged {merged_count} STAR story/stories"]


def import_followups(*, dry_run: bool = True, root: Path | None = None, job_id: str | None = None) -> tuple[int, list[str]]:
    root = root or vault_root()
    pipeline = root / "05-Pipeline"
    if not pipeline.is_dir():
        return 0, []

    paths: list[Path] = []
    if job_id:
        p = followups_path(job_id, root)
        if p.is_file():
            paths.append(p)
    else:
        for sub in pipeline.iterdir():
            fp = sub / "Follow-ups.md"
            if fp.is_file():
                paths.append(fp)

    merged = 0
    changes: list[str] = []
    for path in paths:
        raw = path.read_text(encoding="utf-8", errors="replace")
        fm = _parse_frontmatter(raw)
        jid = fm.get("job_id", "").strip('"') or path.parent.name
        body = _strip_frontmatter(raw)
        items_out: list[dict[str, str]] = []
        sections = re.split(r"^##\s+", body, flags=re.MULTILINE)
        for section in sections[1:]:
            lines = section.splitlines()
            if not lines:
                continue
            label = lines[0].strip()
            rest = "\n".join(lines[1:])
            editable = extract_editable_sections(rest)
            if editable:
                items_out.append({"label": label, "draft_body": editable[0]})

        if not items_out:
            continue

        with session_scope() as session:
            job = session.get(Job, jid)
            if job is None:
                continue
            payload = dict(job.raw_payload or {})
            followups = dict(payload.get("followups") or {})
            existing_items = followups.get("items") or []
            if existing_items == items_out:
                continue
            merged += 1
            changes.append(f"Merged follow-ups for {jid[:8]}")
            if not dry_run:
                followups["items"] = items_out
                followups["obsidian_imported_at"] = datetime.now(timezone.utc).isoformat()
                payload["followups"] = followups
                job.raw_payload = payload
                session.commit()
                append_import_audit(file_rel=str(path.relative_to(root)), fields=["raw_payload.followups"], root=root)

    return merged, changes


def import_hub_user_notes(*, dry_run: bool = True, root: Path | None = None, job_id: str | None = None) -> tuple[int, list[str]]:
    root = root or vault_root()
    jobs_dir = root / "04-Jobs"
    if not jobs_dir.is_dir():
        return 0, []

    merged = 0
    changes: list[str] = []
    hubs: list[tuple[str, Path]] = []
    if job_id:
        for hub_parent in jobs_dir.iterdir():
            if job_id[:8] in hub_parent.name:
                hub = hub_parent / "Hub.md"
                if hub.is_file():
                    hubs.append((job_id, hub))
    else:
        for hub_parent in jobs_dir.iterdir():
            hub = hub_parent / "Hub.md"
            if hub.is_file():
                raw = hub.read_text(encoding="utf-8", errors="replace")
                fm = _parse_frontmatter(raw)
                jid = fm.get("job_id", "").strip('"')
                if not jid:
                    m = re.search(r"job_id:\s*\"([^\"]+)\"", raw)
                    jid = m.group(1) if m else ""
                if jid:
                    hubs.append((jid, hub))

    for jid, hub in hubs:
        notes = extract_user_notes(hub.read_text(encoding="utf-8", errors="replace"))
        if not notes or notes.startswith("_Add your"):
            continue
        with session_scope() as session:
            job = session.get(Job, jid)
            if job is None:
                continue
            payload = dict(job.raw_payload or {})
            if payload.get("user_notes") == notes:
                continue
            merged += 1
            changes.append(f"Synced hub notes → SQLite for {jid[:8]}")
            if not dry_run:
                payload["user_notes"] = notes
                payload["user_notes_imported_at"] = datetime.now(timezone.utc).isoformat()
                job.raw_payload = payload
                session.commit()
                append_import_audit(
                    file_rel=str(hub.relative_to(root)),
                    fields=["raw_payload.user_notes"],
                    root=root,
                )

    return merged, changes


def import_outreach_drafts(*, dry_run: bool = True, root: Path | None = None) -> tuple[int, list[str]]:
    root = root or vault_root()
    pipeline = root / "05-Pipeline"
    if not pipeline.is_dir():
        return 0, []

    from openrole.db.models import Outreach, OutreachStatus

    merged = 0
    changes: list[str] = []
    for job_dir in pipeline.iterdir():
        outreach_dir = job_dir / "Outreach"
        if not outreach_dir.is_dir():
            continue
        for path in outreach_dir.glob("*.md"):
            raw = path.read_text(encoding="utf-8", errors="replace")
            fm = _parse_frontmatter(raw)
            status = fm.get("status", "draft").strip('"')
            if status == "sent":
                continue
            outreach_id = fm.get("outreach_id", "").strip('"')
            body = extract_editable_sections(_strip_frontmatter(raw))
            if not body:
                continue
            draft_body = body[0]
            if not outreach_id:
                continue
            with session_scope() as session:
                row = session.get(Outreach, outreach_id)
                if row is None or row.status == OutreachStatus.SENT:
                    continue
                if row.body == draft_body:
                    continue
                merged += 1
                changes.append(f"Merged outreach draft {outreach_id[:8]}")
                if not dry_run:
                    row.body = draft_body
                    session.commit()
                    append_import_audit(
                        file_rel=str(path.relative_to(root)),
                        fields=["outreach.body"],
                        root=root,
                    )

    return merged, changes


def import_job_status_frontmatter(*, dry_run: bool = True, root: Path | None = None) -> tuple[int, list[str]]:
    """Copy a status he changed in a job's Hub.md into the database.

    The export writes ``synced_status`` next to ``status``. A note counts as his edit only when
    ``status`` differs from ``synced_status``, and it is applied only while OpenRole still has
    ``synced_status`` (otherwise OpenRole changed the role after that export, and OpenRole wins).
    Notes exported before ``synced_status`` existed are left alone: applying their stale
    ``status`` would revive about 1,600 archived roles and turn rejections back into "applied".
    """
    root = root or vault_root()
    jobs_dir = root / "04-Jobs"
    if not jobs_dir.is_dir():
        return 0, []

    updated = 0
    stale = 0
    changes: list[str] = []
    for hub_parent in jobs_dir.iterdir():
        hub = hub_parent / "Hub.md"
        if not hub.is_file():
            continue
        raw = hub.read_text(encoding="utf-8", errors="replace")
        fm = _parse_frontmatter(raw)
        status = fm.get("status", "").strip('"').lower()
        synced = fm.get("synced_status", "").strip('"').lower()
        jid = fm.get("job_id", "").strip('"')
        if not status or status not in _CANONICAL_STATUSES or not jid or status == synced:
            continue
        with session_scope() as session:
            job = session.get(Job, jid)
            if job is None or job.status.value == status:
                continue
            if not synced or job.status.value != synced:
                stale += 1
                continue
            updated += 1
            changes.append(f"Status import {jid[:8]} → {status}")
            if not dry_run:
                job.status = JobStatus(status)
                session.commit()
                append_import_audit(file_rel=str(hub.relative_to(root)), fields=["status"], root=root)

    if stale:
        changes.append(f"Kept OpenRole's status for {stale} role(s) whose note is older than OpenRole's change")
    return updated, changes


def import_career_ops_profile(*, dry_run: bool = True, root: Path | None = None) -> tuple[bool, list[str]]:
    """Vault Profile editable sections → career-ops modes/_profile.md (vault wins on conflict)."""
    cos = career_ops_root()
    if not cos:
        return False, ["career-ops not configured"]

    root = root or vault_root()
    profile_path = root / "02-Profile" / "Profile.md"
    if not profile_path.is_file():
        return False, ["No vault Profile"]

    raw = profile_path.read_text(encoding="utf-8", errors="replace")
    fm = _parse_frontmatter(raw)
    if _check_conflict(profile_path, fm.get("synced_at")):
        conflict_note = f"Vault Profile edited after sync ({profile_path})"
    else:
        conflict_note = ""

    editable = extract_editable_sections(_strip_frontmatter(raw))
    if not editable:
        return False, ["No editable Profile sections"]

    dst = cos / "modes" / "_profile.md"
    block = "\n\n---\n\n## From Obsidian (imported)\n\n" + "\n\n".join(editable) + "\n"
    changes = [f"Would merge Profile → {dst}"]
    if conflict_note:
        changes.append(conflict_note)

    if not dry_run:
        existing = read_text_file(dst, limit=200_000) if dst.is_file() else ""
        merged = existing.rstrip() + block
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(merged, encoding="utf-8")
        append_import_audit(file_rel="02-Profile/Profile.md", fields=["career_ops/_profile.md"], root=root)
        return True, changes
    return True, changes


def run_phase4_import(
    *,
    dry_run: bool = True,
    root: Path | None = None,
    job_id: str | None = None,
) -> Phase4ImportResult:
    result = Phase4ImportResult()
    c, ch = import_contacts(dry_run=dry_run, root=root)
    result.contacts_merged = c
    result.changes.extend(ch)
    s, ch = import_star_bank(dry_run=dry_run, root=root)
    result.star_stories_merged = s
    result.changes.extend(ch)
    f, ch = import_followups(dry_run=dry_run, root=root, job_id=job_id)
    result.followups_merged = f
    result.changes.extend(ch)
    h, ch = import_hub_user_notes(dry_run=dry_run, root=root, job_id=job_id)
    result.hub_notes_merged = h
    result.changes.extend(ch)
    o, ch = import_outreach_drafts(dry_run=dry_run, root=root)
    result.outreach_merged = o
    result.changes.extend(ch)
    st, ch = import_job_status_frontmatter(dry_run=dry_run, root=root)
    result.status_updates = st
    result.changes.extend(ch)
    pw, ch = import_career_ops_profile(dry_run=dry_run, root=root)
    result.profile_cos_written = pw
    result.changes.extend(ch)
    return result
