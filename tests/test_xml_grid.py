"""A table's grid, a cell's span, a row's offset: one reading (2026-12-16).

Five modules read these, each its own way. A whole-cell search for
`w:gridSpan` read the OLD span a tracked change keeps in `w:tcPrChange` as
the cell's own: 7,210 cells in 49 corpus redlines. It also read a nested
table's span as the outer cell's (8 cells in archived layout documents).
A whole-table count of `w:gridCol` took in the old grid in
`w:tblGridChange`: 248 tables in 96 documents, typically twice the real
width. `Table.grid_rows` printed that redline table of CC_age_gap 12
columns wide on a grid of 6.

The primitives are tested here, and each caller that read the cell
whole is held to them below through its public entry point.
"""
from __future__ import annotations

import pytest
from conftest import NS

from docxkit._xml import cell_span, grid_before, grid_cols, own_grid
from docxkit.tables import read_all, set_decimals

OLD_GRID = ('<w:tblGridChange w:id="7"><w:tblGrid><w:gridCol w:w="9"/>'
            '<w:gridCol w:w="8"/></w:tblGrid></w:tblGridChange>')
NESTED = ('<w:tbl><w:tblGrid><w:gridCol w:w="5"/><w:gridCol w:w="5"/>'
          '</w:tblGrid><w:tr><w:trPr><w:gridBefore w:val="4"/></w:trPr>'
          '<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p/></w:tc>'
          '</w:tr></w:tbl>')


def _widths(tbl: str) -> list[int]:
    return [w for _, _, w in grid_cols(tbl)]


# --- the grid -----------------------------------------------------------


def test_the_grid_is_the_table_s_OWN_and_LIVE():
    """The old grid a tracked change keeps is the past, and a nested
    table's grid is another table's: an outer table with none of its own
    has none."""
    tracked = ('<w:tbl><w:tblGrid><w:gridCol w:w="1000"/>' + OLD_GRID
               + '</w:tblGrid><w:tr/></w:tbl>')
    nested_only = f"<w:tbl><w:tr><w:tc>{NESTED}<w:p/></w:tc></w:tr></w:tbl>"

    assert _widths(tracked) == [1000]
    assert own_grid(nested_only) is None
    assert grid_cols(nested_only) == []
    assert grid_cols("<w:tbl><w:tblGrid/><w:tr/></w:tbl>") == []


def test_the_grid_span_holds_its_tracked_change_INSIDE_it():
    """Depth-counted: the lazy `<w:tblGrid>.*?</w:tblGrid>` this replaced
    closed on the snapshot's inner grid, so a writer replacing the grid
    by that span left `</w:tblGridChange></w:tblGrid>` behind."""
    tbl = ('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1"/>' + OLD_GRID
           + "</w:tblGrid><w:tr/></w:tbl>")

    start, end = own_grid(tbl) or (0, 0)

    assert tbl[start:end].endswith(OLD_GRID + "</w:tblGrid>")
    assert tbl[end:] == "<w:tr/></w:tbl>"


def test_a_column_is_read_in_any_SPELLING_and_counted_without_a_width():
    """`w:w` is optional on `w:gridCol`: such a column is 0 wide and still
    a column. The order-bound `<w:gridCol w:w=".."/>` missed it and read
    the grid one column short; ` />` and other attributes are Word's too.
    The offsets index the column in the table, for a writer."""
    tbl = ('<w:tbl><w:tblGrid><w:gridCol w:w="100" /><w:gridCol/>'
           '<w:gridCol w14:x="1" w:w="300"/></w:tblGrid><w:tr/></w:tbl>')

    cols = grid_cols(tbl)

    assert [w for _, _, w in cols] == [100, 0, 300]
    assert [tbl[s:e] for s, e, _ in cols] == [
        '<w:gridCol w:w="100" />', "<w:gridCol/>",
        '<w:gridCol w14:x="1" w:w="300"/>']


def test_a_grid_AFTER_the_first_row_is_not_this_table_s():
    """CT_Tbl puts the grid before the rows, so one that comes later is
    inside a cell: a nested table's."""
    tbl = f"<w:tbl><w:tr><w:tc>{NESTED}</w:tc></w:tr></w:tbl>"

    assert own_grid(tbl) is None


# --- a cell's span, a row's offset -----------------------------------------


