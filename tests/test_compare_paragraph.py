"""The PARAGRAPH layer: indent, spacing, alignment, keep-with-next.

`compare` read run properties and never opened `w:pPr`, so a whole class
of edit passed every layer in silence. Measured 2026-08-29 on
Life_Expectancy's round-1 response letter, where a classifier bug in the
paper's typesetting script gave 7 reference entries body spacing instead
of a hanging indent:

    A (shipped)   spacing=(0, 60, 240)   ind=(left 360, hanging 360)
    B (rebuilt)   spacing=(0, 120, 240)  ind=None

    docxkit compare A B --expect-clean
    REAL change locations (excl. glyph): 0
    EXPECT-CLEAN OK: build matches the user's content

Seven paragraphs of a reference list lost their hanging indent and the
authoritative gate said the documents match.

Resolved through the style cascade, like size and colour and for the
same reason: Word deletes a direct property equal to the inherited one,
so a layer comparing what is STATED reports differences between
documents that render identically — and half this file is about not
doing that. A gate that cries wolf on every rebuild is turned off within
a round, and then it is not a gate.
"""
from __future__ import annotations

import contextlib
import io

import pytest
from conftest import make_parts, write

from docxkit.compare import compare, render

STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<w:styles xmlns:w="http://schemas.openxmlformats.org/'
          'wordprocessingml/2006/main"><w:docDefaults><w:pPrDefault>'
          '<w:pPr><w:spacing w:after="160" w:line="259"/></w:pPr>'
          "</w:pPrDefault><w:rPrDefault><w:rPr>"
          # a letter-spacing default, which is a `w:spacing` too: the
          # paragraph layer must not answer for the RUN default when the
          # paragraph default is the question
          '<w:spacing w:val="20"/><w:sz w:val="24"/></w:rPr>'
          "</w:rPrDefault></w:docDefaults>"
          '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
          "<w:pPr/></w:style>"
          '<w:style w:type="paragraph" w:styleId="Reference">'
          '<w:pPr><w:spacing w:before="0" w:after="60" w:line="240"/>'
          '<w:ind w:left="360" w:hanging="360"/></w:pPr></w:style>'
          '<w:style w:type="paragraph" w:styleId="RefBased">'
          '<w:basedOn w:val="Reference"/><w:pPr/></w:style>'
          "</w:styles>")

TEXT = ("Ravallion, M. (2016). The Economics of Poverty. "
        "Oxford University Press.")


def _para(ppr: str = "", *, text: str = TEXT) -> str:
    props = f"<w:pPr>{ppr}</w:pPr>" if ppr else ""
    return f"<w:p>{props}<w:r><w:t>{text}</w:t></w:r></w:p>"


def _pair(tmp_path, a_body: str, b_body: str, *, styles: str | None = STYLES):
    """Two documents differing only in what the test is about."""
    extra = {"word/styles.xml": styles} if styles else {}
    return (write(tmp_path / "a.docx", make_parts(a_body, extra=extra)),
            write(tmp_path / "b.docx", make_parts(b_body, extra=extra)))


def _rendered(report) -> tuple[int, str]:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = render(report, expect_clean=True)
    return code, buf.getvalue()


# ------------------------------------------------- what it must SEE ------


def test_a_reference_list_that_lost_its_hanging_indent_fails_the_gate(
        tmp_path):
    """The measured case, end to end. Every other layer is clean: the
    words are identical, the runs are identical, and until this layer
    existed the report read `REAL change locations: 0`."""
    shipped = _para('<w:spacing w:before="0" w:after="60" w:line="240"/>'
                    '<w:ind w:left="360" w:hanging="360"/>')
    rebuilt = _para('<w:spacing w:before="0" w:after="120" w:line="240"/>')

    report = compare(*_pair(tmp_path, shipped, rebuilt))

    assert report["text"] == [], "the words never moved"
    assert report["format"] == [], "nor the run properties"
    (entry,) = report["paragraph"]
    assert set(entry["from"]) == {"indent left 360", "indent hanging 360",
                                  "spacing after 60"}
    assert entry["to"] == ["spacing after 120"]
    assert entry["context"].startswith("Ravallion")

    code, out = _rendered(report)
    assert code == 1, "--expect-clean must FAIL on it"
    assert "PARAGRAPH" in out and "indent hanging 360" in out


