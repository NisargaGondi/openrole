"""Pre-warm embedding cache for changed vault files on export."""

from __future__ import annotations

import logging
from pathlib import Path

from openrole.vault.embeddings import EmbeddingCache
from openrole.vault.util import read_text_file

logger = logging.getLogger(__name__)


def prewarm_changed_files(root: Path, cache: EmbeddingCache, manifest) -> int:
    """Embed markdown files whose manifest hash changed. Returns count embedded."""
    count = 0
    for path in root.rglob("*.md"):
        if ".obsidian" in path.parts:
            continue
        rel = str(path.relative_to(root)).replace("\\", "/")
        text = read_text_file(path, limit=30_000)
        if not text.strip():
            continue
        if manifest.needs_write(rel, text):
            cache.embed(text)
            count += 1
    if count:
        cache.save()
        logger.debug("pre-warmed %d vault embeddings", count)
    return count
