"""`edit.replace_with_math` and `equations.inline` (backlog S4, 2026-11-20).

Month_of_birth R28 turned 82 italic symbols in prose into inline OMML by
composing `replace_with_runs` with a marker run and a string swap, plus
three hand fixes to `latex_to_omml`'s output and a per-character gate that
nothing outside each expression changed its look. Replayed through these
two calls on the pre-R28 baseline, all 82 came out identical to that
build: text, equation text, sizes, and every character's look.
"""
from __future__ import annotations

import re

import pytest

from docxkit import equations
from docxkit._xml import visible_text
from docxkit.edit import replace_with_math
from docxkit.errors import AnchorError

ITALIC = "<w:rPr><w:i/></w:rPr>"
SMALL_ITALIC = '<w:rPr><w:i/><w:sz w:val="20"/></w:rPr>'
SMALL = '<w:rPr><w:sz w:val="20"/></w:rPr>'
EQ = "<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>"


def r(text: str, rpr: str = "") -> str:
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return f"<w:r>{rpr}<w:t{space}>{text}</w:t></w:r>"


def p(*runs: str) -> str:
    return "<w:p>" + "".join(runs) + "</w:p>"


def test_the_symbol_becomes_the_equation_and_its_neighbours_stay():
    para = p(r("so ("), r("x", ITALIC), r(" ≥ 0) holds"))

    out = replace_with_math(para, "x", EQ)

    assert out == p(r("so ("), EQ, r(" ≥ 0) holds"))


def _jc(value: str) -> str:
    return f'<w:pPr><w:jc w:val="{value}"/></w:pPr>'


@pytest.mark.parametrize(("w_jc", "m_jc"), [("right", "right"),
                                            ("end", "right"),
                                            ("left", "left"),
                                            ("center", "center")])
def test_a_cell_replaced_WHOLE_keeps_its_paragraph_s_alignment(w_jc, m_jc):
    """Month_of_birth R47, 2026-12-08: 19 right-aligned table heads
    ("p", "N", "h") replaced whole became maths-only paragraphs, which
    Word lays out as DISPLAY equations at the document's `m:defJc`. Each
    head moved to the middle of its column, and nothing reported it."""
    para = f"<w:p>{_jc(w_jc)}{r('p', ITALIC)}</w:p>"

    out = replace_with_math(para, "p", EQ)

    assert equations.in_display_mode(out)
    assert f'<m:jc m:val="{m_jc}"/>' in out
    assert out.startswith(f"<w:p>{_jc(w_jc)}")


@pytest.mark.parametrize("beside", ["", r(""), r("") + r("")],
                         ids=["bare", "an empty run", "two empty runs"])
def test_the_edit_wrap_IS_equations_display(beside):
    """`edit` sits below `equations` and writes display's wrap itself;
    this holds the two byte-equal, empty runs beside the maths and all."""
    inline = f"<w:p>{_jc('right')}{beside}{EQ}{beside}</w:p>"
    para = f"<w:p>{_jc('right')}{beside}{r('p', ITALIC)}{beside}</w:p>"

    out = replace_with_math(para, "p", EQ)

    assert out == equations.display(inline, jc="right")


@pytest.mark.parametrize("w_jc", ["both", "distribute"])
def test_a_JUSTIFIED_paragraph_made_maths_only_is_left_to_defJc(w_jc):
    """Review, 2026-12-15: body text in these papers states `w:jc="both"`
    on the paragraph itself, and a paragraph replaced whole became a
    display set at `m:jc="left"` — the house display is centred, and no
    gate reads an `m:jc`. Justification stretches LINES of text; it says
    nothing about where one equation sits, so it is left to `m:defJc`,
    as a paragraph stating no alignment is."""
    para = f"<w:p>{_jc(w_jc)}{r('p', ITALIC)}</w:p>"

    out = replace_with_math(para, "p", EQ)

    assert out == f"<w:p>{_jc(w_jc)}{EQ}</w:p>"
    assert "<m:jc" not in out