def test_an_alignment_change_is_reported(tmp_path):
    report = compare(*_pair(tmp_path, _para('<w:jc w:val="both"/>'),
                            _para('<w:jc w:val="left"/>')))

    (entry,) = report["paragraph"]
    assert entry["from"] == ["align both"] and entry["to"] == ["align left"]


def test_a_lost_keepNext_is_reported(tmp_path):
    """A caption that stops travelling with its table is a page-break
    defect nobody sees until the PDF, and it is one deleted element."""
    report = compare(*_pair(tmp_path, _para("<w:keepNext/>"), _para()))

    (entry,) = report["paragraph"]
    assert entry["from"] == ["keepNext"] and entry["to"] == []


def test_the_layer_reads_every_PART_a_reader_sees(tmp_path):
    """A footnote's indent is a footnote's indent. The FORMAT layer was
    widened past the body on 2026-08-06 and this one starts there."""
    from conftest import notes

    body = _para()
    note_a = ('<w:footnote w:id="2"><w:p><w:pPr><w:ind w:left="360"/>'
              "</w:pPr><w:r><w:t>A note.</w:t></w:r></w:p></w:footnote>")
    note_b = note_a.replace('w:left="360"', 'w:left="720"')
    extra_a = {"word/styles.xml": STYLES,
               "word/footnotes.xml": notes("footnotes", note_a)}
    extra_b = {"word/styles.xml": STYLES,
               "word/footnotes.xml": notes("footnotes", note_b)}
    a = write(tmp_path / "a.docx", make_parts(body, extra=extra_a))
    b = write(tmp_path / "b.docx", make_parts(body, extra=extra_b))

    (entry,) = compare(a, b)["paragraph"]

    assert entry["part"] == "footnotes"
    assert entry["from"] == ["indent left 360"]


HEADINGS = STYLES.replace(
    "</w:styles>",
    '<w:style w:type="paragraph" w:styleId="Heading2">'
    '<w:pPr><w:keepNext/><w:spacing w:before="200" w:after="120"/>'
    "</w:pPr></w:style></w:styles>")


def test_a_heading_DEMOTED_to_body_is_a_style_change_AND_structure(tmp_path):
    """mb5, 2026-11-27: "5.2 Identification at the cutoff" lost
    `Heading2`, and the paragraph layer listed the resolved spacing that
    moved — beside a real spacing tweak — and never said the style had.
    The paper no longer had a section 5.2 and nothing said so."""
    heading = _para('<w:pStyle w:val="Heading2"/>',
                    text="5.2 Identification at the cutoff")
    body = _para('<w:jc w:val="both"/>',
                 text="5.2 Identification at the cutoff")

    report = compare(*_pair(tmp_path, heading, body, styles=HEADINGS))

    (entry,) = report["paragraph"]
    assert entry["from"][0] == "style Heading2", entry
    assert entry["to"][0] == "style Normal", entry
    assert "keepNext" in entry["from"]
    (moved,) = report["structure"]
    assert moved["type"] == "HEADING LOST (was level 2)"
    assert moved["text"].startswith("5.2 Identification")
    code, out = _rendered(report)
    assert code == 1 and "HEADING LOST" in out


@pytest.mark.parametrize(("before", "after", "label"), [
    ("", '<w:pStyle w:val="Heading2"/>', "HEADING ADDED (level 2)"),
    ('<w:pStyle w:val="Heading2"/>', '<w:outlineLvl w:val="0"/>',
     "HEADING LEVEL 2 -> 1"),
], ids=["promoted", "re-levelled"])
def test_a_heading_GAINED_or_RE_LEVELLED_is_structure_too(tmp_path, before,
                                                           after, label):
    report = compare(*_pair(tmp_path, _para(before, text="Data"),
                            _para(after, text="Data"), styles=HEADINGS))

    assert [s["type"] for s in report["structure"]] == [label]


