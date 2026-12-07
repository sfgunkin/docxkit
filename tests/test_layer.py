"""`layer`: a tracked round on top of another author's pending revisions.

LFP_Inflows, Decision C (2026-11-08): seven revisions pending by another
author, and a round of its own to add. Compare would have flattened the
seven, so the paper hand-rolled `docx_tracked.py`; this is that vehicle
in docxkit, held to the check the paper ran by hand — reject this
author's marks and get the input back.
"""
from __future__ import annotations

import re

import pytest
from conftest import make_parts, para, run

from docxkit import revisions
from docxkit._xml import PARA_RE, visible_text
from docxkit.layer import Layer, LayerError

ME, THEM = "Michael Lokshin", "Earlier Reviser"
DATE = "2026-12-02T00:00:00Z"


def _theirs(kind: str, text: str, rid: int) -> str:
    tag = "delText" if kind == "del" else "t"
    return (f'<w:{kind} w:id="{rid}" w:author="{THEM}" w:date="{DATE}">'
            f"<w:r><w:{tag}>{text}</w:{tag}></w:r></w:{kind}>")


def _doc() -> dict[str, bytes]:
    """Three paragraphs; the second carries THEIR pending insertion and
    deletion, the third a citation link."""
    return make_parts(
        para(run("Employment rose by 3 percent in 2020."))
        + para(run("Wages ") + _theirs("del", "fell", 7)
               + _theirs("ins", "rose", 8) + run(" in every region."))
        + para(run("As "),
               '<w:hyperlink w:anchor="Card1999"><w:r><w:t>Card (1999)'
               "</w:t></w:r></w:hyperlink>",
               run(" shows, the effect is small.")))


def _body(parts: dict[str, bytes]) -> str:
    return parts["word/document.xml"].decode("utf-8")


def _accepted_texts(parts: dict[str, bytes]) -> list[str]:
    return [visible_text(m.group(0)) for m in PARA_RE.finditer(
        revisions.accept(_body(parts)))]


def test_a_replacement_is_layered_and_THEIR_marks_survive():
    layer = Layer(_doc(), ME, date=DATE)
    layer.replace("rose by 3 percent", "3", "4")

    out = layer.finish()

    assert _accepted_texts(out)[0] == "Employment rose by 4 percent in 2020."
    xml = _body(out)
    assert xml.count(f'w:author="{THEM}"') == 2, "their two marks untouched"
    assert layer.counts() == {"del": 1, "ins": 1}
    # rejecting MY round gives the input back; theirs still pending
    back = revisions.reject(xml, where=revisions.by_author(ME))
    assert back.count(f'w:author="{THEM}"') == 2
    assert visible_text(back) == visible_text(_body(_doc()))


def test_an_edit_changes_ONLY_the_paragraph_it_edits():
    before = _body(_doc())
    layer = Layer(_doc(), ME, date=DATE)
    layer.replace("in 2020", "2020", "2021")

    after = _body(layer.finish())

    paras_before = [m.group(0) for m in PARA_RE.finditer(before)]
    paras_after = [m.group(0) for m in PARA_RE.finditer(after)]
    assert paras_before[1:] == paras_after[1:]
    head = PARA_RE.search(before)
    assert head is not None
    assert after.startswith(before[:head.start()])
    assert after.endswith(before[before.rindex("</w:p>"):])


def test_a_deletion_across_THREE_runs_keeps_what_stood_between_them():
    parts = make_parts(para(
        run("The first "), '<w:bookmarkStart w:id="1" w:name="x"/>',
        run("middle "), '<w:bookmarkEnd w:id="1"/>', run("last words.")))
    layer = Layer(parts, ME, date=DATE)
    layer.replace("first middle last", "first middle last", "")

    out = _body(layer.finish())

    assert '<w:bookmarkStart w:id="1" w:name="x"/>' in out
    assert '<w:bookmarkEnd w:id="1"/>' in out
    assert _accepted_texts(layer.parts) == ["The  words."]
    assert layer.counts() == {"del": 3}


def test_an_insertion_lands_after_its_anchor():
    layer = Layer(_doc(), ME, date=DATE)
    layer.insert_after("every region", ", for men only")

    out = layer.finish()

    assert _accepted_texts(out)[1] == \
        "Wages rose in every region, for men only."


