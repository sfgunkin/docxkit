"""`renumber.shift` writes the digits where they stand, not the run.

A run is not always one `w:t`. Word stores a tab typed inside one
formatting run as `<w:r><w:t>Table 3:</w:t><w:tab/><w:t>Title</w:t></w:r>`,
and a line break the same way. The shift rewrote such a run through
`set_run_text`, which puts ALL the text in the first `w:t` and blanks
the rest — so the title crossed the tab: `Table 4:Title<tab>`, with a
report that said `mentions 1` and nothing else (review, 2026-12-20).

The same reading — `visible_text`, where a tab and a break are nothing —
joined `See Table 3<br/>for the estimates` into `Table 3for`, which is
the suffixed number this module refuses to guess at: flagged, not
shifted. A tab or a break is whitespace to a reader, and is read as
whitespace here.
"""
from __future__ import annotations

import pytest
from conftest import NS, field, note, notes, para, run

from docxkit._xml import printed_text
from docxkit.renumber import audit, shift


def doc(body: str) -> str:
    return f"<w:document {NS}><w:body>{body}</w:body></w:document>"


def test_a_number_before_a_TAB_in_its_own_run_leaves_the_title_in_place():
    cap = ("<w:p><w:r><w:t>Table 3:</w:t><w:tab/>"
           "<w:t>Summary statistics</w:t></w:r></w:p>")
    out, report = shift(doc(cap), "Table", frm=3)

    assert printed_text(out) == "Table 4:\tSummary statistics", out
    assert report.mentions == 1
    # the second w:t is untouched, byte for byte
    assert "<w:tab/><w:t>Summary statistics</w:t></w:r>" in out, out


def test_a_number_AFTER_a_tab_is_written_into_the_w_t_that_holds_it():
    xml = doc("<w:p><w:r><w:t>Notes</w:t><w:tab/>"
              "<w:t>as in Table 3 above</w:t></w:r></w:p>")
    out, _ = shift(xml, "Table", frm=3)

    assert printed_text(out) == "Notes\tas in Table 4 above", out
    assert "<w:t>Notes</w:t><w:tab/>" in out, out


def test_a_LINE_BREAK_after_the_number_is_whitespace_not_a_suffix():
    xml = doc("<w:p><w:r><w:t>See Table 3</w:t><w:br/>"
              "<w:t>for the estimates.</w:t></w:r></w:p>")
    out, report = shift(xml, "Table", frm=3)

    assert printed_text(out) == "See Table 4\nfor the estimates.", out
    assert report.flagged == [], report.flagged


def test_digits_split_across_two_w_t_of_ONE_run_keep_an_edge_space():
    """12 -> 9 across the boundary leaves the second `w:t` opening on a
    space, which Word eats unless the element says to preserve it."""
    xml = doc("<w:p><w:r><w:t>Table 1</w:t><w:t>2 shows</w:t></w:r></w:p>")
    out, _ = shift(xml, "Table", frm=12, by=-3)

    assert printed_text(out) == "Table 9 shows", out
    assert '<w:t xml:space="preserve"> shows</w:t>' in out, out


def test_a_run_that_does_not_hold_the_number_is_not_rewritten():
    """The byte invariant inside the paragraph: `&#8211;` in a neighbour
    run stays spelled the way it came."""
    other = "<w:r><w:t>pages 5&#8211;7; </w:t></w:r>"
    xml = doc(para(other, run("see Table 3")))
    out, _ = shift(xml, "Table", frm=3)

    assert other in out, out
    assert "see Table 4" in out, out


@pytest.mark.parametrize("keyword", ["PAGEREF", "NOTEREF", "REF"])
def test_a_PAGEREF_field_follows_the_bookmark_it_names(keyword):
    r"""`\bREF` cannot begin inside `PAGEREF`, so "on page 12" went on
    naming `Table3` after the bookmark had become `Table4` — and under a
    permutation `Table3` still exists, on another exhibit, so nothing
    dangles and the page printed is the wrong table's."""
    cap = ('<w:p><w:bookmarkStart w:id="1" w:name="Table3"/>'
           + run("Table 3. Title") + '<w:bookmarkEnd w:id="1"/></w:p>')
    xml = doc(cap + para(run("on page "),
                         field(f"{keyword} Table3 \\h", "12")))
    out, report = shift(xml, "Table", frm=3)

    assert 'w:name="Table4"' in out, out
    assert f"{keyword} Table4 \\h" in out, out
    assert report.fields == 1, report


# ------------------------------- a count after the comma is not a list --

@pytest.mark.parametrize("sentence, shifted", [
    ("In Table 3, 12 percent of households are poor.",
     "In Table 4, 12 percent of households are poor."),
    ("In Table 3, 12% of households are poor.",
     "In Table 4, 12% of households are poor."),
    ("In Table 3, 12 per cent are poor; the gap is small.",
     "In Table 4, 12 per cent are poor; the gap is small."),
    ("In Table 3, 12 percentage points separate them.",
     "In Table 4, 12 percentage points separate them."),
    ("In Table 3, 12 pp separate them.",
     "In Table 4, 12 pp separate them."),
    ("In Table 3, 12 p.p. separate them.",
     "In Table 4, 12 p.p. separate them."),
    # a full stop after the unit, and no page number after that
    ("The gap in Table 3, 12 pp. It narrows later.",
     "The gap in Table 4, 12 pp. It narrows later."),
    ("The gap in Table 3, 12 p.p.",
     "The gap in Table 4, 12 p.p."),
])
def test_a_SINGULAR_label_then_a_comma_and_a_COUNT_is_one_mention(
        sentence, shifted):
    """Results prose puts a number after an exhibit mention all the
    time. "Table 3, 12 percent" read as the list "Tables 3, 12", so the
    mention was flagged and left on the old number."""
    out, report = shift(doc(para(run(sentence))), "Table", frm=3)

    assert shifted in out, out
    assert report.flagged == [], report.flagged


