"""The survivors of the first `_tracked_gates` and `_tracked_report` sweeps
(2026-09-13).

9.5 % and 10.1 %, and the shapes the suite had not built: an anchor the
redline ADDS rather than loses, an equation longer than its quote, a
difference whose clean side sorts first, two strings that part only in
length, a paper with more equations than the small-int cache holds
(256 through 3.14, 1024 on 3.15), Word counting MORE body revisions
than the package holds, and the accept-side refusals for a lost note
and an unaccepted paragraph, which no build in the suite had tripped.
"""
from __future__ import annotations

import re
from collections import Counter

import pytest
from conftest import PAST_THE_INT_CACHE, dele, ins, make_parts, para, run
from test_tracked_gates import MARK, _compare_output

from docxkit._report import Report, Severity
from docxkit._tracked_gates import (
    _bookmark_marks,
    _cell_edges,
    _first_difference,
    _revision_gap,
    _same_props,
    accepted_extras,
    accepted_losses,
    accepted_math,
    bookmark_additions,
    bookmark_changes,
    bookmark_names,
    cell_property_changes,
    compare_collateral,
    display_lost,
    drop_kept_bookmarks,
    final_paragraph_cause,
    inserted_only_bookmarks,
    reject_text,
    return_note_spaces,
    unaccepted,
)
from docxkit._tracked_report import (
    _ACCEPT_ESCAPE,
    ADVISORY,
    BLOCKING,
    BuildReport,
    _refuse_accept_side,
)
from docxkit._xml import DOCUMENT
from docxkit.errors import PackageError
from docxkit.tracked import rejected_view

# --- what the redline loses, and not what it gains --------------------------


def test_a_bookmark_the_redline_ADDS_is_not_reported_as_lost():
    """Dropped means in the clean copy and gone from the other: a set
    difference, one way. An anchor only the redline or the accepted view
    carries is not a loss."""
    clean = make_parts(para(run("Text.")))
    marked = make_parts(para('<w:bookmarkStart w:id="1" w:name="Added"/>'
                             + run("Text.") + '<w:bookmarkEnd w:id="1"/>'))

    assert compare_collateral(clean, marked) == []
    assert accepted_losses(clean, marked) == []


#: Three pictures, and Compare's renumbering of them: it writes the
#: media from 1 again, so a NAME can survive holding another picture.
_PICTURES = {"word/media/image1.png": b"\x89PNG-chart",
             "word/media/image3.png": b"\x89PNG-map",
             "word/media/image5.png": b"\x89PNG-photo"}


def _with_media(media: dict[str, bytes]) -> dict[str, bytes]:
    return {**make_parts(para(run("Text."))), **media}


def test_a_picture_is_judged_by_its_BYTES_not_its_name():
    """Review of 2026-12-15: by name first, a redline holding
    `image1.png` with the map in it hid that the chart was gone, and the
    renamed map and photo were the only names it could miss."""
    revised = _with_media(_PICTURES)
    renamed = _with_media({"word/media/image1.png": b"\x89PNG-photo",
                           "word/media/image2.png": b"\x89PNG-map"})
    kept = _with_media(dict(zip(
        ["word/media/image1.png", "word/media/image2.png",
         "word/media/image3.png"], _PICTURES.values(), strict=True)))

    (said,) = compare_collateral(revised, renamed)
    assert said.startswith("part LOST: word/media/image1.png —")
    assert compare_collateral(revised, kept) == [], "renamed, all three"


# --- equations ---------------------------------------------------------------


def _equations(*texts: str) -> dict[str, bytes]:
    return make_parts("".join(f"<w:p><m:oMath><m:r><m:t>{t}</m:t></m:r>"
                              "</m:oMath></w:p>" for t in texts))


def test_an_equation_is_quoted_at_SIXTY_characters_either_side_first():
    """The clean copy's hyphen sorts BELOW the accepted minus sign, and the
    difference sits past the quote, which is sixty characters of each."""
    clean = "x" * 64 + "-" + "y" * 5
    accepted = "x" * 64 + "−" + "y" * 5

    assert accepted_math(_equations(clean), _equations(accepted)) == [
        f"equation 1: {clean[:60]!r} in the clean copy, {accepted[:60]!r} "
        "accepted — differs at char 64: '-' U+002D (HYPHEN-MINUS) vs '−' "
        "U+2212 (MINUS SIGN)"]


def test_an_equation_Compare_SPLIT_in_two_is_named_in_the_refusal():
    """Aging_Well R143: Compare put `f_j/∂c_ij′` in an m:oMath of its own,
    and the refusal said only 253 against 252. The objects that differ
    are named, so the one to look at is found in one step."""
    clean = _equations("a", "∂fj/∂cij′", "b", "c")
    accepted = _equations("a", "∂", "fj/∂cij′", "b", "c")

    (said,) = accepted_math(clean, accepted)

    assert said == ("the clean copy has 4 equation(s) and accepting the "
                    "redline gives 5; only in the clean copy: '∂fj/∂cij′'; "
                    "only accepted: 'fj/∂cij′', '∂'")


_HEAD = ('<w:p><w:pPr><w:jc w:val="right"/></w:pPr>{}</w:p>')
_EQ = "<m:oMath><m:r><m:t>{}</m:t></m:r></m:oMath>"


def _display(text: str, jc: str) -> str:
    return (f'<m:oMathPara><m:oMathParaPr><m:jc m:val="{jc}"/>'
            f"</m:oMathParaPr>{_EQ.format(text)}</m:oMathPara>")


def test_a_display_equation_Compare_left_maths_ONLY_is_named():
    """Month_of_birth R47, 2026-12-08: the clean edit set 19 table heads
    in display mode at `m:jc right`; Compare dropped every
    `m:oMathPara`, so the accepted heads were maths-only paragraphs that
    Word centres at the document's default. The equation gate counted
    132 = 132 and passed."""
    clean = make_parts(_HEAD.format(_display("p", "right"))
                       + _HEAD.format(_display("N", "right")))
    accepted = make_parts(_HEAD.format(_EQ.format("p"))
                          + _HEAD.format(_EQ.format("N")))

    assert display_lost(clean, accepted) == [
        "equation 'N': display at right in the clean copy, at default "
        "once accepted",
        "equation 'p': display at right in the clean copy, at default "
        "once accepted"]


def test_display_at_the_SAME_place_on_both_sides_is_no_finding():
    """A maths-only paragraph is display at the default on BOTH sides,
    and an inline equation beside text is display on neither."""
    body = (_HEAD.format(_display("p", "right")) + "<w:p>"
            + _EQ.format("x") + "</w:p><w:p>" + run("so ")
            + _EQ.format("y") + "</w:p>")

    assert display_lost(make_parts(body), make_parts(body)) == []


def test_a_display_equation_that_became_INLINE_is_named_too():
    clean = make_parts("<w:p>" + _EQ.format("x") + "</w:p>")
    accepted = make_parts("<w:p>" + run("so ") + _EQ.format("x") + "</w:p>")

    assert display_lost(clean, accepted) == [
        "equation 'x': display at default in the clean copy, inline once "
        "accepted"]


