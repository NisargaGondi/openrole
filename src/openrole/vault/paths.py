"""Vault directory layout and path helpers."""

from __future__ import annotations

import re
from pathlib import Path

from openrole.config import _REPO_ROOT, get_settings

_VAULT_SUBDIRS = (
    "01-MOCs",
    "02-Profile",
    "03-Companies",
    "04-Jobs",
    "05-Pipeline",
    "06-Scout",
    "07-Resumes",
    "08-Evidence",
    "09-People",
    "99-System",
    "Templates",
)


def vault_root() -> Path:
    settings = get_settings()
    raw = (getattr(settings, "obsidian_vault_path", None) or "").strip()
    if raw:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = (_REPO_ROOT / path).resolve()
        return path
    return (_REPO_ROOT / "open-role").resolve()


def ensure_vault_dirs(root: Path | None = None) -> Path:
    root = root or vault_root()
    for name in _VAULT_SUBDIRS:
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def slugify(text: str, *, max_len: int = 60) -> str:
    cleaned = re.sub(r"[^\w\s-]", "", (text or "").lower())
    cleaned = re.sub(r"[\s_-]+", "-", cleaned).strip("-")
    return cleaned[:max_len] or "unknown"


def job_folder_name(job_id: str, company: str, title: str) -> str:
    short = (job_id or "")[:8]
    slug = slugify(f"{company}-{title}", max_len=50)
    return f"{short}-{slug}"


def job_dir(job_id: str, company: str, title: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "04-Jobs" / job_folder_name(job_id, company, title)


def company_note_path(company: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "03-Companies" / f"{slugify(company, max_len=80)}.md"


def manifest_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "sync-manifest.json"


def jobs_dashboard_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "01-MOCs" / "Jobs Dashboard.md"


def profile_note_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "02-Profile" / "Profile.md"


def star_bank_note_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "02-Profile" / "STAR Bank.md"


def scout_runs_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "06-Scout" / "Scout Runs.md"


def scout_intelligence_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "06-Scout" / "Scout Intelligence.md"


def active_pipeline_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "05-Pipeline" / "Active Pipeline.md"


def companies_index_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "01-MOCs" / "Companies Index.md"


def profile_hub_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "01-MOCs" / "Profile Hub.md"


def profile_changelog_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "02-Profile" / "Changelog.md"


def resume_label_dir(label: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "07-Resumes" / slugify(label, max_len=40)


def resume_base_path(label: str, root: Path | None = None) -> Path:
    return resume_label_dir(label, root) / "base.md"


def resume_analysis_export_path(
    label: str,
    job_id: str,
    company: str,
    title: str,
    root: Path | None = None,
) -> Path:
    folder = job_folder_name(job_id, company, title)
    return resume_label_dir(label, root) / "analyses" / f"{folder}.md"


def evidence_snapshot_path(job_id: str, timestamp: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    short = (job_id or "")[:8]
    safe_ts = slugify(timestamp.replace(":", "-"), max_len=24)
    return root / "08-Evidence" / f"{short}-{safe_ts}.md"


def embedding_cache_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "embedding-cache.json"


def pipeline_job_dir(job_id: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "05-Pipeline" / job_id


def application_draft_path(job_id: str, root: Path | None = None) -> Path:
    return pipeline_job_dir(job_id, root) / "Application Draft.md"


def vault_templates_dir(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "Templates"


def contact_note_path(contact_id: str, full_name: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    slug = slugify(full_name, max_len=50)
    short = (contact_id or "")[:8]
    return root / "09-People" / f"{short}-{slug}.md"


def people_index_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "01-MOCs" / "People Index.md"


def followups_path(job_id: str, root: Path | None = None) -> Path:
    return pipeline_job_dir(job_id, root) / "Follow-ups.md"


def outreach_dir(job_id: str, root: Path | None = None) -> Path:
    return pipeline_job_dir(job_id, root) / "Outreach"


def scout_run_detail_path(run_id: str, root: Path | None = None) -> Path:
    root = root or vault_root()
    safe = slugify(run_id, max_len=40)
    return root / "06-Scout" / "runs" / f"{safe}.md"


def master_index_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "Master Index.md"


def health_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "Health.md"


def usage_summary_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "Usage Summary.md"


def import_log_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "import-log.jsonl"


def search_index_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "search-index.json"


def rewrite_history_dir(label: str, root: Path | None = None) -> Path:
    return resume_label_dir(label, root) / "history"


def career_ops_reports_dir(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "career-ops-reports"


def vault_agents_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "AGENTS.md"


def resume_rewrite_history_moc_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "01-MOCs" / "Resume Rewrite History.md"


def scout_funnel_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "Scout Funnel.md"


def what_worked_digest_path(root: Path | None = None) -> Path:
    root = root or vault_root()
    return root / "99-System" / "What Worked Digest.md"

