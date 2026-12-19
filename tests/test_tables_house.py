"""The house style for a table, in one call instead of per paper.

`booktabs` sets the RULES and stopped there. Everything else — the face
at run level AND in each cell's paragraph default so an empty cell
inherits it, full width with autofit, `cantSplit` on every row,
`keepNext` on the caption — was re-derived in every paper that needed
it.

What that cost on LI7 (2026-08-15): a new appendix table built with
`body.table`'s defaults, whose `tblStyle` is `TableGrid` — a full box
grid, the exact opposite of the three-line house style — with its
caption's properties cloned from the nearest existing table. That paper
has two generations of table in it and the nearest was the OLD one, so
"match the neighbouring table" propagated the wrong style. The author
caught it by eye.
"""
from __future__ import annotations

import re

import pytest
from conftest import NS, document, para, row, run, table

from docxkit.errors import AnchorError
from docxkit.tables import by_caption, house, house_rpr, read_all


def _doc(caption: str = "Table A4: Data sources") -> str:
    return document(
        para(run(caption))
        + table(row("Country", "Source"),
                row("Kazakhstan", "UNFPA"),
                row("", "")))          # the empty cell that must inherit


def test_the_face_lands_on_runs_AND_on_the_cell_paragraph_default():
    xml = _doc()
    out, report = house(xml, read_all(xml)[0])

    assert report.runs and report.paragraphs
    body = out[out.index("<w:tbl"):]
    assert body.count('w:ascii="Arial Narrow"') >= 6, \
        "runs and paragraph defaults both carry the face"
    assert '<w:sz w:val="20"/>' in body, "10 pt is stored doubled"
    # the EMPTY cell has no run at all, so only the pPr can carry it
    empty = body[body.rindex("<w:tr"):]
    assert 'w:ascii="Arial Narrow"' in empty


def test_the_header_row_is_bold_and_the_body_is_not():
    xml = _doc()
    from docxkit.tables import rows_of

    out, _ = house(xml, read_all(xml)[0])

    body = out[out.index("<w:tbl"):out.index("</w:tbl>")]
    rows = [m.group(0) for m in rows_of(body)]
    assert "<w:b/>" in rows[0], "the header row"
    assert not any("<w:b/>" in r for r in rows[1:]), "a data row was bolded"


def _cell(text: str, rpr: str = "", ppr: str = "") -> str:
    return (f"<w:tc><w:p>{ppr}<w:r>"
            f"{f'<w:rPr>{rpr}</w:rPr>' if rpr else ''}<w:t>{text}</w:t>"
            "</w:r></w:p></w:tc>")


_RIGHT = '<w:pPr><w:keepNext/><w:jc w:val="right"/></w:pPr>'
_HEAD = "<w:trPr><w:tblHeader/></w:trPr>"


def _flextable() -> str:
    """Month_of_birth's Table 1 in miniature: a TWO-row header, both rows
    bold and marked tblHeader; an italic group label; a superscript star;
    right-aligned numbers held together with keepNext."""
    return document(
        para(run("Table 1: Pupils"))
        + "<w:tbl>"
        + f"<w:tr>{_HEAD}{_cell('', '<w:b/>')}"
          f"{_cell('Marks', '<w:b/>')}</w:tr>"
        + f"<w:tr>{_HEAD}{_cell('Group', '<w:b/>')}"
          f"{_cell('Mean', '<w:b/>', _RIGHT)}</w:tr>"
        + f"<w:tr>{_cell('Pupils', '<w:i/>')}{_cell('', '', _RIGHT)}</w:tr>"
        + f"<w:tr>{_cell('Girls')}{_cell('0.21', '', _RIGHT)}</w:tr>"
        + "<w:tr><w:tc><w:p><w:r><w:t>Boys</w:t></w:r></w:p></w:tc><w:tc><w:p>"
          f'{_RIGHT}<w:r><w:t>0.17</w:t></w:r><w:r><w:rPr><w:vertAlign '
          'w:val="superscript"/></w:rPr><w:t>***</w:t></w:r></w:p></w:tc></w:tr>'
        + "</w:tbl>")


def test_house_changes_ONLY_face_and_size_and_keeps_the_rest():
    """It replaced every run's rPr and every cell pPr WHOLESALE. On
    Month_of_birth's Table 1: italic 8 -> 0, bold 15 -> 1, jc 218 -> 41,
    keepNext 217 -> 0 — and `compare` shows a styling pass as FORMAT
    entries, which is what the pass is expected to produce."""
    xml = _flextable()
    out, _ = house(xml, read_all(xml)[0])
    body = out[out.index("<w:tbl"):out.index("</w:tbl>")]
    from docxkit.tables import rows_of
    rows = [m.group(0) for m in rows_of(body)]

    assert body.count("<w:i/>") == 1                  # the group label
    assert '<w:vertAlign w:val="superscript"/>' in rows[4]
    assert body.count('<w:jc w:val="right"/>') == 4
    assert body.count("<w:keepNext/>") == 4
    # both header rows bold in every cell, once each; the body untouched
    assert [r.count("<w:b/>") for r in rows] == [2, 2, 0, 0, 0]
    # ...and the face everywhere: 11 runs and 10 paragraph marks
    assert body.count('w:ascii="Arial Narrow"') == 21
    assert body.count('<w:sz w:val="20"/>') == 21
    from lxml import etree
    etree.fromstring(out.encode())


def test_house_does_not_strip_bold_from_a_body_row_with_header_bold_off():
    xml = _flextable()
    out, _ = house(xml, read_all(xml)[0], header_bold=False)
    body = out[out.index("<w:tbl"):]
    assert body.count("<w:b/>") == 4                   # as the paper had it


