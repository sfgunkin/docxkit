"""A batch that ADDS a footnote renumbers every note after it.

Aging_Well R155 (2026-12-14), backlog S4: the round added note 10 and
pushed the old 10-15 to 11-16. `revision build` said rejecting EMPTIED
note 10 — `moved_footnotes` took the new note for a moved one because
the baseline's id 10 had text, and `emptied_footnotes` set the rejected
view's id 10 against the baseline's id 10, a different note. Reject-all
gave every note back (`footnotes: True`) in the same round.

The fixture is the shape at its smallest: notes 1-3, a new note
inserted between 1 and 2, the ids renumbered.
"""
from __future__ import annotations

from conftest import NS, para, run, write

from docxkit import revision
from docxkit._tracked_gates import rejected_view
from docxkit.revision import emptied_footnotes, moved_footnotes

_STAMP = 'w:author="Revision" w:date="2026-12-14T00:00:00Z"'


def _sp(word: str) -> str:
    """A word with the space before it, kept."""
    return run(" " + word, preserve=True)


def _ref(nid: int) -> str:
    return (f'<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
            f'<w:footnoteReference w:id="{nid}"/></w:r>')


def _ins(inner: str, rid: int) -> str:
    return f'<w:ins w:id="{rid}" {_STAMP}>{inner}</w:ins>'


def _del_ref(nid: int, rid: int) -> str:
    return (f'<w:del w:id="{rid}" {_STAMP}><w:r><w:rPr><w:rStyle '
            f'w:val="FootnoteReference"/></w:rPr>'
            f'<w:footnoteReference w:id="{nid}"/></w:r></w:del>')


def _parts(body: str, *notes: str) -> dict[str, bytes]:
    defs = "".join(f'<w:footnote w:id="{i}">{p}</w:footnote>'
                   for i, p in enumerate(notes, start=1))
    return {
        "[Content_Types].xml": b"<Types/>",
        "word/document.xml": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f"<w:document {NS}><w:body>{body}</w:body></w:document>"
        ).encode(),
        "word/footnotes.xml": (
            f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f"<w:footnotes {NS}>{defs}</w:footnotes>").encode(),
    }


def _baseline() -> dict[str, bytes]:
    return _parts(
        para(run("Alpha"), _ref(1), _sp("bravo"), _ref(2),
             _sp("charlie"), _ref(3)),
        para(run("Alpha note.")), para(run("Bravo note.")),
        para(run("Charlie note.")))


def _added_between_1_and_2() -> dict[str, bytes]:
    """Compare's output: the new reference and the whole new note
    inserted, at id 2; the old 2 and 3 renumbered 3 and 4."""
    return _parts(
        _renumbered_body(),
        para(run("Alpha note.")), para(_ins(run("Delta note."), 81)),
        para(run("Bravo note.")), para(run("Charlie note.")))


def _renumbered_body() -> str:
    return para(run("Alpha"), _ref(1), _ins(_sp("delta") + _ref(2), 80),
                _sp("bravo"), _ref(3), _sp("charlie"), _ref(4))


def test_a_note_the_batch_ADDED_is_not_a_moved_one():
    """Its only reference is inside an insertion: rejecting takes the
    reference and the note together. Under the old id test the
    baseline's note 2 had text, so the new note 2 was the shape."""
    assert moved_footnotes(_added_between_1_and_2(), _baseline()) == []


def test_rejecting_a_renumbering_batch_empties_NOTHING():
    """Paired by reference order, the rejected view's notes 1, 3, 4 are
    the baseline's 1, 2, 3, word for word; id 2 has no reference left."""
    rejected = rejected_view(_added_between_1_and_2())

    assert emptied_footnotes(rejected, _baseline(), [2]) == []


def test_a_renumbered_note_is_judged_against_ITS_OWN_baseline_words():
    """The rejected view's note 3 is the baseline's note 2. By id it is
    set against "Charlie note." and reported; by reference order it is
    "Bravo note." and back. And emptying it IS still reported."""
    rejected = rejected_view(_added_between_1_and_2())
    assert emptied_footnotes(rejected, _baseline(), [3]) == []

    emptied = rejected_view(_parts(
        _renumbered_body(),
        para(run("Alpha note.")), para(_ins(run("Delta note."), 81)),
        para(_ins(run("Bravo note."), 82)), para(run("Charlie note."))))
    assert emptied_footnotes(emptied, _baseline(), [3]) == [3]


def test_a_REALLY_moved_reference_is_still_named_and_still_emptied():
    """The case the warning exists for (Parental Style 2026-08-10): the
    reference deleted where it stood and inserted where it went, the
    note's body one insertion. Its old reference stands outside any
    insertion, so it is no added note, and rejecting brings back a
    reference to an empty note."""
    moved = _parts(
        para(run("Alpha"), _ref(1), _sp("bravo"), _del_ref(2, 83),
             _sp("charlie"), _ins(_ref(2), 84), _ref(3)),
        para(run("Alpha note.")), para(_ins(run("Bravo note."), 85)),
        para(run("Charlie note.")))

    assert moved_footnotes(moved, _baseline()) == [2]
    assert emptied_footnotes(rejected_view(moved), _baseline(), [2]) == [2]


def test_validate_says_what_its_own_reject_layer_says(tmp_path):
    """Both lines of the R155 report, from one batch: the footnotes
    layer passes, and nothing is named as moved or emptied beside it.

    The paragraph added to the body is untracked ON PURPOSE: gate 5 has
    to be red for a DIFFERENT reason, or the footnote lines are never
    reached."""
    batch = _added_between_1_and_2()
    batch["word/document.xml"] = batch["word/document.xml"].replace(
        b"</w:body>", para(run("untracked")).encode() + b"</w:body>")
    report = revision.validate(
        write(tmp_path / "batch.docx", batch),
        write(tmp_path / "prev.docx", _baseline()), use_word=False)

    assert report.reject_matches_baseline is False, "gate 5 must be red"
    assert report.reject_detail["footnotes"] is True, report.reject_detail
    assert report.moved_footnotes == []
    assert report.emptied_footnotes == []
