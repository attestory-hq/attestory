![Attestory wordmark on the citron banner](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

# Find the formulas that are quietly wrong.

**Catch Excel mistakes before they become expensive.**

Attestory is an open-source Excel linter. Check a workbook for formula mistakes
or compare two versions to see what an edit broke.

[**Open Attestory in your browser**](https://attestory-hq.github.io/attestory/)

Try the built-in `Sales.xlsx` sample or drop in your own workbook.
No account. No upload.

## What Attestory catches

**One row off, 3,200 short.** Excel accepts `=SUMIFS(B3:B10,A2:A9,"North")`.
North in A2 counts South’s sale in B3. Aligning the ranges changes the total from **2,400** to **5,600**.

[![Sales.xlsx browser example showing B3:B10 starting one row below A2:A9 and ending at empty B10](https://github.com/attestory-hq/attestory/raw/main/docs/assets/sales-checker.png)](https://attestory-hq.github.io/attestory/?challenge=sumifs-misaligned)

| Mistake | What to look for |
| --- | --- |
| Shifted ranges | `B3:B10` starts one row below `A2:A9`. Use `B2:B9` in the example above. |
| Double-counted subtotal | `SUM(B2:B6)` includes both the sales in B2:B5 and their subtotal in B6. |
| Formula replaced by a displayed value | An edit replaces `=SUM(B2:B3)` with `412000`. The total stops updating. |

## Benchmark

[![Current lint benchmark score](https://getattestory.com/challenges/score.svg)](https://github.com/attestory-hq/attestory/blob/main/docs/BENCHMARK.md#standalone-lint-benchmark)

Every build runs the [labelled formulas](https://github.com/attestory-hq/attestory/blob/main/benchmarks/lint_cases.json) through
both engines; a case counts only when both get it right. See
[how it is scored](https://github.com/attestory-hq/attestory/blob/main/docs/BENCHMARK.md). Found a mistake we missed or a correct
formula we flagged? Report a [missed mistake](https://github.com/attestory-hq/attestory/issues/new?template=missed_problem.yml)
or a [false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml)
with made-up data. No code required.

## Quick start

### Command line and Python

Generate sample workbooks and HTML reports with Python 3.11 or newer.

```sh
python -m pip install attestory
attestory --version
attestory demo
```

The shifted range triggers **FAIL** in Python.

```python
import attestory

report = attestory.lint_workbook("attestory-demo/Sales.xlsx")
print(report["outcome"], report["headline"])
```

Save a report or compare versions in CI.

```sh
attestory lint Model.xlsx --html-report report.html
attestory compare Model-before.xlsx Model.xlsx --json
```

#### Optional recalculation for automation (unreleased)

If a script changes a formula’s inputs, its saved result can be missing or
stale. For trusted workbooks, install LibreOffice Calc separately. From a checkout of this branch, run the following commands.

```sh
python -m pip install -e .
attestory compare Model-before.xlsx Model.xlsx --recalculate --json
```

Attestory checks the original files, then uses Calc to recalculate temporary
copies. Both inputs stay untouched. If Calc cannot complete the request,
the command returns `INCOMPLETE` (exit 3). Only exit 0 means the comparison
passed. Calc can differ from Excel.
[Setup, Python example and limitations](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md#unattended-recalculation)

### Desktop

The desktop app is in **preview**. It checks open Excel workbooks on opening and after saves.
**Desktop preview** builds are unsigned. [Installation guide](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md#install-the-preview)

[**Download for Windows**](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.2.0/attestory-windows-x64.exe) ·
[**Download for Mac**](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.2.0/Attestory-macos-universal.dmg) ·
[**All downloads**](https://github.com/attestory-hq/attestory/releases/tag/desktop-v0.2.0)

Linux users can use the browser or CLI. Linux folder watching is not offered in this preview.

## How checks work

Attestory runs [inspectable rules](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md) locally without AI.
Reports identify the cells to review.

| Result | Meaning |
| --- | --- |
| **PASS** | No finding reached the configured failure threshold. Warnings may remain. |
| **FAIL** | A finding reached the threshold. Review the flagged cells. |
| **INCOMPLETE** | A required check could not finish. |

Attestory reads `.xlsx` and `.xlsm` files without running macros. **PASS covers
the listed checks. It does not certify every formula result.** The CLI runs
without Excel or LibreOffice. Lint reads saved results. Compare can also
recompute some simple formulas.

## Help us catch the next mistake

One formula is enough. Use invented names and numbers in public reports.

- **Use Excel?** [Share a missed mistake](https://github.com/attestory-hq/attestory/issues/new?template=missed_problem.yml) or [report a false alarm](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml). Include the cell and expected result.
- **Test spreadsheets?** [Suggest a check](https://github.com/attestory-hq/attestory/issues/new?template=rule_idea.yml) with two examples, one that should trigger it and one that should pass.
- **Prefer email?** Write to [hello@getattestory.com](mailto:hello@getattestory.com), no GitHub account needed. Use invented examples, not client workbooks.
- **Write Python?** Pick a [starter rule](https://github.com/attestory-hq/attestory/blob/main/docs/RULE_IDEAS.md) and [build it step by step](https://github.com/attestory-hq/attestory/blob/main/docs/WRITING_A_RULE.md).

## Documentation

- **Workbook reviewers** · [Excel coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md) · [Change lists](https://github.com/attestory-hq/attestory/blob/main/docs/CHANGE_LIST.md)
- **Automation** · [LibreOffice recalculation](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md#unattended-recalculation) · [Python and CI](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md) · [JSON output](https://github.com/attestory-hq/attestory/blob/main/docs/JSON.md) · [AI tools](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md) · [Claude for Excel](https://github.com/attestory-hq/attestory/blob/main/skills/claude-excel/README.md)
- **Project** · [Contributing](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md) · [Roadmap](https://github.com/attestory-hq/attestory/blob/main/docs/ROADMAP.md) · [Changelog](https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md) · [Apache-2.0](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
