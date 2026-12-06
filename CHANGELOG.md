# Changelog

## Unreleased

### Changed

- **"Report", not "receipt".** The HTML page the checks write is called a
  report: its title is "… (Attestory report)", its heading "Workbook check
  report" and its footer "Keep this report with the exact file…".
  `attestory lint` prints "Report:" for the page it writes. The browser
  checker saves "… - Attestory report.html". The JSON (`html_report`) and the
  Python API (`ExcelEditResult.receipt`, `receipt_html`) keep their names.
- **The browser checker starts with one workbook.** It asks for a workbook
  to check, with "Compare with the version before the edit" as an optional
  second file. One file is still linted, two are still compared. It will be
  at [attestory-hq.github.io/attestory](https://attestory-hq.github.io/attestory/).
- **The README starts with lint**, then comparing two versions, and is
  shorter; the detail is in `docs/`.
- **A new roadmap** ([docs/ROADMAP.md](docs/ROADMAP.md)): what stays free,
  and what's planned for a paid plan with version history.

### Moved

- `examples/rules.yaml` → `docs/examples/rules.yaml`.
- `docs/images/` → `docs/assets/`.
- `docs/examples/sample_receipt.*` → `docs/examples/sample_report.*`,
  regenerated with `attestory demo`.

### Fixed

- The release workflow's smoke test looked for the report the 0.4 demo wrote
  in `.attestory/reports/`; it now checks the 0.5 demo's report and runs
  `compare` and `lint`. Without this, publishing 0.5.0 would fail.

### Removed

- Most of `.gitignore`: it now lists only what this repository produces.

## 0.5.0

The command line and the Python API no longer keep local history. Each check
reads the workbooks it is given and stores nothing.

### Removed

- **Local history.** The commands `init`, `commit`, `snapshot-before`,
  `status`, `diff`, `report`, `approve`, `log`, `watch`, `keygen` and
  `verify-manifest` were removed, with the `.attestory/` folder they kept
  (snapshots, `history.json`, `changelog.md`, `rules.yaml`, receipts and
  signing keys) and the signed audit records. Existing `.attestory/` folders
  are no longer used and can be deleted. To keep a rules file, move
  `.attestory/rules.yaml` elsewhere and pass it with `--rules`.
- **Python API:** `snapshot`, `verify`, `verify_audit`, `load_public_key`,
  `deterministic_json` and `AuditResult`.
- **LibreOffice recalculation** (`commit --recalculate`). Formulas saved
  without a result are still calculated when simple; for others, open and
  save the workbook in Excel and compare again.
- **Excel only.** Checks of PowerPoint, HTML and CSV files were removed
  (#155); Attestory checks `.xlsx` and `.xlsm` workbooks.
- **Assistant integrations:** the Claude Cowork plugin, the ChatGPT Action
  (`attestory serve`) and the Claude Code hooks (`attestory install-skill`)
  (#136).
- **Dependencies:** duckdb, pyarrow, watchdog and cryptography.

### Added

- `attestory compare BEFORE AFTER`: compares a workbook before and after an
  edit and reports PASS, FAIL or INCOMPLETE. Options: `--json`,
  `--html-report PATH`, `--rules PATH` (`must_be_formula`, `assertions`) and
  `--change-list PATH`. Exits 0 on PASS, 1 on FAIL, 3 on INCOMPLETE and 2
  when it can't run.
- `attestory.compare_workbooks(before, after, *, rules=None, change_list=None,
  filename=None)`: the same report from paths or bytes.
- `format_version` in the JSON of `compare --json` and `lint --json`, and
  [docs/JSON.md](docs/JSON.md), which lists every field. Within a format
  version, fields are only added.

### Changed

- `attestory demo` writes two sample workbooks, before and after an edit,
  compares them and writes the HTML report next to them. FAIL is still the
  expected result.
- `verify_excel_edit`, `audit_excel_edit`, `edit_and_verify_excel` and
  `prepare_excel_edit` keep their signatures and results, and no longer write
  a temporary workspace. Their `record` is smaller: it no longer has the
  history fields (version, audit ID, signature, manifest, snapshot hashes).
  The receipt no longer lists a version, a signature or an audit ID.

### Also since 0.4.0

- `attestory lint`: checks one workbook on its own, with rules ERR001 to
  ERR007, STR001, STR002, PERF001, PERF002, REF001, CALC001 and COMP001
  ([docs/LINT.md](docs/LINT.md); #152, #159, #160, #161).
- Change lists: a sheet, or a YAML file, listing what an AI tool was asked to
  change, checked against the edit ([docs/CHANGE_LIST.md](docs/CHANGE_LIST.md);
  #130).
- New checks on edits: formulas that break their neighbours' pattern and
  identical changes grouped (#110), formulas that refer to a deleted sheet
  (#114), subtotals counted twice (#144), errors hidden and lookups made
  approximate (#147), totals that leave out inserted lines (#148).
- Results of simple formulas saved without one are calculated (#137), and
  formulas the edit can't reach no longer make a check INCOMPLETE (#142).