def test_EVERY_equation_of_a_display_zone_is_counted():
    """ECMA-376 lets an `m:oMathPara` hold "one or more" `m:oMath` — a
    derivation over several lines. A paragraph with more than one
    equation was skipped whole, so Compare dropping such a zone said
    nothing while the one-equation zone beside it was named (review of
    2026-12-15). Each equation reads as the one-equation zone does."""
    lines = ["y = a + b", "z = c", "w = d"]
    zone = (f'<m:oMathPara><m:oMathParaPr><m:jc m:val="right"/>'
            f"</m:oMathParaPr>{''.join(_EQ.format(t) for t in lines)}"
            f"</m:oMathPara>")
    clean = make_parts(_HEAD.format(zone))
    accepted = make_parts(_HEAD.format("".join(_EQ.format(t)
                                               for t in lines)))
    alone = [display_lost(make_parts(_HEAD.format(_display(t, "right"))),
                          make_parts(_HEAD.format(_EQ.format(t))))
             for t in lines]

    found = display_lost(clean, accepted)

    assert len(found) == len(lines)
    # what each says is what a zone of its own would say, but for where
    # it lands: beside two others it is inline once accepted, not alone
    assert [f.split(":")[0] for f in found] == sorted(
        a[0].split(":")[0] for a in alone)
    assert all(f.endswith("display at right in the clean copy, inline "
                          "once accepted") for f in found)


def test_a_lost_display_is_told_where_ITS_OWN_equation_went():
    """Three displays at right, each landing somewhere else once
    accepted: the place named is the one the SAME equation took, not a
    neighbour's. The middle text has one sorting below it and one above,
    and none is a single character — CPython keeps one object per
    one-character string, so 'p' is 'p' however it was built, and the
    earlier fixtures could not tell equal from identical."""
    texts = ["alpha = 3", "mu = 5", "zeta = 7"]
    clean = make_parts("".join(_HEAD.format(_display(t, "right"))
                               for t in texts))
    accepted = make_parts(_HEAD.format(_EQ.format(texts[0]))
                          + _HEAD.format(_display(texts[1], "center"))
                          + _HEAD.format(_display(texts[2], "left")))

    assert display_lost(clean, accepted) == [
        f"equation {t!r}: display at right in the clean copy, at {where} "
        "once accepted"
        for t, where in zip(texts, ["default", "center", "left"],
                            strict=True)]


@pytest.mark.parametrize("copies", [2, 3])
def test_a_display_lost_MORE_than_once_says_how_many_times(copies):
    """Two table heads holding the same equation are one line with a
    count; one alone carries none. Two is the count that separates
    "more than one" from "more than two"."""
    clean = make_parts(_HEAD.format(_display("N = 5", "right")) * copies
                       + _HEAD.format(_display("p = 3", "right")))
    accepted = make_parts(
        ("<w:p>" + run("so ") + _EQ.format("N = 5") + "</w:p>") * copies
        + "<w:p>" + run("so ") + _EQ.format("p = 3") + "</w:p>")

    assert display_lost(clean, accepted) == [
        f"equation 'N = 5' x{copies}: display at right in the clean copy, "
        "inline once accepted",
        "equation 'p = 3': display at right in the clean copy, inline once "
        "accepted"]


def test_an_EMPTY_paragraph_is_not_a_display_equation():
    """Nothing but its properties: no equation stands alone in it, so it
    is no display on either side — and reading "the one equation" of a
    paragraph that has none must not raise out of a build."""
    blank = '<w:p><w:pPr><w:jc w:val="right"/></w:pPr></w:p>'
    clean = make_parts(blank + _HEAD.format(_display("N = 5", "right")))
    accepted = make_parts(blank + _HEAD.format(_EQ.format("N = 5")))

    assert display_lost(clean, clean) == []
    assert display_lost(clean, accepted) == [
        "equation 'N = 5': display at right in the clean copy, at default "
        "once accepted"]


def test_display_lost_is_a_WARNING_the_build_reports_and_never_refuses():
    from docxkit._report import blocking_of
    from docxkit._tracked_report import ADVISORY, BuildReport
    report = BuildReport()
    report.display_lost = ["equation 'p': display at right …"]

    found = report.findings()

    assert "display_lost" in ADVISORY
    assert [(f.code, f.severity) for f in found] == [
        ("DISPLAY_LOST", Severity.WARNING)]
    assert not blocking_of(found)


def _bm(name: str, bid: int) -> str:
    return (f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            f'<w:bookmarkEnd w:id="{bid}"/>')


#: AFI r8's shape: the deleted entries' bookmarks hoisted BETWEEN
#: paragraphs, so after the accept they stand before the next entry.
_KEPT = (para(run("References")) + _bm("ref_eurofound_2025", 40)
         + para(run("Erreygers, G. (2009)."))
         + _bm("ref_noone_2018", 41) + _bm("_GoBack", 42)
         + para(run("Nagler, M. (2024).")))
_CLEAN = (para(run("References")) + para(run("Erreygers, G. (2009)."))
          + para(run("Nagler, M. (2024).")))


def test_a_bookmark_the_ACCEPT_keeps_and_the_clean_copy_deleted_is_named():
    """AFI r8, 2026-12-11: seven entries deleted, three of their
    bookmarks survived the accept, each on the NEXT entry; `citations`
    reported REF WITHOUT CITE x3 on the accepted file, nothing before.
    Word's own `_`-names are re-minted on save and left out."""
    found = accepted_extras(make_parts(_CLEAN), make_parts(_KEPT))

    assert [f.split(":")[1].split()[0] for f in found] == [
        "'ref_eurofound_2025'", "'ref_noone_2018'"]
    assert all("drop_kept_bookmarks" in f for f in found)


def test_the_repair_after_the_verdict_drops_them_and_NOTHING_else():
    accepted = make_parts(_KEPT)

    dropped = drop_kept_bookmarks(accepted, make_parts(_CLEAN))

    assert dropped == ["ref_eurofound_2025", "ref_noone_2018"]
    assert accepted_extras(make_parts(_CLEAN), accepted) == []
    body = accepted[DOCUMENT].decode("utf-8")
    assert body.count("<w:bookmarkEnd") == 1, "_GoBack stays"
    assert re.sub(r"<w:bookmark[^>]*/>", "", body) == re.sub(
        r"<w:bookmark[^>]*/>", "", make_parts(_KEPT)[DOCUMENT].decode())


def test_a_kept_bookmark_something_still_LINKS_to_is_left():
    """Deleting it would make a stray bookmark a dead link."""
    linked = _KEPT + para('<w:hyperlink w:anchor="ref_noone_2018">'
                          + run("Noone (2018)") + "</w:hyperlink>")
    accepted = make_parts(linked)

    assert drop_kept_bookmarks(accepted, make_parts(_CLEAN)) == [
        "ref_eurofound_2025"]


