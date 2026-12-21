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
from conftest import PAST_THE_INT_CACHE, make_parts, para, run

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


def _sections(*lives: str) -> dict[str, bytes]:
    """One section per entry: all but the last close in a paragraph's
    properties, the last is the body's own."""
    *inner, last = lives
    return make_parts("".join(para(f"<w:pPr>{_sect(s)}</w:pPr>")
                              for s in inner)
                      + para(run("Text.")) + _sect(last))


def test_each_changed_section_is_named_by_ITS_number_and_every_change():
    """Five sections; the second turned landscape, the third gained a
    first page and the fourth lost one. Each line names its own section
    — the second AND the third, because `at + 1` is also `at << 1` at
    the second and `at | 1` at the third — and every property that
    moved: one both sides state (the width), one only the view states
    (the orientation), one only the base states (the fourth's switch)."""
    base = _sections(PG + MAR, PG + MAR, PG + MAR, PG + MAR + TITLE,
                     PG + MAR)
    view = _sections(PG + MAR, LANDSCAPE + MAR, PG + MAR + TITLE, PG + MAR,
                     PG + MAR)

    assert section_changes(base, view) == [
        "section properties: section 2 of 5: pgSz h 16838 -> 11906, "
        "pgSz orient (none) -> landscape, pgSz w 11906 -> 16838",
        "section properties: section 3 of 5: titlePg (none) -> on",
        "section properties: section 4 of 5: titlePg on -> (none)"]


def test_a_section_MORE_or_FEWER_is_left_to_the_counts_either_way():
    """Compared by position, so a view that does not line up is not
    compared at all — whichever side is the longer."""
    three = _sections(PG + MAR, LANDSCAPE + MAR, PG + MAR)
    five = _sections(PG + MAR, PG + MAR, PG + MAR, PG + MAR, PG + MAR + TITLE)

    assert section_changes(three, five) == []
    assert section_changes(five, three) == []


def test_two_documents_of_the_SAME_many_sections_are_compared():
    """Past the small-int cache two equal counts are two objects: the
    same number of sections must still read as the same number."""
    many = PAST_THE_INT_CACHE
    base = _sections(*[PG + MAR] * many)
    view = _sections(*[PG + MAR] * (many - 1), PG + MAR + TITLE)

    assert section_changes(base, view) == [
        f"section properties: section {many} of {many}: "
        "titlePg (none) -> on"]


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


def _sectioned(*sections: str) -> dict[str, bytes]:
    """One section per argument — its page properties — each closing a
    paragraph of its own but the last, which is the body's."""
    *inner, last = sections
    body = "".join(
        f"<w:p><w:pPr><w:sectPr>{props}</w:sectPr></w:pPr>"
        f"{run(f'Part {k} of the paper.')}</w:p>"
        for k, props in enumerate(inner, 1))
    return make_parts(body + para(run("The appendix.")) + _sect(last))


def _layers(a: dict[str, bytes], b: dict[str, bytes]):
    from docxkit.compare import compare_docs, load_parts

    return compare_docs(load_parts(a), load_parts(b))


def test_compare_says_WHICH_sections_turned_of_how_many():
    """Five sections, the second and the fourth turned landscape. The
    entry's `at` is what sends a reader to the page, and a one-section
    document cannot tell a section number from a constant: every
    arithmetic slip that maps 0 to 1 passes there. The second and the
    fourth are positions 1 and 3, where adding one differs from setting
    a bit (`1 | 1` is 1) and from flipping it (`3 ^ 1` is 2)."""
    upright = [PG + MAR] * 5
    turned = [PG + MAR, LANDSCAPE + MAR, PG + MAR, LANDSCAPE + MAR,
              PG + MAR]

    said = _layers(_sectioned(*upright), _sectioned(*turned))["sections"]

    assert [(s["at"], s["of"]) for s in said] == [(2, 5), (4, 5)]
    assert all(s["to"] == ["pgSz h 11906", "pgSz orient landscape",
                           "pgSz w 16838"] for s in said)


def test_a_document_of_sections_PAST_THE_INT_CACHE_still_reports_one():
    """One section break per chapter page of a long report, and the
    third section loses its different first page. Both positional layers
    first ask whether the two sides have the same NUMBER of sections,
    and past the int cache two equal counts are two objects: asked with
    `is`, every such pair of documents reads as "a section gained or
    lost" and both layers go quiet about a change they are there for."""
    from conftest import PAST_THE_INT_CACHE as n

    def footers(parts: dict[str, bytes]) -> dict[str, bytes]:
        parts["word/_rels/document.xml.rels"] = (
            b'<Relationships><Relationship Id="rId4" Target="footer1.xml"/>'
            b'<Relationship Id="rId5" Target="footer2.xml"/></Relationships>')
        parts["word/footer1.xml"] = (
            f"<w:ftr>{para(run('Working paper'))}</w:ftr>".encode())
        parts["word/footer2.xml"] = (
            f"<w:ftr>{para(run('Not for citation'))}</w:ftr>".encode())
        return parts

    refs = ('<w:footerReference w:type="default" r:id="rId4"/>'
            '<w:footerReference w:type="first" r:id="rId5"/>')
    a = footers(_sectioned(*[refs + PG + MAR + TITLE] * n))
    b = footers(_sectioned(*[refs + PG + MAR + (TITLE if k != 2 else "")
                             for k in range(n)]))

    report = _layers(a, b)

    assert [(s["at"], s["of"], s["from"], s["to"])
            for s in report["sections"]] == [(3, n, ["titlePg on"], [])]
    assert [(f["kind"], f["at"]) for f in report["furniture"]] == [
        ("footer", ["3 first"])]


@pytest.mark.parametrize(("before", "after"), [(5, 3), (3, 5)])
def test_a_section_GAINED_or_LOST_silences_the_positional_layers(
        before, after):
    """SECTIONS and FURNITURE pair sections by position, so with a
    section break added or removed neither says anything — every section
    after the break would be compared with its neighbour — and STRUCTURE
    reports the break. Both ways round: five sections against three
    must be as quiet as three against five, and must not stop the
    comparison on the two sections that have no partner."""
    def doc(n: int) -> dict[str, bytes]:
        return _sectioned(*[LANDSCAPE + MAR if k % 2 else PG + MAR + TITLE
                            for k in range(n)])

    report = _layers(doc(before), doc(after))

    assert report["sections"] == []
    assert report["furniture"] == []