@pytest.mark.parametrize("sentence", [
    "Tables 3, 4 and 5 report the rest.",      # a plural label is a list
    "Table 3, 4 and 5 report the rest.",       # and so is one that goes on
    "Table 3, 4, 5 report the rest.",
    "Tables 3, 12 percent of which matter.",   # the plural decides
    "See Table 3, 4.",                         # nothing counted after it
    "Table 3–5 report the rest.",
    "в таблицах 3, 12 процентов",               # an inflected label: unknown
    # A count needs a UNIT after it (`find.COUNT_UNIT`). "Followed by a
    # word" was the first reading, and a verb is a word: each of these
    # was shifted in half — "Table 4, 4 show" — with nothing flagged
    # (review of the fix, 2026-12-20).
    "Table 3, 4 show the results.",
    "As Table 3, 4 report, the effect is small.",
    "Table 3, 4 columns wide, lists them.",
    "As shown in Table 3, 40 firms exit each year.",
    "Table 3, 4 percentiles apart.",            # not the word
    # "pp" is percentage points, and "pp." before a page number is
    # "pages": this one became "See Table 4, 4 pp. 12-14." with nothing
    # flagged (second review of the fixes, 2026-12-20).
    "See Table 3, 4 pp. 12-14.",
    "See Table 3, 4 pp 12–14.",
    "See Table 3, 4 pp.12.",
    "See Table 3, 4 p.p. 12-14.",
    "See Table 3, 4 PP. 7.",
])
def test_what_still_reads_as_a_list_is_flagged_and_left_alone(sentence):
    xml = doc(para(run(sentence)))
    out, report = shift(xml, "Table" if "Table" in sentence else "Таблица",
                        frm=3)

    assert out == xml
    assert len(report.flagged) == 1, report.flagged


def test_a_FIGURE_list_under_a_singular_label_is_flagged_too():
    xml = doc(para(run("Figure 3, 4 show the trends.")))
    out, report = shift(xml, "Figure", frm=3)

    assert out == xml
    assert report.flagged == ["Figure 3, 4 show the trends."]


def test_the_private_paragraph_shifter_keeps_its_three_argument_call():
    """Two papers call `_shift_in_para(para, pattern, remap)`; without a
    label it reads a comma and a number as a list, as it always has."""
    from docxkit.renumber import _mention_re, _shift_in_para

    p = para(run("In Table 3, 12 percent of households are poor."))
    out, n = _shift_in_para(p, _mention_re("Table", ""), lambda k: k + 1)

    assert (out, n) == (p, 0)


def _package(body: str, footnote: str) -> dict[str, bytes]:
    return {"word/document.xml": doc(body).encode("utf-8"),
            "word/footnotes.xml": notes(
                "footnotes", note(footnote, nid=2)).encode("utf-8")}


def test_shift_parts_shifts_the_mention_in_a_FOOTNOTE_too():
    """`remap` had `remap_parts` since DSI's footnote 7 went on saying
    «в таблице 9»; `shift` had no such sibling, so the commoner of the
    two renumberings left every footnote mention behind."""
    from docxkit import renumber

    parts = _package(para(run("Table 3. A")) + para(run("Table 3 shows.")),
                     "See Table 3 for details.")
    report = renumber.shift_parts(parts, "Table", frm=3)

    assert "See Table 4 for details." in parts["word/footnotes.xml"].decode()
    assert "Table 4. A" in parts["word/document.xml"].decode()
    assert report.mentions == 3, report
    assert renumber.audit_parts(parts, "Table") == [
        "Table: numbering is not 1..1: [4]"]


def test_shift_parts_checks_the_BODY_before_it_writes_any_part():
    """The collision check reads the captions, which live in the body;
    refused, no part has moved — the footnotes included."""
    from docxkit import renumber
    from docxkit.errors import AnchorError

    parts = _package(para(run("Table 3. A")) + para(run("Table 4. B")),
                     "See Table 4 for details.")
    before = dict(parts)

    with pytest.raises(AnchorError, match="would collide"):
        renumber.shift_parts(parts, "Table", frm=4, by=-1)
    with pytest.raises(AnchorError, match="by=0"):
        renumber.shift_parts(parts, "Table", frm=4, by=0)

    assert parts == before


def test_a_caption_set_with_a_TAB_is_counted_and_guards_the_shift():
    """`numbers_in_order` read `[2]` for captions 1 and 2, the first set
    `Table 1.<tab>Means`: audit called the numbering broken and the
    mention of 1 undefined, and the collision check could not see the
    caption a shift was about to run into."""
    from docxkit.errors import AnchorError
    from docxkit.renumber import numbers_in_order

    tabbed = ("<w:p><w:r><w:t>Table 1.</w:t><w:tab/>"
              "<w:t>Means</w:t></w:r></w:p>")
    xml = doc(tabbed + para(run("Table 2. Medians"))
              + para(run("See Table 1 and then Table 2.")))

    assert numbers_in_order(xml, "Table") == [1, 2]
    assert audit(xml, "Table") == []
    with pytest.raises(AnchorError, match="would collide"):
        shift(xml, "Table", frm=2, by=-1)


def test_audit_reads_a_mention_that_ends_at_a_tab():
    xml = doc(para(run("Table 1. Means"))
              + "<w:p><w:r><w:t>as in Table 7</w:t><w:tab/>"
              "<w:t>above</w:t></w:r></w:p>")

    assert any("mentions 7" in p for p in audit(xml, "Table")), \
        audit(xml, "Table")