def _lee(bid: int, text: str) -> str:
    return para(f'<w:bookmarkStart w:id="{bid}" w:name="Lee2010"/>'
                + run(text) + f'<w:bookmarkEnd w:id="{bid}"/>')


#: Five copies of one name on accept, the clean copy's own words third:
#: the copy to keep is neither the first nor the last.
_DUPLICATED = "".join(_lee(50 + i, text) for i, text in enumerate(
    ["Intro.", "Methods.", "Lee, K. (2010).", "Results.", "Notes."]))
_DEFINED = (para(run("Intro.")) + para(run("Methods."))
            + _lee(7, "Lee, K. (2010).") + para(run("Results."))
            + para(run("Notes.")))


def test_a_DUPLICATED_name_is_said_as_one_and_its_repair_WORKS():
    """Review of 2026-12-15. The finding said "the clean copy deleted it"
    of a name the clean copy defines, and the repair it prescribed skips
    every such name: advice that did nothing. Said as a duplicate now,
    and the repair drops the surplus, keeping the copy on the clean
    copy's words."""
    clean, accepted = make_parts(_DEFINED), make_parts(_DUPLICATED)

    (said,) = accepted_extras(clean, accepted)
    dropped = drop_kept_bookmarks(accepted, clean)

    assert "DUPLICATED" in said and "drop_kept_bookmarks" in said
    assert dropped == ["Lee2010"]
    assert accepted_extras(clean, accepted) == [], "the advice did it"
    after = accepted[DOCUMENT].decode("utf-8")
    assert bookmark_names(accepted) == bookmark_names(clean)
    assert _bookmark_marks(after) == _bookmark_marks(
        clean[DOCUMENT].decode("utf-8"))
    assert after.count("<w:bookmarkEnd") == 1, "the ends go with them"


def test_an_UNTERMINATED_stray_is_dropped_not_raised_on():
    """A start no end closes — the commonest stray, and Word drops it
    itself on the next save — raised `AnchorError: ... not unique` and
    took the other strays' repair down with it."""
    strays = "".join(f'<w:bookmarkStart w:id="{60 + i}" w:name="{name}"/>'
                     for i, name in enumerate(["Gone2001", "Gone2003",
                                               "Gone2005"]))
    accepted = make_parts(strays + _KEPT)

    dropped = drop_kept_bookmarks(accepted, make_parts(_CLEAN))

    assert dropped == ["Gone2001", "Gone2003", "Gone2005",
                       "ref_eurofound_2025", "ref_noone_2018"]
    body = accepted[DOCUMENT].decode("utf-8")
    assert "Gone200" not in body
    assert re.sub(r"<w:bookmark[^>]*/>", "", body) == re.sub(
        r"<w:bookmark[^>]*/>", "", make_parts(_KEPT)[DOCUMENT].decode())


def test_accepted_extras_is_a_WARNING_the_build_never_refuses():
    from docxkit._report import blocking_of
    from docxkit._tracked_report import ADVISORY, BuildReport
    report = BuildReport()
    report.accepted_extras = ["bookmark KEPT on accept: 'ref_x' …"]

    found = report.findings()

    assert "accepted_extras" in ADVISORY
    assert [(f.code, f.severity) for f in found] == [
        ("ACCEPTED_EXTRAS", Severity.WARNING)]
    assert not blocking_of(found)


def test_EQUAL_paragraph_lists_never_reach_the_matcher(monkeypatch):
    """The usual answer, reached the long way: `SequenceMatcher` with
    autojunk off is quadratic in the worst case, and it ran on every
    part of every build when the two views agreed — which is nearly
    always. The answer is the same; the matcher is not asked."""
    from docxkit import _tracked_gates

    def matcher(*_a: object, **_k: object) -> None:
        raise AssertionError("compared two equal paragraph lists")

    monkeypatch.setattr(_tracked_gates, "SequenceMatcher", matcher)
    body = "".join(para(run(f"Paragraph {i}.")) for i in range(7))

    assert unaccepted(make_parts(body), make_parts(body)) == []
    assert _tracked_gates.untracked(make_parts(body),
                                    make_parts(body)) == []


def test_equations_past_the_int_cache_that_all_agree_are_no_finding():
    """Past the small-int cache two equal counts are two objects, so only
    equality can say the clean copy and the accepted view hold as many
    equations. The cache ends at 256 through 3.14 and at 1024 on 3.15,
    where the 257 this held let `is not` pass (2026-12-19), so the count
    is the bound, measured."""
    both = _equations(*["a + b"] * PAST_THE_INT_CACHE)

    assert accepted_math(both, both) == []


@pytest.mark.parametrize(("was", "now", "said"), [
    ("−x", "−y", " — differs at char 1: 'x' U+0078 (LATIN SMALL LETTER X) "
                 "vs 'y' U+0079 (LATIN SMALL LETTER Y)"),
    ("ab", "a", " — one is longer: 'b' U+0062 (LATIN SMALL LETTER B) at "
                "char 1"),
    ("a", "ab", " — one is longer: 'b' U+0062 (LATIN SMALL LETTER B) at "
                "char 1"),
], ids=["an equal minus sign first", "the clean side longer",
        "the accepted side longer"])
def test_the_first_difference_is_named_by_CODEPOINT_or_by_the_longer_side(
        was, now, said):
    """A minus sign read twice is two objects, so characters are compared by
    value; and two strings that agree as far as the shorter goes differ in
    the character the longer one carries next, on either side."""
    assert _first_difference(was, now) == said


# --- the revision count Word and the package disagree on ---------------------


def test_Word_counting_MORE_body_revisions_than_the_package_groups_none():
    """Grouping explains Word counting FEWER elements than the body holds;
    counting more is not grouping, and no remainder is offered."""
    parts = make_parts(para(ins("one")) + para(ins("two"))
                       + para(ins("three")))

    assert _revision_gap(parts, 5, 3) == (
        "  (Word counts 5 in the body; the package holds 3 revision "
        "elements)")


# --- the accept-side refusals ------------------------------------------------


@pytest.mark.parametrize(("field", "words"), [
    ("orphan_notes", "note definition(s) with nothing referencing them"),
    ("unaccepted", "paragraph(s) differ"),
])
def test_the_accept_side_REFUSES_a_lost_note_and_an_unaccepted_paragraph(
        field, words):
    """Both refusals name the escape last, and neither fires when only the
    equations are being judged."""
    report = BuildReport()
    setattr(report, field, ["the finding"])

    with pytest.raises(PackageError, match=re.escape(words)) as refused:
        _refuse_accept_side(report, "clean.docx")

    assert str(refused.value).endswith(_ACCEPT_ESCAPE)
    _refuse_accept_side(report, "clean.docx", math_only=True)


# --- which lists block, said once --------------------------------------------


def _list_fields() -> set[str]:
    return {name for name, value in vars(BuildReport()).items()
            if isinstance(value, list)}


