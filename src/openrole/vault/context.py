"""Load Obsidian vault markdown for LLM prompt injection."""

from __future__ import annotations

import logging
from pathlib import Path

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from sqlalchemy import select

from openrole.config import _REPO_ROOT, get_settings
from openrole.db.models import Job, JobStatus
from openrole.db.session import session_scope
from openrole.vault.paths import (
    active_pipeline_path,
    application_draft_path,
    followups_path,
    job_dir,
    profile_note_path,
    scout_runs_path,
    star_bank_note_path,
    vault_root,
)
from openrole.vault.embeddings import vector_search_enabled
from openrole.vault.search import load_search_snippets
from openrole.vault.util import extract_user_notes, read_text_file, truncate

logger = logging.getLogger(__name__)

_DEFAULT_CHAR_BUDGET = 12_000
_PRIORITY_FILES = (
    "Hub.md",
    "Evaluation.md",
    "Apply Resume.md",
    "Resume Analysis.md",
    "Interview Prep.md",
    "Pipeline Runs.md",
    "Documents.md",
)

_AGENT_CHAR_BUDGETS = {
    "evaluate": 14_000,
    "outreach": 10_000,
    "resume_rewrite": 16_000,
    "ingestion": 8_000,
    "default": 12_000,
}


def agent_char_budget(agent: str | None = None) -> int:
    settings = get_settings()
    default = int(getattr(settings, "obsidian_vault_context_chars", _DEFAULT_CHAR_BUDGET))
    if not agent:
        return default
    return _AGENT_CHAR_BUDGETS.get(agent, default)


def expand_query(query: str, *, job_id: str | None = None) -> str:
    """Append company, title, department, top JD keywords to search query."""
    if not job_id:
        return query
    try:
        with session_scope() as session:
            job = session.get(Job, job_id)
            if job is None:
                return query
            company = job.company.name if job.company else ""
            title = job.title or ""
            dept = job.department or ""
            desc = (job.description or "")[:500]
        tokens = [t for t in (company, title, dept) if t]
        if desc:
            import re
            kws = re.findall(r"[A-Za-z][A-Za-z0-9+#./-]{2,}", desc.lower())[:8]
            tokens.extend(kws)
        extra = " ".join(tokens)
        return f"{query} {extra}".strip() if extra else query
    except Exception:
        return query


def _vault_enabled() -> bool:
    settings = get_settings()
    return bool(getattr(settings, "obsidian_vault_context", True))


def _strip_frontmatter(text: str) -> str:
    if not text.startswith("---"):
        return text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return text
    return parts[2].lstrip("\n")


def _read_note(path: Path) -> str:
    if not path.is_file():
        return ""
    return _strip_frontmatter(read_text_file(path, limit=50_000))


def load_user_notes_for_job(job_id: str) -> str:
    """Return user-authored notes from the job Hub (between markers)."""
    root = vault_root()
    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return ""
        company = job.company.name if job.company else "Unknown"
        title = job.title or "Role"
    hub = job_dir(job_id, company, title, root) / "Hub.md"
    if not hub.is_file():
        return ""
    notes = extract_user_notes(hub.read_text(encoding="utf-8", errors="replace"))
    if not notes or notes == "_Add your thoughts here — preserved across re-exports._":
        return ""
    return notes


