"""Restamping who a document credits with its changes.

A deliverable goes out under one name. A pipeline writes several — the
DSI revision folder carried six ("Claude (эмпирика)", "Claude
(заключение)", "Claude (индексы)"...) across 370 revisions — and every
place that records one has to move together, or Word shows the new name
in the margin and the old one in the reviewing pane.
"""
from __future__ import annotations

import pytest
from conftest import comment, dele, ins, make_parts, para, run

from docxkit.authors import (
    _collapse_people,
    initials_for,
    read_authors,
    set_author,
)

CORE = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
        b'package/2006/metadata/core-properties" xmlns:dc="http://purl.org/'
        b'dc/elements/1.1/"><dc:creator>sfgunkin@hotmail.com</dc:creator>'
        b"<cp:lastModifiedBy>Fel'dsher Gun'kin</cp:lastModifiedBy>"
        b"</cp:coreProperties>")


def parts(*, with_core: bool = True, with_people: bool = True):
    body = (para(run("Kept "), ins("added"), dele("removed"))
            + para(run("tail")))
    p = make_parts(body, comment_items=(comment(1, "please check"),))
    if with_core:
        p["docProps/core.xml"] = CORE
    if with_people:
        p["word/people.xml"] = (
            b'<w15:people xmlns:w15="http://schemas.microsoft.com/office/'
            b'word/2012/wordml"><w15:person w15:author="Tester">'
            b'<w15:presenceInfo w15:providerId="None" w15:userId="Tester"/>'
            b"</w15:person>"
            b'<w15:person w15:author="Revision"><w15:presenceInfo '
            b'w15:providerId="None" w15:userId="Revision"/></w15:person>'
            b"</w15:people>")
    return p


def text(p, name):
    return p[name].decode("utf-8")


def test_every_revision_and_comment_is_credited_to_the_new_author():
    p = parts()
    report = set_author(p, "Michael Lokshin")
    assert report.revisions >= 3          # w:ins, w:del, w:comment
    assert read_authors(p) == {"Michael Lokshin": report.revisions}
    assert 'w:author="Michael Lokshin"' in text(p, "word/document.xml")
    assert 'w:author="Michael Lokshin"' in text(p, "word/comments.xml")


def test_comment_initials_move_with_the_name():
    """Word prints the initials in the margin balloon, so a renamed
    comment with stale initials shows the new name over the old
    person's monogram."""
    p = parts()
    set_author(p, "Michael Lokshin")
    assert 'w:initials="ML"' in text(p, "word/comments.xml")
    assert 'w:initials="T"' not in text(p, "word/comments.xml")


@pytest.mark.parametrize("name,expected", [
    ("Michael Lokshin", "ML"),
    ("Michael  Lokshin", "ML"),
    ("M. Lokshin", "ML"),
    ("Lokshin", "L"),
    ("Jean-Luc Picard", "JP"),
])
def test_initials_are_derived_from_the_name(name, expected):
    assert initials_for(name) == expected


def test_people_xml_is_rewritten_and_collapsed():
    """Renaming several reviewers to one leaves several identical
    w15:person entries; the reviewing pane then lists the same name
    once per entry, reading as several people who share a name."""
    p = parts()
    report = set_author(p, "Michael Lokshin")
    people = text(p, "word/people.xml")
    assert people.count("<w15:person") == 1 == report.people
    assert 'w15:author="Michael Lokshin"' in people
    assert "Revision" not in people


def test_the_document_properties_are_rewritten():
    """dc:creator and cp:lastModifiedBy are what File > Info shows, and
    what follows the file into a journal's submission system."""
    p = parts()
    report = set_author(p, "Michael Lokshin")
    core = text(p, "docProps/core.xml")
    assert "<dc:creator>Michael Lokshin</dc:creator>" in core
    assert "<cp:lastModifiedBy>Michael Lokshin</cp:lastModifiedBy>" in core
    assert report.properties == 2


def test_only_restricts_the_rewrite_to_named_authors():
    """A document carrying a real co-author's edits alongside a
    pipeline's: absorbing everyone would credit their work to someone
    else, which is worse than leaving the pipeline's name in place."""
    p = make_parts(para(run("x "), ins("mine", rid=1))
                   + para(run("y "), dele("theirs", rid=2)))
    doc = text(p, "word/document.xml").replace(
        'w:author="Revision" w:date="2026-07-29T00:00:00Z">'
        "<w:r><w:delText>theirs", 'w:author="A Co-Author" '
        'w:date="2026-07-29T00:00:00Z"><w:r><w:delText>theirs')
    p["word/document.xml"] = doc.encode()
    set_author(p, "Michael Lokshin", only={"Revision"})
    after = read_authors(p)
    assert after == {"Michael Lokshin": 1, "A Co-Author": 1}


