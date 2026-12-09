"""Circular references: formulas whose result depends on itself.

Each formula's inputs are read from its text as :mod:`attestory.core.reach`
reads them. A formula whose inputs can't all be worked out from its text
(INDIRECT, OFFSET, other workbooks, names that don't point at cells) adds no
dependencies, so a loop through it is missed rather than invented; nor do
ranges given to functions that only use their position (ROW, ROWS...).

A range can cover thousands of formulas (a total over a long column), so the
formula cells of each column are the leaves of a segment tree: a range links
to the few tree nodes that cover its rows, not to every cell. A loop between
cells is then a strongly connected group of the graph that holds a cell.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict

from attestory.core.deadline import tick
from attestory.core.reach import formula_inputs, names_by_key, split_location
from attestory.core.workbook import WorkbookSnapshot

# Functions that use a range's position or size, not its values: ROWS($A$2:A2)
# in A2 isn't a loop, to Excel either.
POSITION_ONLY = frozenset(
    f"{name}(" for name in
    ("ROW", "ROWS", "COLUMN", "COLUMNS", "AREAS", "ISREF", "CELL", "FORMULATEXT", "ISFORMULA", "SHEET", "SHEETS")
)


def circular(snapshot: WorkbookSnapshot) -> list[list[str]]:
    """Groups of formula cells that depend on each other (or a cell on itself),
    each in workbook order; groups ordered by their first cell."""
    names = names_by_key(snapshot)
    sheets = {name.upper() for name in snapshot.sheets}
    cells = [
        (location, cell.formula)
        for location, cell in snapshot.cells.items()
        if cell.is_formula and cell.formula
    ]
    count = len(cells)
    points = [split_location(location) for location, _ in cells]
    by_column: dict[tuple[str, int], list[tuple[int, int]]] = defaultdict(list)
    for node, point in enumerate(points):
        if point is not None:
            by_column[(point[0], point[1])].append((point[2], node))
    edges: list[list[int]] = [[] for _ in range(count)]

    # One segment tree per column: tree[1] is the root, tree[size + i] the
    # i-th formula cell from the top; inner nodes become graph nodes.
    trees: dict[tuple[str, int], tuple[list[int], list[int], int]] = {}
    for key, entries in by_column.items():
        entries.sort()
        rows = [row for row, _ in entries]
        size = 1
        while size < len(entries):
            size *= 2
        tree = [-1] * (2 * size)
        for i, (_, node) in enumerate(entries):
            tree[size + i] = node
        for position in range(size - 1, 0, -1):
            children = [tree[c] for c in (2 * position, 2 * position + 1) if tree[c] >= 0]
            if children:
                tree[position] = len(edges)
                edges.append(children)
        trees[key] = (rows, tree, size)
    columns: dict[str, list[int]] = defaultdict(list)
    for sheet, col in sorted(by_column):
        columns[sheet].append(col)

    boxes: dict = {}
    for node, ((_, formula), point) in enumerate(zip(cells, points, strict=True)):
        tick()
        inputs = None if point is None else formula_inputs(point[0], formula, sheets, names, set(), boxes, POSITION_ONLY)
        for sheet, (c1, r1, c2, r2) in inputs or ():
            present = columns.get(sheet, [])
            for col in present[bisect_left(present, c1) : bisect_right(present, c2)]:
                rows, tree, size = trees[(sheet, col)]
                low, high = bisect_left(rows, r1) + size, bisect_right(rows, r2) + size
                found = []
                while low < high:
                    if low & 1:
                        found.append(tree[low])
                        low += 1
                    if high & 1:
                        high -= 1
                        found.append(tree[high])
                    low //= 2
                    high //= 2
                edges[node].extend(target for target in found if target >= 0)

    groups = []
    for group in _strongly_connected(edges):
        members = sorted(n for n in group if n < count)
        if not members:
            continue
        if len(group) > 1 or members[0] in edges[members[0]]:
            groups.append(members)
    groups.sort()
    return [[cells[n][0] for n in members] for members in groups]


def _strongly_connected(edges: list[list[int]]) -> list[list[int]]:
    """Tarjan's strongly connected components, without recursion."""
    index: list[int] = [-1] * len(edges)
    low = [0] * len(edges)
    on_stack = [False] * len(edges)
    stack: list[int] = []
    groups = []
    counter = 0
    for start in range(len(edges)):
        if index[start] >= 0:
            continue
        work = [(start, 0)]
        while work:
            tick()
            node, next_edge = work.pop()
            if next_edge == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack[node] = True
            for position in range(next_edge, len(edges[node])):
                target = edges[node][position]
                if index[target] < 0:
                    work.append((node, position + 1))
                    work.append((target, 0))
                    break
                if on_stack[target]:
                    low[node] = min(low[node], index[target])
            else:
                if low[node] == index[node]:
                    group = []
                    while True:
                        member = stack.pop()
                        on_stack[member] = False
                        group.append(member)
                        if member == node:
                            break
                    groups.append(group)
                if work:
                    parent = work[-1][0]
                    low[parent] = min(low[parent], low[node])
    return groups
