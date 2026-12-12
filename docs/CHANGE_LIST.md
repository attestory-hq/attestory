# Change list format, version 1

Read by Attestory's [checker in the browser](https://attestory-hq.github.io/attestory/), the CLI (`attestory compare`) and
the Python API (`attestory.compare_workbooks`, `attestory.core.audit`).

A change list is a sheet inside a workbook that records what an editor (usually
an AI tool) was asked to change, which cells each request may touch, and what
the editor says it did. Anyone can read it in Excel. A checker such as
Attestory compares it with the saved file and reports which requests were
done, done wrong or not done, and which edits nobody asked for.

The format is open: any tool may write or read it. It needs nothing but
cells, so tools that can only edit ranges (Claude for Excel, Copilot in
Excel, scripts using openpyxl) can write it.

The key words MUST, SHOULD and MAY are used as in RFC 2119.

## Why a visible sheet

- **Reviewable without any tool.** A reviewer opening the workbook sees what
  was asked and what the editor claims, next to the model.
- **Nothing hidden.** Hidden sheets and hidden XML in financial files reduce
  trust, and Excel's Inspect Document flags them.
- **Writable by every editor.** Custom XML parts can't be written by Claude
  for Excel (it uses fixed spreadsheet tools, not arbitrary Office.js) and
  can be dropped by openpyxl. Custom document properties are limited to 255
  characters.

The sheet is a claim, not proof. Checkers MUST NOT treat the `Status`
column as evidence; they check the saved file.

## Layout

| | A | B | C | D | E | F | G | H | I |
|---|---|---|---|---|---|---|---|---|---|
| **1** | `change-list v1` | *note* | | | | | | | |
| **2** | ID | Batch | Request | Covers | Check | Check cell | Expected | Status | Note |
| **3** | 1 | 2026-12-03 | Raise 2027 growth to 6% | Inputs!B4 | equals | Inputs!B4 | 0.06 | done | |
| **4** | 2 | 2026-12-03 | Make EBITDA a formula for 2026-2030 | Model!C8:G8 | is formula | Model!C8:G8 | | done | |
| **5** | 3 | 2026-12-03 | Include Other income in the total | Model!C12:G12 | formula contains | Model!C12 | C11 | done | |

### Finding the sheet

- Cell **A1** MUST contain the marker `change-list v1`. Readers identify
  the sheet by this marker, not by its name.
- The sheet SHOULD be named `AI change list` and SHOULD be visible.
- **B1** SHOULD hold a short note for people, for example: *Lists the
  changes requested from an AI tool and what it says it did. Checked by tools
  such as Attestory.*
- A workbook MUST NOT contain more than one sheet with the marker. A reader
  that finds several MUST report the list as unreadable rather than pick one.
- A marker with a higher major version (`change-list v2`) MUST be reported as
  unsupported, not read as version 1.

### Columns

Row 2 holds the column headers. Readers MUST find columns by header text
(ignoring case and surrounding spaces), not by position, and MUST ignore
columns they don't know. `ID` and `Request` are required; the rest are
optional.

