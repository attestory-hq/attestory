"""Plain-language wording for audit findings.

Findings are written for people who don't use a terminal: what happened, why
it matters, and what to do next.
"""

from __future__ import annotations

import re

from attestory.core.formulas import formula_terms
from attestory.core.locations import split_sheet


def _upper_first(text: str) -> str:
    return text[:1].upper() + text[1:]

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August",
           "September", "October", "November", "December")


def _date_readings(text: str) -> tuple[str, str]:
    """A date typed as text, read month first (United States) and day first.
    Two-digit years as Excel reads them: 00-29 are 2000-2029, 30-99 1930-1999."""
    first, second, typed_year = re.split(r"[/.-]", text)
    year = int(typed_year)
    if len(typed_year) == 2:
        year += 2000 if year < 30 else 1900
    return (f"{int(second)} {_MONTHS[int(first) - 1]} {year}", f"{int(first)} {_MONTHS[int(second) - 1]} {year}")



def _first_few(items: list[str]) -> str:
    """"B5", "B5 and B9", "B5, B9 and B12", or the first three "and 4 more":
    a total can include hundreds of subtotals."""
    if len(items) > 4:
        return ", ".join(items[:3]) + f" and {len(items) - 3} more"
    if len(items) > 1:
        return ", ".join(items[:-1]) + f" and {items[-1]}"
    return items[0] if items else ""


def _sentence(text: str) -> str:
    return text if text[-1:] in {".", "!", "?"} else text + "."


def place(location: str) -> str:
    """'Revenue!B4' -> 'cell B4 on the Revenue sheet'."""
    sheet, ref = split_sheet(location)
    if sheet is None:
        return location
    return f"cell {ref} on the {sheet} sheet"


def show(value: object, value_type: str | None = None) -> str:
    if value_type == "empty" or value is None:
        return "nothing"
    if value_type == "text":
        return f'the text "{value}"'
    if isinstance(value, float) and value.is_integer():
        return f"{int(value):,}"
    if isinstance(value, int | float) and not isinstance(value, bool):
        return f"{value:,}"
    return str(value)


def _span(location: str) -> tuple[str | None, str, str, int]:
    """'Revenue!4:5' -> ('Revenue', 'rows 4 to 5', 'row', 2)."""
    sheet, ref = split_sheet(location)
    start, _, end = ref.partition(":")
    end = end or start
    axis = "row" if start.isdigit() else "column"
    if start.isdigit():
        count = int(end) - int(start) + 1
    else:
        count = _column_count(start, end)
    noun = axis if count == 1 else f"{axis}s"
    span = start if start == end else f"{start} to {end}"
    return sheet, f"{noun} {span}", axis, count


def _column_count(start: str, end: str) -> int:
    def index(letters: str) -> int:
        value = 0
        for letter in letters:
            value = value * 26 + ord(letter.upper()) - 64
        return value

    return index(end) - index(start) + 1


def _copies(where: str, location: str, data: dict, alike: str) -> str:
    """For a finding that covers several formulas: "N formulas on the S sheet
    (A1, A2, ... and N more) <alike>; A1", to go on with "has the formula"."""
    cells = data.get("locations") or []
    if len(cells) < 2:
        return where
    shown = [split_sheet(cell)[1] for cell in cells]
    listed = ", ".join(shown[:5]) + (f" and {len(shown) - 5} more" if len(shown) > 5 else "")
    return f"{len(cells)} formulas on the {split_sheet(location)[0]} sheet ({listed}) {alike}; {shown[0]}"


# ranges_misaligned: where a paired cell lies, in words, and the other way.
_SIDES = {"above": "above", "below": "below", "left": "to the left of", "right": "to the right of"}
_OPPOSITE = {"above": "below", "below": "above", "left": "right", "right": "left"}


