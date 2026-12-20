"""The table defects the winter review of 2026-12-20 found, one section each.

Every one of them read back plausibly: the cell text was what had been
written, the row count was what it had been, the report said a number.
So each test here looks at what a reader of the page would see — which
run a character sits in, which row a rule is under, which grid column a
cell starts at — and not at the text alone.
"""
from __future__ import annotations

import math
import re
from fractions import Fraction

import pytest
from conftest import NS

from docxkit import tables
from docxkit._xml import PARA_RE, RUN_RE, visible_text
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


# --- tables-2: rows tied by a vertical merge do not move apart --------------

RESTART, CONTINUE = '<w:vMerge w:val="restart"/>', "<w:vMerge/>"
REGIONS = doc(tbl(
    tr(tc("Region"), tc("Country"), tc("AFI")),
    tr(tc("Europe", RESTART), tc("Albania"), tc("0.1")),
    tr(tc("", CONTINUE), tc("Poland"), tc("0.3")),
    tr(tc("Asia", RESTART), tc("China"), tc("0.4")),
    tr(tc("", CONTINUE), tc("Nepal"), tc("0.2"))))


def test_reorder_rows_REFUSES_to_part_rows_a_vertical_merge_ties():
    """Sorted by value, "Poland" left "Europe" and its continuation cell
    hung under whatever row came to stand above it — and the multiset
    gate passed, because a continuation cell is empty in every order."""
    table = only(REGIONS)
    assert table.grid_rows(REGIONS)[2] == ["Europe", "Poland", "0.3"]

    with pytest.raises(AnchorError, match="row 1 holds a w:vMerge"):
        tables.reorder_rows(REGIONS, table, key=lambda c: float(c[2]))


def test_a_vMerge_RESTART_nothing_continues_ties_nothing():
    """Word leaves `w:vMerge w:val="restart"` on a cell whose merge was
    split again, and a one-row merge is no merge: there is no row to
    part it from. Refusing for the element alone refused a plain table
    (recheck of 2026-12-20)."""
    xml = doc(tbl(tr(tc("Region"), tc("Country")),
                  tr(tc("Europe", RESTART), tc("Poland")),
                  tr(tc("Asia"), tc("Albania")),
                  tr(tc("Africa", RESTART), tc("Chad")), grid=2))

    out = tables.reorder_rows(xml, only(xml), key=lambda c: c[1])

    assert [row[1] for row in only(out).rows] == [
        "Country", "Albania", "Chad", "Poland"]


def test_a_restart_is_tied_only_by_a_continuation_in_ITS_column():
    """The row below continues a merge — another column's. The restart
    in column 0 still stands alone, and the tie that is real is named."""
    xml = doc(tbl(tr(tc("Region"), tc("Country"), tc("Bloc")),
                  tr(tc("Europe", RESTART), tc("Poland"), tc("EU", RESTART)),
                  tr(tc("Europe"), tc("Albania"), tc("", CONTINUE)),
                  tr(tc("Asia"), tc("Nepal"), tc("—"))))

    with pytest.raises(AnchorError, match="row 1 holds a w:vMerge"):
        tables.reorder_rows(xml, only(xml), key=lambda c: c[1])


def test_reorder_rows_that_moves_nothing_is_not_a_refusal():
    """The rows are already in country order: nothing is parted."""
    out = tables.reorder_rows(REGIONS, only(REGIONS), key=lambda c: 0)

    assert out == REGIONS


def test_reorder_rows_still_sorts_under_a_merged_HEADER():
    """A stub cell merged down a two-row header ties header rows, and
    those stay put: the data rows below it sort as they always did."""
    xml = doc(tbl(
        tr(tc("Country", RESTART), tc("AFI"), tc("Gap")),
        tr(tc("", CONTINUE), tc("(1)"), tc("(2)")),
        tr(tc("Poland"), tc("0.3"), tc("1")),
        tr(tc("Albania"), tc("0.1"), tc("2"))))

    out = tables.reorder_rows(xml, only(xml), key=lambda c: c[0], header=2)

    assert [row[0] for row in only(out).rows] == ["Country", "", "Albania",
                                                 "Poland"]


# --- tables-3: a row index on a redline is not a row of the view ------------

def test_clone_row_REFUSES_a_table_with_tracked_changes():
    """`index` was applied to the document's rows while `Table.rows`
    counts the view's: with a deleted row above it, the row asked for
    was not the row copied — the DELETED one was, so the final view did
    not change at all and the original view gained a row."""
    deleted = '<w:del w:id="1" w:author="A" w:date="2026-01-01T00:00:00Z"/>'
    xml = doc(tbl(tr(tc("Country"), tc("AFI")),
                  tr(tc("Albania"), tc("0.1"), trpr=deleted),
                  tr(tc("Bosnia"), tc("0.2")), grid=2))
    table = only(xml)
    assert table.rows[1] == ["Bosnia", "0.2"]

    with pytest.raises(AnchorError, match="tracked changes"):
        tables.clone_row(xml, table, 1)


WHO = 'w:author="A" w:date="2026-01-01T00:00:00Z"'
RESIZED = ('<w:tcW w:w="5" w:type="dxa"/>'
           f'<w:tcPrChange w:id="1" {WHO}><w:tcPr/></w:tcPrChange>')
TYPED = f'<w:ins w:id="2" {WHO}>{r("Poland")}</w:ins>'


def test_clone_row_refuses_an_INSERTED_row_anywhere_too():
    """Read as `original`, an inserted row is the hidden one."""
    xml = doc(tbl(tr(tc("Country"), tc("AFI")),
                  tr(tc("Albania"), tc("0.1"),
                     trpr=f'<w:ins w:id="1" {WHO}/>'),
                  tr(tc("Bosnia"), tc("0.2")), grid=2))

    with pytest.raises(AnchorError, match="row 1 is a tracked"):
        tables.clone_row(xml, only(xml), -1)


def gone(text: str, mark: str = "cellDel") -> str:
    return tc(text, f'<w:{mark} w:id="9" {WHO}/>')


