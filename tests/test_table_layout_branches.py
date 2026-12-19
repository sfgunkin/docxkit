"""The branches of `_table_layout` no fixture happened to produce.

A cosmic-ray pass over the module (2,217 mutants, 592 survivors) and
coverage agreed on where to look: six lines the whole suite never
executed, and a cluster of 34 survivors in `_set_jc` sitting on the one
alignment path a real manuscript takes most often — a paragraph that HAS
properties but states no `w:jc`.

The fixtures wrote paragraphs with no `w:pPr` at all, or with an
alignment already set. Word writes neither: a table cell out of a real
paper carries a `w:pStyle`, sometimes a `w:rPr`, and no alignment until
something sets one.
"""
from __future__ import annotations

import re

import pytest
from conftest import NS
from lxml import etree

from docxkit import tables
from docxkit._table_layout import (
    _AFTER_TBLLAYOUT,
    _AFTER_TBLW,
    _TBLLAYOUT_RE,
    _TBLW_RE,
    _alignment,
    _bump,
    _cell_extents,
    _check_rule,
    _divide_pinned,
    _Face,
    _house_run,
    _keep_with_table,
    _own_tblpr,
    _round_to,
    _set_borders,
    _set_jc,
    _set_span,
    _set_tbl_pr,
    _set_tc_w,
    _snap,
    _to_places,
    _water_fill,
)
from docxkit.errors import AnchorError

FIXED = '<w:tblLayout w:type="fixed"/>'
W_URI = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W = "{" + W_URI + "}"


def doc(body: str) -> str:
    return f"<w:document {NS}><w:body>{body}</w:body></w:document>"


