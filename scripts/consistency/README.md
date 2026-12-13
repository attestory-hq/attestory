# Workbook consistency suite

Run from the repository root with the project installed in the active Python
environment, Node 20 or newer on PATH and a Chromium browser. This is a
developer tool. The app and its installer do not depend on Playwright.

```sh
uv pip install -e '.[dev]' playwright
python -m playwright install chromium
python -m scripts.consistency
```

The runner can also use an installed browser via `BROWSER_EXE`. It detects
Chrome in Applications on macOS and Chromium on PATH. To reuse an installed
browser, skip the Chromium install command. Run from a checkout of the same
version as the installed CLI.

Open **build/consistency-report/index.html**. Search by rule, scenario or
address, expand any row, then open the evidence underneath an individual result.
Each scenario links to the three generated workbooks and its expectations.
Keep the whole output folder together to preserve links. All files are
synthetic. No Excel installation, cloud service or user documents are used.

* `--fixtures-only` recreates the workbooks and expectation files.
* `--out PATH` selects a separate generated output folder. Use a dedicated
  directory as each run replaces files with the same names.
* `--strict` exits 1 on differences flagged for investigation. The default
  reports differences without failing. Captured adapter errors exit 2.
* `results.json` contains the raw observations. `summary.json` lists each
  decision, including policy differences. Run `python -m pytest tests/test_consistency.py`
  to check the generator and comparison logic without a browser.

## What one row measures

The three files represent an original, an edit, and a correction or reversal.
A reversal can restore a pre-existing error. Each file is linted individually.
Both adjacent pairs are compared with the immediately preceding save. Every
run uses the SHA-256 digests of the actual files to check input identity.
The expectations in `cases.py` specify blocking lint findings and blocking
and review comparison findings, plus selected change evidence. They are
independent of the three observed reports. These expectations are regression
contracts, not a claim that every real-world spreadsheet fault is covered.

- **CLI** executes the installed lint and compare commands, captures JSON and
  validates exit status.
- **Web** builds the local single-file checker, uploads through its file inputs
  in Playwright and checks the rendered verdict and hashes. A test-only observer
  records the argument passed to the real report renderer. Network requests
  are intercepted locally. This does not test the deployed site.
- **Desktop** loads the actual saved-workbook, snapshot, comparison and review
  modules in Chromium. It reconstructs the prior save in memory, builds the
  desktop review and checks the rendered sections. Each pair starts fresh.
  This does not drive Excel, Tauri, native notifications, the tray, the Rust
  large-file path, or a continuous three-save session.

**Match** allows extra desktop lint coverage. **Expected** includes visible
differences such as a resolved section and old findings retained in desktop
review. **Investigate** includes unexplained discrepancies, inconsistent
active counts, a review verdict different from its own full report, or any
failure to meet fixture expectations. A row uses the highest priority across
its five checks. The three numbers shown as pairs are errors / warnings for
the first comparison. The flagged result may be a different step.

The suite treats finding order as immaterial and preserves duplicates. It
compares the full findings including explanations, remediation and before/after
values. A matching result can still expose a product gap. For example, the
deleted worksheet fixture checks the disappearance of Archive!A1. It does
not assert that a dedicated worksheet deletion warning exists.

## Stress case outside the default run

A tiny worksheet containing one populated cell at XFD1048576 led to high
memory use and a stalled browser run. The exact cause has not been isolated.
The bounded sparse fixture uses AA2000. Reproduce the extreme case only in
an isolated resource-limited runner with a process timeout. Generate a pair
using `book({"XFD1048576": 2}, sheet="Limits")` and
`book({"XFD1048576": "#REF!"}, sheet="Limits")` from `scripts.consistency.cases`.
