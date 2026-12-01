![Attestory banner with a tilted red-orange spreadsheet cell on a citron background](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

# Attestory

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**Know exactly what the AI changed in your spreadsheet.**

You asked an AI assistant to tidy up your forecast. It replaced the revenue
total's formula with the number it showed: 412,000. The total still looks
right. It just won't change when the inputs do. Attestory compares the
workbook with the version before the edit, names the cell, and fails the
check.

## See exactly what changed

| | `Revenue!B4` |
|---|---|
| Before the edit | `=SUM(B2:B3)` |
| What the edit left | `412000`, a typed number |
| Attestory | **FAIL**: formula replaced by a typed value |

This is the output of `attestory demo`, unedited:

```text
HARDCODE OVERRIDE at Revenue!B4: =SUM(B2:B3) -> 412000
RULE VIOLATION Revenue!B4 must remain a formula.: expected Excel formula, actual 412000
RULE VIOLATION Slide 2 ARR must match the forecast total.: expected 412000.0, actual 428000.0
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
after the edit, and read the result in plain words. It runs the same checks
as the default audit inside the page, so the files never leave your
computer. Its public address isn't live yet. Until it is, build the page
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
| Rows inserted by a script, formulas left behind | the total still reads the row that moved | FAIL |
| Name pointed elsewhere, or deleted while in use | `TaxRate` moved from B1 to B2 | FAIL |
| Inputs changed without recalculating | the saved total no longer matches its inputs | FAIL |
| New Excel error | `#DIV/0!`, `#REF!` | FAIL |
| Your own rule broken | "B4 must stay a formula", "between 0 and 1,000,000", "slide 2 matches the forecast" | FAIL |

What doesn't fail: rows inserted or deleted in Excel and a renamed sheet are
recognised, and each cell is compared with where it moved. Other formula
changes, such as extending a range or wrapping a total in `ROUND`, are
listed for a look without failing. The full list is in
[Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md).

## Why you can trust the result

- **Your workbook stays on your machine.** The command line, the Python
  library, the Claude plugin and the browser checker all work on local
  files. The one exception is the optional ChatGPT Action, which sends both
  workbooks to the server you set up for it.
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

**Does my file get uploaded?** No, except through the optional ChatGPT
Action, which sends both workbooks to the server you configure. An audit
never modifies your workbook either; `--recalculate` works on a temporary
copy.

**Do I need to code?** No. The command line needs a few typed commands, all
shown above, and the browser checker is drag and drop once its page is
built. In Claude Cowork, ask
Claude to edit and audit the workbook, and the plugin does the rest.

**Does it work with Copilot, Claude or ChatGPT edits?** Yes: Attestory
compares files, so it doesn't matter which tool saved the workbook. Claude
Code can run it automatically after each edit. The Claude Cowork plugin
edits a copy and audits it when you ask it to edit and audit. A ChatGPT
Action prototype exists. There is no Copilot integration; check the file
before and after.

**What if the change was intended?** Read the finding, then accept it:
`attestory approve Model.xlsx` makes that version the new reference
(`--force` is required for a FAIL). Until then, later edits are still
compared with the last version that passed.

**Does a PASS mean the numbers are right?** No. It means the checks listed on
the receipt ran and found nothing. Whether the model is financially correct
is still your call.

## Limits

- Excel checks cover `.xlsx` files. Macros aren't run. PowerPoint, HTML and
  CSV files get snapshots and change lists with fewer checks.
- Checks that use calculated values need results saved in the file. If a
  script saved the workbook, run `attestory commit --recalculate` (needs
  LibreOffice) or open and save the file in Excel; otherwise the result is
  INCOMPLETE rather than PASS.
- Values from other workbooks are listed, not checked.
- A name used in a rule must refer to a single cell.
- Sorting rows can be reported as a deleted row and an inserted one, and a
  sheet of plain values deleted by a script isn't flagged yet.
- The browser checker doesn't apply your rules, and its receipt isn't signed.
- The signing key lives in the workspace's `.attestory/signing/` folder. A
  valid signature shows the record hasn't changed since something with access
  to that folder signed it; it isn't independent proof of who signed it.

## Use it where you already work

- **Claude Code**: `attestory install-skill --target claude-code --hook`
  snapshots files before each edit and audits them after.
- **Claude Cowork**: a [plugin](https://github.com/attestory-hq/attestory/blob/main/docs/COWORK_PLUGIN.md)
  that edits a copy of the workbook and audits it, leaving the original untouched.
- **ChatGPT**: an [Action prototype](https://github.com/attestory-hq/attestory/blob/main/docs/CHATGPT_ACTION.md)
  that audits an edited workbook against the original.
- **Your own tools**: a Python API, a local HTTP bridge (`attestory serve`),
  and `attestory watch` to audit files as they're saved. See
  [integrations](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md)
  and the [rules example](https://github.com/attestory-hq/attestory/blob/main/examples/rules.yaml).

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
