"""`equations.numbered_grid` and `number_displays` — a number in a cell.

A number left as a run beside the maths makes Word demote the display to
inline on its next save (HCW's (3)-(7)); a two-column grid centres the
equation an eighth of an inch left of the page's centre. Three columns,
the number in the last.
"""
from __future__ import annotations

import re

import pytest
from conftest import make_parts, para, run

from docxkit import equations
from docxkit._xml import DOCUMENT, element_spans, visible_text
from docxkit.lint import lint_parts

M = "<m:oMath><m:r><m:t>y=a+bx</m:t></m:r></m:oMath>"
PORTRAIT = ('<w:sectPr><w:pgSz w:w="12240" w:h="15840"/>'
            '<w:pgMar w:right="1440" w:left="1440" w:top="1440" '
            'w:bottom="1440"/></w:sectPr>')
LANDSCAPE = ('<w:p><w:pPr><w:sectPr><w:pgSz w:h="12240" w:w="15840" '
             'w:orient="landscape"/><w:pgMar w:left="1080" w:top="1440" '
             'w:right="1080" w:bottom="1440"/></w:sectPr></w:pPr></w:p>')


def eq(tail: str) -> str:
    return para(M, run(tail, preserve=True))


def widths(xml: str) -> list[int]:
    return [int(w) for w in re.findall(r'<w:gridCol w:w="(\d+)"/>', xml)]


def test_the_grid_is_SPACER_equation_NUMBER_and_fills_the_column():
    got = equations.numbered_grid("<w:p/>", "(3)", 9360)

    assert widths(got) == [625, 8110, 625]
    cells = element_spans(got, "tc")
    assert len(cells) == 3
    assert visible_text(got[cells[2][0]:cells[2][1]]) == "(3)"
    assert got.count('w:val="nil"') == 6, "a grid that draws nothing"


def test_a_column_too_narrow_for_two_number_cells_is_refused():
    with pytest.raises(ValueError, match="no room"):
        equations.numbered_grid("<w:p/>", "(1)", 1250)