def test_a_paragraph_stating_NO_alignment_is_left_to_its_style():
    """Its alignment comes from a style this cannot see — and a body
    paragraph turned into an equation is the house display case, which
    `m:defJc` already centres."""
    out = replace_with_math(p(r("p", ITALIC)), "p", EQ)

    assert out == p(EQ)


def test_an_equation_beside_TEXT_stays_inline_whatever_the_alignment():
    para = f"<w:p>{_jc('right')}{r('p', ITALIC)}{r(' value')}</w:p>"

    out = replace_with_math(para, "p", EQ)

    assert not equations.in_display_mode(out)


def test_the_OLD_alignment_inside_a_formatting_change_is_not_read():
    """A tracked `w:pPrChange` holds the previous pPr, `w:jc` included:
    the paragraph's alignment NOW is the one outside it."""
    ppr = ('<w:pPr><w:pPrChange w:id="1" w:author="A"><w:pPr>'
           '<w:jc w:val="right"/></w:pPr></w:pPrChange></w:pPr>')

    out = replace_with_math(f"<w:p>{ppr}{r('p', ITALIC)}</w:p>", "p", EQ)

    assert not equations.in_display_mode(out)


def test_a_context_that_CROSSES_the_symbol_keeps_each_side_s_look():
    """`within` names the symbol's surroundings, and the surroundings are
    not rewritten: "(" and ")" stay in their plain runs although the
    match ran through an italic one. R28 gated this per character."""
    para = p(r("("), r("x", ITALIC), r(") and ("), r("x", ITALIC), r(")"))

    out = replace_with_math(para, "x", EQ, within="x) and")

    assert out == p(r("("), EQ, r(") and ("), r("x", ITALIC), r(")"))


def test_occurrence_picks_the_symbol_inside_a_context_holding_it_twice():
    """"i" is inside "i in" twice; the shortest unique context is often
    like that."""
    para = p(r("for each "), r("i", ITALIC), r(" in the sample, "),
             r("i", ITALIC), r(" is a pupil"))

    out = replace_with_math(para, "i", EQ, within="i is", occurrence=0)

    assert out.count("<m:oMath>") == 1
    assert out.endswith(EQ + r(" is a pupil") + "</w:p>")


_THRICE = p(r("set tau here, "), r("tau", ITALIC), r(" there and tau last."))


def test_the_ADVICE_of_the_refusal_can_be_followed_without_within():
    """Review, 2026-12-15: with no `within`, a symbol found three times
    is refused by `replace_in_para`, which says "pass occurrence= to say
    which" — and `occurrence` was then counted inside `old` itself, where
    the symbol is once, so following the advice was refused too. With no
    `within` the paragraph is the context, and the index is the one the
    refusal meant."""
    with pytest.raises(AnchorError, match="occurs 3 times; pass occurrence="):
        replace_with_math(_THRICE, "tau", EQ)

    for k, said in enumerate(["set x here, tau there and tau last.",
                              "set tau here, x there and tau last.",
                              "set tau here, tau there and x last."]):
        out = replace_with_math(_THRICE, "tau", EQ, occurrence=k)
        assert visible_text(out) == said, k
        assert out.count("<m:oMath>") == 1


def test_a_WITHIN_that_is_not_unique_is_refused_in_terms_of_within():
    """`occurrence` counts inside `within`, so "pass occurrence=" is
    advice the caller cannot take when it is `within` that repeats."""
    para = p(r("the tau in x, the tau in y and the tau in z."))

    with pytest.raises(AnchorError, match="within=") as refused:
        replace_with_math(para, "tau", EQ, within="tau in", occurrence=0)

    assert "occurs 3 times" in str(refused.value)
    assert "pass occurrence=" not in str(refused.value)


