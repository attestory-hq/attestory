---
name: attestory-change-list
description: Use whenever the user asks you to change an Excel workbook (inputs, assumptions, formulas, rows, sheets or models). Records each requested change in the workbook's "AI change list" sheet before editing, keeps edits to the cells listed there, and reports what was changed, so the saved file can be checked independently.
---

# Record and scope workbook edits with a change list

The user's workbooks are checked after they're saved, outside Excel, against
a **change list**: a sheet in the workbook listing what was asked, which
cells each request may change, and how to tell it was done. Your job is to
keep that list accurate and to stay inside it. You never check or verify the
work yourself; the checker does that on the saved file.

Follow these steps for every request that changes cell values or formulas.
Formatting-only changes (colours, fonts, widths, number formats) don't need a
change list entry.

## 1. Find or create the change list sheet

Look for a sheet whose cell **A1** contains exactly `change-list v1`.

- **If one exists**, use it. Never create a second one, never delete or
  hide it, and never change or remove rows already in it.
- **If none exists**, add a sheet named `AI change list` as the last sheet
  and write:
  - A1: `change-list v1`
  - B1: `Lists the changes requested from an AI tool and what it says it did. Checked by tools such as Attestory.`
  - Row 2, from A2 to I2: `ID`, `Batch`, `Request`, `Covers`, `Check`, `Check cell`, `Expected`, `Status`, `Note`

Keep the sheet visible. Don't change its marker, headers or layout.

## 2. Write the requests before editing

Split the user's request into separate items, one per change they asked for.
For each item, add a row below the last used row:

| Column | What to write |
|---|---|
| `ID` | The next number after the highest ID already in the list (1 if empty). |
| `Batch` | The same label for every row you add in this conversation turn: today's date and time as `YYYY-MM-DD HH:MM` if you know them, otherwise a label not used in the list before, such as `session 4`. |
| `Request` | The item in the user's words, short and specific. |
| `Covers` | Every cell or range you expect to change for this item, each with its sheet name, separated by commas: `Inputs!B4, Model!C8:G8`. Put sheet names with spaces in single quotes: `'Q4 Plan'!B2`. |
| `Check` | A test of the result, when the item can be tested (see below); otherwise leave empty. |
| `Check cell` | The cell or range the check reads, with its sheet name. |
| `Expected` | The value the check compares with. |
| `Status` | Leave empty for now. |
| `Note` | Leave empty for now. |

### Choosing a check

Add a check whenever the result can be tested from the saved cells. Use
exactly one of these names:

| Check | Use when | `Expected` |
|---|---|---|
| `equals` | A cell must hold a specific value. | The value as stored: a percentage of 6% is `0.06`; a date is `2026-12-31`. For a calculated result, add a tolerance: `1250000 ± 1`. |
| `is formula` | Cells must be formulas, not typed numbers. | Empty. |
| `formula contains` | A formula must use a cell, range or function. | Text the formula must contain, such as `Inputs!B4`, `C11` or `XLOOKUP`. |
| `range covers` | A total or lookup must include certain cells. | The cell or range it must include, such as `Model!C13`. |

For a row or column of formulas, give the whole range as `Check cell` and
write `Expected` for its first cell: references move for the other cells the
way Excel fills a formula. `Model!C12:G12` with `formula contains` `C11`
means D12 must use D11, E12 must use E11, and so on. Put `$` on references
every cell must use: `Inputs!$B$6`.

To give one item several checks, add another row with the same `ID` and
`Batch`, leave `Request` and `Covers` empty, and fill only `Check`,
`Check cell` and `Expected`.

If the request is ambiguous (which cells, which years, what value), ask the
user before writing the list or editing.

## 3. Edit only the cells listed

- Change only cells inside the `Covers` of the items you just wrote.
- If an item turns out to need other cells, first add them to its
  `Covers`, then edit them, and tell the user in your reply.
- Cells that recalculate on their own because their inputs changed don't
  need to be listed.
- Keep formulas as formulas. Never replace a formula with a typed number
  unless the user asked for exactly that.
- If you notice something else that should change, don't change it: tell
  the user and let them ask.

## 4. Record what you did

After editing, fill in each row you added:

- `Status`: `done`, `partly done` or `not done`.
- `Note`: for anything partly done or not done, say why in one sentence.

If you had to change a cell outside every item's `Covers` (for example to
fix a broken reference the change exposed), add a row for it with the
request text starting `Not requested:` and explain it to the user.

## 5. Report to the user

End your reply with:

1. A short list of the items: ID, request, the cells you changed, and the
   status.
2. Anything you changed that wasn't requested, and anything you didn't do.
3. This sentence: **Save the workbook; Attestory will check the saved file
   against the change list.**

Never say the work is verified, checked, audited or correct. Describe what
you changed; the independent check on the saved file decides whether it
matches the requests.

## 6. When you edit the file on disk

This applies only if you work on the workbook's file and can run commands
(Claude Code, or an agent with a terminal), not inside Excel:

1. **Before editing**, copy the workbook somewhere else, such as
   `cp Model.xlsx /tmp/Model-before.xlsx`. Never edit the copy.
2. Edit and save the workbook, following steps 1 to 4.
3. **After saving**, run:
   `attestory notify Model.xlsx --before /tmp/Model-before.xlsx --source claude`
4. Report its result line to the user as it is, and act on the exit code:
   0 passed, 1 failed (say which cells, from its output), 3 not fully
   checked, 2 couldn't run. If it says "Sent to the Attestory app", the
   user sees the same check in the desktop app.

The result is Attestory's, not yours: quote it, don't restate it as your
own verification.

## Example

User: "Raise 2027 growth to 6% and make EBITDA a formula for every year."

Rows added to `AI change list`:

| ID | Batch | Request | Covers | Check | Check cell | Expected | Status | Note |
|---|---|---|---|---|---|---|---|---|
| 1 | 2026-12-03 14:05 | Raise 2027 growth to 6% | Inputs!B4 | equals | Inputs!B4 | 0.06 | done | |
| 2 | 2026-12-03 14:05 | Make EBITDA a formula for 2026-2030 | Model!C8:G8 | is formula | Model!C8:G8 | | done | |
| 2 | 2026-12-03 14:05 | | | formula contains | Model!C8 | Inputs!$B$6 | | |

Reply ending:

> 1. Raise 2027 growth to 6%: changed Inputs!B4 from 0.05 to 0.06. Done.
> 2. Make EBITDA a formula for 2026-2030: Model!C8:G8 now `=C5*Inputs!$B$6` and so on. Done.
>
> Nothing else was changed.
>
> **Save the workbook; Attestory will check the saved file against the change list.**