def test_every_list_on_the_report_is_BLOCKING_or_ADVISORY_and_not_both():
    """The table is the one place a reader learns which findings block.
    A list added to the report without a side is the omission
    `compare-probe` shipped with — five of seven read by hand."""
    blocking = {field for field, _ in BLOCKING}

    assert blocking | set(ADVISORY) == _list_fields()
    assert not blocking & set(ADVISORY)
    assert len(blocking) == len(BLOCKING)


def test_whatever_the_accept_side_REFUSES_on_is_in_the_table():
    """Asked of the refusal itself rather than copied from it: plant each
    list alone and see whether `_refuse_accept_side` raises."""
    refused = set()
    for field in sorted(_list_fields() - {"phases"}):
        report = BuildReport()
        setattr(report, field, ["the finding"])
        try:
            _refuse_accept_side(report, "clean.docx")
        except PackageError:
            refused.add(field)

    assert refused == {"accepted_losses", "orphan_notes", "unaccepted",
                       "furniture", "accepted_math"}
    assert refused <= {field for field, _ in BLOCKING}


def test_blocking_labels_every_item_of_every_blocking_list_IN_ORDER():
    empty = BuildReport()
    assert empty.blocking() == [] and empty.ok

    report = BuildReport()
    for field, _ in BLOCKING:
        setattr(report, field, [f"{field} 1", f"{field} 2"])
    report.dropped = ["advisory, never a finding"]

    assert [str(f) for f in report.blocking()] == [
        f"{label} {field} {n}" for field, label in BLOCKING for n in (1, 2)]
    assert not report.ok
    assert all(f.severity is Severity.BLOCKING for f in report.blocking())


def test_the_report_names_parts_from_the_BASELINE_only_when_there_are_some():
    report = BuildReport()
    assert "come from the BASELINE" not in report.format()

    report.carried_from_baseline = ["customXml/item1.xml"]

    assert ("come from the BASELINE: customXml/item1.xml"
            in report.format())


def test_the_report_IS_a_Report_and_its_advisories_do_not_block():
    """The shared protocol, and the other side of the table: a dropped
    part is a WARNING a person should look at, a returned space a NOTE,
    and neither makes the build not ok."""
    report = BuildReport()
    report.dropped = ["part LOST: customXml/item1.xml"]
    report.returned_spaces = ["returned the space after a note mark"]
    report.phases = [("compare", 1.0)]

    assert isinstance(report, Report)
    assert report.ok and report.blocking() == []
    assert [(f.code, f.severity) for f in report.findings()] == [
        ("DROPPED", Severity.WARNING), ("RETURNED_SPACES", Severity.NOTE)]


# --- the sweep of 2026-09-29: shapes the gates had not been handed -------
#
# `_tracked_gates` measured whole: 94 real survivors of 829, nearly all in
# code written after its last sweep (09-14) — the cell-property gate, the
# bookmark-by-name gate, the note-space repair. Each block below builds
# the shape its survivors needed; the argued rest is in equivalents.toml.

_NOTE_CLEAN = para(run("(Latre 2017)."), MARK,
                   run(" Japan suspended.", preserve=True))


def _note_paras(n: int) -> tuple[str, str]:
    """`n` paragraphs of Compare's note-space shape, and the clean copy.

    Each with a word of its own: paragraphs of IDENTICAL text let the
    accept-side alignment pair a repaired paragraph with its twin, so
    the count does not fall and the repair is dropped — a fixture of
    copies once read as "only one space is ever returned"."""
    words = [f"Word{i}" for i in range(n)]
    return ("".join(_compare_output().replace("Japan", w) for w in words),
            "".join(_NOTE_CLEAN.replace("Japan", w) for w in words))


def test_EVERY_note_space_is_returned_not_only_the_last_one():
    """Two paragraphs, one space each. The count that decides whether a
    repair helped is `unaccepted` with no cap: capped at one, the first
    repair leaves the count at one and is thrown away, and so is every
    repair after it."""
    redline, fixed = _note_paras(2)
    parts, clean = make_parts(redline), make_parts(fixed)

    done = return_note_spaces(parts, clean)

    assert len(done) == 2
    assert unaccepted(parts, clean) == []


def test_thirty_two_note_spaces_are_all_returned():
    """Past thirty: a cap of 30 or 31 on the count reads 32 failing
    paragraphs as 30 before and after the first repair."""
    redline, fixed = _note_paras(32)
    parts, clean = make_parts(redline), make_parts(fixed)

    assert len(return_note_spaces(parts, clean)) == 32


def test_a_repair_that_HELPS_no_paragraph_is_not_kept():
    """`after < before`, not `<=`: the paragraph fails for a reason of its
    own, so giving the space back leaves the count where it was — and the
    redline has to stay as Compare wrote it."""
    parts = make_parts(_compare_output())
    before = parts[DOCUMENT]
    clean = make_parts(para(run("(Latre 2017)."), MARK,
                            run(" Japan suspended entirely.", preserve=True)))

    assert return_note_spaces(parts, clean) == []
    assert parts[DOCUMENT] == before


def test_a_repair_that_makes_things_WORSE_is_not_kept():
    """`<`, not `!=`: this clean copy really does mean `.[mark]Japan`, so
    the repair would break a paragraph that passes. Another paragraph
    fails, so the loop runs at all."""
    parts = make_parts(para(run("Unrelated words.")) + _compare_output())
    before = parts[DOCUMENT]
    clean = make_parts(para(run("Other words entirely."))
                       + para(run("(Latre 2017)."), MARK,
                              run("Japan suspended.")))

    assert return_note_spaces(parts, clean) == []
    assert parts[DOCUMENT] == before


def test_cell_properties_that_DIFFER_differ_in_either_order():
    """A base whose text sorts BELOW the view's: the equality short-cut
    and the canonical comparison were both read as `<` by the survivors,
    and every test had the other order."""
    assert not _same_props('<w:vAlign w:val="bottom"/>',
                           '<w:vAlign w:val="top"/>')
    assert not _same_props('<w:vAlign w:val="top"/>',
                           '<w:vAlign w:val="bottom"/>')


def test_attribute_ORDER_alone_is_not_a_cell_property_change():
    """Canonical XML compared by value: two bytes objects are equal and
    never the same object."""
    assert _same_props('<w:tcW w:w="900" w:type="dxa"/>',
                       '<w:tcW w:type="dxa" w:w="900"/>')


def test_a_property_under_an_UNDECLARED_prefix_reads_as_changed():
    """A prefix the wrapper does not declare cannot be canonicalised; the
    comparison says 'changed', and does not raise out of a build."""
    assert not _same_props("<w14:a/>", "<w14:b/>")


def _cells(*rows: tuple[str, ...]) -> str:
    """A table whose cells carry the given `w:tcPr` contents."""
    body = "".join(
        "<w:tr>" + "".join(f"<w:tc><w:tcPr>{pr}</w:tcPr><w:p/></w:tc>"
                           for pr in row) + "</w:tr>" for row in rows)
    return f"<w:tbl>{body}</w:tbl><w:p/>"


_TOP = '<w:vAlign w:val="top"/>'
_BOTTOM = '<w:vAlign w:val="bottom"/>'