def test_the_number_leaves_the_paragraph_and_the_COMMA_stays_with_the_maths():
    xml = make_parts(eq(", (3)") + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert n == 1
    cells = element_spans(out, "tc")
    middle = out[cells[1][0]:cells[1][1]]
    assert "<m:oMathPara" in middle
    assert visible_text(middle).endswith(",")
    assert "(3)" not in visible_text(middle)
    assert visible_text(out[cells[2][0]:cells[2][1]]) == "(3)"


def test_the_width_is_the_SECTIONS_holding_the_equation():
    """A sectPr ends its section: an equation before the landscape break
    is landscape, one after it is in the body's portrait section."""
    xml = make_parts(eq(" (1)") + LANDSCAPE + eq(" (2)")
                     + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert n == 2
    first, second = re.findall(r"<w:tblGrid>.*?</w:tblGrid>", out)
    assert widths(first) == [625, 15840 - 2160 - 1250, 625]
    assert widths(second) == [625, 12240 - 2880 - 1250, 625]


def test_an_EMPTY_section_is_its_own_and_takes_no_width_from_the_next():
    """`<w:sectPr/>` closes a section with every property at its
    default, so the equation before it gets the 9,360 default. Read to
    the next close, as the section reader did until 2026-12-15, that
    section ran into the landscape one after it and the equation was
    fitted to a page it is not on. The landscape section's own equation
    is still landscape and the body's portrait."""
    empty = "<w:p><w:pPr><w:sectPr/></w:pPr></w:p>"
    xml = make_parts(eq(" (1)") + empty + eq(" (2)") + LANDSCAPE
                     + eq(" (3)") + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert n == 3
    assert [widths(g) for g in re.findall(r"<w:tblGrid>.*?</w:tblGrid>",
                                          out)] == [
        [625, 9360 - 1250, 625],
        [625, 15840 - 2160 - 1250, 625],
        [625, 12240 - 2880 - 1250, 625]]


def test_numbering_TWICE_moves_nothing_the_second_time():
    xml = make_parts(eq(" (A.2)") + PORTRAIT)[DOCUMENT].decode()
    once, n1 = equations.number_displays(xml)

    twice, n2 = equations.number_displays(once)

    assert (n1, n2) == (1, 0) and twice == once


def test_an_UNNUMBERED_display_and_a_notation_table_are_left_alone():
    notation = ("<w:tbl><w:tr><w:tc>" + para(M) + "</w:tc><w:tc>"
                + para(run("the outcome")) + "</w:tc></w:tr></w:tbl>")
    xml = make_parts(para(M) + notation + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert (out, n) == (xml, 0)


def test_a_two_column_GRID_is_rebuilt_as_three():
    old = ("<w:tbl><w:tr><w:tc>" + para(M) + "</w:tc><w:tc>"
           + para(run("(4)")) + "</w:tc></w:tr></w:tbl>")
    xml = make_parts(old + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert n == 1 and len(element_spans(out, "tc")) == 3


def test_a_grid_holding_a_BOOKMARK_is_not_rebuilt():
    old = ("<w:tbl><w:tr><w:tc>" + para(M) + "</w:tc><w:tc>"
           + para('<w:bookmarkStart w:id="1" w:name="Eq4"/>', run("(4)"),
                  '<w:bookmarkEnd w:id="1"/>')
           + "</w:tc></w:tr></w:tbl>")
    xml = make_parts(old + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert (out, n) == (xml, 0)


def test_the_result_LINTS_clean():
    parts = make_parts(para(run("Prose.")) + eq(", (3)") + PORTRAIT)
    xml, _n = equations.number_displays(parts[DOCUMENT].decode())
    parts[DOCUMENT] = xml.encode()

    assert lint_parts(parts) == []


# ------------ what stands beside the maths and is not text (review 12-20) --
#
# `display` cuts every run outside the equation and `number_displays` cuts
# them and writes one back: a run holding a footnote reference went with
# them and left the note an orphan, a bookmark round the number came to
# enclose nothing while a REF field still pointed at it, and a tracked
# deletion was left an empty `w:del` that Reject cannot restore.

FOOTNOTE = '<w:r><w:footnoteReference w:id="4"/></w:r>'
DELETED = ('<w:del w:id="5" w:author="A" w:date="2026-01-01T00:00:00Z">'
           "<w:r><w:delText>(2)</w:delText></w:r></w:del>")
INSERTED = ('<w:ins w:id="6" w:author="A" w:date="2026-01-01T00:00:00Z">'
            + run(" (3)", preserve=True) + "</w:ins>")
MARKED = ('<w:bookmarkStart w:id="11" w:name="eq_demand"/>'
          + run("(3)") + '<w:bookmarkEnd w:id="11"/>')
LINKED = '<w:hyperlink w:anchor="top">' + run("(3)") + "</w:hyperlink>"
FIELD = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
         "<w:r><w:instrText> SEQ Equation </w:instrText></w:r>"
         '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
         + run("(3)") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')

CARRIED = {
    "a footnote reference": para(M, FOOTNOTE, run(", (3)", preserve=True)),
    "a tracked deletion": para(M, run(" (3)", preserve=True), DELETED),
    "a tracked insertion": para(M, INSERTED),
    "the bookmark 'eq_demand'": para(M, run(", ", preserve=True), MARKED),
    "a hyperlink": para(M, run(" ", preserve=True), LINKED),
    "a field": para(M, run(" ", preserve=True), FIELD),
    "a comment reference": para(
        M, run(" (3)", preserve=True),
        '<w:r><w:commentReference w:id="2"/></w:r>'),
}


@pytest.mark.parametrize(("what", "paragraph"), CARRIED.items(),
                         ids=list(CARRIED))
def test_number_displays_REFUSES_a_paragraph_that_carries_more_than_text(
        what, paragraph):
    xml = make_parts(para(run("Prose.")) + paragraph + PORTRAIT)[
        DOCUMENT].decode()

    with pytest.raises(equations.AnchorError) as refused:
        equations.number_displays(xml)

    assert what in str(refused.value)
    assert "(3)" in str(refused.value), "the equation is named by its number"


@pytest.mark.parametrize(("what", "paragraph"), CARRIED.items(),
                         ids=list(CARRIED))
def test_display_REFUSES_it_too_absorbing_or_not(what, paragraph):
    for absorb in (False, True):
        with pytest.raises(equations.AnchorError, match=re.escape(what)):
            equations.display(paragraph, absorb=absorb)


def test_an_UNNUMBERED_display_that_carries_something_is_not_this_passes():
    """Nothing is cut from a paragraph the pass does not rewrite."""
    xml = make_parts(para(M, FOOTNOTE) + PORTRAIT)[DOCUMENT].decode()

    assert equations.number_displays(xml) == (xml, 0)


def test_a_bookmark_that_encloses_NO_run_beside_the_maths_is_carried():
    """An anchor bookmark in front of the equation, or one round the
    maths alone, loses nothing when the runs beside the maths go."""
    anchor = ('<w:bookmarkStart w:id="7" w:name="here"/>'
              '<w:bookmarkEnd w:id="7"/>')
    round_maths = ('<w:bookmarkStart w:id="8" w:name="eq"/>' + M
                   + '<w:bookmarkEnd w:id="8"/>')
    xml = make_parts(para(anchor, round_maths, run(", (3)", preserve=True))
                     + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert n == 1
    assert 'w:name="here"' in out
    assert re.search(r'w:name="eq"/><m:oMathPara>.*</m:oMathPara>'
                     r'<w:bookmarkEnd w:id="8"/>', out)


def _marker(kind: str, half: str, ident: int, name: str = "") -> str:
    named = f' w:name="{name}"' if name else ""
    return f'<w:{kind}{half} w:id="{ident}"{named}/>'


B_START = _marker("bookmark", "Start", 9, "span")
B_END = _marker("bookmark", "End", 9)
C_START = _marker("commentRange", "Start", 5)
C_END = _marker("commentRange", "End", 5)
NUMBER = run(" (3)", preserve=True)

#: A range that only PASSES THROUGH the equation's paragraph, or holds
#: the maths: both halves were kept, in order, before these paragraphs
#: were refused, and nothing was lost. Refusing them stopped
#: `house.apply` on a healthy paper (review of the fix, 2026-12-20).
THROUGH = {
    "opened here, closed in the next paragraph":
        para(B_START, M, NUMBER) + para(run("More."), B_END),
    "opened above, closed here":
        para(run("Above."), B_START) + para(M, NUMBER, B_END),
    "closed here, in front of the maths":
        para(run("Above."), B_START) + para(B_END, M, NUMBER),
    "opened here, after the number":
        para(M, NUMBER, B_START) + para(run("More."), B_END),
    "round the whole content":
        para(_marker("bookmark", "Start", 9, "_Hlk123"), M, NUMBER, B_END),
    "Word's _GoBack round the number":
        para(M, _marker("bookmark", "Start", 9, "_GoBack"), NUMBER, B_END),
    "Word's _Hlk round the number":
        para(M, _marker("bookmark", "Start", 9, "_Hlk77"), NUMBER, B_END),
    "a comment's range round the whole content":
        para(C_START, M, NUMBER, C_END),
    "a comment's range opened here":
        para(C_START, M, NUMBER) + para(run("More."), C_END),
    "a comment's range round the number":
        para(M, C_START, NUMBER, C_END),
}


@pytest.mark.parametrize("body", THROUGH.values(), ids=list(THROUGH))
def test_a_range_that_PASSES_THROUGH_the_paragraph_is_carried(body):
    xml = make_parts(para(run("Prose.")) + body + PORTRAIT)[DOCUMENT].decode()
    marks = re.compile(r"<w:(?:bookmark|commentRange)(?:Start|End)\b[^>]*/>")

    out, n = equations.number_displays(xml)

    assert n == 1
    # every half is still there, and in the order it stood
    assert marks.findall(out) == marks.findall(xml)
    assert "<w:t>(3)</w:t>" in out


@pytest.mark.parametrize("body", THROUGH.values(), ids=list(THROUGH))
def test_display_carries_it_too(body):
    paragraph = next(p for p in re.findall(r"<w:p\b.*?</w:p>", body)
                     if "<m:oMath" in p)
    marks = re.compile(r"<w:(?:bookmark|commentRange)(?:Start|End)\b[^>]*/>")

    out = equations.display(paragraph, absorb=True)

    assert marks.findall(out) == marks.findall(paragraph)


def test_a_NAMED_bookmark_round_the_number_alone_is_still_refused():
    """The one range the cut really damages: a cross-reference target on
    the number. The number goes to another cell, the bookmark stays and
    encloses nothing, and the REF field that points at it prints
    nothing."""
    target = para(M, _marker("bookmark", "Start", 9, "_Ref4711"), NUMBER,
                  B_END)
    xml = make_parts(para(run("Prose.")) + target + PORTRAIT)[
        DOCUMENT].decode()

    with pytest.raises(equations.AnchorError, match="the bookmark '_Ref4711'"):
        equations.number_displays(xml)


# ---------------- a grid that holds more than its equation (review 12-20) --
#
# A grid is rebuilt from one paragraph and one number. `_rebuildable_grid`
# asked for one row, two or three cells and nothing of `_CARRIES_RE` — not
# that the equation was all the grid held, so whatever else stood in it
# was gone after the rebuild, with nothing said.

M2 = "<m:oMath><m:r><m:t>z=c+dw</m:t></m:r></m:oMath>"


def grid(*cells: str) -> str:
    return ("<w:tbl><w:tr>" + "".join(f"<w:tc>{c}</w:tc>" for c in cells)
            + "</w:tr></w:tbl>")


CROWDED = {
    "'subject to the budget'": grid(
        "<w:p/>", para(M) + para(run("subject to the budget")),
        para(run("(3)"))),
    # read from the LAST equation in the cell, which the pass reaches first
    "'y=a+bx'": grid(para(M) + para(M2), para(run("(3)"))),
    "'where'": grid(para(run("where")), para(M), para(run("(3)"))),
}


@pytest.mark.parametrize(("what", "table"), CROWDED.items(),
                         ids=list(CROWDED))
def test_a_grid_holding_MORE_than_its_equation_is_refused_not_emptied(
        what, table):
    xml = make_parts(para(run("Prose.")) + table + PORTRAIT)[
        DOCUMENT].decode()

    with pytest.raises(equations.AnchorError) as refused:
        equations.number_displays(xml)

    assert what in str(refused.value)
    assert "(3)" in str(refused.value)


def test_a_grid_whose_number_is_a_FIELD_is_not_rebuilt():
    """Rebuilt, the number comes back as typed text and the field is
    gone: a grid that holds one is left as it is, like one holding a
    bookmark."""
    field = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             "<w:r><w:instrText> SEQ Equation </w:instrText></w:r>"
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             + run("(4)") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    xml = make_parts(grid(para(M), para(field)) + PORTRAIT)[DOCUMENT].decode()

    assert equations.number_displays(xml) == (xml, 0)


def test_punctuation_beside_the_maths_in_its_cell_is_still_absorbed():
    """What stands in the equation's own paragraph is the equation's:
    the comma goes into the maths, as it does outside a grid."""
    xml = make_parts(grid(para(M, run(",")), para(run("(4)"))) + PORTRAIT)[
        DOCUMENT].decode()

    out, n = equations.number_displays(xml)

    assert n == 1
    middle = element_spans(out, "tc")[1]
    assert visible_text(out[middle[0]:middle[1]]) == "y=a+bx,"


# ------------------- numbered, and already in display mode (review 12-20) --

def test_a_display_ALREADY_in_an_oMathPara_is_numbered_like_a_bare_one():
    """`…</m:oMath><w:r>,</w:r></m:oMathPara>`: the punctuation was
    written back after the first `</m:oMath>`, which in display mode is
    INSIDE the `m:oMathPara` — a `w:r` where the schema has none — and
    `display` then returned the paragraph as already done."""
    bare = make_parts(eq(", (3)") + PORTRAIT)[DOCUMENT].decode()
    wrapped = make_parts(
        para(f"<m:oMathPara>{M}</m:oMathPara>", run(", (3)", preserve=True))
        + PORTRAIT)[DOCUMENT].decode()

    out, n = equations.number_displays(wrapped)

    assert n == 1
    assert out == equations.number_displays(bare)[0]
    zone = re.search(r"<m:oMathPara>.*?</m:oMathPara>", out, re.DOTALL)
    assert zone is not None and "<w:r>" not in zone.group(0)
    assert equations.inline_display(out) == []