@pytest.mark.parametrize("dead", [
    # a w:tblPrEx stands before the row's w:trPr
    "<w:tr><w:tblPrEx><w:tblCellMar/></w:tblPrEx><w:trPr>"
    f'<w:del w:id="1" {WHO}/></w:trPr>{tc("x")}{tc("Albania")}</w:tr>',
    # no row-level mark at all: every cell is deleted, or inserted
    tr(gone("x"), gone("Albania")),
    tr(gone("x", "cellIns"), gone("Albania", "cellIns")),
])
def test_clone_row_SEES_a_tracked_row_however_it_is_marked(dead):
    """`_tracked_row` read `w:trPr` as the row's first child and nothing
    else. Behind a `w:tblPrEx`, or with the deletion recorded cell by
    cell, the row was not seen, the index drifted, and "Bosnia" was
    copied for "Croatia" with no error (second recheck, 2026-12-20)."""
    xml = doc(tbl(tr(tc("Region"), tc("Country")), dead,
                  tr(tc("b"), tc("Bosnia")), tr(tc("c"), tc("Croatia")),
                  grid=2))

    with pytest.raises(AnchorError, match="row 1 is a tracked"):
        tables.clone_row(xml, only(xml), -1)


def test_ONE_deleted_cell_does_not_make_its_row_a_tracked_row():
    """A column being deleted marks one cell in every row. No row is
    gone, so no index drifts; only copying such a row is refused."""
    xml = doc(tbl(tr(tc("Region"), tc("Country")),
                  tr(tc("b"), gone("Bosnia")), tr(tc("c"), tc("Croatia")),
                  grid=2))

    out = tables.clone_row(xml, only(xml), -1)

    assert out.count("Croatia") == 2
    with pytest.raises(AnchorError, match="row 1 holds tracked changes"):
        tables.clone_row(xml, only(xml), 1)


@pytest.mark.parametrize("cell", [tc("b", RESIZED), tc(p(TYPED))])
def test_clone_row_takes_a_table_whose_redline_is_in_ANOTHER_row(cell):
    """The refusal argues from two things: a tracked row makes the index
    drift, and a copied revision repeats its `w:id`. A cell resized or
    retyped in a row that is not copied is neither, and refusing the
    whole table for it stopped an ordinary append (recheck of
    2026-12-20)."""
    xml = doc(tbl(tr(tc("Region"), tc("Country")), tr(cell, tc("Poland")),
                  tr(tc("a"), tc("Albania")), grid=2))

    out = tables.clone_row(xml, only(xml), -1)

    assert [row[1] for row in only(out).rows] == [
        "Country", "Poland", "Albania", "Albania"]
    assert out.count("w:id=") == xml.count("w:id=") == 1


@pytest.mark.parametrize("cell", [tc("b", RESIZED), tc(p(TYPED))])
def test_clone_row_refuses_to_copy_a_row_that_HOLDS_a_revision(cell):
    xml = doc(tbl(tr(tc("Region"), tc("Country")), tr(cell, tc("Poland")),
                  tr(tc("a"), tc("Albania")), grid=2))

    with pytest.raises(AnchorError, match="row 1 holds tracked changes"):
        tables.clone_row(xml, only(xml), 1)


# --- tables-4: the printed shape is more than what follows the number -------

SHAPES = doc(tbl(
    tr(tc("Var"), tc("Change"), tc("Coef"), tc("Share")),
    tr(tc("Age"), tc("+0.32"), tc("0.250"), tc(p(r("12.3"), r("a", SUP)))),
    tr(tc(""), tc("[0.038]"), tc("(0.047)"), tc("(a)"))), )


def test_update_keeps_an_explicit_PLUS_sign():
    """A column of changes prints its sign both ways; "+0.32" given 0.35
    came back "0.35"."""
    up, _ = tables.update(SHAPES, only(SHAPES), [[0.35]], col0=1)
    down, _ = tables.update(SHAPES, only(SHAPES), [[-0.1]], col0=1)

    assert only(up).rows[1][1] == "+0.35"
    assert only(down).rows[1][1] == "-0.10"


def test_update_keeps_the_BRACKET_a_standard_error_opens_with():
    """A standard error on its own row is "(0.047)": no leading number,
    so it was written by the no-shape fallback — "0.0512", brackets
    gone and the precision the float's own."""
    out, changes = tables.update(SHAPES, only(SHAPES), [[0.0391, 0.0512]],
                                 row0=2, col0=1)

    assert only(out).rows[2][1:3] == ["[0.039]", "(0.051)"]
    assert [(c.old, c.new) for c in changes] == [("[0.038]", "[0.039]"),
                                                 ("(0.047)", "(0.051)")]


def test_update_from_the_same_data_leaves_a_bracketed_cell_alone():
    out, changes = tables.update(SHAPES, only(SHAPES), [[0.038, 0.047]],
                                 row0=2, col0=1)

    assert (out, changes) == (SHAPES, [])


def test_a_bracket_that_opens_no_number_is_still_no_shape():
    out, _ = tables.update(SHAPES, only(SHAPES), [[0.5]], row0=2, col0=3)

    assert only(out).rows[2][3] == "0.5"


def one_cell(text: str) -> str:
    return doc(tbl(tr(tc("Var"), tc("b")), tr(tc("Age"), tc(text)), grid=2))


@pytest.mark.parametrize("text", [
    "[0.12, 0.45]", "(0.12; 0.45)", "(0.12 – 0.45)", "0.12, 0.45",
    "0.12–0.45", "10-20", "0.32 ± 0.05", "0.32 0.05", "2019 2020",
    "2010/11", "3 of 12", "18 to 24", "(0.12 0.45)"])
def test_update_REFUSES_one_number_for_a_cell_that_shows_two(text):
    """A confidence interval "[0.12, 0.45]" given 0.3567 came back
    "[0.36, 0.45]": half of it new, half old, and every bit as plausible
    as the truth (recheck of 2026-12-20). One number cannot say what a
    cell of two should read. The whole text can — as a string."""
    xml = one_cell(text)

    with pytest.raises(AnchorError, match=r"row 1 col 1 .*more than one "
                                          r"number.*as a string"):
        tables.update(xml, only(xml), [[0.3567]], col0=1)

    out, _ = tables.update(xml, only(xml), [["[0.21, 0.52]"]], col0=1)
    assert only(out).rows[1][1] == "[0.21, 0.52]"


@pytest.mark.parametrize(("text", "written"), [
    ("0.32 (0.05)", "0.36 (0.05)"),          # the SE in its own bracket
    ("−0.623** [0.038]", "0.357** [0.038]"),
    ("0.32 [0.12, 0.45]", "0.36 [0.12, 0.45]"),
    ("(0.047)", "(0.357)"), ("[0.038]", "[0.357]"), ("(1)", "(0)"),
    ("0.32***", "0.36***"), ("12.5 %", "0.4 %"), ("12.5%", "0.4%"),
    ("5 persons", "0 persons"), ("3.2 km2", "0.4 km2"), ("12.3a", "0.4a"),
    ("1,200", "0"), ("12 345", "0"), ("0.25 (n = 120)", "0.36 (n = 120)"),
    ("12.5 per 1000", "0.4 per 1000"), ("0.32 p=0.04", "0.36 p=0.04"),
    ("0.32 n = 120", "0.36 n = 120"), ("0.32** 1", "0.36** 1"),
    ("(12.5 per 1000)", "(0.4 per 1000)"),
])
def test_update_still_writes_one_number_beside_what_only_annotates_it(
        text, written):
    """Stars, a unit, a percent sign, and a second figure in brackets
    of its own all FOLLOW the number; none of them is a second value."""
    xml = one_cell(text)

    out, _ = tables.update(xml, only(xml), [[0.3567]], col0=1)

    assert only(out).rows[1][1] == written


