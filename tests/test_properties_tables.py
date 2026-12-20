"""Properties of the two cell writers, `tables.set_cell` and `update`.

`test_properties.py` asks its invariants of the table mutators that
restyle a table (`fit_columns`, `bottom_border`, `keep_together`,
`superscript_stars`). The two that rewrite a cell's TEXT had none
(2026-12-20). Each oracle here is read off the generated table, never
off the function under test:

* the written cell reads back as written, and every other cell — in
  this table and the next — reads as it did;
* every byte outside the table is the byte it was, and every cell keeps
  its ``w:tcPr`` (width, shading) byte for byte;
* a second write of the same thing changes nothing: for `update` that
  is the documented no-op proof, "regenerate with same data" reporting
  zero changes;
* `update`'s report names exactly the cells whose text changed;
* a number `update` prints is the number it was given, to the places
  the cell prints;
* stars written into a table that raises its stars print raised.

A refusal is an `AnchorError` — the documented contract, here a cell of
two lines — and passes. Any other exception fails the property.

Tables are built from what results tables hold: numbers in each of the
shapes `_render_value` copies (decimal comma, thousands separator,
typographic minus, percent, bracketed SE), significance stars raised in
one table and inline in the next, text split across runs, empty cells
as Word writes them (``<w:p/>``, an NBSP), two-line cells, a merged
group header, and shading.
"""
from __future__ import annotations

import re

import pytest
from conftest import NS
from lxml import etree

pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, event, given, settings
from hypothesis import strategies as st

from docxkit import tables
from docxkit._xml import escape
from docxkit.errors import AnchorError

SETTINGS = settings(max_examples=60, deadline=None,
                    suppress_health_check=[HealthCheck.too_slow])

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

#: Every printed shape `_render_value` copies, and one it does not.
NUMBERS = ["0.32", "0,32", "1,234", "1 234.5", "−0.25", "12", "3.10",
           "45%", "(0.05)", "0.017"]
WORDS = ["Country", "Poland", "n/a", "—", "R&D", "Total"]
STARS = ["*", "**", "***"]
NARROW = '<w:rFonts w:ascii="Arial Narrow"/><w:sz w:val="20"/>'
LOOKS = ["", "<w:b/>", NARROW]
RAISED = '<w:vertAlign w:val="superscript"/>'
SHADING = ["", '<w:shd w:val="clear" w:color="auto" w:fill="D9D9D9"/>']


def run(s: str, look: str = "") -> str:
    rpr = f"<w:rPr>{look}</w:rPr>" if look else ""
    space = ' xml:space="preserve"' if s != s.strip(" ") else ""
    return f"<w:r>{rpr}<w:t{space}>{escape(s)}</w:t></w:r>"


@st.composite
def cell_xml(draw: st.DrawFn, raised: bool) -> str:
    look = draw(st.sampled_from(LOOKS))
    kind = draw(st.sampled_from(["number", "number", "starred", "word",
                                 "split", "empty", "nbsp", "two_lines"]))
    number = draw(st.sampled_from(NUMBERS))
    if kind == "number":
        body = f"<w:p>{run(number, look)}</w:p>"
    elif kind == "starred":
        stars = draw(st.sampled_from(STARS))
        body = (f"<w:p>{run(number, look)}{run(stars, look + RAISED)}</w:p>"
                if raised else f"<w:p>{run(number + stars, look)}</w:p>")
    elif kind == "word":
        body = f"<w:p>{run(draw(st.sampled_from(WORDS)), look)}</w:p>"
    elif kind == "split":
        cut = draw(st.integers(1, len(number) - 1))
        body = (f"<w:p>{run(number[:cut], look)}{run(number[cut:], look)}"
                "</w:p>")
    elif kind == "empty":
        body = "<w:p/>"
    elif kind == "nbsp":
        body = f"<w:p>{run(chr(0xA0), look)}</w:p>"
    else:           # a coefficient over its standard error
        body = (f"<w:p>{run(number, look)}</w:p>"
                f"<w:p>{run('(0.05)', look)}</w:p>")
    shading = draw(st.sampled_from(SHADING))
    return (f'<w:tc><w:tcPr><w:tcW w:w="1200" w:type="dxa"/>{shading}'
            f"</w:tcPr>{body}</w:tc>")


@st.composite
def table_xml(draw: st.DrawFn) -> str:
    cols = draw(st.integers(2, 4))
    raised = draw(st.booleans())
    rows = []
    if draw(st.booleans()):         # a merged group header: one cell
        rows.append(f'<w:tr><w:tc><w:tcPr><w:tcW w:w="{1200 * cols}" '
                    f'w:type="dxa"/><w:gridSpan w:val="{cols}"/></w:tcPr>'
                    f"<w:p>{run('Group')}</w:p></w:tc></w:tr>")
    for _ in range(draw(st.integers(1, 4))):
        cells = "".join(draw(cell_xml(raised)) for _ in range(cols))
        rows.append(f"<w:tr>{cells}</w:tr>")
    grid = '<w:gridCol w:w="1200"/>' * cols
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{1200 * cols}" w:type="dxa"/>'
            f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{''.join(rows)}"
            "</w:tbl>")


