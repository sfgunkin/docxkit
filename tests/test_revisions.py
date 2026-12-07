"""Reading a redline: the two views python-docx cannot produce."""
from __future__ import annotations

import pytest
from conftest import dele, document, ins, para, para_mark_ins, run

from docxkit.revisions import (
    FINAL,
    ORIGINAL,
    accept,
    counts,
    reject,
    revision_text,
    spans,
    text,
)


def _redline():
    return document(
        para(run("The estimate "), dele("recovers"), ins("identifies"),
             run(" the effect."))
        + para(run("Unchanged paragraph.")))


def test_final_view_accepts_the_revisions():
    assert text(_redline(), FINAL) == [
        "The estimate identifies the effect.", "Unchanged paragraph."]


def test_original_view_rejects_them():
    """Deleted text comes back as ordinary runs, so it reads as prose."""
    assert text(_redline(), ORIGINAL) == [
        "The estimate recovers the effect.", "Unchanged paragraph."]


def test_the_two_views_differ_only_at_the_revision():
    final, original = text(_redline(), FINAL), text(_redline(), ORIGINAL)
    assert final[1] == original[1]
    assert final[0] != original[0]


def test_text_rejects_an_unknown_view():
    with pytest.raises(ValueError, match="final"):
        text(_redline(), "sideways")


def test_accept_and_reject_are_defined_on_raw_xml():
    xml = _redline()
    assert "recovers" not in accept(xml)
    assert "identifies" not in reject(xml)


def test_counts_reports_markup_volume():
    """A deliverable whose counts collapsed was opened in Word and
    accepted - the check that caught exactly that on the AFI paper."""
    assert counts(_redline()) == (1, 1)
    assert counts(accept(_redline()))[1] == 0


def test_spans_ignore_property_level_marks():
    xml = document(para(run("a"), ins("x")) + para_mark_ins())
    assert len(spans(xml)) == 1


def test_revision_text_includes_deleted_text():
    xml = _redline()
    got = [revision_text(xml, s) for s in spans(xml)]
    assert got == ["recovers", "identifies"]


def test_nested_revision_is_taken_as_one_span():
    """Word can wrap a deletion inside an insertion (text inserted then
    removed). The outer span owns it; it must not be counted twice."""
    inner = ('<w:ins w:id="1" w:author="A" w:date="d">'
             '<w:del w:id="2" w:author="A" w:date="d">'
             "<w:r><w:delText>gone</w:delText></w:r></w:del></w:ins>")
    xml = document(para(run("keep "), inner))
    assert len(spans(xml)) == 1


# ------------------------------------------------- equation skeletons ------


def _math_doc(*inner: str) -> str:
    return document("<w:p><m:oMath>" + "".join(inner) + "</m:oMath></w:p>")


def _del(rid: int, *inner: str) -> str:
    return (f'<w:del w:id="{rid}" w:author="A" w:date="2026-01-01T00:00:00Z">'
            + "".join(inner) + "</w:del>")


def _mr(text: str) -> str:
    return f"<m:r><m:t>{text}</m:t></m:r>"


def test_accepting_a_deletion_inside_an_equation_leaves_no_shell():
    """The DSI bug: an emptied fraction survives as <m:f><m:num/><m:den/>,
    which Word renders as a blank fraction box beside the real content.

    Word's own AcceptAllRevisions prunes these, which is exactly why the
    fault only ever appeared on the XML path — and why it took a visual
    render of a shipped document to catch it.
    """
    out = accept(_math_doc(
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>",
        _mr("x")))
    assert "<m:f>" not in out and "<m:num" not in out
    assert "<m:t>x</m:t>" in out


def test_a_partly_emptied_object_keeps_its_surviving_glyphs():
    """Only what is text-free goes. A fraction that still has a numerator
    is a fraction, and pruning its slots would be schema-invalid anyway:
    m:den is REQUIRED by m:f."""
    out = accept(_math_doc(
        f"<m:f><m:num>{_mr('a')}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>"))
    assert "<m:f>" in out and "<m:den" in out
    assert "<m:t>a</m:t>" in out


def test_pruning_leaves_the_glyph_sequence_alone():
    """The invariant that makes the prune safe to run at all."""
    from docxkit._xml import visible_text
    doc = _math_doc(
        _mr("y"),
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>",
        f"<m:d><m:e>{_mr('z')}</m:e></m:d>")
    out = accept(doc)
    assert visible_text(out) == "yz"


def test_a_deliberate_spacer_is_not_an_empty_shell():
    """U+00A0 in an equation is typography. Stripping it as "no text"
    changes the render, so plain truthiness is the test, not .strip()."""
    out = accept(_math_doc(
        f"<m:d><m:e>{_mr(chr(160))}</m:e></m:d>",
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>"))
    assert "<m:d>" in out and "<m:f>" not in out


def test_an_equation_no_revision_touched_is_left_exactly_alone():
    """A legitimately empty object elsewhere in the document is the
    author's business — the prune is confined to equations a removal
    actually reached into."""
    doc = document(
        "<w:p><m:oMath><m:f><m:num/><m:den/></m:f></m:oMath></w:p>"
        + para(run("before "), dele("gone"), run(" after")))
    out = accept(doc)
    assert "<m:f><m:num/><m:den/></m:f>" in out
    assert "gone" not in out


# -------------------------------------------- verifying by text, not count ---


def test_changed_paragraphs_reports_only_what_moved():
    before = document(para(run("First.")) + para(run("Second."))
                      + para(run("Third.")))
    after = document(para(run("First.")) + para(run("Second, edited."))
                     + para(run("Third.")))
    from docxkit.revisions import changed_paragraphs
    got = changed_paragraphs(before, after)
    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (1, "Second.", "Second, edited.")]


def test_changed_paragraphs_survives_a_paragraph_merge():
    """Accepting an inserted paragraph mark MERGES two paragraphs. Under
    index pairing every paragraph after the merge reads as changed, which
    is the noise that makes count-based verification useless."""
    from docxkit.revisions import changed_paragraphs
    before = document(para(run("First.")) + para(run("Second."))
                      + para(run("Third.")) + para(run("Fourth.")))
    after = document(para(run("First.")) + para(run("Second.Third."))
                     + para(run("Fourth.")))
    got = changed_paragraphs(before, after)
    assert [c.paragraph for c in got] == [1, 2]
    assert got[-1].after == ""          # the absorbed paragraph
    assert "Fourth." not in [c.before for c in got]


def _marked(kind: str, text: str) -> str:
    """A paragraph whose MARK carries an ins/del revision (the flag in pPr)."""
    return (f'<w:p w14:paraId="33333333"><w:pPr><w:rPr>'
            f'<w:{kind} w:id="7" w:author="A" w:date="2026-08-06T00:00:00Z"/>'
            f"</w:rPr></w:pPr>{run(text)}</w:p>")


def _joined(xml: str) -> str:
    from docxkit._xml import visible_text
    return visible_text(xml)


def test_applying_a_paragraph_mark_revision_leaves_no_markup_behind():
    """The flag lives in pPr/rPr, so unwrapping runs never reaches it.

    A batch that inserted nine paragraphs validated as "accepted" while the
    document still carried nine `w:ins` — Word would open it and report
    revisions in a document nothing remains to accept in. The same holds for
    the deletion flag on the reject side.
    """
    from docxkit.revisions import accept, reject
    inserted = document(_marked("ins", "New paragraph.") + para(run("Next.")))
    assert "w:ins" not in accept(inserted)
    assert "New paragraph." in accept(inserted)

    deleted = document(_marked("del", "Doomed.") + para(run("Next.")))
    assert "w:del" not in reject(deleted)
    assert "Doomed." in reject(deleted)


def test_applying_a_paragraph_mark_revision_still_merges_the_other_side():
    """The vanishing side must keep its old behaviour: losing a paragraph
    mark joins the paragraph to the one after it."""
    from docxkit.revisions import accept, reject
    deleted = document(_marked("del", "First.") + para(run("Second.")))
    assert "First.Second." in _joined(accept(deleted))

    inserted = document(_marked("ins", "First.") + para(run("Second.")))
    assert "First.Second." in _joined(reject(inserted))


def test_a_merge_puts_the_absorbed_content_in_ORDER_after_the_pPr():
    """Where the merged children land is 13 mutants' worth of arithmetic:
    `list(nxt).index(nxt_ppr) + 1`. Off by one and the absorbed runs go
    BEFORE the surviving paragraph's own properties — which Word rejects
    — and out of order among themselves, which reads as scrambled prose
    no count would catch."""
    # REJECTING an inserted paragraph mark is what joins them: the mark
    # was added, so undoing it puts the two paragraphs back together
    xml = document(
        f'<w:p><w:pPr><w:rPr><w:ins {D}/></w:rPr></w:pPr>'
        f"{run('one ')}{run('two ')}{run('three ')}</w:p>"
        f'<w:p><w:pPr><w:jc w:val="center"/></w:pPr>{run("tail")}</w:p>')
    out = reject(xml)
    assert out.count("<w:p ") + out.count("<w:p>") == 1, out
    assert _joined(out) == "one two three tail"
    # and the surviving paragraph's own properties still come first
    assert out.index('<w:jc w:val="center"/>') < out.index("one ")


def test_a_merge_into_a_paragraph_with_no_properties_still_orders():
    xml = document(
        f'<w:p><w:pPr><w:rPr><w:ins {D}/></w:rPr></w:pPr>'
        f"{run('a ')}{run('b ')}</w:p>"
        f'<w:p>{run("c")}</w:p>')
    assert _joined(reject(xml)) == "a b c"


def test_changed_paragraphs_reports_the_index_and_both_sides():
    """The existing pair only ever moved ONE paragraph, where k is 0 and
    every arithmetic mutation of `i1 + k` is equivalent. A wider block,
    with the two sides at different offsets, is what pins it."""
    from docxkit.revisions import changed_paragraphs
    before = document(para(run("Keep.")) + para(run("A."))
                      + para(run("B.")) + para(run("C."))
                      + para(run("End.")))
    after = document(para(run("Keep.")) + para(run("New."))
                     + para(run("End.")))
    got = changed_paragraphs(before, after)
    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (1, "A.", "New."), (2, "B.", ""), (3, "C.", "")]


def test_changed_paragraphs_reports_an_insertion_at_its_own_offset():
    from docxkit.revisions import changed_paragraphs
    before = document(para(run("One.")) + para(run("Four.")))
    after = document(para(run("One.")) + para(run("Two."))
                     + para(run("Three.")) + para(run("Four.")))
    got = changed_paragraphs(before, after)
    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (1, "", "Two."), (2, "", "Three.")]


