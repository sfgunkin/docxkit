"""fit_columns — content-aware column widths for results tables.

The scenario throughout is the one that motivated the feature: a
regression table whose equal-width data columns hide unequal content —
coefficient cells carry a sign and significance stars, standard-error
cells are bare numbers — so the coefficient cells wrap and double their
rows' height.
"""
from __future__ import annotations

import ast
import math
import re
from pathlib import Path

import pytest
from conftest import NS

from docxkit.errors import AnchorError
from docxkit.tables import (
    bottom_border,
    fit_columns,
    read_all,
    superscript_stars,
)

FONT = "Arial Narrow"


def frun(text: str, *, sz: int = 20, bold: bool = False,
         va: str | None = None) -> str:
    rpr = (f'<w:rPr><w:rFonts w:ascii="{FONT}" w:hAnsi="{FONT}"/>'
           + ("<w:b/>" if bold else "")
           + (f'<w:vertAlign w:val="{va}"/>' if va else "")
           + f'<w:sz w:val="{sz}"/></w:rPr>')
    return f"<w:r>{rpr}<w:t>{text}</w:t></w:r>"


def cell(content: str, *, w: int = 1000, span: int | None = None) -> str:
    tcpr = (f'<w:tcPr><w:tcW w:w="{w}" w:type="dxa"/>'
            + (f'<w:gridSpan w:val="{span}"/>' if span else "")
            + "</w:tcPr>")
    return f'<w:tc>{tcpr}<w:p w14:paraId="AA">{content}</w:p></w:tc>'


def tbl(grid: list[int], *rows: str, layout: str | None = "fixed",
        tblw: tuple[int, str] | None = None) -> str:
    if tblw is None:
        tblw = (sum(grid), "dxa")
    pr = (f'<w:tblPr><w:tblW w:w="{tblw[0]}" w:type="{tblw[1]}"/>'
          + (f'<w:tblLayout w:type="{layout}"/>' if layout else "")
          + '<w:tblLook w:val="04A0"/></w:tblPr>')
    g = "<w:tblGrid>" + "".join(f'<w:gridCol w:w="{w}"/>' for w in grid) \
        + "</w:tblGrid>"
    return f"<w:tbl>{pr}{g}{''.join(rows)}</w:tbl>"


def doc(body: str) -> str:
    return f"<w:document {NS}><w:body>{body}</w:body></w:document>"


def regression_doc() -> str:
    """Label + coefficient + SE columns, equal data widths (832 dxa)."""
    return doc(tbl(
        [2700, 832, 832],
        "<w:tr>" + cell(frun(""), w=2700)
        + cell(frun("Coeff."), w=832) + cell(frun("Std.Err"), w=832)
        + "</w:tr>",
        "<w:tr>" + cell(frun("Professional/vocational education"), w=2700)
        + cell(frun("-0.250***"), w=832) + cell(frun("0.047"), w=832)
        + "</w:tr>",
    ))


def grid_of(xml: str) -> list[int]:
    return [int(w) for w in re.findall(r'<w:gridCol w:w="(\d+)"/>', xml)]


def test_coefficient_column_outgrows_the_se_column():
    out, rep = fit_columns(regression_doc(), read_all(regression_doc())[0])
    label, coef, se = grid_of(out)
    assert coef > se, (coef, se)
    assert se < 832 < coef            # the SE column funds the widening
    assert label + coef + se == 2700 + 832 + 832
    assert rep.columns[1].driver == "-0.250***"
    assert not rep.cramped


def test_total_width_and_tcw_stay_consistent():
    out, _ = fit_columns(regression_doc(), read_all(regression_doc())[0])
    widths = grid_of(out)
    assert f'<w:tblW w:w="{sum(widths)}" w:type="dxa"/>' in out
    for tr in re.findall(r"<w:tr>.*?</w:tr>", out, re.DOTALL):
        tcw = [int(w) for w in re.findall(r'<w:tcW w:w="(\d+)"', tr)]
        assert tcw == widths


def test_fitting_twice_is_a_fixed_point():
    once, _ = fit_columns(regression_doc(), read_all(regression_doc())[0])
    twice, rep = fit_columns(once, read_all(once)[0])
    assert grid_of(twice) == grid_of(once)
    assert all(c.old == c.new for c in rep.columns)


def test_superscript_stars_cost_less_than_inline_stars():
    def variant(stars: str) -> int:
        d = doc(tbl(
            [2000, 1000, 1000],
            "<w:tr>" + cell(frun("Label word here"), w=2000)
            + cell(frun("-0.250") + stars, w=1000)
            + cell(frun("0.047"), w=1000) + "</w:tr>"))
        out, _ = fit_columns(d, read_all(d)[0])
        return grid_of(out)[1]
    assert variant(frun("***", va="superscript")) < variant(frun("***"))


def _bold_column(text: str, bold: bool) -> int:
    d = doc(tbl(
        [2000, 1000, 1000],
        "<w:tr>" + cell(frun("Label word here"), w=2000)
        + cell(frun(text, bold=bold), w=1000)
        + cell(frun("0.047"), w=1000) + "</w:tr>"))
    out, _ = fit_columns(d, read_all(d)[0])
    return grid_of(out)[1]


def test_bold_LETTERS_cost_more_than_regular():
    assert _bold_column("bootstrap", True) > _bold_column("bootstrap", False)


def test_a_bold_NUMBER_costs_what_the_regular_one_does():
    """Tabular figures: in Times, Arial and Arial Narrow a bold digit is
    exactly as wide as a regular one, and so are the sign, the point and
    the stars. The single x1.05 bold factor bought every bold coefficient
    5% of room it never used (2026-12-11, read from the TTFs and held to
    Word by `pytest -m word`)."""
    assert _bold_column("-0.250***", True) == _bold_column("-0.250***", False)


@pytest.mark.parametrize("font", ["Arial Narrow", "Arial",
                                  "Times New Roman"])
def test_a_bold_word_is_measured_from_the_BOLD_face(font):
    """LI7 SIR-2, Table A8: "p, wild bootstrap" set as "p, wild" /
    "bootstrap", fitted to exactly its modelled need, broke as
    "bootstra" / "p" in Word. The bold face's own advances (Arial Narrow
    Bold 3,777 thousandths of an em for "bootstrap" against 3,419
    regular, x1.105) are what Word lays it out with; x1.05 was short."""
    from docxkit._table_layout import (
        _ARIAL_BOLD,
        _ARIAL_NARROW_BOLD,
        _TIMES_BOLD,
        _cell_extents,
    )
    face = {"Arial Narrow": _ARIAL_NARROW_BOLD, "Arial": _ARIAL_BOLD,
            "Times New Roman": _TIMES_BOLD}[font]
    tc = (f'<w:tc><w:p><w:r><w:rPr><w:b/><w:rFonts w:ascii="{font}"/>'
          '<w:sz w:val="20"/></w:rPr><w:t>bootstrap</w:t></w:r></w:p></w:tc>')

    full = _cell_extents(tc, (font, 20))[1]

    assert full == pytest.approx(sum(face[c] for c in "bootstrap") * 0.2)


