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
