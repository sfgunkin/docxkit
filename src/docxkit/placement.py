"""Where a table sits: next to what mentions it, and whole on one page.

Two jobs that pull against each other. A table belongs beside the text that
discusses it, and it belongs entire on one sheet — and the second is decided by
a renderer, not by the XML. Nothing in a `.docx` says where a page ends.

So this module does the first in XML and hands the second to Word:

* **anchor** — the block (caption, table, its notes) moves to just after the
  paragraph that first mentions it. That is a physical reorder, and it must be
  a CLEAN edit: Word's `CompareDocuments` serialises a moved block as
  `w:moveFrom`/`w:moveTo` and emits the table TWICE, once under each, with no
  revision marking the duplicate. Measured on DSI's §6: 27 tables in, 28 out,
  and `accept` and `reject` both left 28. `tracked.build` refuses that redline
  since `4480971`, which is the check, not the workaround.
* **fit** — every row gets `w:cantSplit` and every row but the last gets
  `keepNext`, with `keepNext` on the caption too. Word then carries the whole
  block to the next sheet rather than breaking it. This is what Word is for;
  moving the block further down the file to chase a page boundary would be
  guessing at a layout only the renderer knows.
* **oversized** — a table taller than the text column cannot be kept together
  at all. It gets a page break before it, so it starts on a fresh sheet and
  splits as late as possible, and its header row is marked to repeat.

**The renderer is a callback, and optional.** Without one, the anchoring and
the keep-together properties are applied and the report says so. With one, the
result is measured: each table's caption sheet, its last sheet, whether it
split, and how far it drifted from the sheet its mention is on. Everything the
report calls a defect was seen on a rendered page.

**The paper's vocabulary stays with the paper.** «Таблица 5» and "Table 5" are
the same idea in different manuscripts, so `caption` and `mention` are patterns
the caller supplies. The defaults recognise both, and nothing here knows which
language it is reading.
"""
from __future__ import annotations

import copy
import re
from bisect import bisect_right
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from lxml import etree

from ._xml import DOCUMENT, PPR_ORDER, Parts
from .errors import PackageError

# THE exhibit definition, from one layer down: which caption owns which
# body, on either side, with the notes and hoisted bookmarks that travel
# with it. `NOTE` lived here and is re-exported; `exhibit_block` is that
# engine asked about one caption. What a MARKER is comes from there too:
# this module kept a list of its own, and the two disagreed.
from .exhibits import (
    NOTE,
    Exhibit,
    exhibits,
    is_body,
    is_end_marker,
    is_marker,
    text_of,
)

# THE caption definition, from one layer down: `crossrefs` classifies by
# the same regex and is this module's SIBLING, which the layering gate
# refuses — and rightly, since a second spelling here is the drift that
# file records having had three times.
from .find import COUNT_UNIT, caption_re

__all__ = [
    "CAPTION",
    "CAPTION_AFTER_PT",
    "GAP_PT",
    "MENTION",
    "NOTE",
    "Block",
    "FitFinding",
    "FitReport",
    "Label",
    "Landscape",
    "PackageError",
    "Placement",
    "PlacementReport",
    "audit",
    "cant_split",
    "exhibit_block",
    "keep_tail_with_notes",
    "keep_together",
    "landscape",
    "own_page",
    "place",
    "space_block",
]

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

#: a caption OPENS its paragraph — «Таблица 5. …» / "Table 5. …"
CAPTION = re.compile(
    r"^\s*(?:Таблица|Табл\.|Table|Tab\.)\s*(\d+)\s*\.", re.IGNORECASE)
#: a mention appears anywhere in prose, in any case — «в таблице 5», "Table 5"
MENTION = re.compile(r"(?:таблиц\w*|tables?)\s*(\d+)", re.IGNORECASE)

#: What carries a mention on to another number: "Tables 2 and 3",
#: "2, 3 and 4", "2-4" (the dash an en or an em dash too). See
#: :func:`_mentioned`.
_DASHES = ("\u2013", "\u2014", "-")
_MORE_RE = re.compile(
    r"(?P<join>\s*,\s*(?:(?:and|и)\s+)?|\s+(?:and|и)\s+|[\u2013\u2014-])"
    r"(?P<n>[A-Za-z]?\d+)(?!\w|[.,]\d)", re.IGNORECASE)
#: Russian case endings that are plural and never singular, and the
#: genitive plural of «таблица», which has no ending to go by
#: (escaped, because the linter reads short Cyrillic as mistyped Latin):
#: «таблицах», «таблицам» and its soft twin, «таблицами»
_PLURAL_ENDINGS = ("\u0430\u0445", "\u0430\u043c", "\u044f\u043c",
                   "\u0430\u043c\u0438")
_PLURAL_WORDS = frozenset({"таблиц"})
#: the word before a plural label that makes the tables ANOTHER series:
#: "Appendix Tables 1 and 2" are not the paper's Tables 1 and 2
_OTHER_SERIES = frozenset({
    "appendix", "annex", "supplementary", "supplemental", "online",
    "приложения", "приложении"})
_WORD_BEFORE_RE = re.compile(r"(\w+)\s+$")
#: a page reference later in the clause a list stands in: "pp. 12-14",
#: "p. 12", "pp 12" (the Russian is escaped, as above)
_PAGES_RE = re.compile(
    r"[^.;!?]*?(?<!\w)(?:pp\.?|p\.|\u0441\u0442\u0440\.|\u0441\.)\s*\d",
    re.IGNORECASE)
#: a unit directly after a number: the number is a count
_COUNTED_RE = re.compile(COUNT_UNIT, re.IGNORECASE)
#: a range longer than this is a typing slip or a pair of page numbers
_RANGE_MAX = 30
#: the gap below a table block, in points — after the last note, or before the
#: paragraph that resumes when the table has no note
GAP_PT = 8.0
#: the gap below a caption, in points
CAPTION_AFTER_PT = 2.0

_PPR_RANK = {name: i for i, name in enumerate(PPR_ORDER)}

#: `CT_TrPrBase`'s children, and the three `CT_TrPr` appends after them.
#:
#: The base is an unbounded CHOICE, so the order among its own children is
#: free; what the extension fixes is that `w:ins`, `w:del` and
#: `w:trPrChange` follow every one of them. This module wrote the revision
#: mark FIRST — `['ins', 'cantSplit']` on every row it marked — which is
#: that sequence backwards.
#:
#: Word repairs it rather than refusing it, which is why no gate here ever
#: said anything: measured through Word automation on 2026-09-16, a row
#: written `['ins', 'cantSplit']` still reads as a tracked insertion
#: (`Revisions.Count` 1), still honours `cantSplit`
#: (`AllowBreakAcrossPages` false), and comes back out of Word as
#: `['cantSplit', 'ins']`. A repair performed by one consumer is not a
#: licence to emit the file: it happens only once Word has opened and
#: saved it, and every other reader of the package sees the invalid order.
#:
#: The home for this is beside `_xml.PPR_ORDER`, with the order tables the
#: other writers share. It is here because this is the only module in the
#: package that writes a `w:trPr` child today — and PRIVATE because of
#: that: published from `placement`, the name would have to be WITHDRAWN
#: from the public surface when it moves, which breaks a caller where an
#: internal rename does not.
_TRPR_ORDER = (
    "cnfStyle", "divId", "gridBefore", "gridAfter", "wBefore", "wAfter",
    "cantSplit", "trHeight", "tblHeader", "tblCellSpacing", "jc", "hidden",
    "ins", "del", "trPrChange",
)
_TRPR_RANK = {name: i for i, name in enumerate(_TRPR_ORDER)}

#: which schema order governs the children of a properties element
_RANKS = {"pPr": _PPR_RANK, "trPr": _TRPR_RANK}


def _twips(pt: float) -> str:
    """Word measures paragraph spacing in twentieths of a point."""
    return str(round(pt * 20))


#: An exhibit's number as its caption gives it: an int when the caption
#: pattern captured digits, the captured text otherwise ("A1").
type Label = int | str


def _label(captured: str) -> Label:
    """The key a caption's captured number files its block under.

    `_blocks` used ``int(m.group(1))``. An appendix numbers its tables
    A1, A2, … and the only pattern that can audit them captures the
    letter — ``(A?\\d+)`` raised ``ValueError`` out of `audit` before a
    table was read (LI7, 2026-12-13), and capturing the digits alone
    filed "Table 1" and "Table A1" both under 1, the second silently
    replacing the first.

    Digits stay an INT, which is every caller written before a letter
    was possible: ``only=[2]``, ``p.number == 2``. `isdecimal` is exactly
    what `int` accepts, so nothing that parsed before stops parsing.
    """
    return int(captured) if captured.isdecimal() else captured