def test_span_header_grows_its_columns_when_they_are_too_narrow():
    d = doc(tbl(
        [2000, 400, 400],
        "<w:tr>" + cell(frun("Heading"), w=2000)
        + cell(frun("Unbreakable-Header-Token"), w=800, span=2) + "</w:tr>",
        "<w:tr>" + cell(frun("A label with words"), w=2000)
        + cell(frun("1.0"), w=400) + cell(frun("2.0"), w=400) + "</w:tr>"))
    out, _ = fit_columns(d, read_all(d)[0])
    _, c1, c2 = grid_of(out)
    assert c1 + c2 > 800              # the span forced them wider
    assert sum(grid_of(out)) == 2800


def test_empty_spacer_column_keeps_its_width():
    d = doc(tbl(
        [2000, 1000, 146, 1000],
        "<w:tr>" + cell(frun("A label with words"), w=2000)
        + cell(frun("-0.250***"), w=1000) + cell(frun(""), w=146)
        + cell(frun("0.047"), w=1000) + "</w:tr>"))
    out, rep = fit_columns(d, read_all(d)[0])
    assert grid_of(out)[2] == 146
    assert rep.columns[2].driver == ""
    assert sum(grid_of(out)) == 4146


def test_shortfall_is_taken_from_the_wrappable_label_column():
    # a narrow table: numeric needs are non-negotiable, the label wraps
    d = doc(tbl(
        [1500, 750, 750],
        "<w:tr>" + cell(frun("Professional and vocational education "
                             "of the household head"), w=1500)
        + cell(frun("-0.250***"), w=750) + cell(frun("0.047"), w=750)
        + "</w:tr>"))
    out, rep = fit_columns(d, read_all(d)[0])
    label, coef, se = grid_of(out)
    assert label + coef + se == 3000
    assert label < 1500               # the label column paid for the fit
    assert coef > se
    assert not rep.cramped


def test_cramped_when_even_hard_minima_do_not_fit():
    d = doc(tbl(
        [400, 400],
        "<w:tr>" + cell(frun("Wide-unbreakable-content-here"), w=400)
        + cell(frun("-0.999*** wide"), w=400) + "</w:tr>"))
    out, rep = fit_columns(d, read_all(d)[0])
    assert rep.cramped
    assert sum(grid_of(out)) == 800   # still sums to the table width


def test_pct_table_needs_an_explicit_total():
    d = doc(tbl([2000, 1000, 1000],
                "<w:tr>" + cell(frun("A label with words"), w=2000)
                + cell(frun("-0.250***"), w=1000)
                + cell(frun("0.047"), w=1000) + "</w:tr>",
                layout=None, tblw=(4959, "pct")))
    out, rep = fit_columns(d, read_all(d)[0], total=9360)
    assert rep.total == 9360
    assert sum(grid_of(out)) == 9360
    assert '<w:tblW w:w="9360" w:type="dxa"/>' in out
    assert '<w:tblLayout w:type="fixed"/>' in out
    assert "pct" not in out


def test_refuses_a_tracked_table():
    d = regression_doc().replace(
        "</w:tr>",
        '</w:tr><w:tr><w:tc><w:tcPr><w:tcW w:w="832" w:type="dxa"/>'
        '</w:tcPr><w:p><w:ins w:id="9" w:author="A" '
        'w:date="2026-01-01T00:00:00Z"><w:r><w:t>x</w:t></w:r></w:ins>'
        "</w:p></w:tc></w:tr>", 1)
    with pytest.raises(AnchorError, match="tracked"):
        fit_columns(d, read_all(d)[0])


def test_result_still_parses_as_xml():
    from lxml import etree
    out, _ = fit_columns(regression_doc(), read_all(regression_doc())[0])
    etree.fromstring(out.encode("utf-8"))


# ------------------------------------------------- superscript stars -------


def test_superscript_stars_splits_and_raises_the_stars():
    d = regression_doc()
    out, n = superscript_stars(d, read_all(d)[0])
    assert n == 1
    assert read_all(out)[0].rows[1][1] == "-0.250***"   # text unchanged
    star_run = re.search(r"<w:r>(?:(?!</w:r>).)*vertAlign(?:(?!</w:r>).)*"
                         r"</w:r>", out, re.DOTALL)
    assert star_run and ">***<" in star_run.group(0)
    assert 'w:ascii="Arial Narrow"' in star_run.group(0)   # rPr cloned
    assert re.search(r'<w:szCs w:val="20"/><w:vertAlign', star_run.group(0)
                     ) or "<w:vertAlign" in star_run.group(0)


def test_superscript_stars_is_idempotent():
    d = regression_doc()
    once, n1 = superscript_stars(d, read_all(d)[0])
    twice, n2 = superscript_stars(once, read_all(once)[0])
    assert (n1, n2) == (1, 0)
    assert twice == once


def test_superscript_stars_ignores_prose_and_bare_numbers():
    d = doc(tbl(
        [3000, 1000],
        "<w:tr>" + cell(frun("*** significant at the 1% level"), w=3000)
        + cell(frun("0.047"), w=1000) + "</w:tr>"))
    out, n = superscript_stars(d, read_all(d)[0])
    assert n == 0
    assert out == d


def test_superscript_stars_then_fit_narrows_the_coefficient_column():
    d = regression_doc()
    plain, _ = fit_columns(d, read_all(d)[0])
    raised, n = superscript_stars(d, read_all(d)[0])
    raised, _ = fit_columns(raised, read_all(raised)[0])
    assert n == 1
    assert grid_of(raised)[1] < grid_of(plain)[1]
    assert grid_of(raised)[0] > grid_of(plain)[0]   # label got the width


def test_superscript_stars_result_parses():
    from lxml import etree
    out, _ = superscript_stars(regression_doc(),
                               read_all(regression_doc())[0])
    etree.fromstring(out.encode("utf-8"))


# ------------------------------------------------- closing rule ------------


def test_bottom_border_rules_off_the_last_row():
    d = regression_doc()
    out, n = bottom_border(d, read_all(d)[0])
    assert n == 3
    last_tr = re.findall(r"<w:tr>.*?</w:tr>", out, re.DOTALL)[-1]
    assert last_tr.count('<w:bottom w:val="double" w:sz="4" '
                         'w:space="0" w:color="auto"/>') == 3
    first_tr = re.findall(r"<w:tr>.*?</w:tr>", out, re.DOTALL)[0]
    assert "double" not in first_tr          # only the last row