def test_changed_paragraphs_reports_a_paragraph_that_was_DELETED():
    """`if tag == "equal": continue`, read as `<=`. The opcodes are
    "delete", "equal", "insert" and "replace", and "delete" is the one
    that sorts BELOW "equal" — so the inequality skips exactly the
    paragraphs the author removed, and a comparison that reports every
    other kind of change reads as a working one."""
    from docxkit.revisions import changed_paragraphs
    before = document(para(run("Keep.")) + para(run("Gone."))
                      + para(run("End.")))
    after = document(para(run("Keep.")) + para(run("End.")))

    got = changed_paragraphs(before, after)

    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (1, "Gone.", "")]


def test_changed_paragraphs_reports_a_paragraph_SPLIT_IN_TWO():
    """`old[i1 + k] if i1 + k < i2 else ""`, where the mutation reads
    `i1 | k < i2` — `|` binds looser than `<`, so it becomes
    `i1 | (k < i2)`, which is truthy for every k as soon as i1 is
    non-zero. The old side is then read past the end of the block it
    belongs to.

    Splitting one paragraph into two, anywhere but the top of the
    document, is what makes that visible: the pair above starts at
    index 0, where `0 | anything` is still the answer to the
    question."""
    from docxkit.revisions import changed_paragraphs
    before = document(para(run("Keep.")) + para(run("One long line.")))
    after = document(para(run("Keep.")) + para(run("First half."))
                     + para(run("Second half.")))

    got = changed_paragraphs(before, after)

    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (1, "One long line.", "First half."), (2, "", "Second half.")]


def test_changed_paragraphs_is_empty_when_nothing_changed():
    from docxkit.revisions import changed_paragraphs
    doc = document(para(run("Only.")))
    assert changed_paragraphs(doc, doc) == []


def _row(cells: str, flag: str = "") -> str:
    trpr = (f'<w:trPr><w:{flag} w:id="8" w:author="A" '
            f'w:date="2026-08-07T00:00:00Z"/></w:trPr>') if flag else ""
    return f"<w:tr>{trpr}{cells}</w:tr>"


def _cell(text: str) -> str:
    return f"<w:tc><w:tcPr/>{para(run(text))}</w:tc>"


def test_an_inserted_table_disappears_when_its_rows_are_rejected():
    """An inserted table is encoded as nothing but flagged rows. A simulation
    blind to `trPr` leaves the whole table standing, emptied of text, where
    Word removes it — so reject-all stopped matching the baseline for every
    batch that adds a table."""
    from docxkit.revisions import accept, reject
    tbl = ("<w:tbl><w:tblPr/><w:tblGrid/>"
           + _row(_cell("Регион") + _cell("2025"), "ins")
           + _row(_cell("Астана") + _cell("0,726"), "ins")
           + "</w:tbl>")
    doc = document(para(run("before")) + tbl + para(run("after")))
    assert "w:tbl" not in reject(doc)
    assert "Астана" not in reject(doc)
    assert "before" in reject(doc) and "after" in reject(doc)
    kept = accept(doc)
    assert "Астана" in kept and "w:ins" not in kept


def test_rejecting_one_inserted_row_keeps_the_rest_of_the_table():
    from docxkit.revisions import reject
    tbl = ("<w:tbl><w:tblPr/><w:tblGrid/>"
           + _row(_cell("original"))
           + _row(_cell("added"), "ins")
           + "</w:tbl>")
    out = reject(document(tbl))
    assert "w:tbl" in out
    assert "original" in out and "added" not in out


def test_a_deleted_row_survives_rejection_without_its_flag():
    from docxkit.revisions import accept, reject
    tbl = ("<w:tbl><w:tblPr/><w:tblGrid/>"
           + _row(_cell("doomed"), "del")
           + _row(_cell("stays"))
           + "</w:tbl>")
    assert "doomed" in reject(document(tbl))
    assert "w:del" not in reject(document(tbl))
    assert "doomed" not in accept(document(tbl))
    assert "stays" in accept(document(tbl))


@pytest.mark.parametrize("unit", ["row", "cell"])
def test_a_row_or_cell_that_GOES_leaves_no_HALF_a_bookmark(unit):
    """Review 2026-10-24 (V20, two real files). A dropped row took the
    bookmark start it held and left the end in the next row: a
    `bookmarkEnd` with no start. The start stays, where the row was."""
    from lxml import etree

    from docxkit.revisions import accept

    start = '<w:bookmarkStart w:id="7" w:name="Tbl3txt"/>'
    end = '<w:bookmarkEnd w:id="7"/>'
    if unit == "row":
        doomed = _row(_cell("doomed").replace("<w:tcPr/>",
                                              "<w:tcPr/>" + start), "del")
    else:
        doomed = ("<w:tr><w:tc><w:tcPr><w:cellDel w:id=\"9\" "
                  'w:author="R" w:date="2026-10-24T00:00:00Z"/></w:tcPr>'
                  + start + para(run("doomed")) + "</w:tc>"
                  + _cell("kept") + "</w:tr>")
    tbl = ("<w:tbl><w:tblPr/><w:tblGrid/>" + doomed
           + _row(_cell("stays").replace("</w:tc>", end + "</w:tc>"))
           + "</w:tbl>")

    out = accept(document(tbl))

    assert "doomed" not in out
    assert out.count('w:name="Tbl3txt"') == 1 and out.count(end) == 1
    etree.fromstring(out.encode())                 # and it still parses


# --------------------------------------------- FORMATTING revisions ----
# A property change is recorded as a snapshot of the OLD properties
# nested in the new ones. Accepting means dropping the record; rejecting
# means putting the snapshot back. Both views passed it straight through
# until 2026-08-10, which is what let `reject-all == baseline` pass on a
# batch of nothing else.

D = 'w:id="1" w:author="Reviewer" w:date="2026-01-01T00:00:00Z"'


def test_accepting_a_formatting_change_keeps_the_new_properties():
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        f'<w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>note</w:t></w:r></w:p>")
    out = accept(xml)
    assert '<w:sz w:val="20"/>' in out
    assert "rPrChange" not in out, "accepted, and still on the tally"
    assert '<w:sz w:val="24"/>' not in out


def test_rejecting_a_formatting_change_puts_the_old_ones_back():
    """What makes the author's veto real. The text is identical either
    way, so no text comparison can tell these two apart — which is
    exactly why the gate built on one could not fail."""
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        f'<w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>note</w:t></w:r></w:p>")
    out = reject(xml)
    assert '<w:sz w:val="24"/>' in out
    assert '<w:sz w:val="20"/>' not in out
    assert "rPrChange" not in out


def test_rejecting_a_paragraph_change_keeps_the_marks_own_properties():
    """`pPrChange/pPr` is CT_PPrBase: it cannot hold the paragraph MARK's
    `w:rPr`. Restore the snapshot wholesale and the mark loses its own
    formatting — and, worse, the flag that kind of revision lives in."""
    xml = document(
        f'<w:p><w:pPr><w:jc w:val="center"/><w:rPr><w:b/></w:rPr>'
        f'<w:pPrChange {D}><w:pPr><w:jc w:val="left"/></w:pPr>'
        f"</w:pPrChange></w:pPr><w:r><w:t>x</w:t></w:r></w:p>")
    out = reject(xml)
    assert '<w:jc w:val="left"/>' in out
    assert '<w:jc w:val="center"/>' not in out
    assert "<w:b/>" in out, "the paragraph mark's properties were dropped"


def test_a_paragraph_with_both_kinds_still_has_its_mark_rejected():
    """The ordering guard. The mark's insert flag lives in the `w:rPr`
    the restore above carries across, so property changes are applied
    LAST — otherwise the flag moves out from under the handler that was
    about to act on it, and an inserted paragraph mark stops being
    rejectable."""
    xml = document(
        f'<w:p><w:pPr><w:jc w:val="center"/><w:rPr><w:ins {D}/></w:rPr>'
        f'<w:pPrChange {D}><w:pPr><w:jc w:val="left"/></w:pPr>'
        f"</w:pPrChange></w:pPr><w:r><w:t>first</w:t></w:r></w:p>"
        + para(run("second")))
    out = reject(xml)
    assert out.count("<w:p ") + out.count("<w:p>") == 1, "the mark survived"
    assert "first" in out and "second" in out


def test_what_a_reject_carries_across_goes_back_in_SCHEMA_ORDER():
    """Presence is not enough. CT_PPr puts the paragraph mark's `w:rPr`
    AFTER the base properties and CT_SectPr puts its references FIRST,
    so a restore that appends both, or prepends both, writes markup Word
    rejects — while a test asserting only that the element survived goes
    green. The mutation sweep found it: `side == "first"` read as
    `side >= "first"` is True for "last" too, and nothing noticed."""
    para_xml = document(
        f'<w:p><w:pPr><w:jc w:val="center"/><w:rPr><w:b/></w:rPr>'
        f'<w:pPrChange {D}><w:pPr><w:jc w:val="left"/></w:pPr>'
        f"</w:pPrChange></w:pPr><w:r><w:t>x</w:t></w:r></w:p>")
    out = reject(para_xml)
    assert out.index('<w:jc w:val="left"/>') < out.index("<w:rPr>"), \
        "the mark's properties were put BEFORE the base ones"

    sect = document(
        f"<w:p><w:r><w:t>body</w:t></w:r></w:p><w:sectPr>"
        f'<w:headerReference w:type="default"/>'
        f'<w:pgSz w:w="12240" w:h="15840"/>'
        f'<w:sectPrChange {D}><w:sectPr>'
        f'<w:pgSz w:w="15840" w:h="12240"/></w:sectPr></w:sectPrChange>'
        f"</w:sectPr>")
    back = reject(sect)
    assert back.index("headerReference") < back.index('w:w="15840"'), \
        "the running head was put AFTER the page size"


def test_accepting_clears_EVERY_formatting_record_not_just_the_first():
    """The other `continue` in that loop. With `break` the first record
    of each kind goes and the rest stay, so the document still counts as
    a proposal — and `state` would say so while the accept reported
    success."""
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        f'<w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>first</w:t></w:r>"
        f'<w:r><w:rPr><w:i/><w:rPrChange {D}><w:rPr/></w:rPrChange>'
        f"</w:rPr><w:t>second</w:t></w:r></w:p>")
    assert xml.count("<w:rPrChange") == 2
    assert "<w:rPrChange" not in accept(xml)


def test_a_property_change_the_predicate_declines_stops_nothing():
    """`continue`, not `break`: one revision an author's predicate leaves
    alone must not end the pass over the rest."""
    from docxkit.revisions import by_author
    other = 'w:id="2" w:author="Someone Else" w:date="2026-01-01T00:00:00Z"'
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {other}>'
        f'<w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>first</w:t></w:r></w:p>"
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        f'<w:rPr><w:sz w:val="28"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>second</w:t></w:r></w:p>")
    out = accept(xml, where=by_author("Reviewer"))
    # the OPENING tag: a surviving element serialises as two occurrences
    assert out.count("<w:rPrChange") == 1, "the walk stopped at the skip"
    assert 'w:author="Someone Else"' in out