def _label_order(label: Label) -> tuple[bool, tuple[int | str, ...]]:
    """Numbers first and by value, then lettered labels by their digits.

    The report was ``sorted`` by an int key; with "A1" beside 1 that
    raises ``TypeError``. 2 before 10, as before, and A2 before A10 for
    the same reason — a plain string sort puts both the other way. The
    split alternates text and digits from a text chunk, so two keys
    compare position for position like with like.
    """
    if isinstance(label, int):
        return False, (label,)
    chunks = re.split(r"(\d+)", label)
    return True, tuple(int(c) if i % 2 else c.casefold()
                       for i, c in enumerate(chunks))


@dataclass
class Placement:
    """What happened to one table, and what the render said about it."""
    number: Label
    caption: str
    anchor_text: str = ""
    moved: bool = False
    kept_together: bool = False
    spaced: bool = False
    own_page: bool = False
    caption_sheet: int | None = None
    last_sheet: int | None = None
    mention_sheet: int | None = None

    @property
    def split(self) -> bool:
        return (self.caption_sheet is not None and self.last_sheet is not None
                and self.last_sheet != self.caption_sheet)

    @property
    def unmeasured(self) -> bool:
        """The caption was found on the page and the table's end was not.

        A third state, because `split` has only two and a `None`
        `last_sheet` falls into the wrong one: not split, therefore
        whole, therefore no escalation to `own_page` — and `rendered`
        stays True, which is the report's own claim that the fit WAS
        measured. The check watched a proxy and the proxy agreed.
        """
        return self.caption_sheet is not None and self.last_sheet is None

    @property
    def drift(self) -> int | None:
        """Sheets between the mention and the table. None if not rendered."""
        if self.mention_sheet is None or self.caption_sheet is None:
            return None
        return self.caption_sheet - self.mention_sheet


@dataclass
class PlacementReport:
    placements: list[Placement] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    rendered: bool = False

    def format(self) -> str:
        n = self.placements
        head = (f"{len(n)} table(s): {sum(p.moved for p in n)} moved, "
                f"{sum(p.kept_together for p in n)} kept together, "
                f"{sum(p.spaced for p in n)} spaced, "
                f"{sum(p.own_page for p in n)} given their own page")
        lines = [head]
        if not self.rendered:
            # ...and the PROBLEMS either way. They used to be printed
            # only under a render, and half of them cannot come from
            # one: a table nothing mentions, a block that carries a
            # section break and a move that would cross a boundary are
            # all decided in the XML. A caller that printed this report
            # without a renderer was told the fit was unverified and
            # nothing else.
            lines.append("  not rendered — fit is unverified")
        else:
            for p in self.placements:
                where = (f"sheet {p.caption_sheet}" if p.caption_sheet
                         else "not found")
                state = ("split" if p.split else
                         "END NOT FOUND" if p.unmeasured else "whole")
                drift = "" if p.drift is None else f", drift {p.drift:+d}"
                lines.append(f"  table {p.number}: {where}, {state}{drift}")
        return "\n".join(lines + [f"  ! {x}" for x in self.problems])


def _body(parts: Parts) -> etree._Element:
    if DOCUMENT not in parts:
        raise PackageError("no word/document.xml in these parts")
    root = etree.fromstring(parts[DOCUMENT])
    body = root.find(W + "body")
    if body is None:
        raise PackageError("word/document.xml has no w:body")
    return body


def _text(el: etree._Element) -> str:
    return "".join(t.text or "" for t in el.iter(W + "t"))


def _row_text(row: etree._Element) -> str:
    """A table row as the PAGE reads it: cells separated.

    `_text` joins every `w:t` under an element with nothing between
    them, which is right for a paragraph and wrong across cells. A row
    of three came out
    `'Social connectednessNussbaum's Affiliati'` while the render — where
    those are separate table cells — reads
    `'Social connectedness Nussbaum's Affiliat'`. `_sheet_of` collapses
    runs of whitespace on both sides but cannot insert a separator that
    is not there, so the needle never matched and `last_sheet` came back
    None on every table with columns.

    A single-column table has no cell boundary to lose, which is why the
    render path looked like it worked: boxes measured, and every real
    paper table skipped the measurement in silence.

    Matching has been whitespace-free since `_flat`, so the separator no
    longer decides whether a row is found. It still decides where the
    forty-character probe is cut.
    """
    return " ".join(_text(tc) for tc in row.findall(W + "tc"))


# MARKERS — body children that carry no content of their own — are
# `exhibits.is_marker`, and the ones that CLOSE something
# `exhibits.is_end_marker`. This module had its own list of ten tags,
# written when a `bookmarkEnd` between a caption and its table hid the
# exhibit (1 placement to 0, `audit` tables 1 to 0, while the exhibit list
# still named the caption). The list fixed the ten and left the rest: a
# body-level `w:proofErr` did the same thing again, and `_next_content`
# stopped at one and took it for what keeps two tables apart.


def _closes_inside(kids: list[etree._Element], start: int, at: int) -> bool:
    """Is `kids[at]` an end marker whose start lies inside the block?

    `exhibits._paired_end`, which this deliberately agrees with. An end
    marker under a block is the block's own only when what it closes
    opened inside it; one closing a bookmark from further up the document
    stays where it is, because moving it would put the end before the
    start — the inversion the leading walk below exists to prevent, in
    the other direction.
    """
    el = kids[at]
    if not is_end_marker(el):
        return False
    ident = el.get(W + "id")
    if ident is None:
        return False
    opener = el.tag.replace("End", "Start")
    return any(node.get(W + "id") == ident
               for e in kids[start:at] for node in e.iter(opener))


def _blocks(body: etree._Element, caption: re.Pattern[str],
            note: re.Pattern[str] = NOTE
            ) -> dict[Label, list[etree._Element]]:
    """Каждый table's block: its caption, the table, and any notes under it.

    Keyed by the caption's captured number as a :data:`Label` — "A1" is
    not 1 (:func:`_label`).

    A caption sits ABOVE its table, and a note BELOW — get that backwards
    and every table moves with the wrong words. The block ends at the
    first paragraph that is neither a note nor empty.

    MARKERS ARE TRANSPARENT, on both sides: they carry nothing, and a walk
    that stops at one loses the exhibit under it (between the caption and
    the table) or the notes under it (below the table). They travel with
    the block, since an element standing inside an exhibit's span is that
    exhibit's — except an end marker closing something from outside the
    block, which stays put: under the table it ends the walk, and in
    front of the caption it is not taken.

    TWO BLOCKS NEVER SHARE AN ELEMENT, as two `exhibits` spans never do.
    Both roads to one element in two blocks ran through where exhibits
    MEET: an end marker there, closing the upper exhibit's bookmark, and
    a caption a caller's `note` pattern also matches.
    """
    kids = list(body)
    out: dict[Label, list[etree._Element]] = {}
    for i, el in enumerate(kids):
        if el.tag != W + "p":
            continue
        m = caption.match(_text(el))
        if not m:
            continue
        j = i + 1
        while j < len(kids) and (is_marker(kids[j])
                                 or (kids[j].tag == W + "p"
                                     and not _text(kids[j]).strip())):
            j += 1
        if j >= len(kids) or kids[j].tag != W + "tbl":
            continue                      # a caption with no table under it
        # WORD HOISTS A TABLE'S BOOKMARK TO BODY LEVEL, immediately before
        # the caption: the bookmarkStart naming the table is a sibling
        # of the paragraph, not a child of it. Leaving it behind while the
        # caption moves inverts the bookmark: on DSI all twelve came back
        # with END BEFORE START, and `citations.audit_links` reported no
        # issue, because it checks that a bookmark is PAIRED and that links
        # resolve, not that it opens before it closes.
        #
        # The walk is `exhibits._leading`: back over every marker, then
        # forward past the END markers at the front of that run. One of
        # those closes something opened EARLIER — where two exhibits meet,
        # the bookmark around the one above, whose note walk takes it. It
        # was taken here too, by a walk that took any bookmarkStart or
        # bookmarkEnd, so both blocks held it and it went wherever the last
        # move put it: END BEFORE START again when only this block moved,
        # and when both did, a block whose first element stood behind the
        # other block, measured out of order and lost.
        head = i
        while head > 0 and is_marker(kids[head - 1]):
            head -= 1
        while head < i and is_end_marker(kids[head]):
            head += 1
        block = kids[head:j + 1]
        k = j + 1
        # A BODY is never absorbed, whatever it looks like: an image is a
        # paragraph with no text, and without this clause the next
        # figure's picture travelled with the table's notes.
        while k < len(kids):
            under = kids[k]
            if is_marker(under):
                # one the block closes goes with it; one that closes
                # something further up, or opens something for what comes
                # next, stays — and what follows it is no longer the
                # block's either
                if not _closes_inside(kids, head, k):
                    break
            elif under.tag != W + "p" or is_body(under):
                break
            else:
                txt = _text(under).strip()
                # a CAPTION is never a note, whatever `note` matches: the
                # next block begins with it (`exhibits` reads a caption
                # first, and a note only after)
                if txt and (caption.match(txt) or not note.match(txt)):
                    break
            block.append(under)
            k += 1
        out[_label(m.group(1))] = block
    return out


