## What this changes

<!-- One or two sentences: what a user sees now that they didn't before. Link the issue: "Fixes #123". -->

## How I checked it

<!-- Tests added, and anything you tried by hand: which workbooks (yours, not someone else's), what the change found or stopped finding. -->

## Checklist

- [ ] **Python and JavaScript:** the change is in `src/attestory/core/` and its port in `web/attestory-core.mjs` (or neither is touched).
- [ ] **Parity tests ran, not skipped:** `pytest tests/test_js_lint_parity.py tests/test_js_parity.py` (needs Node).
- [ ] **Fixture:** a test builds a workbook that shows the problem (and the look-alikes left alone), with openpyxl in the test; no `.xlsx` committed, no real workbooks.
- [ ] **Detection bugs:** Link the issue, add a metamorphic example and a labelled benchmark case where applicable, and report before/after results. Explain omissions. Credit the discovery for [public challenges](../CONTRIBUTING.md#formula-challenges).
- [ ] **Message style:** states the certain fact, leaves the author's intent open, ends with what to do ([guide](../docs/WRITING_A_RULE.md#3-the-message)).
- [ ] **Docs:** `docs/LINT.md` / `docs/EXCEL_AUDIT.md`, `docs/JSON.md` for a new finding kind or field, README table for a new rule.
- [ ] **CHANGELOG:** a line under "Unreleased".
- [ ] `pytest` and `ruff check .` pass.
- [ ] **Version benchmark:** the `version-benchmark` check passes (no regression missed, no new false alarm
  against `main`). For a change to compare (`align.py`, `audit.py`), run it locally first: [how](../docs/CI.md#version-benchmark-required-before-merging).
