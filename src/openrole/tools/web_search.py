"""Tavily web search wrapper for domain resolution and person research."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeout
from typing import Any, Callable, TypeVar

import httpx

from openrole.config import get_settings

_T = TypeVar("_T")
_SEARCH_TIMEOUT_S = 25.0


def run_bounded(fn: Callable[[], _T], timeout_s: float) -> _T | None:
    """Run ``fn`` and return None if it is still blocked after ``timeout_s``.

    The worker is not joined. ``ThreadPoolExecutor`` shutdown waits by default,
    which turns a timed-out HTTP call into a permanent stall.
    """
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bounded-http")
    fut = pool.submit(fn)
    try:
        return fut.result(timeout=timeout_s)
    except FuturesTimeout:
        return None
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

TAVILY_URL = "https://api.tavily.com/search"
TAVILY_EXTRACT_URL = "https://api.tavily.com/extract"


def is_configured() -> bool:
    return bool(get_settings().tavily_api_key)


_SEARCH_CACHE: dict[tuple, tuple[float, list[dict[str, Any]]]] = {}
_SEARCH_CACHE_TTL_S = 30 * 60
_SEARCH_CACHE_MAX = 2000
_SEARCH_CACHE_LOCK = threading.Lock()


def search_web(
    query: str,
    *,
    max_results: int = 5,
    search_depth: str = "basic",
    days: int | None = None,
    include_answer: bool = True,
    use_cache: bool = True,
    raise_on_failure: bool = False,
) -> list[dict[str, Any]]:
    """Run a Tavily search; returns list of {title, url, content, score}.

    ``days`` limits results to pages Tavily crawled in that window. Job discovery
    sets it so evergreen aggregator mirrors do not outrank new postings.
    ``include_answer`` asks Tavily for its own LLM summary row (slower, and an
    unsourced summary) — person research turns it off.
    Identical queries within 30 minutes are served from an in-process cache, so
    re-running a pipeline stage does not pay for the same searches twice.
    """
    key = get_settings().tavily_api_key
    if not key:
        return []

    cache_key = (query.strip().lower(), int(max_results), search_depth, days, include_answer)
    if use_cache:
        with _SEARCH_CACHE_LOCK:
            hit = _SEARCH_CACHE.get(cache_key)
        if hit and time.monotonic() - hit[0] < _SEARCH_CACHE_TTL_S:
            return [dict(row) for row in hit[1]]

    rows = _search_web_uncached(
        key,
        query,
        max_results=max_results,
        search_depth=search_depth,
        days=days,
        include_answer=include_answer,
        raise_on_failure=raise_on_failure,
    )
    if use_cache and rows:
        with _SEARCH_CACHE_LOCK:
            if len(_SEARCH_CACHE) >= _SEARCH_CACHE_MAX:
                oldest = sorted(_SEARCH_CACHE.items(), key=lambda kv: kv[1][0])[: _SEARCH_CACHE_MAX // 4]
                for stale_key, _ in oldest:
                    _SEARCH_CACHE.pop(stale_key, None)
            _SEARCH_CACHE[cache_key] = (time.monotonic(), [dict(row) for row in rows])
    return rows


def _search_web_uncached(
    key: str,
    query: str,
    *,
    max_results: int,
    search_depth: str,
    days: int | None,
    include_answer: bool,
    raise_on_failure: bool = False,
) -> list[dict[str, Any]]:
    body: dict[str, Any] = {
        "api_key": key,
        "query": query,
        "max_results": min(max_results, 10),
        "search_depth": search_depth,
        "include_answer": include_answer,
    }
    try:
        from openrole.api.usage_tracker import record_api_call

        # Advanced depth bills two credits on Tavily.
        record_api_call(
            "tavily",
            calls=2 if search_depth == "advanced" else 1,
            detail=f"search: {query[:120]}",
        )
    except Exception:  # noqa: BLE001
        pass
    if days is not None and int(days) > 0:
        body["topic"] = "general"
        body["days"] = int(days)
    def _post() -> dict[str, Any]:
        timeout = httpx.Timeout(10.0, read=20.0)
        with httpx.Client(timeout=timeout) as client:
            response = client.post(TAVILY_URL, json=body)
            response.raise_for_status()
            payload = response.json()
        if not isinstance(payload, dict):
            raise ValueError("Tavily search returned a non-object")
        return payload

    try:
        data = run_bounded(_post, _SEARCH_TIMEOUT_S)
    except Exception:
        if raise_on_failure:
            raise
        return []
    if not data:
        if raise_on_failure:
            raise TimeoutError("Tavily search did not return a response")
        return []

    results: list[dict[str, Any]] = []
    answer = data.get("answer")
    if answer:
        results.append({"title": "summary", "url": "", "content": str(answer), "score": 1.0})
    for row in data.get("results") or []:
        if isinstance(row, dict):
            results.append(
                {
                    "title": row.get("title"),
                    "url": row.get("url"),
                    "content": row.get("content"),
                    "score": row.get("score"),
                }
            )
    return results


def extract_url(
    url: str,
    *,
    extract_depth: str = "basic",
    query: str | None = None,
) -> dict[str, Any] | None:
    """Extract readable page content from a URL via Tavily Extract API."""
    key = get_settings().tavily_api_key
    if not key:
        return None

    body: dict[str, Any] = {
        "api_key": key,
        "urls": url,
        "extract_depth": extract_depth,
    }
    if query:
        body["query"] = query

    try:
        from openrole.api.usage_tracker import record_api_call

        record_api_call("tavily", detail=f"extract: {url[:120]}")
    except Exception:  # noqa: BLE001
        pass

    try:
        # LinkedIn extracts often hang; 25 s is plenty for a successful extract
        # (was 60 s, and it sat on the research critical path).
        with httpx.Client(timeout=httpx.Timeout(10.0, read=25.0)) as client:
            response = client.post(TAVILY_EXTRACT_URL, json=body)
            response.raise_for_status()
            data = response.json()
    except Exception:
        return None

    for row in data.get("results") or []:
        if not isinstance(row, dict):
            continue
        raw = row.get("raw_content") or row.get("content")
        if raw and str(raw).strip():
            return {
                "url": row.get("url") or url,
                "raw_content": str(raw),
                "source": "tavily",
            }
    return None


def probe_tavily(*, query: str = "CrowdStrike company website") -> dict[str, Any]:
    if not is_configured():
        return {"ok": False, "error": "TAVILY_API_KEY not set"}
    rows = search_web(query, max_results=2)
    return {"ok": bool(rows), "count": len(rows), "sample": rows[0] if rows else None}
