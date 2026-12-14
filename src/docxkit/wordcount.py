r"""Word counts a journal cap can actually be checked against.

Word limits come with exclusions — "8,000 words excluding references,
tables and appendices" is the JEBO shape — and Word's own counter cannot
express any of that, so the number gets estimated by copy-pasting
sections into a scratch document. From the package it is exact: every
word is visible in ``w:t``, and what section it belongs to is decidable
from the body order.

The buckets are the engine; which of them a JOURNAL excludes is the
paper's business and goes on the command line, not in here.

Counting differences from Word's statistic, so nobody chases them again:
a word here is a whitespace-separated token of the visible text. Word
tokenizes slightly differently around fields and symbols, and it counts
an equation as its layout slices rather than its ``m:t`` stream.
Measured on le14_clean: 11,621 here against Word's 11,422 (+1.7%),
almost all of it the equation-heavy sections. For a cap check that
drift is noise — and it errs safe, counting MORE than Word — but an
exact match with the status bar is not on offer.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, fields

from ._xml import DOCUMENT, ENDNOTES, FOOTNOTES, PARA_RE, Parts, visible_text
from .crossrefs import DEFAULT_LABELS, caption_re
from .equations import MT_RE, OMATH_RE
from .find import body_elements, heading_level
from .revisions import FINAL, view_transform

__all__ = [
    "APPENDIX_RE",
    "REFERENCES_RE",
    "Counts",
    "count",
    "words",
]

#: Paragraphs that OPEN the references / appendix zones. The heading's
#: own words land in the zone it opens, because that is how the caps are
#: phrased ("excluding references" means the whole section).
REFERENCES_RE = re.compile(
    r"^(References|Bibliography|Works Cited|"
    r"Список литературы|Литература)\s*:?$", re.IGNORECASE)
APPENDIX_RE = re.compile(
    r"^(Online\s+)?Appendi(x|ces)\b|^Annex(es)?\b|^Приложени[ея]\b",
    re.IGNORECASE)

# the shared caption definition, plus the abbreviated form
_CAPTION_RE = caption_re((*DEFAULT_LABELS, "Fig."))

# What follows the appendix WORD in a heading's label form: an optional
# identifier and then a separator — "Appendix 2. Estimation of …",
# "Appendix A, en dash, Background", "Appendix:". A hyphen counts only with
# space before it: "Appendix-based estimates" is a sentence.
_LABEL_TAIL_RE = re.compile(r"(?:\s+[^\W_][\w.]*)?(?:\s*[.:–—]|\s+-)")
# A sentence end: the stop, any closing quote or bracket, then a space or
# the end. A heading has none; the prose that opens on "Appendix" does.
_SENTENCE_END_RE = re.compile(r"[.!?…][\"”’)\]]*(?:\s|$)")
# A table-of-contents line reads exactly like the heading it lists
# ("Annex A Detailed statistical tables 38") and sits before the text.
_TOC_STYLE_RE = re.compile(r'<w:pStyle w:val="TOC\d*"')


def _opens_appendix(frag: str, text: str, m: re.Match[str]) -> bool:
    """Is a paragraph that `appendix_re` matched the appendix's HEADING?

    Not every paragraph that opens on the word. AFI's body paragraph
    "Appendix Table A3 reports all three thresholds — 50, 55 and 60 — …",
    made its own paragraph by a break on 2026-12-13, opened the zone in
    the middle of Data and Methodology, and 4,447 words of Results and
    Discussion counted as appendix with no word changed.

    Measured on 2,041 corpus documents (2026-12-14): 1,817 paragraphs
    match the pattern. 1,370 carry a heading style. Of the 447 that do
    not, every heading either has the label form (`_LABEL_TAIL_RE`) or
    no sentence end at all ("APPENDIX TABLES", "Appendix B Perceptions
    of catastrophes and beliefs about climate change …", 18 words), and
    every sentence of prose ("Appendix 3 contains …", "Appendix 5,
    Table A4 lists …") has a sentence end and no label separator. A cap
    on the length would have been wrong both ways: headings run to 19
    words, and "Annex B provides some examples …" is 12.
    """
    if _TOC_STYLE_RE.search(frag):
        return False
    if heading_level(frag) is not None:
        return True
    if _LABEL_TAIL_RE.match(text, m.end()):
        return True
    return _SENTENCE_END_RE.search(text) is None


@dataclass(frozen=True)
class Counts:
    """Words per bucket. ``total()`` applies a journal's exclusions."""

    prose: int = 0        # main-text paragraphs
    headings: int = 0     # main-text section headings
    captions: int = 0     # figure/table captions in the main text
    tables: int = 0       # everything inside main-text tables
    equations: int = 0    # m:t tokens in main-text prose paragraphs
    footnotes: int = 0    # the footnotes/endnotes parts
    references: int = 0   # the references section, wholesale
    appendix: int = 0     # the appendix section(s), wholesale

    def total(self, *, exclude: Iterable[str] = ()) -> int:
        """Sum of the buckets not named in `exclude`."""
        drop = set(exclude)
        names = {f.name for f in fields(self)}
        if unknown := drop - names:
            raise ValueError(f"unknown bucket(s): {sorted(unknown)}; "
                             f"have {sorted(names)}")
        return sum(getattr(self, f.name) for f in fields(self)
                   if f.name not in drop)

    def as_dict(self) -> dict[str, int]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def words(text: str) -> int:
    """Whitespace-separated tokens — the counting rule, defined once."""
    return len(text.split())


def _block_words(xml: str) -> int:
    """Words of a multi-paragraph block (a table, a notes part).

    Counted per paragraph, because ``visible_text`` of the whole block
    concatenates adjacent cells and notes without a separator —
    "Country" next to "Value" reads back as the single word
    "CountryValue" and the count comes out laughably low.
    """
    return sum(words(visible_text(p.group(0)))
               for p in PARA_RE.finditer(xml))


def _para_words(para_xml: str) -> tuple[int, int]:
    """(prose words, equation words) of one paragraph.

    ``visible_text`` includes ``m:t``, so the math must come OUT before
    the prose is counted or every equation would be counted twice.
    """
    math = words(" ".join(MT_RE.findall(para_xml)))
    prose = words(visible_text(OMATH_RE.sub("", para_xml)))
    return prose, math


def count(parts: Parts, *,
          view: str = FINAL,
          references_re: re.Pattern[str] = REFERENCES_RE,
          appendix_re: re.Pattern[str] = APPENDIX_RE) -> Counts:
    """Count the manuscript into :class:`Counts` buckets.

    `view` picks the side of any tracked changes — a redline's cap check
    should count what the journal will read, which is ``final``.

    Zones are switched by heading TEXT (`references_re`, `appendix_re`
    against the stripped paragraph), not by style: the papers' reference
    headings are reliable words and unreliable styles. The appendix
    pattern is anchored at the start only, so a paragraph it matches must also
    read as a heading (:func:`_opens_appendix`); `references_re` is
    anchored at both ends and needs no such test. Once a zone opens it
    runs to the next zone switch or the end — inside references or
    appendix everything (tables, captions, math) counts into that zone's
    bucket, because that is how journal exclusions are phrased.

    With one exception: a CAPTION ends the references zone. The house
    style puts the main tables and figures after the reference list, and
    read as references they disappeared from every cap that excludes
    "references" while including "tables and figures" — AFI's Tables 1 to 5
    counted 0 in `tables` (2026-12-14). A reference list holds no
    caption, so `total(exclude=["references"])` keeps meaning
    "everything but the reference list". The notes under such an exhibit
    count as prose, as they do when the exhibit stands in the text.

    A caption, and not a table: WB_Legacies sets its whole reference list
    in a table, 23 versions of it in the corpus, and ending the zone at
    the first table moved 4,386 words of entries into `tables`. The
    exhibits that follow a list are captioned above, as the house style
    sets a table, so the caption is reached first.

    There is deliberately no abstract bucket: abstracts have no reliable
    terminator, and a bucket that guesses would be trusted. Papers that
    need one can subtract it by counting the abstract paragraph
    themselves.
    """
    transform = view_transform(view)
    xml = transform(parts[DOCUMENT].decode("utf-8"))

    tally = dict.fromkeys((f.name for f in fields(Counts)), 0)
    zone: str | None = None                      # None = the main text
    for kind, start, end in body_elements(xml):
        frag = xml[start:end]
        if kind == "tbl":
            tally[zone or "tables"] += _block_words(frag)
            continue
        text = visible_text(frag).strip()
        if not text:
            continue
        if references_re.match(text):
            zone = "references"
        elif ((m := appendix_re.match(text)) is not None
              and _opens_appendix(frag, text, m)):
            zone = "appendix"
        elif zone == "references" and _CAPTION_RE.match(text):
            zone = None                          # exhibits after the list
        prose, math = _para_words(frag)
        if zone is not None:
            tally[zone] += prose + math
        elif _CAPTION_RE.match(text):
            tally["captions"] += prose + math
        elif heading_level(frag) is not None:
            tally["headings"] += prose
        else:
            tally["prose"] += prose
            tally["equations"] += math

    # Word's separator/continuation notes hold no w:t, so no reserved-id
    # filtering is needed, and per-paragraph counting covers endnotes,
    # whose elements footnotes.find_all would not match.
    for name in (FOOTNOTES, ENDNOTES):
        if name in parts:
            tally["footnotes"] += _block_words(
                transform(parts[name].decode("utf-8")))
    return Counts(**tally)
