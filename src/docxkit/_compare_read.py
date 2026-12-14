r"""Reading a .docx into the units the comparison works on.

Layer 1 of :mod:`docxkit.compare`: paragraphs, the parts they live in,
and the masking that has to happen before either can be compared.
Nothing here knows what a difference IS — that is the next layer.

The reading is regex-based, deliberately and against the usual advice.
It is the standing design of this package: `lint`, the write gate, the
pathological corpus and the 347-document sweep exist because of it, and
an lxml rewrite has been proposed and declined more than once. What
changed the day this file was split out is that the reading is now
type-checked and linted like the rest of the toolkit.
"""
from __future__ import annotations

import hashlib
import html
import posixpath
import re
import zipfile
from collections import Counter
from collections.abc import Iterator
from difflib import SequenceMatcher
from functools import lru_cache
from typing import TypedDict

from ._xml import (
    COMMENTS,
    FLDCHAR_RE,
    INSTR_RE,
    MT_RE,
    OMML_STRUCT_RE,
    PARA_RE,
    PICTURE_RE,
    T_PARTS_RE,
    WT_RE,
    Parts,
    live_properties,
    own_properties,
    printed_text,
)
from .comments import read_all as _read_comments
from .equations import OMATH_RE, tokens
from .find import TABLE_LABELS, caption_re, heading_level
from .hygiene import furniture_pages, furniture_slots, section_properties
from .package import is_part_name
from .styles import Cascade

#: An equation's text node spelled as a prose one, so that
#: :func:`printed_text` reads prose and maths in the order they print
#: (`Para.edges`).
_MT_AS_WT_RE = re.compile(r"<m:t\b[^>]*>([^<]*)</m:t>")

# ------------------------------------------------------------- extraction
#: The paragraph walk, and it is `_xml.PARA_RE` — not a spelling of its
#: own. It was `<w:p[ >].*?</w:p>`, which `_xml` records as having "the
#: guard by accident of spelling ... the only walk that was right". That
#: was measured on the BARE `<w:p/>`, and it is wrong for the form Word
#: actually writes: `<w:p w14:paraId="…" …/>` begins `<w:p ` and passes
#: the character class, so the walk swallowed the empty paragraph AND
#: the real one after it as a single match.
#:
#: Live instance: LI5.docx's "References" heading, 2026-08-31. Its
#: `w:pPr` is byte-identical to LI6's and the merged element's first
#: child is another `w:p`, so the paragraph read as having no properties
#: of its own — a PARAGRAPH-layer difference between two identical
#: pages. Before that layer existed the same merge silently mis-assigned
#: the table-cell address and the run walk, which is why it survived: an
#: empty paragraph contributes no text, so every text assertion passed.
P_RE = PARA_RE
# `(?<!/)>`: a self-closing `<w:r/>` is an EMPTY run, and pairing it
# with the next close merged it with the real run after it, so this
# layer read the EMPTY run's properties as that run's. See `_xml.RUN_RE`
# — 28 of 899 manuscripts carry one.
RUN_RE = re.compile(r"<w:r\b[^>]*(?<!/)>(.*?)</w:r>", re.DOTALL)
RPR_RE = re.compile(r"<w:rPr\b[^>]*(?<!/)>(.*?)</w:rPr>", re.DOTALL)
PARAID_RE = re.compile(r'w14:paraId="([0-9A-Fa-f]+)"')

#: `OMML_STRUCT_RE` is imported, not defined: `equations.skeleton` reads
#: the same structural elements, and this layer decides whether an
#: equation was rewritten by comparing exactly that skeleton. Two copies
#: agreed on the day they were merged; the next element added to one of
#: them would have split the answer from its own definition.
#:
#: `OMATH_RE` is `equations`' too, since 2026-09-24. This layer kept a
#: bare `<m:oMath>` on the strength of a measurement — over 282
#: manuscripts, not one wrote an attribute on `m:oMath` inside a part —
#: and docxkit's own OMML builder is what broke it: an equation it
#: writes carries `xmlns:m`, so Misconceptions' W5 equations were
#: invisible here and FORMULA reported ten of them as appearing from
#: nothing on a document that matched (BACKLOG S2). A measurement of
#: what Word writes says nothing about what this package writes.


class Fields(TypedDict):
    """The citation and cross-reference machinery a paragraph carries."""

    anchors: list[str]
    cites: list[str]
    footnotes: int


def _flags(rpr: str | None) -> frozenset[str]:
    """The on/off run properties this run STATES: bold, italic, …

    **`\\s*/>`, not `/>`.** XML says `<w:b/>` and `<w:b />` are the same
    element, and pandoc writes the spaced form for every self-closing
    tag. Matching only the tight one made this layer report a
    pandoc-written document as carrying no bold and no italic anywhere —
    measured 2026-08-29 on Life_Expectancy's round-2 response letter, 15
    `<w:b />` and 85 `<w:i />`, all invisible.

    The phantom differences that produces are the harmless half: an lxml
    round-trip normalises the spacing, and 28 FORMAT locations then
    appeared on a pass that changed nothing but paragraph spacing. The
    dangerous half is the false NEGATIVE — on any `.md`-to-`.docx`
    deliverable a genuine loss of italics passes `--expect-clean` in
    silence.

    Every fixture in the suite is written by a serializer that omits the
    space, which is why nothing caught it; `tests/test_compare.py` now
    carries pandoc's spelling beside Word's.
    """
    if not rpr:
        return frozenset()
    found: set[str] = set()

    def on(tag: str) -> bool:
        m = re.search(rf'<w:{tag}(?:\s*/>|\s+w:val="([^"]*)"\s*/>)', rpr)
        return m is not None and m.group(1) not in ("0", "false", "none")

    for tag, name in _TOGGLES:
        if on(tag):
            found.add(name)
    va = re.search(r'<w:vertAlign w:val="([^"]+)"\s*/>', rpr)
    if va:
        found.add(va.group(1))
    return frozenset(found)


#: The on/off run properties, tag to the word a report shows.
_TOGGLES = (("i", "italic"), ("b", "bold"), ("strike", "strike"),
            ("smallCaps", "smallCaps"))


