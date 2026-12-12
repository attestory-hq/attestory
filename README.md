![Attestory wordmark on the citron banner](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

# Find the formulas that are quietly wrong.

[**Try it on a sample workbook**](https://attestory-hq.github.io/attestory/)

No account. No upload. The Excel workbook stays on your device and the check
runs in your browser.

## Start with your task

### Check one workbook in the browser

Open the [Attestory browser checker](https://attestory-hq.github.io/attestory/)
on desktop or iPad. Select or drop an `.xlsx` workbook to check it immediately,
or reveal the earlier-file picker to [compare two versions](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md).
The public `Sales.xlsx` sample is ready to explore on the first screen.

[![Sales.xlsx browser example with A2:A9 in a blue region outline and B3:B10 in a dashed orange amount outline, starting one row apart; B10 is empty and each North sale is matched one row above](https://github.com/attestory-hq/attestory/raw/main/docs/assets/sales-checker.png)](https://attestory-hq.github.io/attestory/?challenge=sumifs-misaligned)

**Misaligned sales total.** `=SUMIFS(B3:B10,A2:A9,"North")` starts the
amount range in row 3 and the region range in row 2. Each sale is matched
with the region one row above it.

**Double-counted subtotal.** A grand total can add a subtotal and also add
the cells that make up that subtotal. ERR002 identifies it instead of letting
the double count pass unnoticed.

**Formula replaced by a displayed value.** This example needs two workbook
versions. A forecast is `=SUM(B2:B3)` before an edit, then `412000` after:
the number is still visible, but it no longer responds to the inputs.

### Check workbooks as you save them on desktop

Attestory's desktop app is in **preview**. It is designed to check workbooks
while you save them. **Desktop preview** builds are unsigned.

- [**Download for Windows**](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/attestory-windows-x64.exe)
- [**Download for Mac**](https://github.com/attestory-hq/attestory/releases/download/desktop-v0.1.0/Attestory-macos-universal.dmg)
- [**All downloads**](https://github.com/attestory-hq/attestory/releases/tag/desktop-v0.1.0)

On first launch, Windows may warn that the publisher could not be verified;
choose **More info**, then **Run anyway**. On macOS, open the app once,
close the warning, then allow it under **System Settings → Privacy & Security**
with **Open Anyway**. Select a folder in the first-run window, then save a
workbook in an Excel location to see its result.

The browser checker remains available for managed devices and anyone who
cannot run an unsigned desktop build. Linux users can use the
[browser checker](https://attestory-hq.github.io/attestory/) or CLI. Desktop
folder watching on Linux is not offered in this preview;
[request folder watching](https://github.com/attestory-hq/attestory/issues/new?title=Desktop+folder+watching).

### Automate checks with the CLI or Python

Python 3.11 or newer is required:

```sh
python -m pip install attestory
attestory demo
attestory lint Model.xlsx --html-report report.html
```

`attestory demo` writes a local example directory with the misaligned sales
sample, the fixed workbook and a two-version forecast edit. Then use
`attestory lint Model.xlsx` or `attestory compare Model-before.xlsx Model.xlsx`
in a script or CI job.

## What a result means

Attestory uses fixed, local rules with no AI. The same file gives the same
answer, it does not upload the workbook, and the rules are inspectable in
[`src/attestory/core`](https://github.com/attestory-hq/attestory/blob/main/src/attestory/core/audit.py).
The report separates blocking findings, review items and the checks that ran.

**PASS** means no finding reached the configured failure threshold. Warnings
and advisories may still appear. PASS does not mean the model is financially
correct, every possible Excel mistake was covered,
or every formula value was recalculated. **FAIL** means a reported check found
a specific issue; **INCOMPLETE** means a required check could not finish.

The browser, CLI and Python library run the same Excel workbook checks, but
their scopes differ: the browser is immediate and local, the desktop preview
watches saves, and the CLI/Python support automation and saved reports.

False alarm? [Report it](https://github.com/attestory-hq/attestory/issues/new?template=false_alarm.yml)
with an anonymized formula or small anonymized workbook. Do not include
private cell values or complete confidential workbooks.

## Limits

- `.xlsx` and `.xlsm` files only. Macros are not run.
- Files saved by scripts may omit formula results. Attestory calculates simple
  arithmetic and common functions, but open and save the file in Excel when
  needed to obtain a saved result.
- A PASS is a check for the listed rules, not proof that the workbook is
  financially right.

## Reference

- [Lint rule catalog and coverage](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md)
- [Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md)
- [JSON output](https://github.com/attestory-hq/attestory/blob/main/docs/JSON.md)
- [Python and agent integrations](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md)
- [Desktop preview and build instructions](https://github.com/attestory-hq/attestory/blob/main/desktop/README.md)
- [AI tools with Attestory](https://github.com/attestory-hq/attestory/blob/main/docs/AI_TOOLS.md)
- [Change lists](https://github.com/attestory-hq/attestory/blob/main/docs/CHANGE_LIST.md)
- [Claude for Excel skill](https://github.com/attestory-hq/attestory/blob/main/skills/claude-excel/README.md)

For CI and agents:

```sh
attestory lint Model.xlsx --json
attestory compare Model-before.xlsx Model.xlsx --json
```

Both commands print JSON and use their process exit code. Exit `0` means PASS,
`1` means FAIL, `2` means the check could not run, and `3` means a required
check stopped incomplete.

```python
import attestory

report = attestory.compare_workbooks("Model-before.xlsx", "Model.xlsx")
if report["outcome"] != "PASS":
    print(report["headline"])
attestory.lint_workbook(edited_bytes, select="ERR")
```

## Project status and contributing

Attestory is free and open source under Apache-2.0.

- [Contributing](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md)
- [Writing a lint rule](https://github.com/attestory-hq/attestory/blob/main/docs/WRITING_A_RULE.md)
- [Full rule catalog](https://github.com/attestory-hq/attestory/blob/main/docs/LINT.md)
- [Roadmap](https://github.com/attestory-hq/attestory/blob/main/docs/ROADMAP.md)
- [Code of conduct](https://github.com/attestory-hq/attestory/blob/main/CODE_OF_CONDUCT.md)
- [Security policy](https://github.com/attestory-hq/attestory/blob/main/SECURITY.md)
- [Changelog](https://github.com/attestory-hq/attestory/blob/main/CHANGELOG.md)

Apache-2.0. See [LICENSE](https://github.com/attestory-hq/attestory/blob/main/LICENSE).
