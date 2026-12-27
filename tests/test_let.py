"""LET formulas read as what their variables hold (attestory.core.formulas.inline_let).

Excel saves LET as _xlfn.LET and the names it defines as _xlpm.name. The
JavaScript port is checked through the lint parity tests (test_lint.py's LET
workbooks)."""

import pytest

from attestory.core.formulas import inline_let

L, P = "_xlfn.LET", "_xlpm."


@pytest.mark.parametrize(("formula", "read"), [
    # Ranges held in variables are given to the function as written.
    (f'={L}({P}k,A2:A10,{P}v,B3:B11,SUMIF({P}k,"x",{P}v))', '=SUMIF(A2:A10,"x",B3:B11)'),
    # A LET that is the whole formula needs no parentheses.
    (f"={L}({P}a,B3,B2+{P}a+B4+{P}a)", "=B2+B3+B4+B3"),
    # Values and results of more than one term keep their precedence.
    (f"={L}({P}x,B2+1,{P}y,{P}x*2,{P}y+C2)*3", "=(((B2+1)*2)+C2)*3"),
    # A later variable reads an earlier one; an inner LET's x hides the outer one.
    (f"={L}({P}x,1,{L}({P}x,{P}x+1,{P}x*10))", "=(1+1)*10"),
    # A LAMBDA's own parameter stays a name; the argument given to it is read.
    (f"={L}({P}x,5,_xlfn.LAMBDA({P}x,{P}x+1)({P}x))", "=_xlfn.LAMBDA(_xlpm.x,_xlpm.x+1)(5)"),
    # An intersection (a space between ranges) and an array constant stay as written.
    (f"={L}({P}a,A1:A3 B2:C2,SUM({P}a))", "=SUM((A1:A3 B2:C2))"),
    (f"={L}({P}x,{{1,2;3,4}},SUM({P}x))", "=SUM({1,2;3,4})"),
    # Names are case-insensitive.
    (f"={L}(_XLPM.Rate,0.2,B2*_xlpm.rate)", "=B2*0.2"),
])
def test_let_reads_as_what_its_variables_hold(formula, read):
    assert inline_let(formula) == read


@pytest.mark.parametrize("formula", [
    "=SUM(A1:A3)",  # no variable
    f"={L}({P}x,1)",  # no result: not a LET Excel accepts
    f"={L}({P}x,1,{P}x",  # unbalanced
    f"={L}(B2,1,B2+1)",  # names that aren't variables
])
def test_other_formulas_are_unchanged(formula):
    assert inline_let(formula) == formula


def _doubling(steps: int, result: str) -> str:
    """Each variable adds the one before to itself: written out, the last
    one holds 2**steps copies of the first."""
    chain = f"{P}v0,A1" + "".join(f",{P}v{i},{P}v{i - 1}+{P}v{i - 1}" for i in range(1, steps + 1))
    return f"={L}({chain},{result.replace('LAST', f'{P}v{steps}')})"


def test_a_let_that_would_write_out_too_long_is_read_as_written():
    short = _doubling(2, "LAST")
    assert inline_let(short) == "=((A1+A1)+(A1+A1))"
    # Written out, 40 steps would be about a million million characters.
    long = _doubling(40, "LAST")
    assert inline_let(long) == long