def test_a_view_with_FEWER_rows_is_left_to_the_structure_counts():
    base = make_parts(_cells((_TOP,), (_TOP,)))
    view = make_parts(_cells((_TOP,)))

    assert cell_property_changes(base, view) == []


_BOOKTABS = ('<w:tcBorders><w:top w:val="single" w:sz="8" w:space="0" '
             'w:color="auto"/><w:bottom w:val="nil" w:sz="0" w:space="0" '
             'w:color="auto"/><w:left w:val="nil" w:sz="0" w:space="0" '
             'w:color="auto"/><w:right w:val="nil" w:sz="0" w:space="0" '
             'w:color="auto"/></w:tcBorders>')
#: the same edges as Word writes them back: schema order, nil bare
_WORDS = ('<w:tcBorders><w:top w:val="single" w:sz="8" w:space="0" '
          'w:color="auto"/><w:left w:val="nil"/><w:bottom w:val="nil"/>'
          '<w:right w:val="nil"/></w:tcBorders>')


def test_BORDERS_compare_by_meaning_not_by_spelling():
    """ep3_sc, 2026-11-03: 358 cells refused, no table moved. Out of
    order, or a nil edge with a size, is the same edge; a DRAWN edge's
    size is not noise."""
    base = make_parts(_cells(*[(_BOOKTABS,) * 3] * 5))
    view = make_parts(_cells(*[(_WORDS,) * 3] * 5))
    thicker = make_parts(_cells(*[(_WORDS.replace('w:sz="8"', 'w:sz="12"'),)
                                  * 3] * 5))

    assert cell_property_changes(base, view) == []
    (said,) = cell_property_changes(base, thicker)
    assert said.startswith("cell properties: 15 cell(s) differ")


#: Five cells, each holding the same three properties in the form a
#: script wrote them and in the schema order Word's Compare writes back
#: (`w:tcW` before `w:gridSpan` before `w:tcBorders` before `w:vAlign`).
_SCRIPTED = ('<w:gridSpan w:val="3"/><w:vAlign w:val="bottom"/>'
             '<w:tcW w:w="0" w:type="auto"/>')
_SCHEMA = ('<w:tcW w:w="0" w:type="auto"/><w:gridSpan w:val="3"/>'
           '<w:vAlign w:val="bottom"/>')


def test_the_ORDER_of_a_cell_s_properties_is_not_a_property():
    """Measured on a real Compare (the afi_v13 replay capture,
    2026-12-15): three header cells whose `gridSpan` the paper's builder
    wrote before `tcW` came back from Word in schema order, and the
    accepted view's cell gate refused the build over them. `w:tcPr`
    holds each child at most once, so their order says nothing; a
    changed VALUE still differs."""
    base = make_parts(_cells(*[(_SCRIPTED,)] * 5))
    view = make_parts(_cells(*[(_SCHEMA,)] * 5))
    lower = make_parts(_cells(*[(_SCHEMA.replace("bottom", "top"),)] * 5))

    assert cell_property_changes(base, view) == []
    (said,) = cell_property_changes(base, lower)
    assert said.startswith("cell properties: 5 cell(s) differ")


def _gridded(cols: tuple[int, ...] | None, *rows: tuple[int, ...],
             before: int = 0, extra: str = "") -> str:
    """A table on the grid `cols` (None: no `w:tblGrid`), each row's
    cells given by their `gridSpan`, every cell 900 dxa wide by `tcW`;
    `before` is each row's `w:gridBefore`, `extra` more of every cell's
    properties."""
    grid = ("" if cols is None else "<w:tblGrid>" + "".join(
        f'<w:gridCol w:w="{w}"/>' for w in cols) + "</w:tblGrid>")
    trpr = (f'<w:trPr><w:gridBefore w:val="{before}"/></w:trPr>'
            if before else "")

    def cell(span: int) -> str:
        pr = '<w:tcW w:w="900" w:type="dxa"/>' + (
            f'<w:gridSpan w:val="{span}"/>' if span > 1 else "") + extra
        return f"<w:tc><w:tcPr>{pr}</w:tcPr><w:p/></w:tc>"

    body = "".join("<w:tr>" + trpr + "".join(cell(s) for s in row)
                   + "</w:tr>" for row in rows)
    return f"<w:tbl>{grid}{body}</w:tbl><w:p/>"


def test_a_span_over_a_FINER_grid_covering_the_same_edges_is_the_same_cell():
    """BACKLOG S3 (2026-12-15), measured 2026-12-16. Word's Compare lays a
    changed table on a grid fine enough for both versions: le_aspir's
    rejected view spans two of its columns where the original spanned
    one, and the cell gate refused 76 cells over that alone — while a
    render of the original and of Word's own Reject All moved no word
    by 0.3 pt. The same edges are the same cell: 0-3000 and 3000-6000
    on both grids here."""
    base = make_parts(_gridded((3000, 3000), (1, 1), (1, 1)))
    view = make_parts(_gridded((1000, 2000, 3000), (2, 1), (2, 1)))

    assert cell_property_changes(base, view) == []


def test_a_span_covering_OTHER_edges_still_differs():
    """flops: the same re-grid left cells covering other edges, and
    Word's own Reject All printed those tables up to 116 pt off the
    original. The second cell's span now covers 1000-6000 against
    3000-6000: a change, in each row. (The first cell's properties are
    written identically, which the gate has always read as unchanged.)
    And a cell on the same edges whose OTHER properties changed is still
    a change."""
    base = make_parts(_gridded((3000, 3000), (1, 1), (1, 1)))
    moved = make_parts(_gridded((1000, 2000, 3000), (1, 2), (1, 2)))
    lower = make_parts(_gridded((1000, 2000, 3000), (2, 1), (2, 1),
                                extra='<w:vAlign w:val="bottom"/>'))

    (said,) = cell_property_changes(base, moved)
    (also,) = cell_property_changes(base, lower)

    assert said == ("cell properties: 2 cell(s) differ — table 1 row 1 "
                    "cell 2, table 1 row 2 cell 2")
    assert also.startswith("cell properties: 4 cell(s) differ")


@pytest.mark.parametrize("cols", [None, (3000,)],
                         ids=["no-grid", "grid-too-short"])
def test_a_span_with_NO_grid_to_read_it_on_still_differs(cols):
    """The edges settle a span only where the grid covers the cell. With
    no `w:tblGrid`, or one that ends inside the cell, there is nothing to
    read it on, and the span is compared as written."""
    base = make_parts(_gridded((1500, 1500), (1,)))
    view = make_parts(_gridded(cols, (2,)))

    (said,) = cell_property_changes(base, view)

    assert said.startswith("cell properties: 1 cell(s) differ")