def test_new_paragraphs_take_the_anchor_s_look_and_NOT_its_section_break():
    sect = ('<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>')
    parts = make_parts(
        '<w:p><w:pPr><w:jc w:val="both"/>' + sect + "</w:pPr>"
        + run("Ends the section.") + "</w:p>"
        + para(run("Next section.")))
    layer = Layer(parts, ME, date=DATE)
    layer.insert_paragraphs(["One.", "Two.", "Three."],
                            after="Ends the section")

    out = _body(layer.finish())

    assert out.count("<w:sectPr>") == 1, "a cloned section break is a new one"
    assert out.count('<w:jc w:val="both"/>') == 4
    assert _accepted_texts(layer.parts) == [
        "Ends the section.", "One.", "Two.", "Three.", "Next section."]
    assert layer.counts() == {"ins": 6}, "a mark and a run each"
    assert [visible_text(m.group(0)) for m in PARA_RE.finditer(
        revisions.reject(out))] == ["Ends the section.", "Next section."]


@pytest.mark.parametrize(("context", "old"), [
    ("Wages fell", "fell"),                 # their deletion
    ("Wages rose", "rose"),                 # their insertion
    ("Card (1999)", "1999"),                # a link
])
def test_an_edit_that_touches_a_pending_revision_or_a_link_is_REFUSED(
        context, old):
    layer = Layer(_doc(), ME, date=DATE)

    with pytest.raises(LayerError):
        layer.replace(context, old, "x")
    assert layer.parts == layer.before, "a refusal writes nothing"


def test_a_context_found_TWICE_or_not_at_all_is_refused():
    parts = make_parts(para(run("in 2020 and in 2020")))
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="2 times"):
        layer.replace("in 2020", "2020", "2021")
    with pytest.raises(LayerError, match="0 times"):
        layer.replace("in 2030", "2030", "2031")


def test_a_FORMATTED_run_is_cut_like_any_other():
    """Its properties are not what it holds: `w:b` read as an object made
    every run of a real manuscript uncuttable."""
    parts = make_parts(para(
        '<w:r><w:rPr><w:rFonts w:ascii="Times New Roman"/><w:b/><w:sz '
        'w:val="24"/></w:rPr><w:t>Bold claim here.</w:t></w:r>'))
    layer = Layer(parts, ME, date=DATE)
    layer.replace("Bold claim here.", "claim", "statement")

    assert _accepted_texts(layer.finish()) == ["Bold statement here."]


def test_a_run_holding_a_NOTE_REFERENCE_is_not_cut():
    parts = make_parts(para(
        '<w:r><w:t>Claim.</w:t><w:footnoteReference w:id="2"/></w:r>'))
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="note reference"):
        layer.replace("Claim.", "Claim", "Assertion")


def test_ids_continue_above_every_id_the_package_uses():
    layer = Layer(_doc(), ME, date=DATE)
    layer.replace("rose by 3", "3", "4")

    xml = _body(layer.finish())

    assert 'w:id="9"' in xml and 'w:id="10"' in xml
    assert xml.count('w:id="8"') == 1, "never reuse THEIR id"


def test_the_check_refuses_a_round_whose_marks_do_not_add_up():
    layer = Layer(_doc(), ME, date=DATE)
    layer.replace("rose by 3", "3", "4")
    layer.marks += 1                        # one mark claimed, none written

    with pytest.raises(LayerError, match="wrote 3"):
        layer.finish()


# --- word-level rewrites: LFP_Inflows' prose rounds ----------------------


def _ins_texts(xml: str) -> list[str]:
    return [visible_text(m.group(0)) for m in re.finditer(
        r"<w:ins\b[^>]*(?<!/)>.*?</w:ins>", xml, re.DOTALL)]


def _del_texts(xml: str) -> list[str]:
    return [re.sub(r"<[^>]+>", "", m.group(0)) for m in re.finditer(
        r"<w:del\b[^>]*(?<!/)>.*?</w:del>", xml, re.DOTALL)]


def test_a_rewrite_is_tracked_WORD_BY_WORD_and_reads_in_phrases():
    parts = make_parts(para(run("The economy needs about 300,000 new jobs "
                                "each year until 2030.")))
    layer = Layer(parts, ME, date=DATE)
    layer.rewrite("needs about 300,000 new jobs each year",
                  "must create roughly 350,000 jobs a year")

    out = _body(layer.finish())

    assert _accepted_texts(layer.parts) == [
        "The economy must create roughly 350,000 jobs a year until 2030."]
    # ONE word ("jobs") between two changes is folded into them
    assert _del_texts(out) == ["needs about 300,000 new jobs each"]
    assert _ins_texts(out) == ["must create roughly 350,000 jobs a"]


def test_TWO_unchanged_words_between_changes_keep_them_apart():
    parts = make_parts(para(run("Rates rose in most regions last year.")))
    layer = Layer(parts, ME, date=DATE)
    layer.rewrite("Rates rose in most regions last year",
                  "Wages rose in most regions this year")

    out = _body(layer.finish())

    assert _del_texts(out) == ["Rates", "last"]
    assert _ins_texts(out) == ["Wages", "this"]