def cell(text: str, *, w: int = 1000) -> str:
    return (f'<w:tc><w:tcPr><w:tcW w:w="{w}" w:type="dxa"/></w:tcPr>'
            f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>")


# ------------------------------------------- an empty properties element --


# --- _snap: the spanning-header path, which nothing reached -------------
#
# 83 of this module's survivors are in `_snap`, and one line in `regrid`
# says why: it computes `_snap(...)` for every row and THEN returns the
# document unchanged when `n == k and ragged == 0`. The suite's
# spanning-header test builds a grid that is already canonical, so the
# spans it asserts on are the ones its own fixture wrote — the
# assertion runs, reads the input back, and cannot fail whatever `_snap`
# answered (found 2026-09-18, while none of the 83 would die).
#
# So the mapping is asserted directly, and once end to end through a
# grid that really is collapsed. The cases are chosen for the arithmetic
# rather than for the shape: one where the nearest cut is not the first,
# one where the RIGHT bound binds (the true nearest column is forbidden,
# because the cells after this one need room), and one where the LEFT
# bound binds (the nearest column is taken, and a second cell there
# would be zero-width, which Word drops).


@pytest.mark.parametrize("label,spans,cuts,k,wanted", [
    ("a row with one cell per column maps across", [3, 1, 2], [1, 2, 3], 3,
     [1, 1, 1]),
    ("the nearest cut is the second", [5, 5], [1, 5, 10], 3, [2, 1]),
    ("three cells over four columns", [1, 4, 9], [1, 5, 10, 14], 4,
     [1, 1, 2]),
    ("the RIGHT bound binds", [13, 1], [1, 5, 10, 14], 4, [3, 1]),
    ("the LEFT bound binds", [4, 1, 9], [1, 5, 10, 14], 4, [2, 1, 1]),
    ("one cell covers the table", [14], [1, 5, 10, 14], 4, [4]),
    # A cut EQUIDISTANT from two canonical ones: the tie goes to the
    # smaller column, which is what `(abs(...), j)` says and what keeps
    # a header from drifting right one column at a time. It is also the
    # only shape that can tell a DISTANCE from a bitwise answer that
    # happens to order the near cuts the same way most of the time.
    ("a tie goes to the LEFT column", [8, 4], [7, 9, 12], 3, [1, 2]),
    # and an accumulator that starts at one instead of zero puts every
    # cut a column to the right, which only shows where the tie is
    ("the cuts are counted from zero", [3, 11], [1, 5, 10, 14], 4,
     [1, 3]),
])
def test_a_spanning_header_snaps_to_the_canonical_cuts(label, spans, cuts,
                                                       k, wanted):
    assert _snap(spans, cuts, k) == wanted, label


def test_every_snapped_cell_covers_at_least_ONE_column():
    """The invariant behind the bounds: a snap that gave two cells the
    same boundary produces a zero-width cell, and Word drops it — the
    row then has fewer cells than it was written with, silently."""
    for spans, cuts, k in (([4, 1, 9], [1, 5, 10, 14], 4),
                           ([5, 5], [1, 5, 10], 3),
                           ([1, 1, 12], [1, 5, 10, 14], 4),
                           # a FOUR-cell header, where the room left for
                           # the cells still to come is counted twice
                           # over: one cell short of the end, and the
                           # last cut close to the table's right edge
                           ([1, 1, 12, 1], [1, 3, 6, 10, 15], 5)):
        out = _snap(spans, cuts, k)
        assert min(out) >= 1, (spans, out)
        assert sum(out) == k, (spans, out)
        assert len(out) == len(spans), (spans, out)


def test_a_row_with_MORE_cells_than_the_table_has_columns_is_refused():
    """Collapsing it would have to merge two cells and lose one's
    content, so it is a refusal rather than a guess."""
    with pytest.raises(AnchorError, match="no mapping can be inferred"):
        _snap([1, 1, 1, 1], [1, 2, 3], 3)


def _tc(text: str, span: int | None = None) -> str:
    props = f'<w:gridSpan w:val="{span}"/>' if span else ""
    tcpr = f"<w:tcPr>{props}</w:tcPr>" if props else ""
    return (f"<w:tc>{tcpr}<w:p><w:r><w:rPr>"
            f'<w:rFonts w:ascii="Times New Roman" '
            f'w:hAnsi="Times New Roman"/><w:sz w:val="20"/></w:rPr>'
            f"<w:t>{text}</w:t></w:r></w:p></w:tc>")


def test_a_snapped_header_reaches_the_DOCUMENT_when_the_grid_collapses():
    """End to end, on the shape the suite was missing: ten grid columns
    describing three real ones, and a two-cell header over them. The
    grid is rewritten here, so what `_snap` answered is what Word will
    read — which is the half the existing test cannot see, since a table
    already on its own grid comes back untouched."""
    import re

    grid = [900] + [300] * 8 + [700]
    header = f"<w:tr>{_tc('')}{_tc('Both groups', 9)}</w:tr>"
    body = "".join(
        f"<w:tr>{_tc(f'var{i}')}{_tc('0.1', 4)}{_tc('0.2', 5)}</w:tr>"
        for i in range(4))
    xml = (f"<w:document {NS}><w:body><w:tbl>"
           f'<w:tblPr><w:tblW w:w="{sum(grid)}" w:type="dxa"/></w:tblPr>'
           "<w:tblGrid>"
           + "".join(f'<w:gridCol w:w="{w}"/>' for w in grid)
           + f"</w:tblGrid>{header}{body}</w:tbl></w:body></w:document>")

    out, report = tables.regrid(xml, tables.read_all(xml)[0])

    assert (report.before, report.after) == (10, 3)
    first_row = re.search(r"<w:tr\b.*?</w:tr>", out, re.DOTALL)
    assert first_row is not None
    spans = [int(m.group(1)) for m in
             re.finditer(r'<w:gridSpan w:val="(\d+)"/>', first_row.group(0))]
    assert spans == [2], "the header's second cell covers the last two"


# --- _water_fill: the branch that makes it not an equal division --------
#
# Coverage answers the question the survivor list asks: lines 696-700 of
# `_table_layout` never ran under this harness, so `_water_fill`'s
# distinguishing case — a column needing MORE than an equal share takes
# its need and the rest re-divide — was unreached rather than untested.
# It is the case the docstring is about: "Percentage Points gained"
# wants 2,287 dxa where an equal share is 908, and an equal division
# wraps it to three lines to give six siblings room they do not need.
#
# The same shape as `_snap` in this module and `regrid` above it: a
# whole function's worth of survivors usually means the line never ran.


@pytest.mark.parametrize("label,budget,needs,wanted", [
    ("homogeneous columns ARE an equal division", 3000, [500, 500, 500],
     [1000, 1000, 1000]),
    # the remainder of the integer division has to land somewhere:
    # dropping it leaves the table narrower than its own tblW
    ("the remainder lands on the first column", 1000, [100, 100, 100],
     [334, 333, 333]),
    ("a column over its share takes its NEED", 3000, [2287, 200, 200, 200],
     [2287, 238, 238, 237]),
    ("and the rest re-divide, round after round", 3100,
     [2000, 900, 100, 100], [2000, 900, 100, 100]),
    ("one column takes the lot", 900, [100], [900]),
    # A column needing EXACTLY an equal share is not a hungry one: it
    # takes the share like its siblings, and the remainder of the
    # integer division is still there to be placed. Read as `>=` it
    # takes its need instead, the loop ends with `left` unspent, and the
    # table comes back a twip narrower than its own tblW.
    ("a need equal to the share is not over it", 1000, [333, 333, 333],
     [334, 333, 333]),
])
def test_water_fill_gives_a_hungry_column_its_need(label, budget, needs,
                                                   wanted):
    assert _water_fill(budget, needs) == wanted, label
    assert sum(_water_fill(budget, needs) or []) == budget, label


def test_water_fill_REFUSES_a_budget_that_cannot_meet_every_need():
    """None, and the caller then falls back to shaving — which is what
    `_divide` already does, so this says "not my case" rather than
    guessing at one."""
    assert _water_fill(500, [300, 300]) is None
    assert _water_fill(599, [300, 300]) is None
    assert _water_fill(600, [300, 300]) == [300, 300]


# --- _divide_pinned: the stub gets its one-line need --------------------


def test_the_PINNED_stub_gets_its_full_need_and_the_rest_share():
    """A row label broken in two costs a line on EVERY data row; a
    column heading broken in two costs one line once. Proportional
    division cannot express that — it gave Table A2's stub 797 dxa it
    had no use for, and shaved Table 2's to 1,627 against a need of
    2,093, wrapping country names on twenty rows."""
    pinned = _divide_pinned(
        [3000, 2000, 2000], [800, 400, 400], [2093, 900, 900],
        [True, True, True], 7000)
    assert pinned is not None, "pinning was refused"
    widths, cramped = pinned

    assert widths == [2093, 2454, 2453], "the stub is pinned, the rest even"
    assert sum(widths) == 7000
    assert cramped is False


def test_when_the_value_columns_will_not_FIT_they_are_shaved_not_refused():
    """The middle branch of `_divide`, over the reduced budget: every
    value column's FULL need does not fit beside the pinned stub, so
    they are shaved from full toward hard in proportion to the room
    each one has."""
    pinned = _divide_pinned(
        [3000, 2000, 2000], [800, 400, 400], [2093, 1800, 1800],
        [True, True, True], 5000)
    assert pinned is not None, "pinning was refused"
    widths, cramped = pinned

    assert widths == [2093, 1453, 1454]
    assert sum(widths) == 5000
    assert cramped is False, "shaved is not cramped: every hard minimum met"


def test_a_stub_and_ONE_value_column_is_enough_to_pin():
    """Two live columns is the smallest table with a stub to pin, and
    the refusal above it is written `< 2` — a two-column table of
    country names and one estimate is an ordinary shape, not an edge."""
    pinned = _divide_pinned(
        [3000, 2000], [800, 400], [2093, 900], [True, True],
        4000)
    assert pinned is not None, "pinning was refused"
    widths, cramped = pinned

    assert widths == [2093, 1907]
    assert cramped is False


def test_a_SPACER_column_keeps_its_width_and_is_out_of_the_budget():
    """`avail` is the total less the columns nothing fills — a spacer
    between two blocks of estimates keeps the width the grid gave it,
    and the division happens over what is left."""
    pinned = _divide_pinned(
        [3000, 2000, 500], [800, 400, 0], [2093, 900, 0],
        [True, True, False], 5500)
    assert pinned is not None, "pinning was refused"
    widths, _ = pinned

    assert widths == [2093, 2907, 500]
    assert sum(widths) == 5500
    assert widths[2] == 500, "the spacer is untouched"


def test_a_budget_that_EXACTLY_meets_the_hard_minima_is_not_refused():
    """The refusal is for a budget that leaves the value columns UNDER
    their unbreakable minima. Meeting them exactly is the tightest
    table that still sets, and `<=` would send it back to a division
    that gives the stub less than it needs."""
    pinned = _divide_pinned(
        [3000, 2000, 2000], [800, 400, 400], [2093, 1800, 1800],
        [True, True, True], 2893)
    assert pinned is not None, "pinning was refused"
    widths, _ = pinned

    assert widths == [2093, 400, 400]


def test_the_shave_is_PROPORTIONAL_to_the_room_each_column_has():
    """Shaved from full toward hard, in proportion to the distance
    between them — a column whose heading is nearly as wide as its
    content has little to give and is asked for little. Two columns
    with DIFFERENT room, because equal room cannot tell a difference
    from a sum or a product."""
    pinned = _divide_pinned(
        [3000, 2000, 2000], [800, 400, 1000], [2093, 1800, 1800],
        [True, True, True], 5000)
    assert pinned is not None, "pinning was refused"
    widths, _ = pinned

    assert widths == [2093, 1359, 1548]
    assert sum(widths) == 5000
    assert widths[1] < widths[2], "the column with more room gives more"


def test_a_stub_whose_line_cannot_fit_takes_ALL_the_values_leave():
    """Its whole line past the page beside the values' minima: the
    values get exactly those minima, the stub the rest, and the
    division says cramped. It returned None until 2026-12-11, and the
    ordinary division shaved the stub hardest (AFI r8, Table A7)."""
    assert _divide_pinned([3000, 2000, 2000], [800, 900, 900],
                          [2093, 1800, 1800], [True, True, True],
                          3000) == ([1200, 900, 900], True)


@pytest.mark.parametrize("label,need_h,need_f,filled,total", [
    ("the stub's own hard minimum does not fit beside the values'",
     [1300, 900, 900], [2093, 1800, 1800], [True, True, True], 3000),
    ("there is no value column to divide anything over",
     [800, 400], [2093, 900], [True, False], 5000),
])
def test_pinning_the_stub_is_REFUSED_rather_than_forced(label, need_h,
                                                        need_f, filled,
                                                        total):
    """None, and the caller keeps the ordinary division. Pinning a stub
    at the price of a value column's unbreakable minimum trades a wrap
    on the labels for a wrap in the numbers; where the stub cannot have
    even its own minimum, the ordinary division scales every column and
    says cramped itself."""
    grid = [3000, 2000, 2000][:len(need_h)]

    assert _divide_pinned(grid, need_h, need_f, filled, total) is None, label


# --- _to_places: the MIDPOINT flag, which nothing read ------------------
#
# The value is asserted all over `test_tables_decimals.py`; the second
# half of the answer — whether the number sat exactly on a midpoint, so
# that a reader knows the rounding was a coin flip resolved upwards —
# was asserted nowhere, and every mutant on the test that computes it
# survived.


@pytest.mark.parametrize("text,places,value,midpoint", [
    ("2.675", 2, "2.68", True),
    ("2.674", 2, "2.67", False),     # the digit is BELOW five
    ("2.676", 2, "2.68", False),     # and above it: neither is a midpoint
    ("2.6751", 2, "2.68", False),    # a five with something after it
    ("2.67500", 2, "2.68", True),    # a five with only zeros after it
    ("1234.5", 0, "1235", True),     # no decimals asked for
    ("1,234.567", 2, "1,234.57", False),   # the grouping is restored
])
def test_a_number_ON_the_midpoint_says_so(text, places, value, midpoint):
    """Quantized as a DECIMAL, never a float — `round(2.675, 2)` is 2.67
    because the binary value is under the midpoint — and the flag says
    which roundings a reader should look at twice."""
    assert _to_places(text, places) == (value, midpoint)


def test_a_whole_part_of_EXACT_groups_gets_no_leading_separator():
    """`_regroup` peels three digits off while MORE than three remain.
    Peeling while three remain takes the last group as well and leaves
    an empty one in front of it, which prints as a leading separator:
    "123,456.789" to two places came back ",123,456.79". The grouped
    case above has four digits, the length at which both readings stop
    together."""
    assert _to_places("123,456.789", 2) == ("123,456.79", False)


# --- _cell_extents: the measurements, and the driver text ---------------


def _cell(*runs: str) -> str:
    rpr = ('<w:rPr><w:rFonts w:ascii="Times New Roman" '
           'w:hAnsi="Times New Roman"/><w:sz w:val="20"/></w:rPr>')
    body = "".join(f"<w:r>{rpr}{r}</w:r>" for r in runs)
    return f"<w:tc><w:p>{body}</w:p></w:tc>"


TIMES_10PT = ("Times New Roman", 20)


def test_an_EMPTY_cell_measures_zero_and_says_nothing():
    """The accumulators start at zero, and a cell with no runs is what
    reads them back untouched — a table of estimates is full of them."""
    assert _cell_extents(_cell(), TIMES_10PT) == (0.0, 0.0, "")


def _widths(*runs: str) -> tuple[float, float, str]:
    return _cell_extents(_cell(*runs), TIMES_10PT)


def _text(words: str) -> str:
    return f"<w:t>{words}</w:t>"


# Measured against ANOTHER measurement, never against a number written
# here. The per-character widths are calibrated in Word — `docxkit.word
# .ruler`, and `pytest -m word` holds every character to it — so a
# figure copied into a fixture is a second calibration nobody re-reads,
# and it would go red for a correction rather than for a defect. A
# RELATION between two cells moves with the table and still fails for
# the thing under test.


def test_a_hard_BREAK_closes_the_line_and_reads_as_a_space():
    """`Total<w:br/>expenditure` measured as one unbreakable cluster
    until the break was read — 45% wider than the text it renders, out
    of the label column's width. The driver text is quoted back to a
    reader, so the break reads as the space it renders as rather than
    fusing two words."""
    hard, full, text = _widths(_text("Total"), "<w:br/>",
                               _text("expenditure"))

    assert text == "Total expenditure"
    assert hard == full, "the break closed the line, so the longest is one"
    assert full == pytest.approx(_widths(_text("expenditure"))[1])
    assert full < _widths(_text("Totalexpenditure"))[1]


def test_a_ONE_word_line_is_its_own_cluster_with_a_space_at_its_EDGE():
    """`_is_value` holds a line together only when it is SEVERAL words
    that read as one value — "0.445 to 0.810". One word needs no holding:
    it is its own cluster. Its edge is where that matters, because only
    the PARAGRAPH's ends are trimmed: a line after a hard break can open
    on a space, and one before it can close on one. Read as a value, the
    one-word line took that space into its unbreakable width, though the
    space is a break like any other. `len(words) > 0` and `>= 1` lived
    through the sweep of 2026-12-18 on the reasoning that a one-word
    line's cluster IS the line, which these two lines are not."""
    bare = _widths(_text("0.5"))[0]

    opens = _widths(_text("a"), "<w:br/>",
                    '<w:t xml:space="preserve"> 0.5</w:t>')[0]
    closes = _widths('<w:t xml:space="preserve">0.5 </w:t>', "<w:br/>",
                     _text("a"))[0]

    assert _widths(_text("a"))[0] < bare, "the other line is narrower"
    assert opens == pytest.approx(bare)
    assert closes == pytest.approx(bare)


def test_a_SLASH_licenses_a_break_and_the_hard_width_is_the_longer_HALF():
    """Word breaks AFTER a slash — "Professional/vocational" wraps
    gracefully and the label column may count on it. A hyphen does not
    break here, deliberately: a negative coefficient's sign must never
    be a licensed break."""
    hard, full, text = _widths(_text("Professional/vocational"))

    assert text == "Professional/vocational"
    assert hard == pytest.approx(_widths(_text("Professional/"))[1])
    assert full == pytest.approx(
        _widths(_text("Professional/"))[1]
        + _widths(_text("vocational"))[1])
    hyphen_hard, hyphen_full, _ = _widths(_text("Professional-vocational"))
    assert hyphen_hard == hyphen_full, "a hyphen licenses no break here"

    # and the other way round, where the longer half comes AFTER the
    # slash: the cluster has to restart at nothing, not at a twip
    tail_hard, _, _ = _widths(_text("Pro/fessionalvocational"))
    assert tail_hard == pytest.approx(
        _widths(_text("fessionalvocational"))[1])


def test_a_TAB_is_four_SPACES_wide_and_is_not_a_line_break():
    """It stays a tab in the driver text — a mutant reading it as a
    break would quote the cell back as two words — and it advances the
    line by four space widths, which is what `_TAB_SPACES` says."""
    space = (_widths(_text("a b"))[1] - _widths(_text("ab"))[1])
    hard, full, text = _widths(_text("a"), "<w:tab/>", _text("b"))

    assert text == "a\tb"
    assert full == pytest.approx(_widths(_text("ab"))[1] + 4 * space)
    assert hard == pytest.approx(_widths(_text("b"))[1]), (
        "a tab ends the unbreakable cluster, as a space does")


def test_a_self_closing_tblpr_is_real_and_reports_no_inner():
    body = ('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
            "</w:tblGrid><w:tr>" + cell("x") + "</w:tr></w:tbl>")
    own = _own_tblpr(body)
    assert own is not None
    start, end, inner = own
    assert inner == ""
    assert body[start:end] == "<w:tblPr/>"


def test_a_self_closing_tblpr_is_expanded_not_duplicated():
    """Two `w:tblPr` in one `w:tbl` is schema-invalid — the same defect
    `_EDGE_RE` was widened for on `w:tcBorders`, where matching only the
    expanded form made the writer insert a second element beside the
    empty one."""
    body = ('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
            "</w:tblGrid><w:tr>" + cell("x") + "</w:tr></w:tbl>")
    out = _set_tbl_pr(body, _TBLLAYOUT_RE, FIXED, _AFTER_TBLLAYOUT)
    assert out.count("<w:tblPr") == 1
    assert f"<w:tblPr>{FIXED}</w:tblPr>" in out


def test_a_table_serialized_ON_ITS_OWN_takes_its_properties_after_the_tag():
    """A table with neither grid nor rows takes its `w:tblPr` straight
    after its open tag, at `body.index(">") + 1`. Read as `^ 1` or `| 1`
    that is the same offset whenever the `>` sits at an even one —
    always, for the bare `<w:tbl>` Word writes — and one short of it at
    an odd one. A table serialized on its own (lxml's `tostring` of the
    one element) declares its namespace ON the open tag, which puts the
    `>` at offset 77: the properties then landed inside the attribute's
    quotes or inside the tag, and the fragment no longer parsed."""
    body = f'<w:tbl xmlns:w="{W_URI}"></w:tbl>'
    assert body.index(">") % 2 == 1, "the fixture needs an odd offset"

    out = _set_tbl_pr(body, _TBLLAYOUT_RE, FIXED, _AFTER_TBLLAYOUT)

    assert out == (f'<w:tbl xmlns:w="{W_URI}"><w:tblPr>{FIXED}</w:tblPr>'
                   "</w:tbl>")
    assert [child.tag for child in etree.fromstring(out)] == [W + "tblPr"]


def test_a_GRIDLESS_table_takes_its_properties_after_the_markup_opening_it():
    """No grid to sit in front of, so the properties go in front of the
    first ROW — behind a bookmark that opens the table, as the grid
    branch puts them behind range markup, because CT_Tbl lists
    `EG_RangeMarkupElements` ahead of `w:tblPr`. Read as `first_row <
    -1` the test is never true, every gridless table took its properties
    straight after its open tag, and they went in front of the
    bookmark."""
    bookmark = '<w:bookmarkStart w:id="0" w:name="Table1"/>'
    row = "<w:tr>" + cell("x") + "</w:tr>"

    out = _set_tbl_pr(f"<w:tbl>{bookmark}{row}</w:tbl>", _TBLLAYOUT_RE,
                      FIXED, _AFTER_TBLLAYOUT)

    assert out == f"<w:tbl>{bookmark}<w:tblPr>{FIXED}</w:tblPr>{row}</w:tbl>"


def test_fit_columns_handles_a_table_whose_properties_are_empty():
    xml = doc('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
              '<w:gridCol w:w="1000"/></w:tblGrid><w:tr>'
              + cell("Label") + cell("-0.250***") + "</w:tr></w:tbl>")
    out, report = tables.fit_columns(xml, tables.read_all(xml)[0])
    assert sum(c.new for c in report.columns) == report.total
    assert out.count("<w:tblPr") == 1
    assert FIXED in out


# ------------------------------------------------ alignment on a pPr -----


def test_alignment_is_added_to_properties_that_state_none():
    """The ordinary case out of a real manuscript, and the one the suite
    never built: a paragraph with a style and no alignment."""
    para = ('<w:p><w:pPr><w:pStyle w:val="Body"/></w:pPr>'
            "<w:r><w:t>x</w:t></w:r></w:p>")
    got = _set_jc(para, "center")
    assert ('<w:pPr><w:pStyle w:val="Body"/><w:jc w:val="center"/></w:pPr>'
            in got)


def test_alignment_lands_before_the_properties_that_follow_it():
    """`CT_PPr` is a sequence: `w:jc` precedes `w:rPr`. Appending it at
    the end puts it after, and Word repairs a document whose paragraph
    properties are out of order."""
    para = ('<w:p><w:pPr><w:pStyle w:val="Body"/>'
            "<w:rPr><w:b/></w:rPr></w:pPr><w:r><w:t>x</w:t></w:r></w:p>")
    got = _set_jc(para, "left")
    inner = got[got.index("<w:pPr>"):got.index("</w:pPr>")]
    assert inner.index("<w:jc") < inner.index("<w:rPr")
    assert "<w:b/>" in got


def test_an_existing_alignment_is_replaced_not_stacked():
    para = ('<w:p><w:pPr><w:jc w:val="left"/></w:pPr>'
            "<w:r><w:t>x</w:t></w:r></w:p>")
    got = _set_jc(para, "center")
    assert got.count("<w:jc") == 1
    assert 'w:val="center"' in got and 'w:val="left"' not in got


def test_alignment_is_written_to_the_live_properties_not_the_snapshot():
    """`w:pPrChange` holds what a tracked change REPLACED. Writing there
    aligns the historical record and leaves the page as it was."""
    para = ('<w:p><w:pPr><w:pStyle w:val="Body"/>'
            '<w:pPrChange w:id="1" w:author="A" w:date="2026-01-01T00:00:00Z">'
            '<w:pPr><w:jc w:val="right"/></w:pPr></w:pPrChange>'
            "</w:pPr><w:r><w:t>x</w:t></w:r></w:p>")
    got = _set_jc(para, "center")
    live, _, past = got.partition("<w:pPrChange")
    assert 'w:val="center"' in live
    assert 'w:val="right"' in past          # the snapshot is untouched
    assert past.count("<w:jc") == 1


def test_a_fragment_that_is_not_a_paragraph_is_returned_unchanged():
    assert _set_jc("<w:tc/>", "center") == "<w:tc/>"
    assert _set_jc("", "center") == ""


def test_a_paragraph_with_no_properties_gets_some():
    got = _set_jc("<w:p><w:r><w:t>x</w:t></w:r></w:p>", "center")
    assert '<w:pPr><w:jc w:val="center"/></w:pPr>' in got


# --------------------------------------------------- refusals that stand --


def test_an_empty_alignment_sequence_is_refused():
    """`align=()` reaches `vals[min(i, -1)]` and silently aligns every
    column by the LAST element of an empty list — which is an IndexError
    at best and the wrong column at worst."""
    with pytest.raises(AnchorError, match="align= is empty"):
        _alignment([], 3)


def test_a_single_alignment_repeats_across_every_column():
    assert _alignment("center", 3) == ["center"] * 3


def test_the_last_alignment_repeats_when_there_are_more_columns():
    assert _alignment(("left", "center"), 4) == \
        ["left", "center", "center", "center"]


def test_booktabs_refuses_a_table_with_no_rows():
    xml = doc('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
              "</w:tblGrid></w:tbl>")
    with pytest.raises(AnchorError, match="no rows"):
        tables.booktabs(xml, tables.read_all(xml)[0])


def test_bottom_border_refuses_a_table_with_no_rows():
    xml = doc('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
              "</w:tblGrid></w:tbl>")
    with pytest.raises(AnchorError, match="no rows"):
        tables.bottom_border(xml, tables.read_all(xml)[0])


# ------------------------------------- the run of 2026-08-20: 7.8 % --


def test_a_deficit_of_ONE_dxa_is_still_apportioned():
    """`if deficit <= 0: return` is the whole guard, and one twentieth
    of a point is a deficit like any other — the arithmetic that
    produces it is a `ceil`, so it lands on 1 often.

    It is also the smallest total `_round_to` can be handed, and the
    only one where every share floors to zero: `sum(out)` is then 0,
    and the remainder loop that reads `total - sum(out)` is the one
    that survives a modulo there rather than dividing by it."""
    needs = [10, 10]

    _bump(needs, [0, 1], 1)

    assert needs == [11, 10], "the widest share takes the odd dxa"
    assert _round_to(1, [10, 10]) == [1, 0]


def test_a_border_size_of_ZERO_is_the_nil_rule_not_a_mistake():
    """The range starts at 0 because `_clear_borders` asks for exactly
    that: every side it is not drawing is written as `("nil", 0)`. A
    check that starts at 1 refuses the module's own erasing pass."""
    _check_rule("nil", 0, "booktabs")           # the nil rule: no raise

    with pytest.raises(AnchorError, match="outside Word"):
        _check_rule("single", 97, "booktabs")


def test_a_run_s_own_size_is_REPLACED_and_the_face_put_in_its_slot():
    """The house pass merges into a run's properties (BACKLOG, 2026-11-11:
    replacing them wholesale erased italics, bold and superscripts). A
    size the run states is replaced, not doubled; the face goes in AHEAD
    of it, in EG_RPrBase order; a property the house does not own stays."""
    run_xml = ('<w:r><w:rPr><w:i/><w:sz w:val="24"/><w:vertAlign '
               'w:val="superscript"/></w:rPr><w:t>x</w:t></w:r>')
    face = _Face('<w:rFonts w:ascii="Times New Roman"/>', 20)

    out = _house_run(run_xml, face, bold=False)

    assert out == ('<w:r><w:rPr><w:rFonts w:ascii="Times New Roman"/><w:i/>'
                   '<w:sz w:val="20"/><w:szCs w:val="20"/><w:vertAlign '
                   'w:val="superscript"/></w:rPr><w:t>x</w:t></w:r>')
    assert _house_run(out, face, bold=False) == out          # idempotent


def test_a_caption_that_matches_NOTHING_names_the_count():
    """`len(hits) != 1` covers both sides of "exactly one": a typo in
    the caption matches zero paragraphs, and read as `> 1` that falls
    through the raise into `hits[0]` — an IndexError from inside the
    house pass, where the message it replaces tells the caller which
    caption to fix."""
    xml = doc("<w:p><w:r><w:t>Table 3: Data sources</w:t></w:r></w:p>")

    with pytest.raises(AnchorError, match="matched 0 paragraphs"):
        _keep_with_table(xml, "Table 4:")

    with pytest.raises(AnchorError, match="matched 2 paragraphs"):
        _keep_with_table(xml + xml, "Table 3:")


def test_a_span_over_SPACER_columns_does_not_stop_the_ones_after_it():
    """A spanning cell whose columns are all unfilled constrains
    nothing — there is no column under it to grow. `continue` is what
    makes that free; `break` ends the walk over the REST of the spans,
    and the first span in a table of this shape is the stub head, which
    is exactly the one that constrains nothing.

    Then the group head above the two number columns never sets their
    floor, and "Non-violent discipline" wraps into the two-line label
    the pass exists to prevent."""
    import math

    from docxkit._table_layout import _cell_extents, _column_needs

    def tc(text: str, w: int, span: int = 0) -> str:
        sp = f'<w:gridSpan w:val="{span}"/>' if span else ""
        return (f"<w:tc><w:tcPr>{sp}"
                f'<w:tcW w:w="{w}" w:type="dxa"/></w:tcPr>'
                f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>")

    head = "Non-violent discipline"
    grid = [500, 500, 900, 900]
    body = ('<w:tbl><w:tblPr><w:tblW w:w="2800" w:type="dxa"/></w:tblPr>'
            "<w:tblGrid>"
            + "".join(f'<w:gridCol w:w="{w}"/>' for w in grid)
            + "</w:tblGrid>"
            + "<w:tr>" + tc("Regressor", 1000, 2) + tc(head, 1800, 2)
            + "</w:tr><w:tr>" + tc("Mother's schooling", 1000, 2)
            + tc("1", 900) + tc("2", 900) + "</w:tr></w:tbl>")
    side, pad = 216, 1.05

    need_h, _need_f, _driver, filled = _column_needs(body, grid, side, pad)

    assert filled == [False, False, True, True], (
        "the stub columns must be spanned only, or the first span is "
        "not the one that constrains nothing")
    hard, _full, _text = _cell_extents(tc(head, 1800, 2),
                                       ("Times New Roman", 24))
    assert need_h[2] + need_h[3] == math.ceil(hard * pad) + side
    digit, _f, _t = _cell_extents(tc("1", 900), ("Times New Roman", 24))
    assert need_h[2] > math.ceil(digit * pad) + side, (
        "the head has to be wider than its columns, or nothing bumps")


def test_a_cell_that_states_a_span_of_ONE_is_not_a_group_head():
    """`w:gridSpan w:val="1"` is a cell like any other — Word writes it
    after a merge is undone. Read as `>= 1`, every stated span becomes a
    group head and gets a cmidrule under it, which is a rule under one
    column."""
    from docxkit._table_core import cells_of
    from docxkit._table_layout import _group_columns

    def tc(text: str, span: int) -> str:
        return (f'<w:tc><w:tcPr><w:gridSpan w:val="{span}"/></w:tcPr>'
                f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>")

    tr = "<w:tr>" + tc("Unmerged", 1) + tc("A group", 2) + "</w:tr>"

    assert _group_columns(list(cells_of(tr))) == {1}


def test_a_table_with_no_GRID_to_count_is_ruled_without_alignment():
    """Two guards for one shape. The column count for `align=` falls
    back to the first row's cell count when the table states no
    `w:gridCol` — and a first row with no cells at all is the shape
    `(rows[i][:1] or [""])` is written for elsewhere in this module. The
    fallback then answers 0, `_alignment` returns an empty list, and the
    per-cell guard is what keeps the alignment lookup off it.

    Read as `or`, that lookup runs against an empty list and the pass
    dies with an IndexError inside a table it could still have ruled.
    Counting the SECOND row instead would align the table off a count
    the caller never gave."""
    from docxkit import tables

    trs = ""
    for cells in ([], ["x", "1"], ["y", "2"]):
        trs += ("<w:tr>" + "".join(
            f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>"
            for c in cells) + "</w:tr>")
    xml = doc(f"<w:tbl><w:tblPr/>{trs}</w:tbl>")
    table = tables.read_all(xml)[0]
    assert table.rows[0] == [], "an empty first row is the point"

    out, _plan = tables.booktabs(xml, table, align=("left", "center"))

    assert "<w:jc" not in out, "no grid to align against"
    assert out.count("<w:tcBorders") == 4, "and the rules are still drawn"


# --- the argued half of the 2026-08-20 run ----------------------------
#
# Thirty-four survivors, thirteen of them the tests above. The other
# twenty-one are equivalent, and each went through kill_check rather
# than being asserted:
#
# * `_own_grid`: `grid.start() > first_row` read as `>=`. Two different
#   elements cannot begin at the same offset. (Gone on 2026-12-16:
#   `_xml.own_grid` searches only ahead of the first row.)
# * `_own_tblpr`: `first_row != -1` read as `!= 1`. `find` answers -1 or
#   an offset PAST the `<w:tbl ...>` open tag the body begins with, never
#   1 — and on -1 the mutant reads `body[:-1]`, which drops the last `>`
#   of `</w:tbl>`, behind both the properties search and its depth count.
#   (Never filed until 2026-12-18, when it went in with its seven
#   siblings on that line.)
# * `_set_tbl_pr`: `p != -1` read as `is not -1`. CPython caches that
#   int, and every value here comes from `str.find`.
# * the two `ch == chr(10)` in `_cell_extents`, read as `is`: a
#   one-character string is interned.
# * `_own_tcpr`: `m.end(2)` read as `m.end(3)`. Group 3 is the
#   zero-width `(/?)` at the END of group 2, so the depth count starts
#   one character earlier — on the `>` that closes the open tag, which
#   cannot begin an element. (Gone on 2026-12-16: the cell's properties
#   are read by `_xml.own_properties`.)
# * `_set_tc_w`: `at = opening.end() if opening else 0` read as `else 1`.
#   Both callers (`_apply_widths`, and `regrid` since) hand in a cell
#   from `cells_of`, whose spans start at a `<w:tc ...>` open tag, so a
#   fragment with no open tag cannot reach it.
# * `_column_needs`: `sizes.most_common(1)[0]` read as `most_common(2)`.
#   Same first element either way.
# * `_column_needs`: the unfilled column`s `need_f` of 0 read as -1. The
#   line under it takes `max(need_f[c], need_h[c])`, and `need_h` is 0
#   for exactly the columns that reach it.
# * `_apply_widths`: `new_tc != tc.group(0)` read as `is not`.
#   `_set_tc_w` builds its answer, so identity always differs and every
#   cell joins the edit list — where splicing a span with the text
#   already in it leaves the body character for character the same.
# * five in `plan_booktabs` on `(rows[i][:1] or [""])[0]`: `or [""]`
#   makes it a one-element list, so a wider slice does not move index 0
#   and index -1 of one element IS index 0.
# * two on `max((len(r) for r in rows), default=0)`. The default is
#   reached only for a table with NO rows, and `header` is then 1, so
#   `range(header - 1)` is empty and the width is never compared.
# * `i != len(rows) - 1` read as `i < len(rows) - 1`: `i` never exceeds
#   the last index it is iterating over.
# * three on `i > header` read as `!=` or `is not`: the loop starts AT
#   `header`.
# * `drop_blank_rows`: `len(blank) == len(trs)` read as `is`. NOT an
#   equivalence, and it was never filed: "a table would need more than
#   256 rows, all of them blank" says the case is rare, not that it
#   cannot happen, and since Python 3.15 the cache runs to 1,024. A
#   table of `conftest.PAST_THE_INT_CACHE` blank rows parts the two; it
#   is in the 2026-12-18 survivor list with the rest of that function.
# * `drop_blank_rows`: `range(b + 1, len(trs))` read as `range(b * 1,
#   ...)`. `b` came out of `blank`, and `gone` is the set of `blank`, so
#   the extra candidate is dropped by the comprehension`s own guard.


def test_a_table_property_present_TWICE_comes_out_in_full():
    """The same defect as `_xml.set_para_property`'s, in the writer next
    door and found by reading it after that one was fixed. Two `w:tblW`
    in one `w:tblPr` is invalid and this package shipped a release that
    wrote misplaced properties, so the documents needing the repair are
    the ones a re-run has to fix — and taking one copy out leaves the
    STALE element sorting ahead of the new width, which is the reading
    Word takes."""
    body = ('<w:tbl><w:tblPr><w:tblW w:w="900" w:type="dxa"/>'
            '<w:tblW w:w="500" w:type="dxa"/></w:tblPr>'
            '<w:tblGrid><w:gridCol w:w="100"/></w:tblGrid>'
            "<w:tr>" + cell("x") + "</w:tr></w:tbl>")

    out = _set_tbl_pr(body, _TBLW_RE, '<w:tblW w:w="700" w:type="dxa"/>',
                      _AFTER_TBLW)

    assert out.count("<w:tblW") == 1
    assert '<w:tblPr><w:tblW w:w="700" w:type="dxa"/></w:tblPr>' in out


def test_a_cell_width_present_twice_comes_out_in_full_too():
    """`subn(..., count=1)` replaced the first and left the rest — a
    column measured to the width it used to have. The snapshot below is
    the other half: the copy inside a `w:tcPrChange` is the record of
    what a tracked change replaced, and a writer that takes every copy
    has to stop at the live ones."""
    twice = ('<w:tc><w:tcPr><w:tcW w:w="900" w:type="dxa"/>'
             '<w:tcW w:w="500" w:type="dxa"/></w:tcPr><w:p/></w:tc>')

    out = _set_tc_w(twice, '<w:tcW w:w="700" w:type="dxa"/>')

    assert out == ('<w:tc><w:tcPr><w:tcW w:w="700" w:type="dxa"/></w:tcPr>'
                   "<w:p/></w:tc>")

    date = 'w:id="7" w:author="A" w:date="2026-01-01T00:00:00Z"'
    snapshot = (f'<w:tc><w:tcPr><w:tcW w:w="900" w:type="dxa"/>'
                f"<w:tcPrChange {date}><w:tcPr>"
                f'<w:tcW w:w="300" w:type="dxa"/></w:tcPr></w:tcPrChange>'
                f"</w:tcPr><w:p/></w:tc>")

    kept = _set_tc_w(snapshot, '<w:tcW w:w="700" w:type="dxa"/>')

    assert '<w:tcW w:w="300" w:type="dxa"/>' in kept, "the past stands"
    assert kept.count("<w:tcW") == 2


def test_the_width_that_STAYS_keeps_what_follows_the_one_removed():
    """Two `w:tcW` and a property after them: the second copy goes, and
    the first is replaced on its OWN offsets. Taken from the last copy's
    end instead, the splice read the tail from an offset only the
    deleted copy made sense of — past the end of what was left — and the
    `w:vAlign` went with it. The fixture above ends at the second width,
    the one shape where both readings agree."""
    out = _set_tc_w('<w:tc><w:tcPr><w:tcW w:w="900" w:type="dxa"/>'
                    '<w:tcW w:w="500" w:type="dxa"/>'
                    '<w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>',
                    '<w:tcW w:w="700" w:type="dxa"/>')

    assert out == ('<w:tc><w:tcPr><w:tcW w:w="700" w:type="dxa"/>'
                   '<w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>')


# ------------------------------------- where a cell's SPAN is written --
#
# 44 of the 72 survivors in `_set_span` (2026-09-18 sweep) sit on the two
# lines that BUILD the new cell — `cell[:at] + ... + cell[at:]` and
# `inner[:at] + element + inner[at:]` — as arithmetic: `%`, `&`, `*`,
# `<<`. Every one of those raises TypeError between two strings, so a
# survivor is not a loose assertion but a line the suite never ran. The
# fixtures reached `_set_span` only through cells that already carried a
# `w:gridSpan`, which is the ONE shape neither branch below serves.


def test_a_cell_with_NO_properties_gets_the_tcPr_its_span_needs():
    """`own is None` and a span to write: the cell has no `w:tcPr` at
    all, which is most cells in most tables, and `regrid` gives one a
    span whenever it reads a row as a spanning header. The properties
    are opened after the `<w:tc>` tag — `re.match` anchors there, so the
    `else 0` beside it is unreachable — and CT_Tc puts them first."""
    out = _set_span("<w:tc><w:p><w:r><w:t>Head</w:t></w:r></w:p></w:tc>", 2)

    assert out == ('<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>'
                   "<w:p><w:r><w:t>Head</w:t></w:r></w:p></w:tc>")


def test_a_span_lands_in_its_SCHEMA_SLOT_in_properties_that_have_none():
    """The other unrun branch: properties that exist and state no span.
    CT_TcPr is a sequence, and `w:gridSpan` follows `w:cnfStyle` and
    `w:tcW` — written at index 0 it would sit in front of the width,
    which is the order Word repairs on open and no reader before it
    honours."""
    out = _set_span('<w:tc><w:tcPr><w:cnfStyle w:val="001"/>'
                    '<w:tcW w:w="900" w:type="dxa"/></w:tcPr>'
                    "<w:p/></w:tc>", 3)

    assert out == ('<w:tc><w:tcPr><w:cnfStyle w:val="001"/>'
                   '<w:tcW w:w="900" w:type="dxa"/>'
                   '<w:gridSpan w:val="3"/></w:tcPr><w:p/></w:tc>')


def test_a_span_goes_FIRST_in_properties_that_open_with_neither_slot():
    """The same branch, where the walk finds nothing to sit behind. A
    header cell carrying a border and no width is ordinary, and CT_TcPr
    puts `w:gridSpan` above everything but `w:cnfStyle` and `w:tcW`, so
    the element belongs at offset 0 — the one offset a walk starting
    anywhere else cannot produce."""
    out = _set_span('<w:tc><w:tcPr><w:vAlign w:val="center"/></w:tcPr>'
                    "<w:p/></w:tc>", 2)

    assert out == ('<w:tc><w:tcPr><w:gridSpan w:val="2"/>'
                   '<w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>')


def test_what_FOLLOWS_a_replaced_span_is_kept():
    """The replacement is made on the first hit's own offsets, and a
    property after it — `w:vAlign` here, which CT_TcPr puts later — is
    the only thing that can tell a correct splice from one that reads
    the tail from the wrong place."""
    out = _set_span('<w:tc><w:tcPr><w:gridSpan w:val="2"/>'
                    '<w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>', 3)

    assert out == ('<w:tc><w:tcPr><w:gridSpan w:val="3"/>'
                   '<w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>')


def test_a_SECOND_span_in_one_cell_is_removed_not_left_standing():
    """Two `w:gridSpan` in one `w:tcPr` is invalid and ordinary — a cell
    salvaged out of two, or written by this package before it took every
    copy. The second is what Word reads LAST, so leaving it is a cell
    still spanning what it used to; the loop deletes back to front so
    the first one's offsets stay good.

    The `w:vAlign` after them is what makes the replacement's offsets
    readable: taken from the LAST hit instead of the first, the splice
    reads the tail from an offset that only the deleted copy made
    sense of, and a fixture ending at the second span cannot see it."""
    out = _set_span('<w:tc><w:tcPr><w:gridSpan w:val="2"/>'
                    '<w:gridSpan w:val="4"/><w:vAlign w:val="center"/>'
                    "</w:tcPr><w:p/></w:tc>", 3)

    assert out == ('<w:tc><w:tcPr><w:gridSpan w:val="3"/>'
                   '<w:vAlign w:val="center"/></w:tcPr><w:p/></w:tc>')


def test_a_span_of_ONE_in_properties_that_state_none_leaves_the_cell_alone():
    """Nothing to write and nothing to take out: the cell comes back as
    it was, so `regrid` records no edit for it. A width and no span is
    the ordinary body cell of a table Word wrote, and no fixture before
    this one handed `_set_span` that shape with a span of one."""
    tc = '<w:tc><w:tcPr><w:tcW w:w="900" w:type="dxa"/></w:tcPr><w:p/></w:tc>'

    assert _set_span(tc, 1) == tc


# ------------------------------------------- where a RULE is written --
#
# From the 2026-12-18 sweep: the border writers' survivors, each a shape
# the fixtures never built — a bare cell, a row half-ruled already, a
# `nil` that did not come from this module's own literal, and a snapshot
# that is not where the schema puts it. Every structural claim below is
# read from the PARSED output: the text and the counts come back the
# same under most of these mutants.


def _row_of(*cells: str) -> str:
    return "<w:tr>" + "".join(cells) + "</w:tr>"


def _two_columns(*rows: str) -> str:
    return doc('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
               '<w:gridCol w:w="1000"/></w:tblGrid>'
               + "".join(rows) + "</w:tbl>")


def _bare(text: str) -> str:
    return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"


def test_a_rule_given_to_a_BARE_cell_opens_its_properties_INSIDE_it():
    """A cell with no `w:tcPr` gets one, after its `<w:tc>` tag: CT_Tc
    puts the properties first. With the test on the tag's match
    inverted, a cell whose tag matched sent them to offset 0, in front
    of the tag — a `w:tcPr` loose in the row beside the cell it was
    meant for. The border count and the text read back the same either
    way."""
    xml = _two_columns(_row_of(_bare(""), _bare("Mean")),
                       _row_of(_bare("Age"), _bare("41.2")))

    out, n = tables.bottom_border(xml, tables.read_all(xml)[0])

    assert n == 2
    last = etree.fromstring(out).findall(f".//{W}tr")[-1]
    assert [child.tag for child in last] == [W + "tc", W + "tc"]
    for tc in last:
        assert tc[0].tag == W + "tcPr"
        assert tc[0][0].tag == W + "tcBorders"


def test_a_cell_ALREADY_ruled_does_not_stop_the_rest_of_the_row():
    """`continue` past a cell that carries the rule already — ruled by
    hand in the stub column, or by a pass that stopped part way. Read as
    `break`, the walk ended there: every cell after it kept no rule, the
    line under the table stopped one column in, and the count said there
    had been nothing to do."""
    ruled = ('<w:tc><w:tcPr><w:tcBorders><w:bottom w:val="double" '
             'w:sz="4" w:space="0" w:color="auto"/></w:tcBorders>'
             "</w:tcPr><w:p><w:r><w:t>N</w:t></w:r></w:p></w:tc>")
    xml = _two_columns(_row_of(cell(""), cell("Mean")),
                       _row_of(ruled, cell("120")))

    out, n = tables.bottom_border(xml, tables.read_all(xml)[0])

    assert n == 1, "the second cell was the one left to rule"
    last = etree.fromstring(out).findall(f".//{W}tr")[-1]
    assert [b.get(f"{W}val") for b in last.iter(W + "bottom")] == \
        ["double", "double"]


def test_alignment_keeps_everything_AHEAD_of_the_first_paragraph():
    """`_align_cell` copies the cell piece by piece: what precedes the
    first paragraph — the `<w:tc>` tag and its properties, with the
    borders booktabs has just written there — and then each paragraph,
    realigned. Started at 1 the copy dropped the tag's `<`; started at
    -1 it read from the cell's LAST character and dropped all of it. The
    `w:jc` values are right either way, and they are what the alignment
    tests read; the parsed cell is not."""
    xml = _two_columns(_row_of(cell(""), cell("Mean")),
                       _row_of(cell("Age"), cell("41.2")))

    out, _plan = tables.booktabs(xml, tables.read_all(xml)[0],
                                 align="center")

    tcs = etree.fromstring(out).findall(f".//{W}tc")
    assert len(tcs) == 4
    for tc in tcs:
        assert [child.tag for child in tc] == [W + "tcPr", W + "p"]
        assert tc.find(f"{W}tcPr/{W}tcW") is not None
        assert tc.find(f"{W}tcPr/{W}tcBorders") is not None
        jc = tc.find(f"{W}p/{W}pPr/{W}jc")
        assert jc is not None and jc.get(f"{W}val") == "center"


def test_a_NIL_bottom_asked_for_at_run_time_is_written_bare():
    """`_edges` writes a nil edge as Word writes it back, `w:val="nil"`
    and nothing more. An identity test against the literal holds for the
    module's own "nil" — interned, one object everywhere — and fails for
    the same word arriving from outside: a `bottom=` read from a paper's
    configuration or a command line is a fresh string. The last row then
    carried a size, a space and a colour on an edge that is not drawn,
    which is the difference every Word-saved copy shows cell by cell."""
    bottom = "".join(["n", "il"])        # equal to "nil", not the literal
    xml = _two_columns(_row_of(cell(""), cell("Mean")),
                       _row_of(cell("Age"), cell("41.2")),
                       _row_of(cell("Income"), cell("3.7")))

    out, _plan = tables.booktabs(xml, tables.read_all(xml)[0],
                                 bottom=bottom)

    last = re.findall(r"<w:tr>.*?</w:tr>", out, re.DOTALL)[-1]
    assert re.findall(r"<w:bottom\b[^>]*/>", last) == \
        ['<w:bottom w:val="nil"/>'] * 2


def test_a_snapshot_AHEAD_of_the_live_borders_is_masked_to_its_own_length():
    """`_set_borders` hides a `w:tcPrChange`'s snapshot behind a mask
    before it searches, and indexes the real properties with what the
    search finds — so the mask has to be exactly as long as what it
    hides. The schema puts the change element last, where no offset
    after it is ever needed; `live_properties` says the masking holds
    even where a document puts it elsewhere, and this is that document,
    the live borders AFTER the snapshot. Masked to the length of the
    change's open tag, or of its close tag, every offset past the
    snapshot moved and the new borders were spliced into the snapshot."""
    change = ('<w:tcPrChange w:id="7" w:author="A" '
              'w:date="2026-01-01T00:00:00Z"><w:tcPr><w:tcBorders>'
              '<w:bottom w:val="single" w:sz="4" w:space="0" '
              'w:color="auto"/></w:tcBorders></w:tcPr></w:tcPrChange>')
    live = ('<w:tcBorders><w:top w:val="single" w:sz="4" w:space="0" '
            'w:color="auto"/></w:tcBorders>')
    new = ('<w:tcBorders><w:bottom w:val="double" w:sz="4" w:space="0" '
           'w:color="auto"/></w:tcBorders>')
    width = '<w:tcW w:w="900" w:type="dxa"/>'

    out = _set_borders(f"<w:tc><w:tcPr>{width}{change}{live}</w:tcPr>"
                       "<w:p/></w:tc>", new)

    assert out == (f"<w:tc><w:tcPr>{width}{change}{new}</w:tcPr>"
                   "<w:p/></w:tc>")
