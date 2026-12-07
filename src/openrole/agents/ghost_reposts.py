"""career-ops detect-reposts.mjs → scout skip list / Jobs badge.

Ghost/evergreen roles: same company+title with 2+ distinct URLs in 90 days.
When scan-history is missing the index is empty (do not drop).
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openrole.agents.scout_merge import normalize_job_url, title_company_key


@dataclass
class GhostRepostIndex:
    urls: set[str] = field(default_factory=set)
    keys: set[str] = field(default_factory=set)
    by_url: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_key: dict[str, dict[str, Any]] = field(default_factory=dict)
    cluster_count: int = 0
    loaded: bool = False

    @classmethod
    def empty(cls) -> "GhostRepostIndex":
        return cls(loaded=True)

    def match(
        self,
        *,
        company: str | None,
        title: str | None,
        url: str | None,
    ) -> dict[str, Any] | None:
        if url:
            key = normalize_job_url(url) or url.strip().lower()
            if key in self.by_url:
                return self.by_url[key]
            if url.strip() in self.by_url:
                return self.by_url[url.strip()]
        tk = title_company_key(title or "", company or "")
        if tk and tk in self.by_key:
            return self.by_key[tk]
        return None

    def is_ghost(
        self,
        *,
        company: str | None,
        title: str | None,
        url: str | None,
    ) -> bool:
        return self.match(company=company, title=title, url=url) is not None


_CACHE: tuple[str, float, GhostRepostIndex] | None = None


def load_ghost_repost_index(*, force: bool = False) -> GhostRepostIndex:
    """Load detect-reposts clusters. Fail-soft: missing history → empty index."""
    global _CACHE
    if os.environ.get("PYTEST_CURRENT_TEST") and not force:
        return GhostRepostIndex.empty()

    from openrole.integrations.career_ops_bridge import career_ops_root

    root = career_ops_root()
    if root is None:
        return GhostRepostIndex.empty()
    history = root / "data" / "scan-history.tsv"
    if not history.is_file() or history.stat().st_size < 80:
        return GhostRepostIndex.empty()

    mtime = history.stat().st_mtime
    cache_key = str(history)
    if not force and _CACHE and _CACHE[0] == cache_key and _CACHE[1] == mtime:
        return _CACHE[2]

    index = _run_detect_reposts(root)
    _CACHE = (cache_key, mtime, index)
    return index


def _run_detect_reposts(root: Path) -> GhostRepostIndex:
    from openrole.integrations.career_ops_bridge import (
        CareerOpsBridgeError,
        run_career_ops_script,
    )

    script = root / "detect-reposts.mjs"
    if not script.is_file():
        return GhostRepostIndex.empty()
    try:
        proc = run_career_ops_script("detect-reposts.mjs", timeout_s=45.0)
    except (CareerOpsBridgeError, OSError, TimeoutError):
        return GhostRepostIndex.empty()
    except Exception:
        return GhostRepostIndex.empty()

    raw = (proc.stdout or "").strip()
    if not raw:
        return GhostRepostIndex.empty()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return GhostRepostIndex.empty()
    clusters = payload.get("clusters") if isinstance(payload, dict) else None
    if not isinstance(clusters, list):
        return GhostRepostIndex.empty()

    index = GhostRepostIndex(loaded=True, cluster_count=len(clusters))
    for cluster in clusters:
        if not isinstance(cluster, dict):
            continue
        company = str(cluster.get("company") or "")
        role = str(cluster.get("role") or cluster.get("title") or "")
        info = {
            "company": company,
            "role": role,
            "repost_count": int(cluster.get("repostCount") or 0),
            "first_seen": cluster.get("firstSeen"),
            "last_seen": cluster.get("lastSeen"),
            "days_span": cluster.get("daysSpan"),
        }
        tk = title_company_key(role, company)
        if tk:
            index.keys.add(tk)
            index.by_key[tk] = info
        for appearance in cluster.get("appearances") or []:
            if not isinstance(appearance, dict):
                continue
            url = str(appearance.get("url") or "").strip()
            if not url:
                continue
            norm = normalize_job_url(url) or url.lower()
            index.urls.add(norm)
            index.urls.add(url)
            index.by_url[norm] = info
            index.by_url[url] = info
    return index