def test_every_row_gets_cantSplit_and_never_a_SECOND_trPr():
    """A row may carry only one `w:trPr`, and `body.table` gives the
    header row one for `tblHeader` — a second is invalid, and `lint`
    reports it as "w:tr carries 2 w:trPr elements"."""
    xml = _doc().replace("<w:tr>", "<w:tr><w:trPr><w:tblHeader/></w:trPr>", 1)
    out, report = house(xml, read_all(xml)[0])

    body = out[out.index("<w:tbl"):]
    assert body.count("<w:cantSplit/>") == 3 == report.rows
    assert body.count("<w:trPr>") == 3, "a second w:trPr was appended"
    assert "<w:tblHeader/>" in body, "the existing trPr content survived"


def test_cantSplit_lands_AFTER_a_rows_tblPrEx():
    """CT_Row is a sequence: `w:tblPrEx?`, then `w:trPr?`, then the
    cells. Word writes a `w:tblPrEx` on any row whose borders, width or
    margins differ from the table's — ordinary in a converted table —
    and the row properties went in at the open tag, in front of it,
    which is the one order the schema does not allow. Word repairs it
    silently on open, so nothing here saw it; the package emits the
    file long before Word does. `placement._trpr` is the lxml twin."""
    xml = _doc().replace(
        "<w:tr>", "<w:tr><w:tblPrEx><w:tblBorders/></w:tblPrEx>", 1)

    out, _ = house(xml, read_all(xml)[0])

    first = out[out.index("<w:tr>"):out.index("</w:tr>")]
    assert first.count("<w:trPr") == 1, first
    assert first.index("<w:tblPrEx>") < first.index("<w:trPr>"), first


def test_an_EMPTY_trPr_is_FILLED_rather_than_doubled():
    """`<w:trPr/>` is row properties too, and real Word output — the
    shape `_xml` records for `<w:pPr/>`. The search for a `w:trPr` to
    merge into skips a self-closing one, so `cantSplit` was written
    beside it and the row came out with TWO `w:trPr`: what the test
    above exists to prevent, by the other road."""
    xml = _doc().replace("<w:tr>", "<w:tr><w:trPr/>", 1)

    out, report = house(xml, read_all(xml)[0])

    first = out[out.index("<w:tr>"):out.index("</w:tr>")]
    assert first.count("<w:trPr") == 1, first
    assert "<w:cantSplit/>" in first
    assert report.rows == 3


@pytest.mark.parametrize("stated", ["<w:trPr><w:cantSplit /></w:trPr>",
                                    '<w:trPr><w:cantSplit w:val="0"/>'
                                    "</w:trPr>",
                                    "<w:trPr/>"])
def test_a_row_s_own_trPr_in_ANOTHER_spelling_gets_ONE_cantSplit(stated):
    """The row was asked `"<w:cantSplit/>" not in row`. Closed ` />` (637
    in 5 of 2,954 corpus packages) or stated OFF, it was not, and a
    SECOND `w:cantSplit` went in beside the first; an empty `<w:trPr/>`
    was not found as a trPr, and a second `w:trPr` went in beside it —
    both schema-invalid, the second what `lint` reports."""
    xml = _doc().replace("<w:tr>", f"<w:tr>{stated}", 1)
    out, _ = house(xml, read_all(xml)[0])

    body = out[out.index("<w:tbl"):]
    first = body[:body.index("</w:tr>")]
    assert first.count("<w:cantSplit") == 1, first
    assert 'w:val="0"' not in first, "the row still splits"
    assert first.count("<w:trPr") == 1, first
    assert body.count("<w:cantSplit") == 3


def _holding_a_table(inner_trpr: str, head: str = "") -> str:
    """One outer row, with properties `head`, whose cell holds a table
    whose one row carries `inner_trpr`."""
    inner = table(f"<w:tr>{inner_trpr}<w:tc>{para(run('x'))}</w:tc></w:tr>")
    return document(para(run("Table A4: Data sources"))
                    + table(f"<w:tr>{head}<w:tc>{inner}{para(run('y'))}"
                            "</w:tc></w:tr>"))


@pytest.mark.parametrize("inner_trpr", ["<w:trPr><w:cantSplit/></w:trPr>",
                                        "<w:trPr><w:tblHeader/></w:trPr>",
                                        "<w:trPr/>"])
def test_a_row_holding_a_NESTED_table_gets_its_OWN_cantSplit(inner_trpr):
    """`house` asked the whole row string, nested tables included. A
    nested row already cantSplit answered for the OUTER row, which was
    left free to break across a page; any other nested `w:trPr` was taken
    for the outer row's, and the outer row's cantSplit was written into
    the nested row instead."""
    xml = _holding_a_table(inner_trpr)
    out, report = house(xml, read_all(xml)[0])

    outer = out[out.index("<w:tbl>"):]
    assert outer[:outer.index("<w:tc>")].endswith(
        "<w:tr><w:trPr><w:cantSplit/></w:trPr>"), outer
    assert report.rows == 1
    nested = outer[outer.index("<w:tbl>", 1):outer.index("</w:tbl>")]
    assert nested.count("<w:cantSplit") == inner_trpr.count("<w:cantSplit")
    assert nested.count("<w:trPr") == 1, "the nested row is not this table's"


_EXCEPTIONS = '<w:tblPrEx><w:tblW w:w="0" w:type="auto"/></w:tblPrEx>'