SUB = '<w:vertAlign w:val="subscript"/>'


@pytest.mark.parametrize(("cell", "value", "written"), [
    (p(r("0.32"), r("**", SUP), r("1", SUP)), 0.3567,
     [("0.36", False), ("**", True), ("1", True)]),
    (p(r("12.5%"), r("1", SUP)), 13.1, [("13.1%1", False)]),
    (p(r("0.32 (0.05)"), r("2", SUP)), 0.3567, [("0.36 (0.05)2", False)]),
    (p(r("12.5 %"), r("2", SUB)), 13.1, [("13.1 %2", False)]),
])
def test_a_raised_or_lowered_NOTE_NUMBER_is_not_a_second_number(
        cell, value, written):
    """A numeric note marker is how most journals mark a note. Read from
    the cell's text it is a digit after the number, and the refusal
    above took "0.32**¹" for a pair (second recheck of 2026-12-20).
    Text in a `w:vertAlign` run is never the second number. What is
    written is what was written before the refusal existed."""
    xml = doc(tbl(tr(tc("Var"), tc("b")), tr(tc("Age"), tc(cell)), grid=2))

    out, changes = tables.update(xml, only(xml), [[value]], col0=1)

    assert [(text, raised) for text, raised in runs_of(out, 1, 1)] == written
    assert len(changes) == 1


@pytest.mark.parametrize(("cell", "value"), [
    (p(r("0.32"), r("**", SUP), r("1", SUP)), 0.32),
    (p(r("0.32")) + p(r("0.047")), 0.32),
    (p(r("[0.12, 0.45]")), 0.12),
    (p(r("0.12–0.45")), 0.12),
])
def test_an_update_that_changes_NOTHING_never_raises(cell, value):
    """Regenerating a table from the data it was built from is the
    commonest call there is, and its answer is "no changes". The
    refusal stood in front of the comparison and aborted it."""
    xml = doc(tbl(tr(tc("Var"), tc("b")), tr(tc("Age"), tc(cell)), grid=2))

    assert tables.update(xml, only(xml), [[value]], col0=1) == (xml, [])


def test_a_second_LINE_is_not_a_second_number_and_is_refused_as_two_lines():
    """A coefficient over its SE is two paragraphs. That refusal is
    older, says what to do about it (`set_result`), and is the one a
    changed value meets — with `flatten`, the SE rides along as ever."""
    xml = doc(tbl(tr(tc("Var"), tc("b")),
                  tr(tc("Age"), tc(p(r("0.32")) + p(r("0.047")))), grid=2))

    with pytest.raises(AnchorError) as two_lines:
        tables.update(xml, only(xml), [[0.3567]], col0=1)
    flat, _ = tables.update(xml, only(xml), [[0.3567]], col0=1, flatten=True)

    assert "more than one number" not in str(two_lines.value)
    assert only(flat).rows[1][1] == "0.36 0.047"


def test_update_leaves_a_raised_NOTE_MARKER_in_its_own_run():
    """"12.3" with a superscript "a" given 12.4 read back "12.4a" — in
    ONE plain run, the marker's own run emptied, so it printed full
    size. Only stars were routed to the raised run."""
    out, changes = tables.update(SHAPES, only(SHAPES), [[12.4]], col0=3)

    assert runs_of(out, 1, 3) == [("12.4", False), ("a", True)]
    assert [(c.old, c.new) for c in changes] == [("12.3a", "12.4a")]


def test_a_marker_that_is_not_the_whole_suffix_is_written_as_before():
    """The raised run is kept only when it IS what followed the number:
    here "%" follows too, in a plain run, and one string cannot say
    where it goes — the text lands in the first run, as it always did."""
    xml = doc(tbl(tr(tc("Var"), tc("Share")),
                  tr(tc("Age"), tc(p(r("12.3"), r("a", SUP), r("%")))),
                  grid=2))

    out, _ = tables.update(xml, only(xml), [[12.4]], col0=1)

    assert runs_of(out, 1, 1) == [("12.4a%", False)]


# --- tables-5: a row that starts past the first grid column -----------------

SKIP_ONE = '<w:gridBefore w:val="1"/><w:wBefore w:w="1000" w:type="dxa"/>'
INDENTED = doc(tbl(
    tr(tc("Variable name"), tc("Coef"), tc("SE")),
    tr(tc("Age"), tc("0.12345"), tc("0.04711")),
    tr(tc("0.99999"), tc("0.01234"), trpr=SKIP_ONE)))


def test_grid_columns_and_grid_rows_start_a_row_at_its_gridBefore():
    """`w:gridBefore` leaves grid columns empty ahead of the first cell.
    `_xml.grid_before` read it and no walk here asked, so the row's
    cells were placed one column to the left of where they print."""
    table = only(INDENTED)

    assert table.grid_columns(INDENTED, 1) == [0, 1, 2]
    assert table.grid_columns(INDENTED, 2) == [1, 2]
    assert table.grid_rows(INDENTED)[2] == ["", "0.99999", "0.01234"]


def test_a_table_with_no_grid_is_as_wide_as_its_widest_row_gridBefore_in():
    xml = doc(tbl(tr(tc("a"), tc("b")),
                  tr(tc("c"), tc("d"), trpr=SKIP_ONE), grid=None))

    assert only(xml).grid_rows(xml) == [["a", "b", ""], ["", "c", "d"]]


def test_set_decimals_by_column_finds_the_cell_under_that_column():
    out, report = tables.set_decimals(INDENTED, only(INDENTED), 2,
                                      columns=[2])

    assert only(out).rows == [["Variable name", "Coef", "SE"],
                              ["Age", "0.12345", "0.05"],
                              ["0.99999", "0.01"]]
    assert report.changed == 2