def _resolved_flags(cascade: Cascade, rpr: str | None,
                    pstyle: str | None) -> frozenset[str]:
    """The on/off properties in force for a run, STYLES APPLIED.

    `_flags` above reads what the run itself states, which is what this
    layer did for every one of these — while `_valued` beside it
    resolved size and colour through the cascade, for a reason its own
    comment gives: *"Word deletes a direct property equal to the
    inherited one, so comparing what is STATED reports a difference on
    documents that render identically."*

    The toggles were left out of that and so they cried wolf. Measured
    2026-08-29 on Life_Expectancy, comparing a clean generation against
    the same manuscript after the author's Accept All:

        'Demographic Research': ['italic', 'size 24'] -> ['size 24']

    and three more like it. Those runs carry ``<w:rStyle
    w:val="Emphasis"/>``, the style defines ``<w:i/>``, and Word dropped
    the redundant direct one on save. All four are still italic on the
    page — the runs that had ``<w:i/>`` with no character style kept it,
    which is the tell.

    It matters more than noise because of WHERE it fires: an acceptance
    is the one comparison a paper runs at its most dangerous moment,
    when Accept All really can strip run properties. Four false losses
    there teach the reader to skim the real one.

    Falls back to the stated flags when there is no styles part, which
    is the same answer `_valued` gives and the honest one: nothing to
    resolve with.
    """
    if not cascade.known:
        return _flags(rpr)
    rstyle = cascade.style_of(rpr)
    out = {name for tag, name in _TOGGLES
           if cascade.toggle(tag, rpr=rpr, rstyle=rstyle, pstyle=pstyle)}
    # vertAlign is a VALUE, not a toggle — superscript or subscript —
    # and it resolves through the same chain.
    va = cascade.of("vertAlign", rpr=rpr, rstyle=rstyle, pstyle=pstyle)
    if va and va != "baseline":
        out.add(va)
    return frozenset(out)


#: Properties reported as a resolved VALUE rather than as on/off, and
#: only when a `Cascade` can resolve them. Both were invisible to every
#: layer until 2026-08-10: `--expect-clean` printed OK on a pair whose
#: whole difference was 25 runs' size and colour.
#:
#: They are resolved rather than read off the run because Word deletes a
#: direct property equal to the inherited one, so comparing what is
#: STATED reports a difference on documents that render identically —
#: which is how a check that cries wolf gets written. See
#: :class:`docxkit.styles.Cascade`.
_VALUED = (("sz", "size"), ("color", "colour"))


def _valued(cascade: Cascade, rpr: str | None,
            pstyle: str | None) -> frozenset[str]:
    if not cascade.known:
        return frozenset()              # no styles part: no honest answer
    rstyle = cascade.style_of(rpr)
    out: set[str] = set()
    for prop, label in _VALUED:
        value = cascade.of(prop, rpr=rpr, rstyle=rstyle, pstyle=pstyle)
        # `auto` and "nothing" are the same claim about colour, and Word
        # writes each in different years of the same document
        if value in (None, "auto"):
            continue
        out.add(f"{label} {value}")
    return frozenset(out)


#: The paragraph properties compared, as ``(tag, label, attributes)``.
#: An attribute list of ``("val",)`` reads a stated value, an empty one
#: means the element's PRESENCE is the whole property, and the rest name
#: the numbers that element carries.
#:
#: Blind to all of these until 2026-08-31, which is the same hole run
#: size and colour were in until 2026-08-10 and the same fix: nothing
#: here read ``w:pPr`` at all, so indentation, spacing, alignment and
#: keep-with-next passed every layer in silence. Measured on
#: Life_Expectancy's round-1 letter — a classifier bug gave 7 reference
#: entries body spacing instead of a hanging indent, and
#: ``--expect-clean`` printed OK over it.
#:
#: `start`/`end` are the strict-OOXML spellings of `left`/`right` and
#: normalise onto them: a document saved in one dialect and rebuilt in
#: the other renders identically, and reporting `indent start 360` ->
#: `indent left 360` would be this layer crying wolf on the day it
#: arrived.
_PARA_PROPS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("jc", "align", ("val",)),
    ("ind", "indent", ("left", "start", "right", "end", "firstLine",
                       "hanging")),
    ("spacing", "spacing", ("before", "after", "line", "lineRule")),
    ("keepNext", "keepNext", ()),
    ("keepLines", "keepLines", ()),
    ("pageBreakBefore", "pageBreakBefore", ()),
    ("contextualSpacing", "contextualSpacing", ()),
)

#: Deliberately NOT here: `w:numPr`. A list's `w:numId` is an index into
#: `numbering.xml`, and Word mints fresh ones whenever it rebuilds a
#: document — so the same list, unchanged on the page, compares as
#: `numbering 3` -> `numbering 7` on any pair that went through Compare.
#: The indent a numbered paragraph gets from its list is invisible here
#: for the same reason it is invisible to Word's own style pane: it
#: lives in another part. Both are the "measure a check before writing
#: it" rule (CONTRIBUTING) — a layer that cries wolf on every rebuild
#: would be turned off within a round.
#:
#: Where an attribute is REPORTED, when the file may spell it two ways.
_ATTR_ALIAS = {"start": "left", "end": "right"}

#: What OOXML writes for "off" in a toggle's `w:val`; everything else,
#: the absent attribute included, is on.
_OFF = frozenset({"0", "false", "off", "none"})

_ATTR_RE: dict[str, re.Pattern[str]] = {}


def _attr(element: str, name: str) -> str | None:
    pattern = _ATTR_RE.get(name)
    if pattern is None:
        pattern = _ATTR_RE[name] = re.compile(rf'\bw:{name}="([^"]*)"')
    m = pattern.search(element)
    return m.group(1) if m else None


def _para_props(p_xml: str, cascade: Cascade) -> frozenset[str]:
    """The paragraph properties in force here, STYLES APPLIED.

    A set of short claims — ``indent hanging 360``, ``spacing after
    60``, ``keepNext`` — so two paragraphs diff into the properties that
    moved rather than into two blobs of XML a reader has to align by
    eye.

    Returns nothing at all without a styles part. That is the same
    answer :func:`_valued` gives and for the same reason: a direct
    property equal to an inherited one is deleted by Word on save, so
    with no cascade to resolve through, half of these would be reported
    as differences between documents that render identically. Silence
    is the honest answer; a wrong one teaches the reader to skim.
    """
    if not cascade.known:
        return frozenset()
    own = own_properties(p_xml, "pPr")
    ppr = live_properties(own[2]) if own else None
    pstyle = Cascade.paragraph_style(p_xml)
    out: set[str] = set()
    rule = cascade.para_attr("spacing", "lineRule", ppr=ppr, pstyle=pstyle)
    for tag, label, attrs in _PARA_PROPS:
        if not attrs:
            # Presence is the property — but `<w:keepNext w:val="0"/>`
            # is Word turning an inherited one OFF, and reading it as
            # "on" reports the paragraph that switched it off as the one
            # that switched it on.
            element = cascade.para_element(tag, ppr=ppr, pstyle=pstyle)
            if element is not None and _attr(element, "val") not in _OFF:
                out.add(label)
            continue
        for attr in attrs:
            # Per ATTRIBUTE, because that is how Word merges these: a
            # paragraph stating `<w:spacing w:before="0"/>` keeps its
            # style's `after` and `line`. See `Cascade.para_attr`.
            value = cascade.para_attr(tag, attr, ppr=ppr, pstyle=pstyle)
            value = _builtin_default(tag, attr, value, rule)
            if value is None or value in ("0", "auto"):
                # A property stated as zero and one not stated at all
                # are the same page. Reporting the difference would fire
                # on every pair where Word wrote `w:before="0"` on one
                # side of an edit and dropped it on the other.
                continue
            out.add(f"{label} {value}" if attr == "val"
                    else f"{label} {_ATTR_ALIAS.get(attr, attr)} {value}")
    return frozenset(out)


