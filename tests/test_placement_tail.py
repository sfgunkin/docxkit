"""`cantSplit` alone, and a long table's tail bound to its notes.

LI7 G-X6 (2026-12-13): Table A2 ran to three sheets and ended at a
sheet's foot, and its Notes stood alone on the next one. The repair is
`cantSplit` on every row and `keepNext` on the last row group, and no
public writer did either without also doing something the author had not
asked for — so the stage reached into `placement._flag/_ppr/_trpr`.
"""
from __future__ import annotations

import pytest
from lxml import etree

from docxkit import placement
from docxkit.errors import PackageError

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def P(text: str, ppr: str = "") -> str:
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def ROW(text: str, trpr: str = "") -> str:
    return (f"<w:tr>{trpr}<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p>"
            f"</w:tc></w:tr>")


def body(xml: str) -> etree._Element:
    root = etree.fromstring(
        f"<w:document {W}><w:body>{xml}</w:body></w:document>".encode())
    found = root.find(NS + "body")
    assert found is not None
    return found


def keeps(row: etree._Element) -> bool:
    return any(p.find(NS + "pPr/" + NS + "keepNext") is not None
               for p in row.iter(NS + "p"))


def rows_of(tbl: etree._Element) -> list[etree._Element]:
    return tbl.findall(NS + "tr")


def LONG(n: int = 5) -> str:
    return "<w:tbl>" + "".join(ROW(f"r{i}") for i in range(n)) + "</w:tbl>"


# ------------------------------------------------------------ cant_split --


def test_cant_split_sets_the_ROW_property_and_nothing_else():
    """No face, no width, no keepNext: `tables.house` would restyle a
    table the author typeset, and `keep_together` would bind it whole."""
    b = body(P("Table 1. Long") + LONG(3) + P("Note. x"))
    before = [etree.tostring(p) for p in b.iter(NS + "p")]
    tbl = b.find(NS + "tbl")
    assert tbl is not None

    assert placement.cant_split(tbl) == 3

    assert all(r.find(NS + "trPr/" + NS + "cantSplit") is not None
               for r in rows_of(tbl))
    assert [etree.tostring(p) for p in b.iter(NS + "p")] == before, \
        "no paragraph — caption, cell or note — was touched"
    assert placement.cant_split(tbl) == 0, "idempotent"


def test_cant_split_goes_where_the_schema_puts_it_beside_other_row_props():
    """`CT_TrPr`: cantSplit before tblHeader, and every property before
    the row's revision mark."""
    tbl = body("<w:tbl>"
               + ROW("head", "<w:trPr><w:tblHeader/></w:trPr>")
               + ROW("body", '<w:trPr><w:ins w:id="1" w:author="a"/>'
                             "</w:trPr>")
               + "</w:tbl>").find(NS + "tbl")
    assert tbl is not None

    placement.cant_split(tbl)

    props = [r.find(NS + "trPr") for r in rows_of(tbl)]
    assert all(p is not None for p in props)
    names = [[etree.QName(c).localname for c in p]
             for p in props if p is not None]
    assert names == [["cantSplit", "tblHeader"], ["cantSplit", "ins"]]


def test_a_cantSplit_SWITCHED_OFF_is_switched_on_and_the_audit_agrees():
    """``w:val="false"`` is the property present and declining. The
    shared writer saw the element, took the job as done, and left it:
    the audit (which reads the value) still said "row may split"."""
    off = '<w:trPr><w:cantSplit w:val="false"/></w:trPr>'
    b = body(P("Table 1. T") + "<w:tbl>" + ROW("a", off) + "</w:tbl>")
    tbl = b.find(NS + "tbl")
    assert tbl is not None

    assert placement.cant_split(tbl) == 1

    node = tbl.find(f"{NS}tr/{NS}trPr/{NS}cantSplit")
    assert node is not None and node.get(NS + "val") is None


def test_keep_together_switches_on_a_property_that_says_OFF_too():
    """The same writer under `keep_together`, which `place` runs: a
    table arriving with ``keepNext w:val="0"`` stayed unbound while the
    report counted it "kept together"."""
    doc = {"word/document.xml": (
        f"<w:document {W}><w:body>"
        + P("See table 1.") + P("Table 1. T", '<w:pPr><w:keepNext w:val="0"/>'
                                               "</w:pPr>")
        + "<w:tbl>" + ROW("a", '<w:trPr><w:cantSplit w:val="off"/></w:trPr>')
        + ROW("b") + "</w:tbl></w:body></w:document>").encode()}

    out, report = placement.place(doc)

    assert report.placements[0].kept_together
    assert placement.audit(out).ok, placement.audit(out).format()


