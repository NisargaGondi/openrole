"""Track LLM calls by model name for usage/cost and Live Activity."""

from __future__ import annotations

import threading
import time
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from langchain_core.language_models import BaseChatModel
from langchain_core.runnables import RunnableConfig

from openrole.config import get_settings

_llm_ctx: ContextVar[dict[str, Any]] = ContextVar("llm_usage_ctx", default={})

ROLE_LABELS = {
    "ingestion": "ingestion",
    "research": "research",
    "writing": "writing",
    "fast": "fast",
    "default": "default",
}


def short_model_name(full: str) -> str:
    """`accounts/fireworks/models/glm-5p2` → `glm-5p2`."""
    if not full:
        return "unknown"
    return full.rsplit("/", 1)[-1]


def resolve_llm_role(
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
) -> tuple[str, str, str]:
    """Return (role_key, short_model_id, full_model_id)."""
    settings = get_settings()
    # Precedence matches the provider builders (fast wins) so labels name the
    # model that actually served the call.
    if fast:
        role = "fast"
        full = settings.fast_model_name()
    elif ingestion:
        role = "ingestion"
        full = settings.ingestion_model_name()
    elif research:
        role = "research"
        full = settings.research_model_name()
    elif writing:
        role = "writing"
        full = settings.writing_model_name()
    else:
        role = "default"
        full = settings.default_model_name()
    return role, short_model_name(full), full


def model_label_for_role(
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
) -> str:
    return resolve_llm_role(
        writing=writing, ingestion=ingestion, research=research, fast=fast
    )[1]


def format_llm_activity(
    detail: str,
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
) -> str:
    """Live Activity line: `[glm-5p2] ingestion · batch enrich · 6 jobs`."""
    role_key, model_id, _full = resolve_llm_role(
        writing=writing, ingestion=ingestion, research=research, fast=fast
    )
    role_label = ROLE_LABELS.get(role_key, role_key)
    return f"[{model_id}] {role_label} · {detail}"


def llm_service_key(model_id: str) -> str:
    return f"llm/{model_id}"


@contextmanager
def llm_usage_context(
    *,
    job_id: str | None = None,
    company: str | None = None,
    pipeline_step: str | None = None,
    detail: str | None = None,
    suppress_activity: bool = False,
    log_activity: bool = False,
) -> Iterator[None]:
    """Attach job/pipeline metadata to subsequent LLM invoke tracking.

    Nested contexts inherit unspecified fields (job, company, pipeline step)
    from the enclosing one instead of blanking them.
    """
    current = dict(_llm_ctx.get() or {})
    for key, value in (
        ("job_id", job_id),
        ("company", company),
        ("pipeline_step", pipeline_step),
        ("detail", detail),
    ):
        if value is not None:
            current[key] = value
    current["suppress_activity"] = suppress_activity
    current["log_activity"] = log_activity
    token = _llm_ctx.set(current)
    try:
        yield
    finally:
        _llm_ctx.reset(token)


def current_usage_context() -> dict[str, Any]:
    """Active job/company/step metadata (for non-LLM API usage records)."""
    return dict(_llm_ctx.get() or {})


def record_llm_call(
    *,
    model_id: str,
    role: str,
    detail: str | None = None,
    log_activity: bool = True,
) -> None:
    from openrole.api.usage_tracker import record_usage

    ctx = _llm_ctx.get()
    service = llm_service_key(model_id)
    role_label = ROLE_LABELS.get(role, role)
    merged_detail = detail or ctx.get("detail")
    record_usage(
        service=service,
        calls=1,
        job_id=ctx.get("job_id"),
        company=ctx.get("company"),
        pipeline_step=ctx.get("pipeline_step"),
        detail=merged_detail,
    )
    if not log_activity or ctx.get("suppress_activity"):
        return
    from openrole.api.activity_store import log as act_log

    msg = f"[{model_id}] {role_label}"
    if merged_detail:
        msg = f"{msg} · {merged_detail}"
    act_log(msg, icon="sparkles")