def test_booktabs_aligns_such_a_row_by_the_columns_it_stands_in():
    out, _ = tables.booktabs(INDENTED, only(INDENTED),
                             align=("left", "center", "right"))

    def aligned(row: int) -> list[str]:
        t = only(out)
        cells = tables.cells_of(tables.rows_of(out[t.start:t.end])[row]
                                .group(0))
        return re.findall(r'<w:jc w:val="(\w+)"/>',
                          "".join(c.group(0) for c in cells))

    assert aligned(1) == ["left", "center", "right"]
    assert aligned(2) == ["center", "right"]


def test_fit_columns_measures_and_sizes_such_a_row_in_its_own_columns():
    """The long number sits under "Coef", so that column is the one it
    widens, and each cell is as wide as the column above it."""
    out, report = tables.fit_columns(INDENTED, only(INDENTED))

    widths = [c.new for c in report.columns]
    assert report.columns[1].driver == "0.12345"
    assert re.findall(r'<w:tcW w:w="(\d+)"', cell_xml(out, 2, 0)
                      + cell_xml(out, 2, 1)) == [str(widths[1]),
                                                 str(widths[2])]


def test_regrid_REFUSES_a_table_with_such_a_row():
    """Its spans say where its cells END only once the offset is added,
    and a regrid that restated them without it would move the row."""
    phantom = doc(tbl(
        tr(tc("a", '<w:gridSpan w:val="2"/>'), tc("b")),
        tr(tc("c", '<w:gridSpan w:val="2"/>'), tc("d")),
        tr(tc("e"), tc("f"), trpr=SKIP_ONE)))

    with pytest.raises(AnchorError, match=r"row 2.*w:gridBefore"):
        tables.regrid(phantom, only(phantom))


def test_regrid_returns_a_table_ALREADY_on_its_grid_with_such_a_row():
    """"A table already on its own grid comes back unchanged", and the
    refusal above fired before anything asked whether this one was:
    three real columns, one row indented by one. Nothing would be
    rewritten, so nothing can move (recheck of 2026-12-20)."""
    out, report = tables.regrid(INDENTED, only(INDENTED))

    assert out == INDENTED
    assert (report.before, report.after, report.ragged) == (3, 3, 0)


def test_regrid_refuses_an_indented_row_whose_cells_miss_the_columns():
    """Four grid columns, three real ones (the body spans two of them in
    its first cell), and the indented row starts at grid column 1 —
    inside that cell. The grid would be rewritten, so it is refused."""
    wide = '<w:gridSpan w:val="2"/>'
    xml = doc(tbl(tr(tc("a", wide), tc("b"), tc("c")),
                  tr(tc("d", wide), tc("e"), tc("f")),
                  tr(tc("g"), tc("h"), tc("i"),
                     trpr='<w:gridBefore w:val="1"/>'), grid=4))

    with pytest.raises(AnchorError, match=r"row 2.*w:gridBefore"):
        tables.regrid(xml, only(xml))


# --- tables-6: set_decimals reaches every cell, whatever the grid says ------

ESTIMATES = (tr(tc("Var"), tc("Coef"), tc("SE")),
             tr(tc("Age"), tc("0.12345"), tc("0.04711")))


@pytest.mark.parametrize("grid", [None, 2, 3])
def test_set_decimals_does_not_stop_where_the_tblGrid_stops(grid):
    """The walk was truncated to the declared grid: with no `w:tblGrid`
    nothing was rewritten and the report said (0, 0); with a grid one
    column short the coefficient was rounded and the standard error
    beside it was not — the mixed precision this function removes."""
    xml = doc(tbl(*ESTIMATES, grid=grid))

    out, report = tables.set_decimals(xml, only(xml), 2)

    assert only(out).rows[1] == ["Age", "0.12", "0.05"]
    assert (report.changed, report.unchanged) == (2, 0)


def test_set_decimals_by_column_needs_no_grid_either():
    """A column is counted in spans, which a row states by itself."""
    xml = doc(tbl(*ESTIMATES, grid=None))

    out, report = tables.set_decimals(xml, only(xml), 2, columns=[2])

    assert only(out).rows[1] == ["Age", "0.12345", "0.05"]
    assert report.changed == 1


# --- tables-7: and rounds a decimal COMMA when it is told the mark is one ----

RUSSIAN = doc(tbl(tr(tc("Показатель"), tc("Коэф."), tc("N")),
                  tr(tc("Возраст"), tc("0,02774"), tc("1 234,5")),
                  tr(tc("Доход"), tc(p(r("−1,6601"), r("**", SUP))),
                     tc("(0,0165)"))))


def test_set_decimals_rounds_a_DECIMAL_COMMA_table():
    """`parse_number` and `update` have read "0,31" as 0.31 since
    2026-09-23. This asked for a point, found none in a Russian table,
    and reported (0, 0) — nothing to do. It can be told now."""
    out, report = tables.set_decimals(RUSSIAN, only(RUSSIAN), 3, decimal=",")

    assert only(out).rows[1:] == [["Возраст", "0,028", "1 234,500"],
                                  ["Доход", "−1,660**", "(0,017)"]]
    assert runs_of(out, 2, 1) == [("−1,660", False), ("**", True)]
    assert (report.changed, report.midpoints) == (4, ["(0,0165)"])


def test_set_decimals_twice_on_a_decimal_comma_table_is_once():
    once, _ = tables.set_decimals(RUSSIAN, only(RUSSIAN), 3, decimal=",")

    twice, report = tables.set_decimals(once, only(once), 3, decimal=",")

    assert twice == once
    assert (report.changed, report.unchanged) == (0, 4)


def test_a_comma_in_a_decimal_POINT_table_is_still_not_a_decimal():
    """"1,234" beside "0.25" is a count. It has no decimal point, so it
    is left exactly as it was — the rule the comma reading must not
    loosen."""
    xml = doc(tbl(tr(tc("Var"), tc("Coef"), tc("N")),
                  tr(tc("Age"), tc("0.2512"), tc("1,234"))))

    out, report = tables.set_decimals(xml, only(xml), 2)

    assert only(out).rows[1] == ["Age", "0.25", "1,234"]
    assert report.changed == 1


def table_of(*rows: list[str]) -> str:
    return doc(tbl(*[tr(*[tc(c) for c in row]) for row in rows]))


#: Three tables no vote reads right (second recheck of 2026-12-20).
COUNTS_WITH_A_LIST = table_of(["Group", "N", "(%)"],
                              ["Models 1,2", "1,234", "(12.5)"],
                              ["1,2", "143,070", "(87.5)"],
                              ["Total", "144,304", "(100.0)"])
COUNTS_BY_AGE_BAND = table_of(["Age", "N", "n"],
                              ["18,24", "1,234", "143,070"],
                              ["25,34", "2,345", "12"])
