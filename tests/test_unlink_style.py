"""`unlink_by_anchor` takes the link's STYLE off the words it keeps.

LI7 SIR-4 (2026-12-13): `unlink_by_anchor(xml, r"^Luchetti2020")`
unwrapped a field link in a table cell and an element link in a
footnote, and both labels kept ``<w:rStyle w:val="Hyperlink"/>``. They
printed blue and underlined, linking nowhere, and `replace_in_para`
refused them as link runs — so the re-cite that follows an unlink could
not run. Explicit ``w:color`` / ``w:u`` are the run's own and stay.
"""
from __future__ import annotations

import pytest
from conftest import para

from docxkit._xml import visible_text
from docxkit.citations import unlink_by_anchor
from docxkit.edit import replace_in_para

STYLED = '<w:rPr><w:rStyle w:val="Hyperlink"/><w:sz w:val="20"/></w:rPr>'


def _element(label: str, rpr: str = STYLED) -> str:
    return (f'<w:hyperlink w:anchor="Luchetti2020"><w:r>{rpr}'
            f"<w:t>{label}</w:t></w:r></w:hyperlink>")


def _field(label: str, rpr: str = STYLED) -> str:
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l '
            '"Luchetti2020" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f"<w:r>{rpr}<w:t>{label}</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


@pytest.mark.parametrize("form", [_element, _field],
                         ids=["element", "field"])
def test_the_label_loses_the_Hyperlink_style_and_keeps_its_size(form):
    p = para("<w:r><w:t xml:space=\"preserve\">See </w:t></w:r>",
             form("AARP (2020)"))
    out, links, _ = unlink_by_anchor(p, r"^Luchetti2020")
    assert links == 1
    assert "Hyperlink" not in out
    assert '<w:r><w:rPr><w:sz w:val="20"/></w:rPr><w:t>AARP (2020)' in out
    assert visible_text(out) == "See AARP (2020)"


@pytest.mark.parametrize("form", [_element, _field],
                         ids=["element", "field"])
def test_the_unlinked_label_can_be_EDITED_next(form):
    """The point of the fix: unlink, then re-cite. `replace_in_para`
    refused the label as a link run while the style stayed on it."""
    p = para(form("AARP (2020)"))
    out, _, _ = unlink_by_anchor(p, r"^Luchetti2020")
    edited = replace_in_para(out, "AARP (2020)", "AARP (2021)")
    assert visible_text(edited) == "AARP (2021)"


def test_FollowedHyperlink_is_the_links_look_too():
    rpr = '<w:rPr><w:rStyle w:val="FollowedHyperlink"/></w:rPr>'
    out, _, _ = unlink_by_anchor(para(_element("AARP", rpr)), "^Luchetti")
    assert "Hyperlink" not in out
    assert "<w:rPr" not in out          # the emptied shell goes with it


def test_explicit_colour_and_underline_STAY():
    """A legacy link's own colouring is a formatting decision, not a
    linking one — the docstring's reason, which still holds for these."""
    rpr = ('<w:rPr><w:rStyle w:val="Hyperlink"/><w:color w:val="0563C1"/>'
           '<w:u w:val="single"/></w:rPr>')
    out, _, _ = unlink_by_anchor(para(_field("AARP", rpr)), "^Luchetti")
    assert ('<w:rPr><w:color w:val="0563C1"/><w:u w:val="single"/></w:rPr>'
            in out)


def test_a_tracked_change_records_the_style_it_REPLACED_and_keeps_it():
    """The snapshot inside `w:rPrChange` is history: only the live
    properties lose the style."""
    rpr = ('<w:rPr><w:rStyle w:val="Hyperlink"/><w:rPrChange w:id="3" '
           'w:author="A" w:date="2026-01-01T00:00:00Z"><w:rPr>'
           '<w:rStyle w:val="Hyperlink"/><w:b/></w:rPr></w:rPrChange>'
           "</w:rPr>")
    out, _, _ = unlink_by_anchor(para(_element("AARP", rpr)), "^Luchetti")
    assert out.count('w:val="Hyperlink"') == 1
    assert "<w:rPr><w:rPrChange" in out


def test_a_label_WITHOUT_the_style_is_returned_byte_for_byte():
    plain = '<w:rPr><w:sz w:val="20"/></w:rPr>'
    p = para(_element("AARP", plain))
    out, _, _ = unlink_by_anchor(p, "^Luchetti")
    assert out == p.replace('<w:hyperlink w:anchor="Luchetti2020">', "") \
        .replace("</w:hyperlink>", "")


def test_a_NON_matching_link_keeps_its_style():
    p = para(_element("AARP"))
    out, links, _ = unlink_by_anchor(p, "^Other")
    assert links == 0 and out == p


def test_remove_link_takes_FollowedHyperlink_off_too():
    """`edit.remove_link` reads the same pattern, widened with it: a
    clicked-and-saved link wears `FollowedHyperlink`, and that look left
    on words that link nowhere is the same false signal."""
    from docxkit.edit import remove_link

    rpr = '<w:rPr><w:rStyle w:val="FollowedHyperlink"/></w:rPr>'
    out, label = remove_link(para(_element("AARP", rpr)), "Luchetti2020")
    assert label == "AARP"
    assert "Hyperlink" not in out and "<w:rPr" not in out