@pytest.mark.parametrize("own", ["", "<w:trPr/>",
                                 "<w:trPr><w:tblHeader/></w:trPr>"])
def test_a_row_s_trPr_goes_AFTER_its_tblPrEx(own):
    """CT_Row is `tblPrEx?, trPr?, tc*`, so a row's own properties sit
    after its table-property exceptions. A `w:trPr` written straight after
    the open tag lands in front of them, which the schema refuses."""
    xml = _holding_a_table("<w:trPr><w:tblHeader/></w:trPr>",
                           head=_EXCEPTIONS + own)
    out, _ = house(xml, read_all(xml)[0])

    outer = out[out.index("<w:tbl>"):]
    head = outer[outer.index("<w:tr>"):outer.index("<w:tc>")]
    assert head.startswith("<w:tr>" + _EXCEPTIONS + "<w:trPr>"), head
    assert head.count("<w:cantSplit/>") == 1, head
    assert head.count("<w:tblHeader/>") == own.count("<w:tblHeader/>"), head


def test_the_table_is_set_to_full_width_and_autofit():
    xml = _doc()
    out, report = house(xml, read_all(xml)[0])
    assert report.width
    assert '<w:tblW w:w="5000" w:type="pct"/>' in out
    assert '<w:tblLayout w:type="autofit"/>' in out


def test_a_width_already_set_is_REPLACED_not_doubled():
    xml = _doc().replace("<w:tblPr>",
                         '<w:tblPr><w:tblW w:w="9360" w:type="dxa"/>', 1)
    out, _ = house(xml, read_all(xml)[0])
    assert out.count("<w:tblW") == 1
    assert 'w:type="dxa"' not in out


def test_the_caption_is_kept_with_its_table():
    """Otherwise the caption sits alone at the foot of the page before
    the table it names."""
    xml = _doc()
    out, report = house(xml, read_all(xml)[0], caption="Table A4:")
    assert report.caption
    assert "<w:keepNext/>" in out[:out.index("<w:tbl")]


def test_a_caption_that_is_not_unique_is_REFUSED():
    xml = document(para(run("Table A4: twice")) + para(run("Table A4: twice"))
                   + table(row("a", "b")))
    with pytest.raises(AnchorError, match="matched 2 paragraphs"):
        house(xml, read_all(xml)[0], caption="Table A4:")


def test_running_it_twice_changes_nothing_the_second_time():
    xml = _doc()
    once, _ = house(xml, read_all(xml)[0], caption="Table A4:")
    twice, report = house(once, read_all(once)[0], caption="Table A4:")
    assert twice == once
    assert (report.runs, report.paragraphs, report.rows) == (0, 0, 0)
    assert not report.width and not report.caption
    # the counts are the half that can lie: `_set_properties` compares
    # the INNER text of a property element against what it would write,
    # and an off-by-one in that slice (`index(">") | 1`, which is only
    # wrong when the tag length makes it odd — `w:trPr`, `w:tcPr`)
    # rewrites every element with itself. The XML is identical either
    # way; the report says the pass did work it did not do.


def test_the_font_and_size_are_the_papers_to_choose():
    xml = _doc()
    out, _ = house(xml, read_all(xml)[0], font="Calibri", size=9)
    assert 'w:ascii="Calibri"' in out
    assert '<w:sz w:val="18"/>' in out


def test_house_composes_with_booktabs():
    """One sets the face and the width, the other the rules; neither
    touches the other's settings. Re-read the table between them."""
    from docxkit.tables import booktabs

    xml = _doc()
    styled, _ = house(xml, read_all(xml)[0])
    ruled, _ = booktabs(styled, read_all(styled)[0])

    assert 'w:ascii="Arial Narrow"' in ruled
    assert "<w:cantSplit/>" in ruled
    assert "<w:tblBorders" in ruled or "<w:tcBorders" in ruled


def test_booktabs_writes_every_edge_in_SCHEMA_order_and_nil_edges_bare():
    """CT_TcBorders is top, left, bottom, right. Written top, bottom,
    left, right, every ruled table in every paper was schema-invalid,
    and Word's repaired copy failed tracked.build (ep3_sc, 2026-11-03)."""
    import re

    from lxml import etree

    from docxkit.tables import booktabs

    xml = _doc()
    styled, _ = house(xml, read_all(xml)[0])
    ruled, _ = booktabs(styled, read_all(styled)[0])

    boxes = re.findall(r"<w:tcBorders>(.*?)</w:tcBorders>", ruled)
    assert len(boxes) == 6                      # 3 rows x 2 cells
    rank = {"top": 0, "left": 1, "bottom": 2, "right": 3}
    for box in boxes:
        sides = re.findall(r"<w:(\w+) ", box)
        assert sides == sorted(sides, key=rank.__getitem__), box
        assert len(sides) == 4
    nil = re.findall(r'<w:\w+ w:val="nil"[^>]*/>', ruled)
    assert nil and all(e.endswith('w:val="nil"/>') for e in nil)
    etree.fromstring(ruled.encode())


_CNF = '<w:cnfStyle w:val="100000000000"/>'