def test_a_rewrite_reaches_a_FOOTNOTE():
    parts = make_parts(para(run("Body text.")))
    parts["word/footnotes.xml"] = (
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:footnote w:id="1">'
        + para(run("The survey ran in 2020 only."))
        + "</w:footnote></w:footnotes>").encode("utf-8")
    layer = Layer(parts, ME, date=DATE)
    layer.rewrite("ran in 2020 only", "ran in 2020 and 2023")

    out = layer.finish()

    notes = out["word/footnotes.xml"].decode("utf-8")
    assert visible_text(revisions.accept(notes)) == \
        "The survey ran in 2020 and 2023."
    assert out["word/document.xml"] == parts["word/document.xml"]


def test_a_rewrite_that_cannot_finish_writes_NOTHING():
    """Right to left: the last change is written first, so a refusal at
    an earlier one must take it back."""
    parts = make_parts(para(
        run("Read "), '<w:hyperlink w:anchor="Card1999"><w:r><w:t>Card'
        "</w:t></w:r></w:hyperlink>", run(" for the method and the data.")))
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="touches a pending revision, a link"):
        layer.rewrite("Read Card for the method and the data",
                      "Read Lee for the method and the sample")
    assert layer.parts == layer.before and layer.marks == 0


def test_an_edit_that_ENDS_at_a_note_reference_leaves_the_mark_where_it_is():
    note = ('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
            '<w:footnoteReference w:id="2"/></w:r>')
    parts = make_parts(para(run("Wages rose sharply"), note, run(" in 2020.")))
    layer = Layer(parts, ME, date=DATE)
    layer.rewrite("Wages rose sharply", "Wages rose")

    out = _body(layer.finish())

    assert out.index("sharply") < out.index("<w:footnoteReference")
    assert note in out


def test_an_inserted_run_does_not_copy_the_author_s_HIGHLIGHT():
    parts = make_parts(para(
        '<w:r><w:rPr><w:b/><w:highlight w:val="yellow"/></w:rPr>'
        "<w:t>Check this number.</w:t></w:r>"))
    layer = Layer(parts, ME, date=DATE, strip=("highlight",))
    layer.replace("Check this number.", "number", "figure")

    out = _body(layer.finish())

    (ins,) = re.findall(r"<w:ins\b.*?</w:ins>", out, re.DOTALL)
    assert "<w:b/>" in ins and "highlight" not in ins
    # the old run, split in three (before, deleted, after), keeps it
    assert out.count('<w:highlight w:val="yellow"/>') == 3


def test_paragraphs_go_BEFORE_a_heading_set_LIKE_another_paragraph():
    parts = make_parts(
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        + run("5. Results") + "</w:p>"
        + '<w:p><w:pPr><w:jc w:val="both"/></w:pPr>' + run("Body.") + "</w:p>"
        + '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
        + run("6. Policy") + "</w:p>")
    layer = Layer(parts, ME, date=DATE)
    layer.insert_paragraphs(["New text."], before="6. Policy", like="Body.")

    out = _body(layer.finish())

    assert _accepted_texts(layer.parts) == [
        "5. Results", "Body.", "New text.", "6. Policy"]
    new = next(m.group(0) for m in PARA_RE.finditer(out)
               if "New text." in m.group(0))
    assert '<w:jc w:val="both"/>' in new and "Heading1" not in new


def test_insert_paragraphs_needs_ONE_place():
    layer = Layer(_doc(), ME, date=DATE)

    with pytest.raises(LayerError, match="after= or before="):
        layer.insert_paragraphs(["x"])
    with pytest.raises(LayerError, match="after= or before="):
        layer.insert_paragraphs(["x"], after="Wages", before="Wages")


# --- inside an equation: Aging_Well R143, T1.3c ---------------------------


def _mr(text: str) -> str:
    return f"<m:r><w:rPr/><m:t>{text}</m:t></m:r>"


def _ssub(base: str, sub: str) -> str:
    return (f"<m:sSub><m:e>{_mr(base)}</m:e><m:sub>{_mr(sub)}</m:sub>"
            "</m:sSub>")


#: ∂f_k/∂c_im, as the paper held it: two subscripts and the `/∂` between.
A5C = (f"<m:oMath>{_mr('∂')}{_ssub('f', 'k')}{_mr('/∂')}"
       f"{_ssub('c', 'im')}</m:oMath>")


def _batch() -> dict[str, bytes]:
    """The equation, beside a paragraph the SAME author already changed
    through Compare: `revision build`'s batch, which R143 injected into."""
    mine = (f'<w:ins w:id="40" w:author="{ME}" w:date="{DATE}">'
            "<w:r><w:t>new </w:t></w:r></w:ins>")
    return make_parts(para(run("Assume "), A5C, run(" holds."))
                      + para(run("A "), mine, run("sentence.")))


