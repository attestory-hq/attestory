"""Generated workbooks: snippets placed in slots on two sheets, from a seed."""

from __future__ import annotations

import random
from dataclasses import dataclass, field

from .model import Model
from .snippets import SHEETS, SLOT_COLUMNS, SLOT_ROWS, place

SLOTS = SLOT_COLUMNS * SLOT_ROWS


@dataclass(frozen=True)
class Placed:
    sheet: str
    slot: int
    snippet: str


@dataclass
class Layout:
    placed: list[Placed] = field(default_factory=list)

    def model(self) -> Model:
        model = Model(sheets={name: {} for name in SHEETS})
        for item in self.placed:
            block = place(item.snippet, item.slot)
            model.sheets[item.sheet].update(block.cells)
            model.errors |= {f"{item.sheet}!{ref}" for ref in block.errors}
        return model

    def expected(self) -> dict[str, frozenset]:
        """Each cell's findings by the snippets' documentation."""
        out: dict[str, set] = {}
        for item in self.placed:
            for ref, entries in place(item.snippet, item.slot).expect.items():
                out.setdefault(f"{item.sheet}!{ref}", set()).update(entries)
        return {k: frozenset(v) for k, v in out.items()}

    def cells_of(self, item: Placed) -> set[str]:
        return {f"{item.sheet}!{ref}" for ref in place(item.snippet, item.slot).cells}

    def free(self) -> list[tuple[str, int]]:
        used = {(p.sheet, p.slot) for p in self.placed}
        return [(sheet, slot) for sheet in SHEETS for slot in range(SLOTS) if (sheet, slot) not in used]

    def without(self, item: Placed) -> Layout:
        return Layout([p for p in self.placed if p != item])

    def with_(self, item: Placed) -> Layout:
        return Layout([*self.placed, item])

    def replaced(self, item: Placed, snippet: str) -> Layout:
        return Layout([Placed(p.sheet, p.slot, snippet) if p == item else p for p in self.placed])

    def literal(self) -> str:
        return "Layout([" + ", ".join(f"Placed({p.sheet!r}, {p.slot}, {p.snippet!r})" for p in self.placed) + "])"


def generate(seed: int, names: list[str]) -> Layout:
    """1 to 4 snippets in random free slots; deterministic for a seed."""
    rng = random.Random(seed)
    spots = [(sheet, slot) for sheet in SHEETS for slot in range(SLOTS)]
    rng.shuffle(spots)
    count = rng.randint(1, 4)
    return Layout([Placed(sheet, slot, rng.choice(names)) for sheet, slot in spots[:count]])