def _styled_table(nested: int = 0) -> str:
    """ep3_sc's Table 3: a theme style, its look on, cnfStyle cached on
    every cell (7 here), and `nested` cells each holding a table with a
    cnfStyle of its own."""
    inner = ("<w:tbl><w:tblPr><w:tblStyle w:val='Inner'/></w:tblPr>"
             "<w:tblGrid><w:gridCol w:w='500'/></w:tblGrid><w:tr><w:tc>"
             f"<w:tcPr>{_CNF}</w:tcPr><w:p/></w:tc></w:tr></w:tbl>")

    def cell(k: int) -> str:
        return (f"<w:tc><w:tcPr>{_CNF}<w:tcW w:w='1000' w:type='dxa'/>"
                f"</w:tcPr><w:p><w:r><w:t>v{k}</w:t></w:r></w:p>"
                + (inner if k < nested else "") + "</w:tc>")
    rows = "".join(
        f"<w:tr><w:trPr>{_CNF}</w:trPr>{cell(k)}</w:tr>" if k < 2 else
        f"<w:tr>{cell(k)}</w:tr>" for k in range(7))
    return document(
        para(run("Table 3: Costs"))
        + '<w:tbl><w:tblPr><w:tblStyle w:val="GridTable4-Accent1"/>'
        '<w:tblW w:w="0" w:type="auto"/><w:tblLook w:val="04A0" '
        'w:firstRow="1" w:lastRow="0" w:firstColumn="1" w:lastColumn="0" '
        'w:noHBand="0" w:noVBand="1"/></w:tblPr><w:tblGrid>'
        "<w:gridCol w:w='1000'/></w:tblGrid>" + rows + "</w:tbl>")


@pytest.mark.parametrize("nested", [0, 3], ids=["no-nested", "3-nested"])
def test_booktabs_switches_a_theme_styles_CONDITIONAL_formats_off(nested):
    """Header fill, banding and a bold first column all survived the
    rules on ep3_sc (2026-11-03); only a render showed them. ep3_sc's
    table holds NO nested table, and with exactly one the guard's any()
    and all() agree — hence 0 and 3."""
    from lxml import etree

    from docxkit.tables import booktabs

    xml = _styled_table(nested)
    assert xml.count("<w:cnfStyle") == 7 + 2 + nested

    ruled, _ = booktabs(xml, read_all(xml)[0])

    assert 'w:firstRow="0"' in ruled and 'w:noHBand="1"' in ruled
    assert 'w:firstColumn="0"' in ruled and 'w:firstRow="1"' not in ruled
    assert ruled.count("<w:cnfStyle") == nested  # the nested tables' own
    assert '<w:tblStyle w:val="GridTable4-Accent1"/>' in ruled
    etree.fromstring(ruled.encode())


def test_a_table_with_NO_style_keeps_its_look():
    from docxkit.tables import booktabs

    xml = _styled_table().replace(
        '<w:tblStyle w:val="GridTable4-Accent1"/>', "")
    ruled, _ = booktabs(xml, read_all(xml)[0])

    assert 'w:firstRow="1"' in ruled and ruled.count("<w:cnfStyle") == 9


def test_a_tracked_table_is_refused():
    xml = _doc().replace(
        "<w:tc>", '<w:tc><w:p><w:ins w:id="9" w:author="A" '
        'w:date="2026-01-01T00:00:00Z"><w:r><w:t>new</w:t></w:r>'
        "</w:ins></w:p>", 1)
    with pytest.raises(AnchorError, match="tracked changes"):
        house(xml, read_all(xml)[0])


def test_house_rpr_names_the_face_on_all_four_attributes():
    """A cell holding a non-Latin character falls back to a different
    face for exactly that character otherwise — a stray glyph in one
    cell of an otherwise uniform table."""
    rpr = house_rpr("Arial Narrow", 10)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        assert f'{attr}="Arial Narrow"' in rpr
    assert '<w:szCs w:val="20"/>' in rpr


def test_by_caption_finds_the_table_this_styles():
    xml = _doc()
    _, report = house(xml, by_caption(xml, "Table A4:"))
    assert report.runs


# --- what the _table_layout run of 2026-08-18 found ----------------------
#
# 12 survivors in `_house_width`, every one on the arithmetic that
# splices the width into the properties — and the tests above assert
# that the two elements are somewhere `in out`, which is true wherever
# they land. Asking WHERE found an S2: `<w:tblW>` was going in FIRST,
# ahead of the `<w:tblStyle>` that CT_TblPr requires before it.


def _styled_doc() -> str:
    """A table built the way `body.table` builds one — with a tblStyle,
    which is what makes the order visible."""
    from docxkit.body import table as body_table
    return document(para(run("Table A4: Data sources"))
                    + body_table(["Country", "Source"], [["KZ", "UNFPA"]]))


def test_the_width_goes_in_its_SCHEMA_SLOT_not_at_the_front():
    """CT_TblPr is a sequence: tblStyle, then tblW, then tblLayout, then
    tblLook. Word repairs a table whose properties are out of order — it
    drops the misplaced ones on the next save, so the width silently
    stops applying some weeks later with nothing in any diff. The same
    failure `table_spacing` records for CT_PPr, and the same shape.

    `fit_columns` has done this correctly through `_set_tbl_pr` all
    along; this path spliced at `props.index(">") + 1` instead."""
    xml = _styled_doc()

    out, report = house(xml, read_all(xml)[0])

    assert report.width
    props = out[out.index("<w:tblPr>"):out.index("</w:tblPr>")]
    order = [props.index(t) for t in ("<w:tblStyle", "<w:tblW",
                                      "<w:tblLayout", "<w:tblLook")]
    assert order == sorted(order), props


def test_the_width_REPLACES_one_already_there_in_its_own_slot():
    """`body.table`'s default already carries a tblW — in the right
    place. Replacing it must not move it to the front either."""
    xml = _styled_doc()
    assert '<w:tblW w:w="5000" w:type="pct"/>' in xml

    out, _ = house(xml, read_all(xml)[0])

    props = out[out.index("<w:tblPr>"):out.index("</w:tblPr>")]
    assert props.count("<w:tblW") == 1
    assert props.count("<w:tblLayout") == 1
    assert props.index("<w:tblStyle") < props.index("<w:tblW")


