"""The reject side judges what a paragraph LOOKS like, and a drawing's size.

AFI r13 (2026-12-13), backlog S1: a format-only round changed 34
paragraphs' ``w:pPr``; Compare recorded 33 ``w:pPrChange``, leaving out
the body's last paragraph, so Reject All kept its new indent — and
`tracked.build` published the redline and `revision validate` said PASS,
because every reject-side comparison read text, links, bookmarks and
counts. These pin the reject side's one judge (`reject_structure`), which
both ladders ask.
"""
from __future__ import annotations

from conftest import make_parts, para, run, write

from docxkit._tracked_gates import (
    extent_changes,
    final_format_cause,
    paragraph_property_changes,
    reject_causes,
    reject_structure,
)
from docxkit.revision import validate
from docxkit.tracked import rejected_view

STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<w:styles xmlns:w="http://schemas.openxmlformats.org/'
          'wordprocessingml/2006/main"><w:docDefaults><w:pPrDefault/>'
          "</w:docDefaults>"
          '<w:style w:type="paragraph" w:default="1" '
          'w:styleId="Normal"><w:name w:val="Normal"/></w:style>'
          "</w:styles>")

INDENT = '<w:ind w:left="720" w:right="720"/>'
SECT = "<w:sectPr/>"


def _p(text: str, ppr: str = "", pid: str = "11111111") -> str:
    return para(f"<w:pPr>{ppr}</w:pPr>" if ppr else "", run(text), pid=pid)


def _parts(body: str) -> dict[str, bytes]:
    return make_parts(body + SECT, extra={"word/styles.xml": STYLES})


def _changed(text: str, old: str, pid: str) -> str:
    """A paragraph whose indent was removed AND recorded, as Compare
    writes it for every changed paragraph but the last."""
    return para(f'<w:pPr><w:pPrChange w:id="9" w:author="a" '
                f'w:date="2026-12-13T00:00:00Z"><w:pPr>{old}</w:pPr>'
                f"</w:pPrChange></w:pPr>", run(text), pid=pid)


BASE = _parts(_p("Notes: one.", INDENT, "1") + _p("Body text.", pid="2")
              + _p("Source: two.", INDENT, "3"))
#: the AFI r13 shape: the first Source line's change recorded, the last
#: paragraph's not
REDLINE = _parts(_changed("Notes: one.", INDENT, "1")
                 + _p("Body text.", pid="2") + _p("Source: two.", pid="3"))


def test_an_UNTRACKED_paragraph_property_change_is_refused_on_reject():
    rejected = rejected_view(REDLINE)

    (said,) = paragraph_property_changes(BASE, rejected)

    assert said.startswith("paragraph properties: 1 paragraph(s) differ")
    assert "'Source: two.'" in said and "indent left 720" in said
    assert "Notes: one." not in said


def test_the_reject_sides_ONE_judge_says_it():
    """`reject_structure` is what both `tracked.build` and `revision
    validate` ask; a check wired into one of them only is the defect
    that function exists to prevent."""
    rejected = rejected_view(REDLINE)

    assert any(s.startswith("paragraph properties:")
               for s in reject_structure(BASE, rejected, BASE))


def test_a_TRACKED_change_rejects_clean():
    redline = _parts(_changed("Notes: one.", INDENT, "1")
                     + _p("Body text.", pid="2")
                     + _changed("Source: two.", INDENT, "3"))

    assert paragraph_property_changes(BASE, rejected_view(redline)) == []


def test_the_LAST_paragraph_is_named_as_Compares_gap():
    rejected = rejected_view(REDLINE)
    structure = reject_structure(BASE, rejected, BASE)

    cause = final_format_cause(structure, rejected, BASE)

    assert "LAST paragraph ('Source: two.')" in cause
    assert "w:pPrChange" in cause
    assert cause in reject_causes(structure, REDLINE, rejected, BASE,
                                  BASE)


def test_a_REFUSAL_reads_each_document_ONCE(monkeypatch):
    """The judge and the named cause ask about the same two documents.
    Each read them for itself, so a refused build loaded four times
    where two documents exist (afi_v13 and flops replays, about 0.3 s a
    load). Keyed by content, not by the dict holding it: a copy is the
    same document, and a package changed in any part is a new one."""
    import docxkit._compare_read as read
    import docxkit._tracked_gates as gates

    loads: list[str] = []
    real = read.Doc

    def counting(path, *args, **kwargs):        # every load builds one
        loads.append(path)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(read, "Doc", counting)
    if hasattr(gates, "_loaded"):
        gates._loaded.cache_clear()
    rejected = rejected_view(REDLINE)

    structure = reject_structure(BASE, rejected, BASE)
    cause = final_format_cause(structure, rejected, BASE)

    assert "LAST paragraph ('Source: two.')" in cause
    assert len(loads) == 2                       # BASE and the rejected view

    assert paragraph_property_changes(dict(BASE), dict(rejected))
    assert len(loads) == 2                       # copies: read already
    restyled = dict(BASE)
    restyled["word/styles.xml"] = BASE["word/styles.xml"] + b"\n"
    assert paragraph_property_changes(restyled, rejected)
    assert len(loads) == 3                       # one part changed: read