def test_an_equation_edit_is_tracked_INSIDE_the_object_and_stays_ONE():
    layer = Layer(_batch(), ME, date=DATE)
    layer.math("∂fk/∂cim", [("k", "j"), ("im", "ij′")], "∂fj/∂cij′")

    out = _body(layer.finish())

    accepted = revisions.accept(out)
    assert accepted.count("<m:oMath>") == 1, "Compare made it two"
    assert "∂fj/∂cij′" in _accepted_texts(layer.parts)[0]
    assert visible_text(revisions.reject(out)).startswith("Assume ∂fk/∂cim")
    assert layer.counts() == {"del": 2, "ins": 3}, "theirs: the one ins"
    # Word's form: the m:t stays an m:t inside the w:del
    assert (f'<m:r><w:del w:id="41" w:author="{ME}" w:date="{DATE}">'
            "<w:rPr/><m:t>k</m:t></w:del></m:r>") in out


def test_an_equation_edit_leaves_the_STRUCTURE_and_the_rest_alone():
    layer = Layer(_batch(), ME, date=DATE)
    layer.math("∂fk/∂cim", [("k", "j")], "∂fj/∂cim")

    out = _body(layer.finish())

    assert out.count("<m:sSub>") == 2 and out.count("<m:oMath>") == 1
    assert out.count(_mr("/∂")) == 1 and out.count(_mr("im")) == 1
    before = _body(_batch())
    assert out[out.index("</m:oMath>"):] == before[before.index("</m:oMath>"):]


@pytest.mark.parametrize(("before", "subs", "after", "said"), [
    ("∂fk/∂cin", [("k", "j")], "∂fj/∂cin", "0 equation"),
    ("∂fk/∂cim", [("x", "y")], "∂fk/∂cim", "no maths run reads 'x'"),
    ("∂fk/∂cim", [("k", "j")], "∂fj/∂cij′", "not '∂fj/∂cij′'"),
    ("∂fk/∂cim", [("k", "k")], "∂fk/∂cim", "no change"),
])
def test_an_equation_edit_that_does_not_read_as_said_is_REFUSED(
        before, subs, after, said):
    layer = Layer(_batch(), ME, date=DATE)

    with pytest.raises(LayerError, match=said):
        layer.math(before, subs, after)
    assert layer.parts == layer.before and layer.marks == 0


def test_an_equation_that_already_carries_a_revision_is_left_to_Word():
    parts = make_parts(para(
        "<m:oMath><m:r>"
        f'<w:ins w:id="3" w:author="{THEM}" w:date="{DATE}">'
        "<w:rPr/><m:t>x</m:t></w:ins></m:r></m:oMath>"))
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="already carries"):
        layer.math("x", [("x", "y")], "y")


def test_the_check_refuses_a_round_that_SPLITS_an_equation():
    """The other half of R143: the count, held by the round's own check
    whatever wrote the extra object."""
    layer = Layer(_batch(), ME, date=DATE)
    xml = _body(layer.parts).replace(
        "</m:oMath>",
        f'</m:oMath><w:ins w:id="90" w:author="{ME}" w:date="{DATE}">'
        f"<m:oMath>{_mr('z')}</m:oMath></w:ins>", 1)
    layer.parts["word/document.xml"] = xml.encode("utf-8")
    layer.marks = 1

    with pytest.raises(LayerError, match="how many equations"):
        layer.finish()


@pytest.mark.word
def test_WORD_reads_the_equation_edit_as_ONE_object_both_ways(tmp_path):
    """Word opens the equation edit, Accept All leaves one equation that
    reads the new text, and Reject All the old one."""
    import pathlib
    import unicodedata

    from conftest import write

    from docxkit import package, word

    shell = next((p for p in pathlib.Path(r"F:\OneDrive\__Documents")
                  .glob("*.docx") if not p.name.startswith("~$")), None)
    if shell is None:
        pytest.skip("no real .docx to use as a shell")
    parts = package.read_parts(shell)
    parts["word/document.xml"] = _batch()["word/document.xml"]
    layer = Layer(parts, ME, date=DATE)
    layer.math("∂fk/∂cim", [("k", "j"), ("im", "ij′")], "∂fj/∂cij′")
    path = write(tmp_path / "math.docx", layer.finish())

    read: dict[str, tuple[int, str]] = {}
    for verdict in ("accept", "reject"):
        with word.session() as app, word.open_doc(app, path) as doc:
            if verdict == "accept":
                doc.Revisions.AcceptAll()
            else:
                doc.Revisions.RejectAll()
            # Word reads its maths in math-italic glyphs, with a CR
            # between arguments: NFKC folds the one, the other goes
            text = unicodedata.normalize("NFKC", doc.OMaths(1).Range.Text)
            read[verdict] = (doc.OMaths.Count, text.replace("\r", ""))

    assert read["accept"][0] == read["reject"][0] == 1
    assert read["accept"][1] == "∂fj/∂cij′"
    assert read["reject"][1] == "∂fk/∂cim"