NUMBERED_LABELS = table_of(["1.1 Мужчины", "0,02774", "1,6601"],
                           ["1.2 Женщины", "0,04711", "0,31999"])
DATED_HEADER = table_of(["v", "01.01.2020", "01.01.2021"],
                        ["a", "0,02774", "1,6601"],
                        ["b", "0,04711", "0,31999"])


@pytest.mark.parametrize("xml", [COUNTS_BY_AGE_BAND, NUMBERED_LABELS,
                                 DATED_HEADER, RUSSIAN])
def test_set_decimals_touches_NO_comma_unless_told_the_mark_is_one(xml):
    """The default is what it always was: a number is rounded only if
    it carries a decimal POINT. Two attempts to read the mark off the
    table each got one of these wrong — age bands "18,24" made a count
    table a decimal one ("1,234" → "1,23"), and numbered labels
    "1.1 …" made a decimal-comma table a point one — so nothing is
    read off the table any more."""
    out, report = tables.set_decimals(xml, only(xml), 2)

    assert (out, report.changed) == (xml, 0)


def test_the_default_still_rounds_the_points_of_a_table_that_has_commas():
    out, report = tables.set_decimals(COUNTS_WITH_A_LIST,
                                      only(COUNTS_WITH_A_LIST), 2)

    assert only(out).rows[1:] == [["Models 1,2", "1,234", "(12.50)"],
                                  ["1,2", "143,070", "(87.50)"],
                                  ["Total", "144,304", "(100.00)"]]
    assert report.changed == 3


@pytest.mark.parametrize(("xml", "rows"), [
    (NUMBERED_LABELS, [["1.1 Мужчины", "0,03", "1,66"],
                       ["1.2 Женщины", "0,05", "0,32"]]),
    (DATED_HEADER, [["v", "01.01.2020", "01.01.2021"],
                    ["a", "0,03", "1,66"], ["b", "0,05", "0,32"]]),
])
def test_decimal_COMMA_rounds_the_commas_and_leaves_the_points(xml, rows):
    out, report = tables.set_decimals(xml, only(xml), 2, decimal=",")

    assert only(out).rows == rows
    assert report.changed == 4


def test_decimal_comma_leaves_a_decimal_POINT_cell_as_it_was():
    xml = table_of(["Var", "b", "t"], ["Age", "0,3149", "2.5512"])

    out, report = tables.set_decimals(xml, only(xml), 2, decimal=",")

    assert only(out).rows[1] == ["Age", "0,31", "2.5512"]
    assert report.changed == 1


@pytest.mark.parametrize("mark", ["", ";", "comma", None, ", "])
def test_set_decimals_refuses_a_decimal_mark_that_is_neither(mark):
    with pytest.raises(ValueError, match="decimal must be"):
        tables.set_decimals(RUSSIAN, only(RUSSIAN), 2, decimal=mark)


# --- tables-8: an empty cell is usually a SELF-CLOSING paragraph ------------

def gaps(empty: str) -> str:
    """A table with one empty cell, its paragraph spelled `empty`."""
    return doc(tbl(tr(tc("Var"), tc("(1)")),
                   tr(tc("Age"), f"<w:tc>{empty}</w:tc>"),
                   tr(tc("N"), tc("100")), grid=2))


EMPTY_PARAGRAPHS = ["<w:p/>", '<w:p w:rsidR="00AB12CD"/>', "<w:p></w:p>"]
HOUSE_MARK = ('<w:pPr><w:spacing w:after="0" w:line="240" '
              'w:lineRule="auto"/><w:rPr><w:rFonts w:ascii="Arial Narrow" '
              'w:hAnsi="Arial Narrow" w:cs="Arial Narrow" '
              'w:eastAsia="Arial Narrow"/><w:sz w:val="20"/>'
              '<w:szCs w:val="20"/></w:rPr></w:pPr>')


@pytest.mark.parametrize("empty", EMPTY_PARAGRAPHS)
def test_house_gives_an_EMPTY_cell_its_paragraph_default(empty):
    """The default goes on the paragraph mark "because an empty cell has
    no run to carry it" — and the walk that put it there could not see
    `<w:p/>`, which is how an empty cell is nearly always written. The
    gap stayed at the document's face and spacing, and whatever was
    typed or written into it later printed in them."""
    xml = gaps(empty)

    out, report = tables.house(xml, only(xml))

    opening = empty.replace("></w:p>", ">").replace("/>", ">")
    assert cell_xml(out, 1, 1) == f"<w:tc>{opening}{HOUSE_MARK}</w:p></w:tc>"
    assert report.paragraphs == 6


@pytest.mark.parametrize("empty", EMPTY_PARAGRAPHS)
def test_a_value_written_into_a_housed_gap_is_in_the_house_face(empty):
    xml = gaps(empty)
    housed, _ = tables.house(xml, only(xml))

    out = tables.set_cell(housed, only(housed), 1, 1, "0.32")

    (run,) = RUN_RE.findall(cell_xml(out, 1, 1))
    assert 'w:ascii="Arial Narrow"' in run and '<w:sz w:val="20"/>' in run


@pytest.mark.parametrize("empty", EMPTY_PARAGRAPHS)
def test_keep_together_and_align_reach_an_empty_cell_too(empty):
    xml = gaps(empty)

    kept, changed = tables.keep_together(xml, only(xml))
    ruled, _ = tables.booktabs(xml, only(xml), align="center")

    assert "<w:keepNext/>" in cell_xml(kept, 1, 1)
    assert changed == 4                     # every paragraph of rows 0, 1
    assert '<w:jc w:val="center"/>' in cell_xml(ruled, 1, 1)


def test_keep_together_leaves_the_LAST_rows_empty_paragraph_as_written():
    """Nothing is written to the last row, so nothing in it is respelled
    either: an edit changes the bytes it edits and no others."""
    xml = doc(tbl(tr(tc("Var"), tc("(1)")), tr(tc("N"), "<w:tc><w:p/></w:tc>"),
                  grid=2))

    out, _ = tables.keep_together(xml, only(xml))

    assert cell_xml(out, 1, 1) == "<w:tc><w:p/></w:tc>"


# --- tables-9: the stars are where the TEXT says, not in the last run -------

SPLIT_STARS = doc(tbl(
    tr(tc("Var"), tc("Coef")),
    tr(tc("Age"), tc(p(r("0.25**"), r("*")))),       # a star added later
    tr(tc("Educ"), tc(p(r("0.10*"), r(" ")))),       # a run of one space
    tr(tc("Inc"), tc(p(r("0.31"), r("*"), r("*")))), grid=2))


