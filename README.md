![Attestory banner with a tilted red-orange spreadsheet cell on a citron background](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

# Attestory

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**Know exactly what the AI changed in your Excel workbook.**

You asked an AI assistant to tidy up your forecast. It replaced the revenue
total's formula with the number it showed: 412,000. The total still looks
right. It just won't change when the inputs do. Attestory compares the
workbook with the version before the edit, names the cell, and fails the
check.

**Use any AI in Excel. Save as usual. Attestory checks the saved file**: what
changed, what broke, and whether the AI did what you asked. The check runs on
your computer, with fixed rules and no AI. See
[how it fits with Copilot, Claude for Excel and other tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md).

## See exactly what changed

| | `Revenue!B4` |
|---|---|
| Before the edit | `=SUM(B2:B3)` |
| What the edit left | `412000`, a typed number |
| Attestory | **FAIL**: formula replaced by a typed value |

For `Revenue!B4`, `attestory demo` reports:

```text
HARDCODE OVERRIDE at Revenue!B4: =SUM(B2:B3) -> 412000
RULE VIOLATION Revenue!B4 must remain a formula.: expected Excel formula, actual 412000
```

And the finding in plain words, as the report states it:

> **Formula replaced by a typed value.** Cell B4 on the Revenue sheet used to
> calculate its value with =SUM(B2:B3). It now holds the fixed value 412,000,
> so it won't update when its inputs change, even if the number looks right
> today. *Put the formula back, or confirm with the workbook's owner that a
> fixed value is intended.*

## Try it in a minute

You need Python 3.11 or newer. Two commands set up a sample forecast,
simulate an AI edit and audit it:

```sh
python -m pip install "git+https://github.com/attestory-hq/attestory.git"
attestory demo --dir ./attestory-demo
```

**FAIL is the expected result.** Open the receipt it names,
`attestory-demo/.attestory/reports/Q4_Forecast_v2_receipt.html`, in your
browser. Then audit your own workbook: `attestory commit
Model.xlsx` once to record the original, again after each edit.

> **Which version to install.** 0.4.0 was published without
> Trusted Publishing; install `attestory==0.3.2` or from GitHub until the
> next release. 0.3.2 (`python -m pip install "attestory==0.3.2"`) catches
> typed values replacing formulas, deleted formulas, new Excel errors and
> your own rules. Every other check in the table below needs the GitHub
> install.

### No install: check two files in your browser

The repository includes a one-page checker: drop in the workbook before and
after the edit, and read the result in plain words. Drop just one workbook
to run the [lint rules](#check-one-workbook-on-its-own) on it instead. It
runs the same checks as the default audit inside the page, so the files never
leave your computer. Its public address isn't live yet. Until it is, build the page
once from a copy of the repository, then open it from your disk:

```sh
python -m pip install openpyxl
python scripts/build_web.py --out checker.html
```

## Catch the edits that break your model

Each of these passes a glance at the numbers. Each fails the audit.

| What happened | Example | Result |
|---|---|---|
| Formula replaced by a typed value | `=SUM(B2:B3)` became `412000` | FAIL |
| Formula deleted | the total cell is now empty | FAIL |
| Formula saved as text | `=D13/D2-1` stored as text that only looks like a formula | FAIL |
| Number saved as text | `200000` became the text `"200000"`, which SUM skips | FAIL |
| Typed number added | `=SUM(B2:B13)` became `=SUM(B2:B13)+5000` | FAIL |
| Input swapped for its value | `=D3*(1+Inputs!$B$3)` became `=D3*(1+0.15)` | FAIL |
| Floor or cap added | `=SUM(D2:D13)` became `=MAX(SUM(D2:D13),20000)` | FAIL |
| Range narrowed | `=SUM(GL!C:C)` became `=SUM(GL!C2:C50)` | FAIL |
| Error hidden | `=C2/B2-1` became `=IFERROR(C2/B2-1,0)`, or an `XLOOKUP` gained a not-found value | FAIL |
| Lookup made approximate | `MATCH(key,A2:A9,0)` became `MATCH(key,A2:A9,1)`, or `VLOOKUP`'s `FALSE` was dropped | FAIL |
| Subtotal counted twice | `=B2+B6` became `=B2+SUM(B3:B6)`, where B6 already adds up B3:B5 | FAIL |
| Ranges that no longer line up | `=SUMIFS(C2:C99,A2:A99,"North")` became `=SUMIFS(C3:C100,A2:A99,"North")` | FAIL |
| Approximate lookup on data that isn't sorted | rows reordered under `=VLOOKUP(key,A2:C40,3)` | FAIL |
| Line inserted above a total that wasn't extended | Software added at row 9, the total still `=SUM(B6:B8)` | FAIL |
| Rows inserted by a script, formulas left behind | the total still reads the row that moved | FAIL |
| Name pointed elsewhere, or deleted while in use | `TaxRate` moved from B1 to B2 | FAIL |
| Inputs changed without recalculating | the saved total no longer matches its inputs | FAIL |
| New Excel error | `#DIV/0!`, `#REF!` | FAIL |
| Sheet deleted by a script while formulas use it | `=Inputs!B1*2` keeps its old result until Excel recalculates it to `#REF!` | FAIL |
| Your own rule broken | "B4 must stay a formula", "between 0 and 1,000,000" | FAIL |

Every receipt also separates what was edited from what changed as a
result, for example *7 cells edited directly; 13 values changed as a
result*, so one changed input doesn't bury the edits that matter.

What doesn't fail: rows inserted or deleted in Excel and a renamed sheet are
recognised, and each cell is compared with where it moved. Other formula
changes, such as extending a range or wrapping a total in `ROUND`, are
listed for a look without failing. The full list is in
[Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md).

## Check the edit against what you asked for

AI tools can record what they were asked in a **change list**: a visible
sheet in the workbook, in an [open format](https://github.com/attestory-hq/attestory/blob/main/docs/CHANGE_LIST.md),
listing each request, the cells it may change and how to tell it was done.
Attestory checks the saved file against it. For the
[example forecast](https://github.com/attestory-hq/attestory/blob/main/docs/examples/change-list/), where an AI was
asked for three changes:

> **1 of 3 requests done, 1 done wrong, 1 not done; 1 edit nobody asked for.**
>
> - **Done:** Raise 2027 growth to 6%
> - **Done wrong:** Make EBITDA a formula for 2026-2030 (F8 holds 250,000, not a formula)
> - **Not done:** Include Other income in the total (C12 is =C8, without C11)
> - **Edited without a request:** Inputs!B5, the tax rate

The AI's own claim ("done") is shown but never trusted; a request done wrong
fails the check. A [skill for Claude for Excel](https://github.com/attestory-hq/attestory/blob/main/skills/claude-excel/)
makes the AI write the list before editing and stay within it (being
tested). Scripts and agents can pass the same list as YAML:
`attestory commit Model.xlsx --requests requests.yaml`.

## Check one workbook on its own

`attestory lint` needs no original: it reads a single workbook and finds
formulas that are wrong however they got there. The browser checker does the
same when you drop just one file.

```sh
attestory lint Model.xlsx
```

```text
FAIL Model.xlsx: 2 problems found. Review them before sharing this workbook.
  ERR001 Summary!D4  SUMIFS ranges don't line up
      Cell D4 on the Summary sheet has the formula =SUMIFS(Data!C3:C500,Data!A2:A499,B4).
      SUMIFS pairs Data!C3:C500 with Data!A2:A499 cell by cell, but the two start 1 row
      apart, so each value is matched with the wrong row. Excel shows no error; the
      result is just wrong.
      What to do: Make the ranges start and end on the same rows (or columns).
  ERR005 Pricing!F9  Approximate lookup on unsorted data
      ...
```

| Code | Finds | By default |
|---|---|---|
| ERR001 | Conditional sums and INDEX/MATCH whose ranges start on different rows | on |
| ERR002 | A total that adds up a subtotal and the cells it already adds up | on |
| ERR003 | A typed number next to cell references, such as `=B4*1.05` | off |
| ERR004 | A dynamic array blocked by other cells (`#SPILL!`) | on |
| ERR005 | An approximate lookup on data that isn't sorted | on |
| ERR006 | Cells showing Excel errors (`#REF!`, `#DIV/0!`, ...) | on |
| ERR007 | Circular references: formulas whose result depends on itself | on |
| STR001 | A formula that breaks the pattern of its row or column | on |
| STR002 | Numbers stored as text in a column of numbers | on |
| PERF001 | Volatile functions (`INDIRECT`, `OFFSET`, `NOW`, ...) | off |
| PERF002 | Whole columns in `SUMPRODUCT` and array formulas, which slow recalculation | off |
| REF001 | A sheet name typed as text in `INDIRECT`, which breaks on rename | on |
| CALC001 | Formulas saved without a result (files written by scripts) | on |
| COMP001 | Functions Excel 2019 and earlier don't have (`XLOOKUP`, `FILTER`, ...) | off |

Choose rules with `--select ERR,STR001` or `--ignore STR002`, or in
`.attestory.toml` (`[lint]`) or `pyproject.toml` (`[tool.attestory.lint]`).
`--json` prints the reports for agents and scripts, and `--html-report`
writes a receipt. It exits 1 when a workbook fails. Each rule, what it
leaves alone and why, is in [Lint rules](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md).

## Why you can trust the result

- **Your workbook stays on your machine.** The command line, the Python
  library and the browser checker all work on local files; nothing is sent
  anywhere.
- **Rules, not AI guesses.** Every check compares cells, formulas and saved
  results. No AI model is involved, so the same two files always give the
  same answer, and the report lists what wasn't checked.
- **Open-source checks you can read.** The checks are in
  [`src/attestory/core`](https://github.com/attestory-hq/attestory/blob/main/src/attestory/core/audit.py),
  under the Apache-2.0 licence. The browser checker runs a copy that the
  tests keep identical to it, case by case.
- **A receipt you can hand to your reviewer.** Each audit writes an HTML
  receipt naming the file (by its SHA-256 fingerprint), the version it was
  compared with, every finding and every check. The record is signed, and
  `attestory verify-manifest` checks the signature and the file offline.

## Questions

**Does my file get uploaded?** No. Every check runs on your computer. An
audit never modifies your workbook either; `--recalculate` works on a
temporary copy.

**Do I need to code?** No. The command line needs a few typed commands, all
shown above, and the browser checker is drag and drop once its page is
built.

**Does it work with Copilot, Claude or ChatGPT edits?** Yes: Attestory
compares files, so it doesn't matter which tool saved the workbook. For AI
tools inside Excel (Claude for Excel, Copilot, ChatGPT for Excel), save the
workbook and check it against the original. A change list skill for Claude
for Excel is being tested; whether Copilot accepts it too is still open.
Agents that edit files on disk, such as Claude Code, can run `attestory
commit` after each edit. See
[Using Attestory with AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md).

**Will it check every save automatically?** Yes, with the desktop app in
[`desktop/`](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md): it checks every save in the folders you
choose, with no Python and nothing to install, and shows the result in the
menu bar or system tray. Downloads come with its first release; until then
it builds from source. `attestory watch` does the same from the command line.

**What if the change was intended?** Read the finding, then accept it:
`attestory approve Model.xlsx` makes that version the new reference
(`--force` is required for a FAIL). Until then, later edits are still
compared with the last version that passed.

**Does a PASS mean the numbers are right?** No. It means the checks listed on
the receipt ran and found nothing. Whether the model is financially correct
is still your call.

## Limits

- Excel checks cover `.xlsx` files. Macros aren't run.
- Files saved by scripts (openpyxl, most AI agents) store formulas without
  their results. Attestory calculates simple ones itself: numbers, cell
  references, `+ - * / ^ %`, `SUM`, `MIN`, `MAX` and `AVERAGE`, including
  formulas built on other such formulas; the receipt lists which. For other
  formulas, run `attestory commit --recalculate` (needs LibreOffice) or open
  and save the file in Excel; otherwise the result is INCOMPLETE rather than
  PASS when the edit changed one of those formulas or a cell it uses. Formulas
  the edit didn't reach can't hold a new error, so they don't stop a PASS.
- Values from other workbooks are listed, not checked.
- A name used in a rule must refer to a single cell.
- Sorting rows can be reported as a deleted row and an inserted one, and a
  sheet of plain values deleted by a script isn't flagged yet.
- The browser checker doesn't apply your rules, and its receipt isn't signed.
- The signing key lives in the workspace's `.attestory/signing/` folder. A
  valid signature shows the record hasn't changed since something with access
  to that folder signed it; it isn't independent proof of who signed it.

## Use it where you already work

- **AI tools inside Excel**: save, then check the file. The
  [change list skill](https://github.com/attestory-hq/attestory/blob/main/skills/claude-excel/) for Claude for Excel
  records what was asked so the check can compare (being tested).
- **Agents and scripts** (Claude Code and others): run `attestory commit`
  after each edit; `--requests requests.yaml` checks the edit against a
  change list given as YAML.
- **Your own tools**: a Python API, and `attestory watch` to audit files as
  they're saved. See
  [integrations](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md)
  and [Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md).

The Claude Cowork plugin, the ChatGPT Action and the Claude Code hooks were
removed ([#134](https://github.com/attestory-hq/attestory/issues/134)); earlier
releases still include them.

## Get involved

- **Try it**: run `attestory demo`, then audit a workbook you know well.
- **Star the repository** if it saved you a bad send.
- **Found a mistake it missed?** [Open an issue](https://github.com/attestory-hq/attestory/issues/new)
  with the formula before and after the edit (a small sample workbook helps).
  The edits it's tested on are in the
  [labelled corpus](https://github.com/attestory-hq/attestory/blob/main/tests/fixtures/corpus/cases.yaml).
- **Contribute**: see [CONTRIBUTING](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md).
  Security issues: [SECURITY](https://github.com/attestory-hq/attestory/blob/main/SECURITY.md).

Apache-2.0. See [LICENSE](https://github.com/attestory-hq/attestory/blob/main/LICENSE).