def test_rejecting_a_section_change_keeps_the_running_heads():
    """`sectPrChange/sectPr` is CT_SectPrBase, which has no header or
    footer reference — and CT_SectPr puts them FIRST, so they go back at
    the front or the section does not parse as Word wrote it."""
    xml = document(
        f"<w:p><w:r><w:t>body</w:t></w:r></w:p><w:sectPr>"
        f'<w:headerReference w:type="default"/>'
        f'<w:pgSz w:w="12240" w:h="15840"/>'
        f'<w:sectPrChange {D}><w:sectPr>'
        f'<w:pgSz w:w="15840" w:h="12240"/></w:sectPr></w:sectPrChange>'
        f"</w:sectPr>")
    out = reject(xml)
    assert "headerReference" in out, "the running head was rejected away"
    assert 'w:w="15840"' in out, "the landscape page size was not restored"
    assert out.index("headerReference") < out.index('w:w="15840"')


def test_rejecting_a_row_change_leaves_the_rows_own_flag_alone():
    """A `w:trPr` carries both the formatting record and the row's own
    insert flag. Rejecting the first must not take the second, or the
    inserted row stops being rejectable."""
    tbl = ("<w:tbl><w:tblPr/><w:tblGrid/><w:tr><w:trPr>"
           f'<w:ins {D}/><w:trHeight w:val="300"/>'
           f'<w:trPrChange {D}><w:trPr><w:trHeight w:val="200"/></w:trPr>'
           "</w:trPrChange></w:trPr>" + _cell("added") + "</w:tr></w:tbl>")
    assert "added" not in reject(document(tbl)), "the row was not rejected"


def test_an_empty_snapshot_means_there_were_no_properties():
    """Word writes `<w:rPrChange><w:rPr/></w:rPrChange>` for a run that
    had no direct formatting at all — which is the commonest case in a
    Compare, and emptying the live properties is exactly right."""
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}><w:rPr/>'
        f"</w:rPrChange></w:rPr><w:t>note</w:t></w:r></w:p>")
    out = reject(xml)
    assert "<w:rPr/>" in out or "<w:rPr></w:rPr>" in out
    assert 'w:sz' not in out


def test_a_selective_accept_by_author_now_reaches_formatting():
    """"Accept everything this author did" means their formatting too."""
    from docxkit.revisions import by_author
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        f'<w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>note</w:t></w:r></w:p>")
    assert "rPrChange" not in accept(xml, where=by_author("Reviewer"))
    assert "rPrChange" in accept(xml, where=by_author("Somebody Else"))


def test_whitespace_only_still_does_not_touch_formatting():
    """The predicate is about respacing noise. A formatting revision has
    no text at all, and bulk-accepting one is never what was meant."""
    from docxkit.revisions import whitespace_only
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        f'<w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>'
        f"<w:t>note</w:t></w:r></w:p>")
    assert "rPrChange" in accept(xml, where=whitespace_only)


# `changed_paragraphs` had 5 survivors, four of them on `old[i1 + k]`
# and `new[j1 + k]` — the same shape `tracked.untracked` had, and for
# the same reason: the fixtures above change ONE paragraph, or two at
# index 1, where `i1 | k` and `i1 ** k` agree with the sum. This is the
# verification a redline is accepted on, so which paragraph it names and
# what it quotes are the whole of it.


def test_a_block_of_paragraphs_deep_in_the_document_is_quoted_by_PAIR():
    """Three rewritten paragraphs starting at index 3. At index 0 or 1
    every bitwise spelling of `i1 + k` lands on the same entry; here they
    name the wrong before-and-after, and a reader checking a redline is
    handed a pair of sentences that were never opposite each other."""
    from docxkit.revisions import changed_paragraphs
    keep = [para(run(f"Paragraph {i} is untouched.")) for i in range(3)]
    before = document("".join([*keep, para(run("Alpha was.")),
                               para(run("Beta was.")),
                               para(run("Gamma was.")),
                               para(run("Tail."))]))
    after = document("".join([*keep, para(run("Alpha is now.")),
                              para(run("Beta is now.")),
                              para(run("Gamma is now.")),
                              para(run("Tail."))]))

    got = changed_paragraphs(before, after)

    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (3, "Alpha was.", "Alpha is now."),
        (4, "Beta was.", "Beta is now."),
        (5, "Gamma was.", "Gamma is now.")]


def test_a_paragraph_the_batch_DROPPED_deep_in_the_document():
    """The `else ""` on the other side, at an offset: three paragraphs
    become one, so two of the three entries have nothing after them —
    and each must still quote the paragraph it LOST, not its neighbour."""
    from docxkit.revisions import changed_paragraphs
    keep = [para(run(f"Paragraph {i} is untouched.")) for i in range(3)]
    before = document("".join([*keep, para(run("Alpha.")),
                               para(run("Beta.")),
                               para(run("Gamma.")),
                               para(run("Tail."))]))
    after = document("".join([*keep, para(run("All three, merged.")),
                              para(run("Tail."))]))

    got = changed_paragraphs(before, after)

    assert [(c.paragraph, c.before, c.after) for c in got] == [
        (3, "Alpha.", "All three, merged."),
        (4, "Beta.", ""),
        (5, "Gamma.", "")]


# --- what a MOVE does to the anchors inside it (DSI, 2026-08-19) --------
#
# Word writes a moved paragraph twice: the old place wrapped in
# `w:moveFrom`, the new one in `w:moveTo`. When the moved run sequence
# carries a citation anchor, the `w:bookmarkStart` sits INSIDE the
# `w:moveTo` — and rejecting the move removed that element with the
# anchor in it. 127 bookmarks in the baseline, 125 in the rejected view,
# `reject-all == baseline` passing because a bookmark carries no glyph,
# and the paper's bidirectional citation links quietly one-directional.

_WHEN = 'w:id="{i}" w:author="A" w:date="2026-08-19T00:00:00Z"'


def _moved_with_anchor() -> str:
    """A paragraph moved through Compare, its citation anchor inside the
    `w:moveTo` — which is where Word puts it."""
    old_place = (f'<w:p><w:moveFrom {_WHEN.format(i=2)}>'
                 f"<w:r><w:t>As Moran (1950) showed.</w:t></w:r>"
                 "</w:moveFrom></w:p>")
    new_place = (f'<w:p><w:moveTo {_WHEN.format(i=4)}>'
                 '<w:bookmarkStart w:id="9" w:name="Moran1950"/>'
                 "<w:r><w:t>As Moran (1950) showed.</w:t></w:r>"
                 '<w:bookmarkEnd w:id="9"/></w:moveTo></w:p>')
    return document(para(run("Before.")) + new_place
                    + para(run("Between.")) + old_place)


def test_rejecting_a_MOVE_drops_a_bookmark_on_moved_text_only():
    """Word's Reject All drops a bookmark whose whole span is the moved
    text: 15 of 15 in 6 redlines (2026-11-22, `Lee2009txt`,
    `Brown2019txt`), and the engine kept every one, so the reject gate
    passed on a back-link Word breaks (backlog S1)."""
    xml = _moved_with_anchor()

    out = reject(xml)

    assert "<w:bookmarkStart" not in out and "<w:bookmarkEnd" not in out
    assert text(out, ORIGINAL) == ["Before.", "Between.",
                                   "As Moran (1950) showed."]


def test_rejecting_a_MOVE_keeps_an_anchor_that_REACHES_outside_it():
    """The anchor is the document's, not the revision's, when it spans
    kept text too: it is lifted to where the move stood, start before
    end, and wraps what stays."""
    xml = document(
        para(run("Before.")) + f'<w:p><w:moveTo {_WHEN.format(i=4)}>'
        '<w:bookmarkStart w:id="9" w:name="Reach"/>'
        "<w:r><w:t>Moved. </w:t></w:r></w:moveTo>"
        "<w:r><w:t>Kept.</w:t></w:r>"
        '<w:bookmarkEnd w:id="9"/></w:p>'
        + para(run("Between."))
        + f'<w:p><w:moveFrom {_WHEN.format(i=2)}>'
        "<w:r><w:t>Moved. </w:t></w:r></w:moveFrom></w:p>")

    out = reject(xml)

    assert out.count('w:name="Reach"') == 1
    assert (out.index("<w:bookmarkStart") < out.index("Kept.")
            < out.index("<w:bookmarkEnd"))


def test_ACCEPTING_a_move_drops_a_bookmark_on_the_text_it_takes_away():
    """The mirror, on the `w:moveFrom` side: 10 of 10 in 6 author-tracked
    files gone from Word's Accept All (2026-11-22, `Alesina2019txt`,
    `Bradley2021txt`), all kept by the engine. One bookmark on each of
    three moved sentences, so a rule that dropped only the first, or
    only one per move, is told apart."""
    moved = ["First moved.", "Second moved.", "Third moved."]
    old = "".join(
        f'<w:p><w:moveFrom {_WHEN.format(i=10 + n)}>'
        f'<w:bookmarkStart w:id="{n}" w:name="from{n}"/>'
        f"<w:r><w:t>{s}</w:t></w:r>"
        f'<w:bookmarkEnd w:id="{n}"/></w:moveFrom></w:p>'
        for n, s in enumerate(moved))
    new = "".join(f'<w:p><w:moveTo {_WHEN.format(i=20 + n)}>'
                  f"<w:r><w:t>{s}</w:t></w:r></w:moveTo></w:p>"
                  for n, s in enumerate(moved))
    xml = document(old + para(run("Between.")) + new)

    out = accept(xml)

    assert "<w:bookmarkStart" not in out and "<w:bookmarkEnd" not in out
    assert text(out, FINAL) == ["Between.", *moved]
    assert _names(reject(xml)) == {"from0", "from1", "from2"}, \
        "rejecting keeps the text the bookmarks are on"


def test_a_SELECTIVE_reject_never_applies_a_move_so_its_bookmark_stays():
    """Under `where` a move is not applied (`accept`), so the moved text
    stays and the bookmark on it is not doomed."""
    out = reject(_moved_with_anchor(), where=lambda r: True)

    assert 'w:name="Moran1950"' in out
    assert out.count("<w:bookmarkEnd") == 1


