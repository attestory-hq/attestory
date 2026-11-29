---
name: Bug report
about: A wrong audit result (false PASS or FAIL), a missing finding, or a crash
labels: bug
---

<!--
Please don't attach real or confidential workbooks. A small synthetic workbook,
or the openpyxl code that builds one, is the most useful reproduction.
-->

### Summary
<!-- One or two sentences: what happened, and why it's wrong. -->

### Environment
- Attestory version: <!-- `pip show attestory`, or the commit if installed from a checkout -->
- Interface: <!-- CLI / Claude Code hooks / Cowork plugin / ChatGPT Action / HTTP server -->
- OS and Python version:
- LibreOffice version, if you used `--recalculate`:
- Last saved by: <!-- Excel, LibreOffice, openpyxl or another script, Google Sheets... -->

### Steps to reproduce
1. Baseline workbook: <!-- cells and formulas, e.g. Revenue!B4 = SUM(B2:B3) -->
2. `attestory commit Model.xlsx -m "baseline"`
3. Edit: <!-- what changed, and how (Excel, a script, an assistant) -->
4. `attestory commit Model.xlsx --json`

### Expected result
<!-- PASS / FAIL / INCOMPLETE, and the finding you expected, e.g. a hardcode override at Revenue!B4. -->

### Actual result
<!-- The `--json` output, or the traceback. Trim unrelated findings. -->

```json

```
