"""Vault search — hybrid vector + TF-IDF + path hints + graph boost."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path

from openrole.vault.embeddings import EmbeddingCache, cosine_similarity, vector_search_enabled
from openrole.vault.paths import vault_root
from openrole.vault.token_budget import allocate_snippets
from openrole.vault.util import read_text_file, truncate

_TOKEN_RE = re.compile(r"[a-z0-9][a-z0-9+#./-]{1,}")
_WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)")
_SKIP_DIRS = {"99-System", ".obsidian", "Templates"}
_CHUNK_SIZE = 1800


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall((text or "").lower())


def _parse_synced_at(text: str) -> float:
    m = re.search(r"^synced_at:\s*\"([^\"]+)\"", text, re.MULTILINE)
    if not m:
        return 0.0
    try:
        from datetime import datetime

        dt = datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
        return dt.timestamp()
    except ValueError:
        return 0.0


def _wikilink_neighbors(root: Path, job_id: str | None) -> set[str]:
    """Paths linked from the active job hub (lowercase rel without .md)."""
    if not job_id:
        return set()
    short = job_id[:8].lower()
    for path in (root / "04-Jobs").rglob("Hub.md"):
        if short not in str(path).lower():
            continue
        text = read_text_file(path, limit=20_000)
        rel_base = str(path.parent.relative_to(root)).replace("\\", "/")
        neighbors: set[str] = {rel_base.lower()}
        for match in _WIKILINK_RE.finditer(text):
            target = match.group(1).strip().replace("\\", "/").lower()
            neighbors.add(target)
            if not target.startswith("04-jobs"):
                neighbors.add(f"{rel_base}/{target}".lower())
        return neighbors
    return set()


def _chunk_text(text: str, *, chunk_size: int = _CHUNK_SIZE) -> list[str]:
    text = text.strip()
    if len(text) <= chunk_size:
        return [text] if text else []
    chunks: list[str] = []
    start = 0
    while start < len(text):
        chunks.append(text[start : start + chunk_size])
        start += chunk_size
    return chunks


def _iter_markdown_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    out: list[Path] = []
    for path in root.rglob("*.md"):
        rel_parts = path.relative_to(root).parts
        if rel_parts and rel_parts[0] in _SKIP_DIRS:
            continue
        if path.name.startswith("."):
            continue
        out.append(path)
    return out


def search_vault_tfidf(
    query: str,
    *,
    top_k: int = 5,
    root: Path | None = None,
    job_id: str | None = None,
) -> list[tuple[Path, float]]:
    """Return top-k vault markdown paths ranked by simple TF-IDF score."""
    root = root or vault_root()
    query_tokens = _tokenize(query)
    if not query_tokens:
        return []

    files = _iter_markdown_files(root)
    if job_id:
        short = job_id[:8].lower()
        job_first = [p for p in files if short in str(p).lower()]
        other = [p for p in files if p not in job_first]
        files = job_first + other

    doc_tokens: list[tuple[Path, Counter[str]]] = []
    df: Counter[str] = Counter()
    for path in files:
        text = read_text_file(path, limit=30_000)
        tokens = _tokenize(text)
        if not tokens:
            continue
        counts = Counter(tokens)
        doc_tokens.append((path, counts))
        for tok in set(tokens):
            df[tok] += 1

    n_docs = max(len(doc_tokens), 1)
    scored: list[tuple[Path, float]] = []
    for path, counts in doc_tokens:
        score = 0.0
        for tok in query_tokens:
            tf = counts.get(tok, 0)
            if tf == 0:
                continue
            idf = math.log(1 + n_docs / (1 + df.get(tok, 0)))
            score += (1 + math.log(tf)) * idf
        if job_id and job_id[:8].lower() in str(path).lower():
            score *= 1.5
        neighbors = _wikilink_neighbors(root, job_id)
        rel_key = str(path.relative_to(root)).replace("\\", "/").removesuffix(".md").lower()
        if rel_key in neighbors or any(rel_key.endswith(n) for n in neighbors):
            score *= 1.35
        synced = _parse_synced_at(read_text_file(path, limit=800))
        if synced > 0:
            import time
            age_days = max(0, (time.time() - synced) / 86400)
            score *= max(0.75, 1.0 - age_days / 365)
        if score > 0:
            scored.append((path, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


def search_vault_vector(
    query: str,
    *,
    top_k: int = 5,
    root: Path | None = None,
    job_id: str | None = None,
) -> list[tuple[Path, float]]:
    """Cosine similarity over cached hash/API embeddings."""
    root = root or vault_root()
    query = (query or "").strip()
    if not query:
        return []

    cache = EmbeddingCache(root)
    query_vec = cache.embed(query)
    files = _iter_markdown_files(root)
    if job_id:
        short = job_id[:8].lower()
        job_first = [p for p in files if short in str(p).lower()]
        other = [p for p in files if p not in job_first]
        files = job_first + other

    scored: list[tuple[Path, float]] = []
    for path in files:
        text = read_text_file(path, limit=30_000)
        if not text.strip():
            continue
        doc_vec = cache.embed(text)
        score = cosine_similarity(query_vec, doc_vec)
        if job_id and job_id[:8].lower() in str(path).lower():
            score *= 1.25
        neighbors = _wikilink_neighbors(root, job_id)
        rel_key = str(path.relative_to(root)).replace("\\", "/").removesuffix(".md").lower()
        if rel_key in neighbors:
            score *= 1.2
        if score > 0.05:
            scored.append((path, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    if scored:
        cache.save()
    return scored[:top_k]


def search_vault_path_hints(
    query: str,
    *,
    top_k: int = 5,
    root: Path | None = None,
    job_id: str | None = None,
) -> list[tuple[Path, float]]:
    """Last-resort: match query tokens against file paths."""
    root = root or vault_root()
    tokens = _tokenize(query)
    if not tokens and not job_id:
        return []

    files = _iter_markdown_files(root)
    scored: list[tuple[Path, float]] = []
    for path in files:
        rel = str(path.relative_to(root)).lower()
        score = 0.0
        for tok in tokens:
            if tok in rel:
                score += 1.0
        if job_id and job_id[:8].lower() in rel:
            score += 2.0
        if score > 0:
            scored.append((path, score))

    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


def search_vault(
    query: str,
    *,
    top_k: int = 5,
    root: Path | None = None,
    job_id: str | None = None,
    hybrid: bool | None = None,
) -> list[tuple[Path, float]]:
    """Hybrid search: vector → TF-IDF → path hints."""
    use_hybrid = vector_search_enabled() if hybrid is None else hybrid
    root = root or vault_root()

    if use_hybrid:
        hits = search_vault_vector(query, top_k=top_k, root=root, job_id=job_id)
        if hits:
            return hits

    hits = search_vault_tfidf(query, top_k=top_k, root=root, job_id=job_id)
    if hits:
        return hits

    return search_vault_path_hints(query, top_k=top_k, root=root, job_id=job_id)


def search_similar_jobs(
    job_id: str,
    *,
    top_k: int = 3,
    root: Path | None = None,
) -> list[tuple[Path, float]]:
    """Cross-job similarity via shared company name tokens in hub paths."""
    root = root or vault_root()
    short = job_id[:8].lower()
    anchor = None
    for path in (root / "04-Jobs").iterdir():
        if path.is_dir() and short in path.name.lower():
            anchor = path
            break
    if anchor is None:
        return []
    company_token = anchor.name.split("-")[1] if "-" in anchor.name else ""
    scored: list[tuple[Path, float]] = []
    for path in (root / "04-Jobs").iterdir():
        if not path.is_dir() or path == anchor:
            continue
        hub = path / "Hub.md"
        if not hub.is_file():
            continue
        score = 1.0
        if company_token and company_token in path.name.lower():
            score += 2.0
        scored.append((hub, score))
    scored.sort(key=lambda x: x[1], reverse=True)
    return scored[:top_k]


def load_search_snippets(
    query: str,
    *,
    top_k: int = 3,
    char_budget: int = 4000,
    root: Path | None = None,
    job_id: str | None = None,
    hybrid: bool | None = None,
) -> str:
    """Compact markdown bundle from search hits."""
    hits = search_vault(query, top_k=top_k, root=root, job_id=job_id, hybrid=hybrid)
    if job_id:
        hits = hits + search_similar_jobs(job_id, top_k=2, root=root or vault_root())
    if not hits:
        return ""

    mode = "hybrid" if (hybrid if hybrid is not None else vector_search_enabled()) else "tfidf"
    snippets: list[tuple[str, float]] = []
    seen: set[str] = set()
    for path, score in hits:
        rel = str(path.relative_to(root or vault_root()))
        if rel in seen:
            continue
        seen.add(rel)
        body = read_text_file(path, limit=24_000)
        if not body.strip():
            continue
        if "Documents.md" in rel or "Evaluation.md" in rel:
            for chunk in _chunk_text(body, chunk_size=_CHUNK_SIZE)[:4]:
                header = f"### Search hit ({mode}): {rel} (score {score:.2f})\n\n"
                snippets.append((header + chunk, score * 0.95))
        else:
            header = f"### Search hit ({mode}): {rel} (score {score:.2f})\n\n"
            snippets.append((truncate(header + body, 6000), score))

    if "09-People" in query or job_id:
        people_dir = (root or vault_root()) / "09-People"
        if people_dir.is_dir():
            for ppath in people_dir.glob("*.md"):
                text = read_text_file(ppath, limit=4000)
                if job_id and job_id[:8] not in text and job_id not in text:
                    continue
                if "research brief" in text.lower() or "summary" in text.lower():
                    rel = str(ppath.relative_to(root or vault_root()))
                    snippets.append((f"### Contact brief: {rel}\n\n{text[:3000]}", 0.8))

    merged = allocate_snippets(snippets, char_budget=char_budget)
    if not merged:
        return ""
    return "## Vault search context\n\n" + merged