@pytest.mark.parametrize(("before", "after", "labels"), [
    ("", '<w:outlineLvl w:val="9"/>', []),
    ('<w:pStyle w:val="Heading2"/>',
     '<w:pStyle w:val="Heading2"/><w:outlineLvl w:val="9"/>',
     ["HEADING LOST (was level 2)"]),
], ids=["body-text-stays-body", "heading-set-to-body-text"])
def test_outline_level_NINE_is_BODY_TEXT_in_the_structure_layer(
        tmp_path, before, after, labels):
    """`w:outlineLvl w:val="9"` is Word's "Body Text": a paragraph set to
    it is out of the outline. Read as a level, one stayed prose was
    reported HEADING ADDED (level 6), and a heading set to body text
    HEADING LEVEL 2 -> 6 (review, 2026-12-15)."""
    report = compare(*_pair(tmp_path, _para(before, text="Data"),
                            _para(after, text="Data"), styles=HEADINGS))

    assert [s["type"] for s in report["structure"]] == labels


def test_a_restyle_that_renders_the_same_still_NAMES_the_style(tmp_path):
    """`RefBased` resolves to every property `Reference` has, so the
    resolved claims are equal, and a style swap was invisible here."""
    report = compare(*_pair(tmp_path, _para('<w:pStyle w:val="Reference"/>'),
                            _para('<w:pStyle w:val="RefBased"/>')))

    (entry,) = report["paragraph"]
    assert entry["from"] == ["style Reference"]
    assert entry["to"] == ["style RefBased"]
    assert report["structure"] == []


# ----------------------------------------- what it must NOT cry wolf on --


def test_naming_the_DEFAULT_style_and_naming_none_are_the_same(tmp_path):
    """A paragraph with no `w:pStyle` IS in the default style; Word
    writes `Normal` on some saves and nothing on others."""
    report = compare(*_pair(tmp_path, _para('<w:pStyle w:val="Normal"/>'),
                            _para()))

    assert report["paragraph"] == []
    assert report["structure"] == []


def test_a_value_INHERITED_on_one_side_and_stated_on_the_other_is_equal(
        tmp_path):
    """The reason this resolves rather than reads. Word deletes a direct
    property equal to the inherited one on save, so the same reference
    entry — styled `Reference`, which states the hanging indent — comes
    back from a round-trip with its own copy gone. Both render the same
    page; a stated-value comparison calls it a change every time."""
    states_it = _para('<w:pStyle w:val="Reference"/>'
                      '<w:spacing w:before="0" w:after="60" w:line="240"/>'
                      '<w:ind w:left="360" w:hanging="360"/>')
    inherits_it = _para('<w:pStyle w:val="Reference"/>')

    report = compare(*_pair(tmp_path, states_it, inherits_it))

    assert report["paragraph"] == []
    assert _rendered(report)[0] == 0


def test_a_value_inherited_along_a_basedOn_chain_is_equal(tmp_path):
    """`RefBased` sets nothing and is based on `Reference`. A resolver
    that stopped at the named style would report every paragraph in a
    derived style as having lost the properties it renders with."""
    report = compare(*_pair(tmp_path, _para('<w:pStyle w:val="RefBased"/>'),
                            _para('<w:pStyle w:val="RefBased"/>'
                                  '<w:ind w:left="360" w:hanging="360"/>')))

    assert report["paragraph"] == []