def test_the_edges_start_after_the_row_s_GRID_BEFORE():
    """A row offset by `w:gridBefore` starts its first cell that many
    columns in: 1000-4000 and 4000-7000 on both grids here. Without the
    offset on the view, its spanning first cell covers 0-2000 and
    differs."""
    base = make_parts(_gridded((1000, 3000, 3000), (1, 1), before=1))
    view = make_parts(_gridded((1000, 1000, 2000, 3000), (2, 1), before=1))
    flush = make_parts(_gridded((1000, 1000, 2000, 3000), (2, 1)))

    assert cell_property_changes(base, view) == []
    assert cell_property_changes(base, flush) == [
        "cell properties: 1 cell(s) differ — table 1 row 1 cell 1"]
    assert _cell_edges(_gridded((1000, 3000, 3000), (1, 1), before=1)) == [
        [[(1000, 4000), (4000, 7000)]]]


def test_a_ONE_column_grid_is_a_grid_to_read_a_span_on():
    """The narrowest table there is: one column, 0-3000, which Compare
    re-grids as two. The cell covers the same edges, so its span is
    spelling here as on any wider grid."""
    base = make_parts(_gridded((3000,), (1,), (1,), (1,)))
    view = make_parts(_gridded((1000, 2000), (2,), (2,), (2,)))

    assert cell_property_changes(base, view) == []


@pytest.mark.parametrize("span", [3, 7], ids=["one-past", "well-past"])
def test_a_cell_that_runs_PAST_its_grid_is_compared_as_written(span):
    """Five columns, and a row that starts three in: a cell spanning
    three ends one column past the grid, one spanning seven well past
    it. Neither has edges to read, so the span is compared as written —
    and asking the grid for a column it does not have must not raise
    out of a build. Three and three share a bit, so `at + span` is not
    `at ^ span` or `at | span` here."""
    cols = (1000,) * 5
    base = make_parts(_gridded(cols, (span,), (span,), (span,), before=3))
    view = make_parts(_gridded(cols, (2,), (2,), (2,), before=3))

    assert cell_property_changes(base, base) == []
    (said,) = cell_property_changes(base, view)
    assert said.startswith("cell properties: 3 cell(s) differ")


def test_with_NO_grid_there_are_no_edges_whatever_the_span_says():
    """`w:gridSpan w:val="0"` is a span this package once wrote itself
    (body.py, the seventh sweep). On a table with no `w:tblGrid` such a
    cell would "end" at column 0 of a grid that is not there; it has no
    edges, like every other cell of a gridless table, so its span is
    compared as written against a zero-width column that would otherwise
    read as the same nothing."""
    zero = ('<w:tbl>{}<w:tr><w:tc><w:tcPr><w:gridSpan w:val="{}"/></w:tcPr>'
            "<w:p/></w:tc></w:tr></w:tbl><w:p/>")
    gridless = zero.format("", 0)
    hairline = zero.format('<w:tblGrid><w:gridCol w:w="0"/></w:tblGrid>', 1)

    assert _cell_edges(gridless) == [[[None]]]
    assert _cell_edges(hairline) == [[[(0, 0)]]]
    (said,) = cell_property_changes(make_parts(gridless),
                                    make_parts(hairline))
    assert said == "cell properties: 1 cell(s) differ — table 1 row 1 cell 1"


def test_a_CELL_PROPERTIES_only_refusal_does_not_blame_a_move():
    from docxkit.tracked import _structure_refusal

    # one view's lines, as each view's list holds them since 2026-12-15
    props = _structure_refusal(
        ["cell properties: 358 cell(s) differ — table 1 row 1",
         "cell properties: 360 cell(s) differ — table 2 row 1"])
    counts = _structure_refusal(["tbl: 4 -> 5",
                                 "cell properties: 3 cell(s)"])

    assert "not a move" in props and "moves=False" not in props
    assert "A move is the usual cause" in counts


def test_a_changed_cell_is_named_by_its_OWN_table_row_and_cell():
    """Past the first of each: `t ^ 1` and `t | 1` agree with `t + 1` at
    index 0 and nowhere after."""
    base = make_parts(_cells((_TOP,)) + _cells((_TOP, _TOP), (_TOP, _TOP)))
    view = make_parts(_cells((_TOP,)) + _cells((_TOP, _TOP), (_TOP, _BOTTOM)))

    assert cell_property_changes(base, view) == [
        "cell properties: 1 cell(s) differ — table 2 row 2 cell 2"]


@pytest.mark.parametrize(("changed", "tail"), [
    (4, "cell 4"),
    (5, "cell 4 and 1 more"),
    (9, "cell 4 and 5 more"),
], ids=["four-named", "one-more", "five-more"])
def test_the_first_FOUR_changed_cells_are_named_and_the_rest_counted(
        changed, tail):
    base = make_parts(_cells(tuple([_TOP] * 9)))
    view = make_parts(_cells(tuple([_BOTTOM] * changed
                                   + [_TOP] * (9 - changed))))

    (said,) = cell_property_changes(base, view)

    listed = ", ".join(f"table 1 row 1 cell {c}" for c in range(1, 5))
    assert said == (f"cell properties: {changed} cell(s) differ — "
                    + listed + tail.removeprefix("cell 4"))


def _marks(*names: str) -> str:
    return "".join(f'<w:bookmarkStart w:id="{i}" w:name="{n}"/>'
                   f'<w:bookmarkEnd w:id="{i}"/>'
                   for i, n in enumerate(names, 1))


def _field(instr: str) -> str:
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve">{instr}</w:instrText>'
            '</w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:t>1</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def test_a_lost_Ref_that_a_plain_REF_still_names_is_LOST():
    """`REF _Ref11` without `\\h`: not clickable, and still a field that
    prints "Error! Reference source not found." once its target goes."""
    base = make_parts(para(_marks("_Ref11") + run("x")))
    view = make_parts(para(run("x") + _field(" REF _Ref11 ")))

    assert "bookmarkStart: lost '_Ref11'" in bookmark_changes(base, view,
                                                              Counter())


def test_a_lost_Toc_a_PAGEREF_still_names_is_LOST_in_either_spelling():
    base = make_parts(para(_marks("_Toc22", "_Toc33") + run("x")))
    view = make_parts(para(run("x") + _field(' PAGEREF "_Toc22" \\h ')
                           + _field(" PAGEREF _Toc33 \\h ")))

    assert "bookmarkStart: lost '_Toc22', '_Toc33'" in bookmark_changes(
        base, view, Counter())


def test_a_referenced_Ref_that_was_KEPT_or_GAINED_is_not_lost():
    """`now < was`: a `_Ref` the view kept, or has one more of, is not
    lost however many fields name it."""
    base = make_parts(para(_marks("_Ref11") + _field(" REF _Ref11 ")))
    kept = make_parts(para(_marks("_Ref11") + _field(" REF _Ref11 ")))
    gained = make_parts(para(_marks("_Ref11", "_Ref11")
                             + _field(" REF _Ref11 ")))

    assert bookmark_changes(base, kept, Counter({"_Ref11": 1})) == []
    assert not any("lost" in line for line in bookmark_changes(
        base, gained, Counter({"_Ref11": 2})))