def test_bottom_border_replaces_an_existing_nil_edge():
    d = regression_doc().replace(
        '<w:tcPr><w:tcW w:w="832" w:type="dxa"/></w:tcPr>',
        '<w:tcPr><w:tcW w:w="832" w:type="dxa"/><w:tcBorders>'
        '<w:top w:val="nil"/><w:bottom w:val="nil"/></w:tcBorders></w:tcPr>')
    out, _ = bottom_border(d, read_all(d)[0])
    last_tr = re.findall(r"<w:tr>.*?</w:tr>", out, re.DOTALL)[-1]
    assert '<w:bottom w:val="nil"/>' not in last_tr
    assert '<w:top w:val="nil"/>' in last_tr     # other edges untouched


def test_bottom_border_is_idempotent():
    d = regression_doc()
    once, n1 = bottom_border(d, read_all(d)[0])
    twice, n2 = bottom_border(once, read_all(once)[0])
    assert (n1, n2) == (3, 0)
    assert twice == once


def test_bottom_border_result_parses():
    from lxml import etree
    out, _ = bottom_border(regression_doc(), read_all(regression_doc())[0])
    etree.fromstring(out.encode("utf-8"))


_RULE = '<w:bottom w:val="double" w:sz="4" w:space="0" w:color="auto"/>'
_RED = ('<w:top w:val="single" w:sz="12" w:space="0" w:color="FF0000"/>'
        '<w:left w:val="single" w:sz="12" w:space="0" w:color="FF0000"/>')


def _ruled_doc(last_cell: str) -> str:
    """Two columns; the last row is `c` and `last_cell`."""
    def plain(text: str) -> str:
        return f"<w:tc><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:tc>"
    return doc('<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="1000"/>'
               '<w:gridCol w:w="1000"/></w:tblGrid>'
               f"<w:tr>{plain('a')}{plain('b')}</w:tr>"
               f"<w:tr>{plain('c')}{last_cell}</w:tr></w:tbl>")


def _holding(borders: str, own: str = "") -> str:
    """A last-row cell holding a one-cell table whose cell has
    `borders` — and, unless `own` gives it a `w:tcPr`, none of its own."""
    return (f'<w:tc>{own}<w:tbl><w:tblPr/><w:tblGrid><w:gridCol w:w="500"/>'
            '</w:tblGrid><w:tr><w:tc><w:tcPr><w:tcBorders>'
            f"{borders}</w:tcBorders></w:tcPr><w:p><w:r><w:t>in</w:t>"
            "</w:r></w:p></w:tc></w:tr></w:tbl>"
            "<w:p><w:r><w:t>d</w:t></w:r></w:p></w:tc>")


def _own_edges(xml: str) -> list[list[str]]:
    """Each last-row cell's OWN border edges, `side=val/color`, read by
    a parser — the outer table's cells only."""
    from lxml import etree
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    tbl = etree.fromstring(xml.encode("utf-8")).find(f"{w}body/{w}tbl")
    assert tbl is not None
    last = tbl.findall(f"{w}tr")[-1]
    return [[f"{e.tag[len(w):]}={e.get(w + 'val')}/{e.get(w + 'color')}"
             for e in tc.findall(f"{w}tcPr/{w}tcBorders/*")]
            for tc in last.findall(f"{w}tc")]


def test_a_NESTED_cell_s_rule_does_not_answer_for_its_holder():
    """`already` searched the whole cell, nested table included, so an
    inner cell carrying the very rule this writes had the HOLDER skipped
    as done: one cell changed, the holder left with no `w:tcPr` at all,
    and the closing line stopping short of that column (2026-12-18)."""
    xml = _ruled_doc(_holding(_RULE))

    out, n = bottom_border(xml, read_all(xml)[0])

    assert n == 2
    assert _own_edges(out) == [["bottom=double/auto"]] * 2


def test_a_NESTED_cell_s_other_edges_are_not_copied_to_its_holder():
    """`existing` was the first `w:tcBorders` anywhere in the cell: the
    inner cell's red top and left came out on the OUTER cell beside the
    rule — two edges nobody asked for."""
    xml = _ruled_doc(_holding(_RED))

    out, _ = bottom_border(xml, read_all(xml)[0])

    assert _own_edges(out)[1] == ["bottom=double/auto"]
    assert out.count('w:color="FF0000"') == 2          # still inside


def test_a_holder_WITH_properties_reads_its_own_not_the_nested_ones():
    """The two above, with a holder that HAS a `w:tcPr` — the ordinary
    shape, a width at least. Its own properties are found, and the rule
    search and the edge copy still stay inside them: a whole-cell search
    behind that lookup finds the nested cell's borders first.

    First, own properties with no borders: nothing nested is copied.
    Then own borders without the rule, beside a nested cell that has it:
    the holder is not "already ruled"."""
    width = '<w:tcPr><w:tcW w:w="1000" w:type="dxa"/></w:tcPr>'
    xml = _ruled_doc(_holding(_RED, own=width))

    out, _ = bottom_border(xml, read_all(xml)[0])

    assert _own_edges(out)[1] == ["bottom=double/auto"]

    nil_top = ('<w:tcPr><w:tcBorders><w:top w:val="nil"/></w:tcBorders>'
               "</w:tcPr>")
    xml = _ruled_doc(_holding(_RULE, own=nil_top))

    out, n = bottom_border(xml, read_all(xml)[0])

    assert n == 2
    assert _own_edges(out)[1] == ["top=nil/None", "bottom=double/auto"]


def test_a_PARAGRAPH_border_is_not_the_cell_s_rule():
    """A paragraph's bottom border is spelled `<w:bottom .../>` too, in
    `w:pPr/w:pBdr`. Taken for the cell's edge, it left the cell unruled:
    a line under one paragraph, inset by the padding, standing in for
    the table's closing rule."""
    xml = _ruled_doc("<w:tc><w:p><w:pPr><w:pBdr>" + _RULE
                     + "</w:pBdr></w:pPr><w:r><w:t>d</w:t></w:r></w:p>"
                     "</w:tc>")

    out, n = bottom_border(xml, read_all(xml)[0])

    assert n == 2
    assert _own_edges(out) == [["bottom=double/auto"]] * 2
    assert "<w:pBdr>" + _RULE + "</w:pBdr>" in out     # left alone


