r"""Locating things inside ``word/document.xml``.

Prose anchors have to be located by VISIBLE TEXT, never by raw XML: Word
fragments a sentence across runs at rsid boundaries, so "Figure 6" is
routinely stored as ``Figur`` + ``e`` + ` 6` and a ``\bFigure 6\b`` regex
silently misses it. Everything here works on the concatenation of the
``<w:t>`` / ``<m:t>`` contents and maps back to offsets.
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

from ._xml import (
    NOTE_REF_RE,
    PARA_RE,
    element_spans,
    internal_links,
    normalize_glyphs,
    own_child,
    own_properties,
    set_para_property,
    visible_text,
)
from .errors import AnchorError

__all__ = [
    "COUNT_UNIT",
    "DEFAULT_LABELS",
    "LABEL_FORMS",
    "NUMBER_END",
    "P_RE",
    "TABLE_LABELS",
    "AnchorError",
    "Site",
    "body_elements",
    "caption_re",
    "continuation_re",
    "edit_para",
    "find_para",
    "heading_level",
    "internal_links",
    "label_form",
    "mention_re",
    "page_break_before",
    "para_slice",
    "para_text_at",
    "paragraphs",
    "site",
    "table_index_at",
    "table_spans",
    "text_of",
]

#: Caption words recognised by default. Add the paper's own if it writes
#: them differently — DSI's Russian manuscripts use Рисунок/Таблица.
DEFAULT_LABELS = ("Figure", "Table", "Рисунок", "Таблица")

#: Of those, the labels whose exhibit is a TABLE. What the rest
#: name is a picture, and the difference decides whether a
#: `<w:drawing>` after a caption can be that caption's exhibit —
#: `_table_core` asked only "is there a picture below", so a
#: horizontal rule (`<w:pict>` is Word's spelling for one) after a
#: "Table 1." captioned UNDERNEATH its table took the table away.
TABLE_LABELS = ("Table", "Таблица")

#: What a number is followed by when it is a COUNT and not one more
#: member of a list of exhibits or sections: "In Table 3, 12 percent of
#: households", "Sections 2 and 3, 15 percent of firms". A fragment, to
#: be written directly after the number's digits (it takes the space).
#:
#: A UNIT, and nothing looser. "Followed by a word" was tried first, and
#: a verb is a word: "Table 3, 4 show the results" was read as Table 3
#: and a count of 4, shifted in half and not flagged; "Sections 1, 2 and
#: 4, 5 show" left its 5 stale; a table was placed under "Table 1 and 3
#: other sources" (review of the winter fixes, 2026-12-20). The two
#: mistakes do not cost the same — a count read as a member is flagged
#: or refused, a member read as a count is changed in silence — so the
#: list is the share of something and no other noun: per cent in its
#: three spellings, percentage points in theirs, and the Russian for
#: both, since the labels and joiners beside it are read in Russian too.
#: "12 firms", "4 columns" and "3 regions" are counts as well, and stay
#: list members to this reading: flagged, for the author.
#:
#: "pp" is also "pages". Before a page number — a full stop or a space,
#: or both, and then a digit: "pp. 12-14", "pp 12" — it and "p.p." are
#: no unit, or "See Table 3, 4 pp. 12-14." is shifted in half with
#: nothing flagged (second review of the fixes, 2026-12-20).
_NO_PAGE = r"(?![.\s]*\d)"
COUNT_UNIT = (r"\s*(?:%|(?:percent(?:age\s+points?)?|per\s+cent"
              rf"|pp{_NO_PAGE}|процент\w*)\b|p\.p\.{_NO_PAGE}"
              r"|п\.\s?п\.)")

@lru_cache(maxsize=8)
def caption_re(labels: tuple[str, ...] = DEFAULT_LABELS) -> re.Pattern[str]:
    """Label + number + separator. The separator is what makes it a caption.

    THE caption definition — wordcount and export classify by it too.
    It briefly existed in three copies that already disagreed about
    whether "Table" counts, which is the same drift that once split the
    glyph table between compare and ingest.
    """
    # [\w.-]: exhibit numbers are "1", "A2", "3.2" and "1-A". The hyphen
    # form was invisible here, so a "Table 1-A." caption was not a
    # caption at all and nothing linked to it. anchor_names sanitises
    # the bookmark (Table1_A) — Word allows only word characters there.
    #
    # Something after the separator, OR the end of the text: the title
    # often sits in the NEXT paragraph, which leaves a caption whose
    # whole text is "Figure 1." — and every caller matches this against
    # stripped text, so the trailing space it used to require was one
    # the strip had just removed. `placement.exhibit_block` then refused
    # a real caption ("no caption paragraph containing 'Figure 1.'") and
    # `_table_core._beside` could not see it standing between a table
    # and another caption. The alternation still has to CONSUME the
    # space when there is one: it is what makes "3.2." parse as the
    # number 3.2 rather than as 3 followed by a stray "2".
    alt = "|".join(re.escape(w) for w in labels)
    return re.compile(rf"^\s*({alt})\s+([\w.-]+?)\s*[.:](?:\s|$)")


#: How each label may appear in PROSE, which is not how it appears in the
#: caption. English merely pluralises; Russian inflects, so the DSI
#: manuscript writes «Таблица 4» over the table and «в таблице 4» in the
#: text. Matching only the caption form linked nothing at all there.
#: A label with no entry falls back to itself plus an optional "s".
#:
#: Beside `caption_re` since 2026-09-11, because it is the other half of
#: the same grammar: `crossrefs` links by it, `renumber` rewrites by it
#: and `exhibits` anchors by it, and the first two each had a copy.
LABEL_FORMS = {
    "Figure": r"Figures?",
    "Table": r"Tables?",
    "Box": r"Box(?:es)?",
    "Рисунок": r"рисун\w{0,3}",     # рисунок / рисунка / рисунке / рисунком
    "Таблица": r"таблиц\w{0,2}",    # таблица / таблице / таблицы / таблиц
}

#: What may not follow an exhibit number. THE boundary — a rule that
#: lives in two modules is a rule that will disagree with itself.
#:
#: Rejecting a following DIGIT is what keeps "Table 1" out of "Table 10",
#: but digits alone are not enough: papers number exhibits "Table 1.1"
#: and "Table 1A", and against those the digit test passes and the match
#: lands on a DIFFERENT exhibit. It linked the "Table 1" inside "Table
#: 1.1", left ".1" as plain text, and then reported Table 1.1 as never
#: mentioned — and in :mod:`renumber`, which rewrites text, a shift of
#: Table 1 silently renumbered Table 1.1 along with it.
#:
#: The dot is refused only when a word character follows, because the
#: overwhelmingly common thing after a mention is a full stop: "the
#: estimates appear in Table 1." must still match.
#:
#: The hyphen splits the same way and for the same reason. "Table 1-A"
#: is another exhibit, so matching Table 1 inside it linked the wrong
#: one and orphaned "-A" as plain text; but "Tables 1-3" is a RANGE, and
#: refusing every hyphen would stop the 1 there being linked at all. A
#: digit after the hyphen continues a range, a letter starts a suffix.
NUMBER_END = r"(?!\w)(?!\.\w)(?!-[^\W\d_])"


def label_form(label: str) -> str:
    """The prose spelling of a caption label, as a regex fragment."""
    return LABEL_FORMS.get(label, re.escape(label) + "s?")


@lru_cache(maxsize=256)                      # one per mention grammar
def mention_re(label: str, number: str) -> re.Pattern[str]:
    """``Figure 1`` but never ``Figure 10``, ``Figure 1.1`` or ``Figure 1A``.

    Case-insensitive: prose writes "table 1" and «таблице 5» as readily
    as the capitalised form. Bounded on the left, so "configure 2" is
    not a mention of Figure 2 and "stable 1" not one of Table 1.
    """
    return re.compile(
        rf"\b{label_form(label)}\s+{re.escape(number)}{NUMBER_END}",
        re.IGNORECASE)


@lru_cache(maxsize=256)                      # one per continuation grammar
def continuation_re(label: str, number: str) -> re.Pattern[str]:
    """The bare number of a range or list mention: the "5" of "Tables 3
    to 5", "Tables 3–5" or "Tables 3, 4 and 5".

    Anchored to a nearby plural-capable label so "age 3 to 5" cannot
    match; the window between the label's own number and the target is
    kept short and clause-bound for the same reason — and LABEL-bound: no
    label word may stand inside it. "Tables 1 and 2 with Figures 1 and 3"
    has 22 characters of ordinary prose between "Tables 1" and the "3",
    well inside 30, and without the bound a Table 3 caption claimed the
    FIGURE list's 3 — linked, so every audit read it as linked (backlog
    S2, 2026-09-18). The 3 belongs to whichever label stands nearest.
    """
    # no trailing `\b`: the Russian forms are truncated stems
    others = "|".join(sorted({*LABEL_FORMS.values(), label_form(label)}))
    window = rf"(?:(?!\b(?:{others}))[^.;:()]){{0,30}}?"
    return re.compile(
        rf"\b{label_form(label)}\s+[\wА-я.]+{window}"
        rf"(?:\band\b|\bto\b|[–—,-])\s*({re.escape(number)}){NUMBER_END}",
        re.IGNORECASE)


# kept as aliases: several paper scripts import these from here. There
# was a third, `delta_text_of`, and nothing in four trees ever called it
# — an alias is only worth its export while someone spells it that way.
P_RE = PARA_RE
text_of = visible_text


def paragraphs(xml: str) -> list[re.Match[str]]:
    """Every ``<w:p>`` as a match, so callers keep the offsets."""
    return list(PARA_RE.finditer(xml))


def para_slice(xml: str, sig: str, also: str | None = None,
               *, normalize: bool = False) -> tuple[int, int]:
    """(start, end) of the ONE paragraph whose visible text contains `sig`.

    Raises unless exactly one matches: an anchor that hits two paragraphs
    is a latent bug that would otherwise edit whichever came first. Pass
    `also` to disambiguate (e.g. the equation number).

    `normalize` folds Word's typographic substitutions before matching, so
    an anchor written with a straight apostrophe still finds a paragraph
    Word autocorrected to a curly one.
    """
    fold = normalize_glyphs if normalize else (lambda s: s)
    sig, also = fold(sig), (None if also is None else fold(also))
    hits = [(m.start(), m.end()) for m in PARA_RE.finditer(xml)
            if sig in (t := fold(visible_text(m.group(0))))
            and (also is None or also in t)]
    if len(hits) != 1:
        raise AnchorError(
            f"para_slice({sig!r}, also={also!r}): {len(hits)} hits, need 1")
    return hits[0]


def edit_para(xml: str, sig: str, fn: Callable[[str], str],
              *, normalize: bool = False) -> str:
    """Apply `fn` to the single paragraph whose visible text contains `sig`."""
    s, e = para_slice(xml, sig, normalize=normalize)
    return xml[:s] + fn(xml[s:e]) + xml[e:]


def page_break_before(xml: str, sig: str) -> str:
    """Start the paragraph matching `sig` on a fresh page.

    The exhibit convention: give every table caption a
    ``w:pageBreakBefore`` and the table opens its own page wherever the
    prose ends up. Idempotent — a paragraph that already breaks is left
    alone. (In the pPr schema the flag sorts after ``pStyle``.)
    """
    def add(para: str) -> str:
        return set_para_property(para, "pageBreakBefore",
                                 "<w:pageBreakBefore/>")
    return edit_para(xml, sig, add)


def find_para(xml: str, sig: str) -> re.Match[str] | None:
    """First paragraph whose visible text contains `sig`, or None."""
    return next((m for m in PARA_RE.finditer(xml)
                 if sig in visible_text(m.group(0))), None)


def para_text_at(xml: str, pos: int) -> str:
    """Visible text of the paragraph containing offset `pos`."""
    for m in PARA_RE.finditer(xml):
        if m.start() <= pos < m.end():
            return visible_text(m.group(0))
    return ""


def table_spans(xml: str, expect: int | None = None) -> list[tuple[int, int]]:
    """(start, end) of every TOP-LEVEL ``w:tbl`` in body order.

    Index into this to identify WHICH manuscript table an offset falls in.
    `expect` asserts the count, so a table added or lost upstream fails
    loudly here instead of silently shifting every later index.

    Through `element_spans`, as `_table_core._table_spans` has read since
    2026-09-17. Found as the exact string `<w:tbl>` and closed on the
    first `</w:tbl>` after it, a table holding another ended at the
    NESTED one's close and the nested table took an index of its own,
    shifting every later one; and a table whose tag carried a namespace
    declaration was no table at all. Measured over 3,051 corpus packages
    (2026-09-28): 42 answered differently — 98 tables against a true 20
    in one questionnaire, 0 against 13 in a generated results file — and
    no manuscript a caller counts with `expect=` was among them.
    """
    out = element_spans(xml, "tbl")
    if expect is not None and len(out) != expect:
        raise AnchorError(f"{len(out)} tables, expected {expect}")
    return out


def table_index_at(spans: list[tuple[int, int]], pos: int) -> int | None:
    """Index of the table containing `pos`, or None if outside every table."""
    return next((i for i, (s, e) in enumerate(spans) if s <= pos < e), None)


_OUTLINE_RE = re.compile(r'<w:outlineLvl w:val="(\d+)"')
#: The outline level Word writes for "Body Text": not in the outline.
_BODY_TEXT_OUTLINE = 9
_PSTYLE_RE = re.compile(r'<w:pStyle w:val="([^"]+)"')
# Heading1..9 and the German ids Word writes as berschrift1..9 (the
# style id drops the umlaut); a digitless Heading-family style still IS
# a heading, just an unlevelled one
_HEADING_STYLE_RE = re.compile(r"^(?:Heading|berschrift)(\d*)")


def heading_level(para_xml: str) -> int | None:
    """1..6 if the paragraph is a heading, else None — decided ONCE.

    ``outlineLvl`` wins when present (it is what Word's navigation pane
    believes); otherwise the paragraph style: Title is 1, Subtitle 2,
    Heading*N* is N. Both the word-count buckets and the markdown
    ``#`` depth answer this question, and two detectors drifting apart
    would count a paragraph as a heading while rendering it as prose.

    Outline levels 0..8 are Level 1..9; **9 is "Body Text"**, the value
    that takes a paragraph OUT of the outline, so it answers None. Read
    as one level more and capped, it made a level-6 heading of every
    paragraph set to body text (review, 2026-12-15).

    Both are read off the paragraph's OWN live ``w:pPr``, never searched
    for in the string. A tracked formatting change keeps the replaced
    properties in a ``w:pPrChange`` inside it, and a text box anchored
    in the paragraph carries whole paragraphs of its own; the search
    found either, so a heading demoted with tracking on still read as
    one (46 reference entries of one HCW batch read as level-3
    headings) and a paragraph hosting a boxed title read as a title.
    Over the corpus (3,347 documents, 2.6 million paragraphs,
    2026-12-15) 105 paragraphs answer differently, every one of them
    those two shapes or markup that is not valid OOXML.
    """
    own = own_properties(para_xml, "pPr")
    ppr = own[2] if own is not None else ""
    outline = own_child(ppr, "outlineLvl")
    if outline is not None and (m := _OUTLINE_RE.match(outline)) is not None:
        level = int(m.group(1))
        return None if level >= _BODY_TEXT_OUTLINE else min(level + 1, 6)
    named = own_child(ppr, "pStyle")
    if named is not None and (m := _PSTYLE_RE.match(named)) is not None:
        style = m.group(1)
        if style == "Title":
            return 1
        if style == "Subtitle":
            return 2
        if (h := _HEADING_STYLE_RE.match(style)) is not None:
            return min(int(h.group(1) or 1), 6)
    return None


def body_elements(xml: str) -> list[tuple[str, int, int]]:
    """``("p" | "tbl", start, end)`` for the body, in document order.

    The walk anything reading a document linearly needs: top-level tables
    as single units, paragraphs OUTSIDE tables individually. Iterating
    ``PARA_RE`` alone double-counts, because a table's cells are made of
    paragraphs too — the word-count and markdown passes both need this
    and must not disagree about it.

    Spans are depth-counted, as :func:`table_spans`' are, so a nested
    table rides along inside its outer one rather than truncating it.
    """
    # `element_spans` reads the table's open tag in any spelling; found as
    # the exact string `<w:tbl>`, a table whose tag carried a namespace
    # declaration was walked as loose paragraphs (2026-09-17).
    tables = element_spans(xml, "tbl")
    out: list[tuple[str, int, int]] = [("tbl", s, e) for s, e in tables]
    out += [("p", m.start(), m.end()) for m in PARA_RE.finditer(xml)
            if table_index_at(tables, m.start()) is None]
    out.sort(key=lambda el: el[1])
    return out


@dataclass(frozen=True)
class Site:
    """What is AT an edit site: everything an edit has to know first.

    Three facts decide whether an edit can be written: the exact string,
    whether the signature is UNIQUE, and what the match would have to
    cross. They lived in three separate commands, so every AFI r4 batch
    ran two or three and I wrote the same ad-hoc probe each time.

    `labels` is the load-bearing one. It is exactly the set
    :func:`docxkit.edit.replace_in_para` refuses to cut across, and on a
    manuscript whose citation labels include the year — "Kanbur 2007" —
    it is what says a "replace from the citation onward" edit starts
    INSIDE a link before the build says so.
    """

    #: 0-based paragraph index in this part; -1 when nothing matched.
    index: int
    #: How many paragraphs the signature matches. 0 and 2 are both
    #: answers, not errors: `para_slice` refuses either, and knowing
    #: which BEFORE writing the edit is the point.
    matches: int
    text: str
    #: The visible label of every internal link in the paragraph.
    labels: list[str]
    has_math: bool
    footnote_ids: list[str]
    #: Two spaces in a row, which Word does not show and a diff does.
    double_spaces: int
    trailing_space: bool

    def format(self) -> str:
        """One line per fact that IS the case, and the text last."""
        if not self.matches:
            return "no paragraph matches that signature"
        out = [f"paragraph {self.index}"
               + (f" (and {self.matches - 1} more match)" if self.matches > 1
                  else "")]
        if self.labels:
            out.append(f"  link labels: {self.labels} — an edit may not "
                       f"cross one without allow_hyperlink=True")
        if self.has_math:
            out.append("  holds an equation: text spanning it is not "
                       "findable by replace_in_para")
        if self.footnote_ids:
            out.append(f"  footnote marks: {self.footnote_ids}")
        if self.double_spaces:
            out.append(f"  {self.double_spaces} double space(s)")
        if self.trailing_space:
            out.append("  trailing space")
        return "\n".join([*out, f"  {self.text}"])


def site(xml: str, sig: str, *, normalize: bool = False) -> Site:
    """Survey the paragraph an edit is about to be written against.

    Read-only and refuses nothing — a signature matching none or two
    paragraphs is an ANSWER here, and the answer a caller wants before
    `para_slice` raises on it at build time.

    The FIRST match is described when there are several, because that is
    the one every anchor-taking routine in this package would act on.
    """
    fold = normalize_glyphs if normalize else (lambda s: s)
    needle = fold(sig)
    hits = [(i, m) for i, m in enumerate(PARA_RE.finditer(xml))
            if needle in fold(visible_text(m.group(0)))]
    if not hits:
        return Site(index=-1, matches=0, text="", labels=[], has_math=False,
                    footnote_ids=[], double_spaces=0, trailing_space=False)
    i, m = hits[0]
    para = m.group(0)
    text = visible_text(para)
    return Site(
        index=i,
        matches=len(hits),
        text=text,
        labels=[label for _anchor, label in internal_links(para)],
        # the substring, not a second spelling of `equations.OMATH_RE`:
        # this asks whether one is THERE, which is a presence check
        has_math="<m:oMath" in para,
        footnote_ids=NOTE_REF_RE["footnote"].findall(para),
        double_spaces=text.count("  "),
        trailing_space=text != text.rstrip())