def test_the_strict_and_transitional_spellings_of_an_indent_agree(tmp_path):
    """`w:start`/`w:end` is strict OOXML for `w:left`/`w:right`. A
    document saved by one Word and rebuilt by another renders
    identically, and reporting `indent start 360` -> `indent left 360`
    would be this layer crying wolf on the day it arrived."""
    report = compare(*_pair(tmp_path, _para('<w:ind w:left="360"/>'),
                            _para('<w:ind w:start="360"/>')))

    assert report["paragraph"] == []


def test_one_attribute_stated_directly_KEEPS_the_others_from_the_style(
        tmp_path):
    """Word merges `w:ind` and `w:spacing` attribute by attribute, not
    element by element: a paragraph that states only `before` still gets
    its style's `after` and `line`. Resolved as whole elements, that
    paragraph reads as having lost them — and against the twin that
    states all three it comes back as a difference between two identical
    pages. Found writing this layer, on the first pair that tried it."""
    states_one = _para('<w:spacing w:before="240"/>')
    states_all = _para('<w:spacing w:before="240" w:after="160" '
                       'w:line="259"/>')

    report = compare(*_pair(tmp_path, states_one, states_all))

    assert report["paragraph"] == []


def test_the_paragraph_marks_own_run_spacing_does_not_answer_for_it(
        tmp_path):
    """`w:pPr` nests the paragraph mark's `w:rPr`, and that carries a
    `w:spacing` of its own — the LETTER spacing of a run, which states
    none of `before`/`after`/`line`. A walk that stopped at the first
    `w:spacing` it found would read the paragraph as stating no spacing
    at all and never reach the document default."""
    with_mark = _para('<w:ind w:left="360"/>'
                      '<w:rPr><w:spacing w:val="20"/></w:rPr>')
    without = _para('<w:ind w:left="360"/>')

    report = compare(*_pair(tmp_path, with_mark, without))

    assert report["paragraph"] == []


def test_a_property_stated_as_ZERO_and_one_not_stated_are_the_same_page(
        tmp_path):
    report = compare(*_pair(tmp_path, _para('<w:spacing w:before="0"/>'),
                            _para()))

    assert report["paragraph"] == []


BARE_STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
               '<w:styles xmlns:w="http://schemas.openxmlformats.org/'
               'wordprocessingml/2006/main"><w:docDefaults><w:pPrDefault/>'
               "</w:docDefaults>"
               '<w:style w:type="paragraph" w:default="1" '
               'w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
               "</w:styles>")


def test_LEFT_and_SINGLE_stated_and_not_stated_at_all_are_the_same_page(
        tmp_path):
    """Month_of_birth R13: Word's Accept All deleted `jc left` and
    `line 240` from 80 captions and notes whose styles state neither,
    and this layer reported all 80 — while Word read every one as left
    and single in both files. With nothing stated anywhere, those ARE
    the layout, as zero is for `before`."""
    stated = _para('<w:spacing w:after="0" w:line="240" w:lineRule="auto"/>'
                   '<w:jc w:val="left"/>')
    report = compare(*_pair(tmp_path, stated, _para(), styles=BARE_STYLES))

    assert report["paragraph"] == []


@pytest.mark.parametrize("ppr, claim, other", [
    ('<w:jc w:val="both"/>', "align both", ["align left"]),
    # twelve points EXACT, not single: the rule is what moved
    ('<w:spacing w:line="240" w:lineRule="exact"/>',
     "spacing lineRule exact", []),
    ('<w:spacing w:line="360"/>', "spacing line 360", ["spacing line 240"]),
])
def test_a_layout_that_is_NOT_the_default_still_fails_the_gate(
        tmp_path, ppr, claim, other):
    report = compare(*_pair(tmp_path, _para(ppr), _para(),
                            styles=BARE_STYLES))

    (entry,) = report["paragraph"]
    assert claim in entry["from"] and entry["to"] == other


