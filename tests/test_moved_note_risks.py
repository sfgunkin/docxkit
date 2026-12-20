"""A footnote that MOVED with its sentence, said wherever Compare runs.

LI7 SIR-3 (2026-12-13), backlog S4: with moves on, a moved paragraph's
footnote came back from Compare as two notes, the moved-from copy all
deletion and the moved-to copy all insertion. Word's Reject All read the
note from the moved-to copy and it came back EMPTY. Built with moves off,
both round trips passed. `revision build` said "Accepting is right", and
`compare_collateral`, the check a script outside the protocol calls, said
nothing.
"""
from __future__ import annotations

from conftest import NS

from docxkit.tracked import compare_collateral, moved_note_risks

_STAMP = 'w:author="Revision" w:date="2026-12-14T00:00:00Z"'


def _ref(nid: int) -> str:
    return f'<w:r><w:footnoteReference w:id="{nid}"/></w:r>'


def _wrap(tag: str, inner: str, rid: int) -> str:
    return f'<w:{tag} w:id="{rid}" {_STAMP}>{inner}</w:{tag}>'


def _deleted(text: str) -> str:
    return f"<w:r><w:delText>{text}</w:delText></w:r>"


def _shown(text: str) -> str:
    return f"<w:r><w:t>{text}</w:t></w:r>"


def _link(anchor: str, label: str) -> str:
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l '
            f'"{anchor}" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f"{_shown(label)}"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _parts(body: str, notes: dict[int, str]) -> dict[str, bytes]:
    defs = "".join(f'<w:footnote w:id="{i}"><w:p>{x}</w:p></w:footnote>'
                   for i, x in notes.items())
    return {
        "word/document.xml": (f"<w:document {NS}><w:body>{body}"
                              f"</w:body></w:document>").encode(),
        "word/footnotes.xml": (f"<w:footnotes {NS}>{defs}"
                               f"</w:footnotes>").encode(),
    }


def _moved(note_to: str) -> dict[str, bytes]:
    """Note 3's sentence moved: its reference in the moved-from copy
    points at the deleted note 3, the moved-to copy's at the inserted
    note 5. Note 4 stays where it was."""
    body = ("<w:p>" + _shown("Opening") + _ref(4) + "</w:p>"
            + "<w:p>" + _wrap("moveFrom", _deleted("Sixty") + _ref(3), 70)
            + "</w:p>"
            + "<w:p>" + _wrap("moveTo", _shown("Sixty") + _ref(5), 71)
            + "</w:p>")
    return _parts(body, {
        3: _wrap("del", _deleted("Data from the UN (2022)."), 72),
        4: _shown("A note that stays."),
        5: _wrap("ins", note_to, 73),
    })


def test_a_note_that_moved_with_its_sentence_is_named_with_MOVES_OFF():
    (risk,) = moved_note_risks(_moved(_shown("Data from the UN (2022).")))

    assert risk.startswith("note at risk: footnote 5 ")
    assert "EMPTY" in risk and "--no-moves" in risk
    assert "moves=False" in risk


def test_a_moved_note_rewritten_as_all_DELETION_is_named_too():
    """Offshore (2021), footnote 6: the moved-to copy's words all
    deleted, an inserted paragraph mark beside them. Word's Reject All
    emptied it all the same."""
    gone = (_wrap("del", _deleted("Data from the UN (2022)."), 76)
            + '<w:r><w:rPr><w:ins w:id="77" ' + _STAMP + "/></w:rPr></w:r>")

    (risk,) = moved_note_risks(_moved(gone))

    assert risk.startswith("note at risk: footnote 5 ")


def test_every_Compare_path_hears_it_through_compare_collateral():
    redline = _moved(_shown("Data from the UN (2022)."))
    revised = {"word/document.xml": redline["word/document.xml"]}

    risks = moved_note_risks(redline)
    assert risks
    assert compare_collateral(revised, redline) == risks


def test_a_link_RETARGETED_under_the_same_words_in_the_moved_note():
    """Compare flattened the old link and the new one into the moved
    note's insertion: one label, two anchors, printed twice."""
    flattened = (_shown("Data from ") + _link("UN2022", "UN 2024")
                 + _link("UN2024", "UN 2024") + _shown("."))

    risks = moved_note_risks(_moved(flattened))

    assert len(risks) == 2, risks
    assert "'UN 2024' to UN2022 and UN2024" in risks[1]


def test_a_note_whose_sentence_did_NOT_move_is_not_at_risk():
    """The same all-inserted note, its reference an ordinary insertion,
    and a moved paragraph holding no reference at all."""
    body = ("<w:p>" + _wrap("ins", _shown("New") + _ref(5), 71) + "</w:p>"
            + "<w:p>" + _wrap("moveTo", _shown("Moved, no note"), 74)
            + "</w:p>")
    added = _parts(body, {5: _wrap("ins", _shown("A new note."), 73)})

    assert moved_note_risks(added) == []


def test_a_moved_note_that_KEPT_words_outside_the_insertion_is_not_this():
    """Not all insertion: Compare matched part of it, and the reject
    keeps those words."""
    kept = _shown("Data from ") + _wrap("ins", _shown("the UN."), 75)
    body = ("<w:p>" + _wrap("moveTo", _shown("Sixty") + _ref(5), 71)
            + "</w:p>")

    assert moved_note_risks(_parts(body, {5: kept})) == []


def test_a_NEW_note_beside_the_moved_one_is_not_at_risk():
    """All insertion too, and nothing moved it: note 7's reference is an
    ordinary insertion, so a reject removes the reference and the note
    together. Only the note that travelled inside the move is named."""
    redline = _moved(_shown("Data from the UN (2022)."))
    body = redline["word/document.xml"].decode().replace(
        "</w:body>", "<w:p>" + _wrap("ins", _shown("Added") + _ref(7), 78)
        + "</w:p></w:body>")
    notes = redline["word/footnotes.xml"].decode().replace(
        "</w:footnotes>", '<w:footnote w:id="7"><w:p>'
        + _wrap("ins", _shown("A new note."), 79)
        + "</w:p></w:footnote></w:footnotes>")

    (risk,) = moved_note_risks({"word/document.xml": body.encode(),
                                "word/footnotes.xml": notes.encode()})

    assert risk.startswith("note at risk: footnote 5 ")


def test_only_a_label_with_SEVERAL_targets_is_a_retarget():
    """Three links under one label to three anchors, and one link whose
    label has the one target it always had. The first is the flattened
    retarget, every anchor named; the second is an ordinary link and
    says nothing."""
    flattened = (_shown("Data from ") + _link("UN2019", "UN 2024")
                 + _link("UN2024", "UN 2024") + _link("UN2022", "UN 2024")
                 + _shown(" and ") + _link("WB2023", "World Bank 2023")
                 + _shown("."))

    moved, retarget = moved_note_risks(_moved(flattened))

    assert moved.startswith("note at risk: footnote 5 moved ")
    assert retarget.startswith("note at risk: footnote 5 links 'UN 2024' "
                               "to UN2019 and UN2022 and UN2024 — ")