def test_a_cell_s_OWN_rule_still_reads_as_done_beside_its_margins():
    """The fix reads the cell's own `w:tcPr` — where `w:tcMar` spells
    `<w:bottom w:w=… w:type=…/>` as well. A margin is not a rule, and the
    cell's own rule is still found past it: one change, not two."""
    xml = _ruled_doc("<w:tc><w:tcPr><w:tcBorders>" + _RULE
                     + '</w:tcBorders><w:tcMar><w:bottom w:w="0" '
                     'w:type="dxa"/></w:tcMar></w:tcPr>'
                     "<w:p><w:r><w:t>d</w:t></w:r></w:p></w:tc>")

    out, n = bottom_border(xml, read_all(xml)[0])

    assert n == 1
    assert _own_edges(out) == [["bottom=double/auto"]] * 2


# ------------------------------------------------- margins -----------------


def test_margin_shrinks_the_padding_and_is_written_to_the_table():
    d = doc(tbl(
        [1000, 700, 700],
        "<w:tr>" + cell(frun("Some label here"), w=1000)
        + cell(frun("-0.250***"), w=700) + cell(frun("0.047"), w=700)
        + "</w:tr>"))
    wide, _ = fit_columns(d, read_all(d)[0])
    tight, _rep = fit_columns(d, read_all(d)[0], margin=30)
    assert ('<w:tblCellMar><w:left w:w="30" w:type="dxa"/>'
            '<w:right w:w="30" w:type="dxa"/></w:tblCellMar>') in tight
    # 156 dxa less padding per column frees width for the label
    assert grid_of(tight)[0] > grid_of(wide)[0]


def test_margin_can_rescue_a_cramped_table():
    d = doc(tbl(
        [700, 600, 600, 600, 600],
        "<w:tr>" + cell(frun("Labels wrap fine"), w=700)
        + "".join(cell(frun("14.000"), w=600) for _ in range(4))
        + "</w:tr>"))
    _, default_rep = fit_columns(d, read_all(d)[0])
    _, tight_rep = fit_columns(d, read_all(d)[0], margin=20)
    assert default_rep.cramped and not tight_rep.cramped


# ------------------------------------------------- page break --------------


def test_page_break_before_inserts_and_is_idempotent():
    from docxkit.find import page_break_before
    d = doc("<w:p><w:pPr><w:pStyle w:val=\"Caption\"/></w:pPr>"
            "<w:r><w:t>Table 3: Results</w:t></w:r></w:p>")
    once = page_break_before(d, "Table 3:")
    assert ('<w:pStyle w:val="Caption"/><w:pageBreakBefore/>') in once
    assert page_break_before(once, "Table 3:") == once


def test_slash_is_a_break_opportunity_but_hyphen_is_not():
    def label_hard(text: str) -> int:
        d = doc(tbl(
            [900, 700, 700],
            "<w:tr>" + cell(frun(text), w=900)
            + cell(frun("-0.250***"), w=700) + cell(frun("0.047"), w=700)
            + "</w:tr>"))
        out, _ = fit_columns(d, read_all(d)[0])
        return grid_of(out)[0]
    # the slash splits the cluster; the hyphen must not (a negative
    # coefficient's sign is never a licensed break), so the slashed
    # variant needs far less width than the hyphenated one
    assert label_hard("Professional/vocational") \
        < label_hard("Professional-vocational") - 200


def test_arial_narrow_is_a_uniform_scaling_of_arial():
    """It is 0.820 of Arial in every character, digits included.

    This test used to assert the opposite — digits at 501 (0.90) and
    letters at 0.835 — because it was written from the same hand-tuned
    numbers it was meant to check, and a test that only repeats the
    model's belief cannot contradict it. Word says 456 for a digit
    (0.820 x 556) and agrees with 0.820 for every printable ASCII
    character within 0.4%; `tests/test_width_model.py -m word` is what
    holds these to a measurement rather than to each other.
    """
    from docxkit.tables import _ARIAL, _ARIAL_NARROW
    assert _ARIAL_NARROW["0"] == 456
    assert all(_ARIAL_NARROW[ch] == round(_ARIAL[ch] * 0.820)
               for ch in _ARIAL)
    # The two Arial entries the measurement corrected, kept here so a
    # revert shows up without Word: K was 722 (Helvetica's is 667) and P
    # was in no group at all, taking the 600 fallback.
    assert _ARIAL["K"] == 667
    assert _ARIAL["P"] == 667
    assert _ARIAL["!"] == 278


#: One character per width group, both faces. `tests/test_width_model.py`
#: is the oracle and is marked `word`, so a plain `pytest` deselects the
#: whole of it — which left every width in `_table_layout`'s module scope
#: unguarded in CI, one live mutant per group, each of them a column
#: measured against the wrong font.
ANCHORS_TIMES = {" ": 250, ",": 250, ".": 250, "0": 500, "9": 500,
                 "M": 889, "W": 944, "%": 833, "@": 921, "—": 1000}
ANCHORS_ARIAL = {"0": 556, "9": 556, "M": 833, "W": 944, "%": 889,
                 "@": 1015, "—": 1000}


def test_the_width_ANCHORS_still_read_what_they_were_measured_at():
    """Anchors, not a measurement: `pytest -m word` is what may change
    them. Their job is to make a silent edit to a group key loud."""
    from docxkit._table_layout import _ARIAL, _TIMES

    assert {ch: _TIMES[ch] for ch in ANCHORS_TIMES} == ANCHORS_TIMES
    assert {ch: _ARIAL[ch] for ch in ANCHORS_ARIAL} == ANCHORS_ARIAL


#: The width GROUPS each table is built from, and what it adds up to.
#: Named anchors cover the characters whose value has a story; these two
#: cover the rest, which is 40-odd numbers no assertion could carry
#: readably. Any digit edited moves the set; any character moved between
#: groups moves the sum.
#:
#: They are a change-detector and nothing more — `pytest -m word` is the
#: measurement, and these exist because a plain `pytest` deselects it.
#: A `-m` mark on the only test that checks a table is an exemption, and
#: an exemption wants a second line of defence.
TIMES_GROUPS = [180, 200, 250, 278, 333, 389, 408, 444, 469, 480, 500,
                541, 556, 564, 611, 667, 722, 778, 833, 889, 921, 944,
                1000]
ARIAL_GROUPS = [191, 222, 260, 278, 333, 334, 355, 389, 469, 500, 556,
                584, 611, 667, 722, 778, 833, 889, 944, 1000, 1015]


def test_the_width_GROUPS_are_the_ones_that_were_measured():
    """Every distinct width in each table, and the total across all 103
    characters. A single digit in a group key moves the set; a character
    moved from one group to another leaves the set alone and moves the
    sum."""
    from docxkit._table_layout import _ARIAL, _TIMES

    assert sorted(set(_TIMES.values())) == TIMES_GROUPS
    assert sorted(set(_ARIAL.values())) == ARIAL_GROUPS
    assert (len(_TIMES), sum(_TIMES.values())) == (103, 52326)
    assert (len(_ARIAL), sum(_ARIAL.values())) == (103, 53586)