def test_LEFT_over_a_JUSTIFIED_style_is_still_a_difference(tmp_path):
    """Dropping `left` is only harmless when nothing else is stated: over
    a style saying `both`, the paragraph that lost it is justified."""
    styles = BARE_STYLES.replace(
        "</w:styles>", '<w:style w:type="paragraph" w:styleId="Note">'
        '<w:pPr><w:jc w:val="both"/></w:pPr></w:style></w:styles>')
    note = '<w:pStyle w:val="Note"/>'
    report = compare(*_pair(tmp_path, _para(note + '<w:jc w:val="left"/>'),
                            _para(note), styles=styles))

    (entry,) = report["paragraph"]
    assert entry["from"] == ["align left"] and entry["to"] == ["align both"]


def test_a_toggle_turned_OFF_is_not_a_toggle_turned_on(tmp_path):
    """`<w:keepNext w:val="0"/>` is Word switching an inherited one off.
    Read as presence-means-yes it makes the paragraph that switched it
    off report as the one that switched it on — and then the pair that
    really differs reads as equal."""
    report = compare(*_pair(tmp_path, _para('<w:keepNext w:val="0"/>'),
                            _para()))

    assert report["paragraph"] == []


def test_without_a_styles_part_the_layer_says_nothing(tmp_path):
    """Silence rather than a guess, the same answer the size and colour
    layer gives: with nothing to resolve THROUGH, the redundant-
    declaration case above would report on every round-trip."""
    report = compare(*_pair(tmp_path, _para('<w:ind w:left="360"/>'),
                            _para(), styles=None))

    assert report["paragraph"] == []


def test_the_pPrChange_snapshot_is_not_read_as_the_LIVE_properties(
        tmp_path):
    """A tracked formatting change stores the OLD properties nested
    inside the new ones. Reading the whole blob answers about the past —
    and on a redline against its own clean copy, every tracked
    indent change would then report backwards."""
    tracked = _para('<w:ind w:left="720"/>'
                    '<w:pPrChange w:id="9" w:author="R" w:date="2026-01-01T'
                    '00:00:00Z"><w:pPr><w:ind w:left="360"/></w:pPr>'
                    "</w:pPrChange>")
    plain = _para('<w:ind w:left="720"/>')

    assert compare(*_pair(tmp_path, tracked, plain))["paragraph"] == []


def test_an_EMPTY_paragraph_before_one_does_not_take_its_properties(
        tmp_path):
    """`<w:p w14:paraId="…"/>` is how Word writes an empty paragraph,
    and the comparison's own walk used to swallow it together with the
    paragraph after it — `<w:p[ >]` excludes `<w:pPr` and the bare
    `<w:p/>`, not this. The merged element's first child is another
    `w:p`, so the real paragraph read as stating no properties at all.

    Found on LI5.docx against LI6.docx, whose "References" headings
    carry byte-identical `w:pPr` and were reported as differing."""
    empty = '<w:p w14:paraId="7C02449E" w14:textId="77777777"/>'
    styled = _para('<w:ind w:left="432" w:hanging="432"/>')

    report = compare(*_pair(tmp_path, empty + styled, styled))

    assert report["paragraph"] == [], report["paragraph"]


def test_identical_documents_have_nothing_on_the_layer(tmp_path):
    body = (_para('<w:pStyle w:val="Reference"/>')
            + _para('<w:jc w:val="both"/><w:keepNext/>', text="Second.")
            + _para(text="Third."))

    report = compare(*_pair(tmp_path, body, body))

    assert report["paragraph"] == []
    assert _rendered(report)[0] == 0


# --- the whole sweep of 2026-09-15 ------------------------------------


def test_EVERY_presence_property_is_read_and_not_just_the_first(tmp_path):
    """Four of the seven properties are read by PRESENCE rather than by
    value, and the walk has to reach all four. `keepNext` is the first of
    them, so a walk that stopped there would report a paragraph that lost
    `keepLines`, `pageBreakBefore` and `contextualSpacing` as having lost
    nothing at all — and every one of those three is a page-break
    decision, which shows in the PDF and nowhere else.

    All four on one paragraph, because the walk is per property: the
    tests above take them one at a time, and one at a time is exactly
    what a stop after the first cannot be seen through.
    """
    every = _para("<w:keepNext/><w:keepLines/><w:pageBreakBefore/>"
                  "<w:contextualSpacing/>")

    report = compare(*_pair(tmp_path, every, _para()))

    (entry,) = report["paragraph"]
    assert set(entry["from"]) == {"keepNext", "keepLines", "pageBreakBefore",
                                  "contextualSpacing"}
    assert entry["to"] == []