@dataclass(frozen=True)
class Block:
    """One exhibit's elements, and what moving them would cost.

    The elements are what :func:`keep_together`, :func:`own_page` and
    :func:`space_block` already take, so a caller that has one of these
    can hand `block.elements` straight to them.

    The three flags are the traps a hand-rolled span walked into on AFI
    (2026-08-19, four figures to the appendix). None of them is
    reachable by reading the words: every word survived that move, the
    caption inventory balanced, the text diff was clean and a 560-check
    verifier passed, while two landscape orientations and eight footer
    parts were gone.
    """

    caption: str
    elements: list[etree._Element]
    #: The block ENDS a section — its last paragraph carries `w:sectPr`.
    #: For AFI's wide by-country panels that section is the landscape
    #: one, and the paragraph holding it looks empty.
    ends_a_section: bool
    #: This block gets its own page only because the block BEFORE it
    #: ends a section. Move it somewhere with nothing in front and it
    #: shares a page with whatever it lands under.
    shares_a_page: bool
    #: It is the last content in the body. Moving it leaves the
    #: body-level `sectPr` governing nothing, which renders as a blank
    #: page — the last block's geometry has to be promoted into it.
    last_in_body: bool


def _caption_re() -> re.Pattern[str]:
    """THE caption definition, borrowed rather than copied.

    `CAPTION` above knows Table and Таблица because `place` moves
    tables; an exhibit is also a figure, and the numbers run "A2" and
    "1-A". `crossrefs.caption_re` is the definition every other module
    classifies by, and a second spelling here is the drift that file's
    docstring records having had three times.
    """
    return caption_re()


def _ends_section(el: etree._Element) -> bool:
    return el.tag == W + "p" and el.find(f"{W}pPr/{W}sectPr") is not None


def _exhibit_at(body: etree._Element, kids: list[etree._Element],
                caption: str, note: re.Pattern[str]) -> Exhibit:
    """The ONE exhibit whose caption paragraph contains `caption`.

    Read through `exhibits.text_of`, the reading the engine below
    classifies by: a caption set `Table 2.<tab>Every group` is
    `Table 2.Every group` to this module's `_text`, which `caption_re`
    refuses, so the block was refused for an exhibit `exhibits` finds
    (review, 2026-12-20). Whitespace is compared collapsed, so the
    caller may write the tab as the space the page shows.
    """
    want = " ".join(caption.split())
    heads = [i for i, el in enumerate(kids)
             if el.tag == W + "p"
             and want in " ".join(text_of(el).split())
             and _caption_re().match(text_of(el).strip())]
    if not heads:
        raise PackageError(
            f"no caption paragraph containing {caption!r} — a caption "
            f"OPENS its paragraph, so a mention of it in prose is not one")
    if len(heads) > 1:
        raise PackageError(
            f"{len(heads)} caption paragraphs contain {caption!r}; say "
            f"which by passing more of it")
    found = next((x for x in exhibits(body, note=note)
                  if x.caption_at == heads[0]), None)
    if found is None or found.body_at is None:
        raise PackageError(
            f"caption {caption!r} has no table or image beside it — this "
            f"returns an exhibit's span, and there is no exhibit here")
    return found


def exhibit_block(parts: Parts, caption: str, *,
                  note: re.Pattern[str] = NOTE) -> Block:
    """The full span of one exhibit, INCLUDING a trailing section break.

    `placement.place` has understood a TABLE's block since it was
    written — caption above, notes below, hoisted bookmarks in front —
    and every paper moving a FIGURE hand-rolled the span again. The span
    is easy to get wrong in a way no text gate sees, and was: a figure
    here is caption, image, source, and one more paragraph that looks
    empty and carries the section break.

    So the rule is the table rule, generalised by one clause: the
    exhibit's body is a `w:tbl` OR a paragraph holding a drawing, and
    everything after it that is a note or carries no text belongs to the
    block — which is what makes the section-break paragraph part of it
    rather than a spacer to leave behind.

    The walk itself is `exhibits.exhibits`, since 2026-09-11, which is
    what lets a figure captioned UNDERNEATH its image (Aging_Well,
    Parental_style) have a span at all; this asks it about one caption
    and keeps the refusals a caller can act on.

    Read-only. It answers what the span IS and what moving it would
    cost; the caller moves it, because where an exhibit belongs is not
    a question this can be asked.
    """
    body = _body(parts)
    kids = list(body)
    found = _exhibit_at(body, kids, caption, note)
    i = found.caption_at
    head, block = found.start, list(found.elements)

    content = [el for el in kids if el.tag in (W + "p", W + "tbl")]
    before = kids[head - 1] if head else None
    return Block(
        caption=found.caption[:70],
        elements=block,
        ends_a_section=any(_ends_section(el) for el in block),
        shares_a_page=(before is not None and _ends_section(before)
                       and kids[i].find(f"{W}pPr/{W}pageBreakBefore") is None),
        last_in_body=bool(content) and content[-1] is block[-1])


def _caption_of(block: list[etree._Element]) -> str:
    """The block may open with the markers Word hoisted in front of it;
    the caption is the first paragraph in it."""
    for el in block:
        if el.tag == W + "p":  # the caption, past any leading marker
            return _text(el).strip()[:70]
    return ""


def _anchor(body: etree._Element, number: Label, owned: set[int],
            mention: re.Pattern[str]) -> etree._Element | None:
    """The first paragraph of PROSE that mentions this table.

    `owned` holds every element of every block, not just this table's own.
    A caption is not prose and neither is a note: «Таблица 2. Продолжение
    таблицы 1» mentions table 1 by the letter of the pattern, and reading
    it as the sentence that introduces table 1 does two things at once —
    it anchors the table on a caption belonging to another exhibit, and it
    lands this block INSIDE that exhibit, between its caption and its own
    table. Measured on 2026-09-16: `moved` True, `problems` empty, and
    `audit` then saw one table where the manuscript had two, because the
    two tables ended up against each other (see `_would_join_tables`).

    A table whose only mention is inside another exhibit is now reported
    as one nothing mentions and left where it is, which is the truth and
    is visible.
    """
    for el in body:
        if el.tag != W + "p" or id(el) in owned:
            continue
        text = _text(el)
        for m in mention.finditer(text):
            if number in _mentioned(text, m):
                return el
    return None


def _plural(label: str) -> bool:
    """Does `label` — the built-in pattern's own label word, as a
    mention wrote it — name MORE THAN ONE table?

    "Tables", and in Russian the cases that are plural and nothing
    else: «в таблицах», «по таблицам», «из таблиц». «Таблицы» is left
    out on purpose: it is the nominative plural and the genitive
    singular alike («данные таблицы 2 и 3 процента выборки»), and a
    list missed costs less than a table under the wrong paragraph.

    Asked of the LABEL and never of "the last word before the digits",
    which under a caller's pattern is anything: the "S" of "Table S1",
    the "nos" of "Table nos 1" (second review of the fixes, 2026-12-20).
    """
    label = label.casefold()
    return (label == "tables" or label.endswith(_PLURAL_ENDINGS)
            or label in _PLURAL_WORDS)


def _mentioned(text: str, m: re.Match[str]) -> list[Label]:
    """Every table the mention `m` names: its own number, and the rest
    of a list or range that number opens.

    A pattern captures the number after the label and nothing more, so
    in "Tables 2 and 3 report the main results" Table 3 was not
    mentioned, and it went to stand under whichever later paragraph
    said "Table 3" on its own (review, 2026-12-20).

    Read narrowly, because a number that is NOT a member puts a table
    under the wrong paragraph and nothing reports it:

    * only a PLURAL label opens a list (:func:`_plural`). After a
      singular one the next number is the sentence's own: "12 percent
      in Table 1 and 2 percent elsewhere", "See Table 1 and 3 other
      sources", "Table 1-2 percent is the gap" each put Table 2 or 3
      under the wrong paragraph (review of the fix, 2026-12-20);
    * a number followed by a unit is a count and ends the list
      (`find.COUNT_UNIT`): "Tables 1 and 2, 3 percent of households";
    * `and` / `и` joins: "2 and 3", "2, 3, and 4";
    * a TIGHT dash is a range, upward and short — "2-4" is 2, 3 and 4,
      while "Table 2 - 3 percent" is a clause;
    * a bare comma joins only when the list goes on to one of those.
      "In Table 2, 3 percent of households" is a count, and so, to this
      reading, is the last number of "Tables 2, 3."

    Numbers are read as the caption reads them (:func:`_label`), or
    "A1" never meets the sentence that introduces it.

    All of that is the BUILT-IN pattern's reading (`MENTION`), whose
    label word this knows. A caller's own pattern says what a mention
    is, and each of its matches is one mention and nothing more, as it
    was before lists were read.

    The English plural is in `MENTION` only so that a list can be
    read: "tables 2" with no list after it is the verb ("the room
    tables 2 groups"), matched nothing before, and is no mention.

    And a list is read only of the paper's OWN tables (:func:`_others`).
    Where it is not read the outcome is the one from before lists were
    read: no mention after the English plural, the first number after
    a Russian one. The singular reading is untouched by all of this.
    """
    out = [_label(m.group(1))]
    if m.re is not MENTION:
        return out
    label = text[m.start():m.start(1)].strip()
    if not _plural(label):
        return out
    if not _others(text, m):
        out = _listed(text, m, out)
    return [] if len(out) == 1 and label.isascii() else out