def _builtin_default(tag: str, attr: str, value: str | None,
                     rule: str | None) -> str | None:
    """`value`, or what Word lays out when NOTHING states the property.

    The zero rule in :func:`_para_props`, for the two properties whose
    default is not zero: an unstated `w:jc` is left and an unstated
    `w:line` under an auto rule is single, 240. Word's Accept All deletes
    them when they say only that, and on Month_of_birth R13 this layer
    reported `['align left', 'spacing line 240'] -> ∅` for 80 captions and
    notes; `--expect-clean` failed and a house pass was re-run, while Word
    itself read all 80 as left and single in both files (2026-11-14).
    Filled in rather than dropped, so a real change still reads
    `align both -> align left`. `start` is the same alignment as `left`.
    Under an exact or at-least rule an unstated line is no number at all.
    """
    if tag == "jc":
        return "left" if value in (None, "start") else value
    if (tag, attr) == ("spacing", "line") and value is None and (
            rule in (None, "auto")):
        return "240"
    return value


def _char_fmt(p_xml: str, cascade: Cascade | None = None
              ) -> tuple[str, list[frozenset[str]]]:
    """Per-character formatting over the prose (``<w:t>``) text.

    A Hyperlink-styled run is read like any other. What the style itself
    contributes — the underline — is structural rather than an author's
    emphasis, and underline is not among the toggles compared here, so
    there is nothing to mask. Until 2026-11-05 the run's toggles were
    masked WHOLE: bold, italic and strike vanished with the underline,
    so a caption label that became a link read as "bold lost" while it
    printed bold (ep3_sc, all four captions), and a link that really did
    lose its bold compared clean. Size and colour are resolved through
    the Hyperlink style, so the ordinary case is equal on both sides and
    a link that really changed colour is not waved through. One
    manuscript's citation links sat in Word's default blue while every
    other link in the paper was the house navy, and nothing said so.
    """
    cascade = cascade if cascade is not None else Cascade()
    pstyle = Cascade.paragraph_style(p_xml)
    text: list[str] = []
    fmt: list[frozenset[str]] = []
    for run in RUN_RE.finditer(p_xml):
        body = run.group(1)
        rpr_m = RPR_RE.search(body)
        rpr = rpr_m.group(1) if rpr_m else None
        flags = (_resolved_flags(cascade, rpr, pstyle)
                 | _valued(cascade, rpr, pstyle))
        for t in WT_RE.findall(body):
            for ch in html.unescape(t):
                text.append(ch)
                fmt.append(flags)
    return "".join(text), fmt


MATH_RUN_RE = re.compile(r"<m:r\b[^>]*(?<!/)>.*?</m:r>", re.DOTALL)

#: Typography inside an equation that changes what a symbol IS: upright
#: against math-italic, bold, script, size. A change to any of these was
#: invisible to every layer of the comparison — FORMULA compares the
#: token stream and the structural skeleton, neither of which moves when
#: a variable stops being italic, and FORMAT walks <w:t> runs, which an
#: equation has none of. An author's italics fix could be dropped by a
#: rebuild and --expect-clean would still say clean.
#:
#: Deliberately NOT here: w:rFonts (the Cambria Math declaration on all
#: 51,877 runs in this corpus — boilerplate), w:lang (Word rewrites it
#: unprompted), the *Cs complex-script mirrors of sz and b (one change
#: would report twice), and w:color/w:highlight (review decoration a
#: build is not expected to carry, not the symbol's identity).
MATH_FMT_RE = re.compile(
    r"<(m:nor|m:sty|m:scr|w:i|w:b|w:sz|w:vertAlign)\b[^>]*?"
    r'(?:\s[mw]:val="([^"]*)")?\s*/?>')


def _fmt_markers(run_xml: str) -> str:
    """One math run's typography, as a sorted comparable string."""
    marks: list[str] = []
    for m in MATH_FMT_RE.finditer(run_xml):
        tag, val = m.group(1).split(":")[1], m.group(2)
        if val in ("0", "false", "none"):    # explicitly switched OFF
            continue
        marks.append(tag if val is None else f"{tag}={val}")
    return ",".join(sorted(marks))


def _omml(p_xml: str) -> list[tuple[str, str, list[str]]]:
    """(skeleton, token stream, per-CHARACTER typography) per oMath.

    Per character, not per run, for the reason every anchor in this
    toolkit is: Word fragments runs at rsid boundaries, so the same
    equation is 45 runs in one save and 43 in the next. A positional
    per-run fingerprint shifts against itself and reports typography
    that nobody touched — measured on le2_expanded against le3, where
    19 runs "differed" and not one character's formatting had changed.
    `_char_fmt` takes the same per-character view of prose.
    """
    out: list[tuple[str, str, list[str]]] = []
    for m in OMATH_RE.finditer(p_xml):
        block = m.group(0)
        skel = "/".join(OMML_STRUCT_RE.findall(block))
        # `equations.tokens`, not a second copy of the same join: this
        # WAS the copy, and it went on reading the runs alone after the
        # shared one learned to read a delimiter's `m:sepChr` — the
        # character Word draws between two arguments and stores in an
        # attribute. `(a+b)` against `(a−b)` was clean on every layer.
        toks = tokens(block)
        marks: list[str] = []
        for r in MATH_RUN_RE.finditer(block):
            marker = _fmt_markers(r.group(0))
            text = html.unescape("".join(MT_RE.findall(r.group(0))))
            marks.extend([marker] * len(text))
        out.append((skel, toks, marks))
    return out


def _fields(p_xml: str) -> Fields:
    """Citation/cross-ref machinery present in the paragraph."""
    anchors = re.findall(r'w:anchor="([^"]+)"', p_xml)
    hl = re.findall(r'HYPERLINK[^"]*"([^"]+)"', p_xml)
    cites = re.findall(r'w:name="(cite_[^"]+)"', p_xml)
    return {"anchors": anchors + hl, "cites": cites,
            "footnotes": p_xml.count("w:footnoteReference")}


