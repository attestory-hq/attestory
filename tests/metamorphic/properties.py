"""The metamorphic properties: what must hold, for any generated workbook.

A property turns a seed into a case (a layout and its own random choices),
names the jobs it needs (lint or compare runs) and checks their results. The
same check runs on Python's results and on JavaScript's: both must hold the
property, which catches mistakes the two share (parity can't).
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from openpyxl.utils import get_column_letter

from . import snippets as S
from .cases import Layout, Placed, generate
from .engine import Job, Result, covered

# Findings docs/JSON.md documents as making the outcome INCOMPLETE, not as a
# mistake: generated workbooks save no formula results, so a changed formula
# compare can't calculate is "not checked", whatever the change.
INCOMPLETE_KINDS = {"not_calculated", "rule_not_checked", "no_baseline"}


def _mistakes(result: Result) -> list[str]:
    """What compare reports as a mistake: FAIL, and its blocking findings."""
    found = [
        f"compare: {f['severity']} {f['kind']} at {f['location']}"
        for f in result.findings if f["severity"] == "blocking" and f["kind"] not in INCOMPLETE_KINDS
    ]
    return found or ([f"compare: outcome {result.outcome}"] if result.outcome == "FAIL" else [])
from .transforms import TRANSFORMS


@dataclass
class Case:
    layout: Layout
    choice: dict = field(default_factory=dict)  # the property's own choices, kept while minimizing


def _rng(name: str, seed: int) -> random.Random:
    return random.Random(f"{name}:{seed}")


def _diff(before: dict, after: dict, cells=None) -> list[str]:
    keys = set(before) | set(after) if cells is None else set(cells)
    return [
        f"{cell}: {sorted(before.get(cell, ()))} -> {sorted(after.get(cell, ()))}"
        for cell in sorted(keys)
        if before.get(cell, frozenset()) != after.get(cell, frozenset())
    ]


class Property:
    name = ""
    group = ""
    statement = ""

    def case(self, seed: int) -> Case | None:
        layout = generate(seed, list(S.SNIPPETS))
        return Case(layout)

    def jobs(self, case: Case) -> dict[str, Job]:
        raise NotImplementedError

    def check(self, case: Case, results: dict[str, Result]) -> list[str]:
        raise NotImplementedError

    def keep(self, case: Case) -> set[Placed]:
        """Placements the minimizer must keep (the case is about them)."""
        return set()


# ------------------------------------------------------------------ the snippets themselves


class Documented(Property):
    name = "documented_findings"
    group = "specification"
    statement = (
        "Every cell is flagged with exactly the (rule, kind, severity) its snippet's documentation "
        "gives, whatever else is in the workbook."
    )

    def jobs(self, case):
        return {"lint": Job(case.layout.model())}

    def check(self, case, results):
        return _diff(case.layout.expected(), results["lint"].cells)


# ------------------------------------------------------------------ transformations


class RangeIdentities(Property):
    name = "invariant_range_pairing"
    group = "lint"
    statement = "Changing MATCH spelling or using an equivalent OFFSET criterion preserves each range finding."

    def case(self, seed):
        rng = _rng(self.name, seed)
        # Each seed exercises all three scenarios, including aligned controls.
        places = rng.sample(Layout().free(), 5)
        labels = ["sumifs_misaligned", "sumifs_aligned", "sumifs_aligned", "sumifs_misaligned", "sumifs_aligned"]
        layout = Layout([Placed(*spot, name) for spot, name in zip(places, labels, strict=True)])
        return Case(layout, {"seed": seed, "slots": places})

    def jobs(self, case):
        seed = case.choice["seed"]
        before = case.layout.model()
        after = before.copy()
        for item in case.layout.placed:
            col, row = S.slot_origin(item.slot)
            index = case.choice["slots"].index((item.sheet, item.slot))
            target = S._ref(col + 3, row)
            original, changed = before.sheets[item.sheet], after.sheets[item.sheet]
            if index < 3:
                # Lookup keys occupy three rows below the header. A fourth amount
                # keeps the shifted lookup in bounds for every possible position.
                for cells in (original, changed):
                    S.column_values(cells, col, row, ["Region", "East", "West", "North"])
                    S.column_values(cells, col + 1, row, ["Amount", 12, 23, 34, 45])
                start = (row + 2, row + 1, row)[index]
                values = f"{S._ref(col + 1, start)}:{S._ref(col + 1, row + 4 if index == 0 else row + 3)}"
                keys = f"{S._ref(col, row + 1)}:{S._ref(col, row + 3)}"
                key = ("East", "West", "North")[seed % 3]
                match = f'MATCH("{key}",{keys},0)'
                variants = (f"({match})", f"+{match}", f"(({match}))", f"{match}+(0)", f"(+({match}))")
                position = match + "+1" if index == 2 else match
                equivalent = match + "+(1)" if index == 2 else variants[seed % len(variants)]
                original[target] = f"=INDEX({values},{position})"
                changed[target] = f"=INDEX({values},{equivalent})"
            else:
                for cells in (original, changed):
                    S.column_values(cells, col + 2, row, [1, 0, 1, 0])
                first = S._ref(col + 2, row)
                fixed = f"{first}:{S._ref(col + 2, row + 3)}"
                dynamic = f"OFFSET({first},0,0,4,1)"
                prefix, criteria = original[target][:-1].split(",", 1)
                for cells, mask in ((original, fixed), (changed, dynamic)):
                    args = f"{criteria},{mask},1" if seed % 2 else f"{mask},1,{criteria}"
                    cells[target] = f"{prefix},{args})"
        return {"before": Job(before), "after": Job(after)}

    def check(self, case, results):
        expected = case.layout.expected()
        return [
            f"{side}: {diff}"
            for side, result in results.items()
            for diff in _diff(expected, result.cells)
        ]


class Invariant(Property):
    group = "invariance"

    def __init__(self, transform: str):
        self.transform = transform
        self.name = f"invariant_{transform}"
        doc = (TRANSFORMS[transform].__doc__ or "").strip().split("\n")[0]
        self.statement = (
            f"After {transform.replace('_', ' ')}{': ' + doc if doc else ''}, every cell keeps its "
            "findings (rule, kind, severity) at its new place, and compare reports no mistake (formulas "
            "it can't calculate without saved results may make it INCOMPLETE, as documented)."
        )

    def case(self, seed):
        layout = generate(seed, list(S.SNIPPETS))
        return Case(layout, {"seed": seed})

    def _apply(self, case):
        model = case.layout.model()
        return model, TRANSFORMS[self.transform](model, _rng(self.name, case.choice["seed"]))

    def jobs(self, case):
        model, applied = self._apply(case)
        if applied is None:
            return {}
        changed, _ = applied
        return {"before": Job(model), "after": Job(changed), "compare": Job(changed, original=model)}

    def check(self, case, results):
        if not results:
            return []
        _, (_, moved) = self._apply(case)
        before = {moved(cell): v for cell, v in results["before"].cells.items()}
        return _diff(before, results["after"].cells) + _mistakes(results["compare"])


# ------------------------------------------------------------------ independent findings


class PatternSpelling(Property):
    name = "invariant_pattern_spelling"
    group = "lint"
    statement = "Equivalent local references preserve both correct and broken patterns."

    def case(self, seed):
        places = _rng(self.name, seed).sample(Layout().free(), 2)
        return Case(Layout([Placed(*spot, kind) for spot, kind in
                            zip(places, ("pattern_break", "pattern_kept"), strict=True)]), {"seed": seed})

    def jobs(self, case):
        before = case.layout.model()
        after = before.copy()
        for item in case.layout.placed:
            col, row = S.slot_origin(item.slot)
            cell = f"{get_column_letter(col + 2)}{row + 2}"
            if case.choice["seed"] % 3 == 0:
                left, right = get_column_letter(col), get_column_letter(col + 1)
                for r in range(row, row + 5):
                    for model in (before, after):
                        cells = model.sheets[item.sheet]
                        cells[f"{left}{r}"] = 1
                        cells[f"{get_column_letter(col + 2)}{r}"] = f"={left}{r}+{right}{r}"
                end = row + 1 if item.snippet == "pattern_break" else row + 2
                before.sheets[item.sheet][cell] = f"={left}{end}+{right}{end}"
                after.sheets[item.sheet][cell] = f"=SUM({left}{end}:{right}{end})"
                continue
            prefix = "$" if case.choice["seed"] % 2 else "'" + item.sheet.replace("'", "''") + "'!"
            after.sheets[item.sheet][cell] = "=" + prefix + before.sheets[item.sheet][cell][1:]
        return {"before": Job(before), "after": Job(after)}

    def check(self, case, results):
        return [f"{side}: {diff}" for side, result in results.items()
                for diff in _diff(case.layout.expected(), result.cells)]


class SubtotalIdentities(Property):
    name = "invariant_subtotal_spelling"
    group = "lint"
    statement = "Partitioning a subtotal, adding zero or multiplying by one half preserves the expected findings."

    def case(self, seed):
        rng = _rng(self.name, seed)
        # Keep each rewrite paired with a clean control, even in a one-seed run.
        places = rng.sample(Layout().free(), 10)
        layout = Layout([Placed(*spot, "total_once" if i % 2 else "total_twice") for i, spot in enumerate(places)])
        return Case(layout, {"seed": seed, "slots": places})

    def jobs(self, case):
        seed = case.choice["seed"]
        before = case.layout.model()
        after = before.copy()
        for item in case.layout.placed:
            col, row = S.slot_origin(item.slot)
            column = get_column_letter(col)
            scenario = case.choice["slots"].index((item.sheet, item.slot)) // 2
            subtotal, total = f"{column}{row + 4}", f"{column}{row + 5}"
            original, changed = before.sheets[item.sheet], after.sheets[item.sheet]
            if scenario == 0:
                cut = row + seed % 3
                spans = [f"{column}{row}:{column}{cut}", f"{column}{cut + 1}:{column}{row + 3}"]
                if seed % 2:
                    spans.reverse()
                changed[subtotal] = f"=SUM({','.join(spans)})"
            elif scenario == 1:
                base = original[subtotal][1:]
                changed[subtotal] = f"={base}+0" if seed % 2 else f"=0+{base}"
            else:
                if scenario == 4:
                    scale = f"{get_column_letter(col + 1)}{row}"
                    changed[scale] = 2
                    remove = f"{column}{row + 1}" if item.snippet == "total_twice" else subtotal
                    inner = f"(SUM({column}{row}:{subtotal})-{remove})"
                    original[total] = f"={inner}*2"
                    changed[total] = f"={scale}*{inner}" if seed % 2 else f"={inner}*{scale}"
                    continue
                if scenario == 3:
                    # Two blocks occupy five rows. The first subtotal covers
                    # two details, the second covers one.
                    for cells in (original, changed):
                        cells[f"{column}{row + 2}"] = f"=SUM({column}{row}:{column}{row + 1})"
                        cells[subtotal] = f"=SUM({column}{row + 3}:{column}{row + 3})"
                # All details plus the subtotal give two copies. Omitting
                # the first detail makes halving an invalid correction.
                first = row + int(item.snippet == "total_twice")
                base = f"SUM({column}{first}:{subtotal})"
                original[total] = f"={base}/2"
                changed[total] = f"={base}*0.5" if seed % 2 else f"=0.5*{base}"
        return {"before": Job(before), "after": Job(after)}

    def check(self, case, results):
        expected = case.layout.expected()
        return [
            f"{side}: {diff}"
            for side, result in results.items()
            for diff in _diff(expected, result.cells)
        ]


class AddUnrelated(Property):
    group = "independence"

    def __init__(self, kind: str):
        self.kind = kind  # "error" or "warning"
        self.name = f"add_unrelated_{kind}"
        verb = "escalate" if kind == "error" else "downgrade"
        self.statement = (
            f"Adding an unrelated {kind.upper()} in a free slot doesn't {verb} or otherwise change "
            "the findings of the cells already there."
        )

    def case(self, seed):
        rng = _rng(self.name, seed)
        layout = generate(seed, list(S.SNIPPETS))
        free = layout.free()
        if not free:
            return None
        sheet, slot = rng.choice(free)
        pool = S.ERRORS if self.kind == "error" else S.WARNINGS
        return Case(layout, {"added": Placed(sheet, slot, rng.choice(pool))})

    def jobs(self, case):
        return {"before": Job(case.layout.model()), "after": Job(case.layout.with_(case.choice["added"]).model())}

    def check(self, case, results):
        cells = {c for p in case.layout.placed for c in case.layout.cells_of(p)}
        return _diff(results["before"].cells, results["after"].cells, cells)


class RemoveUnrelated(Property):
    name = "remove_unrelated"
    group = "independence"
    statement = "Removing one snippet leaves the findings of the others' cells as they were."

    def case(self, seed):
        rng = _rng(self.name, seed)
        layout = generate(seed, list(S.SNIPPETS))
        if len(layout.placed) < 2:
            return None
        return Case(layout, {"removed": rng.choice(layout.placed)})

    def keep(self, case):
        return {case.choice["removed"]}

    def jobs(self, case):
        return {"before": Job(case.layout.model()), "after": Job(case.layout.without(case.choice["removed"]).model())}

    def check(self, case, results):
        rest = case.layout.without(case.choice["removed"])
        cells = {c for p in rest.placed for c in rest.cells_of(p)}
        return _diff(results["before"].cells, results["after"].cells, cells)


# ------------------------------------------------------------------ comparison


class CompareIdentical(Property):
    name = "compare_identical"
    group = "comparison"
    statement = "Comparing a workbook with itself passes, with no error or warning."

    def jobs(self, case):
        model = case.layout.model()
        return {"compare": Job(model, original=model)}

    def check(self, case, results):
        r = results["compare"]
        problems = [] if r.outcome == "PASS" else [f"outcome {r.outcome}"]
        return problems + [
            f"{f['severity']} {f['kind']} at {f['location']}" for f in r.findings if f["severity"] != "info"
        ]


class CompareSwap(Property):
    group = "comparison"

    def __init__(self, name, statement, pairs, expect_fail):
        self.name, self.statement, self.pairs, self.expect_fail = name, statement, pairs, expect_fail

    def case(self, seed):
        rng = _rng(self.name, seed)
        layout = generate(seed, list(S.SNIPPETS))
        free = layout.free()
        if not free or not self.pairs:
            return None
        sheet, slot = rng.choice(free)
        before, after = rng.choice(self.pairs)
        return Case(layout, {"before": Placed(sheet, slot, before) if before else None, "after": Placed(sheet, slot, after)})

    def jobs(self, case):
        before = case.layout.with_(case.choice["before"]) if case.choice["before"] else case.layout
        after = case.layout.with_(case.choice["after"])
        return {"compare": Job(after.model(), original=before.model())}

    def check(self, case, results):
        r = results["compare"]
        target = case.choice["after"]
        cells = Layout([target]).cells_of(target)
        expected = Layout([target]).expected()
        blocking = [f for f in r.findings if f["severity"] == "blocking" and covered(f) & cells]
        if self.expect_fail:
            hits = [f for f in blocking if covered(f) & set(expected)]
            shown = [(f["severity"], f["kind"], f["location"]) for f in r.findings if f["severity"] != "info"]
            return [] if r.outcome == "FAIL" and hits else [
                f"expected FAIL with an error at {sorted(expected)}; got {r.outcome}, {shown}"
            ]
        # A correction: the mistake it corrects isn't reported as an error
        # again (other documented checks of the edit itself, such as a range
        # narrowed, still apply).
        before = case.choice["before"]
        corrected = {kind for entries in Layout([before]).expected().values() for _, kind, _ in entries}
        return [f"blocking {f['kind']} at {f['location']}" for f in blocking if f["kind"] in corrected]


class CompareRelocated(Property):
    name = "compare_relocated"
    group = "comparison"
    statement = (
        "Inserting blank rows between blocks (references moved as Excel does) is no new mistake: "
        "compare reports no mistake."
    )

    def case(self, seed):
        return Case(generate(seed, list(S.SNIPPETS)), {"seed": seed})

    def jobs(self, case):
        model = case.layout.model()
        applied = TRANSFORMS["insert_rows"](model, _rng(self.name, case.choice["seed"]))
        if applied is None:
            return {}
        return {"compare": Job(applied[0], original=model)}

    def check(self, case, results):
        if not results:
            return []
        return _mistakes(results["compare"])


def _fails(name):
    return S.place(name, 0).compare == "fail"


PROPERTIES: list[Property] = [
    Documented(),
    RangeIdentities(),
    *[Invariant(name) for name in (
        "function_case", "whitespace", "wrap_whole", "wrap_call", "wrap_range_argument", "swap_terms",
        "add_sheet", "rename_sheet", "reorder_sheets", "formatting", "metadata", "insert_rows",
    )],
    PatternSpelling(),
    SubtotalIdentities(),
    AddUnrelated("error"),
    AddUnrelated("warning"),
    RemoveUnrelated(),
    CompareIdentical(),
    CompareSwap(
        "compare_new_blocking", "An edit that brings in a mistake compare is documented to fail on fails, "
        "with an error at the mistake's cell.", [(None, n) for n in S.FAILS_COMPARE], True,
    ),
    CompareSwap(
        "compare_escalation", "An edit that turns a warning into an error compare is documented to fail on "
        "fails, with an error at that cell.",
        [(a, b) for a, b in S.ESCALATIONS if _fails(b)], True,
    ),
    CompareSwap(
        "compare_correction", "An edit that corrects a mistake isn't reported as that mistake, newly "
        "made, at its cells.",
        S.CORRECTIONS, False,
    ),
    CompareRelocated(),
]
BY_NAME = {p.name: p for p in PROPERTIES}