def _others(text: str, m: re.Match[str]) -> bool:
    """Is the plural mention `m` of tables that are not the paper's?

    A list read here pulls the paper's own Tables 1 and 2 up to a
    sentence about somebody else's, and nothing reports it (third
    review of the fixes, 2026-12-20). Three signs:

    * the label does not start a word — "Timetables 1 and 2", "the
      vegetables 2 and 3 groups";
    * the word before it names another series (`_OTHER_SERIES`);
    * a page reference follows in the same clause — "Tables 1 and 2,
      pp. 12-14", "Tables 1 and 2 (pp. 12-14)" — which is how another
      work's tables are cited.
    """
    before = text[:m.start()]
    if before[-1:].isalnum() or before[-1:] == "_":
        return True
    word = _WORD_BEFORE_RE.search(before)
    if word is not None and word.group(1).casefold() in _OTHER_SERIES:
        return True
    return _PAGES_RE.match(text, m.end(1)) is not None


def _listed(text: str, m: re.Match[str], out: list[Label]) -> list[Label]:
    """`out`, the mention's own number, and the members after it."""
    waiting: list[Label] = []       # after a bare comma: members if it goes on
    pos = m.end(1)
    while (more := _MORE_RE.match(text, pos)) is not None:
        if _COUNTED_RE.match(text, more.end()):
            break
        join, n = more.group("join").strip(), _label(more.group("n"))
        if join == ",":
            waiting.append(n)
        else:
            if join in _DASHES:
                lo = (waiting or out)[-1]
                if not (isinstance(lo, int) and isinstance(n, int)
                        and lo < n <= lo + _RANGE_MAX):
                    break
                waiting.extend(range(lo + 1, n))
            out += [*waiting, n]
            waiting = []
        pos = more.end()
    return out


def _landing(anchor: etree._Element, number: Label,
             blocks: Mapping[Label, list[etree._Element]],
             anchor_of: Callable[[Label], etree._Element | None],
             ) -> etree._Element:
    """The element this block goes AFTER: its anchor, or the last element
    of the blocks standing there that the same paragraph introduces.

    Two tables first mentioned in one paragraph were each inserted
    directly after it, in number order, so the second pushed the first
    down: anchor, Table 2, Table 1, with no problem reported — and a
    second run moved both again, two moves that cancelled (review,
    2026-12-20). A block standing straight after the landing point is
    stepped over when it is one of THIS anchor's and comes before this
    one in the numbering, whether this call put it there or an earlier
    one did. A table that only happens to stand there, introduced
    somewhere else, holds no place.
    """
    at = anchor
    mine = _label_order(number)
    while True:
        nxt = at.getnext()
        ahead = next((b for n, b in blocks.items()
                      if b[0] is nxt and _label_order(n) < mine
                      and anchor_of(n) is anchor), None)
        if ahead is None:
            return at
        at = ahead[-1]


def _ppr(el: etree._Element) -> etree._Element:
    ppr = el.find(W + "pPr")
    if ppr is None:
        ppr = etree.Element(W + "pPr")
        el.insert(0, ppr)                 # CT_P opens with its properties
    return ppr


def _trpr(row: etree._Element) -> etree._Element:
    """The row's properties, created where CT_Row puts them.

    CT_Row is a SEQUENCE — `w:tblPrEx?`, then `w:trPr?`, then the cells —
    and index 0 is right only for a row that carries no exceptions. Word
    writes a `w:tblPrEx` on every row whose borders, width or margins
    differ from the table's, which is what a converted or hand-edited
    table is full of, and a `w:trPr` in front of one is the order the
    schema does not allow.

    Word repairs it on open rather than refusing it, exactly as it
    repairs a row-mark written before `cantSplit` (measured 2026-09-16,
    `_TRPR_ORDER` above): the repair happens once Word has opened and
    saved the file, and every other reader of the package sees the
    invalid order until then. `_table_layout.house` writes the same
    element as a string and now makes the same choice.
    """
    trpr = row.find(W + "trPr")
    if trpr is None:
        trpr = etree.Element(W + "trPr")
        prex = row.find(W + "tblPrEx")
        if prex is None:
            row.insert(0, trpr)
        else:
            prex.addnext(trpr)
    return trpr


def _in_order(props: etree._Element, tag: str) -> etree._Element:
    """Find or create a properties child, where its schema puts it.

    The rank table is `_xml.PPR_ORDER` for a `w:pPr`, shared with the four
    other writers that need it, so this is not a fifth private copy of the
    schema's order — only the lxml insertion, which those do on strings — and
    `_TRPR_ORDER` for a `w:trPr`.

    Inserting at index 0 (which this did) is right for `pStyle` and wrong for
    everything else: it puts `keepNext` AHEAD of a `pStyle` that is already
    there. `lint` did not catch it, because its CT_PPr check asks only that
    nothing which must precede `w:rPr` follows it.

    ONE rank table was as wrong for a `w:trPr` as index 0 was for a `w:pPr`,
    and silently: `cantSplit`, `tblHeader`, `ins`, `del` and `trPrChange` are
    none of them in `PPR_ORDER`, so every one of them ranked last, no
    sibling ever sorted above another, and the new property was appended —
    behind the `w:ins` or `w:del` marking a tracked row. Which is the one
    order `CT_TrPr` does not allow.

    **A child is not always a property.** An XML comment a converter left
    inside the properties is a child like any other, its `.tag` is the
    factory that makes one, and `etree.QName` refuses that with
    `ValueError: Invalid input tag` — out of `place`, `keep_together`,
    `space_block` and `own_page` alike, before anything was reported. It
    has no rank, so it is stepped over: the new property goes in front of
    the first PROPERTY that outranks it, wherever the comment stands. The
    test is fused positive rather than a `continue` on the negative, for
    the reason `revisions` gives: lxml-stubs types `.tag` as `str`, and
    mypy's `warn_unreachable` refuses the branch.
    """
    node = props.find(W + tag)
    if node is not None:
        return node
    node = etree.Element(W + tag)
    rank_of = _RANKS.get(etree.QName(props).localname, _PPR_RANK)
    last = len(rank_of)
    rank = rank_of.get(tag, last)
    for sib in props:
        if (isinstance(sib.tag, str)
                and rank_of.get(etree.QName(sib).localname, last) > rank):
            sib.addprevious(node)
            return node
    props.append(node)
    return node


#: The CT_OnOff values that switch a present property OFF — what `_has`
#: reads and `_flag` writes, so the two cannot disagree about one element.
_OFF = ("false", "0", "off")


def _flag(parent: etree._Element, tag: str, on: bool = True) -> None:
    """Set or clear a boolean property, in the one place Word accepts it.

    ``<w:cantSplit w:val="false"/>`` is the property switched OFF, and
    setting it ON used to find the element, see it present, and leave
    it: `keep_together` then reported the row kept while `audit` — which
    reads the value (`_has`) — still called it "row may split". Turning
    it on drops the value, which is the empty form Word writes.
    """
    node = parent.find(W + tag)
    if on and node is None:
        _in_order(parent, tag)
    elif on and node is not None and node.get(W + "val") in _OFF:
        del node.attrib[W + "val"]
    elif not on and node is not None:
        parent.remove(node)


def _keep_next(para: etree._Element, on: bool) -> None:
    """`keepNext` on one paragraph. Switching it OFF never makes the
    `w:pPr` it would be cleared from: `_ppr` creates what it is asked
    for, so every last-row paragraph and every note that had no
    properties came out with an empty `<w:pPr/>` (review, 2026-12-20)."""
    ppr = _ppr(para) if on else para.find(W + "pPr")
    if ppr is not None:
        _flag(ppr, "keepNext", on)


def keep_together(block: list[etree._Element], *, on: bool = True) -> None:
    """Make Word carry the whole block to the next sheet rather than break it.

    `cantSplit` stops a ROW straddling a page; `keepNext` binds each row
    to the one after and the caption to the table. Both are needed:
    without cantSplit a tall row still breaks, and without keepNext the
    table breaks between rows. The LAST row must not keep with next, or
    Word drags whatever follows the table onto the table's page.
    """
    # The note after the table must not keep with what follows it — but
    # ONLY a paragraph that comes AFTER the table. Walking back from the end
    # and freeing the first paragraph found unbinds the CAPTION from its own
    # table whenever the table has no note, because then the caption is the
    # last paragraph in the block. Stopping at the table is what tells the
    # two cases apart. Found before anything is written, so that it is
    # never bound and then freed, which left an empty `w:pPr` behind.
    free = None
    for el in reversed(block):
        if el.tag == W + "tbl":
            break
        if el.tag == W + "p":
            free = el
            break
    for el in block:
        if el.tag == W + "p":
            _keep_next(el, on and el is not free)
    for tbl in (e for e in block if e.tag == W + "tbl"):  # bind every row
        rows = tbl.findall(W + "tr")
        for n, row in enumerate(rows):
            trpr = _trpr(row) if on else row.find(W + "trPr")
            if trpr is not None:
                _flag(trpr, "cantSplit", on)
            last = n == len(rows) - 1
            for para in row.iter(W + "p"):
                _keep_next(para, on and not last)