#: The container tags that give a paragraph an address. `\b` keeps
#: <w:tblPr>, <w:trPr>, <w:tcPr> and <w:pPr> out of it: after "tbl"
#: comes "P", both word characters, so there is no boundary to match.
#: `(?<!/)>` keeps an EMPTY `<w:p/>` out of the walk, matching the
#: reading `_xml.PARA_RE` has: an empty paragraph is not a paragraph a
#: report addresses. The close-tag form is unaffected — the character
#: before its `>` is the tag name, not a slash.
STRUCT_TAG_RE = re.compile(r"<(/?)w:(tbl|tr|tc|p)\b[^>]*?(?<!/)>")


def _addresses(xml: str) -> dict[int, str]:
    """Offset -> "table 3 r2c1" for every paragraph inside a table.

    A report that says "paragraph 145" makes a reader count paragraphs;
    one that says which cell of which table sends them straight there,
    and a results table is where the numbers that matter live. Tables
    are numbered in document order, so they agree with
    `tables.read_all`, and nested tables read outer > inner.
    """
    out: dict[int, str] = {}
    stack: list[list[int]] = []          # [table, row, cell] per nesting
    tables = 0
    for m in STRUCT_TAG_RE.finditer(xml):
        closing, tag = m.group(1), m.group(2)
        if tag == "tbl":
            if closing:
                if stack:
                    stack.pop()
            else:
                tables += 1
                stack.append([tables, 0, 0])
        elif closing or not stack:
            continue                     # </tr>, </tc>, </p>, or no table
        elif tag == "tr":
            stack[-1][1] += 1
            stack[-1][2] = 0
        elif tag == "tc":
            stack[-1][2] += 1
        elif tag == "p":
            out[m.start()] = " > ".join(f"table {t} r{r}c{c}"
                                        for t, r, c in stack)
    return out


class Para:
    """One paragraph, with every layer's view of it precomputed.

    ``__slots__`` on purpose: a manuscript is tens of thousands of these
    and they are built for every comparison. A reviewer proposed a
    dataclass for extensibility; the memory argument still holds, and a
    new field costs one line here.
    """

    __slots__ = (
        "at",
        "edges",
        "fields",
        "fmt",
        "heading",
        "mtext",
        "omml",
        "omml_fmt",
        "pid",
        "ppr",
        "pstyle",
        "text",
        "wtext",
        "wtext_f",
        "xml",
    )

    xml: str
    wtext: str
    wtext_f: str
    mtext: str
    text: str
    edges: tuple[str, str]  # whitespace the paragraph OPENS and CLOSES on
    fmt: list[frozenset[str]]
    omml: list[tuple[str, str]]
    omml_fmt: list[list[str]]
    fields: Fields
    ppr: frozenset[str]     # paragraph properties, styles applied
    pstyle: str | None      # the style it is IN: named, else the default
    heading: int | None     # `find.heading_level`, 1..6, or None
    pid: str | None
    at: str                 # "table 3 r2c1", or "" outside a table

    def __init__(self, xml: str, at: str = "",
                 cascade: Cascade | None = None) -> None:
        self.xml = xml
        self.at = at
        # `printed_text`, not a `w:t` walk: a no-break hyphen, a tab
        # and a line break are characters on the PAGE, and this is
        # the stream the TEXT layer compares. Walking `w:t` alone
        # made six hyphens deleted from Aging_Well's citations read
        # as no change at all (backlog S1).
        self.wtext = printed_text(xml)
        self.mtext = html.unescape("".join(MT_RE.findall(xml)))
        raw = self.wtext + self.mtext
        self.text = raw.strip()
        # The strip is what every matcher wants — and what hid a
        # LEADING SPACE for as long as this class existed: Word prints
        # it as an indent, the word tokeniser yields no token for it,
        # and `--expect-clean` exited 0 on two files that differ by it
        # (Aging_Well A.4, 2026-09-11, backlog S1). So the edges are
        # kept beside the text, and `matched` compares them. A blank
        # paragraph has none: a lone space prints as an empty line
        # either way.
        #
        # Read off the page ORDER, not off `raw`: `raw` puts the maths
        # after the prose wherever it sat, so a paragraph holding an
        # equation and ending in a space "ended" on the equation's last
        # character. LI7 H4 (2026-12-12): turning two typed α back into
        # `m:oMath` reported `EDGE trailing: ' ' -> ''` over a final run
        # byte-identical in both files — and the same line made a real
        # trailing-space change in such a paragraph invisible.
        page = printed_text(_MT_AS_WT_RE.sub(r"<w:t>\1</w:t>", xml))
        self.edges = ((page[:len(page) - len(page.lstrip())],
                       page[len(page.rstrip()):]) if self.text
                      else ("", ""))
        self.wtext_f, self.fmt = _char_fmt(xml, cascade)
        self.ppr = _para_props(
            xml, cascade if cascade is not None else Cascade())
        # The STYLE beside the properties it resolves to. Resolved, the
        # properties say what moved and never that the style did: a
        # heading demoted to Normal read as a spacing tweak (Month_of_birth
        # mb5, 2026-11-27). The default style stands in for "names none",
        # so a paragraph naming Normal and one naming nothing are equal.
        self.pstyle = Cascade.paragraph_style(xml) or (
            cascade.default_paragraph_style if cascade is not None
            else None)
        self.heading = heading_level(xml)
        # The equation's identity and its typography are kept apart: a
        # report entry carries the (skeleton, tokens) pair it always
        # did, so the JSON shape papers read is unchanged.
        equations = _omml(xml)
        self.omml = [(skel, toks) for skel, toks, _ in equations]
        self.omml_fmt = [fmt for _, _, fmt in equations]
        self.fields = _fields(xml)
        m = PARAID_RE.search(xml)
        self.pid = m.group(1) if m else None


# ------------------------------------------------------------- the parts
#: Every part that carries prose a reader sees. Until 2026-08-06 this
#: comparison covered `word/document.xml` ALONE: footnotes.xml was read
#: and then dropped on the floor (its locals were never used), and
#: headers, footers and endnotes were never opened. Across the 507 real
#: manuscripts here that is 1,111 header/footer parts, 340 footnote parts
#: and 306 endnote parts the authoritative gate certified as "unchanged"
#: without ever looking at them — a false negative in the one tool whose
#: whole job is to certify that no edit was lost.
TEXT_PART_RE = re.compile(
    r"^word/(document|footnotes|endnotes|header\d*|footer\d*)\.xml$")