@pytest.mark.parametrize(("was", "other", "now", "gained"), [
    (1, 2, 3, True),        # one past what the witness explains
    (1, 2, 2, False),       # exactly what it explains
    (1, 4, 4, False),       # a larger allowance, used in full
], ids=["past-the-allowance", "at-it", "a-larger-one-used"])
def test_a_named_bookmark_GAINED_is_judged_by_what_the_witness_explains(
        was, other, now, gained):
    base = make_parts(para(_marks(*["Cite"] * was) + run("x")))
    view = make_parts(para(_marks(*["Cite"] * now) + run("x")))

    said = bookmark_changes(base, view, Counter({"Cite": other}))

    assert any("gained 'Cite'" in line for line in said) is gained


@pytest.mark.parametrize(("was", "other", "now", "flagged"), [
    (1, 1, 2, True),        # the witness allows none: one more is one too many
    (1, 2, 3, True),
    (1, 4, 4, False),
    (2, 3, 4, True),
    (1, 3, 2, False),       # inside the allowance, not at its edge
], ids=["no-allowance", "past-one", "a-larger-one-used", "base-of-two",
        "inside"])
def test_Word_s_own_names_are_judged_by_COUNT_within_the_allowance(
        was, other, now, flagged):
    base = make_parts(para(_marks(*[f"_Hlk{i}" for i in range(was)])
                           + run("x")))
    view = make_parts(para(_marks(*[f"_Hlk{9 + i}" for i in range(now)])
                           + run("x")))

    said = bookmark_changes(base, view, Counter({"_Hlk0": other}))

    assert any("Word's own _ names" in line for line in said) is flagged


# --- the survivors of the 2026-12-20 sweep, source lines past 1206 ----------
#
# What was left once the sweep's list was replayed against the two files
# its harness lacked (`test_revision.py`, `test_reject_properties.py`),
# and most of it one shape: a gate asked from one side. Two labels that
# sort either way round, a downgrade read from the view's side, a name
# the accept has FEWER of, a second moved block, a seventh lost
# bookmark, a stray that wraps a kept one.


def _link(anchor: str, label: str) -> str:
    return f'<w:hyperlink w:anchor="{anchor}">{run(label)}</w:hyperlink>'


def _mark(name: str, bid: int, *inside: str) -> str:
    return (f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            + "".join(inside) + f'<w:bookmarkEnd w:id="{bid}"/>')


def test_a_rename_pairs_the_SAME_words_and_no_others_in_either_order():
    """Paired on the label: a lost `Figure 2` and a gained `Table 9`
    are two findings, whichever of the two labels sorts first."""
    for lost, gained in (("Figure 2", "Table 9"), ("Table 9", "Figure 2")):
        base = make_parts(para(_mark("Old", 5), _link("Old", lost)))
        view = make_parts(para(_mark("New", 5), _link("New", gained)))

        text = reject_text(base, view)

        assert text.retargeted_links == []
        assert text.lost_links == [f"-> Old ({lost!r})"]
        assert text.gained_links == [f"-> New ({gained!r})"]


def _eq(text: str) -> str:
    return para(run("where "), _EQ.format(text))


def test_a_math_DOWNGRADE_is_not_beyond_math_from_either_side():
    """Both sides are downgraded before they are compared, so a view
    holding U+2212 where the baseline holds the hyphen is the same
    substitution read the other way — and a real change beside it is
    still beyond it."""
    minus, hyphen = _eq("a\u2212b"), _eq("a-b")

    for was, now in ((minus, hyphen), (hyphen, minus)):
        text = reject_text(make_parts(was), make_parts(now))

        assert not text.glyphs_equal(DOCUMENT)
        assert text.beyond_math == {}
    assert reject_text(make_parts(hyphen),
                       make_parts(_eq("a\u2212c"))).beyond_math


def test_a_name_the_accept_has_FEWER_of_is_no_duplicate():
    """Five copies in the clean copy, three after the accept: nothing
    was kept that the clean copy deleted, and nothing was duplicated."""
    clean = make_parts(para(_marks(*["Lee2010"] * 5), run("x")))
    accepted = make_parts(para(_marks(*["Lee2010"] * 3), run("x")))

    assert accepted_extras(clean, accepted) == []
    (said,) = accepted_extras(accepted, clean)
    assert "DUPLICATED" in said and "5 copies" in said and "has 3" in said


def _copies(*words: str) -> str:
    return "".join(_lee(50 + i, w) for i, w in enumerate(words))


def test_the_repair_drops_the_SURPLUS_of_a_name_the_clean_copy_has_thrice():
    """Five copies against three: two go, and they are the two on words
    the clean copy's copies do not mark."""
    clean = make_parts(_copies("One.", "Two.", "Three."))
    accepted = make_parts(_copies("Stray.", "One.", "Two.", "Astray.",
                                  "Three."))

    assert drop_kept_bookmarks(accepted, clean) == ["Lee2010"]

    assert bookmark_names(accepted) == bookmark_names(clean)
    assert _bookmark_marks(accepted[DOCUMENT].decode("utf-8")) == [
        ("Lee2010", "One."), ("Lee2010", "Two."), ("Lee2010", "Three.")]


def test_the_repair_names_and_touches_ONLY_a_name_with_copies_to_spare():
    """A name both hold once, and one the accept has FEWER of than the
    clean copy, are not the repair's: neither is returned and neither
    loses a copy."""
    clean = make_parts(para(_marks("Same2001", *["Fewer2003"] * 5),
                            run("x")))
    accepted = make_parts(para(_marks("Same2001", "Gone2005",
                                      *["Fewer2003"] * 3), run("x")))

    assert drop_kept_bookmarks(accepted, clean) == ["Gone2005"]
    assert bookmark_names(accepted) == Counter(Same2001=1, Fewer2003=3)


def test_of_copies_on_the_SAME_words_the_first_stays():
    """From the back: the first copy of a name is the one Word reads, so
    it is the last to go — among the strays and among the copies on the
    clean copy's own words alike."""
    clean = make_parts(_lee(7, "Lee, K. (2010)."))
    accepted = make_parts(
        _lee(50, "Stray.") + para(run("first:"))
        + _lee(51, "Lee, K. (2010).") + para(run("second:"))
        + _lee(52, "Lee, K. (2010).") + _lee(53, "Astray."))
    two_strays = make_parts(_lee(60, "Stray.") + para(run("then"))
                            + _lee(61, "Stray."))

    drop_kept_bookmarks(accepted, clean)
    drop_kept_bookmarks(two_strays, make_parts(_lee(7, "Stray.")))

    body = accepted[DOCUMENT].decode("utf-8")
    assert body.count("<w:bookmarkStart") == 1
    assert (body.index("first:") < body.index("<w:bookmarkStart")
            < body.index("second:"))
    body = two_strays[DOCUMENT].decode("utf-8")
    assert body.count("<w:bookmarkStart") == 1
    assert body.index("<w:bookmarkStart") < body.index("then")


