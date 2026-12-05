# Integrations and configuration

For how Attestory fits with AI tools that edit inside Excel (Claude for
Excel, Copilot, ChatGPT for Excel), see [Using Attestory with AI
tools](AI_TOOLS.md). This page covers the Python API, storage, rules and
offline verification.

## Audit two workbooks in Python

```python
from attestory.core import audit_files

report = audit_files("Forecast - original.xlsx", "Forecast - edited.xlsx")
print(report.outcome, report.headline)
print(report.edit_summary)           # "7 cells edited directly; 13 values changed as a result."
if report.change_list:               # present when a change list was found or given
    print(report.change_list["summary"])
```

`attestory.core` needs only openpyxl. To check against a change list kept
outside the workbook, read both files with `read_workbook` and call
`audit(original, edited, change_list=data)` with the
[YAML form](CHANGE_LIST.md#same-list-without-a-workbook) as a dict.

## Python API

```python
import attestory

attestory.snapshot("Q4_Forecast.xlsx", message="Approved baseline")
result = attestory.verify("Q4_Forecast.xlsx", message="Updated forecast")
print(result.to_dict())
```

`verify()` creates a snapshot and returns `PASS`, `FAIL`, or `INCOMPLETE`
alongside formula changes, formula errors, rule violations, and summary fields.

### Shared Excel edit-and-verify workflow

Assistant integrations can pass XLSX bytes directly and keep the original
bytes untouched:

```python
import attestory

prepared = attestory.prepare_excel_edit(original_bytes, filename="forecast.xlsx")
# Pass prepared.working_copy_bytes to the spreadsheet editor.
result = attestory.verify_excel_edit(
    prepared,
    candidate_bytes,
    filename="forecast.xlsx",
)
print(result.to_dict())
```

The original SHA-256 and an independent working copy are captured before
editing. Verification audits exact candidate bytes and returns a structured
`PASS`, `FAIL`, or `INCOMPLETE` outcome, cell-level findings, and an HTML
receipt bound to the candidate and baseline hashes. Only `PASS` sets
`verified=True`.

## Local storage

Attestory keeps audit data in the `.attestory/` directory beside the
workbook. It contains:

- `snapshots/` — versioned Parquet fingerprints of each file's cells and formulas
  (for comparison; they can't restore a workbook).
- `history.json` and `changelog.md` — recorded audit manifests and a readable
  change history.
- `rules.yaml` — workspace checks and business rules.
- `reports/` — standalone HTML audit receipts.
- `signing/` — the workspace Ed25519 signing keys. Protect the private key
  when backing up or sharing audit data.

Keep `.attestory/` with the workbook when you need its baseline and audit
history; a workbook copied without its snapshots cannot be compared to that
baseline.

## Rules

Edit `.attestory/rules.yaml` after initialization. A complete example is
available in [`examples/rules.yaml`](../examples/rules.yaml).

Supported rule groups include:

- `must_be_formula`
- `assertions` / `numeric_assertions`
- `cross_file_checks` (a cell in one workbook against a cell in another)

Attestory checks Excel workbooks (`.xlsx`) only.

Cell locations accept Excel-style references (`'Q4 Plan'!$B$4`, `revenue!b4`)
and defined names. A name scoped to one sheet can be written `'Q4 Plan'!Total`,
or just `Total` when only one sheet defines it.

Add `file:` to a `must_be_formula` entry or an assertion to apply it to one
workbook (a workspace-relative path, or a bare file name). A rule without
`file:` is skipped for a workbook only when the referenced sheet or name
belongs to another tracked workbook and this workbook has never had it, so a
deleted sheet or a typo in a rule is still reported.

Missing baselines and unsupported required checks are `INCOMPLETE`. A mismatch
or failed assertion is `FAIL`.

## Offline manifest verification

Generate or load workspace signing keys:

```bash
attestory keygen
attestory verify-manifest .attestory/history.json Q4_Forecast.xlsx \
  --public-key .attestory/signing/public_key.pem \
  --audit-id <audit-id>
```

Manifests use deterministic JSON and Ed25519 signatures. The verifier reports
signature validity and workbook hash match separately from the recorded audit
outcome.