# --- the DATA census of 2026-09-18 -------------------------------------
#
# Cosmic-ray plans no mutant on a tuple's members or a regex's
# alternatives, so a module whose behaviour lives in data reads as well
# held at any survival rate. Taking each member of `_compare_read`'s data
# out one at a time, 39 of 44 were pinned by the suite; four of the five
# that were not are below. (The fifth, "footer" in `_PART_RANK`, cannot
# change an answer: it is the LAST rank, and a stem that matches nothing
# sorts at `len(_PART_RANK)` — one place further along an order that has
# nothing else in it. `TEXT_PART_RE` admits no stem outside that tuple.)


@pytest.mark.parametrize("off", ["0", "false", "off", "none"])
def test_a_toggle_turned_OFF_reads_as_off_however_Word_spells_it(tmp_path,
                                                                 off):
    """`_OFF` is the set of things OOXML writes for "not on", and three of
    its four members — false, off, none — could be deleted with the whole
    suite green. Only `w:val="0"` was pinned.

    A dropped member reads that spelling as ON, so the paragraph that
    switched `keepNext` OFF is reported as the one that switched it on,
    and the reader is sent to the wrong side of the diff. ST_OnOff admits
    all four spellings and Word has written more than one of them across
    versions, which is why the set holds four.
    """
    turned_off = _para(f'<w:keepNext w:val="{off}"/>')

    report = compare(*_pair(tmp_path, turned_off, _para()))

    assert report["paragraph"] == [], f'w:val="{off}" read as ON'


def test_an_indent_in_the_NEW_attribute_names_is_the_SAME_property(tmp_path):
    """`_ATTR_ALIAS` folds OOXML's `w:start`/`w:end` onto the older
    `w:left`/`w:right`, and the `end` half could be deleted with nothing
    failing.

    Word writes either spelling depending on the version that saved the
    file, so a build and an author copy routinely disagree in spelling
    and agree on the page. Unaliased, "indent end 720" against "indent
    right 720" is a PARAGRAPH difference on a document nobody edited —
    the crying wolf this layer's own docstring says it exists to avoid.
    """
    old = _para('<w:ind w:left="360" w:right="720"/>')
    new = _para('<w:ind w:start="360" w:end="720"/>')

    report = compare(*_pair(tmp_path, old, new))

    assert report["paragraph"] == [], report["paragraph"]


# --------------------------------------------- a picture has no text ------

_DRAWING = ('<w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxml'
            'formats.org/drawingml/2006/wordprocessingDrawing"/>'
            '</w:drawing></w:r>')


def _figure(ppr: str = "") -> str:
    props = f"<w:pPr>{ppr}</w:pPr>" if ppr else ""
    return f"<w:p>{props}{_DRAWING}</w:p>"


def _exhibits(*aligns: str, order: tuple[int, ...] = (0, 1, 2)) -> str:
    """Three figures, each over its own caption, in `order`."""
    out = []
    for k in order:
        jc = f'<w:jc w:val="{aligns[k]}"/>' if aligns[k] else ""
        out.append(_figure(jc)
                   + _para(text=f"Figure {k + 1}. Panel number {k + 1}"))
    return _para(text="Results are shown below.") + "".join(out)


