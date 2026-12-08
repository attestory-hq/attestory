"""Cell value helpers shared by the audit core and the engine."""

from __future__ import annotations

import re

# Text that reads as a number: optional sign or parentheses, currency symbol,
# thousands separators, decimals, exponent and percent. Spaces are allowed
# only after a part that is there, and the number must start right after,
# so a long run of spaces can be split one way only: with a space allowed
# between every optional part, "(4 Characters)" after 71 spaces took 4 s.
_NUMERIC_TEXT = re.compile(
    r"^\s*(?:[-+\u2212(]\s*)?(?:[$\u20ac\u00a3\u00a5]\s*)?(?=[\d.eE])"
    r"(\d{1,3}(,\d{3})+|\d+)?(\.\d+)?([eE][-+]?\d+)?(?:\s*%)?(?:\s*\))?\s*$"
)


def looks_numeric(text: object) -> bool:
    """True for text such as "412000", "$412,000", "(5)" or "12%".

    A number typed as text drops out of SUM and most arithmetic in Excel.
    """
    return (
        isinstance(text, str)
        and bool(re.search(r"\d", text))
        and bool(_NUMERIC_TEXT.match(text))
    )
