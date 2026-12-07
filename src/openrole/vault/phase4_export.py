"""Phase 4 vault export extensions — people, outreach, analytics, career-ops mirror."""

from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlalchemy import func, select

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Company, Contact, Job, JobStatus, Outreach, OutreachStatus, UsageEvent
from openrole.db.session import session_scope
from openrole.integrations.career_ops_bridge import career_ops_root
from openrole.vault.paths import (
    career_ops_reports_dir,
    contact_note_path,
    followups_path,
    master_index_path,
    outreach_dir,
    people_index_path,
    resume_rewrite_history_moc_path,
    scout_funnel_path,
    scout_run_detail_path,
    search_index_path,
    usage_summary_path,
    vault_agents_path,
    what_worked_digest_path,
)
from openrole.vault.util import (
    bullet_list,
    md_section,
    obsidian_link,
    read_json_file,
    read_text_file,
    safe_dict,
    truncate,
    utc_now_iso,
    wikilink,
    wrap_editable_block,
    yaml_frontmatter,
)

if TYPE_CHECKING:
    from openrole.vault.export import VaultExporter

_JD_EXPORT_MAX = 8000
_CANONICAL_STATUSES = {s.value for s in JobStatus}


def _redact_email(email: str | None) -> str:
    settings = get_settings()
    if not getattr(settings, "obsidian_redact_emails", False) or not email:
        return email or ""
    local, _, domain = email.partition("@")
    if not domain:
        return email
    masked = (local[:1] + "***") if local else "***"
    return f"{masked}@{domain}"