def test_a_MOVED_paragraph_mark_between_two_moved_runs_goes_with_them():
    """Across two moved paragraphs the mark between is moved too, flagged
    `w:moveTo` in its `w:rPr`, and rejecting removes it, so nothing the
    bookmark spans survives. The same mark unflagged is the baseline's,
    and keeps it."""
    def shape(flagged: bool) -> str:
        flag = (f'<w:pPr><w:rPr><w:moveTo {_WHEN.format(i=30)}/></w:rPr>'
                "</w:pPr>" if flagged else "")
        return document(
            para(run("Before.")) + f"<w:p>{flag}"
            f'<w:moveTo {_WHEN.format(i=31)}>'
            '<w:bookmarkStart w:id="9" w:name="span"/>'
            "<w:r><w:t>One.</w:t></w:r></w:moveTo></w:p>"
            f'<w:p><w:moveTo {_WHEN.format(i=32)}>'
            "<w:r><w:t>Two.</w:t></w:r>"
            '<w:bookmarkEnd w:id="9"/></w:moveTo></w:p>'
            + para(run("After.")))

    assert 'w:name="span"' not in reject(shape(True))
    assert 'w:name="span"' in reject(shape(False))


def test_accepting_the_same_move_keeps_them_where_they_were():
    xml = _moved_with_anchor()

    out = accept(xml)

    assert out.count("<w:bookmarkStart") == 1
    assert text(out, FINAL) == ["Before.", "As Moran (1950) showed.",
                               "Between."]


def test_rejecting_an_INSERTION_drops_a_comment_inside_it_WHOLE():
    """A comment wholly inside a rejected insertion is one Word's Reject
    All deletes — range, reference and entry (backlog S2, 2026-11-02).
    What must never happen is half of it going: a `commentRangeEnd`
    without its start is a comment Word reports as damaged, which is
    what the engine left before the anchors were lifted at all."""
    xml = document(
        para(run("Kept. "),
             f'<w:ins {_WHEN.format(i=7)}>'
             '<w:commentRangeStart w:id="3"/>'
             "<w:r><w:t>added text</w:t></w:r>"
             '<w:commentRangeEnd w:id="3"/>'
             '<w:r><w:commentReference w:id="3"/></w:r>'
             "</w:ins>"))

    out = reject(xml)

    assert "added text" not in out, "the insertion goes"
    assert "comment" not in out, out
    assert "Kept." in out
    assert accept(xml).count('w:id="3"') == 3, "accepting keeps it whole"


def test_the_anchors_keep_their_ORDER_when_they_are_lifted():
    """A start still precedes its end, or the pair is worse than lost:
    Word reads a `bookmarkEnd` before its `bookmarkStart` as damage.

    The bookmarks in these three fixtures are EMPTY. One that spans
    only the inserted text goes with it on reject, as it does in Word
    (`_doomed_bookmarks`), and then there is nothing to lift; an
    empty one inside an insertion is a shape Word keeps (HPPA
    2026-10-10, `Saisana2005txt`)."""
    xml = document(
        para(f'<w:ins {_WHEN.format(i=8)}>'
             '<w:bookmarkStart w:id="1" w:name="first"/>'
             '<w:bookmarkEnd w:id="1"/>'
             "<w:r><w:t>one</w:t></w:r>"
             '<w:bookmarkStart w:id="2" w:name="second"/>'
             '<w:bookmarkEnd w:id="2"/>'
             "<w:r><w:t>two</w:t></w:r></w:ins>"))

    out = reject(xml)

    assert (out.index('w:name="first"') < out.index("<w:bookmarkEnd")
            < out.index('w:name="second"'))


def test_lifted_anchors_keep_their_sequence_MID_PARAGRAPH_too():
    """The fixtures above put the revision FIRST in its paragraph, so
    `at` is 0 and `at ^ offset` is `at + offset` for every marker — the
    reason the note below argued the `^` spelling away, and the reason
    it was wrong to. A revision with prose in front of it has `at` 1,
    and then the second marker lands at index 0: before the prose, and
    before the start it belongs after.

    Mid-paragraph is where a tracked edit usually is.
    """
    import re

    xml = document(
        para("<w:r><w:t>before </w:t></w:r>"
             + f'<w:ins {_WHEN.format(i=8)}>'
             + '<w:bookmarkStart w:id="1" w:name="first"/>'
             + '<w:bookmarkEnd w:id="1"/>'
             + "<w:r><w:t>one</w:t></w:r>"
             + '<w:bookmarkStart w:id="2" w:name="second"/>'
             + '<w:bookmarkEnd w:id="2"/>'
             + "<w:r><w:t>two</w:t></w:r></w:ins>"))

    out = reject(xml)

    order = re.findall(r"<w:bookmark(Start|End)[^>]*w:id=\"(\d)\"", out)
    assert order == [("Start", "1"), ("End", "1"),
                     ("Start", "2"), ("End", "2")], order
    assert out.index("before ") < out.index("<w:bookmarkStart")


def test_the_lifted_anchors_keep_their_WHOLE_sequence():
    """`parent.insert(at + offset, marker)`, and the fixture above
    cannot see the `-` spelling: with four markers it produces
    start1, end2, start2, end1, where the FIRST end still sits between
    the two starts and every assertion about "a start precedes an end"
    holds. Word reads that as two crossed bookmark ranges.

    So this asserts the sequence, not a relation inside it."""
    import re

    xml = document(
        para(f'<w:ins {_WHEN.format(i=8)}>'
             '<w:bookmarkStart w:id="1" w:name="first"/>'
             '<w:bookmarkEnd w:id="1"/>'
             "<w:r><w:t>one</w:t></w:r>"
             '<w:bookmarkStart w:id="2" w:name="second"/>'
             '<w:bookmarkEnd w:id="2"/>'
             "<w:r><w:t>two</w:t></w:r></w:ins>"))

    out = reject(xml)

    order = re.findall(r'<w:bookmark(Start|End) w:id="(\d)"', out)
    assert order == [("Start", "1"), ("End", "1"),
                     ("Start", "2"), ("End", "2")], order



# --- a bookmark goes with the content it spans (Word, 2026-10-12) -------
#
# Measured against Word's Accept All and Reject All on the 116 kept
# redlines on this machine: 71 bookmarks in 15 of them were in this
# engine's views and not in Word's, most of them the house `*txt`
# back-link target round a citation the batch deleted.

def _bs(i: int, name: str) -> str:
    return f'<w:bookmarkStart w:id="{i}" w:name="{name}"/>'


def _be(i: int) -> str:
    return f'<w:bookmarkEnd w:id="{i}"/>'


def _del_by(author: str, rid: int, inner: str) -> str:
    return (f'<w:del w:id="{rid}" w:author="{author}" '
            f'w:date="2026-10-12T00:00:00Z">{inner}</w:del>')


def _bookmark_shapes() -> str:
    """Seven bookmarks, one shape each, every one met in a real redline."""
    deleted = "<w:r><w:delText>{}</w:delText></w:r>"
    field = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             '<w:r><w:instrText>HYPERLINK \\l "Ref5" \\h</w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             + dele("Olshansky et al. 2006", rid=95)
             + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    return document(
        # the start before the deletion and the end after it (`Figure3txt`)
        para(run("Kept "), _bs(1, "around_a_cut"), dele("cut one"), _be(1),
             run(" text."))
        # inside the deletion itself, the commonest shape
        + para(run("Kept. "), _del_by("Revision", 93,
                                      _bs(2, "inside_a_cut")
                                      + deleted.format("cut two") + _be(2)))
        # two deletions, nothing between them that stays
        + para(_bs(3, "across_two_cuts"), dele("a", rid=96),
               dele("b", rid=97), _be(3), run(" tail."))
        # some of it stays
        + para(_bs(4, "partly_cut"), run("stays "), dele("goes", rid=98),
               _be(4))
        # round a field whose code stays and whose result is deleted
        + para(_bs(5, "round_a_field"), field, _be(5))
        # EMPTY, inside a deletion (`Findsent2011txt`)
        + para(run("Kept. "), _del_by("Revision", 99,
                                      deleted.format("x") + _bs(6, "empty")
                                      + _be(6)))
        # round an insertion: the mirror image, for reject
        + para(run("Kept "), _bs(7, "round_an_insertion"),
               ins("new words", rid=100), _be(7)))


def _names(xml: str) -> set[str]:
    import re

    return set(re.findall(r'w:bookmarkStart[^>]*w:name="([^"]+)"', xml))


def test_ACCEPTING_drops_a_bookmark_whose_content_was_all_deleted():
    """Three shapes go and four stay, as they do in Word. Before
    2026-10-12 all seven stayed, so the accepted view claimed back-link
    targets the author's accepted file does not have."""
    out = accept(_bookmark_shapes())

    assert _names(out) == {"partly_cut", "round_a_field", "empty",
                           "round_an_insertion"}
    # a start without its end, or the reverse, is a damaged bookmark
    assert out.count("<w:bookmarkStart") == out.count("<w:bookmarkEnd") == 4


def test_REJECTING_drops_a_bookmark_whose_content_was_all_inserted():
    out = reject(_bookmark_shapes())

    assert _names(out) == {"around_a_cut", "inside_a_cut",
                           "across_two_cuts", "partly_cut", "round_a_field",
                           "empty"}
    assert out.count("<w:bookmarkStart") == out.count("<w:bookmarkEnd") == 6


def test_a_SELECTIVE_accept_drops_only_the_bookmark_in_the_chosen_deletion():
    """Under a predicate a deletion left pending keeps its text, so the
    bookmark round it has content that stays."""
    from docxkit.revisions import by_author

    deleted = "<w:r><w:delText>{}</w:delText></w:r>"
    xml = document(
        para(run("One. "), _del_by("A", 1, _bs(1, "by_A")
                                   + deleted.format("first") + _be(1)))
        + para(run("Two. "), _del_by("B", 2, _bs(2, "by_B")
                                     + deleted.format("second") + _be(2)))
        + para(run("Three. "), _del_by("A", 3, _bs(3, "by_A_too")
                                       + deleted.format("third") + _be(3))))

    out = accept(xml, where=by_author("A"))

    assert _names(out) == {"by_B"}


def test_a_deleted_PARAGRAPH_MARK_is_not_content_a_bookmark_spans():
    """The mark's `w:del` sits in `w:rPr`; the text round it stays, and
    so does the bookmark."""
    xml = document(
        '<w:p><w:pPr><w:rPr><w:del w:id="5" w:author="R" '
        'w:date="2026-10-12T00:00:00Z"/></w:rPr></w:pPr>'
        + _bs(1, "kept_text") + run("merged into the next") + _be(1)
        + "</w:p>" + para(run("Next.")))

    assert _names(accept(xml)) == {"kept_text"}


# --- what SURVIVES between a bookmark's ends (review 2026-10-14, #11) ---
#
# The rule above counted only text-like run children as content, so a
# bookmark whose one surviving piece was a paragraph mark, a cell end or
# a hyphen read as all-deleted and was dropped, which Word does not do.

