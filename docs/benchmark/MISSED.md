# Missed regressions

Regressions compare didn't fail, by mutation: what it said instead. INCOMPLETE and crashes are listed too: they aren't detections.

## Formula range extended incorrectly: `range_extended_incorrectly` (40 missed: {'PASS': 40})

- `synthetic/model-0/range_extended_incorrectly` (dev): PASS; review formula_changed (on target)
- `synthetic/model-1/range_extended_incorrectly` (dev): PASS; review formula_changed (on target)
- `synthetic/model-2/range_extended_incorrectly` (dev): PASS; review formula_changed (on target)
- `synthetic/model-3/range_extended_incorrectly` (heldout): PASS; review formula_changed (on target)
- `synthetic/model-4/range_extended_incorrectly` (dev): PASS; review formula_changed (on target)
- and 35 more

## Inserted and deleted rows: `rows_deleted_by_script` (5 missed: {'PASS': 5})

- `synthetic/model-19/rows_deleted_by_script` (dev): PASS; nothing above information; Rates row 7
- `synthetic/model-39/rows_deleted_by_script` (dev): PASS; nothing above information; Inputs row 4
- `injected/growth/rows_deleted_by_script` (dev): PASS; nothing above information; Inputs row 3
- `injected/dcf/rows_deleted_by_script` (heldout): PASS; nothing above information; Inputs row 4
- `injected/bva/rows_deleted_by_script` (heldout): PASS; nothing above information; Actuals row 5

## Reordered columns: `columns_reordered_by_script` (2 missed: {'PASS': 2})

- `synthetic/model-13/columns_reordered_by_script` (dev): PASS; nothing above information
- `synthetic/model-14/columns_reordered_by_script` (dev): PASS; nothing above information

## Labelled corpus: must-fail: `finance_input_repointed` (1 missed: {'PASS': 1})

- `fixtures/finance_input_repointed` (dev): PASS; review reference_repointed; known issue: A reference moved to another input cell is a review finding (reference_repointed), not a FAIL; fixing a wrong reference looks the same.

## Labelled corpus: must-fail: `finance_adjustment_sign_flipped` (1 missed: {'PASS': 1})

- `fixtures/finance_adjustment_sign_flipped` (dev): PASS; review sign_flipped; known issue: A flipped sign is a review finding (sign_flipped), not a FAIL; correcting a wrong sign looks the same.