COMMENTS_PART = COMMENTS
#: Not compared itself — read so the FORMAT layer can RESOLVE size and
#: colour rather than compare what each run happens to state.
STYLES_PART = "word/styles.xml"
#: Read for one switch: whether even-page headers and footers print
#: (``w:evenAndOddHeaders``), which the FURNITURE layer reports.
SETTINGS_PART = "word/settings.xml"

#: Report order, so two runs list their parts the same way.
_PART_RANK = ("document", "footnotes", "endnotes", "header", "footer")

#: Field types whose cached RESULT is a rendering artifact, not content.
#: Word stores the page an instance last happened to be laid out on, so
#: two copies of one document disagree: in this corpus DSI's footer1.xml
#: caches "2" in 34 files and "11" in 38, and LI's caches "2", "1",
#: "Page 1" and "Page  of" (that last from a field never rendered).
#: Diffing those raw would have failed every paper's --expect-clean on
#: the day headers were included. Only the RESULT is masked — the field
#: code is left alone, so a field the author replaced with typed text
#: still reports as a text change.
VOLATILE_FIELDS = frozenset({
    "PAGE", "NUMPAGES", "SECTIONPAGES", "PAGEREF", "DATE", "TIME",
    "CREATEDATE", "SAVEDATE", "PRINTDATE", "EDITTIME", "REVNUM",
    "FILENAME", "FILESIZE", "LASTSAVEDBY", "NUMCHARS", "NUMWORDS",
})

FLDSIMPLE_RE = re.compile(
    r'<w:fldSimple\b[^>]*w:instr="([^"]*)"[^>]*>(?:(?!</?w:fldSimple).)*'
    r"</w:fldSimple>", re.DOTALL)


def _keyword(instr: str) -> str:
    """A field instruction's type: ``' PAGE  \\* MERGEFORMAT '`` -> PAGE."""
    words = html.unescape(instr).split()
    return words[0].upper() if words else ""


def _mask_text(xml: str, token: str) -> str:
    """Replace the ``<w:t>`` text in `xml` with `token`, once."""
    first = True

    def sub(m: re.Match[str]) -> str:
        nonlocal first
        keep = token if first else ""
        first = False
        return m.group(1) + keep + m.group(3)

    return T_PARTS_RE.sub(sub, xml)


#: One field's own marks: its ``begin``, its ``separate`` if it has a
#: cached result, and its ``end``.
_Marks = tuple[re.Match[str], re.Match[str] | None, re.Match[str]]


def _field_marks(xml: str) -> list[_Marks]:
    r"""Every fldChar field in `xml` as its OWN marks, in the order the
    fields begin — so a parent comes before anything nested in it.

    The separator was once ``SEPARATE_RE.search(body)`` — the FIRST one
    in the field's span — and a field Word writes inside another's
    INSTRUCTION half puts its own separator there first. The mask then
    began at the INNER field's cached result, so on a `PAGEREF` whose
    instruction half holds a `REF _Toc1`:

        in :  …<w:fldChar separate/>…<w:t>Table 3</w:t>…<w:t>17</w:t>
        out:  …<w:fldChar separate/>…<w:t>«F:PAGEREF»</w:t>…<w:t></w:t>

    `compare` mangles both sides identically, so an edit turning that
    "Table 3" into "Table 5" reached no layer and `--expect-clean`
    printed OK over it (backlog S1, 2026-09-16).

    dc8bdc8 paired the separator with the field's begin by depth, but it
    walked the span :func:`_xml.field_spans` hands back, and those spans
    have RUN boundaries: from the ``<w:r>`` of the run holding the begin
    to the ``</w:r>`` of the run holding the end. CT_R allows any number
    of run-content elements in one run, and a document Word did not
    write puts several there, so both edges carried someone else's
    content (2026-09-17):

    * after the ``end``, prose. The mask ran on to the ``</w:r>`` and
      blanked " of the 2024 report." after a page number, and an edit to
      it passed `--expect-clean` — the same false negative from the
      other side.
    * before the ``begin``, another field's ``fldChar``. An earlier
      ``end`` put this field's own separator at depth 0, where it was
      never found, and the page number stayed in the text: a TEXT change
      between any two copies, and a regression, since `SEPARATE_RE`
      had masked it. A parent's ``begin`` there made the walk return
      the PARENT's separator instead.

    So the marks are paired here, in one walk over the whole part, by a
    stack of the fields still open: a ``separate`` belongs to the
    innermost of them (the first one it meets — a second is not a
    result's start), and an ``end`` closes that field. No run boundary
    enters into it. `field_spans` answers which RUNS a field occupies,
    for the callers that splice runs; this one asks where a cached
    result begins and ends, which is a question about the marks. A
    field whose ``end`` never comes is not returned, the same refusal
    `field_spans` makes.
    """
    out: list[_Marks] = []
    open_fields: list[tuple[re.Match[str], re.Match[str] | None]] = []
    for m in FLDCHAR_RE.finditer(xml):
        kind = m.group(1)
        if kind == "begin":
            open_fields.append((m, None))
        elif kind == "end" and open_fields:
            begin, sep = open_fields.pop()
            out.append((begin, sep, m))
        elif kind == "separate" and open_fields and open_fields[-1][1] is None:
            open_fields[-1] = (open_fields[-1][0], m)
    return sorted(out, key=lambda marks: marks[0].start())


def mask_volatile_fields(xml: str) -> str:
    """Neutralise cached PAGE/DATE/... results, leaving the field intact.

    A cached result is what lies between a field's own ``separate`` and
    its own ``end``, and the field's type is read from the instructions
    between its ``begin`` and ``end`` — both measured at the marks, not
    at the runs that hold them (see :func:`_field_marks`).
    """
    regions: list[tuple[int, int, str]] = []
    for begin, sep, end in _field_marks(xml):
        instr = INSTR_RE.findall(xml, begin.end(), end.start())
        kw = _keyword(" ".join(instr))
        if kw not in VOLATILE_FIELDS:
            continue
        if sep is None:                  # no cached result to mask
            continue
        result_at = sep.end()
        # _field_marks yields outermost-first, so a nested field whose
        # result falls INSIDE a region already claimed is covered by it.
        # One in the parent's INSTRUCTION half is not: it sits before
        # that region and carries a cached value of its own, which two
        # copies of a document disagree about like any other. So this
        # asks every claimed region rather than only the last — with an
        # instruction-half region in the list, the last is no longer the
        # rightmost, and the regions are no longer in document order.
        if any(s <= result_at < e for s, e, _ in regions):
            continue
        regions.append((result_at, end.start(), kw))
    out = xml
    for s, e, kw in sorted(regions, reverse=True):  # right to left
        out = out[:s] + _mask_text(out[s:e], f"«F:{kw}»") + out[e:]

    def simple(m: re.Match[str]) -> str:
        kw = _keyword(m.group(1))
        if kw not in VOLATILE_FIELDS:
            return m.group(0)
        return _mask_text(m.group(0), f"«F:{kw}»")

    return FLDSIMPLE_RE.sub(simple, out)