def _mark(flag: str = "", rid: int = 50) -> str:
    """A paragraph's opening, its mark flagged `flag` (``del``/``ins``)."""
    if not flag:
        return '<w:p w14:paraId="11111111" w14:textId="11111111">'
    return (f'<w:p w14:paraId="11111111" w14:textId="11111111"><w:pPr>'
            f'<w:rPr><w:{flag} w:id="{rid}" w:author="Revision" '
            f'w:date="2026-10-14T00:00:00Z"/></w:rPr></w:pPr>')


def test_a_PARAGRAPH_MARK_that_stays_keeps_a_bookmark_across_two_cuts():
    """`[start][del A] ¶ [del B][end]`: the mark between the cuts stays,
    so the bookmark spans surviving content."""
    xml = document(_mark() + run("Kept. ") + _bs(1, "across_a_mark")
                   + dele("A", rid=60) + "</w:p>"
                   + para(dele("B", rid=61), _be(1), run(" tail.")))

    assert _names(accept(xml)) == {"across_a_mark"}


def test_an_INSERTED_mark_between_two_insertions_goes_on_reject():
    """The mirror: rejecting removes the inserted mark with the words, so
    nothing between the ends survives and the bookmark goes; with the
    mark the baseline's, it stays."""
    def shape(flag: str) -> str:
        return document(_mark(flag) + run("Kept ") + _bs(1, "round")
                        + ins("A", rid=60) + "</w:p>"
                        + para(ins("B", rid=61), _be(1), run(" tail.")))

    assert _names(reject(shape("ins"))) == set()
    assert _names(reject(shape(""))) == {"round"}


def test_a_DELETED_mark_between_two_cuts_still_dooms_the_bookmark():
    xml = document(_mark("del") + run("Kept. ") + _bs(1, "all_gone")
                   + dele("A", rid=60) + "</w:p>"
                   + para(dele("B", rid=61), _be(1), run(" tail.")))

    assert _names(accept(xml)) == set()


def test_a_SELECTIVE_accept_that_leaves_the_mark_pending_keeps_the_bookmark():
    """`where` approves the two deletions and not the mark, which stays
    in the document between them."""
    xml = document(_mark("del") + run("Kept. ") + _bs(1, "mark_pending")
                   + dele("A", rid=60) + "</w:p>"
                   + para(dele("B", rid=61), _be(1), run(" tail.")))

    out = accept(xml, where=lambda r: r.kind == "del")

    assert _names(out) == {"mark_pending"}


def test_a_CELL_END_between_two_cuts_keeps_the_bookmark():
    cell = "<w:tc><w:tcPr/>{}</w:tc>"
    xml = document(
        "<w:tbl><w:tr>"
        + cell.format(para(run("x "), _bs(1, "across_cells"),
                           dele("A", rid=60)))
        + cell.format(para(dele("B", rid=61), _be(1), run(" y")))
        + "</w:tr></w:tbl>" + para(run("After.")))

    assert _names(accept(xml)) == {"across_cells"}


@pytest.mark.parametrize("child", [
    "<w:noBreakHyphen/>", "<w:softHyphen/>", '<w:ptab w:relativeTo="margin" '
    'w:alignment="right" w:leader="none"/>', "<w:pgNum/>",
    "<w:footnoteRef/>", "<w:endnoteRef/>", "<w:tab/>"])
def test_a_PRINTED_run_child_that_stays_keeps_the_bookmark(child):
    xml = document(para(run("Kept "), _bs(1, "printed"), dele("A", rid=60),
                        f"<w:r>{child}</w:r>", dele("B", rid=61), _be(1),
                        run(" tail.")))

    assert _names(accept(xml)) == {"printed"}


def test_a_paragraphs_TAB_STOPS_are_not_content_a_bookmark_spans():
    """`w:tabs/w:tab` defines a stop and prints nothing; read as the run
    child it is spelled like, it kept a bookmark round nothing but a
    deletion."""
    xml = document(
        _bs(1, "over_stops")
        + '<w:p w14:paraId="11111111"><w:pPr><w:tabs>'
        '<w:tab w:val="left" w:pos="720"/></w:tabs></w:pPr>'
        + dele("A", rid=60) + _be(1) + run(" tail.") + "</w:p>")

    assert _names(accept(xml)) == set()


def test_TWO_equations_touched_by_one_pass_are_both_pruned():
    """`not any(om is seen for seen in touched)` — the list of equations
    a removal reached into, collected before the elements leave the
    tree. Read as `is not`, the test becomes "every equation seen so far
    IS this one", which is true only while the list is empty: the first
    equation is collected and no other ever is.

    A paper with two display equations in one round is ordinary, and the
    second would keep the empty fraction box this prune exists to
    remove."""
    out = accept(document(
        "<w:p><m:oMath>"
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>"
        "</m:oMath></w:p>"
        "<w:p><m:oMath>"
        f"<m:f><m:num>{_del(3, _mr('c'))}</m:num>"
        f"<m:den>{_del(4, _mr('d'))}</m:den></m:f>"
        "</m:oMath></w:p>"))

    assert "<m:f>" not in out and "<m:num" not in out, out


def test_a_view_name_BUILT_at_runtime_is_still_the_view():
    """`view == FINAL`, and `is` is the mutant that hides behind every
    test in this file: they all pass the module's own constant.

    No caller outside this module does. `docxkit text --tracked final`
    hands over a string argparse built from argv, a paper.toml hands
    over one tomllib built, a JSON report one json built — and none of
    them is the constant's object, however equal. Under `is` the CLI's
    own documented flag raises "view must be 'final' or 'original'".
    """
    from docxkit.revisions import view_transform

    built = "".join(["fi", "nal"])          # what argparse would hand over
    other = "".join(["origi", "nal"])
    assert (built, other) == (FINAL, ORIGINAL)
    assert built is not FINAL and other is not ORIGINAL

    assert view_transform(built) is accept
    assert view_transform(other) is reject
    assert text(_redline(), built) == text(_redline(), FINAL)
    assert text(_redline(), other) == text(_redline(), ORIGINAL)


def test_a_whole_DOCUMENT_comes_back_as_a_whole_document():
    """`_parse` says whether it had to wrap a fragment, and `_serialize`
    reads that flag to decide between "print the root" and "print the
    root's children". Told the wrong way round for a real document, the
    result is its BODY with the `w:document` element and every namespace
    declaration stripped off — which `write_docx` refuses and Word calls
    corrupt, but only once it reaches a package.

    Every other test here reads the text back out, where the wrapper is
    invisible."""
    out = accept(_redline())

    assert out.lstrip().startswith("<w:document")
    assert out.rstrip().endswith("</w:document>")
    assert "xmlns:w=" in out


def test_spans_finds_a_revision_that_opens_the_FRAGMENT():
    """`pos = 0`. `spans` is given a paragraph as often as a document —
    `comments.annotate` walks paragraph by paragraph — and a revision
    that starts at offset 0 is the ordinary shape of one: `<w:ins>` is
    the first thing in the string.

    Starting the scan at 1 finds every later revision and silently
    drops that one, which is an anchor nobody comments."""
    fragment = ('<w:ins w:id="1" w:author="A" w:date="d">'
                "<w:r><w:t>opening</w:t></w:r></w:ins>"
                '<w:ins w:id="2" w:author="A" w:date="d">'
                "<w:r><w:t>second</w:t></w:r></w:ins>")

    found = spans(fragment)

    assert len(found) == 2
    assert found[0][0] == 0, found


def test_the_text_view_is_CACHED_between_identical_calls():
    """`@lru_cache(maxsize=8)`. The walk costs ~7ms per call over a
    real manuscript and the audits ask for the same view of the same
    document several times in a row; the simulation underneath it is
    ~50ms. Removing the decorator changes no answer, which is why
    nothing caught it — this asserts the cache is there and that the
    public function hands out a COPY, so a caller mutating its result
    cannot poison it."""
    from docxkit.revisions import _text_cached

    _text_cached.cache_clear()
    xml = _redline()

    first = text(xml, FINAL)
    second = text(xml, FINAL)

    assert _text_cached.cache_info().hits >= 1
    assert first == second and first is not second
    first.append("mutated by the caller")
    assert text(xml, FINAL) == second


# --- what is left in revisions.py, and why ------------------------------
#
# `if m.group(2) == "/"` in `spans` -> `>=`. The group is the
# self-closing slash or the empty string, and "" is the only string that
# sorts below "/", so the two spellings agree on both.
#
# `if mode == FINAL` in `_apply_property_changes` -> `<=`, and
# `if side == "first"` -> `is` / `<=`. Both compare against a value from
# a fixed set — final/original, first/last — and over those the
# orderings and the identities cannot disagree with equality. `side`
# comes from a module-level table of literals, so `is` holds too.
#
# `c.tag.rsplit("}", 1)[-1]` -> `[1]`, `[+1]`, and the maxsplit -> 2.
# Every element here is namespaced, so the split gives exactly two parts
# and the last is the second.
#
# `whitespace_only`'s two comparisons -> `>`, `is not`, `<=`. The
# empty string is the only one that sorts at or below `""`, and the only
# one that is `""`, so every spelling of "has text" and "is all spaces"
# agrees on every string.
#
# `if el is om or el.getparent() is None` in `_prune_math` -> `and`.
# The first term skips the equation ROOT, which is handled after the
# loop; the second skips an element already detached. `oMath` is not in
# MATH_OBJECTS, so processing the root does nothing, and the iteration
# is materialised before any removal, so nothing in it is detached —
# the guard cannot be observed from either side.
#
# `if mode == ORIGINAL` in `_simulate_where` -> `is` is no longer argued:
# `test_a_view_name_BUILT_at_runtime_is_simulated_under_that_NAME` kills
# it (2026-09-16) by clearing the view caches first. The argument once
# written here was wrong on its facts — `visible_text` does NOT read
# `w:delText`, so a restored deletion left in one is text no view shows.
# `view_transform`'s two comparisons are tested too, because their answer
# is the transform itself.


def test_an_insertion_of_SEVERAL_runs_unwraps_them_in_order():
    """`at += 1` — the cursor that walks the wrapper's children into the
    place the wrapper stood. Word writes one `w:ins` around several runs
    whenever the inserted text changes formatting mid-phrase (a citation
    in italics, a superscript marker), so a multi-run insertion is the
    ordinary shape, not an exotic one.

    Stepping by two interleaves them with whatever follows: the words
    are all present, the paragraph reads as a different sentence, and no
    count moves.

    THREE runs, because two cannot see it: the wrapper shifts right by
    one on every insertion, so a step of two lands exactly where the
    wrapper now stands and the second child still ends up in the right
    place. The third is the one that overshoots the tail."""
    xml = document(para(run("head "),
                        '<w:ins w:id="1" w:author="A" w:date="d">'
                        + run("one ") + run("two ") + run("three ")
                        + "</w:ins>",
                        run("tail")))

    assert text(accept(xml)) == ["head one two three tail"]