def test_a_paragraph_that_is_NOT_last_gets_no_named_cause():
    """The cause is about Compare's last-paragraph gap; any other
    untracked change is the round's, and blaming Compare for it would
    send the reader to the wrong fix."""
    base = _parts(_p("Notes: one.", INDENT, "1") + _p("Last.", pid="2"))
    redline = _parts(_p("Notes: one.", pid="1") + _p("Last.", pid="2"))
    rejected = rejected_view(redline)
    structure = reject_structure(base, rejected, base)

    assert any("paragraph properties" in s for s in structure)
    assert final_format_cause(structure, rejected, base) == ""
    assert final_format_cause([], rejected, base) == ""


def _drawing(cx: str, cy: str) -> str:
    return para(run(f'<w:drawing><wp:inline><wp:extent cx="{cx}" '
                    f'cy="{cy}"/></wp:inline></w:drawing>'))


def test_a_drawing_the_reject_leaves_RESIZED_is_refused():
    base = _parts(_drawing("100", "200") + _drawing("300", "400"))
    same = _parts(_drawing("100", "200") + para(run(
        '<w:drawing><wp:inline><wp:extent cy="400" cx="300"/>'
        "</wp:inline></w:drawing>")))
    resized = _parts(_drawing("100", "200") + _drawing("600", "800"))

    assert extent_changes(base, same) == []
    assert extent_changes(base, resized) == [
        "drawing extents: 1 drawing(s) resized — drawing 2 300x400 -> "
        "600x800"]
    assert extent_changes(base, _parts(_drawing("100", "200"))) == []


def test_revision_validate_FAILS_the_r13_shape(tmp_path):
    batch = write(tmp_path / "batch.docx", REDLINE)
    base = write(tmp_path / "base.docx", BASE)

    report = validate(batch, base, use_word=False)

    assert report.reject_detail["structure"] is False
    assert report.reject_matches_baseline is False
    assert any(s.startswith("paragraph properties:")
               for s in report.structure_diff)
    assert any("LAST paragraph" in c for c in report.reject_causes)
    assert report.exit_code == 1


#: `STYLES` with a second paragraph style that states nothing of its own:
#: a paragraph moved into it resolves to the same properties and is IN
#: another style.
_TWO_STYLES = STYLES.replace(
    "</w:styles>", '<w:style w:type="paragraph" w:styleId="Note">'
    '<w:name w:val="Note"/><w:basedOn w:val="Normal"/></w:style>'
    "</w:styles>")
_IN_NOTE = '<w:pStyle w:val="Note"/>'


def _styled(body: str) -> dict[str, bytes]:
    return make_parts(body + SECT, extra={"word/styles.xml": _TWO_STYLES})


def test_the_last_paragraph_GAINING_a_property_is_Compares_gap_too():
    """AFI r13's last paragraph LOST its indent, so the view's
    properties were a subset of the baseline's. The gap is the missing
    record whichever way the properties moved: a last paragraph the
    round indented comes back from Reject All indented just the same."""
    base = _parts(_p("Body text.", pid="1") + _p("Source: two.", pid="2"))
    view = _parts(_p("Body text.", pid="1")
                  + _p("Source: two.", INDENT, "2"))
    structure = reject_structure(base, view, base)

    assert any("'Source: two.': (none) -> " in s for s in structure)
    assert "LAST paragraph ('Source: two.')" in final_format_cause(
        structure, view, base)


def test_a_last_paragraph_that_only_changed_its_STYLE_is_named_both_ways():
    """A style that resolves to the same properties is still a change
    the reject must undo (a heading demoted to Normal). Into the style
    and out of it: the two names sort one way round only."""
    plain = _styled(_p("Body text.", pid="1") + _p("Source: two.", pid="2"))
    noted = _styled(_p("Body text.", pid="1")
                    + _p("Source: two.", _IN_NOTE, "2"))

    for base, view in ((plain, noted), (noted, plain)):
        structure = reject_structure(base, view, base)

        assert any("paragraph properties:" in s and "style Note" in s
                   for s in structure)
        assert "LAST paragraph ('Source: two.')" in final_format_cause(
            structure, view, base)


def test_ANOTHER_paragraph_standing_last_is_not_Compares_gap():
    """The gap is one paragraph, last in BOTH documents, with its text
    intact. A view that ends on a different paragraph has some other
    defect, whatever that paragraph looks like and whichever of the two
    texts sorts first."""
    for was_last, now_last in (("Alpha note.", "Omega note."),
                               ("Omega note.", "Alpha note.")):
        base = _parts(_p("Notes: one.", INDENT, "1")
                      + _p(was_last, INDENT, "2"))
        view = _parts(_p("Notes: one.", pid="1") + _p(was_last, INDENT, "2")
                      + _p(now_last, pid="3"))
        structure = reject_structure(base, view, base)

        assert any("paragraph properties:" in s for s in structure)
        assert final_format_cause(structure, view, base) == ""


def test_a_body_with_no_TEXT_on_one_side_has_no_last_paragraph_to_name():
    """compare keeps the paragraphs that print something, so a body of
    one empty paragraph has none. The cause says nothing there, on
    either side, where reading "the last one" would raise in the middle
    of a refusal."""
    blank = _parts(para(run("")))
    worded = _parts(_p("Source: two.", INDENT, "3"))
    finding = ["paragraph properties: 3 paragraph(s) differ"]

    assert final_format_cause(finding, worded, blank) == ""
    assert final_format_cause(finding, blank, worded) == ""