def test_a_table_with_NO_properties_still_gets_them_first():
    """`w:tblPr` is CT_Tbl's first child, and a hand-built fragment has
    none at all — the other half of the same function."""
    xml = _doc()                      # conftest's bare <w:tbl>

    out, report = house(xml, read_all(xml)[0])

    assert report.width
    at = out.index("<w:tbl>")
    assert out[at:].startswith("<w:tbl><w:tblPr>")
    assert '<w:tblW w:w="5000" w:type="pct"/>' in out
    assert '<w:tblLayout w:type="autofit"/>' in out


def test_the_width_is_written_into_the_OUTER_table_not_a_nested_one():
    """`_set_tbl_pr`'s own warning, which this path did not have: a
    `re.sub` over the body writes into whichever tblPr comes first, and
    a nested table's is first whenever the outer table has none."""
    inner = ('<w:tbl><w:tblPr><w:tblStyle w:val="Inner"/></w:tblPr>'
             + row("x", "y") + "</w:tbl>")
    xml = document(para(run("Table A4: Data sources"))
                   + ("<w:tbl>" + "<w:tr><w:tc>" + inner + "</w:tc></w:tr>"
                      + "</w:tbl>"))

    out, _ = house(xml, read_all(xml)[0])

    start = out.index("<w:tbl>")
    outer = out[start:out.index("<w:tbl>", start + 1)]
    assert '<w:tblW w:w="5000" w:type="pct"/>' in outer, \
        "the outer table is the one that was asked for"
    assert 'w:val="Inner"' in out, "and the nested one keeps its own"


# The other half of the same cluster: 10 survivors in `_keep_with_table`,
# every one on the branch for a caption paragraph that ALREADY has a
# `w:pPr`. Every caption in a real manuscript has one — a Caption style,
# a justification, or both — and `_doc()` above builds one that has
# none, so the branch had never run.


def _captioned(ppr: str, text: str = "Table A4: Data sources") -> str:
    return document(f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"
                    + table(row("Country", "Source"),
                            row("Kazakhstan", "UNFPA")))


def _parses(xml: str) -> None:
    from lxml import etree
    etree.fromstring(xml.encode("utf-8"))


def test_keepNext_goes_after_the_pStyle_and_INSIDE_the_pPr():
    """S1: `existing[0] + existing[2].index(">") + 1` adds an offset
    INTO the properties' content to the offset OF the properties
    element, which are different coordinate systems. On a caption styled
    `Caption` it spliced the tag into the middle of an attribute —
    `w:val="Cap<w:keepNext/>tion"` — and reported success. The document
    does not open.

    CT_PPr also fixes where it belongs once it is inside: pStyle first,
    keepNext straight after it."""
    xml = _captioned('<w:pPr><w:pStyle w:val="Caption"/></w:pPr>')

    out, report = house(xml, read_all(xml)[0], caption="Table A4:")

    assert report.caption
    _parses(out)
    assert '<w:pStyle w:val="Caption"/><w:keepNext/>' in out
    assert 'w:val="Caption"' in out, "the style survived intact"


def test_keepNext_goes_FIRST_when_there_is_no_pStyle():
    """Nothing in CT_PPr may precede keepNext except pStyle, so a
    paragraph that only carries a justification takes it at the front."""
    xml = _captioned('<w:pPr><w:jc w:val="center"/></w:pPr>')

    out, _ = house(xml, read_all(xml)[0], caption="Table A4:")

    _parses(out)
    assert '<w:pPr><w:keepNext/><w:jc w:val="center"/></w:pPr>' in out


def test_an_EMPTY_pPr_is_expanded_rather_than_written_past():
    """`<w:pPr/>` is real Word output, and its span covers a
    self-closing tag: inserting after it puts `keepNext` outside the
    properties, where it is a paragraph child the schema has no slot
    for."""
    xml = _captioned("<w:pPr/>")

    out, _ = house(xml, read_all(xml)[0], caption="Table A4:")

    _parses(out)
    assert "<w:pPr><w:keepNext/></w:pPr>" in out


def test_keepNext_is_not_added_TWICE_to_a_styled_caption():
    """The idempotence the file already asserts, on the branch that had
    never run."""
    xml = _captioned('<w:pPr><w:pStyle w:val="Caption"/></w:pPr>')

    once, _ = house(xml, read_all(xml)[0], caption="Table A4:")
    twice, report = house(once, read_all(once)[0], caption="Table A4:")

    assert twice == once
    assert not report.caption
    assert once.count("<w:keepNext/>") == 1


# --- what a review of the fix above found (2026-08-18) -------------------
#
# Three more shapes on the same branch, each reported as success:


def test_keepNext_is_read_from_the_LIVE_properties_not_the_history():
    """`w:pPrChange` carries the formatting a tracked change REPLACED,
    and a caption whose history had keepNext was reported as already
    done while its live properties never got it. The caption then splits
    from its table at the page break, and `house` said it was fine."""
    xml = _captioned('<w:pPr><w:pStyle w:val="Caption"/>'
                     '<w:pPrChange w:id="1" w:author="a"><w:pPr>'
                     "<w:keepNext/></w:pPr></w:pPrChange></w:pPr>")

    out, report = house(xml, read_all(xml)[0], caption="Table A4:")

    assert report.caption
    _parses(out)
    assert '<w:pStyle w:val="Caption"/><w:keepNext/><w:pPrChange' in out
    assert out.count("<w:keepNext/>") == 2, "the snapshot keeps its own"