def test_a_MOVED_block_is_reported_off_the_unjunked_alignment():
    """`autojunk=False`. difflib treats an element appearing in more
    than 1% of a 200-element sequence as junk and refuses to seed a
    match on it — and a manuscript is exactly that: two hundred
    paragraphs in which "" and a repeated section line occur dozens of
    times.

    Three shapes were tried before this one and every one of them came
    out the same either way, because `find_longest_match` extends a
    match across popular elements once it has an anchor. A MOVED block
    is where the flag bites: the alignment junking chooses reports the
    deletion three paragraphs further down, and the paragraph number is
    the whole content of the report — it is what a person opens the
    document at."""
    from docxkit.revisions import changed_paragraphs

    def sec(i: int) -> list[str]:
        return [f"Section {i}", "", "Text of the section.", ""]

    def doc(texts: list[str]) -> str:
        return document("".join(para(run(t)) if t else para("")
                                for t in texts))

    before = [x for i in range(60) for x in sec(i)]
    after = before[8:16] + before[:8] + before[16:]
    assert len(before) >= 200, "under 200 difflib does not junk at all"

    got = changed_paragraphs(doc(before), doc(after))

    assert [c.paragraph for c in got] == list(range(8)) + list(range(5, 13))
    assert got[-1].before == "Section 3" and got[-1].after == ""


def test_a_SECOND_deleted_paragraph_mark_merges_too():
    """The `continue` after `_merge_into_next`. Two paragraph marks
    deleted in a row is what a Compare produces when an author joins
    three paragraphs into one, and `break` there merges the first pair
    and leaves the rest — an accepted document with a `w:del` still in
    it, which is the shape the comment beside that branch describes:

        an accepted document kept one `w:ins` per inserted paragraph
        mark and still reported those as revisions.
    """
    from docxkit.revisions import accept, counts

    def mark_del(text: str, rid: int) -> str:
        return (f'<w:p><w:pPr><w:rPr><w:del w:id="{rid}" w:author="A" '
                f'w:date="2026-08-07T00:00:00Z"/></w:rPr></w:pPr>'
                f"<w:r><w:t>{text}</w:t></w:r></w:p>")

    out = accept(document(mark_del("First", 1) + mark_del("Second", 2)
                          + para(run("Third"))))

    assert out.count("<w:p>") + out.count("<w:p ") == 1, "all three joined"
    assert counts(out) == (0, 0)


def test_a_row_that_GOES_does_not_end_the_walk_over_the_others():
    """The `continue` after `_drop_row`. A table can hold both kinds of
    flagged row at once — a redline that replaces one row with another
    is two flags in one table — and `break` there leaves every row after
    the dropped one carrying its own mark. The document then opens as
    accepted and still reports revisions, which is the shape the
    paragraph-mark half of this function already learned:

        an accepted document kept one `w:ins` per inserted paragraph
        mark and still reported those as revisions.
    """
    from docxkit.revisions import accept, counts
    tbl = ("<w:tbl><w:tblPr/><w:tblGrid/>"
           + _row(_cell("the old row"), "del")
           + _row(_cell("the new row"), "ins")
           + "</w:tbl>")

    out = accept(document(tbl))

    assert out.count("<w:tr>") == 1
    assert "the old row" not in out and "the new row" in out
    assert counts(out) == (0, 0), "the surviving row keeps no flag"


def test_the_parent_helper_names_a_ROOT_instead_of_crashing_on_None():
    """`getparent()` is `_Element | None`, and fifteen sites in this
    module used the value unchecked while the annotations were `Any`
    — one of them (`_drop_row`) checked it AFTER. They go through
    `_parent` now, which says what happened rather than raising
    AttributeError on None a line later."""
    from lxml import etree

    from docxkit.errors import DocxKitError
    from docxkit.revisions import _parent

    child = etree.fromstring("<a><b/></a>")[0]
    assert _parent(child).tag == "a"
    with pytest.raises(DocxKitError, match="b has no parent"):
        _parent(etree.fromstring("<b/>"))


# --- what the run of 2026-08-20 left in `revisions` --------------------
#
# 28 real survivors, five of them the tests above. The rest are argued,
# each checked with `kill_check`, and several were already argued in the
# note further up — repeated here only where the spelling was new:
#
# * the two `continue`s in `_simulate_where`'s move arms. The condition
#   is `where is not None and tag in ("moveFrom", "moveTo")` — it tests
#   the LOOP VARIABLE of the loop above, not the element — so once it is
#   true it is true for every element of that tag, and `break` skips
#   nothing that `continue` would have processed. The other three
#   `continue`s in that function ARE killable, and now are.
# * `_lift_anchors`' `parent.insert(at + offset, marker)` as `^` — THIS
#   ARGUMENT WAS WRONG, and the test above is what it should have been
#   (2026-08-21). It said a second marker on one element puts the pair
#   in separate parents; the fixture two functions up has four markers
#   on one element and always did. What actually let the mutant live is
#   that every fixture put the revision FIRST in its paragraph, so `at`
#   was 0 and `at ^ offset` is `at + offset` for every offset. With
#   prose in front — where a tracked edit usually is — the second marker
#   lands at index 0, ahead of the prose and ahead of its own start.
# * `spans`' `pos = 0` as `-1`: SRE clamps a negative search position.
# * `autojunk=False` in `changed_paragraphs` is pinned above, and it
#   took four fixtures to find one that could tell the two apart: a
#   blank-heavy manuscript, a repeated head, and a document whose only
#   common elements are popular ones all diff identically, because
#   `find_longest_match` extends a match across popular elements once
#   it has an anchor. A MOVED block has no anchor to extend from.


# --- the rest of that list, argued 2026-08-20 --------------------------
#
# * `_prune_math`'s second `continue` — the one under `el is om or
#   el.getparent() is None` — as `break`. The walk is
#   `reversed(list(om.iter()))`, and `iter()` yields the element itself
#   FIRST, so `om` is the LAST thing the reversed walk reaches: a break
#   there skips nothing. Its neighbour — the `continue` over an equation
#   whose parent is already gone — was left unargued for want of a
#   fixture; traced 2026-08-21, and there is no fixture to want. The
#   only removals in this function are of `MATH_OBJECTS` (which does
#   NOT include `oMath`) and of a glyph-less equation from its own
#   parent, and `_simulate_where` de-duplicates `touched` by identity —
#   so nothing here can detach an equation that `maths` still holds.
#   The guard is defensive: it costs a line and it is the difference
#   between a `continue` and an AttributeError on `None.remove` if a
#   later caller builds that list differently.
# * `_apply_property_changes`' `c.tag.rsplit("}", 1)[-1]` as `[1]`:
#   every element in a WordprocessingML part is namespaced, so the
#   split gives exactly two pieces.
# * its `side == "first"` as `<=` and as `is`. The two values are
#   "first" and "last", written as literals in this module — the same
#   objects the comparison sees — and "first" sorts below "last", so
#   the ordering reading agrees over the pair.
# * the four `@lru_cache` mutants: the cached functions build a value
#   from their argument and hold no state, so the size is a speed
#   choice and the decorator itself is one too.


# --- the whole sweep of 2026-09-15 ------------------------------------
#
# 156 real survivors, and 112 of them in the functions that apply CELL
# revisions and in `rows_in_view`. Their tests live in
# `test_cell_revisions.py` and the table suites, which are not this
# module's harness, so the sweep measured them against a suite that
# never accepted a deleted column or asked which rows a view keeps. The
# tests below hold them from here; the spellings no input can tell apart
# are argued as claims instead.

_CELL_WHEN = 'w:author="A" w:date="2026-09-02T00:00:00Z"'


def _tc(text: str, *, flag: str = "", span: str | None = None,
        props: str = "") -> str:
    """One `w:tc` as Compare writes a revised cell: `flag` is `cellDel`
    or `cellIns`, with the content inside the matching `w:del`/`w:ins`.
    `span` is the raw `w:gridSpan` value, written verbatim so that a
    malformed one can be, and `props` any further `w:tcPr` content."""
    grid = f'<w:gridSpan w:val="{span}"/>' if span is not None else ""
    mark = f'<w:{flag} w:id="56" {_CELL_WHEN}/>' if flag else ""
    if flag == "cellDel":
        body = (f'<w:del w:id="57" {_CELL_WHEN}><w:r>'
                f"<w:delText>{text}</w:delText></w:r></w:del>")
    elif flag == "cellIns":
        body = f'<w:ins w:id="57" {_CELL_WHEN}>{run(text)}</w:ins>'
    else:
        body = run(text)
    return (f"<w:tc><w:tcPr>{grid}{mark}{props}</w:tcPr>"
            f"<w:p>{body}</w:p></w:tc>")


def _widths_table(rows: list[list[str]], widths: tuple[int, ...]) -> str:
    """A table whose grid columns are each a DIFFERENT width, so which
    column went can be read off the grid and not only how many."""
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    return (f"<w:tbl><w:tblPr/><w:tblGrid>{grid}</w:tblGrid>"
            + "".join(f"<w:tr>{''.join(r)}</w:tr>" for r in rows)
            + "</w:tbl>")


def _grid_widths(xml: str) -> list[int]:
    import re

    return [int(w) for w in re.findall(r'<w:gridCol w:w="(\d+)"/>', xml)]


@pytest.mark.parametrize(("widths", "doomed", "nrows", "left"), [
    ((100, 200, 300), 2, 2, [100, 200]),
    ((100, 200, 300, 400), 1, 3, [100, 300, 400]),
    ((100, 200), 0, 1, [200]),
], ids=["last-of-three", "second-of-four", "first-in-one-row"])
def test_a_deleted_COLUMN_takes_THAT_column_out_of_the_grid(
        widths, doomed, nrows, left):
    """A column deletion is found by walking each row from `at = 0` and
    collecting `range(at, at + span)` for every deleted cell, and most
    ways of getting that arithmetic wrong still remove ONE grid entry:
    starting the walk at -1 removes the column before the deleted one.
    So every grid column here has its own width, and the assertion
    names the ones that are left.

    Three positions, because the wrong spellings each hide at one. At an
    even column `at | span` and `at ^ span` are the sum, at column 1
    `at << span` is, and only column 0 exposes that last one here. The
    ONE-row table is there for `doomed[0]`: read as `doomed[1]`, it
    raises when there is no second row."""
    rows = [[_tc(f"r{r}c{c}", flag="cellDel" if c == doomed else "")
             for c in range(len(widths))] for r in range(nrows)]

    out = accept(document(_widths_table(rows, widths)))

    assert _grid_widths(out) == left
    assert out.count("<w:tc>") == nrows * (len(widths) - 1)
    assert "<w:cellDel" not in out