@pytest.mark.word
def test_WORD_counts_the_layered_marks_and_keeps_THEIRS(tmp_path):
    """The gate CONTRIBUTING asks of hand-authored markup: Word opens it,
    and counts what was written, per author."""
    import pathlib

    from conftest import write

    from docxkit import package, word

    shell = next((p for p in pathlib.Path(r"F:\OneDrive\__Documents")
                  .glob("*.docx") if not p.name.startswith("~$")), None)
    if shell is None:
        pytest.skip("no real .docx to use as a shell")
    parts = package.read_parts(shell)
    parts["word/document.xml"] = _doc()["word/document.xml"]
    layer = Layer(parts, ME, date=DATE)
    layer.replace("rose by 3 percent", "3", "4")
    layer.insert_after("every region", ", for men only")
    layer.insert_paragraphs(["A new paragraph."], after="the effect is small")
    path = write(tmp_path / "layered.docx", layer.finish())

    with word.session() as app, word.open_doc(app, path) as doc:
        by: dict[str, int] = {}
        for rev in word.revisions(doc):
            by[rev.Author] = by.get(rev.Author, 0) + 1

    assert by.get(THEM) == 2
    # five marks written: the replacement's del and ins, the insertion,
    # and the new paragraph's mark and text — which Word counts as ONE
    # insertion (measured 2026-12-02: 4)
    assert layer.marks == 5 and by.get(ME) == 4


# ------------------------------------------------- blocks and columns ---
#
# LFP_Inflows: Box 1 (a caption, a 5 x 4 table and a note, 2026-12-06)
# reached into `_mark`/`_find`/`_put`, and Table 2's ninth column
# (2026-12-04) was hand-rolled on lxml in the paper. Both are layer
# operations now, held to `check()` and, in Word, to the counts below.

def _cell(text: str, width: int, *, bold: bool = False) -> str:
    rpr = "<w:rPr><w:b/></w:rPr>" if bold else ""
    return (f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/></w:tcPr>'
            f'<w:p w14:paraId="0000AA01"><w:pPr><w:jc w:val="center"/>'
            f"</w:pPr><w:r>{rpr}<w:t>{text}</w:t></w:r></w:p></w:tc>")


def _table(rows: list[list[str]], widths: list[int]) -> str:
    grid = "".join(f'<w:gridCol w:w="{w}"/>' for w in widths)
    body = "".join(
        "<w:tr>" + "".join(_cell(t, w, bold=not i)
                           for t, w in zip(r, widths, strict=True))
        + "</w:tr>" for i, r in enumerate(rows))
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{sum(widths)}" w:type="dxa"/>'
            f"</w:tblPr><w:tblGrid>{grid}</w:tblGrid>{body}</w:tbl>")


_T2 = [["Period", "Entrants"], ["2000 to 2004", "512"],
       ["2005 to 2009", "604"]]
_WIDTH_RE = re.compile(r'<w:(?:gridCol|tcW) w:w="(\d+)"')
_CELLS_RE = re.compile(r"<w:tc>.*?</w:tc>", re.DOTALL)
_ROWS_RE = re.compile(r"<w:tr>.*?</w:tr>", re.DOTALL)


def _with_table() -> dict[str, bytes]:
    return make_parts(
        para(run("Table 2. Entrants by period"))
        + _table(_T2, [4680, 4680])
        + para(run("Population. The single-age population by sex."))
        + para(run("Wages ") + _theirs("ins", "rose", 8)
               + run(" in every region.")))


def _tables(xml: str) -> int:
    return xml.count("<w:tbl>")


def _grid(xml: str) -> list[str]:
    return _WIDTH_RE.findall(xml)


def _rows(xml: str) -> list[list[str]]:
    return [[visible_text(c) for c in _CELLS_RE.findall(r)]
            for r in _ROWS_RE.findall(xml)]