def load_vault_context_for_job(
    job_id: str,
    *,
    char_budget: int | None = None,
    agent: str | None = None,
) -> str:
    """Compact markdown bundle for a job — priority: hub > evaluation > apply_resume > profile."""
    if not _vault_enabled():
        return ""

    budget = char_budget or agent_char_budget(agent)
    root = vault_root()

    with session_scope() as session:
        job = session.get(Job, job_id)
        if job is None:
            return ""
        company = job.company.name if job.company else "Unknown"
        title = job.title or "Role"

    folder = job_dir(job_id, company, title, root)
    chunks: list[str] = []
    used = 0

    user_notes = load_user_notes_for_job(job_id)
    if user_notes.strip():
        piece = truncate(f"### Vault: My Notes (user)\n\n{user_notes}", min(1500, budget // 4))
        chunks.append(piece)
        used += len(piece)

    for name in _PRIORITY_FILES:
        path = folder / name
        body = _read_note(path)
        if not body.strip():
            continue
        header = f"### Vault: {name.replace('.md', '')}\n\n"
        piece = header + body
        remaining = budget - used
        if remaining <= 200:
            break
        piece = truncate(piece, remaining)
        chunks.append(piece)
        used += len(piece)

    for extra_path, label in (
        (application_draft_path(job_id, root), "Application Draft"),
        (followups_path(job_id, root), "Follow-ups"),
    ):
        if used >= budget - 200:
            break
        body = _read_note(extra_path)
        if body.strip():
            piece = truncate(f"### Vault: {label}\n\n{body}", budget - used)
            chunks.append(piece)
            used += len(piece)

    if used < budget - 500:
        profile = _read_note(profile_note_path(root))
        if profile.strip():
            piece = truncate(f"### Vault: Profile\n\n{profile}", budget - used)
            chunks.append(piece)

    if not chunks:
        return ""

    return (
        "## Obsidian Brain (OpenRole vault context)\n\n"
        "Authoritative synced notes from the job knowledge graph. Prefer over stale inline context.\n\n"
        + "\n\n".join(chunks)
    )


def load_vault_context_global(*, char_budget: int | None = None) -> str:
    """Profile + pipeline + scout summary + top reviewing jobs for non-job calls."""
    if not _vault_enabled():
        return ""

    budget = char_budget or int(getattr(get_settings(), "obsidian_vault_context_chars", _DEFAULT_CHAR_BUDGET))
    root = vault_root()
    parts: list[str] = []
    used = 0

    for label, path in (
        ("Profile", profile_note_path(root)),
        ("STAR Bank", star_bank_note_path(root)),
        ("Active Pipeline", active_pipeline_path(root)),
        ("Scout Runs", scout_runs_path(root)),
    ):
        body = _read_note(path)
        if not body.strip():
            continue
        piece = truncate(f"### Vault: {label}\n\n{body}", max(500, (budget - used) // 3))
        parts.append(piece)
        used += len(piece)
        if used >= budget * 2 // 3:
            break

    reviewing_chunk = _reviewing_jobs_summary(root, char_budget=max(800, (budget - used) // 2))
    if reviewing_chunk:
        parts.append(reviewing_chunk)
        used += len(reviewing_chunk)

    scout_stats = _scout_run_stats()
    if scout_stats and used < budget:
        piece = truncate(f"### Vault: Scout stats\n\n{scout_stats}", budget - used)
        parts.append(piece)

    if not parts:
        return ""

    return "## Obsidian Brain (global vault context)\n\n" + "\n\n".join(parts)


def _reviewing_jobs_summary(root: Path, *, char_budget: int) -> str:
    try:
        with session_scope() as session:
            jobs = list(
                session.scalars(
                    select(Job)
                    .where(Job.status == JobStatus.REVIEWING)
                    .order_by(Job.updated_at.desc())
                    .limit(10)
                )
            )
        if not jobs:
            return ""
        lines = ["### Vault: Top reviewing jobs", ""]
        for job in jobs:
            company = job.company.name if job.company else "Unknown"
            title = job.title or "Role"
            folder = job_dir(job.id, company, title, root)
            hub_rel = str((folder / "Hub.md").relative_to(root)).replace("\\", "/").removesuffix(".md")
            eval_score = (job.raw_payload or {}).get("evaluation", {}).get("score")
            suffix = f" ({eval_score}/5)" if eval_score else ""
            lines.append(f"- [[{hub_rel}|{company} — {title}{suffix}]]")
        return truncate("\n".join(lines), char_budget)
    except Exception as exc:  # noqa: BLE001
        logger.debug("reviewing jobs summary skipped: %s", exc)
        return ""


def _scout_run_stats() -> str:
    src = _REPO_ROOT / "data" / "scout_run_log.json"
    if not src.is_file():
        return ""
    try:
        import json

        runs = json.loads(src.read_text(encoding="utf-8"))
        if not isinstance(runs, list) or not runs:
            return ""
        latest = runs[0] if isinstance(runs[0], dict) else {}
        return (
            f"Latest scout run: discovered={latest.get('discovered', '—')}, "
            f"ingested_new={latest.get('ingested_new', '—')}, "
            f"skipped_low_score={latest.get('skipped_low_score', '—')}"
        )
    except Exception:
        return ""


def load_vault_context_for_query(
    query: str,
    *,
    job_id: str | None = None,
    char_budget: int | None = None,
    agent: str | None = None,
) -> str:
    """Job context + keyword search hits for a free-text query."""
    budget = char_budget or agent_char_budget(agent)
    expanded = expand_query(query, job_id=job_id)
    chunks: list[str] = []

    if job_id:
        job_ctx = load_vault_context_for_job(job_id, char_budget=budget // 2, agent=agent)
        if job_ctx:
            chunks.append(job_ctx)

    search_budget = budget // 2 if job_id else budget
    search_ctx = load_search_snippets(
        expanded,
        top_k=4,
        char_budget=search_budget,
        job_id=job_id,
        hybrid=vector_search_enabled(),
    )
    if search_ctx:
        chunks.append(search_ctx)

    if not chunks:
        if job_id:
            return load_vault_context_for_job(job_id, char_budget=budget)
        return load_vault_context_global(char_budget=budget)

    return "\n\n".join(chunks)


def inject_vault_context(
    messages: list[BaseMessage],
    *,
    job_id: str | None = None,
    query: str | None = None,
    char_budget: int | None = None,
    agent: str | None = None,
) -> list[BaseMessage]:
    """Prepend vault context to the first HumanMessage (or add a new one).

    Default (``OBSIDIAN_VAULT_PROMPT_SEARCH=false``): only the user's own
    "My Notes" for the job, cached — cheap and relevant. The old behavior (hub,
    raw HTML description, evaluation dump, plus keyword/vector search hits for
    *other* jobs, ~12k chars and ~15 s per call) is still available by setting
    the flag, but it slowed every LLM call and pushed unrelated companies into
    outreach prompts.
    """
    if not _vault_enabled():
        return messages

    if not bool(getattr(get_settings(), "obsidian_vault_prompt_search", False)):
        notes = _cached_user_notes(job_id) if job_id else ""
        if not notes:
            return messages
        context = (
            "## Candidate's own notes on this role (from their Obsidian vault)\n"
            "Treat these as the candidate's private intent; use them if relevant, "
            "never quote them verbatim.\n\n" + notes
        )
        return _prepend_context(messages, context)

    try:
        if query:
            context = load_vault_context_for_query(
                query, job_id=job_id, char_budget=char_budget, agent=agent
            )
        elif job_id:
            context = load_vault_context_for_job(job_id, char_budget=char_budget, agent=agent)
        else:
            context = load_vault_context_global(char_budget=char_budget)
    except Exception as exc:  # noqa: BLE001
        logger.debug("vault context load skipped: %s", exc)
        return messages

    if not context.strip():
        return messages

    return _prepend_context(messages, context)


_NOTES_CACHE: dict[str, tuple[float, str]] = {}
_NOTES_TTL_S = 300.0


def _cached_user_notes(job_id: str) -> str:
    """User-authored Hub notes for a job, cached for a few minutes."""
    import time

    now = time.monotonic()
    hit = _NOTES_CACHE.get(job_id)
    if hit and now - hit[0] < _NOTES_TTL_S:
        return hit[1]
    try:
        notes = load_user_notes_for_job(job_id).strip()
    except Exception as exc:  # noqa: BLE001
        logger.debug("vault notes load skipped: %s", exc)
        notes = ""
    budget = int(getattr(get_settings(), "obsidian_vault_prompt_chars", 2500) or 2500)
    notes = truncate(notes, budget) if notes else ""
    _NOTES_CACHE[job_id] = (now, notes)
    return notes


def _prepend_context(messages: list[BaseMessage], context: str) -> list[BaseMessage]:
    out = list(messages)
    for i, msg in enumerate(out):
        if isinstance(msg, HumanMessage):
            content = msg.content
            if isinstance(content, str):
                out[i] = HumanMessage(content=f"{context}\n\n---\n\n{content}")
            elif isinstance(content, list):
                out[i] = HumanMessage(content=[{"type": "text", "text": context}, *content])
            return out

    insert_at = 0
    for i, msg in enumerate(out):
        if isinstance(msg, SystemMessage):
            insert_at = i + 1
    out.insert(insert_at, HumanMessage(content=context))
    return out
