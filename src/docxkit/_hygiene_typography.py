"""The space above a paragraph that follows a table, and curly quotes.

Split out of ``hygiene.py`` on 2026-12-20; import from
:mod:`docxkit.hygiene`.

:func:`table_spacing` sets the space before the paragraph after a
table and reports what it left alone. :func:`smarten` and
:func:`smarten_parts` turn the straight quotes that are safe to turn
and report the rest; they read ``w:t`` only.
"""
from __future__ import annotations

import html
import re
from dataclasses import (
    dataclass,
    field,
)

from ._hygiene_parts import _put_back
from ._xml import (
    PARA_RE,
    T_PARTS_RE,
    Parts,
    _own_children,
    element_spans,
    escape,
    live_properties,
    own_properties,
    set_para_property,
    text_parts,
    visible_text,
)

#: What opens a table's note. A note belongs to the table above it — it is
#: set tight against the bottom rule, at 0 before — so it is never the
#: paragraph the spacing rule is about. The asterisk form is a note's second
#: line, which the rule must skip for the same reason.
NOTE_LEADS = ("Примечание", "Note", "Notes", "Источник", "Source", "*")


# ------------------------------------------------------------- smarten ------

# w:t ONLY: m:t is mathematics, where a straight quote is a prime and
# "fixing" it corrupts the formula; w:delText is someone's tracked
# deletion, not ours to retypeset; w:instrText is field code.
_WT_RE = T_PARTS_RE                    # the shared definition


@dataclass
class SpacingReport:
    """What :func:`table_spacing` set, and what it deliberately did not."""

    spaced: list[str] = field(default_factory=list)     # got `before`
    notes: list[str] = field(default_factory=list)      # corrected to 0
    skipped: list[str] = field(default_factory=list)    # and why

    def format(self) -> str:
        lines = [(f"paragraphs spaced {len(self.spaced)}, "
                  f"notes pinned {len(self.notes)}, "
                  f"skipped {len(self.skipped)}")]
        lines += [f"  skipped: {s}" for s in self.skipped]
        return "\n".join(lines)


def _is_note(text: str) -> bool:
    return text.lstrip().startswith(NOTE_LEADS)


def _is_heading(para_xml: str) -> bool:
    """Is this paragraph styled as a heading — NOW.

    Through `_live_ppr`, for the reason `_declared_before` states twenty
    lines below: a `w:pPrChange` snapshot records the properties a
    tracked change REPLACED, and reading it answers for the past. This
    one searched the whole paragraph, so a change that turned a Heading2
    into body text left its only `w:pStyle` inside the snapshot and the
    paragraph still read as a heading.

    It is not a cosmetic misreading. `table_spacing` treats a heading as
    "has its own spacing" and BREAKS — so the paragraph that really does
    resume after the table gets no space, and the whole table is
    abandoned with a skip line about a heading nobody can see.
    """
    m = re.search(r'<w:pStyle w:val="([^"]+)"', _live_ppr(para_xml))
    # `m is not None`, not `bool(m)`: only the former narrows the Optional
    # away for a type checker, and the gate went red on the difference.
    return m is not None and m.group(1).lower().startswith("heading")


def _own_elements(element: str, tag: str) -> list[str]:
    """The DIRECT children named `tag` of one whole element, empties too.

    Depth-counted through `_own_children`, not a lazy `<w:tr…>.*?</w:tr>`:
    that closed a row on the first `</w:tr>` after it, which in a table
    holding another is the NESTED table's, and it counted the nested
    table's rows and cells as this one's (REVIEW_2026-09-28 §1, the
    element-pairing rule).
    """
    inner = element[element.index(">") + 1:element.rindex("</")]
    return [inner[start:end] for name, start, end in _own_children(inner)
            if name == tag]


def _is_equation_carrier(tbl_xml: str) -> bool:
    """A numbered display equation is a 1×2 table whose second cell is «(N)».

    It is a table to the schema and an equation to the reader, and the
    paragraph after it continues the sentence the equation sits in — so the
    rule that separates a table from the text below does not apply to it.

    An EMPTY `<w:tr/>` or `<w:tc/>` is a row or a cell and is counted
    as one, its slash captured: read as an open tag it ran on to the next
    close, and a 2-row or 3-cell table passed for the 1×2 shape.
    """
    rows = _own_elements(tbl_xml, "tr")
    if len(rows) != 1:
        return False
    cells = _own_elements(rows[0], "tc")
    return (len(cells) == 2
            and bool(re.fullmatch(r"\([\w.]+\)",
                                  visible_text(cells[-1]).strip())))


def _declared_before(para_xml: str) -> int | None:
    """The paragraph's OWN `w:before`, or None when it inherits one.

    LIVE properties only: a `w:pPrChange` snapshot records the spacing a
    tracked change REPLACED, and reading it answers for the past.
    """
    m = re.search(r'<w:spacing\b[^>]*w:before="(\d+)"', _live_ppr(para_xml))
    return int(m.group(1)) if m else None


