"""`Table.grid_rows` and `grid_columns` read a redline in its VIEW (12-16).

`read_all` reads a table's text off the view: `revisions.accept` for
`final`, `reject` for `original`. The two geometry readers walked the raw
table instead. Its rows and cells still include the ones the view drops,
so they stopped lining up with `Table.rows`. On three corpus redlines
`grid_rows` raised (`IndexError`, or the strict zip's `ValueError`) on 3
of 16 LI7 tables in `final` and 7 in `original`, 2 and 15 of 32 on
FLOPs v35, and 4 of 36 on CC_age_gap in `original`. The raw table's live
grid and spans also answered for `original`, whose own are the
snapshots in `w:tblGridChange` and `w:tcPrChange`.
"""
from __future__ import annotations

from conftest import NS

from docxkit.tables import read_all

WHEN = 'w:author="A" w:date="2026-12-16T00:00:00Z"'


def _doc(tbl: str) -> str:
    return f"<w:document {NS}><w:body>{tbl}<w:p/></w:body></w:document>"


def _cell(text: str, pr: str = "", *, deleted: bool = False) -> str:
    if not text:
        run = ""
    elif deleted:
        run = (f'<w:del w:id="9" {WHEN}><w:r><w:delText>{text}</w:delText>'
               "</w:r></w:del>")
    else:
        run = f"<w:r><w:t>{text}</w:t></w:r>"
    return f"<w:tc><w:tcPr>{pr}</w:tcPr><w:p>{run}</w:p></w:tc>"


def _grid(n: int, old: int | None = None) -> str:
    col = '<w:gridCol w:w="1"/>'
    change = ("" if old is None else
              f'<w:tblGridChange w:id="8"><w:tblGrid>{col * old}</w:tblGrid>'
              "</w:tblGridChange>")
    return f"<w:tblGrid>{col * n}{change}</w:tblGrid>"


def _row(cells: str, mark: str = "") -> str:
    flag = f'<w:trPr><w:{mark} w:id="7" {WHEN}/></w:trPr>' if mark else ""
    return f"<w:tr>{flag}{cells}</w:tr>"


def _deleted_row(texts: list[str]) -> str:
    return _row("".join(_cell(t, deleted=True) for t in texts), "del")


def test_a_DELETED_row_is_not_a_row_of_the_final_view():
    """The raw table has three rows and `rows` two, so the third raw row
    asked `rows[2]` and raised."""
    xml = _doc("<w:tbl>" + _grid(2) + _row(_cell("a") + _cell("b"))
               + _deleted_row(["x", "y"]) + _row(_cell("c") + _cell("d"))
               + "</w:tbl>")

    (table,) = read_all(xml)

    assert table.rows == [["a", "b"], ["c", "d"]]
    assert table.grid_rows(xml) == [["a", "b"], ["c", "d"]]


def test_an_INSERTED_row_is_not_a_row_of_the_original_view():
    xml = _doc("<w:tbl>" + _grid(2) + _row(_cell("a") + _cell("b"))
               + _row(_cell("new") + _cell("row"), "ins")
               + _row(_cell("c") + _cell("d")) + "</w:tbl>")

    (table,) = read_all(xml, view="original")

    assert table.grid_rows(xml) == [["a", "b"], ["c", "d"]]


def test_an_INSERTED_cell_is_not_a_cell_of_the_original_view():
    """The raw row has three cells and the view's two: the strict zip of
    cells with texts raised `ValueError: zip() argument 2 is shorter`."""
    ins = f'<w:cellIns w:id="6" {WHEN}/>'
    xml = _doc("<w:tbl>" + _grid(3, old=2)
               + _row(_cell("a") + _cell("b") + _cell("added", ins))
               + "</w:tbl>")

    (table,) = read_all(xml, view="original")

    assert table.rows == [["a", "b"]]
    assert table.grid_rows(xml) == [["a", "b"]]


def test_grid_columns_counts_the_VIEW_s_rows():
    """`grid_columns(xml, 1)` is the row `rows[1]` holds. Counted on the
    raw table it was the deleted row, whose cells sit at other columns."""
    xml = _doc("<w:tbl>" + _grid(2) + _row(_cell("a") + _cell("b"))
               + _deleted_row(["x", "y"])
               + _row(_cell("c", '<w:gridSpan w:val="2"/>')) + "</w:tbl>")

    (table,) = read_all(xml)

    assert table.rows[1] == ["c"]
    assert table.grid_columns(xml, 1) == [0]


def _regridded() -> str:
    """Before: a 3-column grid, `a` spanning two. After: 2 columns, no span.
    Word keeps the old grid in `w:tblGridChange` and the old span in the
    cell's `w:tcPrChange`."""
    old = ('<w:tcPrChange w:id="5" ' + WHEN + '><w:tcPr>'
           '<w:gridSpan w:val="2"/></w:tcPr></w:tcPrChange>')
    return _doc("<w:tbl>" + _grid(2, old=3)
                + _row(_cell("a", old) + _cell("b")) + "</w:tbl>")


def test_the_ORIGINAL_view_reads_the_old_grid_and_the_old_span():
    """The `original` view printed the live geometry: two columns where
    the document before the change had three, `a` covering two."""
    xml = _regridded()

    (table,) = read_all(xml, view="original")

    assert table.grid_columns(xml, 0) == [0, 2]
    assert table.grid_rows(xml) == [["a", "a", "b"]]


def test_the_FINAL_view_reads_the_live_grid_and_the_live_span():
    xml = _regridded()

    (table,) = read_all(xml)

    assert table.grid_columns(xml, 0) == [0, 1]
    assert table.grid_rows(xml) == [["a", "b"]]


def test_a_vertical_merge_carries_down_across_a_deleted_row():
    """A continuation carries its origin's text to the view's next row,
    not to a row the view has dropped."""
    restart = '<w:vMerge w:val="restart"/>'
    xml = _doc("<w:tbl>" + _grid(2)
               + _row(_cell("label", restart) + _cell("1"))
               + _deleted_row(["", "gone"])
               + _row(_cell("", "<w:vMerge/>") + _cell("2")) + "</w:tbl>")

    (table,) = read_all(xml)

    assert table.grid_rows(xml) == [["label", "1"], ["label", "2"]]