def test_a_figure_the_author_CENTRED_fails_the_gate(tmp_path):
    """The only edit of an author's save (LFP_Inflows_ECA, 2026-12-01):
    Figure 2's drawing paragraph went from the inherited `both` to
    `center`. A paragraph holding only a drawing has no text, so the
    text-matched PARAGRAPH layer never paired it, and the report said
    `PARAGRAPH (none)`."""
    report = compare(*_pair(tmp_path, _exhibits("", "", ""),
                            _exhibits("", "center", "")))

    (entry,) = report["paragraph"]
    assert entry["from"] == ["align left"] and entry["to"] == ["align center"]
    assert "Figure 2" in entry["context"], "it must say WHICH figure"
    assert report["text"] == [] and report["structure"] == []

    code, out = _rendered(report)
    assert code == 1, "--expect-clean must FAIL on it"
    assert "align center" in out


def test_a_figure_in_the_BODY_reads_as_it_did_before_parts(tmp_path):
    """The body keeps an unlabelled report: an entry about a figure in
    the body carries no `part`, as every other body entry does not, and
    is the context and the two sides and nothing else."""
    report = compare(*_pair(tmp_path, _exhibits("", "", ""),
                            _exhibits("", "", "center")))

    assert report["paragraph"] == [{
        "context": "<picture above: Figure 3. Panel number 3>",
        "from": ["align left"], "to": ["align center"]}]


@pytest.mark.parametrize(("before", "after"), [
    ("", "<w:keepNext/>"), ("<w:keepNext/>", "")],
    ids=["gained", "lost"])
def test_a_figure_that_only_GAINED_or_only_LOST_a_property_is_reported(
        tmp_path, before, after):
    """Keep-with-next switched on, or off, on a picture's paragraph, and
    nothing else touched: one side's properties are then a SUBSET of the
    other's, which is not the same as their being equal. Centring a
    figure replaces one alignment with another and cannot tell the two
    apart; a property that is simply there on one side can."""
    def body(ppr: str) -> str:
        return (_para(text="Results are shown below.") + _figure()
                + _para(text="Figure 1. Panel number 1") + _figure(ppr)
                + _para(text="Figure 2. Panel number 2") + _figure()
                + _para(text="Figure 3. Panel number 3"))

    (entry,) = compare(*_pair(tmp_path, body(before), body(after)))[
        "paragraph"]

    assert "Figure 2" in entry["context"]
    assert (entry["from"], entry["to"]) == (
        (["keepNext"], []) if before else ([], ["keepNext"]))


def test_a_figure_whose_caption_is_NEW_does_not_hide_the_ones_after_it(
        tmp_path):
    """Figure 1 was renumbered in the same save that centred Figure 3. A
    figure whose caption has no twin is left unpaired — MEDIA and
    STRUCTURE speak for it — and the walk goes on to the next figure;
    stopping there would have passed the gate on every figure below the
    first recaptioned one."""
    def body(first: str, last: str) -> str:
        return (_figure() + _para(text=first)
                + _figure() + _para(text="Figure 2. Panel number 2")
                + _figure(last) + _para(text="Figure 3. Panel number 3"))

    report = compare(*_pair(
        tmp_path, body("Figure 1. Panel number 1", ""),
        body("Figure A1. Moved to the appendix", '<w:jc w:val="center"/>')))

    (entry,) = report["paragraph"]
    assert "Figure 3" in entry["context"]
    assert entry["to"] == ["align center"]


def test_figures_REORDERED_with_their_captions_are_not_a_change(tmp_path):
    """Paired by caption, not by position: three figures that travel
    with their captions, alignment untouched, are no PARAGRAPH change,
    even where each lands beside a figure set differently."""
    aligns = ("center", "", "right")

    report = compare(*_pair(tmp_path, _exhibits(*aligns),
                            _exhibits(*aligns, order=(2, 0, 1))))

    assert report["paragraph"] == [], report["paragraph"]


def test_a_picture_inline_IN_PROSE_is_left_to_the_text_layers(tmp_path):
    """A paragraph with words and a drawing is text-matched already;
    pairing it again by caption would report its alignment twice."""
    prose = ("<w:p><w:pPr>{}</w:pPr><w:r><w:t>Seen here</w:t></w:r>"
             + _DRAWING + "</w:p>")

    report = compare(*_pair(tmp_path,
                            prose.format('<w:jc w:val="left"/>'),
                            prose.format('<w:jc w:val="center"/>')))

    assert len(report["paragraph"]) == 1