| Header | Content |
|---|---|
| `ID` | Identifier of the request, unique within its batch. Text or number. |
| `Batch` | Groups the requests of one editing session, typically the date and time they were written (`2026-12-03 14:05`). Text or date. |
| `Request` | The request in plain words, as the user asked it. |
| `Covers` | The cells the request may change: references or ranges separated by commas, each qualified with its sheet (`Inputs!B4, Model!C8:G8`). Quote sheet names as Excel does (`'Q4 Plan'!B2`). When empty, the request covers the cells its checks read. |
| `Check` | Optional test of the saved file; see [Checks](#checks). |
| `Check cell` | The cell or range the check applies to. |
| `Expected` | The value the check compares with. |
| `Status` | What the editor says it did: `done`, `partly done`, `not done`, or empty. |
| `Note` | Free text from the editor, for example why a request wasn't done. |

### Rows

- Each row from row 3 down is one request. Reading stops at the first row
  whose cells are all empty.
- A request MAY have several checks: put each extra check on its own row
  with the same `ID` and `Batch`, leaving `Request` empty.
- Readers use the saved values of cells. A formula in the sheet is read as
  its saved result, never evaluated.
- Every cell is untrusted text: readers MUST escape it when displaying it.

## Checks

Checks are deterministic. A checker runs them against the saved workbook;
no AI is involved.

| Check | Passes when | `Expected` |
|---|---|---|
| `equals` | Every cell in `Check cell` has the expected value. Numbers match within the tolerance; text matches exactly. | A number or text. A tolerance MAY follow after `±` or `+/-` (`0.06 ± 0.0001`). Percentages are written as the stored number (`0.06`, not `6%`). |
| `is formula` | Every cell in `Check cell` is stored as a formula. | Empty. |
| `formula contains` | Every cell in `Check cell` is a formula whose text contains `Expected`, ignoring case and `$` signs. | Text, for example a reference (`C11`) or function (`XLOOKUP`). |
| `range covers` | Every cell in `Check cell` is a formula with a range that includes the cell or range in `Expected`. | A reference, for example `Model!C13` for a total that should include row 13. |

When `Check cell` is a range, references in `Expected` for `formula contains`
and `range covers` are relative to its first cell and move for the other
cells the way Excel fills a formula: `Model!C12:G12` with `formula contains`
`C11` expects D12 to contain D11, E12 to contain E11, and so on. Parts
marked with `$` don't move (`$C$11`, `Inputs!$B$6`). Function names and text
in quotes are never moved.

An unknown check name makes that request **unverified**, not failed.

## Results

A checker compares the workbook before the edit (the original) with the
saved workbook, splits the changes into direct edits and knock-on changes
(see #124), and reports each request as one of:

| Result | When |
|---|---|
| **Done** | It has checks, and all of them pass. |
| **Done wrong** | It has checks, at least one fails, and a direct edit touched a cell it covers. |
| **Not done** | No direct edit touched a cell it covers (and its checks, if any, don't already pass). |
| **Unverified** | It has no checks (or only unknown ones), and a direct edit touched a cell it covers. A checker can say what changed, not whether it's right. |

and lists separately:

- **Unrequested edits:** direct edits to cells that no current request
  covers. Changes to the change-list sheet itself are never counted as edits.
  When the list has no current requests, no edits are reported as
  unrequested: the list makes no claim about them.

A check that can't run (an unknown check name, a sheet that doesn't exist, a
range of more than 10,000 cells) is reported with its reason and doesn't
count as passed or failed.

### Effect on the outcome (Attestory)

- **Done wrong** fails the check (`FAIL`), as a blocking finding
  (`request_done_wrong`) and a failed "Requested changes done as asked" check.
- **Not done**, **unrequested edits**, a **removed** list and an
  **unreadable** list are findings worth a look (`request_not_done`,
  `edit_not_requested`, `change_list_removed`, `change_list_unreadable`); they
  don't fail the check on their own.
- A **formula change a request asked for**, when that request is done
  (its checks pass), is shown as information rather than worth a look, with
  the request's ID. A group of identical changes is treated this way only
  when every cell in it was asked for.
- The report's `change_list` field holds every request with its result,
  checks and edited cells, the unrequested edits and a one-line summary. It is
  absent (`null`) when neither workbook has a change list and none was given.

### Which requests are current

The list may keep requests from earlier sessions. A request is **current**
when its row (`ID`, `Batch`, `Request`, `Covers`, and its checks) is not in
the original's change list, that is, it was added or changed by this edit.
Only current requests get a result; earlier ones are listed as already
checked. With no original, every request is current.

### When the list is missing

A missing list means "no change list found", never "nothing was
requested". A checker that keeps history (such as Attestory's desktop app)
SHOULD:

- store each change list it reads with the check, so the record survives if
  the sheet is later deleted;
- report when a list present in the previous check is gone: *The change list
  was removed since the last check. The last list (6 requests, batch
  2026-12-03) is kept in the history.*

## Writing a change list (for editors and AI tools)

1. Before editing, add a row per request with `ID`, `Batch`, `Request`,
   `Covers` and, where the request can be tested, a check. Create the sheet
   with the marker and headers if it doesn't exist.
2. Change only cells listed in `Covers`. If a request needs more cells,
   update `Covers` first.
3. After editing, fill `Status` and `Note`, and add a row for anything else
   you changed so it isn't reported as unrequested.
4. Never describe the work as verified; the checker decides.

## Same list without a workbook

Tools that work on files may pass the same list as YAML instead (Attestory:
`attestory compare original.xlsx Model.xlsx --change-list requests.yaml`, or
`compare_workbooks(..., change_list=...)` in Python). A list given this way replaces the
workbook's sheet, and all its requests are current. Keys are the column headers in lower case with
underscores:

```yaml
version: 1
requests:
  - id: 1
    batch: "2026-12-03"
    request: Raise 2027 growth to 6%
    covers: [Inputs!B4]
    checks:
      - {check: equals, check_cell: Inputs!B4, expected: 0.06}
    status: done
```

## Examples

[`examples/change-list/`](examples/change-list/) holds an original and an
edited workbook with a change list, generated by
`scripts/make_change_list_examples.py`. In the edited file, request 1 is
done, request 2 is done wrong (one year was typed in), request 3 is not
done, and one cell was edited without a request.

## Versioning

Adding optional columns or check names keeps the marker at `v1`; readers
ignore what they don't know. A change that alters the meaning of an
existing column or check moves to `change-list v2`.
