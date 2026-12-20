"""Footnote ids, back into reference order.

A footnote's DISPLAYED number comes from where its reference sits, so
Word does not care what the `w:id` is and no gate here did either:
restore a note the author deleted and it takes the next FREE id while
its reference sits fifteenth, and the paper still reads correctly.

What cares is anything that ADDRESSES a note by id. LI7's acceptance
suite does, re-keyed to baseline numbering, so an id out of reference
order silently shifted what it read and two criteria began failing on
footnotes nobody had touched (2026-08-15). The content was never wrong;
the index into it was.
"""
from __future__ import annotations

import re

import pytest
from conftest import document, note, notes, para, run

from docxkit import renumber
from docxkit.errors import AnchorError


def _ref(nid: int) -> str:
    return ('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
            f'<w:footnoteReference w:id="{nid}"/></w:r>')


def _parts(order: list[int], stored: list[int] | None = None,
           *, reserved: bool = True) -> dict[str, bytes]:
    """A document whose references appear in `order`."""
    body = "".join(para(run(f"sentence {i}"), _ref(nid))
                   for i, nid in enumerate(order, 1))
    items = [note(f"note text {nid}", nid=nid)
             for nid in (stored if stored is not None else sorted(order))]
    if reserved:
        items = [note("separator", nid=0), note("continuation", nid=-1),
                 *items]
    return {"word/document.xml": document(body).encode("utf-8"),
            "word/footnotes.xml": notes("footnotes", *items).encode("utf-8")}


def test_the_audit_names_the_disagreement():
    """The check that would have caught it, and cheap enough for a gate
    ladder."""
    found = renumber.footnote_audit(_parts([1, 2, 19, 3]))
    assert found and "do not follow reference order" in found[0]
    assert "19" in found[0]


def test_a_document_whose_ids_already_follow_order_is_silent():
    assert renumber.footnote_audit(_parts([1, 2, 3, 4])) == []
    assert renumber.footnotes(_parts([1, 2, 3, 4])) == {}


def test_ids_are_renumbered_into_reference_order():
    """The LI7 shape: a restored note took the next FREE id, 19, while
    its reference sits third of four."""
    parts = _parts([1, 2, 19, 3])

    moved = renumber.footnotes(parts)

    assert moved == {19: 3, 3: 4}
    referenced, stored = renumber.footnote_order(parts)
    assert referenced == [1, 2, 3, 4]
    assert stored == referenced, "the notes part still stores them shuffled"
    assert renumber.footnote_audit(parts) == []


def test_the_remap_goes_through_a_PLACEHOLDER():
    """A direct substitution collides — 19 -> 15 while 15 -> 16 shares
    the same id space — and the second pass rewrites what the first had
    already moved."""
    parts = _parts([1, 2, 3, 4, 19, 5])
    renumber.footnotes(parts)

    referenced, stored = renumber.footnote_order(parts)
    assert referenced == [1, 2, 3, 4, 5, 6]
    assert stored == referenced
    body = parts["word/document.xml"].decode("utf-8")
    assert "@" not in body, "a placeholder survived into the document"


def test_the_note_TEXT_follows_its_id():
    """The whole point: what the id addresses must not change."""
    parts = _parts([1, 19, 2])
    renumber.footnotes(parts)

    xml = parts["word/footnotes.xml"].decode("utf-8")
    from docxkit.footnotes import find_all
    by_id = {f.id: f.text for f in find_all(xml)}
    assert by_id["2"] == "note text 19", "id 2 now addresses another note"
    assert by_id["3"] == "note text 2"


def test_words_own_separator_notes_are_left_alone():
    parts = _parts([1, 19, 2])
    renumber.footnotes(parts)

    xml = parts["word/footnotes.xml"].decode("utf-8")
    assert 'w:id="0"' in xml and 'w:id="-1"' in xml
    assert xml.index('w:id="0"') < xml.index('w:id="1"'), \
        "the reserved notes must stay at the head of the part"


def test_a_reference_with_no_note_is_REFUSED():
    """Renumbering would point it somewhere else again, which is worse
    than leaving it dangling where an audit can see it."""
    parts = _parts([1, 2, 7], stored=[1, 2])
    with pytest.raises(AnchorError, match=r"which no note defines"):
        renumber.footnotes(parts)


def test_a_note_nothing_references_is_reported_not_renumbered():
    found = renumber.footnote_audit(_parts([1, 2], stored=[1, 2, 9]))
    assert any("note 9 has no reference" in f for f in found)


def test_a_document_with_no_footnotes_at_all():
    parts = {"word/document.xml": document(para(run("body"))).encode("utf-8")}
    assert renumber.footnote_audit(parts) == []
    assert renumber.footnotes(parts) == {}


# ---------------------- what the first mutation run left here (2026-08-17)

def test_an_UNREFERENCED_note_makes_the_whole_renumber_REFUSE():
    """Refusing is right, and the message has to say WHY.

    A note nobody references is only untidy — `footnote_audit` reports
    it and carries on. But `footnotes()` renumbers the referenced notes
    to 1..n, and a spare note may already hold an id that pass wants;
    two notes on one id is worse than a refusal.

    It used to fail the generic settle check with "renumbering did not
    settle", which reads as a fault in the tool and never mentions the
    note. Now it names the spare ones and says what to do about them.
    The refusal itself is unchanged, which is what this test holds: a
    fix to the wording must not become a change to the answer.
    """
    parts = _parts([2, 1], stored=[1, 2, 9])

    with pytest.raises(AnchorError, match=r"note\(s\) \[9\] have no "
                       r"reference") as excinfo:
        renumber.footnotes(parts)

    assert "footnote_audit" in str(excinfo.value), str(excinfo.value)

    assert any("note 9 has no reference" in f
               for f in renumber.footnote_audit(parts)), \
        "the audit is where this is explained, and it says it plainly"