#: The binary parts a READER sees. Not compared until 2026-08-24, and
#: the STRUCTURE layer's own header said "part added / removed" the
#: whole time: a figure replaced with a different chart, overwritten
#: with a 48-byte stub, or deleted from the package outright all
#: reported as zero changes (found on HCW, whose entire deliverable that
#: round was four replaced images).
#:
#: `word/embeddings/` is here for the same reason as `word/media/`: an
#: embedded workbook behind a chart is content a reader can open.
MEDIA_PART_RE = re.compile(r"^word/(?:media|embeddings)/")

#: NOT compared, and the exclusion is measured rather than assumed.
#: Word regenerates the thumbnail from whatever the first page renders
#: to, so a document opened and saved with nothing changed comes back
#: with different bytes — a difference on every author round-trip is a
#: difference nobody reads.
_VOLATILE_MEDIA = re.compile(r"^docProps/thumbnail")


class Media:
    """One binary part: what it is called, how big, and what it holds."""

    __slots__ = ("digest", "label", "name", "size")

    name: str
    size: int
    digest: str
    label: str
    """The exhibit it belongs to, when the document says — "Figure 8.a.
    Mortality and LFP". Empty when nothing nearby names it."""

    def __init__(self, name: str, size: int, digest: str,
                 label: str = "") -> None:
        self.name, self.size, self.digest, self.label = (name, size, digest,
                                                         label)


_REL_RE = re.compile(r"<Relationship\b[^>]*>")
_ID_RE = re.compile(r'Id="([^"]+)"')
_TARGET_RE = re.compile(r'Target="([^"]+)"')
#: Every way a part points at a media part: DrawingML uses r:embed (and
#: r:link for a linked image), VML uses r:id on v:imagedata. A hyperlink
#: also carries r:id, which is why the id is resolved through the rels
#: and only kept when it lands on a media part.
_RID_RE = re.compile(r'r:(?:embed|link|id)="([^"]+)"')


def _rel_targets(rels: str, base: str) -> dict[str, str]:
    """rId -> the part it names, resolved against `base` ("word/")."""
    out: dict[str, str] = {}
    for element in _REL_RE.findall(rels):
        rid, target = _ID_RE.search(element), _TARGET_RE.search(element)
        if not rid or not target:
            continue
        path = target.group(1).replace("\\", "/")
        if path.startswith("/"):
            out[rid.group(1)] = path.lstrip("/")
            continue
        out[rid.group(1)] = posixpath.normpath(base + path)
    return out


def _media_labels(raw: Parts) -> dict[str, str]:
    """media part -> the caption of the exhibit that draws it.

    "word/media/image14.png" alone sends a reader to a folder; "Figure
    8.a" sends them to the page. The walk is the one `crossrefs`
    already does — a drawing carries an rId, the part's rels say which
    file that is — and the caption is the nearest paragraph with text,
    looking DOWN first because a figure's caption sits under it in
    every one of these manuscripts.
    """
    labels: dict[str, str] = {}
    for paras, i, hit in _drawings(raw):
        caption = _caption(paras, i)
        for target in hit:
            labels.setdefault(target, caption[:60])
    return labels


def _caption(paras: list[str], i: int) -> str:
    """The caption of the figure drawing paragraph `i` belongs to.

    The CAPTION, read off the document (:func:`_owners`) — not the
    nearest text looking down. That rule rested on "a figure's caption
    sits under it in every one of these manuscripts", which LI7 and HCW
    contradict: their captions sit above, and on LI7's SIR-2 stage
    (2026-12-11) 8 of 18 media labels named the NEXT figure — every
    figure's last panel row, where the next caption fell inside the
    two-paragraph window below. The same key pairs pictures across
    versions, so a caption-above paper could mis-pair two panels.

    A drawing no caption claims keeps the old reading: the nearest
    paragraph with text, below first.
    """
    owner = _owners(tuple(paras)).get(i)
    if owner is not None:
        return owner
    texts = [printed_text(p).strip() for p in paras[max(0, i - 2):i + 3]]
    at = min(i, 2)
    near = [texts[at], *texts[at + 1:], *reversed(texts[:at])]
    return next((t for t in near if t), "")


@lru_cache(maxsize=4)
def _owners(paras: tuple[str, ...]) -> dict[int, str]:
    """Drawing paragraph -> the caption of its figure, where one is clear.

    A figure is a run of paragraphs with no text — its panel rows and
    the blank lines between them — and its caption is the text paragraph
    at one END of that run. Which end is the document's convention, and
    the document states it: a run with a caption at one end only votes
    for that side (the last figure of a captions-above paper ends at a
    note or prose; the first of a captions-below paper starts after
    prose). A run with a caption at BOTH ends is the ambiguous case the
    vote settles.

    A paper can give the vote nothing: every figure followed directly
    by the next caption, and the last by a "Table 1." (LI4, le7 — the
    pair oracle, 2026-12-11; reading down there, every figure took the
    NEXT figure's caption and the last took the table's). Then the
    convention is the one that leaves fewer FIGURE captions owning no
    picture: read wrongly, "Figure 1" sits above the first figure and
    owns nothing. A table caption owning no picture is what a table
    caption does, so it is not counted. A tie still keeps the old
    answer, below.

    Cached because every drawing of a part asks, and the answer is the
    part's; strings cache their hashes, so the key costs one pass.
    """
    texts = [printed_text(p).strip() for p in paras]
    is_caption = caption_re()
    blocks: list[tuple[int, int, bool, bool]] = []      # lo, hi, above, below
    i = 0
    while i < len(paras):
        if texts[i] or not PICTURE_RE.search(paras[i]):
            i += 1
            continue
        lo, hi = i, i
        while lo > 0 and not texts[lo - 1]:
            lo -= 1
        while hi + 1 < len(paras) and not texts[hi + 1]:
            hi += 1
        above = lo > 0 and is_caption.match(texts[lo - 1]) is not None
        below = (hi + 1 < len(paras)
                 and is_caption.match(texts[hi + 1]) is not None)
        blocks.append((lo, hi, above, below))
        i = hi + 1
    votes = Counter("above" if a else "below"
                    for _, _, a, b in blocks if a != b)
    if votes["above"] == votes["below"]:
        votes = Counter({"above": _orphans(blocks, texts, above=False),
                         "below": _orphans(blocks, texts, above=True)})
    prefer_above = votes["above"] > votes["below"]
    owners: dict[int, str] = {}
    for lo, hi, above, below in blocks:
        if not (above or below):
            continue
        at = lo - 1 if above and (prefer_above or not below) else hi + 1
        for j in range(lo, hi + 1):
            if PICTURE_RE.search(paras[j]):
                owners[j] = texts[at]
    return owners