def test_every_printable_ASCII_has_a_width_in_every_face():
    """The omission failure, which the module's own comment calls the
    worse of the two: "!" and "P" were in no Arial group at all and
    predicted 600 against 278 and 667. Nothing about a table's shape
    says which characters it forgot — it still has twenty groups and
    reads as complete. The bold faces too, since 2026-12-18: they came
    in on 12-11 with no offline check at all."""
    import string

    from docxkit._table_layout import (
        _ARIAL,
        _ARIAL_BOLD,
        _ARIAL_NARROW,
        _ARIAL_NARROW_BOLD,
        _TIMES,
        _TIMES_BOLD,
    )

    printable = set(string.printable) - set("\t\n\r\x0b\x0c")
    for name, table in (("Times", _TIMES), ("Arial", _ARIAL),
                        ("Arial Narrow", _ARIAL_NARROW),
                        ("Times Bold", _TIMES_BOLD),
                        ("Arial Bold", _ARIAL_BOLD),
                        ("Arial Narrow Bold", _ARIAL_NARROW_BOLD)):
        assert not sorted(printable - set(table)), \
            f"{name} has no width for {sorted(printable - set(table))}"


def _width_literals() -> dict[str, ast.Dict]:
    """Each `_widths({...})` table as WRITTEN: the dict literal itself.

    The built table cannot answer either question below. It is a dict
    from character to width, so its keys are unique whatever the source
    said — which is why this test, until 2026-12-18, compared
    `len(list(d))` with `len(set(d))` and could not fail.
    """
    from docxkit import _table_layout

    tree = ast.parse(Path(_table_layout.__file__).read_text(encoding="utf-8"))
    return {node.targets[0].id: node.value.args[0]
            for node in tree.body
            if isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and getattr(node.value.func, "id", "") == "_widths"
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value.args[0], ast.Dict)}


def test_a_character_belongs_to_ONE_width_group():
    """The groups are keyed by WIDTH, so a character written into two of
    them takes the later one silently and the table still looks
    complete. Only counting the characters AS WRITTEN says otherwise."""
    from docxkit import _table_layout

    tables = _width_literals()
    assert set(tables) == {"_TIMES", "_ARIAL", "_TIMES_BOLD", "_ARIAL_BOLD"}
    for name, groups in tables.items():
        written = "".join(v.value for v in groups.values
                          if isinstance(v, ast.Constant)
                          and isinstance(v.value, str))
        assert len(written) == len(getattr(_table_layout, name)), name


def test_no_two_groups_share_a_WIDTH():
    """The other way to lose a group without a trace: two keys equal. A
    dict literal keeps the LATER one, so every character of the earlier
    group falls to the 600 fallback — 555 written as 556 in Times Bold
    dropped `"` that way, 8 % too wide, and the table still read as
    twenty groups to anyone who did not count (mutation sweep,
    2026-12-18)."""
    for name, groups in _width_literals().items():
        keys = [k.value for k in groups.keys if isinstance(k, ast.Constant)]
        assert len(keys) == len(set(keys)), name


#: The BOLD tables' groups and totals, for the same reason as the regular
#: ones above: `pytest -m word` is their measurement and a plain `pytest`
#: deselects it. They arrived on 2026-12-11 with no second line of
#: defence, and a whole-module sweep a week later found 65 width edits in
#: them that no offline test noticed.
TIMES_BOLD_GROUPS = [220, 250, 278, 333, 389, 394, 444, 500, 520, 555, 556,
                     570, 581, 611, 667, 722, 778, 833, 930, 944, 1000]
ARIAL_BOLD_GROUPS = [238, 278, 280, 333, 389, 474, 500, 556, 584, 611, 667,
                     722, 778, 833, 889, 944, 975, 1000]


def test_the_BOLD_width_GROUPS_are_the_ones_that_were_measured():
    """Every distinct width in each bold table, and the total across its
    102 characters. Arial Narrow Bold is Arial Bold at 0.820, so it is
    held through this one."""
    from docxkit._table_layout import _ARIAL_BOLD, _TIMES_BOLD

    assert sorted(set(_TIMES_BOLD.values())) == TIMES_BOLD_GROUPS
    assert sorted(set(_ARIAL_BOLD.values())) == ARIAL_BOLD_GROUPS
    assert (len(_TIMES_BOLD), sum(_TIMES_BOLD.values())) == (102, 54581)
    assert (len(_ARIAL_BOLD), sum(_ARIAL_BOLD.values())) == (102, 56063)


def test_an_ALIASED_face_borrows_a_table_and_one_number():
    """The alias map is where a font nobody measured gets its answer,
    and the scale is the whole of the correction: Verdana at 1.145 is
    14.5 % wider than Arial, and at 1.0 every Verdana column in the
    paper is measured a seventh short."""
    from docxkit._table_layout import (
        _ARIAL,
        _ARIAL_NARROW,
        _FONT_ALIASES,
        _TIMES,
    )

    assert _FONT_ALIASES == {
        "times new roman": (_TIMES, 1.0), "cambria": (_TIMES, 1.05),
        "georgia": (_TIMES, 1.09), "garamond": (_TIMES, 0.956),
        "arial": (_ARIAL, 1.0), "helvetica": (_ARIAL, 1.0),
        "arial narrow": (_ARIAL_NARROW, 1.0), "calibri": (_ARIAL, 0.908),
        "segoe ui": (_ARIAL, 0.98), "tahoma": (_ARIAL, 0.993),
        "verdana": (_ARIAL, 1.145),
    }


def test_a_BOLD_run_reads_its_face_s_bold_table_or_one_more_number():
    """The bold half of the same map. A face with real metrics reads its
    own bold table — Helvetica is Arial's, so Arial Bold's — and an
    aliased one multiplies its regular prediction by Word's bold/regular
    ratio for that face. `pytest -m word` holds those ratios to Word in
    aggregate; nothing offline held them at all, so a scale of 0.073 or
    2.073 for Cambria passed every everyday test (2026-12-18)."""
    from docxkit._table_layout import (
        _ARIAL_BOLD,
        _ARIAL_NARROW_BOLD,
        _BOLD_DEFAULT,
        _BOLD_FACES,
        _BOLD_SCALE,
        _TIMES_BOLD,
    )

    assert _BOLD_FACES == {
        "times new roman": (_TIMES_BOLD, 1.0), "arial": (_ARIAL_BOLD, 1.0),
        "helvetica": (_ARIAL_BOLD, 1.0),
        "arial narrow": (_ARIAL_NARROW_BOLD, 1.0),
    }
    assert _BOLD_SCALE == {
        "calibri": 1.017, "cambria": 1.073, "garamond": 1.064,
        "georgia": 1.155, "tahoma": 1.148, "verdana": 1.116,
    }
    assert _BOLD_DEFAULT == 1.05