def test_superscript_stars_raises_stars_Word_split_across_runs():
    """Word starts a new run wherever an edit did. Only the LAST run was
    read: "0.25**" + "*" came back two stars full size and one raised
    (and counted as converted), and a trailing run of one space hid the
    star before it altogether."""
    out, count = tables.superscript_stars(SPLIT_STARS, only(SPLIT_STARS))

    assert runs_of(out, 1, 1) == [("0.25", False), ("**", True), ("*", True)]
    assert runs_of(out, 2, 1) == [("0.10", False), ("*", True), (" ", False)]
    assert runs_of(out, 3, 1) == [("0.31", False), ("*", True), ("*", True)]
    assert count == 3
    assert [row[1] for row in only(out).rows] == [
        row[1] for row in only(SPLIT_STARS).rows]


def test_superscript_stars_over_split_runs_twice_is_once():
    once, _ = tables.superscript_stars(SPLIT_STARS, only(SPLIT_STARS))

    twice, count = tables.superscript_stars(once, only(once))

    assert (twice, count) == (once, 0)


def test_a_star_run_already_raised_is_left_and_the_one_before_it_is_not():
    """Half converted — by the old pass, or by hand: the raised run is
    not touched and the stars still full size beside the number are."""
    xml = doc(tbl(tr(tc("Var"), tc("Coef")),
                  tr(tc("Age"), tc(p(r("0.25**"), r("*", SUP)))), grid=2))

    out, count = tables.superscript_stars(xml, only(xml))

    assert runs_of(out, 1, 1) == [("0.25", False), ("**", True), ("*", True)]
    assert count == 1
    assert out.count(r("*", SUP)) == 1


# --- tables-10: w:bottom has a place among the edges it joins ---------------

def edge_order(xml: str, row: int, col: int) -> list[str]:
    borders = re.search(r"<w:tcBorders>(.*?)</w:tcBorders>",
                        cell_xml(xml, row, col))
    assert borders is not None
    return re.findall(r"<w:(\w+)\b", borders.group(1))


@pytest.mark.parametrize(("edges", "order"), [
    ('<w:top w:val="single" w:sz="4"/><w:left w:val="nil"/>'
     '<w:bottom w:val="nil"/><w:right w:val="nil"/>',
     ["top", "left", "bottom", "right"]),
    ('<w:start w:val="nil"/><w:end w:val="nil"/>',
     ["start", "bottom", "end"]),
    ('<w:top w:val="nil"/><w:insideH w:val="nil"/>',
     ["top", "bottom", "insideH"]),
    ('<w:top w:val="nil"/><w:left w:val="nil"/>',
     ["top", "left", "bottom"]),
])
def test_bottom_border_writes_w_bottom_in_its_SCHEMA_slot(edges, order):
    """CT_TcBorders is a sequence — top, start|left, bottom, end|right,
    insideH … — and the edge was appended after whatever the cell kept,
    so a boxed cell came out top, left, right, bottom: the order `_SIDES`
    records Word repairing in every booktabs table until 2026-11-03."""
    boxed = f"<w:tcBorders>{edges}</w:tcBorders>"
    xml = doc(tbl(tr(tc("a"), tc("b")), tr(tc("c", boxed), tc("d", boxed)),
                  grid=2))

    out, changed = tables.bottom_border(xml, only(xml))

    assert edge_order(out, 1, 0) == edge_order(out, 1, 1) == order
    assert changed == 2
    assert out.count("<w:bottom ") == 2     # the old edge went


def test_bottom_border_after_booktabs_keeps_the_order_booktabs_wrote():
    xml = doc(tbl(tr(tc("a"), tc("b")), tr(tc("c"), tc("d")), grid=2))
    ruled, _ = tables.booktabs(xml, only(xml), bottom="single")

    out, changed = tables.bottom_border(ruled, only(ruled))

    assert edge_order(out, 1, 0) == ["top", "left", "bottom", "right"]
    assert 'w:bottom w:val="double"' in cell_xml(out, 1, 0)
    assert changed == 2


# --- tables-11: an SE line that is there but blank is still the SE line -----

ITALIC = "<w:i/>"
SE_LINE = p(r("("), r("0.05", ITALIC), r(")"))


def cell_lines(xml: str, row: int, col: int) -> list[list[tuple[str, bool]]]:
    """Every paragraph of the cell, as its printing runs (text, italic)."""
    return [[(visible_text(m.group(0)), ITALIC in m.group(0))
             for m in RUN_RE.finditer(para.group(0))
             if visible_text(m.group(0))]
            for para in PARA_RE.finditer(cell_xml(xml, row, col))]


def test_set_result_writes_the_SE_into_a_blank_second_line():
    """A coefficient not estimated before: the cell has its two
    paragraphs and nothing in them. Only PRINTING lines were counted, so
    the cell "had one line", a new SE paragraph went in after it and the
    blank one stayed below — three paragraphs, a row one line taller."""
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(p(r("")) + p(r("")))), grid=2))

    out = tables.set_result(xml, only(xml), 1, 1, "0.31", stars="**",
                            se="0.04")

    assert cell_lines(out, 1, 1) == [[("0.31", False), ("**", False)],
                                     [("(0.04)", False)]]


def test_set_result_refills_an_SE_line_that_flatten_emptied():
    """`set_cell(flatten=True)` blanks the SE line and leaves its three
    runs. The line is used again, and the SE is dressed as a NEW line's
    would be — one run, in the number's properties — because a blank
    paragraph's runs say nothing reliable about what they were for."""
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(p(r("0.25")) + SE_LINE)), grid=2))
    flat = tables.set_cell(xml, only(xml), 1, 1, "0.26", flatten=True)
    assert cell_lines(flat, 1, 1) == [[("0.26", False)], []]

    out = tables.set_result(flat, only(flat), 1, 1, "0.27", se="0.06")

    assert cell_lines(out, 1, 1) == [[("0.27", False)], [("(0.06)", False)]]
    assert len(RUN_RE.findall(cell_xml(out, 1, 1))) == 2


SMALL_TYPE = '<w:sz w:val="20"/>'


@pytest.mark.parametrize("spacer", ['<w:sz w:val="2"/>', SUP,
                                    "<w:vanish/>"])
def test_a_blank_lines_OWN_run_properties_do_not_dress_the_SE(spacer):
    """The blank paragraph is a 1 pt spacer, or its run is raised, or
    hidden: written into that run, the SE printed in 1 pt (recheck of
    2026-12-20). The reused line gets the run a new line would have."""
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(p(r("0.32", SMALL_TYPE))
                                   + p(r("", spacer)))), grid=2))

    out = tables.set_result(xml, only(xml), 1, 1, "0.35", se="0.051")

    assert cell_xml(out, 1, 1) == (
        "<w:tc>" + p(r("0.35", SMALL_TYPE)) + p(r("(0.051)", SMALL_TYPE))
        + "</w:tc>")


