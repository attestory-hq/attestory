"""Caches of per-formula results, bounded by the formula text they hold.

What is worked out for a formula (its tokens, its function calls, its
references) grows with its length: a 5,000-character formula has thousands
of tokens, about 170 KB. A cache bounded by its number of entries can hold
gigabytes for a workbook of tens of thousands of long formulas. These caches
are bounded by the total length of the formulas they keep instead, so a
workbook of short formulas keeps them all and one of long formulas keeps only
the most recently used.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from functools import wraps

# Characters of formula text a cache keeps results for. At about 30 bytes of
# results per character, some 120 MB per cache at most; 80,000 formulas of 50
# characters fit, more than an entry-bounded cache of 65,536 kept.
BUDGET = 4_000_000


class TextCache:
    """Results for text keys, the least recently used dropped once the keys'
    total length passes ``budget``. A result for a key longer than the budget
    isn't kept."""

    def __init__(self, budget: int = BUDGET):
        self.budget = budget
        self.size = 0
        self._items: OrderedDict[str, object] = OrderedDict()

    def get(self, key: str, compute: Callable[[str], object]) -> object:
        if not isinstance(key, str):
            return compute(key)
        try:
            self._items.move_to_end(key)
            return self._items[key]
        except KeyError:
            pass
        value = compute(key)
        weight = len(key)
        if weight <= self.budget:
            self._items[key] = value
            self.size += weight
            while self.size > self.budget:
                old, _ = self._items.popitem(last=False)
                self.size -= len(old)
        return value

    def clear(self) -> None:
        self._items.clear()
        self.size = 0

    def __len__(self) -> int:
        return len(self._items)


def text_cache(function: Callable[[str], object]) -> Callable[[str], object]:
    """Cache ``function``'s result per text argument in a TextCache."""
    cache = TextCache()

    @wraps(function)
    def cached(text: str):
        return cache.get(text, function)

    cached.cache = cache  # type: ignore[attr-defined]
    cached.cache_clear = cache.clear  # type: ignore[attr-defined]
    return cached