@pytest.mark.parametrize(("tc", "span"), [
    ("<w:tc><w:p/></w:tc>", 1),
    ("<w:tc><w:tcPr/><w:p/></w:tc>", 1),
    ('<w:tc><w:tcPr><w:gridSpan w:val="3" /></w:tcPr><w:p/></w:tc>', 3),
    # the snapshot of a tracked change is the past: live none, old two
    ('<w:tc><w:tcPr><w:tcPrChange w:id="1"><w:tcPr><w:gridSpan w:val="2"/>'
     '</w:tcPr></w:tcPrChange></w:tcPr><w:p/></w:tc>', 1),
    # and live three, old two
    ('<w:tc><w:tcPr><w:gridSpan w:val="3"/><w:tcPrChange w:id="1"><w:tcPr>'
     '<w:gridSpan w:val="2"/></w:tcPr></w:tcPrChange></w:tcPr><w:p/></w:tc>',
     3),
    # a nested table's spanning cell is not this cell
    (f"<w:tc><w:tcPr/>{NESTED}<w:p/></w:tc>", 1),
], ids=["no-tcPr", "empty-tcPr", "own", "old-only", "live-and-old",
        "nested"])
def test_a_cell_s_span_is_its_OWN_live_gridSpan(tc, span):
    assert cell_span(tc) == span


@pytest.mark.parametrize(("tr", "before"), [
    ("<w:tr><w:tc><w:p/></w:tc></w:tr>", 0),
    ('<w:tr><w:trPr><w:gridBefore w:val="2"/></w:trPr>'
     "<w:tc><w:p/></w:tc></w:tr>", 2),
    # `w:trPr` after a `w:tblPrEx`: not the row's first child
    ('<w:tr><w:tblPrEx><w:tblW w:w="0" w:type="auto"/></w:tblPrEx>'
     '<w:trPr><w:gridBefore w:val="1"/></w:trPr><w:tc><w:p/></w:tc></w:tr>',
     1),
    # the old offset in a tracked row change is the past
    ('<w:tr><w:trPr><w:trPrChange w:id="1"><w:trPr>'
     '<w:gridBefore w:val="3"/></w:trPr></w:trPrChange></w:trPr>'
     "<w:tc><w:p/></w:tc></w:tr>", 0),
    # a nested table's row is not this row
    (f"<w:tr><w:tc>{NESTED}<w:p/></w:tc></w:tr>", 0),
], ids=["none", "own", "after-tblPrEx", "old-only", "nested"])
def test_a_row_s_offset_is_its_OWN_live_gridBefore(tr, before):
    assert grid_before(tr) == before


# --- the callers that read the cell whole ---------------------------------


def _doc(tbl: str) -> str:
    return f"<w:document {NS}><w:body>{tbl}<w:p/></w:body></w:document>"


def _cell(text: str, pr: str = "") -> str:
    run = f"<w:r><w:t>{text}</w:t></w:r>" if text else ""
    return f"<w:tc><w:tcPr>{pr}</w:tcPr><w:p>{run}</w:p></w:tc>"


def test_grid_rows_prints_a_redline_table_on_its_LIVE_grid():
    """CC_age_gap's redline, tables 8 and 9: a grid of 6 that a tracked
    change had re-divided, printed 12 wide, six columns of nothing. The
    old grid in `w:tblGridChange` was counted as the table's."""
    tbl = ('<w:tbl><w:tblGrid><w:gridCol w:w="1"/><w:gridCol w:w="2"/>'
           + OLD_GRID + "</w:tblGrid><w:tr>" + _cell("a") + _cell("b")
           + "</w:tr></w:tbl>")
    xml = _doc(tbl)

    (table,) = read_all(xml)

    assert table.grid_rows(xml) == [["a", "b"]]


def test_grid_columns_reads_a_cell_s_LIVE_span_not_its_old_one():
    """7,210 corpus cells: no span of their own, a span in the snapshot of
    the tracked change that removed it. Read whole, the first cell
    covered two columns, and every cell after it was placed one right."""
    old = ('<w:tcPrChange w:id="1"><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
           "</w:tcPrChange>")
    tbl = ('<w:tbl><w:tblGrid><w:gridCol w:w="1"/><w:gridCol w:w="1"/>'
           '<w:gridCol w:w="1"/></w:tblGrid><w:tr>' + _cell("a", old)
           + _cell("b") + _cell("c") + "</w:tr></w:tbl>")
    xml = _doc(tbl)

    (table,) = read_all(xml)

    assert table.grid_columns(xml, 0) == [0, 1, 2]
    assert table.grid_rows(xml) == [["a", "b", "c"]]


def test_a_NESTED_table_s_span_does_not_push_the_outer_row_off_its_grid():
    """A cell holding a table whose own cell spans two read as spanning
    two: on a two-column grid the cell after it fell off the end, and
    `set_decimals` never reached its number."""
    tbl = ('<w:tbl><w:tblGrid><w:gridCol w:w="1"/><w:gridCol w:w="1"/>'
           "</w:tblGrid><w:tr>"
           f"<w:tc><w:tcPr/>{NESTED}<w:p/></w:tc>" + _cell("1.234")
           + "</w:tr></w:tbl>")
    xml = _doc(tbl)

    out, _ = set_decimals(xml, read_all(xml)[0], 1)

    assert "<w:t>1.2</w:t>" in out
