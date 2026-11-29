# Excel verification coverage

Attestory snapshots Excel workbooks from `openpyxl` formula/value views and
writes Zstandard-compressed Parquet fingerprints. It compares worksheets,
cells, formulas, normalized formulas, cached values, named ranges, and Excel
formula errors against a saved baseline.

## Supported checks

| Check | Result |
|---|---|
| Formula remains a formula | `FAIL` for a hardcoded replacement or missing formula |
| Formula changed | Included as a formula-edit finding |
| Formula cleared or removed | `FAIL` |
| Numeric assertion | `PASS` when executed and satisfied; `FAIL` on mismatch; `INCOMPLETE` when the value or cache is unavailable |
| Named range | Supported for a workbook- or sheet-scoped name that refers to a single cell |
| Formula cache | Missing/stale cached values are reported |
| LibreOffice recalculation | Forces a full recalculation of a temporary copy, so stale and missing caches are replaced; failures make value-dependent checks `INCOMPLETE` |
| Functions LibreOffice can't evaluate | A formula that returns `#NAME?` only after recalculation (for example XLOOKUP before LibreOffice 24.8) is `INCOMPLETE`, not a workbook error |
| External reference | Listed when detectable; it does not prove the external workbook is valid |
| Excel formula error | Reported, for example `#REF!`, `#DIV/0!`, `#SPILL!`, or `#CALC!` |

## Baselines

Each audit records the baseline it was compared against (`baseline_version`,
`baseline_audit_id`) and whether it can become the next baseline
(`baseline_eligible`).

- A `PASS` audit becomes the baseline for later audits.
- A `FAIL` audit never does, so committing a broken workbook again still fails.
- An `INCOMPLETE` audit becomes the baseline only when no baseline exists yet
  (for example the first capture of a workbook).
- `attestory approve <file> [--version N | --audit-id ID] [-m note]` marks a
  reviewed audit as the baseline. Approving a `FAIL` requires `--force`. The
  approval is recorded in `history.json` and `changelog.md`; it is not part of
  the signed manifest.

`attestory diff`, `attestory report`, `status --json`, and `GET /v1/diff`
compare an audit with the baseline it was audited against. History written
before this change has no baseline fields and is compared with the preceding
audit, as before.

## Required check execution

Every manifest and receipt can list required checks with:

- `executed`
- `failed`
- `skipped`
- `unsupported`

Each entry includes the check, artifact location, required status, and reason.
Skipped or unsupported required checks block PASS.

## Known boundaries

- Formula macros and VBA execution are not performed.
- External workbooks are not opened or recalculated.
- Attestory does not replace the submitted workbook during LibreOffice
  recalculation.
- Single-cell named ranges are supported. Ambiguous ranges or unsupported
  range expressions are incomplete.
- LibreOffice is optional and must be installed for `--recalculate`.
- OneDrive/SharePoint synchronization and merge behavior are deployment-specific.

## Reproducible corpus

The labeled fixtures in
[`tests/fixtures/excel_verification/cases.yaml`](../tests/fixtures/excel_verification/cases.yaml)
cover:

- Row insertion with a named range
- Formula deletion/hardcoded replacement
- Missing formula caches
- Unresolved external references

The cases run in the pytest matrix in CI.