def cant_split(tbl: etree._Element, *, on: bool = True) -> int:
    """`w:cantSplit` on every row of `tbl`, and no other property.

    Stops a row breaking ACROSS a sheet, mid-row. Of the three writers
    that set it before this, none could be asked for it alone (LI7 G-X6,
    2026-12-13, which reached into this module's private writers):
    `tables.house` sets it with the house face and width, which restyles
    a table the author typeset; `tables.keep_together` never sets it;
    :func:`keep_together` sets it with `keepNext` on the whole block,
    which is wrong for a table longer than a sheet.

    The table's OWN rows: a nested table's rows are not its rows.
    Switching it off leaves a row that has no `w:trPr` without one —
    properties created only to remove nothing from them are a byte
    change no edit asked for.

    Returns the rows changed, so a second call returns 0.
    """
    if tbl.tag != W + "tbl":
        raise PackageError(
            f"cant_split takes a w:tbl, not a w:{etree.QName(tbl).localname}")
    changed = 0
    for row in tbl.findall(W + "tr"):
        trpr = row.find(W + "trPr")
        if _has(trpr, "cantSplit") == on:
            continue
        _flag(trpr if trpr is not None else _trpr(row), "cantSplit", on)
        changed += 1
    return changed


def keep_tail_with_notes(block: list[etree._Element], *,
                         rows: int = 2) -> None:
    """Bind a long table's LAST `rows` rows to the notes under it.

    :func:`keep_together` binds the whole block, which is right for a
    table that fits on a sheet. A table longer than a sheet breaks where
    Word must break it, and when that falls after the last row its notes
    stand alone at the top of the next sheet — LI7's Table A2 (75 rows,
    three sheets) and Table A8, 2026-12-13. The repair binds only the
    tail: the last rows carry the notes over with them.

    So `keepNext` goes on every paragraph of the last `rows` rows — the
    LAST row included, because that one binds the table to its first
    note — and on every paragraph under the table but the last, which
    must not drag the prose after the block along. Rows above the tail
    are left as they are: a header row the author keeps with the first
    body row is theirs. ``keep_together(block, on=False)`` clears a
    whole-table binding first, if one was written.

    `cantSplit` is :func:`cant_split`'s. A tail row that breaks inside
    itself still parts from the notes, so the repair is both calls; each
    writes its own property and nothing else.

    `block` is what :func:`keep_together` takes — `exhibit_block(...)
    .elements` or a slice of the body. Refused without a table, and
    without a paragraph of text under it: the last row would then bind
    to the next paragraph of PROSE, the one thing `keep_together`'s
    last-row rule exists to prevent. `rows` past the table's length binds
    every row.
    """
    if rows < 1:
        raise ValueError(f"rows must be at least 1, not {rows}")
    at = next((i for i, el in enumerate(block) if el.tag == W + "tbl"), None)
    if at is None:
        raise PackageError("keep_tail_with_notes: this block holds no table")
    under = [el for el in block[at + 1:] if el.tag == W + "p"]
    if not any(_text(p).strip() for p in under):
        raise PackageError(
            "keep_tail_with_notes: nothing in this block stands under the "
            "table — binding its last row would bind it to the prose that "
            "follows; use keep_together for a table without notes")
    for row in block[at].findall(W + "tr")[-rows:]:
        for para in row.iter(W + "p"):
            _flag(_ppr(para), "keepNext")
    for para in under[:-1]:
        _flag(_ppr(para), "keepNext")
    last = under[-1].find(W + "pPr")
    if last is not None:          # nothing to clear on one with no pPr
        _flag(last, "keepNext", False)


def _section_ends(body: etree._Element) -> list[int]:
    """Body-child indices of the paragraphs that END a section."""
    return [i for i, el in enumerate(body)
            if el.tag == W + "p" and el.find(W + "pPr/" + W + "sectPr")
            is not None]


def _section_of(ends: list[int], index: int) -> int:
    """Which section a body child belongs to.

    A paragraph's `pPr/sectPr` describes the section that ENDS at it, so a
    child belongs to the first section whose end is at or after it.
    """
    for n, end in enumerate(ends):
        if index <= end:
            return n
    return len(ends)


def _next_content(el: etree._Element) -> etree._Element | None:
    """The next sibling that carries content: past every marker.

    NOT simply `getnext()`. Word hoists a table's bookmark to body level, so
    the element after a block is very often the NEXT table's `bookmarkStart`
    rather than its caption — and a rule that only looks at `w:p` then does
    nothing at all, silently. DSI's таблица 11 is followed by таблица 7's
    hoisted bookmark, and that is exactly how its caption kept the 8 pt
    before-spacing this function exists to zero.

    Every marker, not the two halves of a bookmark alone: a reviewer's
    `commentRangeEnd`, a converter's XML comment and Word's spelling marks
    sit in the same place and carry as little.
    """
    nxt = el.getnext()
    while nxt is not None and is_marker(nxt):
        nxt = nxt.getnext()
    return nxt


def _paragraph_or_table(el: etree._Element | None, *,
                        backwards: bool = False) -> etree._Element | None:
    """`el`, or the nearest sibling past it, that is a `w:p` or a `w:tbl`.

    The neighbour that decides whether two tables JOIN, which is not
    `_next_content`'s: see `_would_join_tables`. Everything else is stepped
    over, because only a paragraph was seen to keep two tables apart.
    """
    while el is not None and el.tag not in (W + "p", W + "tbl"):
        el = el.getprevious() if backwards else el.getnext()
    return el


def _would_join_tables(block: list[etree._Element],
                       anchor: etree._Element) -> str | None:
    """Would this move leave one `w:tbl` directly against another?

    **WORD READS TWO ADJACENT TABLES AS ONE**, and that is why this
    refuses rather than reports. Measured through Word automation on
    2026-09-16: two `w:tbl` of two rows each, written with nothing
    between them, open as `Tables.Count` 1 — a single table of four rows
    — and Word writes the package back holding one `w:tbl`. The second
    exhibit is not misplaced, it is GONE, with its caption still in the
    text naming it. A marker between them does not save it: a
    `bookmarkEnd`, a `commentRangeEnd` and an XML comment each merged
    too, and only a PARAGRAPH between kept the two apart.

    **So the neighbours compared are the nearest paragraph or table**,
    and everything between is stepped over. They were `_next_content`'s,
    which stepped over this module's own list of ten marker tags and
    stopped at anything else — so a body-level `w:proofErr` or an element
    in an extension namespace passed for a separator, and the move set
    the table against another with only that between them. A content
    control or a `w:customXml` is stepped over as well: it was not
    measured, and refusing is the side that loses nothing.

    Two ways a move does it: the block LANDS against the table that
    follows its mention, or the hole it leaves closes a table above the
    block onto a table below it.
    """
    tail = next((e for e in reversed(block) if not is_marker(e)), None)
    landing = _paragraph_or_table(anchor.getnext())
    if (tail is not None and tail.tag == W + "tbl"
            and landing is not None and landing.tag == W + "tbl"):
        return ("the paragraph that mentions it is followed by a table, so "
                "the move would set this table against that one")
    before = _paragraph_or_table(block[0].getprevious(), backwards=True)
    after = _paragraph_or_table(block[-1].getnext())
    if (before is not None and before.tag == W + "tbl"
            and after is not None and after.tag == W + "tbl"):
        return ("a table stands above this block and another below it, so "
                "moving it away would set those two against each other")
    return None


