"""The table defects the winter review of 2026-12-20 found, one section each.

Every one of them read back plausibly: the cell text was what had been
written, the row count was what it had been, the report said a number.
So each test here looks at what a reader of the page would see — which
run a character sits in, which row a rule is under, which grid column a
cell starts at — and not at the text alone.
"""
from __future__ import annotations

import math

import pytest
from conftest import NS

from docxkit import tables
from docxkit._xml import RUN_RE, visible_text
from docxkit.errors import AnchorError

SUP = '<w:vertAlign w:val="superscript"/>'


def r(text: str, rpr: str = "") -> str:
    props = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
    return f"<w:r>{props}<w:t>{text}</w:t></w:r>"


def p(*runs: str) -> str:
    return f"<w:p>{''.join(runs)}</w:p>"


def tc(content: str, tcpr: str = "") -> str:
    """A cell: plain text, or ready-made paragraph markup."""
    if not content.startswith("<"):
        content = p(r(content)) if content else "<w:p/>"
    props = f"<w:tcPr>{tcpr}</w:tcPr>" if tcpr else ""
    return f"<w:tc>{props}{content}</w:tc>"


def tr(*cells: str, trpr: str = "") -> str:
    props = f"<w:trPr>{trpr}</w:trPr>" if trpr else ""
    return f"<w:tr>{props}{''.join(cells)}</w:tr>"


def tbl(*rows: str, grid: int | None = 3) -> str:
    cols = "" if grid is None else (
        "<w:tblGrid>" + '<w:gridCol w:w="1000"/>' * grid + "</w:tblGrid>")
    return f"<w:tbl>{cols}{''.join(rows)}</w:tbl>"


def doc(*body: str) -> str:
    return f"<w:document {NS}><w:body>{''.join(body)}</w:body></w:document>"


def only(xml: str) -> tables.Table:
    (t,) = tables.read_all(xml)
    return t


def cell_xml(xml: str, row: int, col: int) -> str:
    t = only(xml)
    rows = tables.rows_of(xml[t.start:t.end])
    return tables.cells_of(rows[row].group(0))[col].group(0)


def runs_of(xml: str, row: int, col: int) -> list[tuple[str, bool]]:
    """The cell's printing runs as (text, superscript)."""
    return [(visible_text(m.group(0)), SUP in m.group(0))
            for m in RUN_RE.finditer(cell_xml(xml, row, col))
            if visible_text(m.group(0))]


# --- tables-1: a missing value is not the word "nan" ------------------------

RESULTS = doc(tbl(tr(tc("Var"), tc("(1)"), tc("(2)")),
                  tr(tc("Age"), tc("0.32**"), tc("")),
                  tr(tc("Educ"), tc("0.10"), tc("0.20"))))


def test_update_reads_NaN_as_the_missing_value_None_is():
    """A DataFrame spells a missing value NaN, and `update` printed it:
    the blank cell of a model without that regressor came back "nan",
    and the regeneration that should report nothing reported a change."""
    out, changes = tables.update(
        RESULTS, only(RESULTS),
        [["Age", 0.32, math.nan], ["Educ", 0.10, 0.20]])

    assert only(out).rows[1] == ["Age", "0.32**", ""]
    assert changes == [] and out == RESULTS


def test_update_empties_a_cell_given_NaN_exactly_as_given_None():
    with_nan, nan_changes = tables.update(RESULTS, only(RESULTS),
                                          [["Age", math.nan]])
    with_none, none_changes = tables.update(RESULTS, only(RESULTS),
                                            [["Age", None]])

    assert with_nan == with_none
    assert only(with_nan).rows[1] == ["Age", "", ""]
    assert nan_changes == none_changes
    assert nan_changes[0].moved is None


@pytest.mark.parametrize("value", [math.inf, -math.inf])
def test_update_REFUSES_an_infinity(value):
    """No table prints one, and "inf**" is what was written."""
    with pytest.raises(AnchorError, match=r"row 1 col 1.*not a finite"):
        tables.update(RESULTS, only(RESULTS), [["Age", value]])


def test_render_value_called_directly_holds_the_same_line():
    """Paper scripts reach `_render_value` through `tables`."""
    assert tables._render_value("0.32**", math.nan) == ""
    with pytest.raises(ValueError, match="not a finite number"):
        tables._render_value("0.32**", math.inf)