def _orphans(blocks: list[tuple[int, int, bool, bool]], texts: list[str],
             *, above: bool) -> int:
    """Figure captions at a picture run's end that own no picture when
    every caption is read as sitting `above` its figure (else below).
    A caption at an end only — the one on the other side — is what a
    wrong reading strands; see :func:`_owners`."""
    is_caption = caption_re()
    at_end = {lo - 1 for lo, _, a, _ in blocks if a} | {
        hi + 1 for _, hi, _, b in blocks if b}
    owning = {(lo - 1 if above else hi + 1) for lo, hi, a, b in blocks
              if (a if above else b)}
    return sum(1 for j in at_end - owning
               if (hit := is_caption.match(texts[j])) is not None
               and hit.group(1) not in TABLE_LABELS)


def _drawings(raw: Parts) -> Iterator[tuple[list[str], int, list[str]]]:
    """``(paragraphs, index, media drawn)`` for each paragraph that draws.

    The media are in the order the paragraph's ids name them; parts are
    walked in name order, so both sides of a comparison walk alike.
    """
    for name in sorted(raw):
        if not TEXT_PART_RE.match(name):
            continue
        rels = raw.get(f"word/_rels/{name[len('word/'):]}.rels")
        if not rels:
            continue
        targets = _rel_targets(rels.decode("utf-8", "replace"), "word/")
        paras = [m.group(0) for m in P_RE.finditer(
            raw[name].decode("utf-8", "replace"))]
        for i, para in enumerate(paras):
            hit = [t for rid in _RID_RE.findall(para)
                   if (t := targets.get(rid)) and MEDIA_PART_RE.match(t)]
            if hit:
                yield paras, i, hit


def drawn_media(raw: Parts) -> list[tuple[str, str]]:
    """``(caption key, media part)`` for each drawing, in document order.

    What a reader sees is the drawing, not the part's name — and Word
    RENAMES media parts into document order on save when they are out
    of it (Month_of_birth, 2026-11-19: an exhibit reorder left
    ``image4..13.png`` out of order, and the author's next save
    renumbered all ten). The key is what pairs a drawing across two
    versions: its caption (:func:`_caption`), and its place among the
    drawings under that caption, so two panels stay two. A caption
    travels with its figure when the exhibits are reordered and stays
    put when a picture is swapped, which is the distinction POSITION
    cannot make (review, 2026-11-19).

    The place is counted across the figure's ROWS, not within one
    paragraph. While the caption was the nearest text, each row of a
    multi-row figure usually found a different paragraph and the
    in-paragraph count kept them apart; once every row finds the same
    caption, counting within the paragraph gives row two the keys of
    row one, and :func:`media_pairs` drops every key that is not
    unique.
    """
    out: list[tuple[str, str]] = []
    under: Counter[str] = Counter()
    for paras, i, hit in _drawings(raw):
        caption = _caption(paras, i)[:200]
        for target in hit:
            out.append((f"{caption}\x00{under[caption]}", target))
            under[caption] += 1
    return out


def _media_of(raw: Parts) -> dict[str, Media]:
    labels = _media_labels(raw)
    return {name: Media(name, len(blob),
                        hashlib.sha256(blob).hexdigest(), labels.get(name, ""))
            for name, blob in raw.items()
            if MEDIA_PART_RE.match(name) and not _VOLATILE_MEDIA.match(name)}


class Part:
    """One text-bearing part, with its paragraphs already extracted."""

    __slots__ = ("blob", "figures", "label", "name", "paras", "slots", "xml")

    name: str
    label: str
    xml: str
    paras: list[Para]
    blob: str
    figures: dict[str, Para]
    """The paragraphs that hold a picture and no text, by caption key
    (:func:`figure_key`). Every other layer pairs paragraphs by their
    text, so these were never paired at all: an author who centred
    Figure 1 — the only edit of the save — got ``PARAGRAPH (none)``
    (LFP_Inflows_ECA, 2026-12-01, backlog S2)."""
    slots: frozenset[tuple[int, str, str]]
    """For a header or footer, the ``(section, kind, type)`` slots it
    fills (:func:`hygiene.furniture_slots`) — what :func:`pair_parts`
    pairs it by. Empty for every other part, for a header no section
    references, and when the caller's parts held no document rels."""

    def __init__(self, name: str, xml: str,
                 cascade: Cascade | None = None, *,
                 slots: frozenset[tuple[int, str, str]] = frozenset()
                 ) -> None:
        self.name = name
        self.slots = slots
        stem = name[len("word/"):-len(".xml")]
        # The body keeps an unlabelled report: a body-only document must
        # read exactly as it did before parts existed.
        self.label = "body" if stem == "document" else stem
        self.xml = mask_volatile_fields(xml)
        at = _addresses(self.xml)
        found = list(P_RE.finditer(self.xml))
        self.paras = [p for p in (Para(m.group(0), at.get(m.start(), ""),
                                       cascade)
                                  for m in found)
                      if p.text]
        self.blob = " ".join(p.text for p in self.paras)
        raw = [m.group(0) for m in found]
        self.figures = {}
        # two panels in two paragraphs over one caption stay two
        under: Counter[str] = Counter()
        for i, m in enumerate(found):
            if not _DRAWS_RE.search(raw[i]):
                continue
            para = Para(raw[i], at.get(m.start(), ""), cascade)
            if para.text:           # a picture inline in prose: TEXT's
                continue
            key = figure_key(raw, i)
            self.figures[f"{key}\x00{under[key]}"] = para
            under[key] += 1


#: What makes a paragraph a picture (:data:`_xml.PICTURE_RE`).
_DRAWS_RE = PICTURE_RE


def figure_key(paras: list[str], i: int) -> str:
    """What pairs a picture paragraph across two versions: its caption,
    the nearest paragraph with text (:func:`_caption`) — the key the
    MEDIA layer pairs drawings by, so the two layers agree on which
    figure is which through a reorder."""
    return _caption(paras, i)[:200]


