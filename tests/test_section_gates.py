"""A section's page geometry and "different first page", through the
redline views and the gates.

AFI r14 (2026-12-13), backlog S1: a round split a landscape last section,
and the new last section was built without ``w:titlePg``. Compare's redline
kept the original's flag in the live properties and recorded old ones
without it. Measured through Word on four variants (flag in the live
properties only, in the snapshot only, in both, in neither): Word does not
track the flag — wherever it appears, the section has a different first
page as opened, after Accept All and after Reject All. The XML reject put
the snapshot back and DROPPED it, disagreeing with Word; and no gate
compared section properties at all.
"""
from __future__ import annotations

import pytest
from conftest import make_parts, para, run

from docxkit._tracked_gates import (
    reject_causes,
    reject_structure,
    section_changes,
    title_page_cause,
)
from docxkit.hygiene import section_properties
from docxkit.revisions import FINAL, ORIGINAL, _simulate

PG = '<w:pgSz w:w="11906" w:h="16838"/>'
LANDSCAPE = '<w:pgSz w:w="16838" w:h="11906" w:orient="landscape"/>'
MAR = ('<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440" '
       'w:header="708" w:footer="708" w:gutter="0"/>')
TITLE = "<w:titlePg/>"


def _sect(live: str, old: str | None = None) -> str:
    change = ("" if old is None else
              f'<w:sectPrChange w:id="7" w:author="a" '
              f'w:date="2026-12-13T00:00:00Z"><w:sectPr>{old}</w:sectPr>'
              f"</w:sectPrChange>")
    return (f'<w:sectPr><w:footerReference w:type="default"/>'
            f"{live}{change}</w:sectPr>")


def _doc(sect: str) -> dict[str, bytes]:
    return make_parts(para(run("Text.")) + sect)


def _title_in(xml: str) -> bool:
    return section_properties(_doc_from(xml))[-1].get("titlePg") == "on"


def _doc_from(document: str) -> dict[str, bytes]:
    return {"word/document.xml": document.encode("utf-8")}


@pytest.mark.parametrize(("live", "old", "expect"), [
    (PG + MAR + TITLE, PG + MAR, True),        # live only — AFI r14
    (PG + MAR, PG + MAR + TITLE, True),        # snapshot only
    (PG + MAR + TITLE, PG + MAR + TITLE, True),
    (PG + MAR, PG + MAR, False),
], ids=["live-only", "snapshot-only", "both", "neither"])
def test_both_XML_views_read_the_first_page_switch_as_WORD_does(
        live, old, expect):
    xml = _doc(_sect(live, old))["word/document.xml"].decode("utf-8")

    accepted, rejected = _simulate(xml, FINAL), _simulate(xml, ORIGINAL)

    assert _title_in(accepted) is expect
    assert _title_in(rejected) is expect
    assert "sectPrChange" not in accepted + rejected


def test_the_restored_flag_sits_in_its_SCHEMA_slot():
    """`w:titlePg` comes before `w:docGrid`; one appended at the end of
    the section is out of order."""
    grid = '<w:docGrid w:linePitch="360"/>'
    xml = _doc(_sect(PG + MAR + TITLE + grid, PG + MAR + grid)
               )["word/document.xml"].decode("utf-8")

    rejected = _simulate(xml, ORIGINAL)

    assert rejected.index("<w:titlePg") < rejected.index("<w:docGrid")
    assert rejected.count("<w:titlePg") == 1


def test_a_snapshot_with_the_flag_OFF_is_not_on():
    xml = _doc(_sect(PG + MAR, PG + MAR + '<w:titlePg w:val="0"/>')
               )["word/document.xml"].decode("utf-8")

    assert not _title_in(_simulate(xml, ORIGINAL))
    assert not _title_in(_simulate(xml, FINAL))


def test_section_properties_reads_geometry_attribute_by_attribute():
    parts = make_parts(para(run("A."))
                       + para(f"<w:pPr>{_sect(PG + MAR)}</w:pPr>")
                       + para(run("B.")) + _sect(LANDSCAPE + MAR + TITLE))

    first, last = section_properties(parts)

    assert first["pgSz w"] == "11906" and "pgSz orient" not in first
    assert "titlePg" not in first
    assert last["pgSz orient"] == "landscape" and last["titlePg"] == "on"
    assert last["pgMar left"] == "1440"
    assert not any(k.startswith("footerReference") for k in last)