def test_a_stray_that_ENDS_its_paragraph_is_written_back_dropped():
    """The repaired part is written whatever the text after the dropped
    tag sorts like: a stray closing a paragraph leaves `</w:p>` where
    its start stood, which sorts below it."""
    accepted = make_parts(para(run("Nagler, M. (2024)."),
                               _mark("ref_noone_2018", 41)))

    assert drop_kept_bookmarks(accepted, make_parts(_CLEAN)) == [
        "ref_noone_2018"]
    assert b"bookmark" not in accepted[DOCUMENT]


@pytest.mark.parametrize("kept_id", [3, 7], ids=["below", "above"])
def test_a_stray_WRAPPED_around_a_kept_bookmark_takes_its_OWN_end(kept_id):
    """Ends are paired to starts by id. The stray's start is followed
    first by the kept bookmark's end, whose id sorts below the stray's
    in one case and above it in the other."""
    clean = make_parts(para(run("See "), _mark("Kept2001", kept_id,
                                               run("Kept 2001")),
                            run(" and more.")))
    accepted = make_parts(para(_mark(
        "Stray1999", 5, run("See "),
        _mark("Kept2001", kept_id, run("Kept 2001")), run(" and more."))))

    assert drop_kept_bookmarks(accepted, clean) == ["Stray1999"]

    body = accepted[DOCUMENT].decode("utf-8")
    assert re.findall(r'<w:bookmark(Start|End) w:id="(\d+)"', body) == [
        ("Start", str(kept_id)), ("End", str(kept_id))]
    assert _bookmark_marks(body) == [("Kept2001", "Kept 2001")]


def test_each_bookmark_marks_its_OWN_words_when_one_sits_inside_another():
    body = para(_mark("Outer", 5, run("one "), _mark("Inner", 3, run("two")),
                      run(" three")),
                '<w:bookmarkStart w:id="9" w:name="Open"/>', run(" four"))

    assert _bookmark_marks(body) == [("Outer", "one two three"),
                                     ("Inner", "two"), ("Open", "")]


def test_what_the_clean_copy_ADDED_is_one_entry_for_each_extra_copy():
    """The stamp `validate` reads as its witness: additions only. A name
    the clean copy DELETED is no addition, and listing it would excuse a
    bookmark the reject gained."""
    original = make_parts(para(_marks("Gone1999", "Both2001"), run("x")))
    clean = make_parts(para(_marks("Both2001", "Both2001", "Both2001",
                                   "New2005"), run("x")))

    assert bookmark_additions(original, clean) == ["Both2001", "Both2001",
                                                   "New2005"]


_WHEN = 'w:author="Revision" w:date="2026-11-20T00:00:00Z"'


def _reinserted(names: list[str]) -> tuple[dict[str, bytes], list[str]]:
    """A redline in R19's shape for each of `names` — the labelled
    stretch deleted and written again, the bookmark on the inserted
    copy only — and what the reject side says of it."""
    original = make_parts("".join(
        para(run("See "), _mark(n, 100 + i, run(f"Work {i}")), run("."))
        for i, n in enumerate(names)))
    redline = make_parts("".join(
        para(dele(f"See Work {i}.", 300 + i),
             f'<w:ins w:id="{500 + i}" {_WHEN}>' + run("See ")
             + _mark(n, 100 + i, run(f"Work {i}")) + run(".") + "</w:ins>")
        for i, n in enumerate(names)))
    return redline, bookmark_changes(
        original, rejected_view(redline), original)


@pytest.mark.parametrize(("lost", "more"), [(6, ""), (7, " and 1 more"),
                                            (13, " and 7 more")])
def test_the_first_SIX_lost_bookmarks_are_shown_and_the_rest_COUNTED(
        lost, more):
    """Six, seven and thirteen: at six nothing is left to count, at
    seven one is, and thirteen is past the stretch (six to eleven) where
    `- 6` and `% 6` give one answer."""
    names = [f"Cite{i:02d}txt" for i in range(lost)]
    redline, diffs = _reinserted(names)

    cause = inserted_only_bookmarks(diffs, redline)

    shown = ", ".join(f"{n} ('Work {i}')" for i, n in enumerate(names[:6]))
    assert cause.startswith(
        f"Compare re-inserted the text carrying {shown}{more}: it deleted")


def test_a_bookmark_in_the_SECOND_moved_block_is_moved_too():
    """One `w:moveTo` opened and closed before it: the walk is back
    outside, and the next one opens around the bookmark."""
    original = make_parts(
        para(run("First moved."))
        + para(_mark("Lee2009txt", 3, run("Lee 2009")), run(" bounds."))
        + para(run("Kept.")))
    redline = make_parts(
        f'<w:p><w:moveTo w:id="40" {_WHEN}>' + run("First moved.")
        + "</w:moveTo></w:p>"
        + f'<w:p><w:moveTo w:id="41" {_WHEN}>'
        + _mark("Lee2009txt", 3, run("Lee 2009")) + run(" bounds.")
        + "</w:moveTo></w:p>" + para(run("Kept."))
        + f'<w:p><w:moveFrom w:id="42" {_WHEN}>' + run("First moved.")
        + "</w:moveFrom></w:p>"
        + f'<w:p><w:moveFrom w:id="43" {_WHEN}>' + run("Lee 2009 bounds.")
        + "</w:moveFrom></w:p>")
    diffs = bookmark_changes(original, rejected_view(redline), original)

    cause = inserted_only_bookmarks(diffs, redline)

    assert diffs == ["bookmarkStart: lost 'Lee2009txt'"]
    assert cause.startswith("Lee2009txt ('Lee 2009') sat on text the round "
                            "MOVED")
    assert "\n" not in cause


def _ending(*texts: str) -> dict[str, bytes]:
    return make_parts("".join(para(run(t)) for t in texts))


def test_the_final_paragraph_cause_QUOTES_both_last_paragraphs():
    """What was last and what is last now, each read off the END of its
    document — with a first paragraph the reject does bring back, and
    the two texts in either order."""
    for was_last, now_last in (("Note: Table A3.", "Note: Table 24."),
                               ("Note: Table 24.", "Note: Table A3.")):
        original = _ending("Opening.", "Middle.", was_last)
        revised = _ending("Opening, revised.", "Middle.", now_last)
        rejected = _ending("Opening.", "Middle.", "")

        cause = final_paragraph_cause(rejected, original, revised)

        assert cause.startswith(
            f"The body's FINAL paragraph changed ({was_last!r} was last, "
            f"{now_last!r} is now)")


def test_a_BLANK_final_paragraph_has_no_cause_and_a_blank_FIRST_one_has():
    """An empty last paragraph cannot be "brought back", so there is
    nothing to name; an empty FIRST one says nothing about the last."""
    blank_last = _ending("Opening.", "Middle.", "")
    blank_first = _ending("", "Middle.", "Note: Table A3.")
    rejected = _ending("Elsewhere.", "Other.")

    assert final_paragraph_cause(
        rejected, blank_last, _ending("Opening.", "New end.")) == ""
    assert final_paragraph_cause(
        rejected, blank_first, _ending("", "New end.")).startswith(
        "The body's FINAL paragraph changed ('Note: Table A3.' was last")
