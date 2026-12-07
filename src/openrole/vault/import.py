"""Safe read-back: Obsidian vault → OpenRole user-layer files + job payloads.

Whitelisted fields only — never imports evaluation scores or fabricated claims.

CLI: python -m openrole.vault.import [--dry-run] [--job-id UUID]
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Application, Job
from openrole.db.session import session_scope
from openrole.integrations.career_ops_bridge import career_ops_root
from openrole.vault.paths import (
    application_draft_path,
    job_dir,
    profile_changelog_path,
    profile_note_path,
    vault_root,
)
from openrole.vault.util import (
    extract_editable_by_heading,
    extract_editable_sections,
    read_text_file,
    wrap_editable_block,
)

_FORBIDDEN_PATTERNS = (
    re.compile(r"eval\s*score", re.I),
    re.compile(r"match_score", re.I),
    re.compile(r"legitimacy", re.I),
    re.compile(r"\b\d\.\d/5\b"),
)

_QUESTION_HEADING_RE = re.compile(r"^###\s+Q:\s*(.+)$", re.MULTILINE)


@dataclass
class ImportResult:
    dry_run: bool = True
    profile_written: bool = False
    changelog_written: bool = False
    application_drafts_merged: int = 0
    interview_debriefs_merged: int = 0
    contacts_merged: int = 0
    star_stories_merged: int = 0
    followups_merged: int = 0
    hub_notes_merged: int = 0
    outreach_merged: int = 0
    status_updates: int = 0
    profile_path: str = ""
    changes: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text
    return parts[2].lstrip("\n")


def _contains_forbidden_claims(text: str) -> bool:
    return any(p.search(text) for p in _FORBIDDEN_PATTERNS)


def _merge_profile_body(vault_body: str, existing: str) -> tuple[str, list[str]]:
    """Merge editable vault sections into data/profile.md."""
    changes: list[str] = []
    editable = extract_editable_sections(vault_body)
    if editable:
        merged = existing.rstrip() + "\n\n---\n\n## From Obsidian (editable import)\n\n"
        merged += "\n\n".join(editable)
        changes.append(f"Merged {len(editable)} editable section(s) from vault")
        return merged + "\n", changes

    body = vault_body.strip()
    if _contains_forbidden_claims(body):
        return existing, []

    if body and body != existing.strip() and len(body) > 80:
        changes.append("Imported full profile body from vault Profile note")
        return body + "\n", changes
    return existing, changes


def _parse_application_draft_note(body: str) -> dict[str, str | list[dict[str, str]]]:
    """Extract whitelisted form answers from Application Draft.md editable blocks."""
    answers: list[dict[str, str]] = []
    tone_notes = extract_editable_by_heading(body, "Tone Notes")

    form_section_match = re.search(r"^##\s+Form Answers\s*$", body, re.MULTILINE | re.IGNORECASE)
    if form_section_match:
        rest = body[form_section_match.end() :]
        next_h2 = re.search(r"^##\s+", rest, re.MULTILINE)
        form_block = rest[: next_h2.start()] if next_h2 else rest
        headings = list(_QUESTION_HEADING_RE.finditer(form_block))
        for i, match in enumerate(headings):
            question = match.group(1).strip()
            start = match.end()
            end = headings[i + 1].start() if i + 1 < len(headings) else len(form_block)
            section = form_block[start:end]
            editable = extract_editable_sections(section)
            if not editable:
                continue
            answer = editable[0].strip()
            placeholder = "_Draft answer — edit here._"
            if answer and answer != placeholder:
                answers.append({"question": question, "answer": answer})

    return {"answers": answers, "tone_notes": tone_notes}


def _merge_application_draft(existing: dict, imported: dict) -> tuple[dict, bool]:
    """Merge imported answers into existing draft — only editable user content."""
    if not imported.get("answers") and not imported.get("tone_notes"):
        return existing, False

    merged = dict(existing)
    changed = False
    existing_answers = {
        a.get("question"): a
        for a in (merged.get("answers") or [])
        if isinstance(a, dict) and a.get("question")
    }

    for item in imported.get("answers") or []:
        if not isinstance(item, dict):
            continue
        q = item.get("question")
        ans = item.get("answer")
        if not q or not ans:
            continue
        prev = existing_answers.get(q, {})
        if prev.get("answer") == ans:
            continue
        existing_answers[q] = {**prev, "question": q, "answer": ans, "notes": prev.get("notes") or "Imported from Obsidian"}
        changed = True

    if changed:
        merged["answers"] = list(existing_answers.values())

    tone = (imported.get("tone_notes") or "").strip()
    placeholder = "_Edit tone guidance here._"
    if tone and tone != placeholder and tone != merged.get("tone_notes"):
        merged["tone_notes"] = tone
        changed = True

    if changed:
        merged["obsidian_imported_at"] = datetime.now(timezone.utc).isoformat()
    return merged, changed


def import_application_drafts(
    *,
    dry_run: bool = True,
    root: Path | None = None,
    job_id: str | None = None,
) -> tuple[int, list[str]]:
    """Import form answers from 05-Pipeline/{job-id}/Application Draft.md."""
    root = root or vault_root()
    pipeline_dir = root / "05-Pipeline"
    if not pipeline_dir.is_dir():
        return 0, ["No 05-Pipeline directory"]

    draft_paths: list[Path] = []
    if job_id:
        path = application_draft_path(job_id, root)
        if path.is_file():
            draft_paths.append(path)
    else:
        for sub in pipeline_dir.iterdir():
            if sub.is_dir():
                candidate = sub / "Application Draft.md"
                if candidate.is_file():
                    draft_paths.append(candidate)

    merged_count = 0
    changes: list[str] = []

    for path in draft_paths:
        raw = path.read_text(encoding="utf-8", errors="replace")
        body = _strip_frontmatter(raw)
        if _contains_forbidden_claims(body):
            changes.append(f"Skipped {path.name} — forbidden score patterns")
            continue

        job_id_match = re.search(r"\*\*Job ID:\*\*\s*`([^`]+)`", body)
        jid = job_id_match.group(1) if job_id_match else path.parent.name
        imported = _parse_application_draft_note(body)
        if not imported.get("answers") and not imported.get("tone_notes"):
            continue

        with session_scope() as session:
            job = session.get(Job, jid)
            if job is None:
                changes.append(f"Job not found for draft: {jid[:8]}")
                continue
            payload = dict(job.raw_payload or {})
            existing_draft = payload.get("application_draft") if isinstance(payload.get("application_draft"), dict) else {}
            merged, changed = _merge_application_draft(existing_draft, imported)
            if not changed:
                continue

            merged_count += 1
            changes.append(f"Merged application draft for {jid[:8]} ({len(imported.get('answers') or [])} answers)")

            if not dry_run:
                payload["application_draft"] = merged
                job.raw_payload = payload
                from sqlalchemy import select

                app = session.scalar(
                    select(Application).where(Application.job_id == jid).order_by(Application.created_at.desc())
                )
                if app is not None and app.answers_json:
                    app_json = dict(app.answers_json)
                    app_json["answers"] = merged.get("answers") or app_json.get("answers")
                    app_json["tone_notes"] = merged.get("tone_notes") or app_json.get("tone_notes")
                    app.answers_json = app_json
                session.commit()

    return merged_count, changes


def import_interview_debriefs(
    *,
    dry_run: bool = True,
    root: Path | None = None,
    job_id: str | None = None,
) -> tuple[int, list[str]]:
    """Import user debrief notes from Interview Prep.md editable section."""
    root = root or vault_root()
    jobs_dir = root / "04-Jobs"
    if not jobs_dir.is_dir():
        return 0, ["No 04-Jobs directory"]

    merged_count = 0
    changes: list[str] = []
    prep_files: list[tuple[str, Path]] = []

    if job_id:
        with session_scope() as session:
            job = session.get(Job, job_id)
            if job is None:
                return 0, [f"Job not found: {job_id}"]
            company = job.company.name if job.company else "Unknown"
            title = job.title or "Role"
            prep_files.append((job_id, job_dir(job_id, company, title, root) / "Interview Prep.md"))
    else:
        for hub_parent in jobs_dir.iterdir():
            prep = hub_parent / "Interview Prep.md"
            if prep.is_file():
                raw = prep.read_text(encoding="utf-8", errors="replace")
                body = _strip_frontmatter(raw)
                m = re.search(r"\*\*Job ID:\*\*\s*`([^`]+)`", body) or re.search(r"job_id:\s*\"([^\"]+)\"", raw)
                jid = m.group(1) if m else ""
                if not jid:
                    fm_match = re.search(r"^job_id:\s*\"([^\"]+)\"", raw, re.MULTILINE)
                    jid = fm_match.group(1) if fm_match else hub_parent.name[:36]
                prep_files.append((jid, prep))

    placeholder = "_Add debrief notes after each interview round._"

    for jid, prep_path in prep_files:
        if not prep_path.is_file() or not jid:
            continue
        raw = prep_path.read_text(encoding="utf-8", errors="replace")
        body = _strip_frontmatter(raw)
        debrief = extract_editable_by_heading(body, "Interview Debrief")
        if not debrief or debrief == placeholder:
            continue
        if _contains_forbidden_claims(debrief):
            changes.append(f"Skipped debrief for {jid[:8]} — forbidden patterns")
            continue

        with session_scope() as session:
            job = session.get(Job, jid)
            if job is None:
                continue
            payload = dict(job.raw_payload or {})
            prep = dict(payload.get("interview_prep") or {}) if isinstance(payload.get("interview_prep"), dict) else {}
            if prep.get("debrief_notes") == debrief:
                continue

            merged_count += 1
            changes.append(f"Imported interview debrief for {jid[:8]} ({len(debrief)} chars)")

            if not dry_run:
                prep["debrief_notes"] = debrief
                prep["debrief_imported_at"] = datetime.now(timezone.utc).isoformat()
                payload["interview_prep"] = prep
                job.raw_payload = payload

                company = job.company.name if job.company else "Unknown"
                title = job.title or "Role"
                out_dir = _REPO_ROOT / "data" / "interview_prep"
                out_dir.mkdir(parents=True, exist_ok=True)
                flat_path = out_dir / f"{jid}.md"
                debrief_block = (
                    f"\n\n## Interview Debrief (user notes)\n\n"
                    f"{wrap_editable_block(debrief).strip()}\n"
                )
                if flat_path.is_file():
                    existing = flat_path.read_text(encoding="utf-8", errors="replace")
                    if "## Interview Debrief" in existing:
                        existing = re.sub(
                            r"\n## Interview Debrief[\s\S]*$",
                            debrief_block.rstrip(),
                            existing,
                        )
                        flat_path.write_text(existing + "\n", encoding="utf-8")
                    else:
                        flat_path.write_text(existing.rstrip() + debrief_block, encoding="utf-8")
                else:
                    flat_path.write_text(
                        f"# Interview Prep — {company} · {title}\n{debrief_block}",
                        encoding="utf-8",
                    )

                cos_root = career_ops_root()
                if cos_root:
                    slug = re.sub(r"[^a-z0-9]+", "-", f"{company}-{title}".lower()).strip("-")[:80]
                    cos_path = cos_root / "interview-prep" / f"{slug}.md"
                    if cos_path.parent.is_dir():
                        if cos_path.is_file():
                            existing = cos_path.read_text(encoding="utf-8", errors="replace")
                            if "## Interview Debrief" in existing:
                                existing = re.sub(
                                    r"\n## Interview Debrief[\s\S]*$",
                                    debrief_block.rstrip(),
                                    existing,
                                )
                                cos_path.write_text(existing + "\n", encoding="utf-8")
                            else:
                                cos_path.write_text(existing.rstrip() + debrief_block, encoding="utf-8")

                session.commit()

    return merged_count, changes


def import_from_vault(
    *,
    dry_run: bool = True,
    root: Path | None = None,
    job_id: str | None = None,
) -> ImportResult:
    """Read whitelisted fields from Obsidian → OpenRole data layer."""
    root = root or vault_root()
    result = ImportResult(dry_run=dry_run)
    profile_src = profile_note_path(root)
    changelog_src = profile_changelog_path(root)
    profile_dst = _REPO_ROOT / "data" / "profile.md"
    changelog_dst = _REPO_ROOT / "data" / "profile_changelog.md"

    if profile_src.is_file():
        vault_raw = profile_src.read_text(encoding="utf-8", errors="replace")
        vault_body = _strip_frontmatter(vault_raw)
        if _contains_forbidden_claims(vault_body):
            result.skipped.append("Vault profile contains evaluation-score patterns — skipped")
        else:
            existing = read_text_file(profile_dst, limit=200_000) if profile_dst.is_file() else ""
            merged, changes = _merge_profile_body(vault_body, existing)
            result.changes.extend(changes)
            result.profile_path = str(profile_dst)
            if merged != existing and changes:
                result.profile_written = True
                if not dry_run:
                    profile_dst.parent.mkdir(parents=True, exist_ok=True)
                    profile_dst.write_text(merged, encoding="utf-8")
    else:
        result.skipped.append(f"No vault profile at {profile_src}")

    if changelog_src.is_file():
        cl_body = _strip_frontmatter(changelog_src.read_text(encoding="utf-8", errors="replace"))
        if cl_body.strip() and not _contains_forbidden_claims(cl_body):
            result.changelog_written = True
            if not dry_run:
                changelog_dst.write_text(cl_body.strip() + "\n", encoding="utf-8")
            result.changes.append("Imported profile changelog")

    draft_count, draft_changes = import_application_drafts(dry_run=dry_run, root=root, job_id=job_id)
    result.application_drafts_merged = draft_count
    result.changes.extend(draft_changes)

    debrief_count, debrief_changes = import_interview_debriefs(dry_run=dry_run, root=root, job_id=job_id)
    result.interview_debriefs_merged = debrief_count
    result.changes.extend(debrief_changes)

    from openrole.vault.phase4_import import run_phase4_import

    settings = get_settings()
    if (
        getattr(settings, "obsidian_import_star", True)
        or getattr(settings, "obsidian_import_hub_notes", True)
        or getattr(settings, "obsidian_import_status", True)
    ):
        p4 = run_phase4_import(dry_run=dry_run, root=root, job_id=job_id)
        result.contacts_merged = p4.contacts_merged
        result.star_stories_merged = p4.star_stories_merged
        result.followups_merged = p4.followups_merged
        result.hub_notes_merged = p4.hub_notes_merged
        result.outreach_merged = p4.outreach_merged
        result.status_updates = p4.status_updates
        result.changes.extend(p4.changes)

    return result


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Import whitelisted fields from Obsidian vault")
    parser.add_argument("--dry-run", action="store_true", help="Preview changes without writing")
    parser.add_argument("--job-id", dest="job_id", help="Import only for a specific job UUID")
    args = parser.parse_args()

    result = import_from_vault(dry_run=args.dry_run, job_id=args.job_id)
    print(
        json.dumps(
            {
                "dry_run": result.dry_run,
                "profile_written": result.profile_written,
                "changelog_written": result.changelog_written,
                "application_drafts_merged": result.application_drafts_merged,
                "interview_debriefs_merged": result.interview_debriefs_merged,
                "contacts_merged": result.contacts_merged,
                "star_stories_merged": result.star_stories_merged,
                "followups_merged": result.followups_merged,
                "hub_notes_merged": result.hub_notes_merged,
                "outreach_merged": result.outreach_merged,
                "status_updates": result.status_updates,
                "profile_path": result.profile_path,
                "changes": result.changes,
                "skipped": result.skipped,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