def _live_ppr(para_xml: str) -> str:
    """The paragraph's own properties, minus the tracked-change snapshot."""
    own = own_properties(para_xml, "pPr")
    return live_properties(own[2]) if own is not None else ""


#: The paragraph MARK's run properties. CT_PPr's own `w:rPr` is a
#: CT_ParaRPr, and CT_ParaRPr has a `w:spacing` of its own — CHARACTER
#: spacing, in a different unit, about the pilcrow. It is not the
#: paragraph's spacing and must not be read as it.
_MARK_RPR_RE = re.compile(r"<w:rPr\b[^>]*(?<!/)>.*?</w:rPr>", re.DOTALL)
_SPACING_OPEN_RE = re.compile(r"<w:spacing\b[^>]*>")


def _own_spacing(para_xml: str) -> str | None:
    """The paragraph's own `w:spacing`, as a self-closing tag.

    Two ways the plain search for `<w:spacing\b[^>]*/>` over the whole
    `pPr` got this wrong, and each one damaged the paragraph.

    TOO BROAD: it reached inside the paragraph mark's `w:rPr` and found
    the character spacing there. `_set_before` then carried that tag's
    attributes up, and wrote `<w:spacing w:before="120" w:val="20"/>` as
    a direct child of `pPr` — `w:val` is not a CT_Spacing attribute, so
    a schema-invalid element, on a paragraph that had declared no
    spacing at all.

    TOO NARROW: `<w:spacing w:after="0" w:line="240"></w:spacing>` is
    legal and did not match, so the branch that KEEPS the paragraph's
    other attributes was skipped and a bare `<w:spacing w:before="120"/>`
    replaced it — `w:after` and `w:line` gone, which is the exact loss
    the element is built here to prevent.

    CT_Spacing has no child elements, so the long form is the short one
    with a closing tag and normalising it loses nothing.
    """
    m = _SPACING_OPEN_RE.search(_MARK_RPR_RE.sub("", _live_ppr(para_xml)))
    if m is None:
        return None
    tag = m.group(0)
    return tag if tag.endswith("/>") else tag[:-1] + "/>"


def _set_before(para_xml: str, twentieths: int) -> tuple[str, bool]:
    """Set `w:spacing/@w:before` on a paragraph, inserting pPr if need be.

    The PLACEMENT is `_xml.set_para_property`'s; what stays here is the
    element itself, because a `w:spacing` tag carries `w:after` and
    `w:line` beside the value being set and those are the paragraph's
    own.
    """
    tag = _own_spacing(para_xml)
    if tag is not None:
        if re.search(rf'w:before="{twentieths}"', tag):
            return para_xml, False
        stripped = re.sub(r'\s*w:before="[^"]*"', "", tag)
        spacing = stripped.replace(
            "<w:spacing", f'<w:spacing w:before="{twentieths}"', 1)
    else:
        spacing = f'<w:spacing w:before="{twentieths}"/>'
    out = set_para_property(para_xml, "spacing", spacing)
    return out, out != para_xml


