"""Context-preserving thread fan-out for pipeline steps.

Plain ``ThreadPoolExecutor.submit`` drops ``contextvars``. OpenRole keeps the
active job id, LLM usage metadata and the cooperative cancel flag in context
variables, so naive pools lose usage attribution and ignore Cancel. Every
fan-out in the pipeline goes through :func:`parallel_map` instead.
"""

from __future__ import annotations

import contextvars
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Iterable, TypeVar

T = TypeVar("T")
R = TypeVar("R")


def parallel_map(
    fn: Callable[[T], R],
    items: Iterable[T],
    *,
    max_workers: int = 6,
    on_error: Callable[[T, BaseException], R] | None = None,
    thread_name_prefix: str = "openrole-par",
) -> list[R]:
    """Run ``fn`` over ``items`` concurrently; results keep input order.

    Each task runs inside a copy of the caller's context. If ``on_error`` is
    given, a failing item's result is ``on_error(item, exc)``; otherwise the
    first exception is re-raised after the remaining tasks are cancelled.
    Pipeline cancellation (``PipelineCancelled``) always propagates.
    """
    from openrole.api.pipeline_cancel import PipelineCancelled

    work = list(items)
    if not work:
        return []
    if len(work) == 1 or max_workers <= 1:
        out: list[R] = []
        for item in work:
            try:
                out.append(fn(item))
            except PipelineCancelled:
                raise
            except Exception as exc:  # noqa: BLE001
                if on_error is None:
                    raise
                out.append(on_error(item, exc))
        return out

    results: list[R | None] = [None] * len(work)
    workers = max(1, min(max_workers, len(work)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix=thread_name_prefix) as pool:
        futures = {
            pool.submit(contextvars.copy_context().run, fn, item): idx
            for idx, item in enumerate(work)
        }
        try:
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    results[idx] = fut.result()
                except PipelineCancelled:
                    raise
                except Exception as exc:  # noqa: BLE001
                    if on_error is None:
                        raise
                    results[idx] = on_error(work[idx], exc)
        except BaseException:
            for fut in futures:
                fut.cancel()
            raise
    return results  # type: ignore[return-value]