def test_a_pStyle_written_with_a_CLOSING_tag_still_comes_first():
    """`<w:pStyle .../>` and `<w:pStyle ...></w:pStyle>` are the same
    element; matching only the first put keepNext ahead of the style,
    which is the out-of-order property Word drops on the next save."""
    xml = _captioned('<w:pPr><w:pStyle w:val="Caption"></w:pStyle></w:pPr>')

    out, _ = house(xml, read_all(xml)[0], caption="Table A4:")

    _parses(out)
    assert ('<w:pStyle w:val="Caption"></w:pStyle><w:keepNext/>' in out)


def test_a_keepNext_declared_OFF_is_rewritten_not_doubled():
    """ST_OnOff again: `w:val="0"` is a keepNext that says no. CT_PPr
    allows one, so adding a second leaves Word to choose between them on
    open — and it may choose the one that says no."""
    xml = _captioned('<w:pPr><w:pStyle w:val="Caption"/>'
                     '<w:keepNext w:val="0"/></w:pPr>')

    out, report = house(xml, read_all(xml)[0], caption="Table A4:")

    assert report.caption
    _parses(out)
    assert out.count("<w:keepNext") == 1
    assert 'w:val="0"' not in out


def test_a_keepNext_already_ON_is_left_alone():
    xml = _captioned('<w:pPr><w:pStyle w:val="Caption"/><w:keepNext/></w:pPr>')

    out, report = house(xml, read_all(xml)[0], caption="Table A4:")

    assert not report.caption
    assert out.count("<w:keepNext/>") == 1


def test_the_width_reaches_an_outer_table_that_has_NO_GRID_of_its_own():
    """The nested-table guard, in the case the fixture above missed: the
    outer table has no `w:tblGrid`, so the first one in the body is the
    INNER table's. `house` wrote the outer table's width into the inner
    table's properties and reported success."""
    inner = ('<w:tbl><w:tblPr><w:tblStyle w:val="Inner"/>'
             '<w:tblW w:w="1234" w:type="dxa"/></w:tblPr>'
             '<w:tblGrid><w:gridCol w:w="800"/></w:tblGrid>'
             + row("x") + "</w:tbl>")
    xml = document(para(run("Table A4: Data sources"))
                   + "<w:tbl><w:tr><w:tc>" + inner + "</w:tc></w:tr></w:tbl>")

    out, report = house(xml, read_all(xml)[0])

    assert report.width
    start = out.index("<w:tbl>")
    outer = out[start:out.index("<w:tbl>", start + 1)]
    assert '<w:tblW w:w="5000" w:type="pct"/>' in outer
    assert 'w:w="1234"' in out, "the nested table keeps its own width"


def test_house_REPAIRS_a_table_the_previous_release_misordered():
    """The remediation the fix above needs to be worth anything: every
    table `house` touched before it wrote `w:tblW` and `w:tblLayout`
    ahead of `w:tblStyle`, and re-running the corrected pass is what a
    paper would do about it. Replacing a property where it stands cannot
    move it, so the run came back byte-identical and reported the table
    as already correct."""
    misordered = ('<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/>'
                  '<w:tblLayout w:type="autofit"/>'
                  '<w:tblStyle w:val="Table"/><w:tblLook w:val="04A0"/>'
                  "</w:tblPr>"
                  '<w:tblGrid><w:gridCol w:w="800"/><w:gridCol w:w="800"/>'
                  "</w:tblGrid>" + row("a", "b") + "</w:tbl>")
    xml = document(para(run("Table A4: Data sources")) + misordered)

    out, report = house(xml, read_all(xml)[0])

    assert report.width, "the repair is a change, and says so"
    props = out[out.index("<w:tblPr>"):out.index("</w:tblPr>")]
    order = [props.index(t) for t in ("<w:tblStyle", "<w:tblW",
                                      "<w:tblLayout", "<w:tblLook")]
    assert order == sorted(order), props
    assert props.count("<w:tblW") == 1 and props.count("<w:tblLayout") == 1

    again, second = house(out, read_all(out)[0])
    assert again == out and not second.width, "and it settles"


def test_the_report_SAYS_what_house_set_and_what_it_did_not():
    """`HouseReport.format`, which nothing had read: five mutants lived
    in the two optional clauses, and each of them is a line that claims
    work the call did not do — or hides work it did.

    The clauses are optional because `house` is called both ways: a
    table already at full width, or one with no caption to keep, and a
    report that says "full width" either way tells a person nothing
    about the call they just made."""
    xml = _doc()

    _out, both = house(xml, read_all(xml)[0], caption="Table A4:")
    _out, plain = house(xml, read_all(xml)[0])
    plain.width = False

    assert both.format() == (
        f"house style: {both.runs} run(s) and {both.paragraphs} cell "
        f"paragraph(s) set, {both.rows} row(s) cantSplit, full width, "
        f"caption kept with the table")
    assert plain.format().endswith("row(s) cantSplit")
    assert "full width" not in plain.format()
    assert "caption" not in plain.format()