def space_block(block: list[etree._Element],
                following: etree._Element | None, *,
                gap_pt: float = GAP_PT,
                caption_after_pt: float = CAPTION_AFTER_PT) -> None:
    """The two gaps a table block owns: under its caption, and under itself.

    * **the caption** is single-spaced with `caption_after_pt` under it, so
      the title sits tight against the table it names rather than floating
      at the body's line spacing (1.5 in DSI, which put half a line between
      a caption and its own table on three of twelve).
    * **the block** gets `gap_pt` under its last note. A TABLE cannot carry
      spacing — `w:spacing` is a paragraph property — so when a table has no
      note the gap goes on the paragraph that resumes after it, which is the
      only place it can live. Whichever side owns the gap, the other is
      zeroed, so the result is `gap_pt` and not `gap_pt` plus whatever the
      resuming paragraph happened to carry.

    **A HEADING KEEPS ITS OWN SPACING.** A heading's space-before belongs to
    its style, and overriding it here would leave the two headings that
    happen to follow a table sitting closer to the text above them than
    every other heading in the paper. So a heading is never written to —
    which also means a note-less table followed by a heading gets no gap
    from this function at all, and that is the correct answer rather than a
    gap applied somewhere it does not belong.
    """
    paras = [e for e in block if e.tag == W + "p"]
    if not paras:
        return
    spacing = _in_order(_ppr(paras[0]), "spacing")
    spacing.set(W + "after", _twips(caption_after_pt))
    spacing.set(W + "line", "240")
    spacing.set(W + "lineRule", "auto")

    style = (following.find(W + "pPr/" + W + "pStyle")
             if following is not None and following.tag == W + "p" else None)
    heading = (style is not None
               and str(style.get(W + "val")).lower().startswith("heading"))

    # the last element that CARRIES something: a block ending with its own
    # bookmarkEnd still ends with its note, and the gap belongs on the note
    tail = next((e for e in reversed(block) if not is_marker(e)), None)
    last = paras[-1] if tail is not None and tail.tag == W + "p" else None
    if last is not None and last is not paras[0]:
        _in_order(_ppr(last), "spacing").set(W + "after", _twips(gap_pt))
        if following is not None and following.tag == W + "p" and not heading:
            _in_order(_ppr(following), "spacing").set(W + "before", "0")
    elif following is not None and following.tag == W + "p" and not heading:
        _in_order(_ppr(following), "spacing").set(W + "before", _twips(gap_pt))


def own_page(block: list[etree._Element]) -> None:
    """An oversized table: a fresh sheet, and a header that repeats.

    `keepNext`/`cantSplit` cannot make an oversized table fit — nothing can —
    so the goal changes from "do not split" to "split as late as possible and
    stay readable across the break".
    """
    for el in block:
        if el.tag == W + "p":
            _flag(_ppr(el), "pageBreakBefore", True)
            break
    for tbl in (e for e in block if e.tag == W + "tbl"):  # its header repeats
        rows = tbl.findall(W + "tr")
        if not rows:
            continue
        _flag(_trpr(rows[0]), "tblHeader", True)
        for row in rows:
            rpr = row.find(W + "trPr")
            if rpr is not None:
                _flag(rpr, "cantSplit", False)


@dataclass(frozen=True)
class Landscape:
    """What :func:`landscape` did, and the page it made.

    `text_width_in`/`text_height_in` are the landscape page's TEXT area —
    what a figure has to fit, caption included. Size the drawing from
    these rather than from the paper's page: Aging_Well's first attempt at
    a landscape Figure 1 took the full 9 in width at the image's aspect,
    and the caption spilled onto a second landscape page.
    """

    caption: str
    text_width_in: float
    text_height_in: float
    #: The sections this made: 3 (portrait, landscape, portrait) or 2
    #: when the exhibit already began a section.
    sections: int
    #: An empty paragraph was inserted to carry a break, because the
    #: element beside it was a table and a table cannot hold a `w:sectPr`.
    carriers_inserted: int
    #: Page breaks removed beside the new break: a `nextPage` section break
    #: already starts a page, and one more prints a blank sheet.
    page_breaks_removed: int


#: Properties that belong to the START of a section. When one section
#: becomes several they go with the first — cloned into the others, a
#: `titlePg` blanks the page number on each one's first sheet (Aging_Well,
#: sheets 20 and 21), a `pgNumType w:start` restarts the numbering, and a
#: `continuous` type lets a landscape page share a portrait sheet.
_SECTION_START = ("titlePg", "type")


def _section_starts_here(sect: etree._Element, keep: bool) -> None:
    """Keep or strip what only the first of a split section may carry."""
    if keep:
        return
    for tag in _SECTION_START:
        for el in sect.findall(W + tag):
            sect.remove(el)
    num = sect.find(W + "pgNumType")
    if num is not None and num.get(W + "start") is not None:
        del num.attrib[W + "start"]


def _turned(sect: etree._Element) -> etree._Element:
    """A copy of `sect` with its page turned: width and height swapped."""
    turned = copy.deepcopy(sect)
    size = turned.find(W + "pgSz")
    if size is None or size.get(W + "w") is None or size.get(W + "h") is None:
        raise PackageError("the section has no w:pgSz width and height")
    w, h = size.get(W + "w"), size.get(W + "h")
    size.set(W + "w", h or "")
    size.set(W + "h", w or "")
    size.set(W + "orient", "landscape")
    return turned


def _carry(el: etree._Element, sect: etree._Element) -> None:
    """Make paragraph `el` end a section with `sect`'s properties."""
    ppr = _ppr(el)
    slot = _in_order(ppr, "sectPr")
    ppr.replace(slot, sect)


def _drop_page_breaks(el: etree._Element) -> int:
    """Remove the page breaks in paragraph `el`; how many there were."""
    gone = 0
    for br in el.findall(f".//{W}br"):
        if br.get(W + "type") == "page":
            run = br.getparent()
            assert run is not None
            run.remove(br)
            gone += 1
            if all(child.tag == W + "rPr" for child in run):
                parent = run.getparent()
                assert parent is not None
                parent.remove(run)
    return gone


def _text_area(sect: etree._Element) -> tuple[float, float]:
    """Width and height of the TEXT area, in inches: page less margins.

    A section with no `w:pgMar` has no margins to take off; one with no
    `w:pgSz` cannot reach here, `_turned` refuses it first.
    """
    def twips(el: etree._Element, attr: str) -> int:
        value = el.get(W + attr) or ""
        return int(value) if value.lstrip("-").isdigit() else 0

    page = sect.find(W + "pgSz")
    assert page is not None
    margin = sect.find(W + "pgMar")
    left, right, top, bottom = ((twips(margin, a) for a in
                                 ("left", "right", "top", "bottom"))
                                if margin is not None else (0, 0, 0, 0))
    return (round((twips(page, "w") - left - right) / 1440, 3),
            round((twips(page, "h") - top - bottom) / 1440, 3))


def landscape(parts: Parts, caption: str, *,
              note: re.Pattern[str] = NOTE) -> Landscape:
    """Give one exhibit a landscape page of its own. Edits `parts`.

    The exhibit is :func:`exhibit_block`'s span — caption, figure or
    table, notes — and the section it sits in is split around it: the
    paragraph before the block closes a PORTRAIT copy of that section,
    the block's last paragraph closes a LANDSCAPE copy, and the original
    section carries on after it. Both copies are clones, so margins,
    columns and every header and footer reference come with them; what
    only a section's START may carry — `titlePg`, the start type, a
    page-number restart — stays with the first of the pieces, as
    `_SECTION_START` says why.

    A page break beside the new break is removed (a `nextPage` break
    already starts a sheet, and one more prints a blank page — Aging_Well
    R114), and so is `pageBreakBefore` on the block's first paragraph. A
    table on either side cannot carry a `w:sectPr`, so an empty paragraph
    is inserted to carry it, and counted.

    Refused: an exhibit that already ends a section (it is already on a
    page of its own, or about to be moved with one — see `exhibit_block`),
    one in a section that is already landscape, and one at the very
    start of the body. Sizing the drawing is the caller's, from the
    returned text area: `figures.set_extent`.
    """
    body = _body(parts)
    kids = list(body)
    found = _exhibit_at(body, kids, caption, note)
    block = list(found.elements)
    if any(_ends_section(el) for el in block):
        raise PackageError(
            f"{caption!r} already ends a section — its page is set there")

    after = kids[found.stop:]
    closing = next((el for el in after if _ends_section(el)), None)
    section = (closing.find(f"{W}pPr/{W}sectPr") if closing is not None
               else body.find(W + "sectPr"))
    if section is None:
        raise PackageError("the document has no w:sectPr to clone")
    size = section.find(W + "pgSz")
    if size is not None and size.get(W + "orient") == "landscape":
        raise PackageError(f"{caption!r} is in a section that is already "
                           f"landscape")

    content = [el for el in kids[:found.start]
               if el.tag in (W + "p", W + "tbl")]
    if not content:
        raise PackageError(f"{caption!r} opens the body; there is no "
                           f"portrait section before it to close")
    before = content[-1]
    starts_a_section = _ends_section(before)
    inserted = removed = 0

    turned = _turned(section)
    if starts_a_section:
        # the exhibit already opens its section: it keeps the start
        _section_starts_here(turned, keep=True)
    else:
        portrait = copy.deepcopy(section)
        if before.tag == W + "tbl":
            carrier = etree.Element(W + "p")
            before.addnext(carrier)
            before = carrier
            inserted += 1
        removed += _drop_page_breaks(before)
        _carry(before, portrait)
        _section_starts_here(turned, keep=False)
    _section_starts_here(section, keep=False)

    first = next((el for el in block if el.tag == W + "p"), None)
    if first is not None:
        ppr = first.find(W + "pPr")
        if ppr is not None and ppr.find(W + "pageBreakBefore") is not None:
            _flag(ppr, "pageBreakBefore", False)
            removed += 1
    last = block[-1]
    if last.tag != W + "p":
        carrier = etree.Element(W + "p")
        last.addnext(carrier)
        last = carrier
        inserted += 1
    _carry(last, turned)

    parts[DOCUMENT] = etree.tostring(body.getroottree(), xml_declaration=True,
                                     encoding="UTF-8", standalone=True)
    width, height = _text_area(turned)
    return Landscape(caption=found.caption[:70],
                     text_width_in=width,
                     text_height_in=height,
                     sections=2 if starts_a_section else 3,
                     carriers_inserted=inserted,
                     page_breaks_removed=removed)