def test_section_changes_names_the_section_and_the_switch():
    base = _doc(_sect(PG + MAR + TITLE))
    view = _doc(_sect(LANDSCAPE + MAR))

    (said,) = section_changes(base, view)

    assert said.startswith("section properties: section 1 of 1: ")
    assert "pgSz orient (none) -> landscape" in said
    assert "titlePg on -> (none)" in said
    assert section_changes(base, base) == []
    two = make_parts(para(f"<w:pPr>{_sect(PG)}</w:pPr>") + _sect(PG))
    assert section_changes(base, two) == []      # the counts say that


def test_the_reject_judge_refuses_and_NAMES_the_titlePg_workaround():
    """The AFI r14 shape: the original has the flag, the revision drops
    it, and Compare records the drop. With the flag read as Word reads
    it, the reject keeps it (right) and the ACCEPT keeps it too (wrong):
    the accept side of `tracked.build` compares the clean copy."""
    original = _doc(_sect(PG + MAR + TITLE))
    revised = _doc(_sect(PG + MAR))
    redline = _doc(_sect(PG + MAR, PG + MAR + TITLE))
    xml = redline["word/document.xml"].decode("utf-8")
    accepted = {**redline,
                "word/document.xml": _simulate(xml, FINAL).encode("utf-8")}
    rejected = {**redline,
                "word/document.xml": _simulate(xml, ORIGINAL).encode("utf-8")}

    assert section_changes(original, rejected) == []
    said = section_changes(revised, accepted)
    assert said == ["section properties: section 1 of 1: "
                    "titlePg (none) -> on"]
    cause = title_page_cause([f"accepted: {s}" for s in said])
    assert "Word does not track" in cause and "FOOTER" in cause


def test_a_geometry_change_the_reject_keeps_is_refused_without_the_cause():
    base = _doc(_sect(PG + MAR))
    rejected = _doc(_sect(LANDSCAPE + MAR))

    structure = reject_structure(base, rejected, base)

    assert any("section properties:" in s for s in structure)
    assert title_page_cause(structure) == ""
    assert not any("titlePg" in c for c in reject_causes(
        structure, rejected, rejected, base, base))


def test_compare_GATES_a_section_turned_landscape(tmp_path):
    """`--expect-clean` had no layer to fail on: FURNITURE reports and
    does not gate, and the first-page switch was all it saw."""
    import contextlib
    import io

    from conftest import write

    from docxkit.compare import compare, render

    a = write(tmp_path / "a.docx", _doc(_sect(PG + MAR + TITLE)))
    b = write(tmp_path / "b.docx", _doc(_sect(LANDSCAPE + MAR)))

    report = compare(a, b)
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = render(report, expect_clean=True)

    assert report["sections"] == [{
        "at": 1, "of": 1,
        "from": ["pgSz h 16838", "pgSz w 11906", "titlePg on"],
        "to": ["pgSz h 11906", "pgSz orient landscape", "pgSz w 16838"]}]
    assert code == 1 and "section 1 of 1" in out.getvalue()
    assert compare(a, a)["sections"] == []


def test_a_value_WORD_assumes_anyway_reads_the_same_as_NOT_STATED():
    """Word writes `orient="portrait"`, `gutter="0"`, a 720 column space
    and the rest out on one save and leaves them off on the next. A
    section that states every one of them prints exactly as the section
    that states none, so the two read the same, and what is left is what
    the section really says about its page."""
    margins = 'w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"'
    silent = f'<w:pgSz w:w="11906" w:h="16838"/><w:pgMar {margins}/>'
    stated = ('<w:type w:val="nextPage"/>'
              '<w:pgSz w:w="11906" w:h="16838" w:orient="portrait"/>'
              f'<w:pgMar {margins} w:header="720" w:footer="720" '
              'w:gutter="0"/><w:pgNumType w:fmt="decimal"/>'
              '<w:cols w:num="1" w:space="720"/><w:vAlign w:val="top"/>')

    assert section_properties(_doc(_sect(stated))) == [{
        "pgSz w": "11906", "pgSz h": "16838", "pgMar top": "1440",
        "pgMar right": "1440", "pgMar bottom": "1440",
        "pgMar left": "1440"}]
    assert section_properties(_doc(_sect(stated))) == section_properties(
        _doc(_sect(silent)))