def describe(kind: str, location: str, data: dict) -> tuple[str, str, str]:
    """Return (title, explanation, next step) for a finding."""
    where = place(location)
    if data.get("moved_from"):
        where += f" (previously {split_sheet(data['moved_from'])[1]})"
    before = data.get("before") or {}
    after = data.get("after") or {}
    if kind in {"rows_inserted", "rows_deleted", "columns_inserted", "columns_deleted"}:
        sheet, lines, axis, count = _span(location)
        inserted = kind.endswith("inserted")
        title = f"{count} {axis}{'s' if count != 1 else ''} {'inserted' if inserted else 'deleted'}"
        if inserted:
            explanation = (
                f"{_upper_first(lines)} {'was' if count == 1 else 'were'} inserted on the "
                f"{sheet} sheet. The cells after {'it' if count == 1 else 'them'} moved, "
                "and each was compared with where it moved to."
            )
            next_step = "Check the inserted cells, listed below as new values."
        else:
            explanation = (
                f"{_upper_first(lines)} {'was' if count == 1 else 'were'} deleted from the "
                f"{sheet} sheet. The cells after {'it' if count == 1 else 'them'} moved, "
                "and each was compared with where it moved to. Values and formulas that "
                "were on the deleted cells are listed separately."
            )
            next_step = "Check that the deleted cells held nothing still needed."
        return title, explanation, next_step
    if kind == "rows_reordered":
        sheet, lines, _, count = _span(location)
        return (
            f"{count} rows reordered",
            (
                f"{_upper_first(lines)} on the {sheet} sheet hold the same rows as before in "
                "another order, as a sort leaves them. Each row's values and formulas are "
                "unchanged, so its cells aren't listed as edits."
            ),
            (
                "Check that formulas elsewhere still read the rows they should: a sort moves "
                "values, not the references to them."
            ),
        )
    if kind == "name_redirected":
        count = data.get("count", 0)
        if count:
            uses = (
                f"{count} formula{'s use' if count != 1 else ' uses'} {location}, so "
                f"{'they' if count != 1 else 'it'} now calculate{'' if count != 1 else 's'} "
                f"from different cells without {'their' if count != 1 else 'its'} text "
                "changing."
            )
        else:
            uses = (
                "No formula uses it, but other parts of the workbook, such as charts "
                "or data validation, might."
            )
        return (
            "Name points to different cells",
            (
                f"The name {location} referred to {before.get('refers_to')}. It now "
                f"refers to {after.get('refers_to')}. {uses}"
            ),
            (
                f"Point {location} back to {before.get('refers_to')}, or confirm the "
                "change is intended."
            ),
        )
    if kind == "name_removed":
        count = data.get("count", 0)
        # A name saved without a definition, as some apps leave them.
        was = (
            f"The name {location} referred to {before.get('refers_to')}. It was"
            if before.get("refers_to")
            else f"The name {location}, which had no definition, was"
        )
        again = f", pointing at {before.get('refers_to')}," if before.get("refers_to") else ""
        if count:
            return (
                "Name deleted while formulas use it",
                (
                    f"{was} "
                    f"deleted, but {count} formula{'s still use' if count != 1 else ' still uses'} "
                    f"it, so {'they show' if count != 1 else 'it shows'} #NAME? instead of "
                    "a result once the workbook is recalculated."
                ),
                f"Define {location} again{again} or change the formulas that use it.",
            )
        return (
            "Name deleted",
            f"{was} deleted. No formula uses it.",
            "No action needed if the name isn't needed.",
        )
    if kind == "name_added":
        return (
            "Name added",
            (
                f"The name {location} was added. It refers to {after.get('refers_to')}."
                if after.get("refers_to")
                else f"The name {location} was added, with no definition."
            ),
            "Check the new name is intended.",
        )
    if kind == "result_out_of_date":
        return (
            "Saved result out of date",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}. "
                "Calculated from the values saved in the file, it gives "
                f"{show(data.get('calculated'))}, but the file's saved result is "
                f"{show(after.get('value'), 'number')}. Its inputs were changed without "
                "recalculating, so this result, and anything that uses it, is out of "
                "date wherever the saved results are shown."
            ),
            "Recalculate and save a copy in Excel or LibreOffice Calc, then check again.",
        )
    if kind == "sheet_renamed":
        return (
            "Sheet renamed",
            (
                f"The {data.get('moved_from')} sheet was renamed to {location}. Its "
                "cells were compared with the renamed sheet."
            ),
            "No action needed if the new name is intended.",
        )
    if kind == "references_not_updated" and data.get("detail") == "uncertain":
        return (
            "Formula may not have been updated after cells moved",
            (
                f"{_upper_first(where)} still has the formula {after.get('formula')}. "
                "Cells around it moved, and if the cells it reads moved with them, "
                f"Excel would have changed it to {data.get('expected')}. The cells it "
                "reads still have the row labels they had, but they hold something "
                "else now, so it may still point to the old position."
            ),
            (
                f"Check that {after.get('formula')} reads the lines you expect; if not, "
                f"change it to {data.get('expected')}."
            ),
        )
    if kind == "references_not_updated":
        return (
            "Formula not updated after cells moved",
            (
                f"{_upper_first(where)} still has the formula {after.get('formula')}, "
                "but the cells it referred to have moved. Excel would have changed it "
                f"to {data.get('expected')}. As written, it now calculates from "
                "different cells than before. This happens when a file is "
                "edited by a script that moves cells without adjusting formulas."
            ),
            (
                f"Change the formula to {data.get('expected')}, or make the edit again "
                "in Excel, which adjusts formulas when cells move."
            ),
        )
    if kind == "lookup_columns_reordered":
        return (
            "Lookup reads columns that moved",
            (
                f"{_upper_first(where)} looks up {data.get('range')} by column position, "
                f"with the formula {after.get('formula')}. Columns inside that range were "
                "moved past each other, so the column it matches on or the one it returns "
                "now holds other data. Excel keeps the formula as it was after such a move, "
                "so its result is wrong without any error."
            ),
            (
                "Put the columns back in their order, or change the column number in the "
                "formula to the column it should return."
            ),
        )
    if kind == "range_narrowed":
        return (
            "Range narrowed",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. It now uses {data.get('narrowed_to')} instead "
                f"of {data.get('range')}, so it leaves out cells it used to include. A "
                "total that quietly drops cells is a common way to change a result."
            ),
            "Restore the full range, or confirm the cells left out should be excluded.",
        )
    if kind == "subtotal_counted_twice" and data.get("detail") == "single_input":
        return (
            "A sum repeats a single input",
            "The total includes both a cell and a SUM of that cell. The repeated amount may be intentional.",
            "Check whether the repeated amount belongs in the total.",
        )
    if kind in {"subtotal_counted_twice", "existing_subtotal_counted_twice"}:
        locations = data.get("subtotal_locations") or []
        many = len(locations) != 1
        listed = _first_few([split_sheet(item)[1] for item in locations])
        # The cells counted twice: all or part of what the subtotals add up.
        overlaps = list(dict.fromkeys(data.get("references") or []))
        cells = (
            f"{_first_few(overlaps)}, which {'they add' if many else 'it adds'} up too"
            if overlaps
            else f"the cells {'they add' if many else 'it adds'} up"
        )
        explanation = (
            f"{_upper_first(where)} adds up {data.get('range')}, which includes the "
            f"subtotal{'s' if many else ''} in {listed} as well as {cells}, so those "
            "amounts are counted twice."
        )
        if not data.get("range"):
            explanation = (
                f"{_upper_first(where)} counts {_first_few(overlaps)} twice across separate terms. "
                f"These are the cells summed in {listed}."
            )
        if data.get("detail") == "rounded":
            explanation += (
                (" Some of these subtotals round their sums" if many else f" {listed} rounds its sum")
                + ", so the amount counted twice can differ slightly from what those cells add up to."
            )
        if kind == "existing_subtotal_counted_twice":
            return (
                "Subtotal already counted twice",
                explanation + " The original workbook already did this.",
                "Check the total is meant to include the subtotal.",
            )
        return (
            "Subtotal counted twice",
            explanation + " The total is off by those amounts: higher if they add up to more than 0, lower if less.",
            "Leave the subtotal rows out of the range, or add up only the subtotals.",
        )
    if kind == "cell_counted_twice":
        cells = list(dict.fromkeys(data.get("references") or []))
        one = len(cells) == 1 and ":" not in cells[0]
        subtotals = data.get("subtotal_locations") or []
        shown = f"{_upper_first(where)} has the formula {after.get('formula')}"
        if subtotals:
            subtotal = split_sheet(subtotals[0])[1]
            return (
                "Subtotal and its cells both added",
                (
                    f"{shown}. It adds {subtotal} and also {_first_few(cells)}, which {subtotal} "
                    f"already adds up, so the result counts {'that amount' if one else 'those amounts'} twice."
                ),
                f"Add either {subtotal} or the cells it adds up, not both.",
            )
        return (
            "Cell counted twice",
            (
                f"{shown}. It adds {_first_few(cells)} twice, so the result is off by "
                f"{'that amount' if one else 'those amounts'}, unless {'it is' if one else 'they are'} "
                "meant to count double."
            ),
            "Add each cell once, or write the doubling out (2*cell) if it's meant.",
        )
    if kind == "total_misses_inserted":
        return (
            "Total leaves out inserted lines",
            (
                f"{_upper_first(where)} uses {data.get('range')}, but the cells inserted "
                f"at {data.get('inserted')}, between that range and the formula, hold "
                "values it doesn't include. A line added to a list without extending "
                "its total quietly drops out of the total."
            ),
            "Extend the range to include the inserted lines, or confirm they should be left out.",
        )
    if kind == "range_not_extended":
        return (
            "Range may leave out inserted cells",
            (
                f"{_upper_first(where)} uses {data.get('range')}, which ends next to the "
                f"cells inserted at {data.get('inserted')}. Those cells hold values the "
                "range doesn't include, so a total or lookup may be missing them."
            ),
            "Extend the range if the inserted cells should be included.",
        )
    if kind == "number_stored_as_text" and before.get("value_type") == "empty":
        return (
            "Number entered as text",
            (
                f"{_upper_first(where)} was empty. It now holds "
                f"{show(after.get('value'), after.get('value_type'))}, which looks like a "
                "number but is text, and formulas use it. SUM and most formulas skip "
                "text, so totals that depend on this cell leave it out without showing "
                "an error."
            ),
            "Enter it as a number, without quotes or text formatting.",
        )
    if kind == "number_stored_as_text":
        return (
            "Number replaced by text",
            (
                f"{_upper_first(where)} held the number "
                f"{show(before.get('value'), before.get('value_type'))}. It now holds "
                f"{show(after.get('value'), after.get('value_type'))}, which looks like a "
                "number but is text. SUM and most formulas skip text, so totals that "
                "depend on this cell change without showing an error."
            ),
            "Enter it as a number, without quotes or text formatting.",
        )
    if kind == "constant_added":
        constants = data.get("constants") or []
        listed = ", ".join(str(value) for value in constants)
        return (
            "Typed number added to a formula",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. It still uses the same cells, but now also "
                f"adds the typed number{'s' if len(constants) != 1 else ''} {listed}. A "
                "fixed adjustment like this is a common way to force a result."
            ),
            "Remove the typed number, or confirm the adjustment is intended.",
        )
    if kind == "same_change":
        count = data.get("count", 0)
        sheet, cells = split_sheet(location)
        example = split_sheet(data.get("example") or "")[1]
        change = f" ({data['change']})" if data.get("change") else ""
        if data.get("kind") == "formula_added":
            return (
                f"The same formula added in {count} cells",
                (
                    f"{count} formulas were added in {cells} on the {sheet} sheet, all "
                    f"following the same pattern. For example, {example} has "
                    f"{after.get('formula')}. Each is still listed in the full results."
                ),
                "Check one of them, and that the new formulas are intended.",
            )
        return (
            f"The same change in {count} cells",
            (
                f"{count} formulas in {cells} on the {sheet} sheet changed the same "
                f"way{change}. For example, {example} changed from "
                f"{before.get('formula')} to {after.get('formula')}. Each is still "
                "listed in the full results."
            ),
            "Check one of them, and confirm the change is right for all of them.",
        )
    if kind == "partially_applied":
        sheet, cells = split_sheet(location)
        count, unchanged = data.get("count", 0), data.get("unchanged", 0)
        example = split_sheet(data.get("example") or "")[1]
        return (
            "Change applied to only part of a block",
            (
                f"{count} formulas in {data.get('range')} on the {sheet} sheet changed "
                f"the same way: for example, {example} changed from "
                f"{before.get('formula')} to {after.get('formula')}. "
                f"{unchanged} formula{'s' if unchanged != 1 else ''} next to them in "
                f"{cells}, which followed the same pattern, didn't change. A change "
                "applied to only part of a block usually means some rows or columns "
                "were missed."
            ),
            f"Apply the same change to {cells}, or confirm they should stay as they are.",
        )
    if kind == "inconsistent_with_neighbours":
        references = data.get("references") or []
        constants = data.get("constants") or []
        typed = ""
        if references:
            typed = (
                f" It has the typed number{'s' if len(constants) != 1 else ''} "
                f"{', '.join(str(value) for value in constants)} where they use "
                f"{', '.join(references)}, so it won't follow that input."
            )
        cells = data.get("locations") or []
        if len(cells) > 1:
            shown = [split_sheet(cell)[1] for cell in cells[:5]]
            listed = ", ".join(shown) + (f" and {len(cells) - 5} more" if len(cells) > 5 else "")
            first = split_sheet(cells[0])[1]
            return (
                f"{len(cells)} formulas differ from their neighbours",
                (
                    f"{len(cells)} cells on the {data.get('sheet')} sheet ({listed}) break the "
                    f"pattern of their neighbours the same way: {first} has the formula "
                    f"{after.get('formula')}, but its neighbours {data.get('range')} follow a "
                    f"pattern that would read {data.get('expected')} there.{typed} A cell that "
                    "breaks the pattern of its row or column is a common slip when a model is "
                    "extended; the same break in many places may be on purpose."
                ),
                "Change them to follow their neighbours, or confirm they should differ.",
            )
        return (
            "Formula differs from its neighbours",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}, but its "
                f"neighbours {data.get('range')} follow a pattern that would read "
                f"{data.get('expected')} here.{typed} A cell that breaks the pattern of "
                "its row or column is a common slip when a model is extended."
            ),
            (
                f"Change it to {data.get('expected')}, or confirm it should differ from "
                "its neighbours."
            ),
        )
    if kind == "error_hidden":
        clauses = []
        for function, fallback in data.get("hidden") or []:
            # IFERROR(x,) shows 0; IFERROR(x,"") an empty cell.
            shown = "0" if fallback == "" else "an empty cell" if fallback == '""' else fallback
            if function == "XLOOKUP":
                clauses.append(
                    f"XLOOKUP now returns {shown} when it finds no match, instead of #N/A"
                )
            elif function == "IFNA":
                clauses.append(f"IFNA(..., {fallback}) now shows {shown} instead of #N/A")
            else:
                clauses.append(f"IFERROR(..., {fallback}) now shows {shown} instead of any error")
        return (
            "Error hidden",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. {_upper_first(' and '.join(clauses))}, so a "
                "missing key, a broken input or a division by zero would look like a "
                "real result."
            ),
            "Remove it and fix what causes the error, or confirm the replacement value is intended.",
        )
    if kind == "lookup_made_approximate":
        clauses = []
        for function, was, now in data.get("lookups") or []:
            was_text = was or "omitted"
            now_text = now or "omitted"
            clauses.append(
                f"{function}'s match type changed from {was_text} (exact) to "
                f"{now_text} (approximate)"
            )
        return (
            "Lookup changed to an approximate match",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. {_upper_first(' and '.join(clauses))}: when "
                "the key isn't there it returns the nearest value instead of an error, "
                "and it gives wrong results unless the data is sorted."
            ),
            "Restore the exact match, or confirm the data is sorted and an approximate match is intended.",
        )
    if kind == "limit_added":
        limits = data.get("limits") or []
        clauses = " and ".join(
            f"{function}(..., {number}) keeps it from going "
            f"{'below' if function == 'MAX' else 'above'} {number}"
            for function, number in limits
        )
        return (
            "Limit added to a formula",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. It still uses the same cells, but now "
                f"{clauses}, whatever its inputs are. A fixed floor or cap like this "
                "is a common way to force a result."
            ),
            "Remove the limit, or confirm it is intended.",
        )
    if kind == "reference_replaced":
        constants = data.get("constants") or []
        references = data.get("references") or []
        listed = ", ".join(str(value) for value in constants)
        return (
            "Cell reference replaced by a typed number",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. It no longer uses {', '.join(references)}, and "
                f"now has the typed number{'s' if len(constants) != 1 else ''} {listed} "
                "instead. A fixed number doesn't change when the input it replaced "
                "does, a common way to force a result."
            ),
            "Put the reference back, or confirm the fixed number is intended.",
        )
    if kind == "lookup_key_changed":
        label = data.get("header") or ""
        key = (data.get("constants") or [""])[0]
        return (
            "Lookup key changed away from the row's label",
            (
                f"{_upper_first(where)}, labelled {label}, changed from "
                f"{before.get('formula')} to {after.get('formula')}. Its "
                f"{data.get('function')} now looks up {key} instead of {label}, so the "
                f"row labelled {label} shows {key}'s value."
            ),
            f"Look up {label} again, or relabel the row if it should show {key}.",
        )
    if kind == "input_rescaled":
        factor = data.get("detail") or "x1000"
        how = {
            "x1000": "1,000 times what it was",
            "/1000": "a thousandth of what it was",
            "x100": "100 times what it was",
            "/100": "a hundredth of what it was",
        }[factor]
        changed = (
            f"{_upper_first(where)} changed from "
            f"{show(before.get('value'), before.get('value_type'))} to "
            f"{show(after.get('value'), after.get('value_type'))}, {how}"
        )
        if data.get("block"):
            return (
                "Typed numbers rescaled",
                (
                    f"{changed}, as did the typed numbers next to it: the block may have "
                    "been converted to other units on purpose. Formulas that use these "
                    "cells now calculate with the new scale."
                ),
                "Confirm the whole block is meant to be in the new units.",
            )
        return (
            "Typed number in other units" if "1000" in factor else "Rate typed in other units",
            (
                f"{changed}, and formulas use it. A number typed in other units "
                "(thousands instead of units, 25 instead of 25%) scales every result "
                "that depends on it."
            ),
            "Check its units, and type it the way the cells around it are typed.",
        )
    if kind == "reads_empty_cells":
        news = data.get("references") or []
        olds = data.get("instead_of") or []
        values = data.get("previous_values") or []
        if len(news) == 1:
            value = values[0] if values else None
            shown = f" ({show(value.get('value'), value.get('value_type'))})" if value else ""
            reads = f"It now reads {news[0]}, which is empty, where it read {olds[0]}{shown}."
        else:
            reads = (
                f"It now reads {', '.join(news)}, which are empty, where it read "
                f"{', '.join(olds)}."
            )
        return (
            "Formula now reads an empty cell" if len(news) == 1 else "Formula now reads empty cells",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. {reads} An empty cell counts as 0, so the "
                "result changed though no input did. Dropped $ signs often do this "
                "when a formula is copied along a row or down a column."
            ),
            f"Point it back at {', '.join(olds)}, or fill in {', '.join(news)}.",
        )
    if kind == "reference_repointed":
        news = data.get("references") or []
        olds = data.get("instead_of") or []
        labels = data.get("labels") or [None] * len(news)
        previous = data.get("previous_labels") or [None] * len(olds)

        def named(references, names):
            return ", ".join(
                f"{reference} ({name})" if name else reference
                for reference, name in zip(references, names, strict=False)
            )

        return (
            "Formula reads a different cell",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}. It now reads {named(news, labels)} where it read "
                f"{named(olds, previous)}. Fixing a wrong reference looks the same as "
                "breaking a right one, so this needs a look."
            ),
            f"Check that {', '.join(news)} is what it should read.",
        )
    if kind == "sign_flipped":
        terms = data.get("references") or []
        now = data.get("detail") or "subtracted"
        was = "added" if now == "subtracted" else "subtracted"
        listed = ", ".join(terms)
        return (
            "Sign flipped in a formula",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}: {listed} is now {now} where it was {was}. "
                "The rest of the formula is unchanged. Correcting a wrong sign looks "
                "the same as breaking a right one, so this needs a look."
            ),
            f"Check that {listed} should be {now}.",
        )
    if kind in {"formula_replaced", "formula_removed"} and data.get("detail") == "moved":
        target = (data.get("references") or [""])[0]
        now = (
            "is now empty" if kind == "formula_removed"
            else f"now holds {show(after.get('value'), after.get('value_type'))}"
        )
        if data.get("header"):
            there = f'beside the same label "{data["header"]}"'
        else:
            there = "further along the same row, in a column added since the original"
        return (
            "Formula moved and changed",
            (
                f"{_upper_first(where)} had the formula {before.get('formula')} and {now}. "
                f"{_upper_first(place(target))}, {there}, has {data.get('moved_formula')}: "
                "the same formula, adjusted to its new place. It looks moved, not deleted, "
                "but moving a formula looks the same as deleting it and writing a similar "
                "one elsewhere, so this needs a look."
            ),
            f"Check that {split_sheet(target)[1]} is where this formula belongs now.",
        )
    if (
        kind == "formula_replaced"
        and after.get("value_type") == "text"
        and str(after.get("value")).startswith("=")
    ):
        return (
            "Formula turned into text",
            (
                f"{_upper_first(where)} had the formula {before.get('formula')}. It now "
                f"holds {show(after.get('value'), 'text')}, which reads like a formula "
                "but is plain text: Excel shows it instead of calculating it, and "
                "formulas that use this cell get text instead of a number."
            ),
            (
                "Enter it again as a formula: set the cell's format to General, then "
                "confirm the formula."
            ),
        )
    if kind == "formula_relocated":
        return (
            "Final period changed",
            f"The formula previously in {location} now follows the same pattern in {data['references'][0]}.",
            "Check that the calculation belongs in the new final period.",
        )
    if kind == "formula_replaced":
        return (
            "Formula replaced by a typed value",
            (
                f"{_upper_first(where)} used to calculate its value with "
                f"{before.get('formula')}. It now holds the fixed value "
                f"{show(after.get('value'), after.get('value_type'))}, so it won't "
                "update when its inputs change, even if the number looks right today."
            ),
            (
                "Put the formula back, or confirm with the workbook's owner that a fixed "
                "value is intended."
            ),
        )
    if kind == "formula_deleted":
        return (
            "Formula deleted with its row or column",
            (
                f"{_upper_first(where)} had the formula {before.get('formula')} and was "
                "removed when its row or column was deleted. Formulas that used it would "
                "now show #REF!, and are reported if so."
            ),
            "Check the rows or columns were meant to be deleted.",
        )
    if kind == "formula_removed":
        return (
            "Formula deleted",
            (
                f"{_upper_first(where)} had the formula {before.get('formula')}. "
                "It is now empty."
            ),
            "Put the formula back, or confirm the deletion was intended.",
        )
    if kind == "ranges_misaligned":
        where = _copies(where, location, data, "are built the same way")
        function, other, how = data.get("function"), (data.get("references") or [""])[0], data.get("detail")
        direction, header, count = data.get("direction"), data.get("header"), data.get("count") or 1
        across = direction in {"left", "right"}
        span = f"{'one' if count == 1 else count} {'column' if across else 'row'}{'' if count == 1 else 's'}"
        if function == "INDEX/MATCH":
            role = (
                f"INDEX returns from {data.get('range')} the position MATCH finds in {other}"
            )
            # The value INDEX returns lies the other way from the cell MATCH finds.
            side = _SIDES[_OPPOSITE.get(direction, "below")]
            pairing = (
                f"The value it returns is {span} {side} the matching "
                f"{header if header else 'cell'}."
            )
        elif function == "XLOOKUP":
            line = "column" if across else "row"
            role = f"XLOOKUP finds the key in {data.get('range')} and returns the value on the same {line} of {other}"
            pairing = (
                f"Each {header if header else 'value'} it returns is {span} "
                f"{_SIDES[direction or 'below']} the key it matched."
            )
        elif function == "FILTER":
            line = "column" if across else "row"
            role = f"FILTER keeps the {line}s of {data.get('range')} where its test on {other} is true"
            pairing = (
                f"Each {line} is kept or left out by the {header if header else 'cell'} "
                f"{span} {_SIDES[direction or 'below']} it."
            )
        else:
            role = f"{function} pairs {data.get('range')} with {other} cell by cell"
            pairing = (
                f"Each value is matched with {f'the {header}' if header else 'its criteria'} "
                f"{span} {_SIDES[direction or 'above']} it."
            )
        return (
            f"{function} ranges don't line up",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}. {role}, but "
                f"the two {how}. {pairing} Check whether that offset is intentional."
            ),
            (
                "If it isn't intentional, make the ranges start and end on the same rows "
                "(or columns)."
            ),
        )
    if kind == "number_in_formula":
        numbers = data.get("constants") or []
        many = len(numbers) != 1
        return (
            "Typed number in a formula",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}, with the "
                f"typed number{'s' if many else ''} {', '.join(numbers)} next to cell "
                f"references. An assumption typed into a formula is easy to miss and isn't "
                "updated when the inputs are."
            ),
            f"Put {'these numbers' if many else 'the number'} in an input cell and refer to it, or confirm {'they are' if many else 'it is'} fixed.",
        )
    if kind == "spill_blocked":
        return (
            "Dynamic array blocked (#SPILL!)",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}, whose results "
                "need more cells than are free: other cells are in the way, so it shows "
                "#SPILL! instead of its results."
            ),
            "Clear the cells below or beside it, or move the formula.",
        )
    if kind == "circular_reference":
        cells = data.get("locations") or [location]
        sheets = {split_sheet(cell)[0] for cell in cells}
        shown = [split_sheet(cell)[1] if len(sheets) == 1 else cell for cell in cells[:5]]
        listed = ", ".join(shown) + (f" and {len(cells) - 5} more" if len(cells) > 5 else "")
        if len(cells) == 1:
            title = "Formula uses its own result"
            explanation = (
                f"{_upper_first(where)} has the formula {after.get('formula')}, which uses the "
                "cell's own result."
            )
        elif data.get("own_result"):
            title = f"{len(cells)} formulas use their own result"
            explanation = (
                f"{len(cells)} formulas on the {data.get('sheet')} sheet each use their own "
                f"result ({listed}), as {split_sheet(cells[0])[1]} does with "
                f"{after.get('formula')}."
            )
        elif (data.get("repeats") or 1) > 1:
            repeats = data["repeats"]
            size = len(cells) // repeats
            loops = [cells[i : i + size] for i in range(0, len(cells), size)]

            def named(loop):
                refs = [split_sheet(cell)[1] for cell in loop]
                return " and ".join(refs) if len(refs) == 2 else ", ".join(refs[:-1]) + " and " + refs[-1]

            more = f" and {repeats - 3} more" if repeats > 3 else ""
            others = ", ".join(named(loop) for loop in loops[1:3])
            title = "Circular reference"
            explanation = (
                f"The same loop repeats {repeats} times on the {data.get('sheet')} sheet: "
                f"{named(loops[0])} depend on each other, as do {others}{more}. Each result "
                "needs the others first."
            )
        else:
            title = "Circular reference"
            on = f" on the {sheets.pop()} sheet" if len(sheets) == 1 else ""
            explanation = (
                f"{len(cells)} cells{on} depend on each other in a loop ({listed}): each "
                "result needs the others first."
            )
        # Whether the loop runs only through IF results and whether iterative
        # calculation is on are independent: each is said when it applies.
        through_if, iterative = data.get("through_if"), data.get("iterative")
        if through_if:
            explanation += (
                " The loop runs only through the results of IF functions, so it matters only "
                "when the conditions pick those results."
            )
        if iterative:
            explanation += (
                " Iterative calculation is on in this workbook, so the loop may be deliberate "
                "(interest on an average balance, for example): Excel repeats the calculation up "
                "to its iteration limit, and the results may not settle."
            )
            if through_if:
                return (
                    title,
                    explanation,
                    (
                        "Check whether the conditions can pick those results together; if they "
                        "can, check the loop is intended and its results settle."
                    ),
                )
            return title, explanation, "Check the loop is intended and its results settle."
        if through_if:
            return (
                title,
                explanation + " Excel still reports a circular reference, because it counts "
                "every reference a formula contains.",
                (
                    "Check whether the conditions can pick those results together; if they can, "
                    "point the reference that closes the loop at an input instead."
                ),
            )
        return (
            title,
            explanation + f" Excel can't calculate {'it' if len(cells) == 1 else 'them'}: it warns "
            "about a circular reference and shows 0 or an old result until the loop is broken.",
            "Find the reference that closes the loop and point it at an input instead.",
        )
    if kind == "result_not_saved":
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        count = len(cells)
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        shown = (
            f"{_upper_first(where)} has the formula {after.get('formula')} but no saved result"
            if count == 1
            else f"{count} formulas on the {data.get('sheet')} sheet have no saved result ({listed})"
        )
        return (
            "Formula without a saved result" if count == 1 else f"{count} formulas without saved results",
            (
                f"{shown}. The file was probably written by a script or tool that doesn't "
                "calculate: Excel calculates them when it opens the file, but previews, other "
                "apps and code that read the file see them as empty."
            ),
            "Recalculate and save a copy in Excel or LibreOffice Calc to store the results.",
        )
    if kind == "error_shown" and data.get("detail") == "non_excel_error":
        return (
            "Unrecognized error text",
            "Another program appears to have saved this workbook with error text that Excel does not use.",
            "Open the workbook in Excel and recalculate it before checking again.",
        )
    if kind == "error_shown":
        error = after.get("value")
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        count = len(cells)
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        causes = data.get("causes") or {}
        start = split_sheet(location)[1]
        if count == 1:
            if causes.get("pasted"):
                shown = f"{_upper_first(where)} holds {error} as a typed or pasted value, with no formula"
            else:
                shown = (
                    f"{_upper_first(where)} shows {error}"
                    + (f" (formula {after.get('formula')})" if after.get("formula") else "")
                    + (": it refers to deleted cells" if causes.get("lost_reference") else "")
                    + (": it uses a cell that shows an error" if causes.get("carried") else "")
                )
        else:
            shown = f"{count} cells on the {data.get('sheet')} sheet show {error} ({listed})"
            parts = []
            if causes.get("carried"):
                n = causes["carried"]
                parts.append("all of them use cells that show an error" if n == count
                             else f"{n} of them use cells that show an error")
            if causes.get("lost_reference"):
                parts.append(f"{causes['lost_reference']} refer to deleted cells")
            if causes.get("pasted"):
                parts.append(f"{causes['pasted']} hold the error as a typed or pasted value, with no formula")
            if parts:
                shown += ". " + _upper_first("; ".join(parts))
        if count > 1 and causes.get("carried") and causes["carried"] < count:
            fix = f"Start with {start}, then the cells that use it."
        elif causes.get("pasted") == count:
            fix = "Put back the formula or the value " + ("this cell" if count == 1 else "these cells") + " should hold."
        else:
            fix = None
        if error == "#N/A":
            return (
                f"{error} error" if count == 1 else f"{count} {error} errors",
                (
                    f"{shown}. #N/A usually means a lookup found nothing: fine when that's "
                    "expected, but formulas that use these cells show #N/A too."
                ),
                fix or "Check the lookups should find nothing here, or wrap them in IFNA with a clear value.",
            )
        return (
            f"{error} error" if count == 1 else f"{count} {error} errors",
            (
                f"{shown}. Formulas that use {'this cell' if count == 1 else 'these cells'} "
                "show an error too, or skip them."
            ),
            fix or "Fix the formula or the cells it refers to.",
        )
    if kind == "number_typed_in_many_formulas":
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        listed = ", ".join(cells[:5]) + (f" and {len(cells) - 5} more" if len(cells) > 5 else "")
        number = (data.get("constants") or [""])[0]
        return (
            "Number typed into many formulas",
            (
                f"On the {data.get('sheet')} sheet, the number {number} is typed into "
                f"{len(cells)} formulas, built {data.get('shapes')} different ways ({listed}). It "
                "may be a fixed constant. If it's an assumption, such as a rate, changing it "
                "means finding every copy, and a copy that's missed keeps the old value without "
                "an error."
            ),
            (
                f"If {number} is an assumption, put it in one input cell and refer to that cell; "
                "if it's a fixed constant, nothing needs to change."
            ),
        )
    if kind == "total_leaves_out_above":
        cells = [split_sheet(item)[1] for item in data.get("references") or []]
        values = data.get("constants") or []
        many = len(cells) != 1
        left = f"{cells[0]}:{cells[-1]}" if many else cells[0]
        holds = (
            f"{left}, right above it, hold {' and '.join(values)} and aren't included"
            if many
            else f"{left}, right above it, holds {values[0]} and isn't included"
        )
        last = cells[-1] if cells else ""
        return (
            "Total leaves out the numbers above it",
            (
                f"{_upper_first(where)} adds up {data.get('range')}, but {holds}. Excel doesn't "
                "extend a total's range to a row added right above the total."
            ),
            f"If {left} belong{'' if many else 's'} in the total, extend the range to {last}.",
        )
    if kind == "deleted_reference_hidden":
        where = _copies(where, location, data, "are built the same way")
        return (
            "Formula refers to deleted cells",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}, which refers to "
                "#REF!: a cell, range or sheet it used was deleted. It shows no error, because "
                "IFERROR, an ISERROR or ISNUMBER test, or an IF branch not taken keeps the error "
                "out of the result, so the result leaves out whatever that reference pointed to."
            ),
            (
                "Find what the formula used to refer to (an earlier version, or the same formula "
                "in a neighbouring cell) and point it there, or remove that part of the formula."
            ),
        )
    if kind == "lookup_on_unsorted_data":
        where = _copies(where, location, data, "look up the same data this way")
        function, order = data.get("function"), data.get("detail")
        first, second = [split_sheet(item)[1] for item in (data.get("references") or ["", ""])[:2]]
        others = [split_sheet(item)[1] for item in data.get("others") or []]
        compared = {"number": "numbers", "text": "text values", "boolean": "TRUE/FALSE values"}
        if data.get("lookup_class") == "mixed":
            if data.get("key_type") is None:
                what = (
                    "Its keys mix types out of Excel's order (numbers, then text, then "
                    f"TRUE/FALSE; {first} comes before {second}), and the formula doesn't "
                    "show the type of the value it looks up, so which keys it compares "
                    "can't be told."
                )
            else:
                listed = ", ".join(others[:5]) + (f" and {len(others) - 5} more" if len(others) > 5 else "")
                many = len(others) != 1
                types = data.get("other_types") or []
                named = {"number": "number", "text": "text", "boolean": "TRUE/FALSE"}
                kind = f"{named[types[0]]} " if len(types) == 1 else ""
                cells = f"{len(others)} {kind}cell{'s' if many else ''}"
                if not kind:
                    cells += " of other types"
                what = (
                    f"Its {compared[data['key_type']]} are in order, with {cells} ({listed}) "
                    "among them"
                    + (" that look like numbers but are text" if data.get("numbers_as_text") else "")
                    + ". An approximate lookup usually skips keys of another type than the "
                    "value it looks up, so those cells are usually never matched."
                )
            return (
                "Approximate lookup range mixes types",
                (
                    f"{_upper_first(where)} has the formula {after.get('formula')}. This "
                    f"{function} matches approximately, which expects {data.get('range')} sorted "
                    f"in {order} order. {what}"
                ),
                (
                    "If those cells are meant to be found, give them the same type as the "
                    "rest (numbers stored as text: convert them to numbers); if not, leave "
                    "them out of the range. Or use an exact match (FALSE or 0 as the last "
                    "argument)."
                ),
            )
        if data.get("header") is not None and len(others) > 1:
            span = f"{others[0]}:{others[-1]}"
            return (
                "Approximate lookup range includes text above its values",
                (
                    f"{_upper_first(where)} has the formula {after.get('formula')}. This "
                    f"{function} matches approximately, which expects {data.get('range')} sorted "
                    f"in {order} order. Its values are in order except {len(others)} text cells "
                    f"above them ({span}, \"{data['header']}\" first): Excel sorts text after "
                    "numbers, so the range isn't in the order Excel expects. The lookup usually "
                    "still finds the right row, but that isn't guaranteed while the text is in "
                    "the range."
                ),
                (
                    f"Start the range below {others[-1]}, or use an exact match "
                    "(FALSE or 0 as the last argument)."
                ),
            )
        if data.get("header") is not None:
            return (
                "Approximate lookup range includes a heading",
                (
                    f"{_upper_first(where)} has the formula {after.get('formula')}. This "
                    f"{function} matches approximately, which expects {data.get('range')} sorted "
                    f"in {order} order. Its values are in order except the heading "
                    f"\"{data['header']}\" in {first}, above them: Excel sorts text after "
                    "numbers, so the range isn't in the order Excel expects. The lookup usually "
                    "still finds the right row, but that isn't guaranteed while the heading is "
                    "in the range."
                ),
                (
                    f"Start the range at {second}, below the heading, or use an exact match "
                    "(FALSE or 0 as the last argument)."
                ),
            )
        return (
            "Approximate lookup on unsorted data",
            (
                f"{_upper_first(where)} has the formula {after.get('formula')}. This "
                f"{function} matches approximately, which only works when "
                f"{data.get('range')} is sorted in {order} order, and it isn't ({first} "
                f"comes before {second}). It can return a value from the wrong row "
                "without any error."
            ),
            (
                "Use an exact match (FALSE or 0 as the last argument), or sort the data "
                "if a nearest match is intended, as for rate brackets."
            ),
        )
    if kind == "numbers_stored_as_text":
        cells = [split_sheet(item)[1] for item in data.get("locations") or []]
        listed = ", ".join(cells[:5]) + (f" and {len(cells) - 5} more" if len(cells) > 5 else "")
        many = len(cells) != 1
        return (
            "Numbers stored as text",
            (
                f"On the {split_sheet(location)[0]} sheet, "
                f"{listed} {'hold' if many else 'holds'} text that looks like a number, in a "
                "column of numbers. SUM and most formulas skip text, so "
                f"{'these amounts are' if many else 'this amount is'} left out without an error."
            ),
            f"Convert {'them' if many else 'it'} to numbers.",
        )
    if kind == "whole_line_in_array":
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        count = len(cells)
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        ranges = data.get("references") or []
        shown = ", ".join(ranges[:3]) + (f" and {len(ranges) - 3} more" if len(ranges) > 3 else "")
        who = (
            f"{_upper_first(where)} calculates over {shown} in SUMPRODUCT or an array formula"
            if count == 1
            else f"{count} formulas on the {data.get('sheet')} sheet calculate over whole columns "
            f"or rows ({shown}) in SUMPRODUCT or array formulas ({listed})"
        )
        return (
            "Whole columns in an array calculation",
            (
                f"{who}. Excel works through every row of a whole column, over a million, each "
                "time it recalculates, which makes the workbook slow."
            ),
            "Limit the ranges to the rows with data, or use a table or SUMIFS.",
        )
    if kind == "recent_function":
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        count = len(cells)
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        functions = data.get("references") or []
        names = functions[0] if len(functions) == 1 else ", ".join(functions[:-1]) + " and " + functions[-1]
        version = data.get("version")
        verb = "need" if len(functions) != 1 else "needs"
        needs = f"{verb} Microsoft 365" if version == "Microsoft 365" else f"{verb} {version} or Microsoft 365"
        who = (
            f"{_upper_first(where)} uses {names} ({after.get('formula')})"
            if count == 1
            else f"{count} formulas on the {data.get('sheet')} sheet use {names} ({listed})"
        )
        return (
            "Functions older Excel doesn't have",
            (
                f"{who}, which {needs}. In older versions of Excel "
                f"{'these formulas show' if count != 1 else 'this formula shows'} #NAME? instead of a result."
            ),
            "Check everyone who opens the workbook has a recent Excel, or use older functions.",
        )
    if kind == "date_typed_as_text":
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        count = len(cells)
        dates = data.get("references") or []
        us, other = _date_readings(dates[0])
        if count == 1 and len(dates) == 1:
            shown = (
                f"{_upper_first(where)} has the formula {after.get('formula')}, with the date typed "
                f'as text "{dates[0]}"'
            )
            reading = f"it is {us} in the United States and {other} in most other countries"
        else:
            listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
            quoted = [f'"{d}"' for d in dates]
            typed = ", ".join(quoted[:2]) + (f" and {len(quoted) - 2} more" if len(quoted) > 2 else "")
            if count == 1:
                shown = f"{_upper_first(where)} has the formula {after.get('formula')}, with dates typed as text: {typed}"
            else:
                shown = f"{count} formulas on the {data.get('sheet')} sheet ({listed}) have dates typed as text: {typed}"
            reading = f'"{dates[0]}" is {us} in the United States and {other} in most other countries'
        return (
            "Date typed as text" if count == 1 else f"{count} formulas with dates typed as text",
            (
                f"{shown}. Excel reads such text by the computer's regional settings: {reading}, "
                "so the result depends on who opens the workbook."
            ),
            "Use DATE(year, month, day), or a cell holding the date, instead.",
        )
    if kind == "sheet_name_in_text":
        cells = [split_sheet(item)[1] for item in data.get("locations") or [location]]
        count = len(cells)
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        named = data.get("references") or []
        sheets = named[0] if len(named) == 1 else ", ".join(named[:-1]) + " and " + named[-1]
        noun = f"the {sheets} sheet{'s' if len(named) != 1 else ''}"
        who = (
            f"{_upper_first(where)} reads {noun} through INDIRECT, with the sheet's name typed as "
            f"text ({after.get('formula')})"
            if count == 1
            else f"{count} formulas on the {data.get('sheet')} sheet read {noun} through INDIRECT, "
            f"with the sheet's name typed as text ({listed})"
        )
        return (
            "Sheet name typed in INDIRECT",
            (
                f"{who}. Renaming a sheet updates ordinary references but not text, so "
                f"{'these formulas' if count != 1 else 'this formula'} would show #REF! with no warning."
            ),
            "Refer to the sheet directly where you can, or keep its name in one cell the formulas read.",
        )
    if kind == "volatile_function":
        function = data.get("function")
        cells = [split_sheet(item)[1] for item in data.get("locations") or []]
        count = len(cells)
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        why = (
            "changes every time the workbook recalculates, so the saved results depend on when it was opened"
            if function in {"NOW", "TODAY", "RAND", "RANDBETWEEN"}
            else "makes Excel recalculate on every change and hides which cells a formula uses"
        )
        return (
            f"Volatile function {function}",
            (
                f"{count} formula{'s' if count != 1 else ''} on the {data.get('sheet')} sheet "
                f"use{'' if count != 1 else 's'} {function} ({listed}). {function} {why}."
            ),
            (
                "Use INDEX or a direct reference instead."
                if function in {"INDIRECT", "OFFSET"}
                else "Put it in one input cell that other formulas refer to, or type the value."
            ),
        )
    if kind == "new_error":
        return (
            f"New {after.get('value')} error",
            f"{_upper_first(where)} now shows {after.get('value')}"
            + (f" (formula {after.get('formula')})" if after.get("formula") else "")
            + ". It didn't before the edit.",
            "Fix the formula or the cells it refers to.",
        )
    if kind in {"missing_sheet", "existing_missing_sheet"}:
        sheet = data.get("sheet")
        uses = (
            f"{_upper_first(where)} has the formula {after.get('formula')}, which uses "
            f"the {sheet} sheet."
        )
        if kind == "existing_missing_sheet":
            return (
                "Formula refers to a missing sheet",
                (
                    f"{uses} The workbook has no sheet called {sheet}, and didn't before "
                    "the edit either, so the edit didn't cause it."
                ),
                "No action needed for this check; fix the formula if it should use another sheet.",
            )
        if data.get("renamed_to"):
            cause = (
                f"That sheet was renamed to {data['renamed_to']} without updating this formula."
            )
        elif data.get("deleted"):
            cause = "That sheet was deleted."
        else:
            cause = f"The workbook has no sheet called {sheet}."
        if after.get("value_type") in {"number", "text", "bool", "date"}:
            result = (
                f" Its saved result, {show(after.get('value'), after.get('value_type'))}, is "
                "left over from before, and Excel will show #REF! when it recalculates."
            )
        else:
            result = " Excel will show #REF! when it recalculates."
        return (
            "Formula refers to a deleted sheet"
            if data.get("deleted")
            else "Formula refers to a missing sheet",
            f"{uses} {cause}{result}",
            f"Restore the {sheet} sheet, or point the formula at the cells it should use.",
        )
    if kind == "existing_error":
        was = before.get("value")
        already = (
            "It already did before the edit"
            if was in (None, after.get("value"))
            else f"It showed {was} before the edit"
        )
        return (
            f"Existing {after.get('value')} error",
            (
                f"{_upper_first(where)} shows {after.get('value')}. {already}, so "
                "the edit didn't cause it."
            ),
            "No action needed for this check; fix it if the error isn't intended.",
        )
    if kind == "formula_changed":
        return (
            "Formula changed",
            (
                f"{_upper_first(where)} changed from {before.get('formula')} to "
                f"{after.get('formula')}."
            ),
            _formula_changed_next_step(before.get("formula"), after.get("formula")),
        )
    if kind == "formula_added":
        return (
            "Formula added",
            f"{_upper_first(where)} now has the formula {after.get('formula')}.",
            "Check the new formula is intended.",
        )
    if kind == "value_changed":
        what = "calculated value" if after.get("formula") else "value"
        type_note = ""
        if before.get("value_type") not in (None, "empty") and after.get(
            "value_type"
        ) not in (None, "empty", before.get("value_type")):
            type_note = (
                f" It also changed from a {before['value_type']} to a "
                f"{after['value_type']}, which formulas may treat differently."
            )
        return (
            "Value changed",
            (
                f"The {what} in {where} changed from "
                f"{show(before.get('value'), before.get('value_type'))} to "
                f"{show(after.get('value'), after.get('value_type'))}.{type_note}"
            ),
            "Check the change is intended.",
        )
    if kind == "not_calculated":
        count = data.get("count", 1)
        return (
            "Formulas without calculated results",
            (
                f"{count} formula{'s have' if count != 1 else ' has'} no saved result, "
                "which happens when a file is saved by a script instead of Excel. "
                "Without results, Attestory can't check them for errors or test rules "
                "on them."
            ),
            "Recalculate and save a copy in Excel or LibreOffice Calc, then check again.",
        )
    if kind == "not_calculated_untouched":
        count = data.get("count", 1)
        return (
            "Formulas without results, not affected by the edit",
            (
                f"{count} formula{'s have' if count != 1 else ' has'} no saved result, "
                "which happens when a file is saved by a script instead of Excel. "
                f"{'They and the cells they use are' if count != 1 else 'It and the cells it uses are'} "
                "unchanged since the original, so the edit can't have given "
                f"{'them' if count != 1 else 'it'} a new error."
            ),
            "Nothing to do. To see their results, open the workbook in Excel or LibreOffice and save it.",
        )
    if kind == "rule_failed":
        return (
            "Rule not met",
            f"{data.get('rule_label')}: {data.get('reason')}",
            "Fix the workbook, or update the rule if the requirement has changed.",
        )
    if kind == "rule_not_checked":
        return (
            "Rule couldn't be checked",
            f"{data.get('rule_label')}: {data.get('reason')}",
            "Fix the rule or the workbook so the rule can run.",
        )
    if kind == "request_done_wrong":
        return (
            "Request done wrong",
            (
                f"Request {data.get('request')} in the change list "
                f"(\"{data.get('request_text')}\") was edited, but its check "
                f"doesn't pass: {data.get('reason')}"
            ),
            "Fix the cells, or correct the request in the change list if it was wrong.",
        )
    if kind == "request_not_done":
        note = data.get("note")
        return (
            "Request not done",
            (
                f"Request {data.get('request')} in the change list "
                f"(\"{data.get('request_text')}\") covers {location}, but none of "
                "those cells was edited."
                + (f" The editor's note: {_sentence(note)}" if note else "")
            ),
            "Make the change, or check that leaving it out is intended.",
        )
    if kind == "edit_not_requested":
        count = data.get("count", 1)
        cells = data.get("locations") or [location]
        listed = ", ".join(cells[:5]) + (f" and {count - 5} more" if count > 5 else "")
        return (
            "Edits nobody asked for" if count != 1 else "Edit nobody asked for",
            (
                f"{count} {'cells were' if count != 1 else 'cell was'} edited without "
                f"being covered by any new request in the change list: {listed}."
            ),
            "Check these edits are intended, and add them to the change list if they are.",
        )
    if kind == "change_list_removed":
        count = data.get("count", 0)
        return (
            "Change list removed",
            (
                f"The original had a change list on the {location} sheet "
                f"({count} request{'s' if count != 1 else ''}), but the edited "
                "workbook has none, so the edits can't be checked against what "
                "was asked."
            ),
            "Restore the change list sheet, or check the edits by hand.",
        )
    if kind == "change_list_unreadable":
        return (
            "Change list couldn't be read",
            str(data.get("reason", "")),
            "Fix the change list sheet so it follows the format in docs/CHANGE_LIST.md.",
        )
    if kind == "no_baseline":
        return (
            "No original to compare with",
            (
                "Attestory doesn't have the workbook as it was before the edit, so it "
                "can't tell what changed. It still checked the edited file for errors "
                "and rules."
            ),
            "Check the original and the edited workbook together.",
        )
    return (kind.replace("_", " ").capitalize(), str(data.get("reason", "")), "")


def _formula_changed_next_step(old: str | None, new: str | None) -> str:
    """Ask about the cells only when the formula uses other cells than before."""
    old_terms, new_terms = formula_terms(old), formula_terms(new)
    if old_terms is not None and new_terms is not None and old_terms[0] == new_terms[0]:
        return "The formula uses the same cells as before: check that the rest of the change is intended."
    return "Check that the new formula covers the right cells and is intended."