def test_an_empty_name_is_refused():
    """Word would attribute every change to nobody, and the reviewing
    pane shows a blank entry that cannot be filtered."""
    with pytest.raises(ValueError, match="empty author"):
        set_author(parts(), "   ")


def test_a_name_with_xml_syntax_is_escaped():
    p = parts()
    set_author(p, 'Smith & "Co" <ML>')
    doc = text(p, "word/document.xml")
    assert 'w:author="Smith &amp; &quot;Co&quot; &lt;ML&gt;"' in doc
    assert read_authors(p) == {'Smith & "Co" <ML>': 3}


def test_only_names_a_co_author_the_way_a_person_writes_it():
    """`only` takes the name, not the markup. "Smith & Co" is stored as
    "Smith &amp; Co", and a caller protecting their edits spells it the
    way it appears in the reviewing pane."""
    p = make_parts(para(run("x "), ins("mine", rid=1)))
    doc = text(p, "word/document.xml").replace(
        'w:author="Revision"', 'w:author="Smith &amp; Co"')
    p["word/document.xml"] = doc.encode()
    assert read_authors(p) == {"Smith & Co": 1}
    set_author(p, "Michael Lokshin", only={"Smith & Co"})
    assert read_authors(p) == {"Michael Lokshin": 1}


def test_dates_are_left_alone():
    """When an edit happened does not change because who made it was
    restamped, and a rewritten date makes a redline's history a
    fiction."""
    p = parts()
    before = text(p, "word/document.xml").count('w:date="2026-07-29')
    set_author(p, "Michael Lokshin")
    assert text(p, "word/document.xml").count('w:date="2026-07-29') == before


def test_a_package_without_people_or_core_is_handled():
    p = parts(with_core=False, with_people=False)
    report = set_author(p, "Michael Lokshin")
    assert report.people == 0 and report.properties == 0
    assert report.revisions >= 3


def test_reading_authors_names_everyone_before_a_rewrite():
    """The last chance to notice that one of those names is a real
    co-author whose edits are about to be absorbed."""
    p = parts()
    assert read_authors(p) == {"Revision": 2, "Tester": 1}


# --------------------------------- a property that is missing, not wrong ---
#
# Word's Compare drops docProps entirely, and the copy Word writes back on
# the next save carries a cp:lastModifiedBy and NO dc:creator. Renaming
# then credited the machine account and left authorship empty, while the
# report said one property had been set. LI7 shipped in that state.

_HEAD = (b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
         b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
         b'package/2006/metadata/core-properties" xmlns:dc="http://purl.org/'
         b'dc/elements/1.1/">')


def _core(inner: bytes) -> bytes:
    return _HEAD + inner + b"</cp:coreProperties>"


def test_a_missing_creator_is_created_not_skipped():
    p = parts()
    p["docProps/core.xml"] = _core(
        b"<cp:lastModifiedBy>Fel'dsher Gun'kin</cp:lastModifiedBy>")
    report = set_author(p, "Michael Lokshin")
    core = text(p, "docProps/core.xml")
    assert "<dc:creator>Michael Lokshin</dc:creator>" in core
    assert "<cp:lastModifiedBy>Michael Lokshin</cp:lastModifiedBy>" in core
    assert report.properties == 2


def test_a_creator_Word_left_EMPTY_is_filled_rather_than_doubled():
    """The S2 of 2026-08-19 through the door a paper uses. Word writes an
    unset property as `<dc:creator/>`, the reader saw only the paired
    form, and `set_core_property` inserted the new name beside the empty
    element — two `dc:creator`s in core.xml, which Word repairs on open
    without saying what it changed. `File > Info` looked right either
    way, which is why nothing caught it."""
    p = parts()
    p["docProps/core.xml"] = _core(
        b"<dc:creator/><cp:lastModifiedBy>Someone</cp:lastModifiedBy>")

    report = set_author(p, "Michael Lokshin")

    core = text(p, "docProps/core.xml")
    assert core.count("<dc:creator") == 1, core
    assert "<dc:creator>Michael Lokshin</dc:creator>" in core
    assert report.properties == 2