class Phase4Exporter:
    """Mixin-style helpers for VaultExporter."""

    def __init__(self, exporter: VaultExporter) -> None:
        self.exporter = exporter
        self.root = exporter.root

    def _write(self, path: Path, content: str) -> bool:
        return self.exporter._write(path, content)

    def export_all_phase4(self, *, workers: int = 8) -> None:
        self.export_contacts(workers=workers)
        self.export_outreach_for_all_jobs()
        self.export_followups_for_all_jobs()
        self.export_scout_raw_runs()
        self.export_usage_summary()
        self.export_master_index()
        self.export_people_index()
        self.export_career_ops_mirror()
        self.export_system_notes()
        self.export_analytics()
        self.build_search_index()
        self._prewarm_embeddings()

    def export_contacts(self, *, workers: int = 8) -> None:
        with session_scope() as session:
            contact_ids = list(session.scalars(select(Contact.id)))

        def _one(cid: str) -> None:
            self.export_contact_by_id(cid)

        if workers > 1 and len(contact_ids) > 10:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(_one, cid) for cid in contact_ids]
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except Exception as exc:  # noqa: BLE001
                        self.exporter.stats.errors.append(f"contact: {exc}")
        else:
            for cid in contact_ids:
                try:
                    self.export_contact_by_id(cid)
                except Exception as exc:  # noqa: BLE001
                    self.exporter.stats.errors.append(f"contact {cid}: {exc}")

    def export_contact_by_id(self, contact_id: str) -> None:
        with session_scope() as session:
            contact = session.get(Contact, contact_id)
            if contact is None:
                return
            company = contact.company
            company_name = company.name if company else "Unknown"
            company_id = contact.company_id
            meta = dict(contact.metadata_json or {})
            brief = dict(contact.research_brief or {})
            source_job_id = meta.get("source_job_id")
            source_job_ids = meta.get("source_job_ids") or ([source_job_id] if source_job_id else [])
            job_title = ""
            job_hub_link = ""
            also_role_links: list[str] = []
            if source_job_id:
                job = session.get(Job, source_job_id)
                if job:
                    job_title = job.title or ""
                    from openrole.vault.paths import job_dir

                    hub_rel = str(
                        (job_dir(source_job_id, company_name, job_title, self.root) / "Hub.md")
                        .relative_to(self.root)
                    ).replace("\\", "/").removesuffix(".md")
                    job_hub_link = wikilink(hub_rel, job_title or "Job hub")
            for jid in source_job_ids:
                if jid == source_job_id:
                    continue
                other = session.get(Job, jid)
                if not other:
                    continue
                from openrole.vault.paths import job_dir

                other_title = other.title or jid[:8]
                hub_rel = str(
                    (job_dir(jid, company_name, other_title, self.root) / "Hub.md")
                    .relative_to(self.root)
                ).replace("\\", "/").removesuffix(".md")
                also_role_links.append(wikilink(hub_rel, other_title))

        company_link = obsidian_link(
            self.root / "03-Companies" / f"{company_name}.md",
            self.root,
            company_name,
        ) if company else company_name

        email = contact.email or ""
        if getattr(get_settings(), "obsidian_redact_emails", False):
            email = _redact_email(email)

        parts = [
            f"# {contact.full_name}",
            "",
            f"**Company:** {company_link}",
            f"**Title:** {contact.title or '—'}",
            f"**Email:** {email or '—'}",
            f"**LinkedIn:** {contact.linkedin_url or '—'}",
            f"**Priority:** {contact.priority_rank or '—'}",
        ]
        if contact.priority_reason:
            parts.append(f"**Priority reason:** {contact.priority_reason}")
        if meta.get("stale_for_job"):
            parts.append("**Stale for job:** yes")
        if contact.relevance_score if hasattr(contact, "relevance_score") else None:
            pass
        rel_score = meta.get("relevance_score")
        if rel_score is not None:
            parts.append(f"**Relevance score:** {rel_score}")
        if job_hub_link:
            parts.append(f"**Source job:** {job_hub_link}")
        if also_role_links:
            parts.append(f"**Also relevant for:** {', '.join(also_role_links)}")
        parts.extend(["", "## Outreach notes", "", wrap_editable_block(meta.get("user_notes") or "")])

        if brief:
            parts.extend([
                "",
                "## Research brief (read-only)",
                "",
                f"**Summary:** {brief.get('summary') or '—'}",
            ])
            angles = brief.get("angles") or brief.get("talking_points") or []
            if angles:
                parts.append(md_section("Angles / talking points", bullet_list([str(a) for a in angles])))
            sources = brief.get("sources") or []
            if sources:
                parts.append(md_section("Sources", bullet_list([str(s) for s in sources])))

        fm = {
            "type": "contact",
            "contact_id": contact_id,
            "company": company_name,
            "company_id": company_id,
            "source_job_id": source_job_id or "",
            "source_job_ids": [str(j) for j in source_job_ids if j],
            "priority_rank": contact.priority_rank,
            "stale_for_job": bool(meta.get("stale_for_job")),
            "synced_at": utc_now_iso(),
        }
        path = contact_note_path(contact_id, contact.full_name, self.root)
        self._write(path, yaml_frontmatter(fm, "\n".join(parts)))

    def export_outreach_for_job(self, job_id: str) -> None:
        with session_scope() as session:
            from sqlalchemy.orm import joinedload

            rows = list(
                session.scalars(
                    select(Outreach)
                    .where(Outreach.job_id == job_id)
                    .options(joinedload(Outreach.contact))
                )
            )
            job = session.get(Job, job_id)
            if not rows and job is None:
                return
            company = job.company.name if job and job.company else "Unknown"
            title = job.title if job else "Role"
            row_data = []
            for outreach in rows:
                contact = outreach.contact
                row_data.append({
                    "outreach": outreach,
                    "contact_id": outreach.contact_id,
                    "contact_name": contact.full_name if contact else "Contact",
                    "channel": outreach.channel.value if outreach.channel else "email",
                    "status": outreach.status.value if outreach.status else "draft",
                    "subject": outreach.subject,
                    "body": outreach.body,
                    "validation_notes": dict(outreach.validation_notes or {}),
                    "outreach_id": outreach.id,
                })

        out_dir = outreach_dir(job_id, self.root)
        if not self.exporter.dry_run:
            out_dir.mkdir(parents=True, exist_ok=True)
        for item in row_data:
            name = item["contact_name"]
            slug = re.sub(r"[^\w-]", "-", name.lower())[:40]
            channel = item["channel"]
            fname = f"{slug}-{channel}.md"
            contact_link = ""
            if item["contact_id"]:
                cpath = contact_note_path(item["contact_id"], name, self.root)
                contact_link = obsidian_link(cpath, self.root, name)

            validation = item["validation_notes"]
            quality = validation.get("quality_score") or validation.get("draft_score")

            parts = [
                f"# Outreach — {name}",
                "",
                f"**Channel:** {channel}",
                f"**Status:** `{item['status']}`",
                f"**Contact:** {contact_link or name}",
                f"**Job:** {title} @ {company}",
            ]
            if item["subject"]:
                parts.append(f"**Subject:** {item['subject']}")
            if quality is not None:
                parts.append(f"**Draft quality score:** {quality}/100 (read-only)")
            parts.extend(["", "## Body", "", wrap_editable_block(item["body"] or "")])

            fm = {
                "type": "outreach_draft",
                "outreach_id": item["outreach_id"],
                "contact_id": item["contact_id"],
                "job_id": job_id,
                "channel": channel,
                "status": item["status"],
                "quality_score": quality,
                "synced_at": utc_now_iso(),
            }
            self._write(out_dir / fname, yaml_frontmatter(fm, "\n".join(parts)))

    def export_outreach_for_all_jobs(self) -> None:
        with session_scope() as session:
            job_ids = list(session.scalars(select(Outreach.job_id).where(Outreach.job_id.isnot(None)).distinct()))
        for jid in job_ids:
            if jid:
                try:
                    self.export_outreach_for_job(jid)
                except Exception as exc:  # noqa: BLE001
                    self.exporter.stats.errors.append(f"outreach {jid}: {exc}")

    def export_followups_for_job(self, job_id: str, payload: dict | None = None) -> None:
        if payload is None:
            with session_scope() as session:
                job = session.get(Job, job_id)
                if job is None:
                    return
                payload = dict(job.raw_payload or {})
                company = job.company.name if job.company else "Unknown"
                title = job.title or "Role"
        else:
            with session_scope() as session:
                job = session.get(Job, job_id)
                company = job.company.name if job and job.company else "Unknown"
                title = job.title if job else "Role"

        followups = safe_dict(payload.get("followups"))
        if not followups:
            return

        items = followups.get("items") or followups.get("followups") or []
        parts = [
            f"# Follow-ups — {title}",
            "",
            f"**Company:** {company}",
            f"**Job ID:** `{job_id}`",
            "",
        ]
        for i, item in enumerate(items[:20]):
            if not isinstance(item, dict):
                continue
            label = item.get("label") or item.get("type") or f"Follow-up {i + 1}"
            parts.append(f"## {label}")
            body = item.get("draft_body") or item.get("body") or item.get("message") or ""
            parts.append(wrap_editable_block(body))
            if item.get("gmail_compose_url"):
                parts.append(f"**Gmail compose:** {item['gmail_compose_url']}")
            if item.get("due_at"):
                parts.append(f"**Due:** {item['due_at']}")
            parts.append("")

        fm = {
            "type": "job_followups",
            "job_id": job_id,
            "count": len(items) if isinstance(items, list) else 0,
            "synced_at": utc_now_iso(),
        }
        pipeline_dir = followups_path(job_id, self.root).parent
        pipeline_dir.mkdir(parents=True, exist_ok=True)
        self._write(followups_path(job_id, self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_followups_for_all_jobs(self) -> None:
        with session_scope() as session:
            for job in session.scalars(select(Job)):
                payload = dict(job.raw_payload or {})
                if payload.get("followups"):
                    try:
                        self.export_followups_for_job(job.id, payload)
                    except Exception as exc:  # noqa: BLE001
                        self.exporter.stats.errors.append(f"followups {job.id}: {exc}")

    def export_scout_raw_runs(self) -> None:
        src = _REPO_ROOT / "data" / "scout_run_log.json"
        runs = read_json_file(src)
        if not isinstance(runs, list):
            return
        runs_dir = self.root / "06-Scout" / "runs"
        if not self.exporter.dry_run:
            runs_dir.mkdir(parents=True, exist_ok=True)

        for run in runs[:50]:
            if not isinstance(run, dict):
                continue
            rid = str(run.get("run_id") or "run")
            hits = run.get("raw_hits") or run.get("hits") or []
            parts = [
                f"# Scout run {rid}",
                "",
                f"**Started:** {run.get('started_at') or '—'}",
                f"**Discovered:** {run.get('discovered', '—')}",
                f"**Ingested new:** {run.get('ingested_new', '—')}",
                "",
            ]
            if run.get("career_ops_merge"):
                parts.append(f"**career-ops merge:** {json.dumps(run['career_ops_merge'], ensure_ascii=False)[:500]}")
            if run.get("people_candidates"):
                parts.append(md_section("People discovery candidates (pre-rank)", bullet_list(
                    [str(c) for c in run["people_candidates"][:30]]
                )))
            parts.append("## Raw hits")
            parts.append("")
            if isinstance(hits, list) and hits:
                for hit in hits[:100]:
                    if isinstance(hit, dict):
                        url = hit.get("url") or hit.get("source_url") or "—"
                        score = hit.get("score") or hit.get("relevance_score") or "—"
                        reason = hit.get("filter_reason") or hit.get("skip_reason") or ""
                        src_tag = hit.get("source") or hit.get("scout_source") or "openrole"
                        req = hit.get("req_id") or hit.get("requisition") or ""
                        line = f"- [{src_tag}] score={score} {url}"
                        if req:
                            line += f" req={req}"
                        if reason:
                            line += f" — {reason}"
                        parts.append(line)
                    else:
                        parts.append(f"- {hit}")
            else:
                parts.append("_No per-hit detail in log — aggregate only._")

            fm = {"type": "scout_run_detail", "run_id": rid, "synced_at": utc_now_iso()}
            self._write(scout_run_detail_path(rid, self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_usage_summary(self) -> None:
        with session_scope() as session:
            rows = list(session.scalars(select(UsageEvent).order_by(UsageEvent.created_at.desc()).limit(2000)))

        by_service: dict[str, float] = {}
        by_job: dict[str, float] = {}
        by_step: dict[str, float] = {}
        for row in rows:
            by_service[row.service] = by_service.get(row.service, 0.0) + float(row.est_cost_usd or 0)
            if row.job_id:
                by_job[row.job_id[:8]] = by_job.get(row.job_id[:8], 0.0) + float(row.est_cost_usd or 0)
            if row.pipeline_step:
                by_step[row.pipeline_step] = by_step.get(row.pipeline_step, 0.0) + float(row.est_cost_usd or 0)

        parts = [
            "# Usage Summary",
            "",
            f"_Synced {utc_now_iso()}_ — {len(rows)} events_",
            "",
            md_section("By service (USD est.)", bullet_list(
                [f"{k}: ${v:.4f}" for k, v in sorted(by_service.items(), key=lambda x: -x[1])[:20]]
            )),
            md_section("By pipeline step", bullet_list(
                [f"{k}: ${v:.4f}" for k, v in sorted(by_step.items(), key=lambda x: -x[1])[:20]]
            )),
            md_section("Top jobs by cost", bullet_list(
                [f"`{k}`: ${v:.4f}" for k, v in sorted(by_job.items(), key=lambda x: -x[1])[:15]]
            )),
        ]
        fm = {"type": "usage_summary", "event_count": len(rows), "synced_at": utc_now_iso()}
        self._write(usage_summary_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_master_index(self) -> None:
        lines = ["# Master Index", "", f"_One-line summaries — {utc_now_iso()}_", ""]
        for path in sorted(self.root.rglob("*.md")):
            if path.parts[-2] == ".obsidian" or "99-System" in path.parts:
                continue
            rel = str(path.relative_to(self.root)).replace("\\", "/")
            body = read_text_file(path, limit=500)
            first_line = ""
            for row in body.splitlines():
                row = row.strip()
                if row.startswith("#"):
                    first_line = row.lstrip("#").strip()
                    break
            if not first_line:
                first_line = path.stem
            lines.append(f"- {wikilink(rel.removesuffix('.md'), first_line)}")
        fm = {"type": "master_index", "page_count": len(lines) - 4, "synced_at": utc_now_iso()}
        self._write(master_index_path(self.root), yaml_frontmatter(fm, "\n".join(lines)))

    def export_people_index(self) -> None:
        with session_scope() as session:
            rows = list(
                session.execute(
                    select(Contact, Company.name)
                    .join(Company, Contact.company_id == Company.id)
                    .order_by(Contact.priority_rank.asc().nullslast(), Contact.full_name)
                ).all()
            )
        parts = [
            "# People Index",
            "",
            f"_Updated {utc_now_iso()}_ — {len(rows)} contacts_",
            "",
            "<!-- Dataview (optional):",
            "```dataview",
            "TABLE company, title, priority_rank, stale_for_job",
            'FROM "09-People"',
            'WHERE type = "contact"',
            "SORT priority_rank ASC",
            "```",
            "-->",
            "",
            "| Contact | Company | Title | Priority |",
            "|---------|---------|-------|----------|",
        ]
        for contact, company_name in rows[:300]:
            cpath = contact_note_path(contact.id, contact.full_name, self.root)
            note_rel = str(cpath.relative_to(self.root)).replace("\\", "/").removesuffix(".md")
            parts.append(
                f"| {wikilink(note_rel, contact.full_name)} | {company_name} | {contact.title or '—'} | {contact.priority_rank or '—'} |"
            )
        fm = {"type": "moc", "contact_count": len(rows), "synced_at": utc_now_iso()}
        self._write(people_index_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_career_ops_mirror(self) -> None:
        cos = career_ops_root()
        if not cos:
            return
        profile_dir = self.root / "02-Profile"
        profile_dir.mkdir(parents=True, exist_ok=True)
        for src_name, dst_name in (("cv.md", "career-ops-cv.md"), ("article-digest.md", "career-ops-article-digest.md")):
            src = cos / src_name
            if src.is_file():
                body = read_text_file(src, limit=100_000)
                fm = {"type": "career_ops_mirror", "source": str(src), "read_only": True, "synced_at": utc_now_iso()}
                self._write(profile_dir / dst_name, yaml_frontmatter(fm, body))

        reports_src = cos / "reports"
        reports_dst = career_ops_reports_dir(self.root)
        reports_dst.mkdir(parents=True, exist_ok=True)
        if reports_src.is_dir():
            for report in sorted(reports_src.glob("*.md"))[:200]:
                body = read_text_file(report, limit=50_000)
                fm = {"type": "career_ops_report", "source": report.name, "read_only": True, "synced_at": utc_now_iso()}
                self._write(reports_dst / report.name, yaml_frontmatter(fm, body))

    def export_system_notes(self) -> None:
        agents_body = (
            "# OpenRole Vault — Agent Maintainer Guide\n\n"
            "This vault is a **compiled knowledge wiki** for job search. SQLite is authoritative for "
            "scores and pipeline state; the vault owns narrative, cross-links, and user edits.\n\n"
            "## Safe to edit (import back)\n\n"
            "- `<!-- openrole:editable -->` blocks in Profile, contacts, follow-ups, outreach drafts\n"
            "- `<!-- user-notes-start -->` in job Hub **My Notes**\n"
            "- Application Draft form answers and tone notes\n"
            "- Interview Debrief section\n"
            "- STAR Bank stories (whitelisted fields only)\n\n"
            "## Never import\n\n"
            "- Evaluation scores, match scores, legitimacy tiers\n"
            "- Fabricated claims not in source files\n\n"
            "## Commands\n\n"
            "```bash\n"
            "python -m openrole.vault export --full\n"
            "python -m openrole.vault.import\n"
            "python -m openrole.vault.lint\n"
            "python -m openrole.vault.watch\n"
            "```\n"
        )
        fm = {"type": "agents_guide", "synced_at": utc_now_iso()}
        self._write(vault_agents_path(self.root), yaml_frontmatter(fm, agents_body))

        history_parts = [
            "# Resume Rewrite History",
            "",
            "Audit trail for Path A / cursor rewrites and evidence packs.",
            "",
            f"- {wikilink('08-Evidence', 'Evidence snapshots')}",
            "",
        ]
        resumes_dir = self.root / "07-Resumes"
        if resumes_dir.is_dir():
            for label_dir in sorted(resumes_dir.iterdir()):
                if not label_dir.is_dir():
                    continue
                hist = label_dir / "history"
                if hist.is_dir():
                    for note in sorted(hist.glob("*.md"))[:20]:
                        rel = str(note.relative_to(self.root)).replace("\\", "/").removesuffix(".md")
                        history_parts.append(f"- {wikilink(rel, note.stem)}")
        fm = {"type": "moc", "synced_at": utc_now_iso()}
        self._write(resume_rewrite_history_moc_path(self.root), yaml_frontmatter(fm, "\n".join(history_parts)))

    def export_analytics(self) -> None:
        self._export_scout_funnel()
        self._export_what_worked_digest()

    def _export_scout_funnel(self) -> None:
        src = read_json_file(_REPO_ROOT / "data" / "scout_run_log.json")
        runs = src if isinstance(src, list) else []
        parts = ["# Scout Funnel", "", f"_Updated {utc_now_iso()}_", ""]
        for run in runs[:12]:
            if not isinstance(run, dict):
                continue
            parts.append(
                f"- **{run.get('started_at', 'run')}**: discovered={run.get('discovered', '—')} "
                f"ingested={run.get('ingested_new', '—')} skipped_low={run.get('skipped_low_score', '—')}"
            )
        fm = {"type": "scout_funnel", "run_count": len(runs), "synced_at": utc_now_iso()}
        self._write(scout_funnel_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def _export_what_worked_digest(self) -> None:
        """Monthly digest from high-score applies + user hub notes — no invented claims."""
        parts = [
            "# What Worked Digest",
            "",
            "_User-authored notes and high-score pipeline rows only — no LLM synthesis._",
            "",
        ]
        with session_scope() as session:
            for job in session.scalars(
                select(Job).where(Job.status.in_([JobStatus.APPLIED, JobStatus.INTERVIEWING, JobStatus.OFFER]))
                .order_by(Job.updated_at.desc())
                .limit(30)
            ):
                payload = dict(job.raw_payload or {})
                eval_score = safe_dict(payload.get("evaluation")).get("score")
                if eval_score and float(eval_score) < 3.5:
                    continue
                company = job.company.name if job.company else "Unknown"
                from openrole.vault.context import load_user_notes_for_job

                notes = load_user_notes_for_job(job.id)
                if not notes or notes.startswith("_Add your"):
                    continue
                parts.append(f"## {company} — {job.title}")
                parts.append(notes[:2000])
                parts.append("")
        fm = {"type": "what_worked", "synced_at": utc_now_iso()}
        self._write(what_worked_digest_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def build_search_index(self) -> None:
        entries: list[dict[str, Any]] = []
        for path in self.root.rglob("*.md"):
            if ".obsidian" in path.parts:
                continue
            rel = str(path.relative_to(self.root)).replace("\\", "/")
            text = read_text_file(path, limit=2000)
            entries.append({"path": rel, "preview": text[:400]})
        payload = {"version": 1, "built_at": utc_now_iso(), "count": len(entries), "entries": entries[:2000]}
        idx_path = search_index_path(self.root)
        if not self.exporter.dry_run:
            idx_path.parent.mkdir(parents=True, exist_ok=True)
            idx_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        else:
            self.exporter.stats.written += 1

    def _prewarm_embeddings(self) -> None:
        from openrole.vault.embeddings import EmbeddingCache, vector_search_enabled
        from openrole.vault.prewarm import prewarm_changed_files

        if not vector_search_enabled():
            return
        try:
            prewarm_changed_files(self.root, EmbeddingCache(self.root), self.exporter.manifest)
        except Exception:
            pass

    def export_rewrite_history(
        self,
        label: str,
        job_id: str,
        company: str,
        title: str,
        *,
        method: str,
        metadata: dict[str, Any],
    ) -> None:
        from openrole.vault.paths import rewrite_history_dir

        hist_dir = rewrite_history_dir(label, self.root)
        hist_dir.mkdir(parents=True, exist_ok=True)
        ts = utc_now_iso().replace(":", "-")
        slug = re.sub(r"[^\w-]+", "-", f"{company}-{title}".lower())[:40]
        path = hist_dir / f"{slug}-{ts}.md"
        parts = [
            f"# Rewrite — {company} — {title}",
            "",
            f"**Method:** {method}",
            f"**Job ID:** `{job_id}`",
            f"**Resume label:** {label}",
            "",
            md_section("Metadata", truncate(json.dumps(metadata, ensure_ascii=False, indent=2), 4000)),
        ]
        fm = {"type": "rewrite_history", "job_id": job_id, "label": label, "method": method, "synced_at": utc_now_iso()}
        self._write(path, yaml_frontmatter(fm, "\n".join(parts)))

    def enrich_company_note(self, company_id: str, base_parts: list[str], job_rows: list[dict]) -> list[str]:
        with session_scope() as session:
            company = session.get(Company, company_id)
            if company is None:
                return base_parts
            contact_count = session.scalar(
                select(func.count()).select_from(Contact).where(Contact.company_id == company_id)
            )
            draft_count = session.scalar(
                select(func.count())
                .select_from(Outreach)
                .join(Contact, Outreach.contact_id == Contact.id)
                .where(Contact.company_id == company_id)
                .where(Outreach.status == OutreachStatus.DRAFT)
            )
        idx = 3
        if company.employee_count:
            base_parts.insert(idx, f"**Employees:** {company.employee_count}")
            idx += 1
        base_parts.insert(idx, f"**Contacts:** {contact_count or 0} | **Pending outreach:** {draft_count or 0}")
        return base_parts

    @staticmethod
    def cap_jd(description: str) -> str:
        if len(description) <= _JD_EXPORT_MAX:
            return description
        return (
            truncate(description, _JD_EXPORT_MAX)
            + "\n\n_Full text stored in SQLite `jobs.description`._"
        )
