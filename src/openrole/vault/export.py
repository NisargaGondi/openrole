"""Export OpenRole SQLite + files → Obsidian vault markdown."""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Company, Job, JobStatus
from openrole.db.session import session_scope
from openrole.vault.manifest import SyncManifest
from openrole.vault.paths import (
    active_pipeline_path,
    application_draft_path,
    companies_index_path,
    company_note_path,
    ensure_vault_dirs,
    evidence_snapshot_path,
    job_dir,
    jobs_dashboard_path,
    pipeline_job_dir,
    profile_changelog_path,
    profile_hub_path,
    profile_note_path,
    resume_analysis_export_path,
    resume_base_path,
    scout_runs_path,
    scout_intelligence_path,
    star_bank_note_path,
    vault_root,
    vault_templates_dir,
)
from openrole.vault.util import (
    bullet_list,
    extract_document_texts,
    extract_editable_by_heading,
    md_section,
    merge_editable_section,
    merge_user_notes,
    obsidian_link,
    read_json_file,
    read_text_file,
    safe_dict,
    truncate,
    utc_now_iso,
    wikilink,
    wrap_editable_block,
    wrap_user_notes_section,
    yaml_frontmatter,
)

logger = logging.getLogger(__name__)


@dataclass
class ExportStats:
    written: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