@dataclass(frozen=True)
class FitFinding:
    """One exhibit breaking the fit rule, and which half it broke."""

    number: Label
    caption: str
    kind: str                    # "row may split", "row unbound", "straddles"
    detail: str

    def __str__(self) -> str:
        return f"table {self.number} ({self.caption[:40]}): {self.detail}"


@dataclass
class FitReport:
    """What :func:`audit` found. `ok` is the gate."""

    findings: list[FitFinding] = field(default_factory=list)
    tables: int = 0
    rendered: bool = False

    @property
    def ok(self) -> bool:
        return not self.findings

    def format(self) -> str:
        head = (f"{self.tables} table(s): {len(self.findings)} fit "
                f"finding(s)")
        if not self.rendered:
            head += " — markup only; pass a renderer to see what STRADDLES"
        return "\n".join([head] + [f"  ! {f}" for f in self.findings])


def _has(el: etree._Element | None, tag: str) -> bool:
    """Is this property present and not switched off?

    `<w:cantSplit w:val="false"/>` is the property saying the opposite,
    and reading it as present is how an audit reports a rule kept by a
    document that switches it off.
    """
    if el is None:
        return False
    found = el.find(W + tag)
    return found is not None and found.get(W + "val") not in _OFF


def audit(parts: Parts, *,
          caption: re.Pattern[str] = CAPTION,
          note: re.Pattern[str] = NOTE,
          render: Callable[[Parts], list[str]] | None = None,
          ) -> FitReport:
    """Does every exhibit obey the house fit rule? (report, not a repair.)

    The rule `keep_together` writes, read back: every row carries
    `w:cantSplit`, every row but the last binds to the next with
    `keepNext`, and the caption binds to the table. Nothing audited for
    its ABSENCE — `refstyle` has `audit` beside its writers and the table
    rules had no equivalent — so the rule was enforceable only by
    remembering to run a writer, which is a rule that decays. Aging_Well
    is the proof: its Table 1 was hand-typed and dropped in whole, so no
    build ever had the chance to style it, and eight rounds of green
    gates went by while it straddled sheets 8 and 9.

    Two layers, and the first needs no renderer. The MARKUP question —
    "is the property there?" — is the one that would have prevented the
    split, and it is cheap enough for any paper's `[verify]` block. Give
    it a `render` callback and it also reports what actually STRADDLES a
    boundary, which is the only way to catch a table too tall to fit at
    all: `cantSplit` cannot make an oversized table fit, and nothing can.

    `pages --check` was the other candidate home. It renders, and its
    questions are about the SHEETS — blank ones, numbering restarts, the
    corner a number prints in. This defect is about the content that
    landed on them, which is a different question and belongs beside the
    code that writes the property.
    """
    body = _body(parts)
    blocks = _blocks(body, caption, note)
    report = FitReport(tables=len(blocks))
    ordered = sorted(blocks.items(), key=lambda item: _label_order(item[0]))

    for number, block in ordered:
        text = _caption_of(block)
        tbl = next((e for e in block if e.tag == W + "tbl"), None)
        if tbl is None:
            continue  # no table, so no rule to read back
        head = next((e for e in block if e.tag == W + "p"), None)
        if head is not None and not _has(head.find(W + "pPr"), "keepNext"):
            report.findings.append(FitFinding(
                number, text, "caption unbound",
                "its caption does not keep with the table, so Word may "
                "leave the caption behind on the sheet above"))
        rows = tbl.findall(W + "tr")
        loose = [n for n, row in enumerate(rows)
                 if not _has(row.find(W + "trPr"), "cantSplit")]
        if loose:
            report.findings.append(FitFinding(
                number, text, "row may split",
                f"{len(loose)} of {len(rows)} row(s) carry no cantSplit — "
                f"a tall one will break ACROSS a page, mid-row"))
        unbound = [n for n, row in enumerate(rows[:-1])
                   if not all(_has(p.find(W + "pPr"), "keepNext")
                              for p in row.iter(W + "p"))]
        if unbound:
            report.findings.append(FitFinding(
                number, text, "row unbound",
                f"{len(unbound)} row(s) do not keep with the row after — "
                f"the table may break BETWEEN rows"))

    if render is not None:
        report.rendered = True
        found = _locate_tables(render(parts), blocks)
        for number, block in ordered:
            tbl = next((e for e in block if e.tag == W + "tbl"), None)
            rows = tbl.findall(W + "tr") if tbl is not None else []
            first, last = found[number]
            if first and last and last != first:
                report.findings.append(FitFinding(
                    number, _caption_of(block), "straddles",
                    f"it starts on sheet {first} and ends on sheet {last}"))
            elif first and rows and last is None:
                report.findings.append(FitFinding(
                    number, _caption_of(block), "end not found",
                    f"its caption is on sheet {first} and its last row is "
                    f"on none of them — the fit is UNMEASURED"))
    return report


def place(parts: Parts, *,
          caption: re.Pattern[str] = CAPTION,
          mention: re.Pattern[str] = MENTION,
          only: Iterable[Label] | None = None,
          skip: Iterable[Label] | None = None,
          note: re.Pattern[str] = NOTE,
          move: bool = True,
          fit: bool = True,
          space: bool = True,
          gap_pt: float = GAP_PT,
          caption_after_pt: float = CAPTION_AFTER_PT,
          max_drift: int = 1,
          render: Callable[[Parts], list[str]] | None = None,
          ) -> tuple[Parts, PlacementReport]:
    """Anchor each table to its first mention and keep it whole on one sheet.

    Returns new parts and a report. `render` is a callback taking parts and
    returning one string per sheet — supply it and the fit is MEASURED; omit it
    and the properties are applied unverified, which the report says plainly.

    `only`/`skip` take table numbers as the caption gives them: ``2``, or
    ``"A1"`` when `caption` captures the letter (:func:`_label`). A
    manuscript that numbers display equations with one-row layout tables
    must skip nothing here — those carry no caption, so `_blocks` never
    sees them.
    """
    parts = dict(parts)
    body = _body(parts)
    blocks = _blocks(body, caption, note)
    wanted = set(blocks) if only is None else set(only) & set(blocks)
    wanted -= set(skip or ())
    report = PlacementReport()
    # EVERY block's elements, and not only the one being placed: a caption,
    # a note or a blank paragraph belonging to another exhibit is not the
    # prose that introduces this one. `only` and `skip` do not narrow this
    # — a block this call is not placing is still an exhibit, and its
    # caption is still not a sentence.
    owned = {id(e) for b in blocks.values() for e in b}
    # A move takes a block from one place between paragraphs of prose to
    # another and reorders no prose, so a block's anchor is the same
    # paragraph before and after any of them: found once.
    found: dict[Label, etree._Element | None] = {}

    def anchor_of(n: Label) -> etree._Element | None:
        if n in found:
            return found[n]
        anchor = found[n] = _anchor(body, n, owned, mention)
        return anchor

    for number in sorted(wanted, key=_label_order):
        block = blocks[number]
        pl = Placement(number=number, caption=_caption_of(block))
        anchor = anchor_of(number)
        if anchor is None:
            report.problems.append(
                f"table {number}: nothing in the prose mentions it"
                " — left where it is")
        elif move:
            # A BLOCK THAT LIVES IN ITS OWN SECTION IS ALREADY PLACED.
            # DSI's таблица 4 is wide and owns a landscape section: the note
            # under it carries the `sectPr`, so the section spans the whole
            # block. Moving the block to its mention left the `sectPr`
            # behind — the landscape section came to hold one stranded
            # paragraph (a blank landscape sheet) and the table itself came
            # to rest in the portrait section, typeset in an orientation it
            # was never laid out for. Nothing saw it: `moved` was True, links
            # audited clean, and the structure gate counted the same three
            # `sectPr` before and after, because the break was orphaned
            # rather than deleted. Counting section breaks cannot see one
            # that stopped containing anything.
            ends = _section_ends(body)
            kids = list(body)
            at = _landing(anchor, number, blocks, anchor_of)
            here = _section_of(ends, kids.index(block[0]))
            there = _section_of(ends, kids.index(at))
            # The block lands AFTER `at`, and a paragraph that carries a
            # `sectPr` is the last of its section: what is put after it
            # is in the next one. Comparing where the two ARE let a
            # portrait table through into the landscape section its
            # mention closes, with nothing reported (review, 2026-12-20).
            lands = there + 1 if _ends_section(at) else there
            owns = any(list(e.iter(W + "sectPr")) for e in block)
            if owns:
                report.problems.append(
                    f"table {number}: its block carries a section break "
                    f"— left where it is, because moving it would strand "
                    f"the section")
            elif here == there != lands:
                report.problems.append(
                    f"table {number}: the paragraph that mentions it ends "
                    f"a section, so the table would land in the next one "
                    f"— left where it is, because the move would cross a "
                    f"section boundary")
            elif here != lands:
                report.problems.append(
                    f"table {number}: its mention is in another section "
                    f"— left where it is, because the move would cross a "
                    f"section boundary")
            else:
                already = at.getnext() is block[0]
                joins = None if already else _would_join_tables(block, at)
                if joins is not None:
                    report.problems.append(
                        f"table {number}: {joins} — left where it is, "
                        f"because Word reads two tables with nothing "
                        f"between them as ONE table")
                else:
                    if not already:
                        for el in block:
                            at.addnext(el)
                            at = el
                        pl.moved = True
                    pl.anchor_text = _text(anchor).strip()[:70]
        report.placements.append(pl)

    # EVERY MOVE FIRST, THEN THE SPACING. The gap under a block is written
    # on whatever follows it, and done block by block that was whatever
    # followed it before the later blocks moved: a second table landing
    # under the first left no gap between them, and one moved away left
    # its gap on a paragraph no table stands above any more. A second run
    # then wrote what the first should have.
    for pl in report.placements:
        block = blocks[pl.number]
        if fit:
            keep_together(block)
            pl.kept_together = True
        if space:
            space_block(block, _next_content(block[-1]),
                        gap_pt=gap_pt, caption_after_pt=caption_after_pt)
            pl.spaced = True

    def freeze() -> None:
        parts[DOCUMENT] = etree.tostring(
            body.getroottree(), xml_declaration=True,
            encoding="UTF-8", standalone=True)

    freeze()
    if render is None:
        return parts, report

    report.rendered = True
    _measure_and_fix(report, blocks, max_drift,
                     render=render, parts=parts, freeze=freeze)
    return parts, report


