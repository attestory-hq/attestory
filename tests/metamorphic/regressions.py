"""Confirmed defects the metamorphic properties found, as minimal cases.

Keep each minimal fixture after its fix. Open defects also have a DEFECTS
entry so the runner can recognize the symptoms in generated cases. Once the
fixture passes, remove that entry and check the fixture on each run.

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


DEFECTS: list[Defect] = []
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
