"""Lightweight vault embeddings — hash vectors with optional fastembed / API."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import struct
from pathlib import Path
from typing import Any

from openrole.config import get_settings
from openrole.vault.paths import embedding_cache_path, vault_root
from openrole.vault.util import content_hash, read_text_file

logger = logging.getLogger(__name__)

_EMBED_DIM = 256
_CACHE_VERSION = 1


def vector_search_enabled() -> bool:
    settings = get_settings()
    return bool(getattr(settings, "obsidian_vault_vector_search", False))


class EmbeddingCache:
    """Content-hash keyed embedding cache persisted in 99-System/embedding-cache.json."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or vault_root()
        self.path = embedding_cache_path(self.root)
        self._data: dict[str, Any] = {"version": _CACHE_VERSION, "entries": {}}
        self._load()

    def _load(self) -> None:
        raw = read_text_file(self.path, limit=5_000_000)
        if not raw.strip():
            return
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and isinstance(parsed.get("entries"), dict):
                self._data = parsed
        except json.JSONDecodeError:
            logger.debug("embedding cache corrupt — starting fresh")

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self._data, indent=2), encoding="utf-8")

    def get(self, text: str) -> list[float] | None:
        key = content_hash(text)
        entry = self._data.get("entries", {}).get(key)
        if isinstance(entry, dict) and isinstance(entry.get("vector"), list):
            return [float(x) for x in entry["vector"]]
        return None

    def put(self, text: str, vector: list[float]) -> None:
        key = content_hash(text)
        self._data.setdefault("entries", {})[key] = {
            "hash": key,
            "dim": len(vector),
            "vector": vector,
        }

    def embed(self, text: str) -> list[float]:
        cached = self.get(text)
        if cached is not None:
            return cached
        vector = compute_embedding(text)
        self.put(text, vector)
        return vector


def compute_embedding(text: str, *, dim: int = _EMBED_DIM) -> list[float]:
    """Embedding fallback chain: fastembed → hash vector (always available)."""
    text = (text or "").strip()
    if not text:
        return [0.0] * dim

    vec = _try_fastembed(text, dim=dim)
    if vec is not None:
        return vec

    vec = _try_api_embedding(text, dim=dim)
    if vec is not None:
        return vec

    return _hash_embedding(text, dim=dim)


def _hash_embedding(text: str, *, dim: int = _EMBED_DIM) -> list[float]:
    """Deterministic feature hashing — no ML deps, good enough for hybrid rank."""
    vec = [0.0] * dim
    tokens = text.lower().split()
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = struct.unpack("<H", digest[:2])[0] % dim
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vec[idx] += sign
    # Bigrams
    for i in range(len(tokens) - 1):
        bigram = f"{tokens[i]}_{tokens[i + 1]}"
        digest = hashlib.sha256(bigram.encode("utf-8")).digest()
        idx = struct.unpack("<H", digest[:2])[0] % dim
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vec[idx] += sign * 0.5
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _try_fastembed(text: str, *, dim: int) -> list[float] | None:
    try:
        from fastembed import TextEmbedding  # type: ignore[import-untyped]
    except ImportError:
        return None
    try:
        model = TextEmbedding()
        embeddings = list(model.embed([text[:8000]]))
        if not embeddings:
            return None
        vec = [float(x) for x in embeddings[0]]
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]
    except Exception as exc:  # noqa: BLE001
        logger.debug("fastembed skipped: %s", exc)
        return None


def _try_api_embedding(text: str, *, dim: int) -> list[float] | None:
    """Optional OpenAI-compatible embeddings endpoint."""
    settings = get_settings()
    api_key = settings.openai_api_key
    if not api_key:
        return None
    try:
        import httpx

        base = (settings.resolved_openai_api_base or "https://api.openai.com/v1").rstrip("/")
        model = "text-embedding-3-small"
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                f"{base}/embeddings",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"model": model, "input": text[:8000]},
            )
            resp.raise_for_status()
            data = resp.json()
            vec = data["data"][0]["embedding"]
            if not isinstance(vec, list):
                return None
            vec = [float(x) for x in vec[:dim]]
            if len(vec) < dim:
                vec.extend([0.0] * (dim - len(vec)))
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            return [v / norm for v in vec]
    except Exception as exc:  # noqa: BLE001
        logger.debug("API embedding skipped: %s", exc)
        return None


def cosine_similarity(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=False))
