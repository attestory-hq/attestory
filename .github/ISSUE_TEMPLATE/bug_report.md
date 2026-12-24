---
name: Bug report
about: A crash, a file that can't be read, or anything else broken (false alarms and missed problems have their own templates)
labels: bug
---

<!--
Please don't attach real or confidential workbooks. A small synthetic workbook,
or the openpyxl code that builds one, is the most useful reproduction.
-->

### Summary
<!-- One or two sentences: what happened, and why it's wrong. -->

### Environment
- Attestory version: <!-- `attestory --version`, the version in the desktop app's Settings or the browser checker's footer, or the commit if installed from a checkout -->
- Interface: <!-- CLI / Python API / browser checker / desktop app / Claude for Excel skill -->
- OS and Python version:
- Last saved by: <!-- Excel, LibreOffice, openpyxl or another script, Google Sheets... -->

### Steps to reproduce
1. Workbook: <!-- cells and formulas, e.g. Revenue!B4 = SUM(B2:B3) -->
2. Command: <!-- e.g. `attestory lint Model.xlsx --json`, or `attestory compare Model-before.xlsx Model.xlsx --json` -->

### Expected result
<!-- What you expected to happen. -->

### Actual result
<!-- The `--json` output, or the traceback. Trim unrelated findings. -->

```json

```
