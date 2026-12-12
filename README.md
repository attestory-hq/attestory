![Attestory banner with a tilted red-orange spreadsheet cell on a citron background](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

# Attestory

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**Find the formulas that are quietly wrong in any Excel workbook, whoever or
whatever edited it.**

Excel shows no error when a SUMIFS pairs each amount with the wrong row.
Attestory does:

```text
FAIL Model.xlsx: 1 problem found. Review it before sharing this workbook.
  ERR001 Summary!D4  SUMIFS ranges don't line up
      Cell D4 on the Summary sheet has the formula =SUMIFS(Data!C3:C41,Data!A2:A40,B4).
      SUMIFS pairs Data!C3:C41 with Data!A2:A40 cell by cell, but the two start 1 row
      apart. Each value is matched with the Region one row above it. Check whether that
      offset is intentional.
      What to do: If it isn't intentional, make the ranges start and end on the same rows
      (or columns).
```

```sh
attestory lint Model.xlsx
```

False alarm? [Tell us](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml): a finding
that shouldn't fire is a bug, and a formula (or a small anonymised workbook)
is enough to fix it.

The checks run on your computer, with fixed rules and no AI: the same file
always gives the same answer, and it's never uploaded. Attestory is free and
open source, all of it.

## Contributing

New lint rules are the easiest first change: read
[CONTRIBUTING](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md), follow
[Writing a lint rule](https://github.com/attestory-hq/attestory/blob/main/docs/WRITING_A_RULE.md), and pick one from
[Rule ideas](https://github.com/attestory-hq/attestory/blob/main/docs/RULE_IDEAS.md).

## What it finds

| Code | Finds | By default |
|---|---|---|
| ERR001 | Conditional sums and INDEX/MATCH whose ranges start on different rows | on |
| ERR002 | A total that adds up a subtotal and the cells it already adds up | on |
| ERR003 | A typed number next to cell references, such as `=B4*1.05` | off |
| ERR004 | A dynamic array blocked by other cells (`#SPILL!`) | on |
| ERR005 | An approximate lookup on data that isn't sorted | on |
| ERR006 | Cells showing Excel errors (`#REF!`, `#DIV/0!`, ...) | on |
| ERR007 | Circular references | on |
| ERR008 | Formulas that refer to deleted cells but show no error | off (experimental) |
| STR001 | A formula that breaks the pattern of its row or column | on |
| STR002 | Numbers stored as text in a column of numbers | off (experimental) |
| STR003 | A column total that leaves out the numbers right above it | off (experimental) |
| STR004 | The same number typed into many different formulas | off (experimental) |
| PERF001, PERF002 | Volatile functions; whole columns in array formulas | off |
| REF001 | A sheet name typed as text in `INDIRECT` | on |
| CALC001 | Formulas saved without a result (files written by scripts) | on |
| COMP001 | Functions Excel 2019 and earlier don't have | off |

A workbook fails when an ERR rule finds something; the others are worth a
look. Choose rules with `--select` and `--ignore`, or in `.attestory.toml`.
Each rule, what it leaves alone and why: [Lint rules](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md).

## Try it

You need Python 3.11 or newer.

```sh
python -m pip install attestory
attestory demo
```

`attestory demo` works in `./attestory-demo`, in three steps:

1. It checks a sample sales workbook, `Sales.xlsx`, whose North total sums
   amounts one row off from their regions: **FAIL**, with the ERR001 finding
   above.
2. It checks the same workbook with the total fixed: **PASS**.
3. It compares a forecast before and after an edit that replaced a formula
   with the number it showed: **FAIL**.

Each check also writes its HTML report there. Then check a workbook of your
own, fix what it finds in Excel, and check it again:

```sh
attestory lint Model.xlsx --html-report report.html
```

## No install: the browser checker

[attestory-hq.github.io/attestory](https://attestory-hq.github.io/attestory/)
runs the same checks inside the page: drop a workbook to check it, or add
the version from before an edit to see what changed. "Try a sample" checks
the sales workbook from the demo and highlights the two ranges; "See it
fixed" shows the finding clear. After fixing your own workbook in Excel,
"Check again" re-reads it (in Chrome and Edge; elsewhere, drop it again). The
page makes no network requests, and the files never leave your computer.

## Compare two versions

When you have the workbook from before an edit, `attestory compare` shows
what the edit changed and what it broke:

```sh
attestory compare Model-before.xlsx Model.xlsx
```

An AI tool asked to tidy a forecast replaced the total's formula with the
number it showed. The total still looks right; it just won't change when the
inputs do:

| | `Revenue!B4` |
|---|---|
| Before the edit | `=SUM(B2:B3)` |
| After | `412000`, a typed number |
| Attestory | **FAIL**: formula replaced by a typed value |

It also fails a formula deleted or saved as text, a number saved as text, a
typed number or a floor added to a formula, a narrowed range, an error hidden
with `IFERROR`, a lookup made approximate, a total that misses inserted
lines, a name pointed elsewhere, a new Excel error, and a broken rule of
your own (`--rules`). Inserted rows and renamed sheets are followed, and the
report separates the cells edited from the values that changed as a result.
The full list: [Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md).

Attestory stores nothing between runs, so keep a copy before asking an AI to
change a workbook.

## Check an edit against what you asked for

AI tools can record what they were asked in a **change list**: a sheet in
the workbook, in an [open format](https://github.com/attestory-hq/attestory/blob/main/docs/CHANGE_LIST.md),
listing each request, the cells it may change and how to tell it was done.
`attestory compare` checks the edit against it and reports each request as
done, done wrong or not done, plus the edits nobody asked for. A request done
wrong fails the check. A [skill for Claude for Excel](https://github.com/attestory-hq/attestory/blob/main/skills/claude-excel/)
makes the AI write the list (being tested); scripts can pass the same list
as YAML with `--change-list requests.yaml`.

## For agents and CI

Both commands print one line of JSON with `--json` and give the verdict in
their exit code:

```sh
attestory lint Model.xlsx --json
attestory compare Model-before.xlsx Model.xlsx --json
```

| Exit code | `lint` | `compare` |
|---|---|---|
| 0 | every workbook passed | PASS |
| 1 | a workbook failed | FAIL |
| 2 | a workbook couldn't be read | couldn't run (missing or unreadable file, invalid rules) |
| 3 | a required rule stopped at the time limit | INCOMPLETE: a required check couldn't run |

In Python, the same two checks return the same reports, from paths or bytes:

```python
import attestory

report = attestory.compare_workbooks("Model-before.xlsx", "Model.xlsx")
if report["outcome"] != "PASS":
    print(report["headline"])
attestory.lint_workbook(edited_bytes, select="ERR")
```

Every field, and the promise that fields are only added within a
`format_version`: [JSON output](https://github.com/attestory-hq/attestory/blob/main/docs/JSON.md).
More examples, including an agent that checks its edit before saving:
[integrations](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md#python).

## Why you can trust the result

- **Your workbook stays on your computer.** The command line, the Python
  library and the browser checker work on local files and send nothing.
- **Rules, not AI guesses.** Every check compares cells, formulas and saved
  results, and the report lists what wasn't checked.
- **Checks you can read.** They're in
  [`src/attestory/core`](https://github.com/attestory-hq/attestory/blob/main/src/attestory/core/audit.py),
  under the Apache-2.0 licence; the browser checker runs a copy the tests
  keep identical, case by case.
- **A report you can hand on.** `--html-report` writes a standalone page
  naming the files by their SHA-256 fingerprints, every finding and every
  check.

## Limits

- `.xlsx` and `.xlsm` files only. Macros aren't run, and values from other
  workbooks are listed, not checked.
- Files saved by scripts (openpyxl, most AI agents) store formulas without
  their results. Attestory calculates simple ones (`+ - * / ^ %`, `SUM`,
  `MIN`, `MAX`, `AVERAGE`); for the rest, open and save the file in Excel, or
  the result is INCOMPLETE where an edit reached them.
- A PASS means the listed checks found nothing, not that the model is
  financially right.

## Questions

**Does it work with Copilot, Claude or ChatGPT edits?** Yes: Attestory reads
the saved file, so it doesn't matter which tool, script or person edited it.
See [Using Attestory with AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md).

**Can it check every save automatically?** The [desktop app](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md),
in preview, checks workbooks as you save them. See the [desktop downloads and build instructions](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md#run-it-without-installing).

**Does it keep a history of versions?** No: each check reads the files you
give it and stores nothing. Version history in the desktop app is on the
[roadmap](https://github.com/attestory-hq/attestory/blob/main/docs/ROADMAP.md).

**Is there a paid version?** No. Everything is free and open source under
Apache-2.0.

**Do I need to code?** No. The command line needs one typed command, and the
browser checker is drag and drop.

## Get involved

- **Try it** on a workbook you know well, and tell us what it got wrong or
  missed: [false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml),
  [missed problem](https://github.com/attestory-hq/attestory/issues/new?template=missed_problem.yml) or
  [rule idea](https://github.com/attestory-hq/attestory/issues/new?template=rule_idea.yml). The formula is usually
  enough; a small anonymised workbook helps. The edits it's tested on
  are in the [labelled corpus](https://github.com/attestory-hq/attestory/blob/main/tests/fixtures/corpus/cases.yaml).
- **Contribute**: see [CONTRIBUTING](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md) and the
  [code of conduct](https://github.com/attestory-hq/attestory/blob/main/CODE_OF_CONDUCT.md).
  Security issues: [SECURITY](https://github.com/attestory-hq/attestory/blob/main/SECURITY.md).
- **Changes** between releases: [changelog](https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md).

Apache-2.0. See [LICENSE](https://github.com/attestory-hq/attestory/blob/main/LICENSE).