def test_page_break_before_creates_ppr_when_missing():
    from lxml import etree

    from docxkit.find import page_break_before
    d = doc("<w:p><w:r><w:t>Table 4: More results</w:t></w:r></w:p>")
    out = page_break_before(d, "Table 4:")
    assert "<w:pPr><w:pageBreakBefore/></w:pPr><w:r>" in out
    etree.fromstring(out.encode("utf-8"))


# ---------------------------------------- what the mutation sweep found ---

def test_a_run_that_states_only_hAnsi_is_measured_in_that_font():
    """The comment on `_HANSI_RE` says a document from another producer
    may state only w:hAnsi, and that reading one and not the other drops
    the run to the table's fallback face. Every fixture here states
    BOTH, so the fallback chain could be inverted and nothing noticed."""
    # The table-level FALLBACK is what the hAnsi half feeds, and a run
    # that states a font of its own never asks for it. So the cell that
    # has to be measured states nothing, and the rest of the table
    # states w:hAnsi only — which is the shape a non-Word producer
    # writes, and the one where reading w:ascii alone silently drops the
    # whole table to Times. Two earlier versions of this test could not
    # tell the two readings apart, because every run named its own font.
    def table_of(measured: str, neighbour: str) -> list[int]:
        d = tbl([2000, 2000],
                f"<w:tr>{cell(measured, w=2000)}{cell(neighbour, w=2000)}"
                "</w:tr>")
        out, _ = fit_columns(d, read_all(d)[0])
        return grid_of(out)

    def r(text: str, rfonts: str = "") -> str:
        return (f'<w:r><w:rPr>{rfonts}<w:sz w:val="20"/></w:rPr>'
                f"<w:t>{text}</w:t></w:r>")

    # The reference is measured from the run's OWN w:ascii, which no
    # fallback rule can touch. Comparing two FALLBACK tables to each
    # other cannot work: the misreading sends both of them to Times, so
    # they agree with each other while both being wrong.
    stated = table_of(r("WWWWWWWWWW", f'<w:rFonts w:ascii="{FONT}"/>'),
                      r("x", f'<w:rFonts w:ascii="{FONT}"/>'))
    hansi = f'<w:rFonts w:hAnsi="{FONT}"/>'
    inherited = table_of(r("WWWWWWWWWW"), r("x", hansi))
    assert inherited == stated, \
        "the bare run fell back to Times: w:hAnsi was not read"
    other = '<w:rFonts w:hAnsi="Times New Roman"/>'
    assert table_of(r("WWWWWWWWWW"), r("x", other)) != stated, \
        "the fixture cannot see a font change at all"


def test_superscript_stars_survives_a_run_with_no_text_node():
    """`if t and t.group(2)` as `or` dereferences None the moment a
    starred cell holds a run with no w:t — a bookmark run, a break, a
    field. The suite's starred cells were all plain text runs."""
    starred = ("<w:r><w:rPr><w:noProof/></w:rPr></w:r>"
               + frun("-0.250***"))
    d = tbl([2000, 2000],
            f"<w:tr>{cell(frun('Label'), w=2000)}{cell(starred, w=2000)}"
            "</w:tr>")
    out, n = superscript_stars(d, read_all(d)[0])
    assert n == 1
    assert read_all(out)[0].rows[0][1] == "-0.250***"
    assert "vertAlign" in out


@pytest.mark.parametrize("sz", [97, 200, -1])
def test_a_border_size_outside_words_range_is_refused(sz):
    """ST_EighthPointMeasure is 0..96 and Word CLAMPS outside it, so a
    number out here is a caller's mistake rather than a hairline rule —
    which is why the guard exists and why its edge has to be pinned."""
    d = tbl([2000], f"<w:tr>{cell(frun('x'), w=2000)}</w:tr>")
    with pytest.raises(AnchorError, match="eighths of a point"):
        bottom_border(d, read_all(d)[0], sz=sz)


def test_a_border_size_at_the_edge_is_accepted():
    d = tbl([2000], f"<w:tr>{cell(frun('x'), w=2000)}</w:tr>")
    out, n = bottom_border(d, read_all(d)[0], sz=96)
    assert n == 1 and 'w:sz="96"' in out

def test_a_TAB_in_a_cell_measures_four_spaces_wide():
    """`_TAB_SPACES = 4.0`. A tab is how these tables write an indent —
    a nested row label, a continued category — and it is an ELEMENT,
    `<w:tab/>`, not a character in the text: as a character it takes the
    600 fallback, which is a different number for a different reason.

    Measured as one space the label column comes up short by three per
    level, which is where a wrapped stub row comes from."""
    from docxkit._table_layout import _cell_extents

    def width(inner: str) -> float:
        return _cell_extents(
            f"<w:tc><w:p><w:r>{inner}</w:r></w:p></w:tc>",
            ("Times New Roman", 24))[1]

    t = '<w:t xml:space="preserve">x</w:t>'
    plain = width(t + t)
    spaced = width(t + '<w:t xml:space="preserve"> </w:t>' + t)
    tabbed = width(t + "<w:tab/>" + t)

    assert spaced > plain, "the fixture has to measure a space at all"
    assert tabbed - plain == pytest.approx(4 * (spaced - plain))


# --- the same table, its properties closed ` />` -----------------------
#
# `<w:sz w:val="20" />` is the element `<w:sz w:val="20"/>` is. Other
# producers write the space: of 2,954 corpus packages, 32 hold such a
# `w:sz` (16,373 of them), 32 a `w:b`, 22 a `w:vertAlign`, 13 a
# `w:gridCol` and 8 a `w:gridSpan` (5,183). The width model read each
# property only as `…"/>`, so on those documents a size fell back to the
# table's commonest, a bold or superscript run measured plain, a merged
# cell counted as one column, and a grid read as absent.


def _every_measure() -> str:
    """A table whose fit depends on each property the model reads."""
    return doc(tbl(
        [2000, 1000, 1000],
        "<w:tr>" + cell(frun("Row label"), w=2000)
        + cell(frun("A heading spanning both data columns"), w=2000, span=2)
        + "</w:tr>",
        "<w:tr>" + cell(frun("A long wrappable label for the row"), w=2000)
        + cell(frun("-0.250", bold=True) + frun("***", va="superscript"),
               w=1000)
        + cell(frun("0.047", sz=28), w=1000) + "</w:tr>"))