def test_a_BLOCK_is_written_in_Words_form_for_an_inserted_table():
    """Each row flagged in its trPr, each paragraph mark in its rPr, each
    paragraph's runs inside one w:ins — and a caption of TWO looks, the
    label bold and the title plain, which insert_paragraphs cannot."""
    caption = para(run("Box 1.", style="Strong"), run(" Assumptions"))
    box = _table([["Measure", "Assumes"], ["A", "B"]], [4680, 4680])
    layer = Layer(_with_table(), ME, date=DATE)

    layer.insert_block(caption + box, before="Population. The single")
    out = layer.finish()

    xml = _body(out)
    assert _tables(xml) == 2
    assert _tables(revisions.reject(xml, where=revisions.by_author(ME))) == 1
    assert _tables(revisions.accept(xml)) == 2
    assert "Box 1. Assumptions" in _accepted_texts(out)
    new = xml[xml.index("Box 1.") - 300:xml.index("Population")]
    assert new.count("<w:trPr>") == 2 and new.count("/></w:trPr>") == 2
    assert layer.counts() == {"ins": 2 + 2 * 5}, (
        "two rows, then a mark and a content insertion for the caption "
        "and for each of the four cells")
    assert f'w:author="{THEM}"' in xml, "their revision stays pending"


def test_an_EMPTY_paragraph_in_a_block_is_marked_and_nothing_wraps_it():
    """`<w:p/>` holds no run: its mark is the whole insertion."""
    layer = Layer(_with_table(), ME, date=DATE)

    layer.insert_block(para(run("Note.")) + "<w:p/>",
                       after="Population. The single")
    out = layer.finish()

    assert layer.counts() == {"ins": 3}
    assert _accepted_texts(out)[-3:-1] == ["Note.", ""]


@pytest.mark.parametrize(("block", "said"), [
    (para('<w:hyperlink w:anchor="Table2"><w:r><w:t>Table 2</w:t></w:r>'
          "</w:hyperlink>"), "w:hyperlink"),
    (para(_theirs("ins", "x", 70)), "w:ins"),
    (para(run("x")) + "<w:sectPr/>", "w:sectPr"),
    (run("a bare run"), "whole"),
    (para(run("x")) + "<w:p>", "whole"),
])
def test_a_block_with_what_it_cannot_mark_is_REFUSED(block, said):
    layer = Layer(_with_table(), ME, date=DATE)

    with pytest.raises(LayerError, match=said):
        layer.insert_block(block, after="Population. The single")
    assert layer.marks == 0


def test_an_edit_inside_a_run_THIS_author_formatted_earlier_still_counts():
    """A run split by an edit takes its rPr, an earlier round's
    rPrChange by the same author included, into every piece. Counting
    every revision kind made the count say 2 marks were 4 (review,
    2026-12-08); only the kinds a layer writes are counted."""
    italic = ('<w:r><w:rPr><w:i/><w:rPrChange w:id="60" '
              f'w:author="{ME}" w:date="{DATE}"><w:rPr/></w:rPrChange>'
              "</w:rPr><w:t>wages rose in 2020 here</w:t></w:r>")
    layer = Layer(make_parts(para(italic)), ME, date=DATE)

    layer.replace("rose in 2020", "2020", "2021")
    out = layer.finish()

    assert layer.counts() == {"del": 1, "ins": 1}
    assert _accepted_texts(out) == ["wages rose in 2021 here"]


def test_a_block_COPIED_from_the_document_loses_its_ids_and_keeps_no_anchor():
    """w14:paraId and textId are Word's to assign: a copy would repeat
    them. A bookmark, a comment range or a note reference is refused."""
    layer = Layer(_with_table(), ME, date=DATE)
    layer.insert_block('<w:p w14:paraId="0000AA01" w14:textId="77777777">'
                       + run("Note.") + "</w:p>",
                       after="Population. The single")

    assert "0000AA01" not in _body(layer.finish()).split("Population")[1]

    for anchor in ('<w:bookmarkStart w:id="9" w:name="Table2"/>',
                   '<w:commentRangeStart w:id="1"/>',
                   '<w:r><w:footnoteReference w:id="2"/></w:r>'):
        fresh = Layer(_with_table(), ME, date=DATE)
        with pytest.raises(LayerError, match="inside the block"):
            fresh.insert_block(para(run("x")).replace(
                "</w:p>", anchor + "</w:p>"), after="Population. The single")


@pytest.mark.parametrize(("block", "where", "said"), [
    ("table", {"after": "Table 2. Entrants"}, "no paragraph follows"),
    ("table+p", {"before": "Population. The single"},
     "straight after a table"),
], ids=["table-before-a-table", "table-after-a-table"])
def test_a_block_Word_would_JOIN_to_a_neighbouring_table_is_refused(
        block, where, said):
    """Two adjacent w:tbl are one table to Word: Accept and Reject could
    never pull them apart again."""
    tbl = _table([["a", "b"]], [4680, 4680])
    xml = tbl if block == "table" else tbl + para(run("after"))
    layer = Layer(_with_table(), ME, date=DATE)

    with pytest.raises(LayerError, match=said):
        layer.insert_block(xml, **where)
    assert layer.marks == 0