def test_cant_split_leaves_a_NESTED_tables_rows_alone():
    """A search over a `w:tbl` is not a search over THAT table."""
    inner = "<w:tbl>" + ROW("inner") + "</w:tbl>"
    outer = ("<w:tbl><w:tr><w:tc>" + inner + "<w:p/></w:tc></w:tr></w:tbl>")
    tbl = body(outer).find(NS + "tbl")
    assert tbl is not None

    assert placement.cant_split(tbl) == 1

    nested = tbl.find(f"{NS}tr/{NS}tc/{NS}tbl")
    assert nested is not None
    assert nested.find(f"{NS}tr/{NS}trPr") is None


def test_switching_cant_split_OFF_creates_no_empty_row_properties():
    """A row with no `w:trPr` has nothing to remove; writing an empty
    one would change bytes no edit asked for."""
    tbl = body("<w:tbl>" + ROW("bare")
               + ROW("set", "<w:trPr><w:cantSplit/></w:trPr>")
               + "</w:tbl>").find(NS + "tbl")
    assert tbl is not None

    assert placement.cant_split(tbl, on=False) == 1

    bare, done = rows_of(tbl)
    assert bare.find(NS + "trPr") is None
    assert done.find(f"{NS}trPr/{NS}cantSplit") is None


def test_cant_split_refuses_anything_but_a_table():
    with pytest.raises(PackageError, match="w:tbl"):
        placement.cant_split(body(P("x"))[0])


# --------------------------------------------------- keep_tail_with_notes --


def test_the_TAIL_binds_to_the_notes_and_the_rows_above_it_stay_free():
    """Five rows, `rows=2`: rows 3 and 4 keep with next — the last one
    too, since it is the row that binds the table to its first note —
    the first note keeps with the second, and the second, which ends the
    block, does not drag the prose after it along."""
    b = body(P("Table A2. Long") + LONG(5)
             + P("Note. one") + P("Source: two") + P("Prose after."))
    block = list(b)[:4]

    placement.keep_tail_with_notes(block, rows=2)

    tbl = block[1]
    assert [keeps(r) for r in rows_of(tbl)] == [False, False, False, True,
                                                 True]
    one, two, after = list(b)[2:]
    assert one.find(f"{NS}pPr/{NS}keepNext") is not None
    assert two.find(f"{NS}pPr/{NS}keepNext") is None
    assert after.find(NS + "pPr") is None, "the prose is not the block's"
    assert block[0].find(NS + "pPr") is None, "the caption is not the tail"
    assert all(r.find(NS + "trPr") is None for r in rows_of(tbl)), \
        "cantSplit is cant_split's to write"


def test_the_last_note_is_UNBOUND_even_when_it_arrived_bound():
    """Whatever bound it — a previous `keep_together`, the author — the
    paragraph that ends the block must let go of what follows."""
    b = body(P("Table 1. T") + LONG(3)
             + P("Note. only", "<w:pPr><w:keepNext/></w:pPr>"))

    placement.keep_tail_with_notes(list(b), rows=1)

    assert list(b)[2].find(f"{NS}pPr/{NS}keepNext") is None
    assert [keeps(r) for r in rows_of(list(b)[1])] == [False, False, True]


def test_rows_past_the_table_bind_every_row():
    b = body(P("Table 1. T") + LONG(2) + P("Note. n"))

    placement.keep_tail_with_notes(list(b), rows=9)

    assert [keeps(r) for r in rows_of(list(b)[1])] == [True, True]


def test_a_table_with_NO_notes_under_it_is_refused():
    """The last row would bind to the next paragraph of prose. A blank
    spacer under the table is not a note."""
    b = body(P("Table 1. T") + LONG(2) + "<w:p/>")

    with pytest.raises(PackageError, match="nothing in this block"):
        placement.keep_tail_with_notes(list(b))


def test_a_block_with_no_table_and_a_tail_of_no_rows_are_refused():
    with pytest.raises(PackageError, match="no table"):
        placement.keep_tail_with_notes(list(body(P("Figure 1. F"))))
    with pytest.raises(ValueError, match="at least 1"):
        placement.keep_tail_with_notes(
            list(body(P("Table 1. T") + LONG(2) + P("Note. n"))), rows=0)


def test_the_tail_and_cant_split_together_pass_the_row_half_of_the_audit():
    """The two calls are the repair LI7 hand-rolled. `audit` still asks
    every row to keep with the next — the whole-table rule — so only its
    cantSplit half is the tail's to satisfy."""
    doc = (P("See table 1.") + P("Table 1. T") + LONG(4)
           + P("Note. n") + P("After."))
    b = body(doc)
    block = list(b)[1:4]
    placement.keep_tail_with_notes(block, rows=2)
    tbl = block[1]
    placement.cant_split(tbl)
    parts = {"word/document.xml": etree.tostring(b.getroottree())}

    kinds = {f.kind for f in placement.audit(parts).findings}

    assert "row may split" not in kinds