@pytest.mark.parametrize("span", [None, "1", "0", "-2", "", "two"],
                         ids=["absent", "one", "zero", "negative", "empty",
                              "not-a-number"])
def test_a_cell_SPANNING_one_column_in_any_spelling_counts_as_one(span):
    """`_grid_span` is how a column deletion learns WHERE each cell
    sits, and nothing in this harness had a `w:gridSpan` in it. Each
    spelling of "one column" goes through a different line: no element
    returns 1 early, a number is clamped to at least 1, and a value
    `int()` refuses is caught and read as 1. Get any of them wrong and
    the first cell's width shifts the deleted cell along the grid, so
    the wrong grid entry goes, or none does.

    Word writes no `w:gridSpan` for a single column; a table that has
    been through another tool can carry any of these."""
    rows = [[_tc("a", span=span), _tc("b"), _tc("c", flag="cellDel")]
            for _ in range(2)]

    out = accept(document(_widths_table(rows, (100, 200, 300))))

    assert _grid_widths(out) == [100, 200]


def _regridded(was: tuple[int, ...]) -> str:
    """`_widths_table`'s grid carrying a `w:tblGridChange` that records
    `was` — the form a tracked column writes (Word's measured one)."""
    old = "".join(f'<w:gridCol w:w="{w}"/>' for w in was)
    return (f'<w:tblGridChange w:id="58"><w:tblGrid>{old}</w:tblGrid>'
            "</w:tblGridChange></w:tblGrid>")


@pytest.mark.parametrize(("at", "view", "left"), [
    (0, reject, [100, 200]),
    (1, reject, [100, 200]),
    (2, reject, [100, 200]),
    (0, accept, [50, 75, 175]),
], ids=["first", "middle", "last", "accepted"])
def test_an_inserted_COLUMN_with_a_GRID_CHANGE_is_trimmed_ONCE(at, view,
                                                              left):
    """A `w:tblGridChange` already says the grid of each view: the old
    one restored on a reject, the new one kept on an accept. The cell
    pass trimmed the grid again for the cells it took out, so a column
    inserted FIRST rejected to a one-column grid under a two-column
    table. At the end of the row the doomed index lay past the restored
    grid and nothing went: the LFP_Inflows ninth column (2026-12-04)
    measured right in docxkit and Word alike and hid this."""
    new = [50, 75, 175]
    rows = [[_tc(f"r{r}c{c}", flag="cellIns" if c == at else "")
             for c in range(3)] for r in range(2)]
    table = _widths_table(rows, tuple(new)).replace(
        "</w:tblGrid>", _regridded((100, 200)), 1)

    out = view(document(table))

    assert _grid_widths(out) == left
    assert "tblGridChange" not in out
    assert out.count("<w:tc>") == 2 * (3 if view is accept else 2)


def test_a_deleted_COLUMN_with_a_GRID_CHANGE_accepts_to_the_new_grid():
    """The accept side of the same rule: the new grid already lacks the
    deleted column, so taking it out of the grid again left one too few."""
    rows = [[_tc(f"r{r}c{c}", flag="cellDel" if c == 0 else "")
             for c in range(3)] for r in range(2)]
    table = _widths_table(rows, (150, 150)).replace(
        "</w:tblGrid>", _regridded((100, 100, 100)), 1)

    assert _grid_widths(accept(document(table))) == [150, 150]
    assert _grid_widths(reject(document(table))) == [100, 100, 100]


def _wtc(text: str, width: int | str, *, flag: str = "",
         unit: str = "dxa") -> str:
    """A cell `width` wide in `unit`, `flag` as in `_tc`."""
    tcw = f'<w:tcW w:w="{width}" w:type="{unit}"/>'
    return _tc(text, flag=flag).replace("<w:tcPr>", f"<w:tcPr>{tcw}", 1)


def _cell_widths(xml: str) -> list[list[int]]:
    import re

    return [[int(w) for w in re.findall(r'<w:tcW w:w="(\d+)"', r)]
            for r in re.findall(r"<w:tr>.*?</w:tr>", xml, re.DOTALL)]


@pytest.mark.parametrize(("at", "cells", "grid"), [
    (2, [3000, 6360], [3000, 6360]),
    (1, [6360, 3000], [6360, 3000]),
    (0, [6360, 3000], [6360, 3000]),
], ids=["last-to-left", "middle-to-left", "first-to-right"])
def test_a_rejected_INSERTED_cell_leaves_its_width_to_its_neighbour(
        at, cells, grid):
    """Word, measured 2026-12-08: Reject All of an inserted cell hands
    its width to the cell on its left, to the one on its right when it
    was first (3000 | 3000 | 3360 -> 3000 | 6360). The simulator dropped
    the cell and left the neighbour narrow, so a column inserted at a
    neighbour's expense rejected to a narrower table than Word's."""
    widths = [3000, 3000, 3000]
    widths[at] = 3360
    rows = [[_wtc(f"r{r}c{c}", w, flag="cellIns" if c == at else "")
             for c, w in enumerate(widths)] for r in range(2)]

    out = reject(document(_widths_table(rows, tuple(widths))))

    assert _cell_widths(out) == [cells, cells]
    assert _grid_widths(out) == grid


def test_two_ADJACENT_inserted_cells_both_reach_the_first_cell_that_stays():
    rows = [[_wtc("a", 100, flag="cellIns"), _wtc("b", 200, flag="cellIns"),
             _wtc("c", 300)]]

    out = reject(document(_widths_table(rows, (100, 200, 300))))

    assert _cell_widths(out) == [[600]]
    assert _grid_widths(out) == [600]


def test_a_PERCENTAGE_width_is_not_added_to_a_width_in_twips():
    """Nothing to add up: the cell goes, the neighbour keeps its width."""
    rows = [[_wtc("a", 3000), _wtc("b", 2500, flag="cellIns", unit="pct")]]

    out = reject(document(_widths_table(rows, (3000, 3000))))

    assert _cell_widths(out) == [[3000]]


def test_an_ACCEPTED_insertion_and_a_REJECTED_deletion_move_no_width():
    """Only a cell that GOES leaves its width: on these sides every cell
    stays, so the widths read as written."""
    ins = [[_wtc("a", 3000), _wtc("b", 2000, flag="cellIns")]]
    dele = [[_wtc("a", 3000), _wtc("b", 2000, flag="cellDel")]]

    assert _cell_widths(accept(document(_widths_table(ins, (3000, 2000))))
                        ) == [[3000, 2000]]
    assert _cell_widths(reject(document(_widths_table(dele, (3000, 2000))))
                        ) == [[3000, 2000]]


def test_an_ACCEPTED_deletion_still_only_drops_its_grid_column():
    """Word's accept of a deleted cell is not measured: no width moves."""
    rows = [[_wtc("a", 3000), _wtc("b", 2000, flag="cellDel")]]

    out = accept(document(_widths_table(rows, (3000, 2000))))

    assert _cell_widths(out) == [[3000]]
    assert _grid_widths(out) == [3000]


def _rows_fragment() -> str:
    """A table as `_table_core` hands one over — a FRAGMENT sliced out of
    the part — holding a plain row, a deleted row and an inserted one."""
    return ("<w:tbl><w:tblPr/><w:tblGrid/>"
            + _row(_cell("plain")) + _row(_cell("deleted"), "del")
            + _row(_cell("inserted"), "ins") + "</w:tbl>")


@pytest.mark.parametrize(("view", "shown"), [
    (FINAL, [True, False, True]),
    (ORIGINAL, [True, True, False]),
    ("".join(["fi", "nal"]), [True, False, True]),
], ids=["final", "original", "final-built-at-runtime"])
def test_rows_in_view_says_which_of_a_FRAGMENTs_rows_each_view_keeps(
        view, shown):
    """`rows_in_view` is how `reorder_rows` pairs a table's raw rows with
    the rows a view reads, and nothing in this harness called it. Every
    line of it is the answer: which flag makes a row vanish from which
    view, whether the string is a fragment to look inside or the table
    itself, and the per-row test. Swap the views and a sort pairs the
    visible rows with the wrong raw ones; lose the fragment and every
    table reads as having no rows at all.

    A fragment, because that is what the one caller passes, and a view
    name built at runtime, because the CLI's is: `view is FINAL` holds
    for the constant and for nothing argparse hands over."""
    from docxkit.revisions import rows_in_view

    assert rows_in_view(_rows_fragment(), view) == shown


@pytest.mark.parametrize("name", ["Original", "No Markup", "Final"])
def test_a_view_name_that_only_SORTS_beside_a_real_one_is_refused(name):
    """`view == FINAL` and `view == ORIGINAL`, read as `<=`. Word's
    Review menu names its views "No Markup" and "Original", and older
    versions "Final" — capitalised, and a capital sorts before every
    lower-case letter. Under either spelling each of these is answered
    with a transform instead of refused, and a caller who copied the
    name from Word gets a view it did not ask for. The refusal above
    used "sideways", which sorts after both names and cannot see it."""
    from docxkit.revisions import view_transform

    with pytest.raises(ValueError, match="view must be"):
        view_transform(name)


def _uncached() -> None:
    from docxkit.revisions import _simulate_clean, _text_cached

    _text_cached.cache_clear()
    _simulate_clean.cache_clear()


#: A cell whose formatting record's OLD properties carry a cell deletion
#: the live ones do not: accepting the record keeps the cell, and
#: restoring the old properties deletes it.
_RESTYLED_CELL = document(_widths_table([[
    _tc("kept"),
    _tc("restyled", props=(f"<w:tcPrChange {D}><w:tcPr>"
                           f'<w:cellDel w:id="58" {_CELL_WHEN}/>'
                           "</w:tcPr></w:tcPrChange>"))]], (100, 200)))


