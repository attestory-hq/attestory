![Attestory wordmark on the citron banner](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)

# Find the formulas that are quietly wrong.

**Catch Excel mistakes before they become expensive.** Attestory is an
open-source linter and regression checker for Excel workbooks. It finds misaligned ranges,
double-counted subtotals, formulas overwritten by numbers and other mistakes
Excel accepts without complaint. Check one workbook, or compare two versions
to see what an edit broke.

Runs locally. No AI. No workbook uploads.

[Website](https://getattestory.com/) ·
[Desktop app](#desktop) ·
[Rules](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md) ·
[Contributing](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md)

```sh
python -m pip install attestory
attestory demo
```

Needs Python 3.11 or newer. With [uv](https://docs.astral.sh/uv/), `uv tool install attestory`
sets up a Python for it.

## One row off, 3,200 short

Excel accepts `=SUMIFS(B3:B10,A2:A9,"North")`. The two ranges are the same
size but start one row apart, so North in A2 counts South’s sale in B3.
Aligning them changes the total from **2,400** to **5,600**.

<a href="https://getattestory.com/?challenge=sumifs-misaligned"><img src="https://github.com/attestory-hq/attestory/raw/main/docs/assets/sales-checker.png" width="600" alt="Sales.xlsx example showing B3:B10 starting one row below A2:A9 and ending at empty B10"></a>

```text
$ attestory lint Sales.xlsx
FAIL Sales.xlsx: 1 problem found. Review it before sharing this workbook.
  1 error
  ERROR    ERR001 Sales!E2  SUMIFS ranges don't line up
      Cell E2 on the Sales sheet has the formula =SUMIFS(B3:B10,A2:A9,"North"). SUMIFS
      pairs B3:B10 with A2:A9 cell by cell, but the two start 1 row apart. Each value is
      matched with the Region one row above it. Check whether that offset is
      intentional.
      What to do: If it isn't intentional, make the ranges start and end on the same
      rows (or columns).
  Checked: 1 sheet, 1 formula, 10 rules. Lint reads saved results without recalculating.
```

## Choose how to use it

| Interface | Use it to |
| --- | --- |
| [CLI](#quick-start) | Lint workbooks and compare versions from the terminal. |
| [Python](#python) | Add workbook checks to your own application. |
| [CI and AI agents](#automation-and-ai-agents) | Check workbooks that scripts, pipelines or agents generate or edit. |
| [Desktop](#desktop) | Check the workbooks open in Excel each time they are saved. |
| [Browser](https://getattestory.com/) | Check a workbook without installing anything. It runs on your device. |

All of them run the same rules.

## Quick start

```sh
attestory lint Model.xlsx                                # check one workbook
attestory compare Model-before.xlsx Model.xlsx           # what did an edit break?
attestory lint Model.xlsx --html-report report.html      # a report to keep or share
attestory compare Model-before.xlsx Model.xlsx --json    # for scripts and CI
```

`compare` lists the cells edited directly, kept apart from the values that
changed as a result, and fails edits that break the workbook:

```text
$ attestory compare Q4_Forecast_before.xlsx Q4_Forecast_after.xlsx
FAIL Q4_Forecast_after.xlsx (compared with Q4_Forecast_before.xlsx): 1 problem found.
Review it before sharing this workbook.
  1 cell edited directly.
  ERROR    Revenue!B4  Formula replaced by a typed value
      Cell B4 on the Revenue sheet used to calculate its value with =SUM(B2:B3). It now
      holds the fixed value 412,000, so it won't update when its inputs change, even if
      the number looks right today.
      What to do: Put the formula back, or confirm with the workbook's owner that a
      fixed value is intended.
```

### Python

```python
import attestory

report = attestory.lint_workbook("Model.xlsx")
print(report["outcome"])                      # PASS, FAIL or INCOMPLETE

for finding in report["findings"]:
    print(finding["code"], finding["location"], finding["severity"])
```

`attestory.compare_workbooks("Model-before.xlsx", "Model.xlsx")` returns the
same structure for an edit. Both also take the workbook's bytes.
[Python and CI guide](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md) ·
[JSON reference](https://github.com/attestory-hq/attestory/blob/main/docs/JSON.md)

## What it detects

| Mistake | Example |
| --- | --- |
| Misaligned ranges | A `SUMIFS` matches amounts against the wrong rows. |
| Double-counted subtotal | `SUM(B2:B6)` includes both the sales in B2:B5 and their subtotal in B6. |
| Formula replaced by a typed value | An edit replaces `=SUM(B2:B3)` with `412000`. The total stops updating. |
| A formula that breaks its pattern | One row of a column calculates differently from the rows around it. |
| Broken references and Excel errors | `#REF!` from deleted cells, reported where the error starts, not in every cell it reaches. |
| Lookups that can silently miss | An approximate `VLOOKUP` or `MATCH` on unsorted data. |
| Edits that broke a working workbook | A narrowed range, a reference swapped for a number, a lookup reading moved columns. |

The last row needs the previous version of the workbook.
[Every rule, with examples](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md) ·
[What `compare` checks](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md)

## Automation and AI agents

Attestory checks the saved file with fixed rules, so it checks edits made by
scripts, pipelines and AI agents independently of the tool that made them.
The CLI runs without Excel. Read the exit code or the JSON `outcome`:

| Exit code | Meaning |
| --- | --- |
| 0 | **PASS**: no finding reached the configured failure threshold. Warnings may remain. |
| 1 | **FAIL**: at least one finding reached it. Review the flagged cells. |
| 2 | The check couldn't run: a missing or unreadable file, or a wrong option. |
| 3 | **INCOMPLETE**: a required check or requested recalculation couldn't finish. |

When a script writes formulas without saving their results,
`attestory compare before.xlsx after.xlsx --recalculate --json` first
recalculates copies of trusted workbooks with LibreOffice Calc.
[AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md) ·
[Claude for Excel](https://github.com/attestory-hq/attestory/blob/main/skills/claude-excel/README.md) ·
[Change lists](https://github.com/attestory-hq/attestory/blob/main/docs/CHANGE_LIST.md) ·
[Recalculation](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md#unattended-recalculation)

## Desktop

The desktop app is in **preview**. It checks the workbooks open in Excel when
you open them and each time you save, and tells you when a save adds a
problem. Everything stays on your computer. No account.
**Desktop preview** builds are unsigned, so your system may warn about the
publisher. [Installation guide](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md#install-the-preview)

[![40-second demo: the desktop app flags a narrowed range in a board forecast as soon as the workbook is saved](https://github.com/attestory-hq/attestory/raw/main/docs/assets/board-forecast-play.jpg)](https://getattestory.com/board-forecast.mp4)

[**Download for Windows**](https://github.com/attestory-hq/attestory/releases/download/desktop-windows-v0.3.0/attestory-windows-x64.exe) ·
[**Download for Mac**](https://github.com/attestory-hq/attestory/releases/download/desktop-macos-v0.3.0/Attestory-macos-universal.dmg) ·
[**All downloads**](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md#install-the-preview)

Linux users can use the CLI or the browser. A Linux desktop app is not offered in this preview.

## How it is tested

Attestory runs [inspectable rules](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md),
not a model. The CLI and Python API are written in Python. The browser
checker and the desktop app share a JavaScript engine, and every build checks
that both engines give the same answers.

[![Current lint benchmark score](https://getattestory.com/challenges/score.svg)](https://github.com/attestory-hq/attestory/blob/main/docs/BENCHMARK.md#standalone-lint-benchmark)

- [Labelled formulas](https://github.com/attestory-hq/attestory/blob/main/benchmarks/lint_cases.json): a case counts only when both engines get it right.
- A [version benchmark](https://github.com/attestory-hq/attestory/blob/main/docs/BENCHMARK.md) of realistic edits, regressions and legitimate controls, run on every pull request.
- [Metamorphic tests](https://github.com/attestory-hq/attestory/blob/main/docs/METAMORPHIC.md) that generate workbooks and edits and check the findings follow.

## Limitations

- Reads `.xlsx` and `.xlsm` files. Macros are never run.
- `lint` reads the results Excel saved; it doesn't recalculate them.
- **PASS covers the listed checks. It does not certify every formula result.**
- Rules can raise false alarms and miss mistakes. Please tell us when they do.

## Help us catch the next mistake

One formula is enough. Use invented names and numbers, never client workbooks.

- [Report a false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml) or [a missed mistake](https://github.com/attestory-hq/attestory/issues/new?template=missed_problem.yml). Include the cell and the result you expected.
- [Suggest a check](https://github.com/attestory-hq/attestory/issues/new?template=rule_idea.yml) with two examples: one that should trigger it and one that should pass.
- Write Python? Pick a [starter rule](https://github.com/attestory-hq/attestory/blob/main/docs/RULE_IDEAS.md) and [build it step by step](https://github.com/attestory-hq/attestory/blob/main/docs/WRITING_A_RULE.md).
- **Prefer email?** Write to [hello@getattestory.com](mailto:hello@getattestory.com), no GitHub account needed.

[Contributing guide](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md) ·
[Roadmap](https://github.com/attestory-hq/attestory/blob/main/docs/ROADMAP.md) ·
[Changelog](https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md)

## License

[Apache License 2.0](https://github.com/attestory-hq/attestory/blob/main/LICENSE).