CENTRED = '<w:pPr><w:jc w:val="center"/></w:pPr>'


@pytest.mark.parametrize("other", [
    '<w:pPr><w:spacing w:line="20" w:lineRule="exact"/></w:pPr>',
    '<w:pPr><w:jc w:val="left"/></w:pPr>',
    '<w:pPr><w:pStyle w:val="Spacer"/><w:jc w:val="center"/></w:pPr>',
    "",
])
def test_a_blank_line_set_UNLIKE_the_number_is_not_the_SE_line(other):
    """The blank paragraph is an exact 1 pt line, or left-aligned under
    a centred number: reused, the SE sat in a 1 pt uncentred line
    (second recheck of 2026-12-20). A line is added as it always was,
    in the number's paragraph properties, and the spacer is left."""
    spacer = f"<w:p>{other}{r('')}</w:p>"
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(f"<w:p>{CENTRED}{r('0.32')}</w:p>"
                                   + spacer)), grid=2))

    out = tables.set_result(xml, only(xml), 1, 1, "0.35", se="0.051")

    assert cell_xml(out, 1, 1) == (
        f"<w:tc><w:p>{CENTRED}{r('0.35')}</w:p>"
        f"<w:p>{CENTRED}{r('(0.051)')}</w:p>{spacer}</w:tc>")


def test_a_blank_line_set_LIKE_the_number_is_reused_whatever_its_rsid():
    """Equal means the paragraph's own settings: a save stamps each
    paragraph with its own rsid, and the mark of an empty paragraph
    often carries a size of its own. Neither is a difference."""
    mark = '<w:rPr><w:sz w:val="18"/></w:rPr>'
    blank = (f'<w:p w:rsidR="00AB12CD"><w:pPr><w:jc w:val="center"/>{mark}'
             f"</w:pPr>{r('')}</w:p>")
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(
                      f'<w:p w:rsidR="00EF3456">{CENTRED}{r("0.32")}</w:p>'
                      + blank)), grid=2))

    out = tables.set_result(xml, only(xml), 1, 1, "0.35", se="0.051")

    assert cell_xml(out, 1, 1) == (
        f'<w:tc><w:p w:rsidR="00EF3456">{CENTRED}{r("0.35")}</w:p>'
        + blank.replace(r(""), r("(0.051)")) + "</w:tc>")


def test_the_SE_does_not_go_into_a_table_NESTED_in_the_cell():
    """One printing line, then a nested table with a blank cell: the
    search for a blank second line walked into the inner table and the
    SE was written there. Only the cell's own paragraphs are its lines."""
    inner = "<w:tbl><w:tr><w:tc>" + p(r("")) + "</w:tc></w:tr></w:tbl>"
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(p(r("0.32")) + inner + "<w:p/>")),
                  grid=2))

    out = tables.set_result(xml, tables.read_all(xml)[0], 1, 1, "0.35",
                            se="0.051")

    t = tables.read_all(out)[0]
    cell = tables.cells_of(tables.rows_of(out[t.start:t.end])[1].group(0))[1]
    assert cell.group(0) == (
        "<w:tc>" + p(r("0.35")) + p(r("(0.051)")) + inner + "<w:p/></w:tc>")


def test_a_blank_line_holding_more_than_runs_is_left_and_a_line_added():
    """A bookmark in the blank paragraph: rewriting its content would
    drop the anchor, so the paragraph is left alone, as before."""
    mark = '<w:bookmarkStart w:id="7" w:name="se"/><w:bookmarkEnd w:id="7"/>'
    blank = f"<w:p>{mark}{r('')}</w:p>"
    xml = doc(tbl(tr(tc("Var"), tc("(1)")),
                  tr(tc("Age"), tc(p(r("0.32")) + blank)), grid=2))

    out = tables.set_result(xml, only(xml), 1, 1, "0.35", se="0.051")

    assert cell_xml(out, 1, 1) == (
        "<w:tc>" + p(r("0.35")) + p(r("(0.051)")) + blank + "</w:tc>")


def test_set_result_still_adds_the_line_a_one_paragraph_cell_lacks():
    xml = doc(tbl(tr(tc("Var"), tc("(1)")), tr(tc("Age"), tc("0.25")),
                  grid=2))

    out = tables.set_result(xml, only(xml), 1, 1, "0.27", se="0.06")

    assert cell_lines(out, 1, 1) == [[("0.27", False)], [("(0.06)", False)]]


# --- tables-12: the caption `house` keeps is the one `by_caption` finds -----

SMALL = tbl(tr(tc("Country"), tc("AFI")), tr(tc("Poland"), tc("0.31")),
            grid=2)


def kept(xml: str) -> list[str]:
    """The text of every paragraph above the table carrying keepNext."""
    return [visible_text(m.group(0))
            for m in PARA_RE.finditer(xml[:only(xml).start])
            if "<w:keepNext/>" in m.group(0)]


@pytest.mark.parametrize("writer", [tables.house, tables.keep_together])
def test_a_caption_cross_referenced_in_prose_is_still_ONE_caption(writer):
    """House style ends a sentence "… as shown in Table 3." above the
    caption "Table 3. …", and `by_caption("Table 3.")` reads past it.
    These two counted paragraphs CONTAINING the string, found two, and
    refused the table `by_caption` had just handed them."""
    xml = doc(p(r("The gap narrows, as shown in Table 3.")),
              p(r("Table 3. Age-friendliness by country")), SMALL)

    out, _ = writer(xml, tables.by_caption(xml, "Table 3."),
                    caption="Table 3.")

    assert kept(out) == ["Table 3. Age-friendliness by country"]


PREFIXED = ["Appendix Table 3. Robustness",
            "Supplementary Table 3. Robustness",
            "Online Appendix Table 3. Robustness",
            "Panel B of Table 3. Robustness", "Notes to Table 3. Robustness",
            "Продолжение: Table 3. Robustness"]