@pytest.mark.parametrize(("xml", "parts", "want"), [
    (_redline(), ["fi", "nal"],
     ["The estimate identifies the effect.", "Unchanged paragraph."]),
    (_redline(), ["origi", "nal"],
     ["The estimate recovers the effect.", "Unchanged paragraph."]),
    (_RESTYLED_CELL, ["fi", "nal"], ["kept", "restyled"]),
], ids=["final", "original", "final-over-a-formatting-record"])
def test_a_view_name_BUILT_at_runtime_is_simulated_under_that_NAME(
        xml, parts, want):
    """The runtime-name test above is answered from the CACHES. `text`
    and the simulation under it are both `lru_cache`d, keyed by value,
    and the tests before it had already asked for both views of the same
    redline with the module's own constants — so the built name never
    reached `mode == FINAL`, `mode == ORIGINAL` or the formatting pass,
    and each of them read as `is` survived it.

    Cleared first, each gets something wrong that a reader sees. `is
    FINAL` shows the final view the original side; `is ORIGINAL` leaves
    the restored deletion in `w:delText`, which no view reads as text;
    and the formatting pass REJECTS a record the final view accepts —
    here one whose old properties deleted the cell."""
    _uncached()
    view = "".join(parts)
    assert view is not FINAL and view is not ORIGINAL

    assert text(xml, view) == want


def test_an_EMPTY_math_text_beside_a_glyph_is_no_glyph_rather_than_None():
    """`_glyphs` reads `if (text := t.text)`, and lxml gives None, not
    "", for a self-closing `<m:t/>`. The empty text is skipped for the
    glyph it does not carry — it was `t.text or ""` until 2026-09-16,
    where an `and` in place of the `or` put the None into the join and
    raised TypeError on any equation a deletion reached into that held
    one. The empty text sits beside a glyph in the same math run, so
    that the run carrying it is not itself pruned."""
    out = accept(_math_doc(
        "<m:r><m:t>x</m:t><m:t/></m:r>",
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>"))

    assert "<m:f>" not in out, "the emptied fraction is pruned"
    assert "<m:r><m:t>x</m:t><m:t/></m:r>" in out


def test_an_element_in_NO_NAMESPACE_does_not_stop_a_formatting_reject():
    """`c.tag.rsplit("}", 1)[-1]`, read as `[1]`: the same for every
    namespaced tag, which always splits into two pieces, and an
    IndexError for a tag with no namespace at all — which is what lxml
    gives an element a script appended without one. The carry filter
    runs over every child of the live properties, so one such element
    beside a formatting record made the whole reject raise."""
    xml = document(
        f'<w:p><w:pPr><w:jc w:val="center"/><keepTogether/>'
        f'<w:pPrChange {D}><w:pPr><w:jc w:val="left"/></w:pPr>'
        f"</w:pPrChange></w:pPr><w:r><w:t>x</w:t></w:r></w:p>")

    out = reject(xml)

    assert '<w:pPr><w:jc w:val="left"/></w:pPr>' in out, out


def test_a_formatting_record_with_a_COMMENT_after_its_snapshot_restores_it():
    """Written for `snapshot[0]` read as `snapshot[-1]`, when the snapshot
    was the record's first CHILD. The schema gives a `w:rPrChange` one
    child, so every record above has exactly one and the two readings
    agree; XML allows a comment anywhere, and with one AFTER the snapshot
    the last child was the comment, which has no properties. Since
    2026-09-17 the snapshot is found by its tag and there is no index to
    mutate: this stays as the guard on the shape."""
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        '<w:rPr><w:sz w:val="24"/></w:rPr><!-- restyled in review -->'
        "</w:rPrChange></w:rPr><w:t>note</w:t></w:r></w:p>")

    out = reject(xml)

    assert '<w:rPr><w:sz w:val="24"/></w:rPr>' in out, out


# --- what the triage of 2026-09-16 found -------------------------------


def test_a_formatting_record_with_a_COMMENT_before_its_snapshot_restores_it():
    """The mirror of the test above, and the one that is a DEFECT rather
    than a mutant: `snapshot[0]` is the first CHILD, and lxml counts a
    comment as one.

    With a comment AFTER the snapshot the size comes back; with one
    BEFORE it, the restore reads the comment's children — a comment has
    none — so the live properties are emptied and nothing is put back:
    `<w:r><w:rPr/><w:t>note</w:t></w:r>`, a paragraph in a formatting the
    author never had. Nothing raises and nothing reports it; only a
    compare against the original would say so.
    """
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        '<!-- restyled in review --><w:rPr><w:sz w:val="24"/></w:rPr>'
        "</w:rPrChange></w:rPr><w:t>note</w:t></w:r></w:p>")

    out = reject(xml)

    assert '<w:rPr><w:sz w:val="24"/></w:rPr>' in out, out
    assert '<w:sz w:val="20"/>' not in out


def test_an_EMPTY_math_run_does_not_make_the_prune_refuse_the_document():
    """`_glyphs` joined every `m:t` including the empty ones, so the
    count of runs was part of the invariant `_has_glyph` is written
    against — and the two disagreed about what a glyph IS. An author's
    empty run in an equation a deletion reached into is pruned as the
    shell it is, the join loses its separator, and `accept` refuses the
    whole document:

        DocxKitError: revisions: pruning an empty equation shell changed
        the glyphs 'x\\x00' -> 'x'

    written as a thing that can never happen. An empty run contributes
    no glyph a reader sees, so it is the invariant that was wrong.
    """
    out = accept(_math_doc(
        _mr("x"), "<m:r><m:t/></m:r>",
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>"))

    assert "<m:f>" not in out, "the emptied fraction is still pruned"
    assert out.count("<m:t") == 1, out
    assert "<m:t>x</m:t>" in out


def test_an_XML_COMMENT_in_a_touched_equation_is_not_an_equation_OBJECT():
    """An lxml comment answers a CALLABLE for `.tag`, and `_local` calls
    `.rsplit` on it:

        AttributeError: '_cython_3_2_9.cython_function_or_method' object
        has no attribute 'rsplit'

    — lxml's own words, naming cython to an author whose manuscript is
    the thing that failed. Word writes comments into OOXML and so does
    every tool that edits it by hand. A comment is not one of
    `MATH_OBJECTS`, so the prune has no business reading its name: it
    stays where it is, and the emptied fraction beside it still goes.
    """
    out = accept(_math_doc(
        _mr("x"), "<!-- typeset by hand -->",
        f"<m:f><m:num>{_del(1, _mr('a'))}</m:num>"
        f"<m:den>{_del(2, _mr('b'))}</m:den></m:f>"))

    assert "<m:f>" not in out, "the emptied fraction is still pruned"
    assert "<m:t>x</m:t>" in out
    assert "<!-- typeset by hand -->" in out, out


def test_the_simulated_VIEW_is_CACHED_between_identical_calls():
    """`@lru_cache(maxsize=4)` on `_simulate_clean`. Simulating a
    1,400-revision redline costs ~50ms, and the audits ask for the same
    view of the same document several times in a row. Removing the
    decorator changes no answer, which is why nothing caught it: the
    text view's cache is pinned above, and this one, under `accept` and
    `reject` themselves, was not. The same object handed back twice is
    what a hit looks like from outside."""
    from docxkit.revisions import _simulate_clean

    _simulate_clean.cache_clear()
    xml = _redline()

    first = accept(xml)

    assert accept(xml) is first
    assert _simulate_clean.cache_info().hits == 1


# --- the whole sweep of 2026-09-17 ------------------------------------


def test_an_EXTENSION_after_a_formatting_SNAPSHOT_does_not_replace_it():
    """`snapshot[0]`, read as `snapshot[-1]` — the mutant the COMMENT test
    above was written for, alive again after 09-16 made the snapshot the
    record's ELEMENT children. (Since 09-17 it is found by its tag, the
    index is gone, and this is the guard on the extension's shape.)

    A second ELEMENT does. Markup compatibility lets an element from a
    namespace the document declares ignorable stand where the schema has
    no place for it, and a consumer that does not know it skips it —
    Word since 2010 declares `w14` so in the documents it writes. After the
    snapshot it is the last element child, and it holds no properties:
    under the mutant the rejected run comes back with none.
    """
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        '<w:rPr><w:sz w:val="24"/></w:rPr><w14:ext/>'
        "</w:rPrChange></w:rPr><w:t>note</w:t></w:r></w:p>")

    out = reject(xml)

    assert '<w:rPr><w:sz w:val="24"/></w:rPr>' in out, out
    assert '<w:sz w:val="20"/>' not in out


@pytest.mark.parametrize("ahead", [
    pytest.param("<w14:ext/>", id="ignorable_extension"),
    pytest.param("<note/>", id="no_namespace_element"),
])
@pytest.mark.parametrize("record,live,old,wrapper", [
    pytest.param("rPrChange", '<w:sz w:val="20"/>', '<w:sz w:val="24"/>',
                 "<w:p><w:r><w:rPr>{live}<w:rPrChange {d}>{inner}"
                 "</w:rPrChange></w:rPr><w:t>note</w:t></w:r></w:p>",
                 id="run"),
    pytest.param("pPrChange", '<w:jc w:val="center"/>',
                 '<w:jc w:val="left"/>',
                 "<w:p><w:pPr>{live}<w:pPrChange {d}>{inner}"
                 "</w:pPrChange></w:pPr><w:r><w:t>note</w:t></w:r></w:p>",
                 id="paragraph"),
])
def test_an_ELEMENT_ahead_of_a_formatting_snapshot_is_not_the_snapshot(
        ahead, record, live, old, wrapper):
    """The snapshot is the child the record's schema names — `w:rPr` in a
    `w:rPrChange`, `w:pPr` in a `w:pPrChange` — and not whichever element
    comes first. Found by the survivor round of 2026-09-17, one step past
    the comment fixed on 09-16: that fix skipped NON-elements, and an
    element ahead of the snapshot (an ignorable extension, or one a
    script appended) was still read as it. It has no properties, so the
    live ones were emptied and nothing put back — the old formatting
    gone, nothing raised. Measured over 81,736 records in 2,954 local
    manuscripts, none has the shape today; a reject that silently empties
    formatting is the shape worth refusing to allow anyway."""
    tag = record.removesuffix("Change")
    inner = f"{ahead}<w:{tag}>{old}</w:{tag}>"
    xml = document(wrapper.format(live=live, d=D, inner=inner))

    out = reject(xml)

    assert f"<w:{tag}>{old}</w:{tag}>" in out, out
    assert live not in out


def test_a_formatting_record_with_TWO_snapshots_restores_the_FIRST():
    """Malformed, and ordinary in the way two copies of one property are
    (a record salvaged out of two): Word reads the first, as it reads the
    first of two `w:sz`. Restoring the second would be a formatting the
    author's Word never showed."""
    xml = document(
        f'<w:p><w:r><w:rPr><w:sz w:val="20"/><w:rPrChange {D}>'
        '<w:rPr><w:sz w:val="24"/></w:rPr><w:rPr><w:sz w:val="28"/></w:rPr>'
        "</w:rPrChange></w:rPr><w:t>note</w:t></w:r></w:p>")

    out = reject(xml)

    assert '<w:rPr><w:sz w:val="24"/></w:rPr>' in out, out
    assert '<w:sz w:val="28"/>' not in out