def test_a_table_with_a_paragraph_after_it_goes_in_after_a_caption():
    layer = Layer(_with_table(), ME, date=DATE)

    layer.insert_block(_table([["a", "b"]], [4680, 4680])
                       + para(run("Source: oracle.")),
                       after="Table 2. Entrants")
    out = layer.finish()

    assert _tables(revisions.accept(_body(out))) == 2


def test_a_row_offset_by_GRID_BEFORE_takes_no_column():
    """Its cells sit one grid column right of their index: a column
    placed by index would land in the wrong place in that row only."""
    parts = _with_table()
    parts["word/document.xml"] = _body(parts).replace(
        "<w:tr>", "<w:tr><w:trPr><w:gridBefore w:val=\"1\"/></w:trPr>", 1
    ).encode("utf-8")
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="merged"):
        layer.insert_column("Table 2", 1, ["a", "b", "c"], 1000)


def test_a_COLUMN_takes_its_width_from_ONE_neighbour_and_rejects_exactly():
    """Word's Reject All gives a rejected inserted cell's width to the
    cell on its left; narrowed by exactly that, the neighbour comes back
    whole. No tcPrChange anywhere: with one on every old cell (the
    LFP_Inflows 2026-12-04 form) Word's reject left a column 360 twips
    too wide (measured 2026-12-08)."""
    layer = Layer(_with_table(), ME, date=DATE)

    layer.insert_column("Table 2", 2, ["Labor force", "9.1", "10.4"], 1680)
    out = layer.finish()

    xml = _body(out)
    back = revisions.reject(xml)
    assert _grid(back) == ["4680"] * 8, "the grid, then six cells"
    assert "Labor force" not in visible_text(back)
    done = revisions.accept(xml)
    assert _grid(done) == ["4680", "3000", "1680"] * 4
    assert _rows(done)[0] == ["Period", "Entrants", "Labor force"]
    assert layer.counts() == {"cellIns": 3, "ins": 6}
    assert "Change" not in xml


def test_a_column_changes_NO_byte_but_the_donors_widths_and_its_own():
    """The byte invariant, held at the level a reviewer reads: whatever
    the column removed from the input is digits of a width."""
    from difflib import SequenceMatcher

    was = _body(_with_table())
    layer = Layer(_with_table(), ME, date=DATE)
    layer.insert_column("Table 2", 1, ["n", "1", "2"], 680)
    now = _body(layer.finish())

    gone = [was[i1:i2] for op, i1, i2, _j1, _j2 in SequenceMatcher(
        None, was, now, autojunk=False).get_opcodes() if op in (
            "replace", "delete")]
    assert gone and all(g.isdigit() for g in gone), gone


def test_a_FIRST_column_takes_its_width_from_the_cell_on_its_RIGHT():
    layer = Layer(_with_table(), ME, date=DATE)

    layer.insert_column("Table 2", 0, ["#", "1", "2"], 1000)
    out = layer.finish()

    done = revisions.accept(_body(out))
    assert _rows(done) == [["#", "Period", "Entrants"],
                           ["1", "2000 to 2004", "512"],
                           ["2", "2005 to 2009", "604"]]
    assert _grid(done)[:3] == ["1000", "3680", "4680"]
    assert "<w:b/>" in _CELLS_RE.findall(done)[0], "the header cell is bold"
    assert _grid(revisions.reject(_body(out))) == ["4680"] * 8


@pytest.mark.parametrize(("at", "cells", "width", "said"), [
    (2, ["a", "b", "c"], 4680, "is 4680 twips; it cannot give 4680"),
    (2, ["a", "b"], 1000, "2 cell"),
    (2, ["a", "b", "c"], 0, "0 twips wide"),
    (5, ["a", "b", "c"], 1000, "outside"),
])
def test_a_column_that_does_not_FIT_is_refused(at, cells, width, said):
    layer = Layer(_with_table(), ME, date=DATE)

    with pytest.raises(LayerError, match=said):
        layer.insert_column("Table 2", at, cells, width)
    assert layer.marks == 0 and layer.parts == _with_table()


def test_a_donor_whose_width_is_a_PERCENTAGE_gives_none():
    parts = _with_table()
    parts["word/document.xml"] = _body(parts).replace(
        'w:w="4680" w:type="dxa"/></w:tcPr>',
        'w:w="2500" w:type="pct"/></w:tcPr>').encode("utf-8")
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="in twips"):
        layer.insert_column("Table 2", 1, ["a", "b", "c"], 1000)
    assert layer.marks == 0