def test_stars_ALREADY_raised_do_not_stop_the_ones_after_them():
    """`continue`, not `break`, and the cell that is already done has to
    come FIRST for the fixture to say anything — a `continue` is free to
    mutate unless the item it skips is the first one.

    Half-done tables are the ordinary case here: the pass is run again
    after a table is edited, and every cell it raised last time takes
    this branch."""
    from docxkit.tables import read_all, superscript_stars

    def cell(text: str, *, raised: bool) -> str:
        if not raised:
            return (f'<w:tc><w:tcPr><w:tcW w:w="1000" w:type="dxa"/>'
                    f"</w:tcPr><w:p><w:r><w:t>{text}</w:t></w:r>"
                    "</w:p></w:tc>")
        head, stars = text.rstrip("*"), text[len(text.rstrip("*")):]
        return ('<w:tc><w:tcPr><w:tcW w:w="1000" w:type="dxa"/></w:tcPr>'
                f"<w:p><w:r><w:t>{head}</w:t></w:r>"
                '<w:r><w:rPr><w:vertAlign w:val="superscript"/></w:rPr>'
                f"<w:t>{stars}</w:t></w:r></w:p></w:tc>")

    body = ('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
            '<w:gridCol w:w="1000"/></w:tblGrid><w:tr>'
            + cell("-0.250***", raised=True)
            + cell("0.031**", raised=False) + "</w:tr></w:tbl>")
    xml = f"<w:document {NS}><w:body>{body}</w:body></w:document>"

    out, count = superscript_stars(xml, read_all(xml)[0])

    assert count == 1, "the second cell was never reached"
    assert out.count('<w:vertAlign w:val="superscript"/>') == 2


# --- what is left in the house pass, and why ----------------------------
#
# `inner = wanted[wanted.index(">") + 1:...]` -> `| 1`, `^ 1`. Both
# callers pass `rPr` or `pPr`, and `<w:rPr>` puts its `>` at index 6 —
# an even one, where `6 | 1` and `6 ^ 1` are both 7. A tag of odd length
# (`trPr`, `tcPr`) would separate them, and nothing calls it with one:
# the equivalence is about the CALLERS, not the arithmetic, so a third
# caller is where to look if these ever come back.
#
# `if i == 0` in `booktabs` -> `<=`. `i` enumerates rows, so it is never
# negative and the two spellings ask the same question.


def test_a_report_says_full_width_only_when_it_WROTE_one():
    """`width` and `caption` are set on the branches that do the work,
    so their defaults are what the caller reads when the work was not
    asked for — and a default of True is a report that reads as success
    for a table nobody widened."""
    xml = _doc()

    out, report = house(xml, read_all(xml)[0], width=False)

    assert report.width is False
    assert report.caption is False
    assert "full width" not in report.format()
    assert "caption" not in report.format()
    assert "<w:tblW" not in out[out.index("<w:tbl"):]


# --- what the _table_layout sweep of 2026-12-18 found --------------------
#
# Two branches no fixture had reached — a styled `w:tblPr` with no
# `w:tblLook`, and a paragraph mark written `<w:rPr/>` — and four places
# where a `!=` mutated to `<` lived because every fixture's new XML
# happened to SORT below its old: a bare run gains `<w:rPr>` ahead of
# `<w:t>`, and `b` < `r`. Real content sorts both ways.


def _without_look(after: str) -> str:
    """`_styled_table`'s properties with no `w:tblLook`, and `after` —
    an element CT_TblPr puts behind it — where the look would end."""
    xml = re.sub(r"<w:tblLook\b[^>]*/>", "", _styled_table(), count=1)
    return xml.replace("</w:tblPr>", f"{after}</w:tblPr>", 1)


@pytest.mark.parametrize("after", ["", '<w:tblCaption w:val="Costs"/>',
                                   '<w:tblDescription w:val="By year"/>'],
                         ids=["bare", "caption", "description"])
def test_a_styled_table_with_NO_tblLook_gets_one_in_its_SCHEMA_SLOT(after):
    """A generator that writes the style alone leaves a `w:tblPr` with no
    `w:tblLook`, and the conditional formats are then the style's
    defaults — on. The branch that adds the look had never run. CT_TblPr
    puts it after the width and BEFORE `w:tblCaption` and
    `w:tblDescription`: the mutants spliced it one character short of
    the end — inside the width's own tag, a file that does not open — or
    behind the caption, the misordered property Word drops on save."""
    from lxml import etree

    from docxkit.tables import booktabs

    xml = _without_look(after)
    assert "<w:tblLook" not in xml

    ruled, _ = booktabs(xml, read_all(xml)[0])

    etree.fromstring(ruled.encode())
    props = ruled[ruled.index("<w:tblPr>"):ruled.index("</w:tblPr>")]
    assert props.count("<w:tblLook") == 1, props
    assert 'w:firstRow="0"' in props and 'w:noHBand="1"' in props
    order = [props.index(t) for t in ("<w:tblStyle", "<w:tblW", "<w:tblLook")]
    assert order == sorted(order), props
    if after:
        assert props.index("<w:tblLook") < props.index(after), props
    assert ruled.count("<w:cnfStyle") == 0


@pytest.mark.parametrize("mark", ["<w:rPr/>", "<w:rPr><w:i/></w:rPr>"],
                         ids=["self-closing", "italic"])
def test_the_paragraph_MARK_is_merged_whatever_its_rPr_holds(mark):
    """`_house_para` tells a self-closing mark `<w:rPr/>` from one with
    content. Swapped or blurred, a `<w:rPr/>` sent it looking for a
    `</w:rPr>` that is not there, and `house` raised on a cell Word
    wrote; a mark with content was read as empty and its properties
    REPLACED by the bare face — the wholesale replacement this pass was
    rewritten to stop, back by another road."""
    from lxml import etree

    xml = document(para(run("Table 1: Pupils")) + "<w:tbl><w:tr>"
                   + _cell("Girls", ppr=f"<w:pPr>{mark}</w:pPr>")
                   + "</w:tr></w:tbl>")

    out, report = house(xml, read_all(xml)[0])

    etree.fromstring(out.encode())
    cell = out[out.index("<w:tc>"):out.index("</w:tc>")]
    ppr = cell[cell.index("<w:pPr>"):cell.index("</w:pPr>")]
    assert ppr.count("<w:rPr") == 1, ppr
    assert 'w:ascii="Arial Narrow"' in ppr and '<w:sz w:val="20"/>' in ppr
    assert ("<w:i/>" in ppr) == ("<w:i/>" in mark), "the mark's own italic"
    assert report.paragraphs == 1