def test_the_equation_takes_the_SIZE_of_the_text_it_replaces():
    """An exhibit note at 10 pt gets a 10 pt equation. The size goes in
    at its schema place, after the face and the colour; a run that states
    its own size keeps it."""
    look = ('<w:rPr><w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/>'
            '<w:color w:val="000000"/></w:rPr>')
    omml = (f"<m:oMath><m:r>{look}<m:t>x</m:t></m:r>"
            '<m:r><w:rPr><w:sz w:val="30"/></w:rPr><m:t>2</m:t></m:r>'
            "<m:r><m:rPr><m:nor/></m:rPr><m:t>y</m:t></m:r></m:oMath>")
    para = p(r("Note: "), r("x2y", SMALL_ITALIC), r(" is small.", SMALL))

    out = replace_with_math(para, "x2y", omml)

    runs = re.findall(r"<m:r>.*?</m:r>", out)
    assert runs[0] == ('<m:r><w:rPr><w:rFonts w:ascii="Cambria Math" '
                       'w:hAnsi="Cambria Math"/><w:color w:val="000000"/>'
                       '<w:sz w:val="20"/></w:rPr><m:t>x</m:t></m:r>')
    assert '<w:sz w:val="30"/>' in runs[1] and 'w:val="20"' not in runs[1]
    assert runs[2] == ('<m:r><m:rPr><m:nor/></m:rPr><w:rPr>'
                       '<w:sz w:val="20"/></w:rPr><m:t>y</m:t></m:r>')


def test_a_run_with_no_size_leaves_the_equation_as_given():
    out = replace_with_math(p(r("a "), r("x", ITALIC)), "x", EQ)

    assert EQ in out


@pytest.mark.parametrize(("omml", "kw", "why"), [
    ("<m:r><m:t>x</m:t></m:r>", {}, "ONE <m:oMath>"),
    (EQ + EQ, {}, "ONE <m:oMath>"),
    (EQ, {"within": "( and"}, "is not in"),
    (EQ, {"within": "x x"}, "pass occurrence="),
    (EQ, {"within": "x x", "occurrence": 2}, "occurrence=2"),
])
def test_what_it_refuses(omml, kw, why):
    para = p(r("x x ( and x"))

    with pytest.raises(AnchorError, match=re.escape(why)):
        replace_with_math(para, "x", omml, **kw)


def test_the_match_refusals_are_replace_in_para_s():
    """A symbol inside a link's label is refused as `replace_in_para`
    refuses it, not written into the link."""
    para = p('<w:hyperlink w:anchor="T1">'
             + r("x", '<w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>')
             + "</w:hyperlink>", r(" rest"))

    with pytest.raises(AnchorError, match="hyperlink"):
        replace_with_math(para, "x", EQ)


# ------------------------------------------------- equations.inline -------

_M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'


@pytest.fixture
def converted(monkeypatch):
    """`latex_to_omml` as it answers for ``1 \\text{ to } x_i``, without
    the Office XSL a CI runner does not have."""
    out = (f"<m:oMath {_M}><m:r><m:t>1</m:t></m:r>"
           "<m:r><m:rPr><m:nor/></m:rPr><m:t> to </m:t></m:r>"
           "<m:sSub><m:e><m:r><m:t>x</m:t></m:r></m:e>"
           "<m:sub><m:r><m:t>i</m:t></m:r></m:sub></m:sSub></m:oMath>")
    monkeypatch.setattr(equations, "latex_to_omml",
                        lambda latex, xsl=None: out)


def test_inline_drops_the_root_declaration_and_preserves_edge_spaces(
        converted):
    out = equations.inline("ignored")

    assert out.startswith("<m:oMath><m:r>")
    assert '<m:t xml:space="preserve"> to </m:t>' in out
    assert out.count("xml:space") == 1


def test_inline_gives_each_bare_run_the_paper_s_look(converted):
    face = '<w:rPr><w:rFonts w:ascii="Cambria Math"/></w:rPr>'
    plain = '<w:rPr><w:color w:val="000000"/></w:rPr>'

    out = equations.inline("ignored", rpr=face, text_rpr=plain)

    runs = re.findall(r"<m:r>.*?</m:r>", out)
    assert [face in x for x in runs] == [True, False, True, True]
    assert runs[1].startswith(f"<m:r><m:rPr><m:nor/></m:rPr>{plain}")


def test_inline_refuses_a_look_that_is_not_a_whole_rPr(converted):
    with pytest.raises(AnchorError, match="whole"):
        equations.inline("ignored", rpr="<w:i/>")