def test_a_table_with_MERGED_cells_takes_no_column():
    parts = _with_table()
    parts["word/document.xml"] = _body(parts).replace(
        '<w:tcW w:w="4680" w:type="dxa"/></w:tcPr>',
        '<w:tcW w:w="4680" w:type="dxa"/><w:vMerge/></w:tcPr>', 1
    ).encode("utf-8")
    layer = Layer(parts, ME, date=DATE)

    with pytest.raises(LayerError, match="merged"):
        layer.insert_column("Table 2", 2, ["a", "b", "c"], 1000)


def _shell_with(body: dict[str, bytes]) -> dict[str, bytes]:
    import pathlib

    from docxkit import package

    shell = next((p for p in pathlib.Path(r"F:\OneDrive\__Documents")
                  .glob("*.docx") if not p.name.startswith("~$")), None)
    if shell is None:
        pytest.skip("no real .docx to use as a shell")
    parts = package.read_parts(shell)
    parts["word/document.xml"] = body["word/document.xml"]
    return parts


_TABLE_RE = re.compile(r"<w:tbl>.*?</w:tbl>", re.DOTALL)
_SAVED_TCW_RE = re.compile(r'<w:tcW w:w="(\d+)"')
_SAVED_GRID_RE = re.compile(r'<w:gridCol w:w="(\d+)"')


def _in_word(path, folder) -> dict[str, object]:
    """Word's count per author, then what Accept All and Reject All
    leave, read off the XML Word SAVES: the number of tables, and Table
    2's grid and each row's cell widths in twips. Not `Cell.Width`: it
    read 4680 for a cell Word saved 360 wide (2026-12-08)."""
    from docxkit import word

    seen: dict[str, object] = {}
    with word.session() as app:
        with word.open_doc(app, path) as doc:
            by: dict[str, int] = {}
            for rev in word.revisions(doc):
                by[rev.Author] = by.get(rev.Author, 0) + 1
            seen["by"] = by
        for verdict in ("accept", "reject"):
            flat = folder / f"{verdict}.xml"
            with word.open_doc(app, path) as doc:
                if verdict == "accept":
                    doc.Revisions.AcceptAll()
                else:
                    doc.Revisions.RejectAll()
                doc.SaveAs2(str(flat), FileFormat=19)     # wdFormatFlatXML
            tables = _TABLE_RE.findall(flat.read_text(encoding="utf-8"))
            seen[verdict] = (len(tables), _SAVED_GRID_RE.findall(tables[0]), [
                [int(w) for w in _SAVED_TCW_RE.findall(r)]
                for r in _ROWS_RE.findall(
                    tables[0].replace("<w:tr ", "<w:tr>"))])
    return seen


@pytest.mark.word
def test_WORD_reads_an_inserted_BLOCK_both_ways(tmp_path):
    """Word opens the block and counts it; its Reject All leaves the
    input's one table, its Accept All two."""
    from conftest import write

    layer = Layer(_shell_with(_with_table()), ME, date=DATE)
    layer.insert_block(
        para(run("Box 1.", style="Strong"), run(" Assumptions"))
        + _table([["Measure", "Assumes"], ["A", "B"]], [4680, 4680]),
        before="Population. The single")

    seen = _in_word(write(tmp_path / "block.docx", layer.finish()),
                    tmp_path)

    table2 = (["4680", "4680"], [[4680, 4680]] * 3)
    assert seen["accept"] == (2, *table2)
    assert seen["reject"] == (1, *table2)
    by = seen["by"]
    assert isinstance(by, dict) and by.get(THEM) == 1 and by.get(ME)


@pytest.mark.word
@pytest.mark.parametrize(("at", "width", "accepted"), [
    (0, 1680, [1680, 3000, 4680]),
    (1, 1680, [3000, 1680, 4680]),
    (2, 1680, [4680, 3000, 1680]),
], ids=["first", "middle", "last"])
def test_WORD_rejects_a_tracked_COLUMN_to_the_old_widths(tmp_path, at,
                                                         width, accepted):
    """The measurement behind the form, at every position: Word's Reject
    All gives the old grid and cells exactly, its Accept All the new."""
    from conftest import write

    layer = Layer(_shell_with(_with_table()), ME, date=DATE)
    layer.insert_column("Table 2", at, ["Labor force", "9.1", "10.4"], width)

    seen = _in_word(write(tmp_path / "column.docx", layer.finish()),
                    tmp_path)

    assert seen["reject"] == (1, ["4680", "4680"], [[4680, 4680]] * 3)
    assert seen["accept"] == (1, [str(w) for w in accepted], [accepted] * 3)
    by = seen["by"]
    assert isinstance(by, dict) and by.get(THEM) == 1 and by.get(ME)