def test_a_created_creator_precedes_lastModifiedBy():
    """CT_CoreProperties is a SEQUENCE: creator comes before
    lastModifiedBy. Word tolerates other orders; a validator does not."""
    p = parts()
    p["docProps/core.xml"] = _core(
        b"<cp:lastModifiedBy>Someone</cp:lastModifiedBy>")
    set_author(p, "Michael Lokshin")
    core = text(p, "docProps/core.xml")
    assert core.index("<dc:creator>") < core.index("<cp:lastModifiedBy>")


def test_a_missing_lastModifiedBy_is_created_after_the_creator():
    p = parts()
    p["docProps/core.xml"] = _core(b"<dc:creator>Someone</dc:creator>")
    set_author(p, "Michael Lokshin")
    core = text(p, "docProps/core.xml")
    assert "<cp:lastModifiedBy>Michael Lokshin</cp:lastModifiedBy>" in core
    assert core.index("<dc:creator>") < core.index("<cp:lastModifiedBy>")


def test_both_missing_are_both_created():
    p = parts()
    p["docProps/core.xml"] = _core(b"<dc:title>A paper</dc:title>")
    report = set_author(p, "Michael Lokshin")
    core = text(p, "docProps/core.xml")
    assert "<dc:creator>Michael Lokshin</dc:creator>" in core
    assert "<cp:lastModifiedBy>Michael Lokshin</cp:lastModifiedBy>" in core
    assert core.index("<dc:creator>") < core.index("<cp:lastModifiedBy>")
    assert report.properties == 2


def test_the_result_still_parses():
    from lxml import etree
    p = parts()
    p["docProps/core.xml"] = _core(
        b"<cp:lastModifiedBy>Someone</cp:lastModifiedBy>")
    set_author(p, "Michael Lokshin")
    etree.fromstring(p["docProps/core.xml"])      # raises if malformed


# --- what the first mutation run found (2026-08-17, 8.3 % survival) -----

def test_the_revision_count_counts_REVISIONS_not_people_entries():
    """`m.group(1) == "w"`. The same attribute name lives in two
    namespaces: `w:author` on a change, `w15:author` on a people-registry
    entry. Counting both makes the report claim more revisions than the
    document has — and the count is what a caller checks to see the
    restamp reached anything."""
    p = parts()
    ins_del_comment = 3          # w:ins, w:del, and the comment

    report = set_author(p, "Michael Lokshin")

    assert report.revisions == ins_del_comment
    assert "w15:person" in text(p, "word/people.xml")     # still there


def test_people_entries_for_DIFFERENT_authors_are_both_kept():
    """The collapse folds duplicates of ONE name, keyed on the name
    itself. Keying on anything else — the namespace prefix, the whole
    element — either folds two real reviewers into one or folds
    nothing."""
    p = parts()

    report = set_author(p, "Michael Lokshin", only={"Tester"})

    people = text(p, "word/people.xml")
    assert report.people == 2
    assert 'w15:author="Michael Lokshin"' in people
    assert 'w15:author="Revision"' in people


# `m.group(1) == "w"` mutated to `is "w"` survives and is EQUIVALENT:
# CPython interns single-character strings, so the group really is that
# object. Recorded here rather than chased — it is a property of the
# interpreter, not a gap in these tests.


# --- the run of 2026-08-20: 7.5 %, all of it in the people registry -----

PEOPLE_HEAD = ('<w15:people xmlns:w15="http://schemas.microsoft.com/office/'
               'word/2012/wordml">')


def person(name: str = "", uid: str = "x") -> str:
    """One `w15:person`. Without a name it carries no `w15:author` at
    all, which is the entry Word writes for a reviewer who commented
    from a copy with no account signed in."""
    who = f' w15:author="{name}"' if name else ""
    return (f"<w15:person{who}><w15:presenceInfo w15:providerId=\"None\" "
            f'w15:userId="{uid}"/></w15:person>')


def test_the_folded_registry_is_WRITTEN_and_not_only_counted():
    """`if out != text` guards the write, and an ordering comparison
    passes it only when the fold happens to make the file sort LOWER —
    which it does whenever the duplicate is the last entry, and every
    fixture had it last.

    Drop a duplicate from the MIDDLE and the entry that follows moves
    up into its place: "Zoe" where "Ada" was, and the folded file sorts
    ABOVE the one it replaced. The count then says two people and the
    document still lists three, which is the report reading as success
    while nothing was written."""
    xml = (PEOPLE_HEAD + person("Ada") + person("Ada", "ada2")
           + person("Zoe") + "</w15:people>")
    parts = {"word/people.xml": xml.encode("utf-8")}

    assert _collapse_people(parts) == 2

    out = parts["word/people.xml"].decode("utf-8")
    assert out.count("<w15:person") == 2, out
    assert out > xml, "the fixture stopped separating < from !="


