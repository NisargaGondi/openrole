"""A hung HTTP call must not freeze the caller."""

import time

from openrole.tools.web_search import run_bounded


def test_run_bounded_returns_without_waiting_for_a_stuck_call():
    def _hang() -> None:
        time.sleep(30)

    started = time.monotonic()
    assert run_bounded(_hang, 0.3) is None
    assert time.monotonic() - started < 2.0


def test_run_bounded_returns_the_value():
    assert run_bounded(lambda: 7, 1.0) == 7