class Doc:
    """A package as the comparison sees it: parts, comments, and media."""

    __slots__ = ("comments", "drawn", "furniture", "media", "parts", "path",
                 "sections")

    path: str
    parts: list[Part]
    comments: list[tuple[str, str, str]]
    media: dict[str, Media]
    """The binary parts, by name. Empty when the caller passed a parts
    dict holding none — which is not the same as a document with no
    figures, and is why `compare_media` reports nothing when BOTH sides
    are empty rather than treating one side's absence as a deletion."""
    drawn: list[tuple[str, str]]
    """``(caption key, media part)`` for each drawing, in document order
    (:func:`drawn_media`)."""

    furniture: list[dict[tuple[str, str], str]]
    """What each section's odd, even and first pages print in their
    header and footer (:func:`hygiene.furniture_pages`). Blank throughout
    when the caller's parts held no document rels to resolve through."""

    sections: list[dict[str, str]]
    """Each section's page geometry and switches, in body order
    (:func:`hygiene.section_properties`)."""

    def __init__(self, path: str, parts: list[Part],
                 comments: list[tuple[str, str, str]],
                 media: dict[str, Media] | None = None,
                 drawn: list[tuple[str, str]] | None = None, *,
                 furniture: list[dict[tuple[str, str], str]] | None = None,
                 sections: list[dict[str, str]] | None = None
                 ) -> None:
        self.path = path
        self.parts = parts
        self.comments = comments
        self.media = media or {}
        self.drawn = drawn or []
        self.furniture = furniture or []
        self.sections = sections or []


def _rank(name: str) -> tuple[int, str]:
    stem = name[len("word/"):-len(".xml")]
    for i, kind in enumerate(_PART_RANK):
        if stem.startswith(kind):
            return (i, name)
    return (len(_PART_RANK), name)


def load_parts(raw: Parts, path: str = "") -> Doc:
    """The parts dict view, so a caller holding a package (the sweep, a
    build in memory) can diff without writing a file first.

    Include ``word/styles.xml`` if you have it: without it the FORMAT
    layer compares emphasis only, because size and colour cannot be
    resolved and comparing what a run merely STATES reports a difference
    on documents that render identically.
    """
    cascade = Cascade(raw[STYLES_PART].decode("utf-8")
                      if STYLES_PART in raw else None)
    slots = furniture_slots(raw)
    parts = [Part(n, raw[n].decode("utf-8"), cascade,
                  slots=slots.get(n, frozenset()))
             for n in sorted(raw, key=_rank) if TEXT_PART_RE.match(n)]
    return Doc(path, parts, _read_comments(raw), _media_of(raw),
               drawn_media(raw),
               furniture=furniture_pages(_masked_furniture(raw)),
               sections=section_properties(raw))


def _masked_furniture(raw: Parts) -> Parts:
    """`raw` with each header and footer's cached PAGE/DATE results
    masked, as every other layer reads them. Unmasked, the first
    pair_oracle run (2026-11-28, 240 pairs) reported a footer change in
    every pair whose last save happened to stop on another page: "9 |
    PAGE" against "1 | PAGE"."""
    return {n: (mask_volatile_fields(b.decode("utf-8", "replace"))
                .encode("utf-8") if _HDR_FTR_PART_RE.match(n) else b)
            for n, b in raw.items()}


_HDR_FTR_PART_RE = re.compile(r"^word/(?:header|footer)\d*\.xml$")


def load(path: str) -> Doc:
    """Read the parts the comparison needs, and only those.

    The rels are read as well as the parts: without them a media part
    can be compared but not NAMED, and "word/media/image14.png changed"
    sends a reader to a folder where "Figure 8.a" sends them to the
    page.
    """
    with zipfile.ZipFile(path) as z:
        raw = {n: z.read(n) for n in z.namelist()
               if is_part_name(n) and (
               TEXT_PART_RE.match(n)
               or MEDIA_PART_RE.match(n)
               or n.startswith("word/_rels/")
               or n in (COMMENTS_PART, STYLES_PART, SETTINGS_PART))}
    return load_parts(raw, path)


def pair_parts(a: list[Part],
               b: list[Part]) -> list[tuple[Part | None, Part | None]]:
    """(A part, B part) pairs; None on either side means it exists once.

    A header or footer pairs first by the SLOTS it fills (``Part.slots``:
    section, kind, type) — the part on the other side printing on most
    of the same pages, the same name breaking a tie. Its name is no
    identity: Word renames the parts on save, and LFP_Inflows' short note
    came back with its page-number footer in ``footer2`` and an empty
    even-page footer in ``footer1`` (2026-12-07), so pairing by name
    reported an untouched footer as deleted and another as added.

    Then by name — document/footnotes/endnotes are fixed names and
    always pair, and a header no section references has only its name.
    Leftovers pair on text similarity: a section edit renumbers header2
    to header3.
    """
    match = _by_slots(a, b)
    taken = {pb.name for pb in match.values()}
    spare_b = [pb for pb in b if pb.name not in taken]
    b_by_name = {p.name: p for p in spare_b}
    for pa in a:
        pb = b_by_name.get(pa.name)
        if pa.name not in match and pb is not None:
            match[pa.name] = pb
            spare_b.remove(pb)
    # in A's order, as before slots: the report lists the body first
    pairs: list[tuple[Part | None, Part | None]] = [
        (pa, match[pa.name]) for pa in a if pa.name in match]
    spare_a = [pa for pa in a if pa.name not in match]

    for pa in list(spare_a):
        best: Part | None = None
        score = 0.0
        for pb in spare_b:
            r = SequenceMatcher(None, pa.blob, pb.blob,
                                autojunk=False).ratio()
            if r > score:
                best, score = pb, r
        if best is not None and score >= 0.6:
            pairs.append((pa, best))
            spare_a.remove(pa)
            spare_b.remove(best)
    pairs.extend((pa, None) for pa in spare_a)
    pairs.extend((None, pb) for pb in spare_b)
    return pairs


def _by_slots(a: list[Part], b: list[Part]) -> dict[str, Part]:
    """A's parts matched to B's by the slots they share: the pairs that
    share MOST first, across the whole document, then the same name,
    then A's order. Not each A part's best taken in A's order — an
    earlier part took the B part a later one shared more slots with, and
    the later one fell to name or text pairing (review, 2026-12-08)."""
    order = {pa.name: i for i, pa in enumerate(a)}
    pairs = [(pa, pb) for pa in a for pb in b if pa.slots & pb.slots]
    pairs.sort(key=lambda p: (-len(p[0].slots & p[1].slots),
                              p[0].name != p[1].name, order[p[0].name]))
    match: dict[str, Part] = {}
    taken: set[str] = set()
    for pa, pb in pairs:
        if pa.name not in match and pb.name not in taken:
            match[pa.name] = pb
            taken.add(pb.name)
    return match
