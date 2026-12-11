# Backlog from measured weaknesses

Regression mutations compare misses, worst first (share of its cases not failed). A miss the documentation already expects (documented review or unknown) is still a miss: whether to change the design is the decision. Controls that fail are listed after.

| Rank | Mutation | Missed | Documented | Flagged on target (any severity) |
|---|---|---|---|---|
| 1 | `range_extended_incorrectly` (Formula range extended incorrectly) | 40/40 (100%) | review | 40/40 |
| 2 | `rows_deleted_by_script` (Inserted and deleted rows) | 5/45 (11%) | fail | 39/45 |
| 3 | `columns_reordered_by_script` (Reordered columns) | 2/50 (4%) | unknown | 48/50 |

## Controls that fail (false alarms)

| Mutation | FAIL |
|---|---|
| `columns_reordered_by_excel` (Control: structural change) | 11/53 |
| `model_updated` (Control: intentional model update) | 1/44 |
| `blank_row_deleted_by_excel` (Control: structural change) | 1/46 |
| `rows_inserted_by_excel` (Control: structural change) | 1/54 |
