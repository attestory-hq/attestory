![Attestory banner with a tilted red-orange spreadsheet cell on a citron background](https://github.com/attestory-hq/attestory/raw/main/docs/assets/attestory-banner.jpg)

# Attestory

[![CI](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml/badge.svg)](https://github.com/attestory-hq/attestory/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/attestory.svg)](https://pypi.org/project/attestory/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](https://github.com/attestory-hq/attestory/blob/main/LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)

**Catch broken Excel formulas after an AI edit.** A forecast can still show
$412,000 after its revenue formula has been replaced with a typed number.
Attestory compares the workbook with its baseline and shows the changed cell
in a local audit receipt.

> **FAIL — `Revenue!B4`**
>
> `=SUM(B2:B3)` was replaced with hardcoded `412000`; the required formula
> check failed.

[View a sample receipt](https://github.com/attestory-hq/attestory/blob/main/docs/examples/sample_receipt.md) ·
[Try the Excel audit](#try-the-excel-audit)

The CLI, Python API and Cowork plugin run locally. Attestory catches formula
regressions, formula deletions, calculation errors, and rule violations. It
stores versioned snapshots of each workbook's cells and formulas beside the
workbook, records a signed audit manifest, and writes a self-contained HTML
receipt. An audit never modifies the submitted workbook. The optional ChatGPT
Action is the exception to local processing: it sends both workbooks to the
backend you configure.

Snapshots are fingerprints for comparison, not copies: Attestory can't restore
an earlier version of a workbook. The signing key lives in the workspace's
`.attestory/signing/` folder, so a valid signature shows the record hasn't
changed since it was signed by something with access to that folder; it isn't
independent proof of who signed it.

## Outcomes

| Outcome | Meaning |
|---|---|
| **PASS** | An existing baseline was checked; every required check completed and passed. |
| **FAIL** | A required formula, numeric, cross-file, or cell check failed. |
| **INCOMPLETE** | Required evidence was unavailable, such as a missing baseline, formula cache, or external input. |

Each audit is compared with the latest **baseline**, not simply the previous
audit. Only a `PASS` advances the baseline; the first audit that doesn't fail
becomes the initial baseline. Committing a failed workbook again therefore still
fails. When a person accepts a reviewed change, they can make it the baseline
with `attestory approve <file.xlsx>` (`--force` is required for a `FAIL`).

A formula cache can be unavailable when openpyxl or LibreOffice has not supplied
a calculated value. Use `attestory commit <file.xlsx> --recalculate` when
LibreOffice is installed. Required incomplete checks block PASS.

## Check a workbook in your browser

No installation: open the [browser checker](https://attestory-hq.github.io/attestory/),
drop the workbook as it was before the edit and the edited copy, and read the
result in plain words. The check runs inside the page itself, so nothing is
downloaded and the files aren't uploaded. It covers the default checks (formulas replaced or deleted, new
Excel errors) and lists what it didn't check.

## Try the Excel audit

Python 3.11 or newer:

> **Install 0.3.2 or install from GitHub.** Version 0.4.0 on PyPI was not
> published through Trusted Publishing, so it has no provenance attestation
> linking it to this repository's release workflow. Until a later release is
> published that way, install 0.3.2 or the current source from GitHub:
>
> ```sh
> python -m pip install "attestory==0.3.2"
> python -m pip install "git+https://github.com/attestory-hq/attestory.git"
> ```

```sh
python -m pip install "attestory==0.3.2"
attestory demo --dir ./attestory-demo
```

The demo creates a baseline, replaces the `Revenue!B4` formula with the value
`412000`, and runs the audit. **FAIL is the expected result**: the required
formula was replaced even though the displayed total stays the same. Open
`attestory-demo/.attestory/reports/Q4_Forecast_v2_receipt.html` to inspect the
receipt.

## Manual Excel walkthrough for contributors

Install the checkout in editable mode, then create a workspace:

```sh
python -m pip install -e .
mkdir attestory-excel-demo
cd attestory-excel-demo
```

Generate a workbook with an approved formula:

```sh
python - <<'PY'
import openpyxl

workbook = openpyxl.Workbook()
sheet = workbook.active
sheet.title = "Revenue"
sheet["B2"] = 200000
sheet["B3"] = 212000
sheet["B4"] = "=SUM(B2:B3)"
workbook.save("Q4_Forecast.xlsx")
PY
```

Capture the baseline:

```sh
attestory commit Q4_Forecast.xlsx -m "Approved formula baseline"
```

Replace the formula with a hardcoded number to simulate an AI or spreadsheet
edit:

```sh
python - <<'PY'
import openpyxl

path = "Q4_Forecast.xlsx"
workbook = openpyxl.load_workbook(path)
workbook["Revenue"]["B4"] = 412000
workbook.save(path)
PY
```

Run the audit and inspect the result:

```sh
attestory commit Q4_Forecast.xlsx -m "Edited forecast"
attestory diff Q4_Forecast.xlsx
attestory report Q4_Forecast.xlsx
```

The second commit should produce `FAIL` and identify `Revenue!B4` as a
formula-to-hardcode override. The initial baseline can be `INCOMPLETE` when
formula values or other required evidence are unavailable.

## Workflow

```mermaid
flowchart LR
    A["Submitted workbook"] --> B["Temporary snapshot"]
    B --> C["Deterministic Excel extraction"]
    C --> D["Baseline diff + required rules"]
    D --> E{"Required checks"}
    E -->|All complete| F["PASS / FAIL"]
    E -->|Evidence unavailable| G["INCOMPLETE"]
    F --> H["Signed manifest + HTML receipt"]
    G --> H
```

## Supported Excel checks

- Formula edits and formula-to-hardcode overrides
- Formula deletion and missing formula cells
- Workbook formula errors such as `#REF!`, `#DIV/0!`, `#SPILL!`, and `#CALC!`
- Missing formula caches
- Numeric assertions and single-cell, workbook-scoped named ranges
- Snapshot diffs, row/cell changes, and external-reference review
- Versioned, signed manifests and offline verification

For coverage boundaries and rule semantics, see
[Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md).

## Support and limitations

| Area | Supported | Boundary |
|---|---|---|
| Workbook format | `.xlsx` | Macro execution is not supported. |
| Formula values | Formula structure, cached values, and LibreOffice recalculation | Missing caches can make required checks `INCOMPLETE`; external workbook results are not recalculated. |
| Named ranges | A single-cell, workbook-scoped name | Names scoped to one sheet, ambiguous, dynamic, or unsupported ranges are incomplete/unsupported. |
| External references | Detection and receipt reporting | Attestory does not resolve or verify external workbook contents. |
| Other formats | PowerPoint, HTML, and CSV snapshots/diffs | Feature coverage differs from Excel; SmartArt and unstructured presentation content remain limited. |
| Local access | Workspace files, history, and receipts | Cloud synchronization and OneDrive/SharePoint conflict behavior are deployment-specific. |

## Learn more

- [Excel verification coverage](https://github.com/attestory-hq/attestory/blob/main/docs/EXCEL_AUDIT.md)
- [Local storage details](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md#local-storage)
- [Python API, hooks, server, and integrations](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md)
- [ChatGPT Excel edit-and-verify prototype](https://github.com/attestory-hq/attestory/blob/main/docs/CHATGPT_ACTION.md)
- [Cowork and ChatGPT parity validation](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATION_PARITY.md)
- [Claude Cowork plugin](https://github.com/attestory-hq/attestory/blob/main/docs/COWORK_PLUGIN.md)
- [Rule configuration](https://github.com/attestory-hq/attestory/blob/main/docs/INTEGRATIONS.md#rules)
- [Rules example](https://github.com/attestory-hq/attestory/blob/main/examples/rules.yaml)
- [Labeled regression corpus](https://github.com/attestory-hq/attestory/blob/main/tests/fixtures/excel_verification/cases.yaml)
- [Contributing](https://github.com/attestory-hq/attestory/blob/main/CONTRIBUTING.md)
- [Security policy](https://github.com/attestory-hq/attestory/blob/main/SECURITY.md)
- [Apache-2.0 license](https://github.com/attestory-hq/attestory/blob/main/LICENSE)

## Repository

- Report bugs or request Excel coverage through [GitHub Issues](https://github.com/attestory-hq/attestory/issues).
- Propose changes through [Pull Requests](https://github.com/attestory-hq/attestory/pulls).
- CI runs Ruff and the tests on Python 3.11–3.13 (Linux), plus macOS and Windows on Python 3.12.

Attestory is open source; except for the optional ChatGPT Action, it processes artifacts locally. Audit history,
snapshots, and signing keys must be secured as sensitive project evidence.