@pytest.mark.parametrize("element", ["sz", "b", "vertAlign", "gridCol",
                                     "gridSpan"])
def test_a_table_fits_the_same_whatever_its_self_close_SPELLING(element):
    xml = _every_measure()
    spaced = re.sub(rf"(<w:{element}\b[^>]*?)/>", r"\1 />", xml)
    assert spaced != xml

    _, want = fit_columns(xml, read_all(xml)[0])
    _, got = fit_columns(spaced, read_all(spaced)[0])

    assert [c.new for c in got.columns] == [c.new for c in want.columns]


# --- the three LI7 / AFI fit entries (2026-12-11) ------------------------
#
# Totals are chosen from the fixtures' own needs so each test sits in the
# regime it is about; `_needs` reads them, so a change to the width model
# moves the totals with it rather than silently out of the regime.

_LABEL = "Living without a partner, age 70–74"
_HEADED = [["Term", "Estimate", "p, wild bootstrap", "p, cluster-robust"],
           [_LABEL, "0.123", "&lt;0.001", "–"],
           ["Age 75+", "-0.045", "0.004", "0.210"]]
_CI = [["Term", "Estimate", "95% CI"],
       [_LABEL, "0.123", "0.445 to 0.810"],
       ["Age 75+", "-0.045", "−0.36 (0.004)"]]


def _table_of(rows: list[list[str]]) -> str:
    grid = [1000] * len(rows[0])
    return doc(tbl(grid, *("<w:tr>" + "".join(cell(frun(t)) for t in r)
                           + "</w:tr>" for r in rows)))


def _needs(rows: list[list[str]], *, header_full: bool = True
           ) -> tuple[list[int], list[int]]:
    from docxkit._table_layout import _column_needs
    body = _table_of(rows)
    grid = [1000] * len(rows[0])
    need_h, need_f, _, _ = _column_needs(body, grid, 216, 1.05,
                                         header_full=header_full)
    return need_h, need_f


def test_a_long_column_HEADER_wraps_before_the_body_labels_do():
    """LI7 SIR-2, Table A7: "p, wild bootstrap" (1,461 dxa) over values
    of 676 kept its whole line, the shortfall landed on the term column
    and its labels wrapped on ~100 rows. A header wraps once per table,
    a label once per row — the spanning header's rule, for every one."""
    want = sum(_needs(_HEADED)[1])
    body_only = sum(_needs(_HEADED, header_full=False)[1])
    total = (want + body_only) // 2      # the headers' lines do not fit
    xml = _table_of(_HEADED)

    out, rep = fit_columns(xml, read_all(xml)[0], total=total)

    assert grid_of(out)[0] >= _needs(_HEADED)[1][0], "the label wraps"
    assert not rep.cramped


def test_a_long_column_header_KEEPS_its_line_when_there_is_room():
    """The relaxation is a fallback, not a rule: with room for every
    whole line, a header gets its own."""
    _, need_f = _needs(_HEADED)
    xml = _table_of(_HEADED)

    out, _ = fit_columns(xml, read_all(xml)[0], total=sum(need_f) + 300)

    assert all(w >= n for w, n in zip(grid_of(out), need_f, strict=True))


def test_a_confidence_INTERVAL_keeps_its_line_when_the_table_is_shaved():
    """LI7 SIR-2, Table A7: "0.445 to 0.810" measured as three words, so
    its hard need was "0.445" and its column had the most room bar the
    labels; it was shaved first and wrapped on all 207 rows. Two
    numbers a space apart are one value to a reader."""
    _, need_f = _needs(_CI)
    xml = _table_of(_CI)

    out, _ = fit_columns(xml, read_all(xml)[0], total=sum(need_f) - 300)

    assert grid_of(out)[2] >= need_f[2]


@pytest.mark.parametrize("text,one", [
    ("0.445 to 0.810", True), ("−0.36 (0.004)", True),
    ("-0.10 (0.72)", True), ("[0.12, 0.30]", True), ("1 234", True),
    ("0.214 ***", True), ("&lt;0.001 (n.s.)", False),
    ("Age 70 to 74", False), ("2.0", False), ("– –", False),
    ("Total 12", False),
])
def test_a_cell_of_NUMBERS_is_one_unbreakable_value(text, one):
    from docxkit._table_layout import _cell_extents
    tc = f"<w:tc><w:p>{frun(text)}</w:p></w:tc>"

    hard, full, _ = _cell_extents(tc, (FONT, 20))

    assert (hard == full) is one or " " not in text


def test_a_stub_that_cannot_have_its_line_takes_what_the_values_LEAVE():
    """AFI r8, Table A7: with the stub's whole line past the page beside
    the value columns' minima, the pin fell through to the ordinary
    division, which shaved the stub hardest (it has the most room) and
    said cramped=False: 1,197 dxa against 1,947, three names wrapped.
    The stub now takes everything the values' minima leave, and the
    report says a row label will wrap."""
    need_h, need_f = _needs(_HEADED, header_full=False)
    total = need_h[0] + sum(need_h[1:]) + (need_f[0] - need_h[0]) // 2
    xml = _table_of(_HEADED)

    out, rep = fit_columns(xml, read_all(xml)[0], total=total,
                           pin_stub=True)

    assert grid_of(out)[1:] == need_h[1:]
    assert grid_of(out)[0] == total - sum(need_h[1:])
    assert rep.cramped


# --- the 2026-12-18 whole-module sweep: when the header lines give way --
#
# `fit_columns` re-measures with ``header_full=False`` only when the whole
# lines do not fit in what the SPACERS leave. The tests above sit well
# inside each regime and have no spacer, so the comparison's edge and its
# subtraction were both free to move.


def test_by_DEFAULT_a_header_row_is_held_to_its_WHOLE_line():
    """``header_full=True`` measures "p, wild bootstrap" as the line it
    is, which is what a header gets whenever the lines fit.

    Pinned against `_cell_extents` rather than against `_column_needs`
    itself: the tests above compare the function with itself, so a
    reading that swapped its two modes over agreed with itself and
    passed them all."""
    from docxkit._table_layout import _cell_extents

    line = _cell_extents(f"<w:tc><w:p>{frun(_HEADED[0][2])}</w:p></w:tc>",
                         (FONT, 20))[1]

    assert _needs(_HEADED)[1][2] == math.ceil(line * 1.05) + 216


@pytest.mark.parametrize("count", [2, 3])
def test_a_RELAXED_header_row_costs_only_its_longest_WORDS(count):
    """``header_full=False`` holds a header row's cells to their hard
    need: the same table with each heading cut to its longest word
    needs exactly what it does.

    From two rows on. `len(rows) < 2` is the one exception — a one-row
    table is all header and has none to give up. Read as `< 3`, a
    two-row table kept its header line however tight it was; read as
    `!= 2`, ONLY a two-row table relaxed and no longer one ever did."""
    rows = _HEADED[:count]
    cut = [["Term", "Estimate", "bootstrap", "cluster-robust"], *rows[1:]]

    assert _needs(rows, header_full=False)[1] == _needs(cut)[1]
    assert _needs(rows)[1] != _needs(cut)[1], "the fixture has to relax"


