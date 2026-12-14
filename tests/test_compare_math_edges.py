"""A paragraph's edges are read in the order it PRINTS, maths included.

LI7 H4 (2026-12-12), backlog S2: `Para` took its edges off ``wtext +
mtext`` — the equation's text appended after the prose wherever it sat —
so a paragraph holding an equation and ending in a space "ended" on the
equation. Turning two typed α back into ``m:oMath`` reported ``EDGE
trailing: ' ' -> ''`` over a final run byte-identical in both files, and
by the same line a REAL trailing-space change in such a paragraph was
invisible.
"""
from __future__ import annotations

from docxkit._compare_diff import edge_diff
from docxkit._compare_read import Para


def _r(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def _alpha() -> str:
    return "<m:oMath><m:r><m:t>α</m:t></m:r></m:oMath>"


def _p(*inner: str) -> Para:
    return Para(f"<w:p>{''.join(inner)}</w:p>")


def test_an_equation_MID_paragraph_does_not_move_the_trailing_edge():
    maths = _p(_r("x "), _alpha(), _r(" y. "))
    typed = _p(_r("x α y. "))

    assert maths.edges == typed.edges == ("", " ")
    assert edge_diff(maths, typed) == []


def test_a_REAL_trailing_space_change_beside_maths_is_reported():
    kept = _p(_r("x "), _alpha(), _r(" y. "))
    gone = _p(_r("x "), _alpha(), _r(" y."))

    assert edge_diff(kept, gone) == ["EDGE trailing: ' ' -> ''"]


def test_a_paragraph_that_ENDS_in_maths_has_no_trailing_edge():
    """And one that opens on it, no leading one — the edge is whatever
    prints first and last, an equation included."""
    para = _p(_r(" Let "), _alpha())

    assert para.edges == (" ", "")
    assert _p(_alpha(), _r(" holds. ")).edges == ("", " ")