class VaultExporter:
    def __init__(self, root: Path | None = None, *, dry_run: bool = False) -> None:
        self.root = ensure_vault_dirs(root)
        self.dry_run = dry_run
        self.manifest = SyncManifest(self.root)
        self.stats = ExportStats()

    def _write(self, path: Path, content: str) -> bool:
        rel = str(path.relative_to(self.root)).replace("\\", "/")
        if not self.manifest.needs_write(rel, content):
            self.stats.skipped += 1
            return False
        if self.dry_run:
            self.stats.written += 1
            self.manifest.record(rel, content)
            return True
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        self.manifest.record(rel, content)
        self.stats.written += 1
        return True

    def export_all(self, *, workers: int = 8) -> ExportStats:
        self.export_profile()
        self.export_scout_runs()
        export_scout_intelligence_note(root=self.root, dry_run=self.dry_run, manifest=self.manifest, stats=self.stats)
        self.export_resumes()
        with session_scope() as session:
            q = select(Job.id)
            if not get_settings().obsidian_include_archived:
                q = q.where(Job.status.notin_([JobStatus.ARCHIVED, JobStatus.REJECTED]))
            job_ids = list(session.scalars(q))
            company_ids = list(session.scalars(select(Company.id)))
        if workers > 1 and len(job_ids) > 20:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(self.export_job, jid) for jid in job_ids]
                for fut in as_completed(futures):
                    try:
                        fut.result()
                    except Exception as exc:  # noqa: BLE001
                        self.stats.errors.append(str(exc))
        else:
            for jid in job_ids:
                try:
                    self.export_job(jid)
                except Exception as exc:  # noqa: BLE001
                    self.stats.errors.append(f"{jid}: {exc}")
        for cid in company_ids:
            try:
                self.export_company_by_id(cid)
            except Exception as exc:  # noqa: BLE001
                self.stats.errors.append(f"company {cid}: {exc}")
        self.export_active_pipeline()
        self.export_jobs_dashboard()
        self.export_companies_index()
        self.export_profile_hub()
        self.export_templates()
        from openrole.vault.health import write_health
        from openrole.vault.phase4_export import Phase4Exporter

        settings = get_settings()
        if getattr(settings, "obsidian_export_people", True):
            Phase4Exporter(self).export_all_phase4(workers=workers)
        write_health(self.root)
        if not self.dry_run:
            self.manifest.save()
        return self.stats

    def export_profile(self) -> None:
        src = _REPO_ROOT / "data" / "profile.md"
        body = read_text_file(src, limit=100_000) if src.is_file() else "_No profile.md found._"
        if "<!-- openrole:editable -->" not in body:
            body = (
                body.rstrip()
                + "\n\n<!-- openrole:editable -->\n"
                + "_Edit outreach priority and drafting notes here. "
                "Run `python -m openrole.vault.import` to sync back to OpenRole._\n"
                + "<!-- /openrole:editable -->\n"
            )
        fm = {"type": "profile", "source": "openrole/data/profile.md", "synced_at": utc_now_iso()}
        self._write(profile_note_path(self.root), yaml_frontmatter(fm, body))

        changelog_src = _REPO_ROOT / "data" / "profile_changelog.md"
        if changelog_src.is_file():
            cl_body = read_text_file(changelog_src, limit=50_000)
            cl_fm = {"type": "profile_changelog", "synced_at": utc_now_iso()}
            self._write(profile_changelog_path(self.root), yaml_frontmatter(cl_fm, cl_body))

        star_src = _REPO_ROOT / "data" / "star_bank.json"
        star_body = self._render_star_bank(star_src)
        star_fm = {"type": "star_bank", "source": "openrole/data/star_bank.json", "synced_at": utc_now_iso()}
        self._write(star_bank_note_path(self.root), yaml_frontmatter(star_fm, star_body))

    def _render_star_bank(self, path: Path) -> str:
        data = read_json_file(path)
        if not isinstance(data, dict):
            return "_No STAR bank._"
        stories = data.get("stories") or []
        parts = ["# STAR Bank", ""]
        for story in stories[:40]:
            if not isinstance(story, dict):
                continue
            title = story.get("title") or story.get("id") or "Story"
            tags = story.get("tags") or []
            parts.append(f"## {title}")
            if tags:
                parts.append(f"Tags: {', '.join(str(t) for t in tags[:12])}")
            for key in ("situation", "task", "action", "result", "reflection"):
                val = story.get(key)
                if val:
                    parts.append(f"**{key.title()}:** {val}")
            parts.append("")
        return "\n".join(parts)

    def export_scout_runs(self) -> None:
        src = _REPO_ROOT / "data" / "scout_run_log.json"
        runs = read_json_file(src)
        if not isinstance(runs, list):
            runs = []
        parts = ["# Scout Runs", "", f"_Synced {utc_now_iso()}_", ""]
        for run in runs[:30]:
            if not isinstance(run, dict):
                continue
            rid = run.get("run_id") or "run"
            parts.append(f"## {run.get('started_at', rid)}")
            parts.append(f"- Run ID: `{rid}`")
            parts.append(f"- Discovered: {run.get('discovered', '—')}")
            parts.append(f"- Ingested new: {run.get('ingested_new', '—')}")
            parts.append(f"- Skipped low score: {run.get('skipped_low_score', '—')}")
            terms = run.get("search_terms") or []
            if terms:
                parts.append(f"- Terms: {', '.join(str(t) for t in terms[:8])}")
            parts.append("")
        fm = {"type": "scout_runs", "count": len(runs), "synced_at": utc_now_iso()}
        self._write(scout_runs_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))


    def export_job(self, job_id: str) -> None:
        with session_scope() as session:
            job = session.get(Job, job_id)
            if job is None:
                raise ValueError(f"Job not found: {job_id}")
            company_name = job.company.name if job.company else "Unknown"
            company_id = job.company_id
            payload = dict(job.raw_payload or {})
            title = job.title or "Untitled"
            status = job.status.value if job.status else "discovered"
            description = job.description or ""
            source_url = job.source_url or ""
            apply_url = job.apply_url or ""
            locations = list(job.locations or [])

        folder = job_dir(job_id, company_name, title, self.root)
        hub_rel = folder.relative_to(self.root) / "Hub.md"

        self._write_hub(
            folder,
            hub_rel,
            job_id,
            title,
            company_name,
            status,
            description,
            source_url,
            apply_url,
            locations,
            payload,
        )
        self._write_evaluation(folder, job_id, title, company_name, payload)
        self._write_resume_analysis(folder, job_id, title, company_name, payload)
        self._write_apply_resume(folder, job_id, title, company_name, payload)
        self._write_pipeline_runs(folder, job_id, title, company_name, payload)
        self._write_interview_prep(folder, job_id, title, company_name, payload)
        self._write_documents(folder, job_id, title, company_name, payload)
        self._write_application_draft(job_id, title, company_name, payload)
        self._write_followups(job_id, title, company_name, payload)
        self._export_outreach(job_id)
        self._export_job_resume_analyses(job_id, title, company_name, payload)

        if company_id:
            self.export_company_by_id(company_id)

    def _write_hub(
        self,
        folder: Path,
        hub_rel: Path,
        job_id: str,
        title: str,
        company: str,
        status: str,
        description: str,
        source_url: str,
        apply_url: str,
        locations: list[str],
        payload: dict[str, Any],
    ) -> None:
        eval_data = safe_dict(payload.get("evaluation"))
        score = eval_data.get("score") or safe_dict(eval_data.get("machine_summary")).get("score")
        resume_report = safe_dict(payload.get("resume_report"))
        match_score = resume_report.get("match_score")
        scout = safe_dict(payload.get("scout"))

        company_link = obsidian_link(
            company_note_path(company, self.root), self.root, company
        )
        parts = [
            f"# {title}",
            "",
            f"**Company:** {company_link}",
            f"**Status:** `{status}`",
            f"**Job ID:** `{job_id}`",
        ]
        if score is not None:
            parts.append(f"**Eval score:** {score}/5")
        if match_score is not None:
            parts.append(f"**Resume match:** {match_score}/100")
        if source_url:
            parts.append(f"**URL:** {source_url}")
        if apply_url and apply_url != source_url:
            parts.append(f"**Apply:** {apply_url}")
        if locations:
            parts.append(f"**Locations:** {', '.join(str(x) for x in locations[:5])}")

        parts.extend(["", "## Linked notes", ""])
        for name in ("Evaluation", "Resume Analysis", "Apply Resume", "Pipeline Runs", "Interview Prep", "Documents"):
            rel = str((folder / f"{name}.md").relative_to(self.root)).replace("\\", "/").removesuffix(".md")
            parts.append(f"- {wikilink(rel, name)}")
        pipe_rel = str((self.root / "05-Pipeline" / job_id / "Follow-ups.md").relative_to(self.root)).replace("\\", "/").removesuffix(".md")
        draft_rel = str((self.root / "05-Pipeline" / job_id / "Application Draft.md").relative_to(self.root)).replace("\\", "/").removesuffix(".md")
        parts.append(f"- {wikilink(draft_rel, 'Application Draft')}")
        parts.append(f"- {wikilink(pipe_rel, 'Follow-ups')}")

        if scout:
            parts.extend(["", md_section("Scout", truncate(json.dumps(scout, ensure_ascii=False, indent=2), 2000))])

        desc = truncate(description, 4000)
        if desc:
            from openrole.vault.phase4_export import Phase4Exporter
            desc = Phase4Exporter.cap_jd(description)
            parts.extend(["", md_section("Description", desc)])

        liveness = safe_dict(payload.get("liveness"))
        if liveness:
            parts.extend([
                "",
                "## Liveness (read-only)",
                "",
                f"- **Active:** {liveness.get('active', '—')}",
                f"- **ATS vendor:** {liveness.get('ats_vendor') or liveness.get('vendor') or '—'}",
                f"- **Confidence:** {liveness.get('confidence') or '—'}",
            ])

        inbox_dir = _REPO_ROOT / "data" / "agent-inbox"
        if inbox_dir.is_dir():
            briefs = list(inbox_dir.glob(f"*{job_id[:8]}*")) + list(inbox_dir.glob(f"*{job_id}*"))
            if briefs:
                parts.extend(["", "## Agent inbox", ""])
                for brief in briefs[:5]:
                    rel_inbox = str(brief.relative_to(_REPO_ROOT)).replace("\\", "/")
                    parts.append(f"- `{rel_inbox}`")

        cos = payload.get("career_ops") or {}
        if isinstance(cos, dict) and cos.get("report_num"):
            parts.append(f"**career-ops report#:** {cos.get('report_num')}")

        notion_page = payload.get("notion_page_id") or safe_dict(payload.get("notion")).get("page_id")
        if notion_page:
            parts.append(f"**Notion page_id:** `{notion_page}`")

        analyses = safe_dict(payload.get("resume_analyses"))
        if analyses:
            parts.extend(["", "## Resume variants", ""])
            for label in sorted(analyses.keys()):
                base_rel = str(resume_base_path(label, self.root).relative_to(self.root)).replace("\\", "/").removesuffix(".md")
                analysis_rel = (
                    str(resume_analysis_export_path(label, job_id, company, title, self.root).relative_to(self.root))
                    .replace("\\", "/")
                    .removesuffix(".md")
                )
                score = safe_dict(analyses.get(label)).get("match_score")
                suffix = f" ({score}/100)" if score else ""
                parts.append(
                    f"- {wikilink(base_rel, label)} — {wikilink(analysis_rel, f'analysis{suffix}')}"
                )

        parts.append(wrap_user_notes_section())

        fm = {
            "type": "job_hub",
            "job_id": job_id,
            "company": company,
            "title": title,
            "status": status,
            "score": score,
            "match_score": match_score,
            "source_url": source_url,
            "synced_at": utc_now_iso(),
            # What OpenRole wrote: the import applies `status` only when he changed it from this.
            "synced_status": status,
        }
        history = payload.get("match_score_history") or []
        if isinstance(history, list) and history:
            fm["match_score_history"] = history[-10:]
        hub_path = folder / "Hub.md"
        body = "\n".join(parts)
        body = merge_user_notes(hub_path, body)
        self._write(hub_path, yaml_frontmatter(fm, body))

    def _write_followups(self, job_id: str, title: str, company: str, payload: dict) -> None:
        from openrole.vault.phase4_export import Phase4Exporter

        Phase4Exporter(self).export_followups_for_job(job_id, payload)

    def _export_outreach(self, job_id: str) -> None:
        from openrole.vault.phase4_export import Phase4Exporter

        Phase4Exporter(self).export_outreach_for_job(job_id)

    def export_resumes(self) -> None:
        """Export resume variants from DB + CANDIDATE_RESUME_PATHS to 07-Resumes/."""
        from openrole.db.repository import sync_resumes_from_env

        with session_scope() as session:
            resumes = sync_resumes_from_env(session)
            job_rows: list[tuple[str, str, str, dict]] = []
            for job in session.scalars(select(Job)):
                payload = dict(job.raw_payload or {})
                analyses = safe_dict(payload.get("resume_analyses"))
                if analyses:
                    company = job.company.name if job.company else "Unknown"
                    job_rows.append((job.id, job.title or "Role", company, analyses))

        for resume in resumes:
            label = resume.label or "default"
            text = resume.content_text or ""
            if not text.strip():
                continue
            body_parts = [
                f"# {label}",
                "",
                f"**Path:** `{resume.file_path or '—'}`",
                f"**Default:** {'yes' if resume.is_default else 'no'}",
                "",
                md_section("Extracted text", truncate(text, 20_000)),
            ]
            fm = {
                "type": "resume_base",
                "label": label,
                "path": resume.file_path or "",
                "is_default": bool(resume.is_default),
                "synced_at": utc_now_iso(),
            }
            self._write(resume_base_path(label, self.root), yaml_frontmatter(fm, "\n".join(body_parts)))

        for job_id, title, company, analyses in job_rows:
            for label, report in analyses.items():
                if not isinstance(report, dict):
                    continue
                parts = [
                    f"# Analysis — {company} — {title}",
                    "",
                    f"**Resume:** {label}",
                    f"**Match:** {report.get('match_score', '—')}/100",
                    "",
                ]
                if report.get("summary"):
                    parts.append(str(report["summary"]))
                for section, key in (("Strengths", "strengths"), ("Gaps", "gaps"), ("Missing keywords", "missing_keywords")):
                    vals = report.get(key) or []
                    if vals:
                        parts.append(md_section(section, bullet_list([str(v) for v in vals])))
                fm = {
                    "type": "resume_analysis",
                    "job_id": job_id,
                    "resume_label": label,
                    "match_score": report.get("match_score"),
                    "synced_at": utc_now_iso(),
                }
                path = resume_analysis_export_path(label, job_id, company, title, self.root)
                self._write(path, yaml_frontmatter(fm, "\n".join(parts)))

    def _export_job_resume_analyses(
        self,
        job_id: str,
        title: str,
        company: str,
        payload: dict[str, Any],
    ) -> None:
        analyses = safe_dict(payload.get("resume_analyses"))
        for label, report in analyses.items():
            if not isinstance(report, dict):
                continue
            parts = [
                f"# Analysis — {title}",
                "",
                f"**Match:** {report.get('match_score', '—')}/100",
                "",
            ]
            if report.get("summary"):
                parts.append(str(report["summary"]))
            fm = {
                "type": "resume_analysis",
                "job_id": job_id,
                "resume_label": label,
                "match_score": report.get("match_score"),
                "synced_at": utc_now_iso(),
            }
            path = resume_analysis_export_path(label, job_id, company, title, self.root)
            self._write(path, yaml_frontmatter(fm, "\n".join(parts)))

    def export_evidence_snapshot(
        self,
        job_id: str,
        *,
        sources: list[str],
        text: str,
        method: str = "path_a",
        company: str = "",
        title: str = "",
    ) -> Path | None:
        """Write 08-Evidence/{job-id}-{timestamp}.md for resume rewrite audit trail."""
        ts = utc_now_iso()
        path = evidence_snapshot_path(job_id, ts, self.root)
        body_parts = [
            f"# Evidence pack — {company or 'Job'} — {title or job_id[:8]}",
            "",
            f"**Method:** {method}",
            f"**Job ID:** `{job_id}`",
            f"**Captured:** {ts}",
            "",
            md_section("Sources", bullet_list(sources[:60])),
            md_section("Truncated evidence text", truncate(text, 24_000)),
        ]
        fm = {
            "type": "evidence_snapshot",
            "job_id": job_id,
            "method": method,
            "source_count": len(sources),
            "synced_at": ts,
        }
        content = yaml_frontmatter(fm, "\n".join(body_parts))
        self._write(path, content)
        return path if not self.dry_run else None

    def _write_evaluation(self, folder: Path, job_id: str, title: str, company: str, payload: dict) -> None:
        eval_data = safe_dict(payload.get("evaluation"))
        if not eval_data:
            return
        ms = safe_dict(eval_data.get("machine_summary"))
        body_parts = [
            f"# Evaluation — {title}",
            "",
            f"**Score:** {eval_data.get('score') or ms.get('score') or '—'}/5",
            f"**Decision:** {ms.get('final_decision') or eval_data.get('triage') or '—'}",
            f"**Legitimacy:** {eval_data.get('legitimacy_tier') or ms.get('legitimacy_tier') or '—'}",
            "",
        ]
        report_md = eval_data.get("report_markdown") or eval_data.get("deep_report_markdown") or ""
        if report_md:
            body_parts.extend(["## Report", "", report_md, ""])
        else:
            strengths = ms.get("top_strengths") or []
            gaps = ms.get("soft_gaps") or ms.get("hard_stops") or []
            body_parts.extend([
                md_section("Strengths", bullet_list([str(s) for s in strengths])),
                md_section("Gaps", bullet_list([str(g) for g in gaps])),
            ])
        fm = {
            "type": "job_evaluation",
            "job_id": job_id,
            "company": company,
            "title": title,
            "score": eval_data.get("score") or ms.get("score"),
            "synced_at": utc_now_iso(),
        }
        self._write(folder / "Evaluation.md", yaml_frontmatter(fm, "\n".join(body_parts)))

    def _write_resume_analysis(self, folder: Path, job_id: str, title: str, company: str, payload: dict) -> None:
        analyses = safe_dict(payload.get("resume_analyses"))
        primary = safe_dict(payload.get("resume_report"))
        if not analyses and not primary:
            return
        parts = [f"# Resume Analysis — {title}", ""]
        items = list(analyses.values()) if analyses else [primary]
        for report in items:
            if not isinstance(report, dict):
                continue
            label = report.get("resume_label") or "default"
            parts.append(f"## {label} — {report.get('match_score', '—')}/100")
            if report.get("summary"):
                parts.append(str(report["summary"]))
            for section, key in (("Strengths", "strengths"), ("Gaps", "gaps"), ("Missing keywords", "missing_keywords")):
                vals = report.get(key) or []
                if vals:
                    parts.append(md_section(section, bullet_list([str(v) for v in vals])))
            edits = report.get("suggested_edits") or []
            if edits:
                edit_lines = []
                for e in edits[:15]:
                    if isinstance(e, dict):
                        edit_lines.append(f"- **{e.get('section', 'general')}:** {e.get('suggestion') or e.get('issue')}")
                    else:
                        edit_lines.append(f"- {e}")
                parts.append(md_section("Suggested edits", "\n".join(edit_lines)))
            parts.append("")
        fm = {
            "type": "job_resume_analysis",
            "job_id": job_id,
            "company": company,
            "title": title,
            "best_score": primary.get("match_score"),
            "synced_at": utc_now_iso(),
        }
        self._write(folder / "Resume Analysis.md", yaml_frontmatter(fm, "\n".join(parts)))

    def _write_apply_resume(self, folder: Path, job_id: str, title: str, company: str, payload: dict) -> None:
        pack = safe_dict(payload.get("apply_resume"))
        if not pack:
            return
        strongest = safe_dict(pack.get("strongest"))
        updated = safe_dict(pack.get("updated"))
        delta = safe_dict(pack.get("delta"))
        parts = [
            f"# Apply Resume — {title}",
            "",
            f"**Method:** {pack.get('method') or '—'}",
            f"**Generated:** {pack.get('generated_at') or '—'}",
            "",
            md_section(
                "Strongest base",
                f"Score: {strongest.get('match_score', '—')}/100\n\n{strongest.get('summary') or ''}",
            ),
            md_section(
                "Tailored version",
                f"Score: {updated.get('match_score', '—')}/100\n\n{updated.get('summary') or ''}",
            ),
        ]
        if updated.get("html_path"):
            parts.append(f"**HTML:** `{updated['html_path']}`")
        if updated.get("pdf_path"):
            parts.append(f"**PDF:** `{updated['pdf_path']}`")
        layout = safe_dict(pack.get("layout"))
        if layout:
            layout_lines = [
                f"- Font: {layout.get('font_family') or '—'} @ {layout.get('font_size_pt') or '—'}pt",
                f"- Line height: {layout.get('line_height') or '—'}",
                f"- Section gap: {layout.get('section_gap_px') or '—'}px · Item gap: {layout.get('item_gap_px') or '—'}px",
                f"- Page margin: {layout.get('page_margin_in') or '—'}in",
                f"- Fill ratio: {layout.get('fill_ratio') or '—'} · Pages est.: {layout.get('pages_estimate') or '—'}",
            ]
            if layout.get("layout_json"):
                layout_lines.append(f"- Layout JSON: `{layout['layout_json']}`")
            if layout.get("error"):
                layout_lines.append(f"- Fit error: {layout['error']}")
            parts.append(md_section("Layout attributes (page-fit)", "\n".join(layout_lines)))
        keywords = delta.get("jd_keywords") or updated.get("keywords_applied") or []
        if keywords:
            parts.append(md_section("Keywords applied", bullet_list([str(k) for k in keywords])))
        preview = updated.get("text_preview") or strongest.get("text_preview")
        if preview:
            parts.append(md_section("Text preview", truncate(str(preview), 6000)))
        fm = {
            "type": "job_apply_resume",
            "job_id": job_id,
            "company": company,
            "title": title,
            "updated_score": updated.get("match_score"),
            "layout_fill_ratio": (safe_dict(pack.get("layout")) or {}).get("fill_ratio"),
            "layout_line_height": (safe_dict(pack.get("layout")) or {}).get("line_height"),
            "synced_at": utc_now_iso(),
        }
        self._write(folder / "Apply Resume.md", yaml_frontmatter(fm, "\n".join(parts)))

    def _write_pipeline_runs(self, folder: Path, job_id: str, title: str, company: str, payload: dict) -> None:
        runs = payload.get("pipeline_runs") or []
        if not runs:
            return
        parts = [f"# Pipeline Runs — {title}", ""]
        for run in runs[:15]:
            if not isinstance(run, dict):
                continue
            parts.append(f"## {run.get('started_at') or run.get('run_id') or 'run'}")
            for key in ("status", "stage", "pipeline_stage", "error", "stages_completed", "options"):
                if run.get(key) is not None:
                    parts.append(f"- **{key}:** {run[key]}")
            parts.append("")
        fm = {"type": "job_pipeline_runs", "job_id": job_id, "company": company, "title": title, "count": len(runs), "synced_at": utc_now_iso()}
        self._write(folder / "Pipeline Runs.md", yaml_frontmatter(fm, "\n".join(parts)))

    def _write_interview_prep(self, folder: Path, job_id: str, title: str, company: str, payload: dict) -> None:
        prep = safe_dict(payload.get("interview_prep"))
        if not prep:
            return
        markdown = prep.get("markdown") or ""
        if not markdown:
            markdown = truncate(json.dumps(prep, ensure_ascii=False, indent=2), 12000)

        debrief_existing = ""
        prep_path = folder / "Interview Prep.md"
        if prep_path.is_file():
            debrief_existing = extract_editable_by_heading(
                prep_path.read_text(encoding="utf-8", errors="replace"),
                "Interview Debrief",
            )
        debrief_body = debrief_existing or prep.get("debrief_notes") or "_Add debrief notes after each interview round._"
        if "## Interview Debrief" not in markdown:
            markdown = markdown.rstrip() + "\n\n## Interview Debrief\n\n" + wrap_editable_block(str(debrief_body))

        fm = {
            "type": "job_interview_prep",
            "job_id": job_id,
            "company": company,
            "title": title,
            "synced_at": utc_now_iso(),
        }
        content = yaml_frontmatter(fm, markdown)
        content = merge_editable_section(prep_path, content, "Interview Debrief")
        self._write(prep_path, content)

    def _write_application_draft(self, job_id: str, title: str, company: str, payload: dict) -> None:
        draft = safe_dict(payload.get("application_draft"))
        if not draft:
            return
        answers = draft.get("answers") or []
        if not answers and not draft.get("tone_notes"):
            return

        parts = [
            f"# Application Draft — {title}",
            "",
            f"**Company:** {company}",
            f"**Job ID:** `{job_id}`",
            f"**Resume:** {draft.get('resume_label') or '—'}",
            f"**Updated:** {draft.get('updated_at') or draft.get('created_at') or '—'}",
            "",
            "## Form Answers",
            "",
        ]
        for item in answers[:40]:
            if not isinstance(item, dict):
                continue
            question = str(item.get("question") or "Question").strip()
            answer = str(item.get("answer") or "_Draft answer — edit here._").strip()
            parts.append(f"### Q: {question}")
            parts.append(wrap_editable_block(answer))
            parts.append("")

        tone = str(draft.get("tone_notes") or "").strip()
        parts.extend(["## Tone Notes", "", wrap_editable_block(tone or "_Edit tone guidance here._")])

        warnings = draft.get("knockout_warnings") or []
        if warnings:
            parts.extend(["", "## Knock-out warnings (read-only)", ""])
            for w in warnings[:10]:
                if isinstance(w, dict):
                    parts.append(f"- **{w.get('category', 'warn')}:** {w.get('message') or w.get('text')}")

        path = application_draft_path(job_id, self.root)
        pipeline_job_dir(job_id, self.root).mkdir(parents=True, exist_ok=True)
        fm = {
            "type": "application_draft",
            "job_id": job_id,
            "company": company,
            "title": title,
            "answer_count": len(answers),
            "synced_at": utc_now_iso(),
        }
        self._write(path, yaml_frontmatter(fm, "\n".join(parts)))

    def _write_documents(self, folder: Path, job_id: str, title: str, company: str, payload: dict) -> None:
        docs_meta = safe_dict(payload.get("documents"))
        doc_dir = _REPO_ROOT / "data" / "documents" / job_id
        extracts = extract_document_texts(doc_dir)
        if not docs_meta and not extracts:
            return
        parts = [f"# Documents — {title}", ""]
        if docs_meta:
            parts.append("## Metadata")
            for key in ("html_path", "tailored_pdf_path", "cover_letter_path", "generated_at", "source"):
                if docs_meta.get(key):
                    parts.append(f"- **{key}:** `{docs_meta[key]}`")
            parts.append("")
        for item in extracts:
            parts.append(f"## {item['name']} ({item['kind']})")
            parts.append(f"_Path: `data/documents/{job_id}/{item['name']}`_")
            parts.append("")
            parts.append(item["text"])
            parts.append("")
        fm = {"type": "job_documents", "job_id": job_id, "company": company, "title": title, "synced_at": utc_now_iso()}
        self._write(folder / "Documents.md", yaml_frontmatter(fm, "\n".join(parts)))

    def export_company_by_id(self, company_id: str) -> None:
        with session_scope() as session:
            company = session.get(Company, company_id)
            if company is None:
                return
            company_name = company.name
            company_domain = company.domain
            company_industry = company.industry
            job_rows = []
            for job in session.scalars(
                select(Job).where(Job.company_id == company_id).order_by(Job.updated_at.desc())
            ):
                job_rows.append(
                    {
                        "id": job.id,
                        "title": job.title or "Role",
                        "status": job.status.value if job.status else "discovered",
                    }
                )
        self._export_company(
            company_id=company_id,
            name=company_name,
            domain=company_domain,
            industry=company_industry,
            jobs=job_rows,
        )

    def _export_company(
        self,
        *,
        company_id: str,
        name: str,
        domain: str | None,
        industry: str | None,
        jobs: list[dict[str, str]],
    ) -> None:
        path = company_note_path(name, self.root)
        parts = [
            f"# {name}",
            "",
            f"**Domain:** {domain or '—'}",
            f"**Industry:** {industry or '—'}",
            "",
            "## Jobs",
            "",
        ]
        for row in jobs[:50]:
            folder = job_dir(row["id"], name, row["title"], self.root)
            hub_rel = str((folder / "Hub.md").relative_to(self.root)).replace("\\", "/").removesuffix(".md")
            parts.append(f"- {wikilink(hub_rel, row['title'])} — `{row['status']}`")
        fm = {
            "type": "company",
            "company_id": company_id,
            "name": name,
            "domain": domain or "",
            "job_count": len(jobs),
            "synced_at": utc_now_iso(),
        }
        from openrole.vault.phase4_export import Phase4Exporter
        parts = Phase4Exporter(self).enrich_company_note(company_id, parts, jobs)
        self._write(path, yaml_frontmatter(fm, "\n".join(parts)))

    def export_active_pipeline(self) -> None:
        active_statuses = [
            JobStatus.REVIEWING,
            JobStatus.APPLIED,
            JobStatus.ASSESSMENT,
            JobStatus.INTERVIEWING,
            JobStatus.WAITLIST,
            JobStatus.OFFER,
        ]
        with session_scope() as session:
            rows = []
            for job in session.scalars(
                select(Job).where(Job.status.in_(active_statuses)).order_by(Job.updated_at.desc())
            ):
                rows.append(
                    {
                        "id": job.id,
                        "title": job.title or "Role",
                        "status": job.status.value if job.status else "discovered",
                        "company": job.company.name if job.company else "Unknown",
                    }
                )

        parts = ["# Active Pipeline", "", f"_Updated {utc_now_iso()}_ — {len(rows)} jobs_", ""]
        by_status: dict[str, list[dict[str, str]]] = {}
        for row in rows:
            by_status.setdefault(row["status"], []).append(row)

        for status in sorted(by_status.keys()):
            parts.append(f"## {status.title()}")
            for row in by_status[status][:40]:
                folder = job_dir(row["id"], row["company"], row["title"], self.root)
                hub_rel = str((folder / "Hub.md").relative_to(self.root)).replace("\\", "/").removesuffix(".md")
                parts.append(
                    f"- {wikilink(hub_rel, row['company'] + ' — ' + row['title'])}"
                )
            parts.append("")

        fm = {"type": "pipeline", "active_count": len(rows), "synced_at": utc_now_iso()}
        self._write(active_pipeline_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_jobs_dashboard(self) -> None:
        with session_scope() as session:
            rows = []
            for job in session.scalars(select(Job).order_by(Job.updated_at.desc()).limit(300)):
                payload = dict(job.raw_payload or {})
                eval_data = safe_dict(payload.get("evaluation"))
                resume_report = safe_dict(payload.get("resume_report"))
                apply_pack = safe_dict(payload.get("apply_resume"))
                rows.append(
                    {
                        "id": job.id,
                        "title": job.title or "Role",
                        "status": job.status.value if job.status else "discovered",
                        "company": job.company.name if job.company else "Unknown",
                        "eval_score": eval_data.get("score"),
                        "match_score": resume_report.get("match_score"),
                        "has_apply": bool(apply_pack),
                    }
                )

        def _hub_link(row: dict) -> str:
            folder = job_dir(row["id"], row["company"], row["title"], self.root)
            hub_rel = str((folder / "Hub.md").relative_to(self.root)).replace("\\", "/").removesuffix(".md")
            suffix = f" ({row['eval_score']}/5)" if row.get("eval_score") else ""
            label = f"{row['company']} — {row['title']}{suffix}"
            return f"- {wikilink(hub_rel, label)} — `{row['status']}`"

        def _section_lines(items: list[dict]) -> list[str]:
            if not items:
                return ["_None._"]
            return [_hub_link(r) for r in items[:40]]

        reviewing = [r for r in rows if r["status"] == JobStatus.REVIEWING.value]
        discovered = [r for r in rows if r["status"] == JobStatus.DISCOVERED.value and not r.get("eval_score")]
        evaluated = [r for r in rows if r.get("eval_score") and r["status"] in {
            JobStatus.DISCOVERED.value,
            JobStatus.REVIEWING.value,
            JobStatus.ARCHIVED.value,
        }]
        apply_ready = [
            r for r in rows
            if r.get("has_apply") or (r.get("match_score") and int(r["match_score"]) >= 70)
        ]

        parts = [
            "# Jobs Dashboard",
            "",
            "OpenRole Obsidian Brain — synced from SQLite (one-way).",
            "",
            "<!-- Dataview (optional): uncomment if Dataview plugin installed",
            "```dataview",
            "TABLE status, score, match_score",
            "FROM \"04-Jobs\"",
            "WHERE type = \"job_hub\"",
            "SORT score DESC",
            "```",
            "-->",
            "",
            "## Quick links",
            f"- {wikilink('02-Profile/Profile', 'Profile')}",
            f"- {wikilink('01-MOCs/Profile Hub', 'Profile Hub')}",
            f"- {wikilink('01-MOCs/Companies Index', 'Companies Index')}",
            f"- {wikilink('02-Profile/STAR Bank', 'STAR Bank')}",
            f"- {wikilink('05-Pipeline/Active Pipeline', 'Active Pipeline')}",
            f"- {wikilink('06-Scout/Scout Runs', 'Scout Runs')}",
            f"- {wikilink('07-Resumes', 'Resumes')}",
            "",
            f"## Reviewing ({len(reviewing)})",
            "",
        ]
        parts.extend(_section_lines(reviewing))
        parts.extend(["", f"## Evaluated ({len(evaluated)})", ""])
        parts.extend(_section_lines(evaluated))
        parts.extend(["", f"## Apply-ready ({len(apply_ready)})", ""])
        parts.extend(_section_lines(apply_ready))
        parts.extend(["", f"## Discovered ({len(discovered)})", ""])
        parts.extend(_section_lines(discovered))
        parts.extend([
            "",
            "## Recent (all)",
            "",
        ])
        for row in rows[:50]:
            parts.append(_hub_link(row))

        fm = {"type": "moc", "synced_at": utc_now_iso()}
        self._write(jobs_dashboard_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_companies_index(self) -> None:
        from sqlalchemy import func

        with session_scope() as session:
            rows = list(
                session.execute(
                    select(Company, func.count(Job.id))
                    .outerjoin(Job, Job.company_id == Company.id)
                    .group_by(Company.id)
                    .order_by(Company.name)
                ).all()
            )
        parts = [
            "# Companies Index",
            "",
            f"_Updated {utc_now_iso()}_ — {len(rows)} companies_",
            "",
            "<!-- Dataview (optional):",
            "```dataview",
            "TABLE domain, job_count",
            "FROM \"03-Companies\"",
            "WHERE type = \"company\"",
            "SORT file.name ASC",
            "```",
            "-->",
            "",
            "| Company | Domain | Jobs |",
            "|---------|--------|------|",
        ]
        for company, job_count in rows[:200]:
            note_rel = str(company_note_path(company.name, self.root).relative_to(self.root)).replace("\\", "/").removesuffix(".md")
            parts.append(
                f"| {wikilink(note_rel, company.name)} | {company.domain or '—'} | {job_count} |"
            )
        fm = {"type": "moc", "company_count": len(rows), "synced_at": utc_now_iso()}
        self._write(companies_index_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_profile_hub(self) -> None:
        parts = [
            "# Profile Hub",
            "",
            "Central links for candidate context used in LLM calls.",
            "",
            f"- {wikilink('02-Profile/Profile', 'Profile')} — outreach narrative",
            f"- {wikilink('02-Profile/STAR Bank', 'STAR Bank')} — interview stories",
            f"- {wikilink('02-Profile/Changelog', 'Changelog')} — profile edit history",
            f"- {wikilink('07-Resumes', 'Resumes')} — resume variants",
            "",
            "## Import back to OpenRole",
            "",
            "Edit sections marked `<!-- openrole:editable -->` in Profile, Application Draft, or Interview Debrief, then run:",
            "",
            "```bash",
            "python -m openrole.vault.import --dry-run",
            "python -m openrole.vault.import",
            "# Optional live watcher (OBSIDIAN_VAULT_WATCH=true):",
            "python -m openrole.vault.watch",
            "```",
            "",
            "Safe read-back: outreach narrative, form answers, interview debrief notes. "
            "**Never** evaluation scores or fabricated claims.",
        ]
        fm = {"type": "moc", "synced_at": utc_now_iso()}
        self._write(profile_hub_path(self.root), yaml_frontmatter(fm, "\n".join(parts)))

    def export_templates(self) -> None:
        """Copy Dataview-friendly Obsidian templates into vault Templates/."""
        templates = vault_templates_dir(self.root)
        templates.mkdir(parents=True, exist_ok=True)
        template_files = {
            "Job Hub.md": (
                {"type": "template", "template_for": "job_hub"},
                (
                    "# {{title}}\n\n"
                    "**Company:** [[{{company_slug}}|{{company}}]]\n"
                    "**Status:** `{{status}}`\n"
                    "**Job ID:** `{{job_id}}`\n\n"
                    "## Linked notes\n\n"
                    "- [[Evaluation]]\n- [[Resume Analysis]]\n- [[Apply Resume]]\n\n"
                    "## My Notes\n\n"
                    "<!-- user-notes-start -->\n_Add your thoughts here._\n<!-- user-notes-end -->\n\n"
                    "<!-- Dataview (optional):\n"
                    "```dataview\n"
                    "LIST\n"
                    "FROM outgoing([[Hub]])\n"
                    "WHERE file.path != this.file.path\n"
                    "```\n"
                    "-->"
                ),
            ),
            "Pipeline Run.md": (
                {"type": "template", "template_for": "pipeline_run"},
                (
                    "# Pipeline Run — {{title}}\n\n"
                    "**Job ID:** `{{job_id}}`\n"
                    "**Stage:** {{stage}}\n\n"
                    "## Run log\n\n"
                    "<!-- openrole:editable -->\n_Run notes._\n<!-- /openrole:editable -->\n"
                ),
            ),
            "Company.md": (
                {"type": "template", "template_for": "company"},
                (
                    "# {{company}}\n\n"
                    "**Domain:** {{domain}}\n\n"
                    "## Jobs\n\n"
                    "<!-- Dataview (optional):\n"
                    "```dataview\n"
                    "TABLE status, score\n"
                    "FROM \"04-Jobs\"\n"
                    "WHERE company = \"{{company}}\"\n"
                    "SORT score DESC\n"
                    "```\n"
                    "-->"
                ),
            ),
            "Contact.md": (
                {"type": "template", "template_for": "contact"},
                (
                    "# {{name}}\n\n"
                    "**Company:** [[{{company_slug}}|{{company}}]]\n"
                    "**Role:** {{role}}\n\n"
                    "## Outreach notes\n\n"
                    "<!-- openrole:editable -->\n_Contact notes._\n<!-- /openrole:editable -->\n"
                ),
            ),
        }
        for name, (fm, body) in template_files.items():
            self._write(templates / name, yaml_frontmatter(fm, body))



def export_scout_intelligence_note(
    *,
    root: Path | None = None,
    dry_run: bool = False,
    manifest: SyncManifest | None = None,
    stats: ExportStats | None = None,
) -> None:
    """Export deleted-job tombstones + duplicate clusters for scout memory."""
    from openrole.agents.scout_intelligence import load_scout_intelligence

    root = ensure_vault_dirs(root)
    store = load_scout_intelligence(create=False)
    deleted = list(store.get("deleted_jobs") or [])[:80]
    clusters = list(store.get("duplicate_clusters") or [])[:80]

    parts = [
        "# Scout Intelligence",
        "",
        f"_Synced {utc_now_iso()}_",
        "",
        "OpenRole uses this file (and `data/scout_intelligence.json`) to avoid re-ingesting",
        "roles you deleted or duplicate mirrors of the same posting from aggregator sites.",
        "",
        "## Deleted roles (do not re-scout)",
        "",
    ]
    if not deleted:
        parts.append("_None recorded yet._")
    else:
        for row in deleted:
            title = row.get("title") or "Unknown role"
            company = row.get("company") or "Unknown"
            when = row.get("deleted_at") or "—"
            parts.append(f"- **{company}** — {title} _(deleted {when})_")
            urls = row.get("urls") or []
            if urls:
                parts.append(f"  - URLs: `{urls[0]}`")
            ck = row.get("canonical_key")
            if ck:
                parts.append(f"  - canonical: `{ck}`")
        parts.append("")

    parts.extend(["## Duplicate clusters (same role, different listing site)", ""])
    if not clusters:
        parts.append("_None recorded yet._")
    else:
        for row in clusters:
            company = row.get("company") or "Unknown"
            title = row.get("title") or "Unknown role"
            kept = row.get("kept_url") or "—"
            dropped = row.get("dropped_urls") or []
            parts.append(f"- **{company}** — {title}")
            parts.append(f"  - kept: `{kept}`")
            for url in dropped[:3]:
                parts.append(f"  - dropped mirror: `{url}`")
        parts.append("")

    fm = {
        "type": "scout_intelligence",
        "deleted_count": len(deleted),
        "duplicate_count": len(clusters),
        "synced_at": utc_now_iso(),
    }
    content = yaml_frontmatter(fm, "\n".join(parts))
    path = scout_intelligence_path(root)
    rel = str(path.relative_to(root)).replace("\\", "/")
    if manifest is not None and stats is not None:
        if not manifest.needs_write(rel, content):
            stats.skipped += 1
            return
        if not dry_run:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        manifest.record(rel, content)
        stats.written += 1
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def export_vault(
    *,
    full: bool = False,
    job_id: str | None = None,
    dry_run: bool = False,
    workers: int = 8,
) -> ExportStats:
    exporter = VaultExporter(dry_run=dry_run)
    if job_id:
        exporter.export_job(job_id)
        exporter.export_resumes()
        exporter.export_jobs_dashboard()
        exporter.export_active_pipeline()
        exporter.export_companies_index()
        exporter.export_profile_hub()
        exporter.export_templates()
        if not dry_run:
            exporter.manifest.save()
        return exporter.stats
    if full:
        return exporter.export_all(workers=workers)
    exporter.export_profile()
    exporter.export_scout_runs()
    export_scout_intelligence_note(root=exporter.root, dry_run=dry_run, manifest=exporter.manifest, stats=exporter.stats)
    exporter.export_active_pipeline()
    exporter.export_jobs_dashboard()
    if not dry_run:
        exporter.manifest.save()
    return exporter.stats


def export_evidence_snapshot(
    job_id: str,
    *,
    sources: list[str],
    text: str,
    method: str = "path_a",
    company: str = "",
    title: str = "",
) -> Path | None:
    """Convenience wrapper — evidence pack audit trail on Path A / apply save."""
    exporter = VaultExporter()
    path = exporter.export_evidence_snapshot(
        job_id,
        sources=sources,
        text=text,
        method=method,
        company=company,
        title=title,
    )
    exporter.manifest.save()
    return path


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(description="Export OpenRole data to Obsidian vault")
    parser.add_argument("--full", action="store_true", help="Export all jobs and companies")
    parser.add_argument("--job-id", dest="job_id", help="Export a single job by UUID")
    parser.add_argument("--dry-run", action="store_true", help="Compute hashes without writing files")
    parser.add_argument("--workers", type=int, default=8, help="Parallel workers for --full")
    args = parser.parse_args()

    stats = export_vault(full=args.full, job_id=args.job_id, dry_run=args.dry_run, workers=args.workers)
    print(
        json.dumps(
            {
                "vault": str(vault_root()),
                "written": stats.written,
                "skipped": stats.skipped,
                "errors": stats.errors[:20],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