def test_whole_lines_that_fit_EXACTLY_are_all_kept():
    """`sum(need_f) > total - spacers`: the header lines give way only
    when they do NOT fit. At exactly their sum they do, and every column
    is written at exactly its whole line; relaxed at the edge, the
    header column is handed a proportional share of a smaller total and
    wraps for no reason."""
    _, need_f = _needs(_HEADED)
    xml = _table_of(_HEADED)

    out, rep = fit_columns(xml, read_all(xml)[0], total=sum(need_f))

    assert grid_of(out) == need_f
    assert not rep.cramped


def _with_spacer(rows: list[list[str]], spacer: int) -> str:
    """`rows` with an empty gutter column of `spacer` dxa after the
    label: a column no cell writes into, which keeps its width."""
    grid = [1000, spacer] + [1000] * (len(rows[0]) - 1)
    return doc(tbl(grid, *(
        "<w:tr>" + cell(frun(r[0])) + cell(frun(""), w=spacer)
        + "".join(cell(frun(t)) for t in r[1:]) + "</w:tr>" for r in rows)))


def test_a_SPACER_s_width_is_not_room_the_header_lines_can_use():
    """`total - spacers`. A gutter keeps its width whatever the fit
    does, so the whole lines compete for what is left after it. Counted
    against the full total instead, the header lines look as though they
    fit, nothing gives way, and the shortfall is shaved off the label
    column — which then wraps on every row.

    The total sits between the two readings: short of the lines by a
    little, with room for them once the headings drop to their longest
    words. It is chosen with the spacer's bit CLEAR in it, because
    `total ^ spacers` IS `total - spacers` whenever that bit is set."""
    spacer = 256
    full = _needs(_HEADED)[1]
    relaxed = _needs(_HEADED, header_full=False)[1]
    short = next(d for d in range(2, sum(full) - sum(relaxed))
                 if not (sum(full) + spacer - d) & spacer)
    xml = _with_spacer(_HEADED, spacer)

    out, rep = fit_columns(xml, read_all(xml)[0],
                           total=sum(full) + spacer - short)

    widths = grid_of(out)
    assert widths[1] == spacer, "the gutter keeps its width"
    assert widths[0] >= full[0], "the label wraps"
    assert not rep.cramped


def test_a_header_KEEPS_its_line_beside_a_spacer_when_there_is_room():
    """The same table with room for every whole line after the gutter:
    nothing gives way. The spacer is the reason this is a test of its
    own — without one, every reading of `total - spacers` is `total`."""
    spacer = 256
    full = _needs(_HEADED)[1]
    xml = _with_spacer(_HEADED, spacer)

    out, _ = fit_columns(xml, read_all(xml)[0],
                         total=sum(full) + spacer + 300)

    widths = grid_of(out)
    assert widths[1] == spacer
    assert all(w >= n for w, n in zip([widths[0], *widths[2:]], full,
                                      strict=True))


def test_a_total_of_ONE_dxa_is_positive_and_is_divided():
    """`total <= 0` is the refusal, and its message is the reason: a
    table width must be positive. One dxa is positive — absurd, and
    reported as cramped, but a width the arithmetic can divide, which
    the refusal's own message would deny."""
    xml = regression_doc()

    out, rep = fit_columns(xml, read_all(xml)[0], total=1)

    assert rep.total == 1 and rep.cramped
    assert sum(grid_of(out)) == 1


def _signed_grid(xml: str) -> list[int]:
    """The grid WITH any sign — `grid_of` reads digits and would skip a
    negative width rather than show it."""
    return [int(w) for w in re.findall(r'<w:gridCol w:w="(-?\d+)"/>', xml)]


@pytest.mark.parametrize("margin", [-1, -300, -5000])
def test_a_NEGATIVE_margin_is_refused_by_name(margin):
    """`margin` went into every column's need unchecked. At -300 the
    two-column table below came back as `[4144, -1344]`, not cramped — a
    negative `w:gridCol`, which Word repairs rather than lays out — and
    at -1000 or -5000 as `_round_to`'s "nothing to apportion", which
    names neither the argument nor the table (2026-12-18)."""
    xml = doc(tbl([2000, 800],
                  "<w:tr>" + cell(frun("A long label for the row here"),
                                  w=2000)
                  + cell(frun("1"), w=800) + "</w:tr>"))
    with pytest.raises(AnchorError, match=f"margin={margin} - a cell "
                                          f"margin .* cannot be negative"):
        fit_columns(xml, read_all(xml)[0], margin=margin)


def test_a_margin_of_ZERO_is_no_padding_and_is_divided():
    """The refusal is `< 0`: no padding at all is a margin a caller may
    want for a very wide table, and it divides like any other."""
    xml = regression_doc()

    out, rep = fit_columns(xml, read_all(xml)[0], margin=0)

    grid = _signed_grid(out)
    assert sum(grid) == rep.total == 2700 + 832 + 832
    assert min(grid) > 0 and not rep.cramped
    assert out.count('<w:left w:w="0" w:type="dxa"/>') == 1


@pytest.mark.parametrize("pad", [0.0, -0.1, -1.0, float("nan")])
def test_a_pad_that_is_not_POSITIVE_is_refused_by_name(pad):
    """`pad` is the factor on every measured text width, so it shares
    the margin's hole: at -0.1 the table below was divided `[1310,
    1490]`, the long label given LESS than the "1" beside it, with
    nothing reported; at -1.0 it was "nothing to apportion" again. A NaN
    is refused with them — `pad <= 0` would let it through to `ceil`."""
    xml = doc(tbl([2000, 800],
                  "<w:tr>" + cell(frun("A long label for the row here"),
                                  w=2000)
                  + cell(frun("1"), w=800) + "</w:tr>"))
    with pytest.raises(AnchorError, match=r"pad=\S+ - pad scales .* "
                                          r"must be positive"):
        fit_columns(xml, read_all(xml)[0], pad=pad)


def test_a_SMALL_positive_pad_is_a_squeeze_not_an_error():
    """Below 1 the model trusts the metric less than Word does — a
    caller's choice, reported as whatever it divides to."""
    xml = regression_doc()

    out, rep = fit_columns(xml, read_all(xml)[0], pad=0.01)

    grid = _signed_grid(out)
    assert sum(grid) == rep.total and min(grid) > 0
