"""A time limit for one lint rule.

Python can't stop a function from outside, so a rule's main loops call
``tick()``; past the limit it raises ``OutOfTime`` and the rule is reported
as not finished. The clock is read every ``EVERY`` ticks, the first one
included, so a limit of 0 stops any rule that looks at a single cell.
"""

from __future__ import annotations

import time
from contextlib import contextmanager

EVERY = 256


class OutOfTime(Exception):
    """The rule ran past its time limit."""


_state = {"deadline": None, "count": 0}


def tick() -> None:
    deadline = _state["deadline"]
    if deadline is None:
        return
    count = _state["count"]
    _state["count"] = count + 1
    if count % EVERY == 0 and time.perf_counter() >= deadline:
        raise OutOfTime


@contextmanager
def limit(seconds: float | None):
    """Run the body with ``seconds`` to spare (None: no limit)."""
    saved = dict(_state)
    _state["deadline"] = None if seconds is None else time.perf_counter() + seconds
    _state["count"] = 0
    try:
        yield
    finally:
        _state.update(saved)
