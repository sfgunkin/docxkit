"""`insert_in_para` writes plain text in the look of the words around it.

Until 2026-12-14 plain text went in as a run with NO properties. The
house style puts the face and size on every run, so the new words
printed in the paragraph STYLE's size: AFI r15 added ", and Eurostat
(2026)" to 18 exhibit source lines set run by run at 10 pt in a 12 pt
style, and the words came out at 12 pt. r9 had done the same in two
figure notes. Every gate passed both rounds and so did the author's
accept; a Word render found it by eye (backlog S2, 2026-12-14).

The source lines are the fixture: "Source: " in a sized plain run, then
the linked "ILOSTAT (2024)" whose label wears the Hyperlink style.
"""
from __future__ import annotations

import pytest
from conftest import para

from docxkit.edit import insert_in_para, replace_keeping_links
from docxkit.errors import AnchorError

SMALL = '<w:rPr><w:sz w:val="20"/></w:rPr>'
LINK_LOOK = ('<w:rPr><w:rStyle w:val="Hyperlink"/><w:color w:val="0563C1"/>'
             '<w:u w:val="single"/><w:sz w:val="20"/></w:rPr>')


def _run(text: str, rpr: str = SMALL) -> str:
    space = ' xml:space="preserve"' if text != text.strip() else ""
    return f"<w:r>{rpr}<w:t{space}>{text}</w:t></w:r>"


def _link(label: str, anchor: str = "ILO2024") -> str:
    return (f'<w:hyperlink w:anchor="{anchor}">{_run(label, LINK_LOOK)}'
            "</w:hyperlink>")


SOURCE_LINE = para(_run("Source: "), _link("ILOSTAT (2024)"), _run("."))
END_OF_LINK = len("Source: ILOSTAT (2024)")


def _new_run(out: str, text: str) -> str:
    """The run that holds `text`, whole."""
    at = out.index(f">{text}<")
    return out[out.rindex("<w:r>", 0, at):out.index("</w:r>", at) + 6]


def test_text_at_a_links_EDGE_takes_the_PROSE_look_not_none():
    """The AFI shape exactly: the words go after the link, outside it,
    and print at the line's 10 pt — not the style's 12."""
    out = insert_in_para(SOURCE_LINE, END_OF_LINK, ", and Eurostat (2026)")
    new = _new_run(out, ", and Eurostat (2026)")
    assert new.startswith(f"<w:r>{SMALL}<w:t"), new
    assert "Hyperlink" not in new and "<w:u " not in new


def test_the_nearest_plain_run_BEFORE_wins_over_one_after():
    """Two plain runs of different looks: the words take the one they
    follow, which is the one a reader reads them as continuing."""
    bold = '<w:rPr><w:b/><w:sz w:val="20"/></w:rPr>'
    p = para(_run("Alpha "), _run("Beta", bold))
    out = insert_in_para(p, len("Alpha "), "new ")
    assert _new_run(out, "new ").startswith(f"<w:r>{SMALL}<w:t")


def test_at_offset_ZERO_the_first_plain_run_AFTER_lends_its_look():
    p = para(_link("ILOSTAT (2024)"), _run(" reports it."))
    out = insert_in_para(p, 0, "As ")
    new = _new_run(out, "As ")
    assert new.startswith(f"<w:r>{SMALL}<w:t"), new
    assert out.index("As ") < out.index("<w:hyperlink")    # outside it


def test_INSIDE_a_run_the_words_take_THAT_runs_look():
    """Split in the middle of an italic run, the words are part of it."""
    italic = '<w:rPr><w:i/><w:sz w:val="20"/></w:rPr>'
    p = para(_run("plain "), _run("emphasis", italic))
    out = insert_in_para(p, len("plain emph"), "XX")
    assert _new_run(out, "XX").startswith(f"<w:r>{italic}<w:t")


def test_a_tracked_formatting_change_is_NOT_copied():
    """The look is the LIVE properties: a copied `w:rPrChange` would make
    the new words a formatting revision, under a duplicated id."""
    tracked = ('<w:rPr><w:sz w:val="20"/><w:rPrChange w:id="7" '
               'w:author="A" w:date="2026-01-01T00:00:00Z"><w:rPr>'
               '<w:sz w:val="24"/></w:rPr></w:rPrChange></w:rPr>')
    p = para(_run("Source: ", tracked), _link("ILOSTAT (2024)"))
    out = insert_in_para(p, END_OF_LINK, ".")
    assert _new_run(out, ".").startswith(f"<w:r>{SMALL}<w:t")
    assert out.count("w:rPrChange") == 2              # open + close, once


def test_with_ONLY_a_link_its_look_is_taken_WITHOUT_the_link():
    """A line that is one linked citation has no prose to copy, and the
    label's size is still the line's size: take it, less the style, the
    colour and the underline that would make the new words a fake link."""
    p = para(_link("ILOSTAT (2024)"))
    out = insert_in_para(p, len("ILOSTAT (2024)"), ".")
    assert _new_run(out, ".").startswith(f"<w:r>{SMALL}<w:t"), out


def test_an_explicit_rpr_is_written_as_given():
    bold = "<w:rPr><w:b/></w:rPr>"
    out = insert_in_para(SOURCE_LINE, END_OF_LINK, " here", rpr=bold)
    assert _new_run(out, " here").startswith(f"<w:r>{bold}<w:t")


def test_rpr_EMPTY_string_is_the_bare_run_it_used_to_be():
    out = insert_in_para(SOURCE_LINE, END_OF_LINK, "x", rpr="")
    assert "<w:r><w:t>x</w:t></w:r>" in out


def test_rpr_must_be_a_WHOLE_properties_element():
    with pytest.raises(AnchorError, match="whole <w:rPr>"):
        insert_in_para(SOURCE_LINE, 0, "x", rpr="<w:b/>")


def test_rpr_with_XML_content_is_refused():
    """XML carries its own look; an `rpr` beside it would be ignored, and
    an ignored argument is a silent wrong answer."""
    with pytest.raises(AnchorError, match="plain TEXT"):
        insert_in_para(SOURCE_LINE, 0, "<w:r><w:t>x</w:t></w:r>",
                       rpr=SMALL)


def test_XML_content_is_untouched():
    xml = "<w:r><w:t>x</w:t></w:r>"
    out = insert_in_para(SOURCE_LINE, END_OF_LINK, xml)
    assert xml in out


def test_replace_keeping_links_shares_the_ONLY_A_LINK_fallback():
    """`replace_keeping_links` chose the plain run the same way and gave
    the bare run when there was none; it reads the same chooser now."""
    p = para(_link("ILOSTAT (2024)"), _link("WHO (2020)", "WHO2020"))
    out = replace_keeping_links(p, "ILOSTAT (2024)WHO (2020)",
                                "ILOSTAT (2024) and WHO (2020)")
    assert _new_run(out, " and ").startswith(f"<w:r>{SMALL}<w:t"), out