def test_a_figure_in_a_TABLE_CELL_says_which_cell_and_its_new_style(
        tmp_path):
    """Exhibit grids put each panel in a cell; the entry must say which
    cell, and a figure moved to another paragraph style says so first."""
    def grid(figure: str) -> str:
        cells = [figure, _para(text="Figure 1. Panel A"),
                 _para(text="Notes: three panels.")]
        return ("<w:tbl>" + "".join(f"<w:tr><w:tc>{c}</w:tc></w:tr>"
                                    for c in cells) + "</w:tbl>")

    report = compare(*_pair(tmp_path, grid(_figure()),
                            grid(_figure('<w:pStyle w:val="Reference"/>'))))

    (entry,) = report["paragraph"]
    assert entry["from"][0] == "style Normal"
    assert entry["to"][0] == "style Reference"
    assert entry["at"].startswith("table 1 r1"), entry


def test_a_figure_in_a_HEADER_names_its_part(tmp_path):
    from conftest import NS
    def header(ppr: str) -> str:
        return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                f"<w:hdr {NS}>{_figure(ppr)}{_para(text='Working paper')}"
                f"{_para(text='Draft of 2 December')}</w:hdr>")
    body = _para(text="Body text.")
    a = write(tmp_path / "a.docx", make_parts(body, extra={
        "word/styles.xml": STYLES,
        "word/header1.xml": header('<w:jc w:val="left"/>')}))
    b = write(tmp_path / "b.docx", make_parts(body, extra={
        "word/styles.xml": STYLES,
        "word/header1.xml": header('<w:jc w:val="right"/>')}))

    (entry,) = compare(a, b)["paragraph"]
    assert entry["part"] == "header1"
    assert entry["context"] == "<picture above: Working paper>"


def _panels(*aligns: str) -> str:
    """ONE figure: a panel row per entry of `aligns`, each in its own
    paragraph, over a single caption."""
    rows = "".join(_figure(f'<w:jc w:val="{jc}"/>' if jc else "")
                   for jc in aligns)
    return (_para(text="Results are shown below.") + rows
            + _para(text="Figure 1. Three panels of one outcome"))


@pytest.mark.parametrize("row", range(3))
def test_each_ROW_of_a_figure_is_compared_with_its_own_row(tmp_path, row):
    """Three panel rows share one caption, so the caption alone is one
    key for three paragraphs — and a key held three times keeps only the
    last paragraph filed under it. The author centring the first or the
    second row is then an edit no layer sees: the rows are paired by
    their place under the caption as well, whichever row it was.
    """
    edited = ["", "", ""]
    edited[row] = "center"

    report = compare(*_pair(tmp_path, _panels("", "", ""), _panels(*edited)))

    (entry,) = report["paragraph"]
    assert entry["from"] == ["align left"] and entry["to"] == ["align center"]
    assert "Figure 1" in entry["context"]


def test_a_picture_in_PROSE_does_not_end_the_search_for_figures(tmp_path):
    """A paragraph with words and a drawing — an icon in a sentence —
    is the text layers' and is stepped over; the figures after it are
    still figures. Stopping at it, every figure below the first inline
    picture of the part went back to being unpaired, and the author's
    centred Figure 2 to `PARAGRAPH (none)`.
    """
    inline = ("<w:p><w:r><w:t>Marked with this sign</w:t></w:r>"
              + _DRAWING + "</w:p>")

    report = compare(*_pair(tmp_path, inline + _exhibits("", "", ""),
                            inline + _exhibits("", "center", "")))

    (entry,) = report["paragraph"]
    assert entry["to"] == ["align center"]
    assert "Figure 2" in entry["context"]
