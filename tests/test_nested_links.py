"""A link element Word saved INSIDE another is a link of its own.

AFI r14 (2026-12-13), backlog S4: Table A1's caption label was a
``HYPERLINK \\l "tblA1_firstref"`` field around a ``w:hyperlink`` to the
same anchor — two links on one label. The author's Word save wrote it as
two nested ``w:hyperlink`` elements, and `revision ingest --check`
refused with ``LOST (1) link 'tblA1_firstref (Table A1)'``, filed under
"the WORDS are gone": the non-greedy element match paired the OUTER
start with the INNER end, so two links read as one. The caption still
read "Table A1" and still linked there.
"""
from __future__ import annotations

from conftest import NS

from docxkit._xml import internal_links, link_elements
from docxkit.revision._losses import _link_changes

_LABEL = "<w:r><w:t>Table A1</w:t></w:r>"


def _el(anchor: str, inner: str) -> str:
    return (f'<w:hyperlink w:anchor="{anchor}" w:history="1">'
            f"{inner}</w:hyperlink>")


def _field(anchor: str, inner: str) -> str:
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l '
            f'"{anchor}" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f"{inner}"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _doc(paragraph: str) -> dict[str, bytes]:
    return {"word/document.xml": (
        f"<w:document {NS}><w:body><w:p>{paragraph}"
        f"<w:r><w:t>. Notes follow.</w:t></w:r></w:p></w:body>"
        f"</w:document>").encode()}


def test_two_NESTED_elements_to_one_anchor_are_two_links():
    nested = _el("tblA1_firstref", _el("tblA1_firstref", _LABEL))

    assert internal_links(nested) == [("tblA1_firstref", "Table A1")] * 2


def test_the_OUTER_link_reads_to_its_own_end():
    """Closed at the inner end, the outer label lost every word after
    the inner link and the inner link was not read at all."""
    xml = _el("Outer", "<w:r><w:t>See </w:t></w:r>"
              + _el("Inner", _LABEL) + "<w:r><w:t> below</w:t></w:r>")

    assert internal_links(xml) == [("Outer", "See Table A1 below"),
                                   ("Inner", "Table A1")]


def test_a_GHOST_and_an_external_link_are_not_internal_ones():
    xml = ('<w:hyperlink w:anchor="Ghost"/>'
           + '<w:hyperlink r:id="rId9">' + _LABEL + "</w:hyperlink>"
           + _el("Real", _LABEL))

    assert [a for a, _ in link_elements(xml)] == ["Real"]


def test_ingest_does_not_call_Words_re_serialization_a_LOSS():
    """The AFI r14 pair: field + element before, element + element
    after. Same anchor, same words, nothing lost and nothing re-labelled.
    """
    prev = _doc(_field("tblA1_firstref", _el("tblA1_firstref", _LABEL)))
    working = _doc(_el("tblA1_firstref", _el("tblA1_firstref", _LABEL)))

    lost, relabelled = _link_changes(working, prev)

    assert (lost, relabelled) == ([], [])
