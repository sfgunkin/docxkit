"""`layer`: a tracked round on top of another author's pending revisions.

LFP_Inflows, Decision C (2026-11-08): seven revisions pending by another
author, and a round of its own to add. Compare would have flattened the
seven, so the paper hand-rolled `docx_tracked.py`; this is that vehicle
in docxkit, held to the check the paper ran by hand — reject this
author's marks and get the input back.
"""
from __future__ import annotations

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
    layer.insert_paragraphs("Ends the section", ["One.", "Two.", "Three."])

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
    layer.insert_paragraphs("the effect is small", ["A new paragraph."])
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