@pytest.mark.parametrize("writer", [tables.house, tables.keep_together])
@pytest.mark.parametrize("appendix", PREFIXED)
def test_the_callers_OWN_words_decide_which_caption_it_named(writer, appendix):
    """The string is in one paragraph of the document, and that is not
    the one in caption form for "Table 3": a word stands in front of the
    label. The first version of the tables-12 fix read only the label
    and the number out of the string, found "Table 3. Main results" and
    put the keepNext there — the wrong caption, with no error. A
    paragraph in caption form counts only if it holds what was asked."""
    xml = doc(p(r("Table 3. Main results")), SMALL, p(r("Some prose.")),
              p(r(appendix)), SMALL)
    last = tables.read_all(xml)[-1]

    out, _ = writer(xml, last, caption="Table 3. Robustness")

    assert [visible_text(m.group(0)) for m in PARA_RE.finditer(out)
            if "<w:keepNext/>" in m.group(0) and "Table 3" in m.group(0)
            ] == [appendix]


def test_a_caption_spelled_otherwise_than_asked_is_not_guessed_at():
    """Asked for "Table 4." where the caption reads "Table 4: …", the one
    paragraph holding the string is the sentence, and it is taken, as
    before the review: reading the label and number alone is what chose
    the wrong caption above. Spell the caption as the paper does."""
    xml = doc(p(r("Estimates are in Table 4.")),
              p(r("Table 4: Robustness")), SMALL)

    asked, _ = tables.house(xml, only(xml), caption="Table 4.")
    spelled, _ = tables.house(xml, only(xml), caption="Table 4:")

    assert kept(asked) == ["Estimates are in Table 4."]
    assert kept(spelled) == ["Table 4: Robustness"]


def test_a_caption_given_by_a_unique_part_of_its_text_is_found_as_before():
    xml = doc(p(r("Table 3. Age-friendliness by country")), SMALL)

    out, _ = tables.house(xml, only(xml), caption="friendliness by")

    assert kept(out) == ["Table 3. Age-friendliness by country"]


def test_two_captions_of_one_number_are_still_refused():
    """A list of tables repeats the caption. Nothing says which is
    meant, so the old refusal stands."""
    xml = doc(p(r("Table 3. Age-friendliness by country")),
              p(r("Table 3. Age-friendliness by country")), SMALL)

    with pytest.raises(AnchorError, match="matched 2 paragraphs"):
        tables.house(xml, only(xml), caption="Table 3.")


# --- tables-13: a space joins digits only where it groups thousands ---------

@pytest.mark.parametrize(("text", "value"), [
    ("125 45", 125.0),              # two lines of one cell, joined
    ("2019 2020", 2019.0),
    ("12 345", 12345.0),            # thousands, as before
    ("1\u00a0234\u00a0567", 1234567.0),
    ("1 234,5", 1234.5),
    ("12 **", 12.0),
    ("5 persons", 5.0),
    ("12, 13", 12.0),
    (".25", 0.25),                  # Stata prints no leading zero
    ("−.25**", -0.25),
])
def test_parse_number_groups_by_three_and_reads_a_bare_point(text, value):
    """Any space joined digits, and `_cell_text` joins a cell's
    paragraphs with one: a cell of "125" over "45" read 12545."""
    assert tables.parse_number(text) == value


def test_a_cell_of_two_numbers_on_two_lines_reads_as_its_first():
    xml = doc(tbl(tr(tc(p(r("125")) + p(r("45")))), grid=1))

    assert only(xml).numbers() == [[125.0]]


def test_update_keeps_the_missing_leading_zero_of_a_bare_point_cell():
    """".25" was no number at all, so 0.3 was written "0.3" by the
    no-shape fallback. It has a shape — two places, no zero."""
    xml = doc(tbl(tr(tc("Var"), tc("b"), tc("c")),
                  tr(tc("Age"), tc(".25"), tc("−.25**"))))

    out, _ = tables.update(xml, only(xml), [[0.3, -0.5]], col0=1)
    more, _ = tables.update(xml, only(xml), [[1.3, 0.25]], col0=1)

    assert only(out).rows[1] == ["Age", ".30", "−.50**"]
    assert only(more).rows[1] == ["Age", "1.30", ".25**"]


def test_superscript_stars_still_reads_a_bare_point_number():
    xml = doc(tbl(tr(tc("Var"), tc("b")), tr(tc("Age"), tc(".25**")),
                  grid=2))

    out, count = tables.superscript_stars(xml, only(xml))

    assert (runs_of(out, 1, 1), count) == ([(".25", False), ("**", True)], 1)


# --- tables-14c: a number is a number whoever made it -----------------------

def test_update_takes_the_numbers_numpy_hands_out_of_an_array():
    """`df.values.tolist()` converts; `df.iloc[0, 1]`, `arr.mean()` and
    a float32 column do not, and each was a TypeError naming "int64"."""
    np = pytest.importorskip("numpy")
    xml = doc(tbl(tr(tc("Var"), tc("N"), tc("b")),
                  tr(tc("Age"), tc("1,200"), tc("0.25**"))))

    out, changes = tables.update(
        xml, only(xml), [[np.int64(3400), np.float32(0.5)]], col0=1)

    assert only(out).rows[1] == ["Age", "3,400", "0.50**"]
    assert [c.moved for c in changes] == [2200.0, 0.25]


def test_update_takes_any_real_number_and_still_refuses_what_is_not_one():
    xml = doc(tbl(tr(tc("Var"), tc("N"), tc("b")),
                  tr(tc("Age"), tc("1,200"), tc("0.25**"))))

    out, _ = tables.update(xml, only(xml), [[Fraction(3400), Fraction(1, 2)]],
                           col0=1)

    assert only(out).rows[1] == ["Age", "3,400", "0.50**"]
    with pytest.raises(TypeError, match="not complex"):
        tables.update(xml, only(xml), [[1j]], col0=1)


# --- tables-14b: a row of tick marks is not a blank row ---------------------

TICK = '<w:p><w:r><w:sym w:font="Wingdings" w:char="F0FC"/></w:r></w:p>'


def test_drop_blank_rows_keeps_a_row_whose_content_is_a_SYMBOL():
    """Insert > Symbol writes `w:sym`, which has no `w:t`: the "Country
    FE ✓ ✓" row of a regression table whose label sits in a merged cell
    above reads as no text at all, and it was deleted as a spacer."""
    xml = doc(tbl(tr(tc("Var"), tc("(1)"), tc("(2)")),
                  tr(tc(""), tc(""), tc("")),
                  tr(tc("Age"), tc("0.25"), tc("0.31")),
                  tr(tc(""), tc(TICK), tc(TICK)),
                  tr(tc("N"), tc("100"), tc("120"))))

    out, gone = tables.drop_blank_rows(xml, only(xml))

    assert gone == [1]
    assert out.count("<w:sym ") == 2
    assert [row[0] for row in only(out).rows] == ["Var", "Age", "", "N"]
