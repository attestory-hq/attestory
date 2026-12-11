"""Run properties over seeds in Python and JavaScript; shrink what fails."""

from __future__ import annotations

from dataclasses import dataclass

from .cases import Layout
from .engine import node_available, run_javascript, run_python
from .properties import Case, Property


@dataclass
class Failure:
    prop: str
    seed: int
    engine: str  # "python", "javascript" or "both"
    problems: list[str]
    case: Case


def run(properties: list[Property], seeds, javascript: bool = True) -> tuple[list[Failure], int]:
    """Every property on every seed; returns the failures and how many cases ran."""
    cases, jobs = [], {}
    for prop in properties:
        for seed in seeds:
            case = prop.case(seed)
            if case is None:
                continue
            named = prop.jobs(case)
            cases.append((prop, seed, case, named))
            for key, job in named.items():
                jobs[f"{prop.name}/{seed}/{key}"] = job
    engines = {"python": run_python(jobs)}
    if javascript and node_available():
        engines["javascript"] = run_javascript(jobs)
    failures = []
    for prop, seed, case, named in cases:
        found = {}
        for engine, results in engines.items():
            mine = {key: results[f"{prop.name}/{seed}/{key}"] for key in named}
            crashed = [f"{key}: {r.error}" for key, r in mine.items() if r.error]
            found[engine] = crashed or prop.check(case, mine)
        failing = [engine for engine, problems in found.items() if problems]
        if failing:
            engine = "both" if len(failing) == len(engines) > 1 else failing[0]
            failures.append(Failure(prop.name, seed, engine, found[failing[0]], case))
    return failures, len(cases)


def problems(prop: Property, case: Case, javascript: bool) -> list[str]:
    jobs = prop.jobs(case)
    results = run_javascript(jobs) if javascript else run_python(jobs)
    crashed = [f"{key}: {r.error}" for key, r in results.items() if r.error]
    return crashed or prop.check(case, results)


def minimize(prop: Property, failure: Failure) -> tuple[Case, list[str]]:
    """Drop placements one at a time while the property still fails (in the
    engine it failed in: Python when both). Keeps the ones the case is about.
    Returns the smallest case and its own problems."""
    javascript = failure.engine == "javascript"
    case, found = failure.case, failure.problems
    keep = prop.keep(case)
    changed = True
    while changed:
        changed = False
        for item in list(case.layout.placed):
            if item in keep:
                continue
            smaller = Case(case.layout.without(item), case.choice)
            smaller_problems = problems(prop, smaller, javascript)
            if smaller_problems:
                case, found, changed = smaller, smaller_problems, True
                break
    return case, found


def describe(prop: Property, failure: Failure, case: Case, found: list[str]) -> str:
    lines = [
        f"{prop.name} (seed {failure.seed}, {failure.engine}): {prop.statement}",
        f"  minimal case: {Layout.literal(case.layout)}" + (f" with {case.choice}" if case.choice else ""),
    ]
    lines += [f"  - {p}" for p in found[:6]]
    return "\n".join(lines)
