"""A caption's NUMBER is a label, and an appendix numbers its tables A1.

`_blocks` keyed every exhibit by ``int(m.group(1))``. A caption pattern
that captures the appendix letter — ``(A?\\d+)``, the only way to audit
"Table A1" — raised ``ValueError: invalid literal for int()`` out of
`audit` (LI7, 2026-12-13), and capturing the digits alone keyed "Table 1"
and "Table A1" both as 1, so the second silently replaced the first. The
house fit auditor could not run on any appendix table.
"""
from __future__ import annotations

import re

from lxml import etree

from docxkit import placement

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

#: LI7's G-X6 pattern, the one that crashed
LETTERED = re.compile(r"^\s*Table\s*(A?\d+)\s*:")
LETTERED_MENTION = re.compile(r"\bTable\s*(A?\d+)\b")


def P(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


def TBL(*rows: str) -> str:
    cells = "".join(
        f"<w:tr><w:tc><w:p><w:r><w:t>{r}</w:t></w:r></w:p></w:tc></w:tr>"
        for r in rows)
    return f"<w:tbl>{cells}</w:tbl>"


def parts(body: str) -> dict[str, bytes]:
    return {"word/document.xml":
            (f"<w:document {W}><w:body>{body}</w:body></w:document>"
             ).encode()}


def order(out: dict[str, bytes]) -> list[str]:
    body = etree.fromstring(out["word/document.xml"]).find(NS + "body")
    assert body is not None
    return [("tbl:" if el.tag == NS + "tbl" else "p:")
            + "".join(t.text or "" for t in el.iter(NS + "t"))[:24].strip()
            for el in body]


def test_a_LETTERED_caption_is_audited_rather_than_crashing():
    """The measured failure: the pattern LI7 needed raised ValueError
    before a single table was read."""
    report = placement.audit(
        parts(P("Table 1: Main") + TBL("a", "b")
              + P("Table A1: Appendix") + TBL("c", "d")),
        caption=LETTERED)

    assert report.tables == 2
    assert {f.number for f in report.findings} == {1, "A1"}


def test_table_1_and_table_A1_are_TWO_tables_and_each_is_judged():
    """Keyed by the digits, A1 overwrote 1 and the main table was never
    audited. Table 1 is styled here and A1 is not, so a collision in
    either direction changes what the report says."""
    styled, _ = placement.place(parts(P("See Table 1.")
                                      + P("Table 1: Main") + TBL("a", "b")),
                                caption=LETTERED, mention=LETTERED_MENTION)
    styled_body = styled["word/document.xml"].decode()
    head = styled_body.index("<w:body>") + len("<w:body>")
    tail = styled_body.index("</w:body>")
    doc = parts(styled_body[head:tail]
                + P("Table A1: Appendix") + TBL("c", "d"))

    report = placement.audit(doc, caption=LETTERED)

    assert report.tables == 2
    assert {f.number for f in report.findings} == {"A1"}, report.format()
    assert "table A1 (Table A1: Appendix)" in report.format()


def test_a_number_the_pattern_captures_as_DIGITS_is_still_an_int():
    """Every caller written before letters were possible indexes the
    report by int — `only=[2]`, `p.number == 2` — and a label that turned
    "2" into a string would select nothing for all of them."""
    report = placement.audit(parts(P("Table 2: Main") + TBL("a")),
                             caption=LETTERED)

    (number,) = {f.number for f in report.findings}
    assert number == 2 and isinstance(number, int)


def test_findings_run_in_NUMBER_order_with_the_lettered_ones_after():
    """Sorted, as before, by the number — 2 before 10, which a string
    sort gets wrong — and a mixed int/str key cannot be sorted at all
    without saying how; A2 before A10 for the same reason."""
    body = "".join(P(f"Table {n}: T{n}") + TBL("x")
                   for n in ("A10", "10", "A2", "2"))

    report = placement.audit(parts(body), caption=LETTERED)

    seen = list(dict.fromkeys(f.number for f in report.findings))
    assert seen == [2, 10, "A2", "A10"]


def test_place_moves_a_LETTERED_table_to_its_mention_and_only_selects_it():
    """`place` read its mentions with ``int(m.group(1)) == number``, so a
    lettered table could never find the sentence that introduces it.
    `only` takes the label as the caption gives it."""
    body = (P("Appendix Table A1 lists the codes.")
            + P("Divider.")
            + P("Table 1: Main") + TBL("a")
            + P("Table A1: Codes") + TBL("b"))

    out, report = placement.place(parts(body), caption=LETTERED,
                                  mention=LETTERED_MENTION, only=["A1"])

    assert [p.number for p in report.placements] == ["A1"]
    assert report.placements[0].moved
    assert order(out)[:3] == ["p:Appendix Table A1 lists", "p:Table A1: Codes",
                              "tbl:b"]
