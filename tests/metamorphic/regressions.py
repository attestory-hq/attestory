"""Confirmed defects the metamorphic properties found, as minimal cases.

Each defect has a small text fixture (no binary file) that fails today, and
the problem lines it produces in generated runs. tests/test_metamorphic.py
expects each fixture to fail (strict xfail: when the defect is fixed the test
says so, and the entry here goes), and accepts a generated failure only when
every problem it reports matches a known defect of the same property.

Never weaken a property to make a run pass: add the defect here, with an issue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .cases import Layout, Placed
from .engine import Job, run_javascript, run_python
from .properties import BY_NAME, Case


@dataclass(frozen=True)
class Defect:
    key: str
    issue: str  # GitHub issue URL
    summary: str
    properties: tuple[str, ...]
    pattern: str  # a generated problem line from one of the properties above

    def matches(self, prop: str, problem: str) -> bool:
        return prop in self.properties and re.search(self.pattern, problem) is not None


ISSUES = "https://github.com/attestory-hq/attestory/issues/"

DEFECTS = [
    Defect(
        "err002_locations_not_covered_cells", ISSUES + "219",
        "subtotal_counted_twice puts the subtotals in `locations`, which docs/JSON.md defines as the "
        "cells the finding covers (with `location` first); the total is only in `location`.",
        ("documented_findings",),
        r"\[\] -> \[\('ERR002', 'subtotal_counted_twice'",
    ),
    Defect(
        "err002_parentheses", ISSUES + "217",
        "ERR002 misses a subtotal counted twice when the subtotal is in parentheses (=(SUM(...)), "
        "=SUM((...))) or the total's range is (=SUM((...))).",
        ("invariant_wrap_whole", "invariant_wrap_call", "invariant_wrap_range_argument"),
        r"\('ERR002', 'subtotal_counted_twice', 'blocking'\)\] -> \[\]",
    ),
    Defect(
        "err005_parenthesized_range", ISSUES + "218",
        "ERR005 doesn't check a lookup whose range is in parentheses: MATCH(6,(A1:A4),1).",
        ("invariant_wrap_range_argument",),
        r"\('ERR005', 'lookup_on_unsorted_data', '(blocking|review)'\).* -> \[(\]|\('ERR005', 'lookup_on_unsorted_data', '(review|blocking)'\)\])$",
    ),
    Defect(
        "compare_constant_changed_called_added", ISSUES + "220",
        "compare fails a formula whose typed number changed (=B3*3 to =B3*2, back in line with its "
        "neighbours) as constant_added, saying the number was added.",
        (),  # found by an earlier, stricter correction property; checked by its fixture
        r"constant_added",
    ),
]
BY_KEY = {d.key: d for d in DEFECTS}


def known(prop: str, problems: list[str]) -> bool:
    """Whether every problem of a generated failure is a known defect's."""
    return bool(problems) and all(any(d.matches(prop, p) for d in DEFECTS) for p in problems)


# ------------------------------------------------------------------ fixtures


def _run(jobs, javascript: bool):
    return run_javascript(jobs) if javascript else run_python(jobs)


def _problems(prop: str, case: Case, javascript: bool) -> list[str]:
    p = BY_NAME[prop]
    return p.check(case, _run(p.jobs(case), javascript))


def err002_locations_not_covered_cells(javascript=False) -> list[str]:
    return _problems("documented_findings", Case(Layout([Placed("Model", 0, "total_twice")])), javascript)


def err002_parentheses(javascript=False) -> list[str]:
    case = Case(Layout([Placed("Model", 0, "total_twice")]), {"seed": 0})
    return _problems("invariant_wrap_whole", case, javascript)


def err005_parenthesized_range(javascript=False) -> list[str]:
    case = Case(Layout([Placed("Model", 0, "lookup_unsorted")]), {"seed": 0})
    return _problems("invariant_wrap_range_argument", case, javascript)


def compare_constant_changed_called_added(javascript=False) -> list[str]:
    """Correcting a pattern break by changing its typed number isn't adding a
    constant (docs/EXCEL_AUDIT.md: constant_added is a formula that "adds a
    constant")."""
    before = Layout([Placed("Model", 0, "pattern_break")]).model()
    after = Layout([Placed("Model", 0, "pattern_kept")]).model()
    result = _run({"compare": Job(after, original=before)}, javascript)["compare"]
    return [f"{f['kind']} at {f['location']}" for f in result.findings if f["kind"] == "constant_added"]


FIXTURES = {
    "err002_locations_not_covered_cells": err002_locations_not_covered_cells,
    "err002_parentheses": err002_parentheses,
    "err005_parenthesized_range": err005_parenthesized_range,
    "compare_constant_changed_called_added": compare_constant_changed_called_added,
}