def table_spacing(xml: str, *, before: int = 120,
                  note_before: int = 0) -> tuple[str, SpacingReport]:
    """House rule: the text that RESUMES after a table gets space above it.

    A table ends in a rule, and the next paragraph starts hard against it
    unless something separates them. `before` is in twentieths of a point,
    so the house 6pt is 120.

    Three things are deliberately not the paragraph that resumes:

    * a NOTE belongs to the table above it and is set tight against it, so
      it is skipped, and pinned to `note_before` (0) only when it declares
      a space of its own that disagrees — a note that INHERITS is left to
      inherit, because Word deletes a declaration equal to the inherited
      value the next time it saves, and a rule that cannot survive a save
      is an audit that can never come back clean;
    * a HEADING carries its own, larger spacing from its style — giving it
      6pt would make the gap SMALLER, not larger;
    * an EQUATION CARRIER is a table only to the schema; the «where …»
      that follows it continues the sentence the equation is part of.

    Idempotent, so a second call reports nothing — which makes it an audit
    as well as a repair: run it on a copy, and an empty report means the
    document already follows the rule.
    """
    report = SpacingReport()
    out = xml
    # Reversed, so that every edit lands AFTER the table still to be
    # looked at and positions taken from `xml` stay good in `out`.
    spans = element_spans(xml, "tbl")
    for i, (start, end) in reversed(list(enumerate(spans))):
        tbl = xml[start:end]
        if _is_equation_carrier(tbl):
            report.skipped.append(
                f"equation {visible_text(tbl)[-8:].strip()}: a carrier, "
                f"not a table")
            continue
        # The walk stops at the NEXT table, because a table is not text
        # that resumes after the one above it. Unbounded, the search
        # steps over an empty spacer — correctly, it is not the text
        # that resumes — and finds the first paragraph of the next
        # table's first CELL, writing 6pt above a header row and
        # reporting it as a paragraph spaced. Two tables with a spacer
        # between them is what a paper that stacks its exhibits at the
        # end looks like, which is this house style.
        #
        # `element_spans` gives the outermost table only, so the next
        # span is always a sibling and its start is the true boundary.
        limit = spans[i + 1][0] if i + 1 < len(spans) else len(xml)
        pos = end
        while True:
            m = PARA_RE.search(out, pos)
            if m is None or m.start() >= limit:
                break
            para, text = m.group(0), visible_text(m.group(0))
            if not text.strip():
                # An empty paragraph is a spacer, or the carrier of a
                # section break — a landscape page is made by putting a
                # sectPr in one right after the table. It is not the text
                # that resumes, and spacing it moves nothing a reader sees.
                pos = m.end()
                continue
            if _is_note(text):
                # Only an explicit, WRONG value is corrected. A note that
                # declares nothing inherits, and writing an explicit 0 on
                # top of an inherited 0 is a change Word deletes on its
                # next save — which it did, on all eleven of DSI's notes,
                # so the audit came back with the same eleven every run.
                declared = _declared_before(para)
                # `_set_before`'s second answer is not read here: this
                # branch ends in `continue`, and a note that was already
                # at `note_before` is skipped by the guard above rather
                # than by the flag. Assigned and never read, it carried a
                # mutant nothing could kill (2026-08-20).
                if declared is not None and declared != note_before:
                    para, _ = _set_before(para, note_before)
                    out = out[:m.start()] + para + out[m.end():]
                    report.notes.append(text[:48])
                pos = m.start() + len(para)
                continue
            if _is_heading(para):
                report.skipped.append(f"heading {text[:40]!r}: has its own")
                break
            fixed, changed = _set_before(para, before)
            if changed:
                out = out[:m.start()] + fixed + out[m.end():]
                report.spaced.append(text[:48])
            break
    return out, report


@dataclass
class SmartenReport:
    """What :func:`smarten` changed, and what it declined to guess."""

    apostrophes: int = 0
    quotes: int = 0
    ambiguous: int = 0            # a straight ' with no word before it —
    #                               an opening quote or an elision ('n'),
    #                               and only the author knows which
    unbalanced: list[str] = field(default_factory=list)
    openings: int = 0             # a straight ' that OPENS a quotation,
    #                               by `_opens_a_quote`'s narrow rule

    def format(self) -> str:
        lines = [(f"apostrophes {self.apostrophes}, "
                  f"double quotes {self.quotes}, "
                  + (f"opening single quotes {self.openings}, "
                     if self.openings else "")
                  + f"left ambiguous {self.ambiguous}")]
        lines += [f"  unbalanced quotes, untouched: {snippet}"
                  for snippet in self.unbalanced]
        return "\n".join(lines)


#: A later ' that CLOSES: after a word character and not before a letter
#: (so not the apostrophe in "don't").
_CLOSING_SINGLE_RE = re.compile(r"\w'(?![^\W\d_])")


def _opens_a_quote(stream: str, at: int, before: str) -> bool:
    """Is the straight ' at ``stream[at]``, with no word before it, an
    OPENING quote?

    Only where nothing else is possible: it follows a space, the start of
    the paragraph or an opening double quote; a letter follows it; and a
    closing ' comes later in the paragraph, more than one character on.
    Weddings' reference titles (2026-12-03) were reported ambiguous at
    "“'A Diamond…" and "from 'Above'", which can only open.

    Measured before it was written, on 500 manuscripts: 13 single quotes
    meet the rule, every one a real quotation ('stickiness', 'returning
    soldier effect', a quoted URL), and no elision does — '90s is a digit
    after the quote, and 'n' closes on the very next character (a one-
    sided 'n is on the elision list below), which is
    why the FIRST closing ' decides and must not be that one. Of the rest
    smarten leaves, 380 follow another ' — primes, D'' and U'' — and 13 a
    bracket or parenthesis; none follows a space.

    The partner is not proof on its own: "'tis the season, workers'
    hours" has one, a plural possessive no rule can tell from a closing
    quote. So the elisions that begin with ' — a short, closed list —
    stay ambiguous whatever follows them.
    """
    if before not in _OPENS_AFTER:
        return False
    if not stream[at + 1:at + 2].isalpha() or _ELISION_RE.match(stream, at):
        return False
    closes = _CLOSING_SINGLE_RE.search(stream, at + 1)
    return closes is not None and closes.start() > at + 1