def test_EVERY_row_marked_tblHeader_is_bold_not_only_the_first():
    """A two-row header — a group row over a column row, both marked to
    repeat — is ordinary. With the walk over the rows emptied, or the
    empty-`w:trPr` check asked of the whole match, no row read as marked,
    row 0 stood in for the header, and the second header row came out
    plain. The flextable above cannot show it: its header runs were
    bold before `house` touched them."""
    from docxkit.tables import rows_of

    xml = document(para(run("Table 1: Pupils")) + "<w:tbl>"
                   + f"<w:tr>{_HEAD}{_cell('')}{_cell('Marks')}</w:tr>"
                   + f"<w:tr>{_HEAD}{_cell('Group')}{_cell('Mean')}</w:tr>"
                   + f"<w:tr>{_cell('Girls')}{_cell('0.21')}</w:tr>"
                   + "</w:tbl>")

    out, _ = house(xml, read_all(xml)[0])

    body = out[out.index("<w:tbl"):out.index("</w:tbl>")]
    rows = [m.group(0) for m in rows_of(body)]
    assert [r.count("<w:b/>") for r in rows] == [2, 2, 0]


def test_the_report_COUNTS_a_run_or_paragraph_that_already_had_properties():
    """`runs += body != run.group(0)` as `<`, and the same for
    paragraphs: a run was counted only if its new XML sorted BELOW the
    old. A run already bold or italic gains `<w:rFonts` ahead of its
    `<w:b/>` or `<w:i/>`, and a right-aligned paragraph gains
    `<w:spacing` ahead of its `<w:jc` — both sort higher, both were set,
    and neither was counted. Month_of_birth's Table 1 in miniature has
    11 runs and 10 paragraphs, every one of them changed."""
    xml = _flextable()

    _out, report = house(xml, read_all(xml)[0])

    assert (report.runs, report.paragraphs, report.rows) == (11, 10, 5)


def test_widening_a_table_Word_set_to_AUTO_width_is_REPORTED():
    """`return out, out != body` as `<`: "full width" was reported only
    when the new properties sorted below the old. Word writes an
    autofit table's width as `<w:tblW w:w="0" w:type="auto"/>`, and
    `5000` sorts above `0` — so the commonest width Word writes was
    replaced and the report said the table had been left alone. The
    fixtures above sorted the lucky way: no properties at all, or a
    `dxa` width starting with a 9."""
    xml = document(para(run("Table 3: Costs"))
                   + '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/>'
                   '<w:tblW w:w="0" w:type="auto"/><w:tblLook w:val="04A0"/>'
                   '</w:tblPr><w:tblGrid><w:gridCol w:w="1000"/>'
                   '<w:gridCol w:w="1000"/></w:tblGrid>'
                   + row("Country", "Source") + "</w:tbl>")

    out, report = house(xml, read_all(xml)[0])

    assert '<w:tblW w:w="5000" w:type="pct"/>' in out
    assert report.width
    assert "full width" in report.format()


def test_house_rpr_is_BOLD_only_when_asked():
    """`bold=False` is the default, and `house_ppr` — a cell paragraph's
    house default — leans on it. Defaulted True, or the condition
    inverted, every empty cell that inherits the default reads bold and
    `house_rpr(..., bold=True)` gives a header that is not."""
    from docxkit.tables import house_ppr

    assert "<w:b/>" not in house_rpr("Arial Narrow", 10)
    assert "<w:b/>" not in house_ppr("Arial Narrow", 10)
    bold = house_rpr("Arial Narrow", 10, bold=True)
    assert bold.count("<w:b/>") == 1
    # EG_RPrBase order: rFonts, then b, then the sizes
    at = [bold.index(t) for t in ("<w:rFonts", "<w:b/>", "<w:sz ")]
    assert at == sorted(at), bold


def test_keep_together_reaches_a_cell_paragraph_that_ALREADY_has_properties():
    """`if new != p.group(0)` as `<` — and here the splice sits under the
    guard, not only the count. A centred cell, `<w:pPr><w:jc .../>`,
    gains `<w:keepNext/>` AHEAD of its `w:jc`, which sorts above the old:
    the row was left free to leave its table, and the call said it had
    changed nothing. Word centres the number columns of most tables."""
    from docxkit.tables import keep_together, rows_of

    def cell(text: str) -> str:
        return ('<w:tc><w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r>'
                f"<w:t>{text}</w:t></w:r></w:p></w:tc>")

    xml = document(para(run("Table 1: Pupils")) + "<w:tbl>"
                   + "".join(f"<w:tr>{cell(k)}{cell(k)}</w:tr>"
                             for k in ("Group", "Girls", "Boys"))
                   + "</w:tbl>")

    out, changed = keep_together(xml, read_all(xml)[0])

    _parses(out)
    body = out[out.index("<w:tbl"):out.index("</w:tbl>")]
    rows = [m.group(0) for m in rows_of(body)]
    assert [r.count("<w:keepNext/>") for r in rows] == [2, 2, 0]
    assert changed == 4
