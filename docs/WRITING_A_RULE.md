# Writing a lint rule

A lint rule reads one workbook and reports a formula mistake that Excel
doesn't show. Every rule exists twice: in Python (`attestory lint`, the
Python library) and in JavaScript (the browser checker and the desktop app).
The parity tests run both on the same workbooks and fail on any difference,
down to a comma in the message.

This guide follows a real rule, **REF001**, from start to finish. REF001
reports `INDIRECT` reading a sheet whose name is typed as text, such as
`=INDIRECT("Data!A"&ROW())`: renaming the Data sheet updates ordinary
references but not text, so the formula shows `#REF!` with no warning.

Pick your own rule from [Rule ideas](RULE_IDEAS.md), or open a
[rule idea issue](https://github.com/attestory-hq/attestory/issues/new?template=rule_idea.yml)
first if it isn't listed. Set up the repository with
[CONTRIBUTING](../CONTRIBUTING.md) before you start (Node is needed: without
it the parity tests are skipped).

## The files you'll touch

| Step | File | For REF001 |
|---|---|---|
| 1. Tests first | `tests/test_lint.py` | `test_sheet_names_typed_in_indirect_are_worth_a_look` |
| 2. Python rule | `src/attestory/core/lint.py` | `_sheets_in_text`, plus a line in `RULES` and in `lint()` |
| 3. Message | `src/attestory/core/messages.py` | the `sheet_name_in_text` branch of `describe()` |
| 4. JavaScript port | `web/attestory-core.mjs` | `sheetsInText`, its `describe()` case, `LINT_RULES`, the runner |
| 5. Parity | `tests/test_js_lint_parity.py` | nothing to add: it reuses step 1's workbooks |
| 6. Docs | `docs/LINT.md`, `docs/JSON.md`, `README.md`, `src/attestory/cli/lint.py`, `CHANGELOG.md` | a section, a finding kind, a table row, the `--help` text, a line |

## 1. Pick a code and write the tests

**The code.** The prefix says what kind of rule it is, and decides whether
it can fail a workbook:

| Prefix | Means | Can fail the workbook |
|---|---|---|
| `ERR` | The result is wrong, or very likely wrong | Yes, with a `BLOCKING` finding |
| `STR` | The structure looks wrong (patterns, types) | No |
| `PERF` | Slow to calculate | No |
| `REF` | A reference that will break later | No |
| `CALC` | Results missing from the file | No |
| `COMP` | Won't work in some Excel versions | No |

Take the next free number in the prefix (REF001 was the first `REF`). A rule
that is often right to report, but also common in sound models, is **off by
default** (`default=False`): ERR003 typed numbers and PERF001 volatile
functions are, because good models use both.

**The fixture workbook is code.** Lint tests don't commit `.xlsx` files: each
test builds its workbook with openpyxl, so a reviewer reads exactly what's in
it. `_snapshot(build)` in `tests/test_lint.py` creates a workbook whose first
sheet is `Model`, calls your `build(book, sheet)`, saves it to bytes and
reads it back the way `attestory lint` would. Put every look-alike that must
**not** be reported in the same workbook, with a comment saying why:

```python
# tests/test_lint.py

def test_sheet_names_typed_in_indirect_are_worth_a_look():
    def build(book, s):
        s.title = "Front"
        book.create_sheet("Data")["A1"] = 1
        book.create_sheet("Q1 Plan")["B1"] = 2
        s["A3"] = 1
        s["B2"] = '=INDIRECT("Data!A"&ROW())'
        s["B3"] = "=INDIRECT(\"'Q1 Plan'!B\"&A3)"
        s["B4"] = '=INDIRECT(A4&"!B2")'  # the name comes from a cell: fine
        s["B5"] = '=INDIRECT("Old!A1")'  # no such sheet: already #REF!, ERR006's job
        s["B6"] = '=INDIRECT("[Book.xlsx]Data!A1")'  # another workbook
        s["B7"] = '="Data!A1"'  # text, but not read through INDIRECT

    report = lint(_snapshot(build), select=["REF001"])
    [finding] = report.findings
    assert (finding.severity, finding.locations, finding.references) == (
        "review", ["Front!B2", "Front!B3"], ["Data", "Q1 Plan"]
    )
    assert finding.explanation.startswith(
        "2 formulas on the Front sheet read the Data and Q1 Plan sheets through INDIRECT"
    )
    assert report.outcome == "PASS"
```

Two things about these tests matter for parity (step 5):

- The parity test reruns **every test in `test_lint.py` that takes no
  arguments** and records each workbook it builds through `_snapshot`. A
  `@pytest.mark.parametrize` test isn't recorded, so keep at least one plain
  test whose workbook makes your rule fire.
- Workbooks saved by Excel store each formula's result; openpyxl doesn't. If
  your rule reads saved results (`cell.value` of a formula cell), see how
  `tests/test_js_lint_parity.py`'s `_errors` types its error cells by hand.

Run the test and watch it fail:

```sh
pytest tests/test_lint.py -k indirect
```

## 2. The Python rule

Everything goes in `src/attestory/core/lint.py`.

**Register it** in `RULES`, in code order within its prefix:

```python
Rule("REF001", "Sheet names aren't typed as text in INDIRECT"),
```

The label is a sentence saying what a passing workbook looks like; it's shown
in the report's list of checks.

**Write the function.** It takes the `WorkbookSnapshot` (and `_Parsed`, a
cache of each formula's function calls and tokens, when it reads formulas)
and returns a list of `Finding`s:

```python
def _sheets_in_text(snapshot: WorkbookSnapshot, parsed: _Parsed) -> list[Finding]:
    """INDIRECT reading a sheet named in text: renaming the sheet updates
    ordinary references but not text. One finding per sheet."""
    sheets = {name.upper(): name for name in snapshot.sheets}
    by_sheet: dict[str, tuple[list[str], list[str]]] = {}
    for location, sheet, cell in _formulas(snapshot):
        named = []
        for name, arguments in parsed.calls(cell.formula):
            if name == "INDIRECT" and arguments:
                named += [n for n in _named_sheets(arguments[0], sheets) if n not in named]
        if named:
            locations, all_named = by_sheet.setdefault(sheet, ([], []))
            locations.append(location)
            all_named += [n for n in named if n not in all_named]
    return [
        make_finding(
            "sheet_name_in_text", locations[0], REVIEW,
            after=cell_state(snapshot.cells[locations[0]]), locations=locations, references=named,
            sheet=sheet,
        )
        for sheet, (locations, named) in by_sheet.items()
    ]
```

What to reuse rather than rewrite:

- `_formulas(snapshot)` yields `(location, sheet, cell)` for every formula;
  `snapshot.cells` maps `"Sheet!A1"` to a `Cell` with `formula`, `value`,
  `value_type` and `uncalculated`. `_formulas` also keeps the rule within its
  [time limit](LINT.md#time-limit); a rule whose main loop goes over
  something else calls `tick()` (`attestory.core.deadline`) once per item, at
  the same places in Python and JavaScript, so both stop on the same rules.
- `parsed.calls(formula)` gives `(function name, [argument text, ...])` for
  each call, but **only for the functions listed in `_CALLED`** (it skips
  tokenizing formulas that call none of them). REF001 finds `INDIRECT`, which
  is there through `VOLATILE`. If your rule looks for another function, add
  it to `_CALLED` in Python and `LINT_CALLED` in JavaScript, or it will
  silently find nothing.
- `parsed.tokens(formula)` gives the formula's tokens (openpyxl's tokenizer);
  `core/formulas.py`, `core/align.py` (`parse_reference`, `range_box`) and
  `core/subtotals.py` already parse references, ranges and totals.
- `make_finding(kind, location, severity, **data)` builds the finding and
  its message (step 3). Pass `after=cell_state(cell)` so the report shows the
  formula, and `locations=` when one finding covers several cells.

**Severity:** `BLOCKING` fails the workbook (only `ERR` rules should use it,
and only when the mistake is certain), `REVIEW` is worth a look, `INFO` is
for the record. REF001 is `REVIEW`: the formula works today.

**Group findings** when one mistake repeats: REF001 gives one finding per
sheet listing every cell, not one per cell, so a column of 500 copied
formulas is one line in the report.

**Run it** by adding a line to the `runners` table in `lint()`:

```python
"REF001": lambda: _sheets_in_text(snapshot, parsed),
```

`lint()` sets each finding's `code`, sorts the findings and adds the check.

## 3. The message

`make_finding` calls `describe(kind, location, data)` in
`src/attestory/core/messages.py`, which returns a title, an explanation and a
next step. REF001's:

```python
if kind == "sheet_name_in_text":
    cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
    count = len(cells)
    listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
    named = data.get("references") or []
    sheets = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]
    noun = f"the {sheets} sheet{'s' if len(named) != 1 else ''}"
    who = (
        f"{_upper_first(where)} reads {noun} through INDIRECT, with the sheet's name typed as "
        f"text ({after.get('formula')})"
        if count == 1
        else f"{count} formulas on the {data.get('sheet')} sheet read {noun} through INDIRECT, "
        f"with the sheet's name typed as text ({listed})"
    )
    return (
        "Sheet name typed in INDIRECT",
        (
            f"{who}. Renaming a sheet updates ordinary references but not text, so "
            f"{'these formulas' if count != 1 else 'this formula'} would show #REF! with no warning."
        ),
        "Refer to the sheet directly where you can, or keep its name in one cell the formulas read.",
    )
```

Which gives, for one cell:

> **Sheet name typed in INDIRECT.** Cell B2 on the Front sheet reads the Data
> sheet through INDIRECT, with the sheet's name typed as text
> (`=INDIRECT("Data!A"&ROW())`). Renaming a sheet updates ordinary references
> but not text, so this formula would show #REF! with no warning.
> Refer to the sheet directly where you can, or keep its name in one cell the
> formulas read.

How to write it:

1. **State the certain fact first.** Name the cell, show the formula, and say
   what Attestory knows for sure: "reads the Data sheet through INDIRECT,
   with the sheet's name typed as text". No "might", no "possibly" here.
2. **Say what happens, not what the author meant.** The rule can't know why
   the formula was written that way, so leave intent open: "would show #REF!
   with no warning", "Each value is matched with the Region one row above it.
   Check whether that offset is intentional." (ERR001). Never "this is wrong"
   or "you made a mistake".
3. **End with what to do**, as one sentence starting with a verb, in the
   next step: "Refer to the sheet directly where you can, ...". When the
   finding may be deliberate, make the step conditional: "If it isn't
   intentional, make the ranges start and end on the same rows."
4. **Plain words.** Write for someone who knows Excel, not Python: "cell B2
   on the Front sheet", not `Front!B2`; "typed as text", not "string
   literal". Count properly ("1 formula", "2 formulas") and list at most five
   cells, then "and N more".
5. **Titles are short and say the problem**, without a verb tense: "Sheet
   name typed in INDIRECT", "SUMIFS ranges don't line up".

Add the finding kind (`sheet_name_in_text`) to the lint row of "Finding
kinds" in [JSON output](JSON.md); `tests/test_json_format.py` fails on a kind
that isn't listed.

## 4. The JavaScript port

`web/attestory-core.mjs` is a line-by-line port of the Python core. Port
each piece next to its neighbours and say what it ports, so the next person
finds it:

```js
// REF001 (port of attestory.core.lint._sheets_in_text): INDIRECT reading a
// sheet named in text; renaming the sheet updates ordinary references but
// not text. One finding per sheet.
function sheetsInText(snapshot, parsed) {
  const sheets = new Map(snapshot.sheets.map((name) => [name.toUpperCase(), name]));
  const bySheet = new Map();
  for (const [location, sheet, cell] of formulaCells(snapshot)) {
    const named = [];
    for (const [name, args] of parsed.calls(cell.formula)) {
      if (name !== "INDIRECT" || !args.length) continue;
      for (const n of namedSheets(args[0], sheets)) if (!named.includes(n)) named.push(n);
    }
    if (!named.length) continue;
    if (!bySheet.has(sheet)) bySheet.set(sheet, [[], []]);
    const [locations, allNamed] = bySheet.get(sheet);
    locations.push(location);
    for (const n of named) if (!allNamed.includes(n)) allNamed.push(n);
  }
  return [...bySheet].map(([sheet, [locations, named]]) => finding("sheet_name_in_text", locations[0], REVIEW,
    {after: state(snapshot.cells[locations[0]]), locations, references: named, sheet}));
}
```

The four places, matching Python's:

| Python | JavaScript |
|---|---|
| `RULES` | `LINT_RULES` (same code, label and `default`) |
| `_CALLED` | `LINT_CALLED` |
| the rule function | a camelCase function, `// port of ...` above it |
| `runners` in `lint()` | `runners` in `lintSnapshot()` |
| `describe()` in `messages.py` | the `case "sheet_name_in_text":` in `describe()` |

Traps that make parity fail:

- **Order.** Python dicts and JavaScript `Map`s keep insertion order, so
  iterate the same things in the same order. Don't iterate a JavaScript
  `Set` of strings where Python sorts, or the reverse.
- **Formatting values.** Python's `str()` of a number or `None` differs from
  JavaScript's (`1.0` vs `1`, `None` vs `null`): use `pyStr()` where the
  Python message formats a value with an f-string.
- **Missing fields.** Python's report leaves a finding field out only when
  it is `None`; JavaScript's `finding()` leaves out any empty one. When there
  is nothing to report in a field, pass `None` in Python, not `[]` or `""`.
- **Regular expressions.** Python's `re` and JavaScript's `RegExp` differ on
  Unicode classes and `\w`; spell character ranges out, as REF001's
  `SHEET_IN_TEXT` does.

The desktop app loads a copy of this file, made when the app is built
(`npm run sync-core` in `desktop/`); never edit `desktop/ui/vendor/`, and
don't commit it.

## 5. Parity tests

`tests/test_js_lint_parity.py` builds every workbook `test_lint.py` builds,
lints each with Python and with JavaScript (through `tests/js/parity_driver.mjs`)
three ways (`--select ALL`, the defaults, and `--select ERR,STR001 --ignore ERR006`),
and compares the two reports field by field:

```sh
pytest tests/test_lint.py tests/test_js_lint_parity.py
```

- `test_javascript_lints_like_python` prints the first difference for each
  workbook, named after the test that built it and the option set, such
  as `sheet_names_typed_in_indirect_are_worth_a_look_0#0: ...`.
- `test_cases_cover_every_rule` fails until some workbook makes your rule
  fire with `--select ALL`: that's the plain test from step 1.
- `test_unknown_rule_fails_in_both` lists every rule code in its expected
  error message; add yours there.

If the parity tests are **skipped**, Node isn't installed: install it and run
them again before opening the pull request.

## 6. Docs and the rest

- **[Lint rules](LINT.md)**: a section `### REF001: a sheet name typed as
  text in INDIRECT` in code order. Say what it finds, show a formula it
  flags, and list what it deliberately leaves alone and why (REF001: a name
  that comes from a cell, another workbook, a sheet that doesn't exist).
- **[README](../README.md)**: a row in "What it finds".
- **`src/attestory/cli/lint.py`**: the rule in the `--help` text.
- **`tests/test_lint.py`**: if the rule is on by default, add it to
  `test_default_rules_leave_out_the_noisy_ones`; if it's off,
  `tests/test_public_api.py`'s `test_lint_workbook_runs_every_rule_with_all`
  lists the off rules.
- **[CHANGELOG](../CHANGELOG.md)**: a line under "Unreleased" saying what a
  user now sees, such as "**REF001**: `INDIRECT` reading a sheet whose name is
  typed as text."

## 7. Run everything

```sh
pytest                 # every Python test, including both parity suites
ruff check .           # the whole repository, as CI does
```

Then try the rule on real workbooks you're allowed to use, with the rule
selected on its own:

```sh
attestory lint ~/some-workbooks/*.xlsx --select REF001
```

Read every finding. A rule that is right only half the time teaches people
to ignore the report: make it stricter, or off by default. Say in the pull
request how many workbooks you tried it on and what it found (no file names
or contents from anyone else's workbooks).

## Checklist

- [ ] A plain test builds a workbook where the rule fires, with the
      look-alikes it must leave alone.
- [ ] Python: `RULES`, the function, `runners`, `_CALLED` if it looks for a
      new function.
- [ ] Message: certain fact, intent left open, a next step.
- [ ] JavaScript: `LINT_RULES`, the port, `runners`, `LINT_CALLED`,
      `describe()`.
- [ ] `pytest tests/test_lint.py tests/test_js_lint_parity.py` passes, and
      wasn't skipped.
- [ ] `docs/LINT.md`, `docs/JSON.md`, README table, `--help`, CHANGELOG.
- [ ] `pytest` and `ruff check .` pass.