#: How much of a caption, a row or a mention is looked for on a sheet: its
#: first forty characters as the MARKUP spells them, cut before whitespace
#: is removed. The tail is where a renderer's line break or hyphenation lands.
_PROBE = 40


def _flat(text: str) -> str:
    """`text` with no whitespace at all: the only spelling the markup and
    the rendered page share.

    A render puts whitespace where the markup has none. LE_trends' Table 1
    ends on a narrow cell holding `Japan 1966-2000 (34y)`; Word wrapped it
    after the hyphen, and the page text reads `Japan 1966-` then
    `2000 (34y)`. Collapsing runs of whitespace, which this module did,
    keeps that break as a space the markup does not have, so the row was
    found on no sheet, and a table whole on sheet 4 was reported
    UNMEASURED: exit 2 from `fit --render --check`.

    The markup also lacks whitespace the page has. A caption set with a
    tab is `Table 2.` and `Every group` in `w:t`, the tab an element of
    its own; Word's page puts a gap there, the caption was found on no
    sheet, and a table straddling two sheets produced no finding at all
    (measured through Word by
    `test_fit_RENDER_through_WORD_reports_the_straddle_and_nothing_else`).
    """
    return "".join(text.split())


def _sheet_of(sheets: list[str], needle: str, start: int = 0) -> int | None:
    needle = _flat(needle)
    for i in range(start, len(sheets)):
        if needle and needle in _flat(sheets[i]):
            return i + 1
    return None


def _flow(sheets: list[str]) -> tuple[str, list[int]]:
    """Every sheet flattened into one string, and where each one starts."""
    flats = [_flat(sheet) for sheet in sheets]
    starts: list[int] = []
    at = 0
    for flat in flats:
        starts.append(at)
        at += len(flat)
    return "".join(flats), starts


def _sheet_at(starts: list[int], pos: int) -> int:
    """The 1-based sheet that position `pos` of the flowed text is on."""
    return bisect_right(starts, pos)


def _position(block: list[etree._Element]) -> int:
    parent = block[0].getparent()
    return parent.index(block[0]) if parent is not None else 0


def _locate(text: str, starts: list[int], block: list[etree._Element],
            cursor: int) -> tuple[int | None, int | None, int]:
    """One table in the flowed render: (caption sheet, last sheet, cursor).

    **The caption is the occurrence the table's rows follow most
    closely**, not the first one. HCW's prose on sheet 13 quotes the full
    captions of Tables 6 and 7; the first sheet carrying that text was
    taken as each table's, and both read "starts on sheet 13 and ends on
    sheet 29" (and 30) — whole tables, exit 2. A List of Tables would do
    the same to every table. Nor can the first row say which table it
    is: five of HCW's tables open on the same header row. So each
    occurrence is measured against the distance to the table's first row
    with text, or to its last where the first is not on the page.

    **The end is the last row WITH text.** A blank last row is a probe of
    nothing, found on no sheet, and was read as UNMEASURED.

    A caption whose text is on no sheet answers (None, None), as before.
    The next table's search starts at the returned cursor.
    """
    caption = _flat(_caption_of(block)[:_PROBE])
    tbl = next((e for e in block if e.tag == W + "tbl"), None)
    rows = [t for t in (_row_text(r).strip() for r in
                        (tbl.findall(W + "tr") if tbl is not None else []))
            if t]
    first = _flat(rows[0][:_PROBE]) if rows else ""
    last = _flat(rows[-1][:_PROBE]) if rows else ""

    best: tuple[int, int, int] | None = None        # (gap, caption, body)
    at = text.find(caption, cursor) if caption else -1
    while at >= 0:
        after = at + len(caption)
        body = text.find(first, after) if first else -1
        if body < 0 and last:
            body = text.find(last, after)
        gap = body - after if body >= 0 else len(text)
        if best is None or gap < best[0]:
            best = (gap, at, body)
        at = text.find(caption, after)
    if best is None:
        return None, None, cursor

    _, at, body = best
    start = body if body >= 0 else at + len(caption)
    end = text.find(last, start) if last else -1
    if end < 0:
        return _sheet_at(starts, at), None, start
    stop = end + len(last)
    return _sheet_at(starts, at), _sheet_at(starts, stop - 1), stop


def _locate_tables(sheets: list[str],
                   blocks: dict[Label, list[etree._Element]],
                   ) -> dict[Label, tuple[int | None, int | None]]:
    """`_locate` for every table, in the order the document now holds
    them. Each search starts where the table before it ended, so text
    quoted before that point is never a candidate."""
    text, starts = _flow(sheets)
    found: dict[Label, tuple[int | None, int | None]] = {}
    cursor = 0
    for number, block in sorted(blocks.items(),
                                key=lambda item: _position(item[1])):
        first, last, cursor = _locate(text, starts, block, cursor)
        found[number] = (first, last)
    return found


def _measure_and_fix(report: PlacementReport,
                     blocks: dict[Label, list[etree._Element]],
                     max_drift: int, *,
                     render: Callable[[Parts], list[str]],
                     parts: Parts,
                     freeze: Callable[[], None]) -> None:
    """Render, locate every table, fix what split, and render again.

    `freeze` writes the LIVE tree back into `parts`. Re-parsing `parts`
    here instead would read back the bytes written before these edits and
    silently discard them — which is what the first version did, and the
    own-page test is what said so.

    One re-render at most: a page break changes pagination, so the
    numbers in the report come from a SECOND render rather than from the
    first one plus a guess.
    """
    sheets = render(parts)
    fixed = False
    found = _locate_tables(sheets, blocks)
    for pl in report.placements:
        block = blocks[pl.number]
        pl.caption_sheet, pl.last_sheet = found[pl.number]
        if pl.anchor_text:
            pl.mention_sheet = _sheet_of(sheets, pl.anchor_text[:_PROBE])
        if pl.split:
            own_page(block)
            pl.own_page, fixed = True, True

    if fixed:
        freeze()
        found = _locate_tables(render(parts), blocks)
        for pl in report.placements:
            pl.caption_sheet, pl.last_sheet = found[pl.number]

    for pl in report.placements:
        if pl.unmeasured:
            report.problems.append(
                f"table {pl.number}: its caption is on sheet "
                f"{pl.caption_sheet} and its last row was not found on any "
                f"sheet — the fit is UNMEASURED, so a split would not have "
                f"been seen and `own_page` could not fire")
    for pl in report.placements:
        # `and not pl.own_page` was here, and it made the line
        # unreachable for the case it describes: `own_page` is applied to
        # every table that split, so a table that STILL splits after it
        # always has the flag set. The report then read "1 given their
        # own page" with no problem under it — a table nothing can fix
        # presented as one that was fixed.
        if pl.split:
            report.problems.append(
                f"table {pl.number}: "
                f"{'still ' if pl.own_page else ''}splits across sheets "
                f"{pl.caption_sheet}-{pl.last_sheet}")
        if pl.drift is not None and pl.drift > max_drift:
            report.problems.append(
                f"table {pl.number}: {pl.drift} sheets after its mention "
                f"(limit {max_drift}) — place it by hand")
