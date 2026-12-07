"""Auto-generated vault health dashboard."""

from __future__ import annotations

from pathlib import Path

from openrole.vault.embeddings import EmbeddingCache, vector_search_enabled
from openrole.vault.manifest import SyncManifest
from openrole.vault.paths import health_path, import_log_path, vault_root
from openrole.vault.util import utc_now_iso, yaml_frontmatter


def generate_health_md(root: Path | None = None) -> str:
    root = root or vault_root()
    manifest = SyncManifest(root)
    import_count = 0
    log_path = import_log_path(root)
    if log_path.is_file():
        import_count = sum(1 for _ in log_path.read_text(encoding="utf-8").splitlines() if _.strip())

    cache_size = 0
    if vector_search_enabled():
        cache = EmbeddingCache(root)
        cache_size = len(cache._data.get("entries", {}))

    md_count = sum(1 for p in root.rglob("*.md") if ".obsidian" not in p.parts)

    body = "\n".join([
        "# Vault Health",
        "",
        f"**Last manifest save:** {manifest.data.get('updated_at') or '—'}",
        f"**Markdown files:** {md_count}",
        f"**Import log entries:** {import_count}",
        f"**Embedding cache entries:** {cache_size}",
        f"**Vector search:** {'enabled' if vector_search_enabled() else 'disabled'}",
        "",
        "## Commands",
        "",
        "```bash",
        "python -m openrole.vault export --full",
        "python -m openrole.vault.import",
        "python -m openrole.vault.lint",
        "python -m openrole.vault.watch",
        "```",
        "",
        "_Nightly full export (cron):_ `0 2 * * * cd /path/to/openrole && python -m openrole.vault export --full`",
    ])
    fm = {"type": "health", "synced_at": utc_now_iso()}
    return yaml_frontmatter(fm, body)


def write_health(root: Path | None = None) -> Path:
    root = root or vault_root()
    content = generate_health_md(root)
    path = health_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path