@st.composite
def document_xml(draw: st.DrawFn) -> str:
    """Prose, then one or two tables, each followed by a paragraph."""
    blocks = [f"<w:p>{run('Table 1. Results')}</w:p>"]
    for _ in range(draw(st.integers(1, 2))):
        blocks += [draw(table_xml()), f"<w:p>{run('Note: N = 512.')}</w:p>"]
    return f"<w:document {NS}><w:body>{''.join(blocks)}</w:body></w:document>"


#: What a cell may be set to: printed shapes, starred numbers, prose.
cell_text = st.one_of(
    st.sampled_from(NUMBERS + WORDS + [""]),
    st.builds(lambda n, s: n + s, st.sampled_from(NUMBERS[:7]),
              st.sampled_from(STARS)),
    st.text(alphabet="abcXY.,()'’&<>%019", min_size=1, max_size=10)
    .map(str.strip).filter(bool))

#: Numbers `update` prints right wherever they land. NARROWED for BACKLOG
#: S2 (2026-12-20): into a cell with no number to copy a shape from, a
#: value at or above 1e6, or below 1e-4, prints in exponent form, `1e+06`,
#: which `parse_number` reads as 1.0. Widen to +-1e9 with the fix, and
#: delete the pin at the end of this file.
_NO_EXPONENT = st.one_of(st.integers(-999_999, 999_999), st.just(0.0),
                         st.floats(1e-4, 999_999.0),
                         st.floats(-999_999.0, -1e-4))

#: What `update` may be handed: what a DataFrame holds.
cell_value = st.one_of(st.none(), st.sampled_from(NUMBERS + WORDS),
                       _NO_EXPONENT)


def parse(xml: str) -> etree._Element:
    return etree.fromstring(xml.encode("utf-8"))


def cell_properties(xml: str) -> list[str]:
    return re.findall(r"<w:tcPr>.*?</w:tcPr>", xml)


def raises_stars(tbl: etree._Element) -> bool:
    return any(r.find(f"{W}rPr/{W}vertAlign") is not None
               and "*" in "".join(t.text or "" for t in r.iter(f"{W}t"))
               for r in tbl.iter(f"{W}r"))


def stars_print_raised(tc: etree._Element) -> bool:
    """Every ``*`` in the cell sits in a superscript run."""
    for r in tc.iter(f"{W}r"):
        if "*" in "".join(t.text or "" for t in r.iter(f"{W}t")):
            align = r.find(f"{W}rPr/{W}vertAlign")
            if align is None or align.get(f"{W}val") != "superscript":
                return False
    return True


def outside_holds(xml: str, out: str, table: tables.Table) -> None:
    assert out.startswith(xml[:table.start]), "bytes before the table moved"
    assert out.endswith(xml[table.end:]), "bytes after the table moved"
    assert cell_properties(out) == cell_properties(xml), "a w:tcPr changed"


def a_block(table: tables.Table, data: st.DataObject
            ) -> tuple[int, int, int, int]:
    """(row0, col0, height, width) lying inside `table`."""
    r0 = data.draw(st.integers(0, len(table.rows) - 1), label="row0")
    height = data.draw(st.integers(1, len(table.rows) - r0), label="height")
    narrowest = min(len(r) for r in table.rows[r0:r0 + height])
    c0 = data.draw(st.integers(0, narrowest - 1), label="col0")
    width = data.draw(st.integers(1, narrowest - c0), label="width")
    return r0, c0, height, width


# -------------------------------------------------------------- set_cell ---


@SETTINGS
@given(xml=document_xml(), text=cell_text, data=st.data())
def test_set_cell_writes_that_cell_and_nothing_else(xml, text, data):
    before = tables.read_all(xml)
    t = data.draw(st.sampled_from(before), label="table")
    r = data.draw(st.integers(0, len(t.rows) - 1), label="row")
    c = data.draw(st.integers(0, len(t.rows[r]) - 1), label="col")
    try:
        out = tables.set_cell(xml, t, r, c, text)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    parse(out)

    want = [[list(cells) for cells in tb.rows] for tb in before]
    want[t.index][r][c] = text
    assert [tb.rows for tb in tables.read_all(out)] == want
    outside_holds(xml, out, t)
    again = tables.set_cell(out, tables.read_all(out)[t.index], r, c, text)
    assert again == out, "a second identical write changed the document"


@SETTINGS
@given(xml=document_xml(), number=st.sampled_from(NUMBERS[:7]),
       stars=st.sampled_from(STARS), data=st.data())