#: What may stand before an opening ': nothing, a space, an opening quote.
_OPENS_AFTER = ("", " ", "\N{NO-BREAK SPACE}", "\t",
                "\N{LEFT DOUBLE QUOTATION MARK}")
#: The words that BEGIN with an apostrophe in English prose.
_ELISION_RE = re.compile(
    r"'(?:tis|twas|twere|twill|em|cause|cos|til|till|bout|round|neath"
    r"|nuff|fore|gainst|cept|kay|ere|n)\b", re.IGNORECASE)


def _smarten_para(para: str, report: SmartenReport) -> str:
    wts = list(_WT_RE.finditer(para))
    if not wts:
        return para
    decoded = [html.unescape(m.group(2)) for m in wts]
    stream = "".join(decoded)
    if "'" not in stream and '"' not in stream:
        return para

    quotes_pair = stream.count('"') % 2 == 0
    if not quotes_pair and '"' in stream:
        report.unbalanced.append(" ".join(stream.split())[:70])

    opening = True
    prev = ""
    last = ""                     # what was WRITTEN for `prev`: “ for "
    at = 0                        # where `ch` sits in `stream`
    out_texts = []
    changed = False
    for text in decoded:
        buf = []
        for ch in text:
            if ch == "'":
                if prev.isalnum():
                    # after a word character it is an apostrophe or a
                    # closing quote, and both smarten the same way:
                    # don't, workers', it's
                    buf.append("’")
                    report.apostrophes += 1
                    changed = True
                elif _opens_a_quote(stream, at, last):
                    buf.append("‘")
                    report.openings += 1
                    changed = True
                else:
                    buf.append(ch)
                    report.ambiguous += 1
            elif ch == '"' and quotes_pair:
                buf.append("“" if opening else "”")
                opening = not opening
                report.quotes += 1
                changed = True
            else:
                buf.append(ch)
            prev, last = ch, buf[-1]
            at += 1
        out_texts.append("".join(buf))

    if not changed:
        return para
    for m, new in sorted(zip(wts, out_texts, strict=True),
                         key=lambda pair: -pair[0].start()):
        para = (para[:m.start()] + m.group(1) + escape(new) + m.group(3)
                + para[m.end():])
    return para


def smarten_parts(parts: Parts) -> SmartenReport:
    """:func:`smarten`, over every part a reader sees. Mutates `parts`.

    `_xml.TEXT_PARTS` states the rule this exists for: an operation that
    describes the DOCUMENT is wrong if it stops at the body. `smarten`
    takes one part's XML — every other chore in this module takes the
    package — so its only caller smartened `word/document.xml` and left
    the footnotes alone. An economics manuscript keeps a large share of
    its prose in footnotes, so the phantom diffs this exists to end
    survived in exactly the part nobody re-reads.

    One report for the package, with an unbalanced paragraph labelled by
    the part it is in: "the quotes are odd somewhere" is not an
    actionable sentence when the somewhere could be four files.
    """
    total = SmartenReport()
    for name, xml in text_parts(parts):
        fixed, report = smarten(xml)
        total.apostrophes += report.apostrophes
        total.quotes += report.quotes
        total.ambiguous += report.ambiguous
        total.openings += report.openings
        where = name.removeprefix("word/").removesuffix(".xml")
        total.unbalanced += [snippet if where == "document"
                             else f"{where}: {snippet}"
                             for snippet in report.unbalanced]
        _put_back(parts, name, xml, fixed)
    return total


def smarten(xml: str) -> tuple[str, SmartenReport]:
    """Straight quotes to typographic ones, where it cannot go wrong.

    Three safe rules, nothing more:

    * ``'`` immediately after a word character becomes ``’`` — don't,
      it's, workers'. The lookback crosses run boundaries, so a
      fragmented "workers" + "' rights" still qualifies.
    * ``"`` pairs alternate ``“``/``”`` within a paragraph, and ONLY in
      paragraphs whose straight-quote count is even; an odd count means
      the pairing would be a guess, so the paragraph is left as it was
      and reported.

    * ``'`` after a space, the paragraph's start or an opening double
      quote, before a letter, and closed by a later ``'`` more than one
      character on, becomes ``‘`` — "from 'Above'", "“'A Diamond…"
      (:func:`_opens_a_quote`, measured on 500 manuscripts first).

    Any other leading ``'`` (a prime? an elision like '90s or 'n'?) is
    counted as ambiguous and left alone. Math (``m:t``), tracked
    deletions and field instructions are never touched. Quote state does
    not cross paragraphs, matching how Word's own autocorrect decides.

    Matching through the mixture (``normalize=True``) keeps working
    either way; run this once so the mixture stops generating phantom
    diffs against author files.
    """
    report = SmartenReport()
    out = PARA_RE.sub(lambda m: _smarten_para(m.group(0), report), xml)
    return out, report