def test_an_entry_with_NO_author_is_kept_by_what_it_says():
    """`m.group(0)`, the whole element, is the key for an entry with no
    `w15:author` — the only thing there is to tell two of them apart.
    Every group index is a mutation of it and there are no groups in
    that pattern, so each is an exception on a path nothing ran.

    Two anonymous reviewers are two people, and folding them into one
    loses a comment thread's owner in the reviewing pane."""
    xml = (PEOPLE_HEAD + person(uid="one") + person(uid="two")
           + "</w15:people>")
    parts = {"word/people.xml": xml.encode("utf-8")}

    assert _collapse_people(parts) == 2
    assert parts["word/people.xml"].decode("utf-8").count("<w15:person") == 2


# --- AFI r8, 2026-12-11: the Office user Compare ran as ---------------
#
# `tracked.build(author="Revision Agent")` credited all 1,151 changes to
# that name, and people.xml still held a second person — the machine's
# Office user, registered by Word's session. `read_authors` counts
# changes, so `set_author(only=...)` built from it was handed the empty
# set and renamed nothing.

def _afi_shape() -> dict[str, bytes]:
    p = make_parts(para(run("x "), ins("added")),
                   comment_items=(comment(1, "why"),))
    for name in ("word/document.xml", "word/comments.xml"):
        p[name] = p[name].replace(b'w:author="Tester"',
                                  b'w:author="Revision Agent"').replace(
            b'w:author="Revision"', b'w:author="Revision Agent"')
    p["word/people.xml"] = (PEOPLE_HEAD + person("Revision Agent", "u1")
                            + person("Local Office User", "u1")
                            + "</w15:people>").encode("utf-8")
    return p


def test_a_person_NOBODY_credits_is_dropped_from_the_registry():
    from docxkit.authors import prune_people
    p = _afi_shape()
    assert set(read_authors(p)) == {"Revision Agent"}, "fixture drifted"

    dropped = prune_people(p)

    people = text(p, "word/people.xml")
    assert dropped == ["Local Office User"]
    assert "Local Office User" not in people
    assert 'w15:author="Revision Agent"' in people


def test_a_real_co_author_with_a_comment_keeps_their_entry():
    """A person is dropped for crediting nothing, never for not being
    the build's author: a co-author's comment carries their name."""
    from docxkit.authors import prune_people
    p = _afi_shape()
    p["word/comments.xml"] = p["word/comments.xml"].replace(
        b'w:author="Revision Agent"', b'w:author="Local Office User"')

    assert prune_people(p) == []


def test_the_BUILD_drops_the_session_user_among_its_repairs():
    """Where the person comes from — Word's session — is where it goes.
    `set_author(only=...)` keeps its promise to touch only the names it
    is given; the build's repair is what clears the registry."""
    import dataclasses

    from docxkit import tracked
    said: list[str] = []
    round_ = tracked._Round(
        parts=_afi_shape(), original={}, revised={},
        report=tracked.BuildReport(), say=said.append, carry=(),
        whitespace=True, classify=None, generic=None, tables="",
        author="Revision Agent")
    step = next(s for s in tracked.REPAIRS if s.name == "people registry")

    tracked._repair(dataclasses.replace(round_), (step,))

    assert text(round_.parts, "word/people.xml").count("<w15:person") == 1
    assert any("Local Office User" in s for s in said)
    assert not round_.report.repair_breaks


# Argued rather than pinned, from the same run:
#
# * `m.group(1) == "w"`, which tells a revision's author attribute from
#   people.xml's registry entry, written `<=` and `is`. The pattern
#   captures "w" or "w15" and "w" is a prefix of "w15", so the ordering
#   comparison agrees; "w" is one character, and CPython hands out one
#   object for each of those.
# * `if out != text` written `is not`, in both places. `re.sub` returns
#   the string it was given when nothing matched, so the two agree
#   there; where something DID match and the replacement is identical
#   text, the mutant writes a part whose bytes are the ones already in
#   it.