class TrackedChatModel:
    """Wrap a chat model to record each invoke by configured model id."""

    def __init__(
        self,
        inner: BaseChatModel,
        *,
        model_id: str,
        role: str,
        reasoning: str | None = None,
    ) -> None:
        self._inner = inner
        self.model_id = model_id
        self.role = role
        self.reasoning = reasoning

    def invoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        from openrole.api.pipeline_cancel import check_cancelled

        check_cancelled()
        self._track_invoke()
        started = time.perf_counter()
        ok = False
        response: Any = None
        try:
            response = self._inner.invoke(input, config=config, **kwargs)
            ok = True
            return response
        finally:
            self._record_timing(time.perf_counter() - started, response=response, ok=ok)

    async def ainvoke(
        self,
        input: Any,
        config: RunnableConfig | None = None,
        **kwargs: Any,
    ) -> Any:
        self._track_invoke()
        started = time.perf_counter()
        ok = False
        response: Any = None
        try:
            response = await self._inner.ainvoke(input, config=config, **kwargs)
            ok = True
            return response
        finally:
            self._record_timing(time.perf_counter() - started, response=response, ok=ok)

    def _track_invoke(self) -> None:
        ctx = _llm_ctx.get()
        record_llm_call(
            model_id=self.model_id,
            role=self.role,
            log_activity=bool(ctx.get("log_activity")),
        )

    def _record_timing(self, seconds: float, *, response: Any, ok: bool) -> None:
        ctx = _llm_ctx.get()
        usage = getattr(response, "usage_metadata", None) or {}
        record_llm_timing(
            model_id=self.model_id,
            role=self.role,
            reasoning=self.reasoning,
            seconds=seconds,
            ok=ok,
            output_tokens=int(usage.get("output_tokens") or 0) if isinstance(usage, dict) else 0,
            job_id=ctx.get("job_id"),
            detail=ctx.get("detail"),
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


# --- Per-call latency ring buffer (exposed at /api/perf) -----------------------

_TIMINGS: deque[dict[str, Any]] = deque(maxlen=500)
_TIMINGS_LOCK = threading.Lock()
SLOW_CALL_SECONDS = 45.0


def record_llm_timing(
    *,
    model_id: str,
    role: str,
    reasoning: str | None,
    seconds: float,
    ok: bool,
    output_tokens: int = 0,
    job_id: str | None = None,
    detail: str | None = None,
) -> None:
    row = {
        "at": time.time(),
        "model": model_id,
        "role": role,
        "reasoning": reasoning,
        "seconds": round(seconds, 2),
        "ok": ok,
        "output_tokens": output_tokens,
        "job_id": job_id,
        "detail": detail,
    }
    with _TIMINGS_LOCK:
        _TIMINGS.append(row)
    if seconds >= SLOW_CALL_SECONDS:
        try:
            from openrole.api.activity_store import log as act_log

            act_log(
                f"[{model_id}] slow {role} call: {seconds:.0f}s"
                + (f" · {detail}" if detail else ""),
                level="warn",
                icon="alert",
                job_id=job_id,
            )
        except Exception:  # noqa: BLE001 — telemetry must never break a call
            pass


def recent_llm_timings(limit: int = 200) -> list[dict[str, Any]]:
    with _TIMINGS_LOCK:
        rows = list(_TIMINGS)
    return rows[-limit:]


def llm_timing_summary() -> dict[str, Any]:
    rows = recent_llm_timings(500)
    by_key: dict[str, list[float]] = {}
    for row in rows:
        by_key.setdefault(f"{row['model']}/{row['role']}", []).append(float(row["seconds"]))
    summary = {}
    for key, values in by_key.items():
        ordered = sorted(values)
        summary[key] = {
            "calls": len(values),
            "p50_s": ordered[len(ordered) // 2],
            "p90_s": ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))],
            "max_s": ordered[-1],
            "total_s": round(sum(values), 1),
        }
    return {"calls": len(rows), "by_model_role": summary}


def wrap_tracked(
    model: BaseChatModel,
    *,
    writing: bool = False,
    ingestion: bool = False,
    research: bool = False,
    fast: bool = False,
    reasoning: str | None = None,
) -> TrackedChatModel:
    role, short, _full = resolve_llm_role(
        writing=writing, ingestion=ingestion, research=research, fast=fast
    )
    return TrackedChatModel(inner=model, model_id=short, role=role, reasoning=reasoning)