def test_notes_STORED_out_of_order_come_back_in_id_order():
    """The note elements are re-sorted by id after the remap, so the
    file reads the way it renders. Sorting by anything else — the whole
    element, its text — puts the notes in an order Word does not use and
    nothing else in the document agrees with.
    """
    parts = _parts([3, 1, 2], stored=[3, 1, 2])

    renumber.footnotes(parts)

    ids = re.findall(r'<w:footnote\b[^>]*?w:id="(-?\d+)"',
                     parts["word/footnotes.xml"].decode("utf-8"))
    real = [int(i) for i in ids if int(i) > 0]
    assert real == sorted(real), ids
    assert real == [1, 2, 3], ids


def test_an_EMPTY_note_is_an_element_of_its_own_and_moves_whole():
    """`<w:footnote w:id="1"/>` has no body and no close tag. Read as an
    open tag it ran on to note 2's close, so the part stored ONE note:
    the audit reported the body's reference to note 2 as pointing at
    nothing, and the renumbering refused a document it can reorder.
    The empty element is kept, whole, under its new id."""
    parts = _parts([2, 1])
    stored = parts["word/footnotes.xml"].decode("utf-8")
    parts["word/footnotes.xml"] = stored.replace(
        note("note text 1", nid=1), '<w:footnote w:id="1"/>').encode("utf-8")

    assert renumber.footnote_order(parts) == ([2, 1], [1, 2])
    (finding,) = renumber.footnote_audit(parts)
    assert "do not follow reference order" in finding

    assert renumber.footnotes(parts) == {2: 1, 1: 2}

    xml = parts["word/footnotes.xml"].decode("utf-8")
    assert renumber.footnote_order(parts) == ([1, 2], [1, 2])
    assert xml.count('<w:footnote w:id="2"/>') == 1
    assert xml.index("note text 2") < xml.index('<w:footnote w:id="2"/>')


def _with_notice(order: list[int]) -> dict[str, bytes]:
    """Word's three separator notes as ACC1.docx stores them: the
    continuationNotice takes id 1, so real notes start at 2."""
    body = "".join(para(run(f"sentence {i}"), _ref(nid))
                   for i, nid in enumerate(order, 1))
    seps = ('<w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote>'
            '<w:footnote w:type="continuationSeparator" w:id="0">'
            "<w:p/></w:footnote>"
            '<w:footnote w:type="continuationNotice" w:id="1">'
            "<w:p/></w:footnote>")
    items = seps + "".join(note(f"note text {nid}", nid=nid)
                           for nid in sorted(order))
    return {"word/document.xml": document(body).encode("utf-8"),
            "word/footnotes.xml": notes("footnotes", items).encode("utf-8")}


def test_a_CONTINUATION_NOTICE_at_id_1_is_a_separator_not_a_note():
    """3 of 12 corpus manuscripts: renumbering started real notes at 1,
    onto the notice's id, and refused with "did not settle — notes
    [1, 1, 2, ...]"; the audit called the notice "note 1 has no
    reference". `footnotes._reserved` knew the type; this module did not."""
    tidy = _with_notice([2, 3, 4, 5])
    assert renumber.footnote_audit(tidy) == []
    assert renumber.footnotes(tidy) == {}

    parts = _with_notice([2, 3, 7, 4, 5])
    moved = renumber.footnotes(parts)

    assert moved == {7: 4, 4: 5, 5: 6}
    assert renumber.footnote_order(parts) == ([2, 3, 4, 5, 6],
                                              [2, 3, 4, 5, 6])
    xml = parts["word/footnotes.xml"].decode("utf-8")
    assert xml.count('w:type="continuationNotice" w:id="1"') == 1


# ----------------- a refusal leaves the package alone (review, 2026-12-20)

def test_a_spare_note_whose_id_the_pass_WANTS_is_named_and_nothing_moves():
    """The collision hid the spare note from its own check.

    References 3, 1 over notes 1, 2, 3: the pass sends 1 to 2, which the
    unreferenced note 2 already holds. Read AFTER the rewrite, the ids
    were 1, 2, 2 and their set held nothing the references lacked, so
    the refusal fell through to "did not settle" — and `parts` kept the
    two notes on one id that the refusal exists to prevent.
    """
    parts = _parts([3, 1], stored=[1, 2, 3])
    before = dict(parts)

    with pytest.raises(AnchorError, match=r"note\(s\) \[2\] have no "
                       r"reference"):
        renumber.footnotes(parts)

    assert parts == before


def test_the_spare_refusal_is_made_BEFORE_the_parts_are_rewritten():
    parts = _parts([2, 1], stored=[1, 2, 9])
    before = dict(parts)

    with pytest.raises(AnchorError, match="have no reference"):
        renumber.footnotes(parts)

    assert parts == before


def test_a_note_referenced_TWICE_is_refused_by_name_and_nothing_moves():
    """Both ends of a tracked move keep the reference. Counted twice the
    note took two places in the order: ids 1, 3, 4 with a gap, "did not
    settle", and the half-renumbered package left in `parts`."""
    parts = _parts([1, 3, 3, 2], stored=[1, 2, 3])
    before = dict(parts)

    with pytest.raises(AnchorError, match=r"note\(s\) \[3\] are referenced "
                       r"more than once"):
        renumber.footnotes(parts)

    assert parts == before