def test_set_cell_keeps_stars_raised_where_the_table_raises_them(
        xml, number, stars, data):
    """BACKLOG S2 (Misconceptions W7, 770 cells): stars written into the
    number's run printed full size and wrapped every coefficient."""
    t = data.draw(st.sampled_from(tables.read_all(xml)), label="table")
    r = data.draw(st.integers(0, len(t.rows) - 1), label="row")
    c = data.draw(st.integers(0, len(t.rows[r]) - 1), label="col")
    try:
        out = tables.set_cell(xml, t, r, c, number + stars)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    tbl = list(parse(out).iter(f"{W}tbl"))[t.index]
    tc = tbl.findall(f"{W}tr")[r].findall(f"{W}tc")[c]
    raised = raises_stars(list(parse(xml).iter(f"{W}tbl"))[t.index])
    event(f"table raises its stars: {raised}")
    assert stars_print_raised(tc) == raised


# ---------------------------------------------------------------- update ---


@SETTINGS
@given(xml=document_xml(), data=st.data())
def test_update_reports_exactly_what_it_changed_and_twice_is_once(xml, data):
    before = tables.read_all(xml)
    t = data.draw(st.sampled_from(before), label="table")
    r0, c0, height, width = a_block(t, data)
    grid = data.draw(st.lists(st.lists(cell_value, min_size=width,
                                       max_size=width),
                              min_size=height, max_size=height), label="grid")
    try:
        out, changes = tables.update(xml, t, grid, row0=r0, col0=c0)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    parse(out)
    outside_holds(xml, out, t)

    after = tables.read_all(out)
    was, now = before[t.index].rows, after[t.index].rows
    differ = {(i, j) for i, cells in enumerate(was)
              for j, old in enumerate(cells) if now[i][j] != old}
    assert {(ch.row, ch.col) for ch in changes} == differ
    assert all((was[ch.row][ch.col], now[ch.row][ch.col]) == (ch.old, ch.new)
               for ch in changes)
    assert all(other.rows == tb.rows for other, tb in zip(
        before[:t.index] + before[t.index + 1:],
        after[:t.index] + after[t.index + 1:], strict=True))

    again, report = tables.update(out, after[t.index], grid, row0=r0,
                                  col0=c0)
    assert report == [], f"the same data changed cells again: {report}"
    assert again == out


def _places(printed: str, mark: str | None) -> int:
    """Decimal places of the number `printed` leads with."""
    shown = re.match(r"[−\-]?[\d.,  ]*", printed)
    digits = shown.group(0).rstrip() if shown else ""
    sep = mark or ("." if "." in digits else None)
    return len(digits.rpartition(sep)[2]) if sep and sep in digits else 0


@SETTINGS
@given(xml=document_xml(), data=st.data())
def test_update_prints_the_number_it_was_given(xml, data):
    """To the places the cell prints, read back the way this package
    reads every cell (`parse_number`, the table's own decimal mark)."""
    before = tables.read_all(xml)
    t = data.draw(st.sampled_from(before), label="table")
    r = data.draw(st.integers(0, len(t.rows) - 1), label="row")
    c = data.draw(st.integers(0, len(t.rows[r]) - 1), label="col")
    value = data.draw(_NO_EXPONENT, label="value")
    try:
        out, _ = tables.update(xml, t, [[value]], row0=r, col0=c)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    mark = tables.decimal_mark(cell for row in t.rows for cell in row)
    # A bracketed cell, "(0.05)", keeps its bracket since 2026-12-20, and
    # `parse_number` reads a number only where the text STARTS with one.
    printed = tables.read_all(out)[t.index].rows[r][c].lstrip("([")
    read = tables.parse_number(printed, decimal=mark)
    half_unit = 0.5 * 10 ** -_places(printed, mark)
    assert read is not None, f"{value!r} printed as {printed!r}"
    assert abs(read - value) <= half_unit + 1e-9 * max(1.0, abs(value)), \
        f"{value!r} printed as {printed!r}, which reads as {read!r}"


# ------------------------------------------------------ the open defect ---


@pytest.mark.xfail(strict=True, reason="BACKLOG S2 2026-12-20: a number "
                   "written into a cell with no shape prints as 1e+06")
def test_update_into_a_blank_cell_writes_an_exponent_BACKLOG():
    """Hypothesis's shrunk counter-example, kept while the entry is open.
    Strict, so the fix turns this red: then delete it and widen
    `_NO_EXPONENT` to the full range."""
    xml = (f"<w:document {NS}><w:body><w:tbl><w:tblPr/><w:tblGrid>"
           '<w:gridCol w:w="1200"/></w:tblGrid><w:tr><w:tc><w:tcPr/><w:p/>'
           "</w:tc></w:tr></w:tbl><w:p/></w:body></w:document>")
    out, _ = tables.update(xml, tables.read_all(xml)[0], [[1_000_000]],
                           row0=0)
    assert tables.read_all(out)[0].rows[0][0] == "1000000"
