r"""Reading a manuscript table, and rewriting its VALUES.

The data view: locate a table, read its cells as text, write a block of
regenerated numbers back into it. How it is LAID OUT — column widths,
borders, superscript stars — is :mod:`_table_layout`, which shares only
the :class:`Table` type with this module.

It works on the XML rather than through python-docx, which matters for a
tracked-changes document: python-docx only walks runs that are direct
children of a paragraph, so a cell whose text is an insertion reads back
EMPTY. A redline table read through python-docx silently loses every
changed cell — :func:`read_all` takes a `view` instead and gives you the
accepted or the original side.
"""
from __future__ import annotations

import math
import numbers
import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal, NamedTuple, overload

from ._report import no_truth
from ._xml import (
    _MARKER_TAG_RE,
    PARA_RE,
    RUN_RE,
    _own_children,
    cell_span,
    element_spans,
    grid_before,
    grid_cols,
    live_properties,
    normalize_glyphs,
    own_child,
    own_properties,
    set_run_property,
    set_run_text,
    visible_text,
)
from .errors import AnchorError
from .find import TABLE_LABELS, caption_re
from .revisions import FINAL, _has_revisions, rows_in_view, view_transform

_TR_RE = re.compile(r"<w:tr\b[^>]*(?<!/)>.*?</w:tr>", re.DOTALL)
# the open tag in any spelling, and never the empty `<w:tc/>`: no cell in
# 3,051 corpus packages carries an attribute, but `w:tbl`, `w:rPr` and
# `w:pPr` do (xmlns declarations), and the registry now refuses a bare
# container open. A NESTED table still closes this on the inner cell —
# it is a re-export for paper scripts; the package walks cells with
# `element_spans`.
_TC_RE = re.compile(r"<w:tc\b[^>]*(?<!/)>.*?</w:tc>", re.DOTALL)
# a merged cell: structure, which is why it lives here and
# not with the width fitting that also consumes it. `\s*/>`: other
# producers close it ` />` (5,183 in 8 of 2,954 corpus packages), and read
# only as `…"/>` such a merge counted as one column. A cell's SPAN is
# read with `_xml.cell_span`, never by searching the cell with this
# (2026-12-16): the first match in a cell can be a nested table's or the
# old span in a `w:tcPrChange`. Kept for `_table_layout._set_span`,
# which rewrites the element inside live properties, and for the paper
# scripts that import it through `tables`.
_SPAN_RE = re.compile(r'<w:gridSpan w:val="(\d+)"\s*/>')
# the vertical half of the same story: a continuation cell carries no
# text, so only the flag distinguishes "empty" from "merged upward"
_VMERGE_RE = re.compile(r'<w:vMerge(?:\s+w:val="(\w+)")?\s*/>')
# A leading signed number, tolerating the typographic minus and
# separators. A space (or U+00A0) joins digits only where it GROUPS
# them: before exactly three. Any space used to, and `_cell_text` joins
# a cell's paragraphs with one, so "125" over "45" read 12545 and
# "2019 2020" read 20192020 (review of 2026-12-20). An integer may still
# be FOLLOWED by spaces ("12 **"), as it always could. The second
# branch is Stata's number with no leading zero, ".25", which was no
# number at all. The alternation stays inside a group: `_STARS_RE` and
# `_table_layout._STARRED_CELL_RE` build on this pattern.
_NUM_RE = re.compile(
    r"[-−+]?(?:\d(?:[\d,]|[ \u00a0](?=\d{3}(?!\d)))*"
    r"(?:\.\d+|[ \u00a0]+)?|\.\d+)")
# a picture: the OTHER thing a caption can name. `w:pict` is the VML
# spelling Word still writes for a pasted image.
_IMAGE_RE = re.compile(r"<w:drawing[ >]|<w:pict[ >]")


@dataclass(frozen=True)
class _Span:
    """A located element, offering the slice of `re.Match` this module
    uses. Not a Match: the depth-aware walk finds spans by counting
    tags, and dressing that up as a regex result would only disguise
    where the offsets come from."""

    xml: str
    at: int
    to: int

    def start(self) -> int:
        return self.at

    def end(self) -> int:
        return self.to

    def group(self, index: int = 0) -> str:
        """The whole span — there are no captures to ask for.

        It refuses a group it has not got rather than handing back the
        element for any index at all. The stub ignored its argument
        until 2026-08-20, and seventeen mutants of `tc.group(0)` across
        this module could not be killed by any test because of it: a
        typo in a caller read as the answer it wanted.
        """
        if index:
            raise IndexError("no such group")
        return self.xml


def _spans(xml: str, tag: str) -> list[_Span]:
    return [_Span(xml[s:e], s, e) for s, e in element_spans(xml, tag)]


def rows_of(body: str) -> list[_Span]:
    """The table's OWN rows — a nested table's rows are not its rows."""
    return _spans(body, "tr")


def cells_of(row: str) -> list[_Span]:
    """The row's OWN cells, likewise."""
    return _spans(row, "tc")


@dataclass(frozen=True)
class Table:
    """One ``<w:tbl>``: its position, and its cell text as rows.

    **Rows are CELL-indexed, not grid-column-indexed.** ``rows[r][c]`` is
    the c-th ``<w:tc>`` of the row, so a row containing a merged cell is
    SHORTER than the grid is wide, and its later cells sit at grid
    columns further right than their index suggests. Every mutator that
    takes a ``col`` here — :func:`set_cell`, :func:`update`,
    :meth:`column` — uses that same cell index, so the two agree.

    :func:`fit_columns` and :class:`FitReport`, by contrast, speak in
    GRID columns, because that is what a width belongs to. Mixing the
    two silently addresses a different cell the moment a ``gridSpan``
    appears; :meth:`grid_columns` converts deliberately.
    """

    index: int                   # position in body order
    start: int                   # offset in the document XML
    end: int
    rows: list[list[str]]
    #: Hash of the XML this was read from, so a mutator can tell that
    #: `start`/`end` no longer mean anything. Every edit here returns a
    #: NEW string and shifts every later offset, and the toolkit's own
    #: docstrings could only ASK callers to re-read. `None` on a
    #: hand-built Table, which is not anchored to any source.
    source: int | None = None
    #: Hash of this table's OWN bytes — ``xml[start:end]``. What
    #: `source` cannot say is whether a handle is stale because THIS
    #: table changed or because some other one did, and the second is
    #: harmless: an edit elsewhere leaves these bytes at these offsets.
    #: :func:`_fresh` asks that question and nothing wider — it never
    #: searches for the bytes at another offset, because the content of
    #: a table is what an edit changes, so content is not identity.
    #: `None` alongside `source`.
    body: int | None = None
    #: Which side of the tracked changes :attr:`rows` was read from.
    #:
    #: Carried because a mutator that re-reads the table to check its own
    #: work has to read it the SAME way, and `reorder_rows` did not: it
    #: took the default `final` whatever the caller had asked for, so a
    #: correct reorder of a redline read in `original` failed its own
    #: integrity check with a message about rows being lost.
    view: str = FINAL

    @property
    def header(self) -> list[str]:
        return self.rows[0] if self.rows else []

    @property
    def shape(self) -> tuple[int, int]:
        return (len(self.rows), max((len(r) for r in self.rows), default=0))

    def column(self, index: int) -> list[str]:
        """A column's cells, header excluded."""
        return [r[index] for r in self.rows[1:] if len(r) > index]

    def row_named(self, label: str) -> list[str] | None:
        """The first data row whose leading cell equals `label`."""
        return next((r for r in self.rows[1:] if r and r[0].strip() == label),
                    None)

    def numbers(self, *, decimal: str | None = None
                ) -> list[list[float | None]]:
        """Every cell as :func:`parse_number` reads it.

        A ``1,234``-shaped cell is read with the decimal mark the rest of
        the table uses (:func:`decimal_mark`) unless `decimal` states it.
        """
        _check_decimal(decimal)
        mark = decimal or decimal_mark(c for row in self.rows for c in row)
        return [[parse_number(c, decimal=mark) for c in row]
                for row in self.rows]

    def grid_columns(self, xml: str, row: int) -> list[int]:
        """First grid column of each cell in `row` — the bridge.

        ``[0, 1, 3]`` means the row's third cell starts at grid column 3
        because an earlier cell spans two. Use this to move between a
        :class:`FitReport` (grid columns) and :func:`set_cell` (cell
        indices) on purpose, instead of assuming they coincide — they
        only do in a table with no merged cells.

        Freshness-checked like every mutator. These two readers were the
        only ``(xml, table)`` entry points without the check, which was
        survivable while a handle died on the first edit anywhere and is
        not now that one legitimately outlives an edit to another table:
        a caller carrying a handle through a batch loop would otherwise
        get merge geometry read out of a neighbouring table's bytes, with
        ``rows`` still holding the right text — or a bare ``ValueError``
        from ``matching_close`` with nothing to say about a Table.

        `row` counts :attr:`rows`, so on a redline it is a row of the
        table's `view`, and the spans are that view's (:func:`_viewed`).
        """
        me = _fresh(xml, self, "grid_columns")
        trs = list(rows_of(_viewed(xml, me)))
        if row >= len(trs):
            raise AnchorError(f"table {self.index} has {len(trs)} rows, "
                              f"cannot read row {row}")
        # From the row's `w:gridBefore`, not from 0: a row can leave grid
        # columns empty ahead of its first cell, and counted from 0 its
        # cells were placed that many columns to the left of where they
        # print (review of 2026-12-20).
        out, c = [], grid_before(trs[row].group(0))
        for tc in cells_of(trs[row].group(0)):
            out.append(c)
            c += cell_span(tc.group(0))
        return out

    def grid_rows(self, xml: str) -> list[list[str]]:
        """The table as a RECTANGLE: one entry per grid column, merges carried.

        :attr:`rows` is cell-indexed, so a row holding a merged cell is
        shorter than the grid is wide. Anything writing the table out as a
        grid — a CSV compared column-by-column against a statistical
        package's export — needs the rectangle instead, and needs the
        merged cells to say what a reader sees in the columns they cover:
        a horizontal span repeats its text across those columns, and a
        vertical continuation carries its origin's text down, because a
        continuation ``<w:tc>`` holds no text of its own and reading it
        plainly loses the row label entirely.

        A redline is read in the chosen `view`, the geometry as well as
        the text (:func:`_viewed`).

        Freshness-checked, for the reason given on :meth:`grid_columns`.
        """
        me = _fresh(xml, self, "grid_rows")
        body = _viewed(xml, me)
        width = len(grid_cols(body))
        rows = list(rows_of(body))
        if not width:                       # no tblGrid: take the widest row
            width = max((grid_before(tr.group(0))
                         + sum(cell_span(tc.group(0))
                               for tc in cells_of(tr.group(0)))
                         for tr in rows), default=0)
        carried: dict[int, str] = {}
        out: list[list[str]] = []
        for r, tr in enumerate(rows):
            row = [""] * width
            col = grid_before(tr.group(0))  # see `grid_columns`
            for tc, cell in zip(cells_of(tr.group(0)), self.rows[r],
                                strict=True):
                span = cell_span(tc.group(0))
                v = _VMERGE_RE.search(tc.group(0))
                text = (cell or carried.get(col, "")
                        if v is not None and v.group(1) != "restart" else cell)
                carried[col] = text
                for i in range(col, min(col + span, width)):
                    row[i] = text
                col += span
            out.append(row)
        return out


def _viewed(xml: str, table: Table) -> str:
    """The table as its `view` shows it: the XML :attr:`Table.rows` came from.

    A geometry reader has to read this and not the raw table, as
    :meth:`Table.grid_rows` and :meth:`Table.grid_columns` did until
    2026-12-16. The raw table still holds the rows and cells the view
    drops (a deleted row in ``final``, an inserted cell in
    ``original``), so they no longer line up with `rows`. Of the 16
    tables in the LI7 redline, 3 raised in ``final`` and 7 in
    ``original``. Its live grid and spans are also not the
    ``original`` view's: those are the snapshots in
    ``w:tblGridChange`` and ``w:tcPrChange``. :func:`revisions.reject`
    restores them, and :func:`revisions.accept` drops them. A table with
    no revisions comes back unchanged.
    """
    return view_transform(table.view)(xml[table.start:table.end])


def _fresh(xml: str, table: Table, what: str) -> Table:
    """The Table as it stands in `xml`, or a refusal.

    Editing a table returns a new document and moves every offset after
    it, so a `Table` read before that edit now slices the wrong bytes —
    silently, since the slice is still valid XML-ish text. Cheap to
    check: CPython caches a str's hash after the first call.

    **Why a handle survives an edit to ANOTHER table.** The guard used to
    compare a whole-DOCUMENT fingerprint and raise, which made the
    natural batch loop impossible: fetching a caption's two panels and
    styling each raised on the second pass, because editing the LATER
    table invalidated the handle on the EARLIER one — even though nothing
    before it had moved, and even though the loop was written in reverse
    for exactly that reason. Found on Health_Capacity_to_Work,
    2026-08-24. The message ("re-read after every edit") was right and
    still did not prevent it: it reads as *after every edit to THIS
    table*, and the fix people reach for — re-locating once per pass —
    fails the same way.

    So the question asked is not "is the document the same" but **"are
    this table's own bytes still exactly where they were"**. If they are,
    the edit lay elsewhere and this handle still means what it meant; the
    document hash is refreshed and nothing else changes.

    **It deliberately does NOT search for the table's bytes elsewhere**,
    and the first draft of this fix did. Two ways that goes wrong, both
    reproduced against the live tree before this was narrowed:

    * **the edit that creates the staleness also defeats the uniqueness
      check.** Two identical panels; edit one; the OTHER is now the only
      byte-match, so a reused handle silently rewrites the wrong panel.
      Guarding on "exactly one match" cannot see this, because there is
      exactly one match;
    * **a handle from a DIFFERENT document binds.** The whole-document
      hash was the only thing tying a `Table` to the file it was read
      from, and a content search throws that away. The clean-build and
      redline of one manuscript are two strings in one scope; a swapped
      variable was a loud refusal and would have become a silent write.

    Both are the cost of treating content as identity when the content is
    exactly what an edit changes. An in-place check has neither, is O(1)
    rather than O(document), and covers the case the defect was filed
    about — the entry's own words were *re-resolve when the edit provably
    lies after it*, and "the bytes are still here" is that proof.

    A handle whose table MOVED — text inserted above it, an exhibit added
    — is refused, as is one whose own table was rewritten. Both re-read.
    """
    if table.source is None or table.source == hash(xml):
        return table

    if table.body is None:
        # `source` without `body`: a Table assembled by hand from another
        # one's offsets. Nothing was fingerprinted, so the question this
        # function asks cannot be put — and saying "its content changed"
        # would send the reader looking for an edit that never happened.
        raise AnchorError(
            f"{what}: this Table was read from a different version of the "
            "document and carries no fingerprint of its own bytes, so "
            "whether it still means the same table cannot be decided. "
            "Re-read with read_all()/by_caption().")

    if hash(xml[table.start:table.end]) == table.body:
        return replace(table, source=hash(xml))

    raise AnchorError(
        f"{what}: this Table was read from a different version of the "
        "document, and its own bytes are no longer at its offsets — the "
        "edit since then either MOVED this table or rewrote it. A handle "
        "survives an edit to another table only while its own bytes stay "
        "put, which is why a batch loop runs in REVERSE document order. "
        "Re-read with read_all()/by_caption()/tables_after() and call "
        "again.")


def read_all(xml: str, *, view: str = FINAL) -> list[Table]:
    """Every table in the document, cells rendered as text.

    `view` picks the side of any tracked changes: ``final`` accepts the
    revisions, ``original`` rejects them.
    """
    transform = view_transform(view)
    out = []
    for i, (start, end) in enumerate(_table_spans(xml)):
        body = transform(xml[start:end])
        rows = []
        for tr in rows_of(body):
            cells = [_cell_text(tc.group(0)) for tc in cells_of(tr.group(0))]
            rows.append(cells)
        out.append(Table(index=i, start=start, end=end, rows=rows,
                         source=hash(xml), body=hash(xml[start:end]),
                         view=view))
    return out


def _table_spans(xml: str) -> list[tuple[int, int]]:
    """(start, end) of every TOP-LEVEL table, nesting respected.

    A non-greedy ``<w:tbl>.*?</w:tbl>`` closes on the first end tag it
    meets, which for a table containing another table is the INNER one —
    the fragment then ends mid-cell. Questionnaires nest tables freely,
    and that is where this first bit.

    Through `element_spans`, which reads the open tag in any spelling: a
    table found as the exact string `<w:tbl>` was no table when its tag
    carried a namespace declaration, as a generated manuscript's did (9
    tables in 1 of 2,954 corpus packages; 2026-09-17).
    """
    return element_spans(xml, "tbl")


def _cell_text(tc_xml: str) -> str:
    """Cell text, paragraphs joined by a space (cells wrap)."""
    parts = [visible_text(p.group(0)).strip()
             for p in PARA_RE.finditer(tc_xml)]
    return " ".join(p for p in parts if p).strip()


@overload
def find(tables: list[Table], header: list[str],
         *, required: Literal[True] = ...) -> Table: ...
@overload
def find(tables: list[Table], header: list[str],
         *, required: Literal[False]) -> Table | None: ...


def find(tables: list[Table], header: list[str],
         *, required: bool = True) -> Table | None:
    """The table whose header row matches `header`.

    Each entry is matched as a SUBSTRING of the corresponding cell, so
    ``["Country", "AFI (initial)"]`` finds the table regardless of a
    trailing footnote marker or a line break in the cell.

    Raises when nothing matches; pass ``required=False`` to get None
    instead. The overloads mean callers of the default form get a
    ``Table``, not an ``Optional`` they would have to keep unwrapping.
    """
    for t in tables:
        cells = t.header
        if len(cells) < len(header):
            continue
        if all(want in cells[i] for i, want in enumerate(header)):
            return t
    if required:
        raise AnchorError(
            f"no table with header {header}; saw "
            f"{[t.header[:3] for t in tables]}")
    return None


def _caption_para(xml: str, caption: str) -> re.Match[str] | None:
    """The paragraph this caption NAMES, not the first to mention it.

    A caption OPENS its paragraph, and prose cross-references one at the
    end of a sentence — "…as do the EU and … Table 3." — which is house
    style, so most papers have both. Taking the first paragraph that
    CONTAINS the string takes the prose, and it is 395,000 characters
    ahead of the caption in AFI's `working.docx`: repkit's G4 reported
    "no table under caption 'Table 3.'" on a manuscript that plainly has
    one (2026-08-21).

    The loud half of that is a red gate on a correct paper. The silent
    half is worse and is the same anchor: let the shadowing prose sit
    beside an uncaptioned table and this hands that table back with no
    error at all, which `required=True` cannot fire on and a caller
    reordering rows would then edit.

    The "contains" match is kept as a FALLBACK, because some papers do
    run a caption inline — but only when no paragraph opens with it.

    OPENING with the string is not enough either, when the string is
    the short form. LI7's Appendix 5 begins "Table A4 lists the data
    sources used in this paper." above "Table A4: Data sources …", so
    `by_caption("Table A4")` anchored on the SENTENCE; the real caption
    then ruled out the table below it, and the table above — Table A3's,
    with no caption between it and the sentence — came back with no
    error (2026-12-11). The same `startswith` lets "Table 1" open
    "Table 10: …". So among the paragraphs that open with the string,
    the one in caption FORM with the same label and number wins
    (:func:`_opens_as_caption`), and the bare prefix decides only when
    no paragraph has that form.
    """
    heads = [m for m in PARA_RE.finditer(xml)
             if visible_text(m.group(0)).strip().startswith(caption)]
    if heads:
        formed = [m for m in heads
                  if _opens_as_caption(visible_text(m.group(0)).strip(),
                                       caption)]
        return (formed or heads)[0]
    return next((m for m in PARA_RE.finditer(xml)
                 if caption in visible_text(m.group(0))), None)


#: What the CALLER asked for, read as label + number: the separator is
#: optional here, because "Table A4" is how a script names a caption
#: and `caption_re` requires one. The number pattern is `caption_re`'s.
_ASKED_RE = re.compile(r"^\s*(\S+)\s+([\w.-]+?)\s*(?:[.:](?:\s|$)|$)")


def _opens_as_caption(text: str, caption: str) -> bool:
    """Is `text` a caption — and the caption `caption` names?

    Both halves matter. Caption form alone keeps "Table 10: …" for a
    lookup of "Table 1"; the label and number alone would accept the
    prose "Table A4 lists …". A `caption` that does not read as label +
    number (a custom label `caption_re` does not know) asks only for
    the form.
    """
    hit = caption_re().match(text)
    if hit is None:
        return False
    asked = _ASKED_RE.match(caption)
    return asked is None or (hit.group(1), hit.group(2)) == asked.groups()


def _captions_named(xml: str, caption: str) -> list[re.Match[str]]:
    """Every paragraph that HOLDS `caption` and is in caption form for
    the label and number it names.

    Empty when `caption` does not read as a label and a number: then
    there is nothing to compare, and the caller falls back to its own
    rule. For a writer that must find THE caption paragraph and may not
    take a sentence that mentions it (`_table_layout._keep_with_table`).

    Holding the string comes first. Read as label and number alone,
    ``"Table 3. Robustness"`` named every "Table 3", and with the
    caption written "Appendix Table 3. Robustness" — a word before the
    label, so not in caption form — the one paragraph of that form was
    "Table 3. Main results": the wrong caption, taken without an error
    (recheck of 2026-12-20). The form only chooses AMONG the paragraphs
    that say what the caller said.
    """
    asked = _ASKED_RE.match(caption)
    if asked is None:
        return []
    pattern = caption_re()
    out = []
    for m in PARA_RE.finditer(xml):
        text = visible_text(m.group(0))
        hit = pattern.match(text.strip())
        if (caption in text and hit is not None
                and (hit.group(1), hit.group(2)) == asked.groups()):
            out.append(m)
    return out


@overload
def by_caption(xml: str, caption: str, *, view: str = ...,
               required: Literal[True] = ...) -> Table: ...
@overload
def by_caption(xml: str, caption: str, *, view: str = ...,
               required: Literal[False]) -> Table | None: ...


def by_caption(xml: str, caption: str, *, view: str = FINAL,
               required: bool = True) -> Table | None:
    """The table belonging to a caption such as ``"Table 4."``.

    House convention in these papers is that a table caption sits ABOVE
    its table, so the table BELOW the caption is preferred. It is not
    evidence on its own: on AFI's `working.docx` Tables 3 and A3 have
    their captions underneath, and "the first table after the caption"
    handed both lookups the 2x2 grid holding Figure 5's panels — a
    `Table`, not a `None`, so `required=True` could not fire and a
    caller reordering rows would have damaged a different exhibit.

    So a candidate is refused when ANOTHER caption stands between it and
    this one: that table is the other caption's, whatever the
    convention. What is left is at most one table on each side, and a
    caption left with only ONE candidate owns it — which takes that
    table out of the reach of every other caption, and is what reads a
    whole run of captions-underneath correctly (:func:`_beside`). Only
    what is still ambiguous after that falls to the convention, and
    there the table below wins. If both sides are ruled out, this raises
    rather than returning a neighbour; a wrong table is worse than no
    table.

    (Figure captions sit above their images too, which is why
    offset-based caption-to-object mapping goes wrong if you assume
    otherwise.)
    """
    para = _caption_para(xml, caption)
    if para is None:
        if required:
            raise AnchorError(f"no paragraph containing caption {caption!r}")
        return None
    found = _beside(xml, para, read_all(xml, view=view))
    if found is None and required:
        raise AnchorError(
            f"caption {caption!r} has no table of its own: the nearest "
            f"table on each side is behind another caption, so it belongs "
            f"to that one")
    return found


def _sides(para: re.Match[str], tables: list[Table],
           captions: list[re.Match[str]], images: list[int],
           *, figure: bool = False) -> list[Table]:
    """The tables one caption paragraph could own, the convention's first.

    At most one on each side: a caption standing BETWEEN a candidate and
    this paragraph means that table is the other caption's, whatever the
    convention says.

    No need to exclude THIS caption from `captions`: both spans below
    are open at the caption paragraph's own offsets, so it cannot rule
    out either candidate. (Pinned as an equivalence, not asserted.)

    A caption whose own exhibit is a PICTURE owns no table at all, which
    is what `images` decides (:func:`_owns_an_image`). Leaving it out
    was a silent wrong answer on every table in a paper, not just on the
    figure: HCW's `working.docx` ends
    `[Table 8][cap Figure 1][image][cap Figure 2][image]...`, and with no
    table under "Figure 1." the table ABOVE it was that caption's only
    candidate — so :func:`_beside`'s propagation, which exists to honour
    a caption that has no choice, handed Table 8's table over. Every
    table caption then shifted one exhibit up: "Table 2." answered with
    Table 1's table and "Table 1." with the 1x2 grid holding equation
    (2). Eight lookups, eight wrong tables, not one of them a `None`.
    """
    below = next((t for t in tables if t.start >= para.end()), None)
    above = next((t for t in reversed(tables) if t.end <= para.start()), None)
    if below is not None and any(para.end() <= m.start() < below.start
                                 for m in captions):
        below = None
    if above is not None and any(above.end <= m.start() < para.start()
                                 for m in captions):
        above = None
    if _owns_an_image(para, below, captions, images, figure=figure):
        return []
    return [t for t in (below, above) if t is not None]


def _owns_an_image(para: re.Match[str], below: Table | None,
                   captions: list[re.Match[str]], images: list[int],
                   *, figure: bool) -> bool:
    """Is the exhibit under this caption a picture rather than a table?

    ``figure`` is the caption's own LABEL, and it is the first question
    asked. A caption reading "Table 1." names a table whatever follows
    it, and without that test ANY later picture could take its table
    away: with the caption UNDERNEATH its table there is no table below
    to rule the picture out, and `<w:pict>` is also what Word writes for
    a horizontal rule, `<w:drawing>` for an inline logo. So an ordinary
    horizontal rule anywhere after the caption returned "this caption
    owns a picture", `by_caption` handed back no table, and with
    ``required=True`` it raised — for a lookup whose table was sitting
    directly above the caption.

    Only the side the CONVENTION names is asked. A picture above a
    caption is as often the previous exhibit's as it is this one's, and
    a figure captioned underneath its image needs no help from here:
    the table above it is either behind another caption already or
    claimed by the caption that sits on top of it, which the
    propagation settles.

    A picture inside a table cannot fool this. It sits after that
    table's start, so the nearer-table test below rules it out — and
    when there is no table below, there is no table for it to be inside.
    """
    if not figure:
        return False
    picture = next((i for i in images if i >= para.end()), None)
    if picture is None or (below is not None and below.start < picture):
        return False
    return not any(para.end() <= m.start() < picture for m in captions)


def _beside(xml: str, para: re.Match[str],
            tables: list[Table]) -> Table | None:
    """The table this caption paragraph owns, or None.

    The refusal is what this is for. A caption BETWEEN the candidate and
    the caption paragraph means the candidate is spoken for — that is
    :func:`_sides`, and it settles the case where something else is
    captioned in between.

    It does not settle a run of exhibits whose captions sit UNDERNEATH
    them, because then nothing stands between a caption and the next
    table down. AFI's `working.docx` reads
    ``[Table 3][cap 3][Table A3][cap A3]``: table A3 stayed a live
    candidate for "Table 3." and the below-the-caption convention then
    preferred it, so `by_caption("Table 3.")` handed back A3 — a
    `Table`, not a `None`, which `required=True` cannot fire on and a
    caller reordering rows would have rewritten.

    So the captions are read TOGETHER. Each one gets the same pair of
    candidates, and a caption with only ONE takes it, which takes that
    table out of every other caption's reach: "Table A3." has no table
    after it, so A3 is its only candidate, so A3 was never "Table 3."'s
    to take — leaving 3, correctly, and the same propagation walks a
    whole run of them from either end.

    What survives that is ambiguous for real — a caption between two
    tables that nothing else claims — and only there does the convention
    decide: the table BELOW wins, which is what every well-formed
    manuscript here looks like.
    """
    # `caption_re` is THE caption definition and it lives in `find`, one
    # layer down — `crossrefs` is this module's facade's SIBLING, and the
    # walk below is three lines. Copying the REGEX would be the drift;
    # walking the paragraphs again is not.
    pattern = caption_re()
    # The caption's LABEL decides whether a picture can be its exhibit,
    # so each one is read once, here, where the text is already in hand.
    # A caption the pattern does not match — the inline fallback below —
    # is read as a table caption: it is the conservative answer, and the
    # figure captions this exists for all match.
    captions: list[re.Match[str]] = []
    figures: dict[tuple[int, int], bool] = {}
    for m in PARA_RE.finditer(xml):
        hit = pattern.match(visible_text(m.group(0)).strip())
        if hit is None:
            continue
        captions.append(m)
        figures[m.span()] = hit.group(1) not in TABLE_LABELS
    images = [m.start() for m in _IMAGE_RE.finditer(xml)]
    options = {m.span(): _sides(m, tables, captions, images,
                                figure=figures[m.span()])
               for m in captions}
    # `_caption_para` falls back to a caption running INLINE in its
    # paragraph, which the pattern above does not match. Such a caption
    # still needs its own candidates here — it just does not get to rule
    # anybody else's out.
    options.setdefault(para.span(),
                       _sides(para, tables, captions, images,
                              figure=figures.get(para.span(), False)))

    # Constraint propagation, and it is the whole fix: assign the
    # captions that have no choice, then look again, because each
    # assignment can leave another caption with no choice either.
    assigned: dict[tuple[int, int], Table] = {}
    taken: set[int] = set()
    while True:
        for span, cands in options.items():
            if span in assigned:
                continue
            free = [t for t in cands if t.start not in taken]
            if len(free) == 1:
                assigned[span] = free[0]
                taken.add(free[0].start)
                break
        else:
            break
    if (mine := assigned.get(para.span())) is not None:
        return mine
    free = [t for t in options[para.span()] if t.start not in taken]
    return free[0] if free else None


def tables_after(xml: str, caption: str, *, view: str = FINAL,
                 count: int = 1) -> list[Table]:
    """The `count` tables following `caption`, in body order.

    One caption can front SEVERAL ``<w:tbl>`` elements — AFI's Table A3
    is a country-rowed table and a 5x4 regression block under one
    caption — and :func:`by_caption` silently addresses the first of
    them. So the count is stated rather than discovered: an exhibit that
    grows or loses a block fails here instead of quietly rewriting half
    of itself, the same bargain as ``table_spans(expect=)``.

    There is no rule for where such a group ENDS that a document can be
    asked: a caption is text, and the next one may be a figure's. The
    caller knows how many blocks the exhibit has; this asserts it.

    **Editing one of these does not spoil the others.** Every handle in
    the list stays usable across edits to the OTHER tables — a stale one
    is re-resolved by identity, so the loop the return type invites works
    as written::

        for t in reversed(tables_after(xml, "Table A3.", count=2)):
            xml, _ = house(xml, t)

    What still invalidates a handle is an edit to ITS OWN table: those
    bytes are then not in the document any longer and there is nothing to
    find. Re-read that one — `tables_after` again, or `read_all` — before
    the next call on it. Two passes over the same table therefore need
    two lookups; two tables in one pass need one.
    """
    if count < 1:
        raise AnchorError(f"tables_after: count must be at least 1, not "
                          f"{count}")
    # The same anchor `by_caption` uses, and for the same reason: prose
    # that ends a sentence with "… Table 3." contains the string and
    # comes first, and this would then count the tables after the PROSE.
    para = _caption_para(xml, caption)
    if para is None:
        raise AnchorError(f"no paragraph containing caption {caption!r}")
    found = [t for t in read_all(xml, view=view) if t.start > para.start()]
    if len(found) < count:
        raise AnchorError(
            f"caption {caption!r} is followed by {len(found)} table(s), "
            f"expected {count}")
    return found[:count]


def row_signature(table: Table, *, skip_header: bool = True
                  ) -> Counter[tuple[str, ...]]:
    """The multiset of a table's rows, as normalized cell tuples.

    Whitespace is collapsed and Word's save-time glyph substitutions are
    folded (the shared table, as everywhere here), so a round-trip
    through Word is not a changed row.

    A COUNTER, not a set: two identical rows are two rows, and a reorder
    that dropped one of them is exactly the kind of loss this exists to
    catch.
    """
    rows = table.rows[1:] if skip_header else table.rows
    return Counter(tuple(" ".join(normalize_glyphs(cell).split())
                         for cell in row) for row in rows)


@dataclass(frozen=True)
class RowsReport:
    """What :func:`rows_preserved` found. Falsy when rows changed."""

    lost: list[tuple[str, ...]]
    """Rows in `before` that `after` does not have — with multiplicity."""
    gained: list[tuple[str, ...]]
    """Rows in `after` that `before` did not have."""
    rows: int
    """How many rows were compared, on the `before` side."""

    @property
    def ok(self) -> bool:
        return not (self.lost or self.gained)

    def __bool__(self) -> bool:
        # it was truthy when the check PASSED, while refstyle's reports
        # were truthy when something CHANGED (REVIEW_2026-09-28 §2)
        raise no_truth(self, "`.ok`")

    def format(self) -> str:
        if self.ok:
            return f"rows preserved: {self.rows} row(s), same multiset"
        out = [(f"{len(self.lost)} row(s) LOST, {len(self.gained)} GAINED "
                f"(of {self.rows} compared)")]
        out += [f"  lost   {row}" for row in self.lost]
        out += [f"  gained {row}" for row in self.gained]
        return "\n".join(out)


def rows_preserved(before: Table, after: Table, *,
                   skip_header: bool = True) -> RowsReport:
    """Did `after` keep exactly `before`'s rows, in any order?

    The question a REORDER raises, and the one a rendered diff cannot
    answer: it reports "rows moved", which is what was asked for, so the
    eye passes over the row whose values slipped a column. Order is
    deliberately ignored — that is the edit being checked — and a cell
    that moved WITHIN its row still shows up, because the tuple changed.

    Reports which rows appeared and vanished rather than a bare False:
    on a 30-row table "these two are not the same" is the whole finding.
    """
    a, b = (row_signature(before, skip_header=skip_header),
            row_signature(after, skip_header=skip_header))
    return RowsReport(lost=sorted((a - b).elements()),
                      gained=sorted((b - a).elements()),
                      rows=sum(a.values()))


_SPACES = " \u00a0"
#: A comma followed by a space ends the number: "12, 13" is a list.
_LIST_COMMA_RE = re.compile(r",[ \u00a0]")


def _leading(text: str) -> str:
    """The number a cell's text starts with, as printed, or ""."""
    m = _NUM_RE.match(text)
    if not m:
        return ""
    shown = m.group(0)
    cut = _LIST_COMMA_RE.search(shown)
    if cut:
        shown = shown[:cut.start()]
    return shown.rstrip("," + _SPACES)


def _comma_role(shown: str) -> str | None:
    """What the comma in a printed number is, read from that number alone.

    ``"decimal"`` (``0,31``, ``12,5``, ``1 234,5``), ``"thousands"``
    (``1,234.5``, ``1,234,567``), ``"ambiguous"`` (``1,234`` — 1234 in an
    English table, 1.234 in a Russian one), or None for no comma.

    A thousands group is exactly three digits behind a head of one to
    three digits that does not start with zero, and it never shares a
    number with space grouping — so anything else with ONE comma is a
    decimal comma.
    """
    core = shown.lstrip("-−+")
    if "," not in core:
        return None
    if "." in core:
        return "thousands"
    head, *tails = core.split(",")
    if len(tails) > 1:
        return "thousands"
    if any(c in head for c in _SPACES):
        return "decimal"
    if (len(tails[0]) != 3 or not 1 <= len(head) <= 3
            or head.startswith("0")):
        return "decimal"
    return "ambiguous"


def decimal_mark(texts: Iterable[str]) -> str | None:
    """The decimal mark a set of cells uses — ``","``, ``"."`` or None.

    What a reader does with ``1,234``: look at the rest of the table. A
    ``0,31`` elsewhere says the commas are decimal; a ``1,234.5`` or a
    ``0.31`` says they are not. The majority decides; no evidence, or a
    tie, is None. Measured over 20,422 tables on 2026-09-23: 119 had an
    ambiguous number settled by a decimal comma beside it, and every one
    of the 70 left unsettled that was sampled was an English count table
    ("143,070") — so None reads as English.
    """
    comma = point = 0
    for text in texts:
        shown = _leading(text.strip())
        role = _comma_role(shown)
        if role == "decimal":
            comma += 1
        elif role == "thousands" or (role is None and "." in shown):
            point += 1
    if comma == point:
        return None
    return "," if comma > point else "."


def _check_decimal(decimal: str | None) -> None:
    if decimal not in (None, ",", "."):
        raise ValueError(f"decimal must be ',', '.' or None, not {decimal!r}")


def _comma_is_decimal(shown: str, decimal: str | None) -> bool:
    role = _comma_role(shown)
    return role == "decimal" or (role == "ambiguous" and decimal == ",")


def parse_number(text: str, *, decimal: str | None = None) -> float | None:
    """Leading numeric value of a cell, or None if it holds no number.

    Handles what these tables actually contain: a typographic minus
    (U+2212), a leading ``+``, thousands separators including the
    non-breaking kind, a trailing ``%``, and significance stars or
    bracketed p-values after the value (``-0.623** [0.038]``).

    A DECIMAL comma is read as one wherever the number itself says so —
    ``0,31`` is 0.31, ``1 234,5`` is 1234.5. It used to be stripped as a
    thousands separator, which made ``0,31`` 31.0 in every Russian table
    (backlog S1, 2026-09-18). Only ``1,234``-shaped numbers cannot tell
    from the string; `decimal` says which mark the table uses (see
    :func:`decimal_mark`), and without it they read as English.
    """
    _check_decimal(decimal)
    shown = _leading(text.strip())
    if not shown:
        return None
    raw = shown.replace("−", "-")
    for space in _SPACES:
        raw = raw.replace(space, "")
    raw = (raw.replace(",", ".") if _comma_is_decimal(shown, decimal)
           else raw.replace(",", ""))
    try:
        return float(raw)
    except ValueError:
        return None


def tolerance_for(decimals: int) -> float:
    """Comparison tolerance for a cell rendered to `decimals` places.

    Half of the last printed digit: a cell showing 0.31 could be anything
    in [0.305, 0.315), so that is the most the data may differ by before
    the rendering is genuinely wrong.
    """
    return float(0.5 * 10 ** -decimals)


def _row_at(table: Table, count: int, index: int, verb: str) -> int:
    """`index` as a row number from the top, negatives from the end.

    `set_row(t, -1, ...)` already meant the last row, because `trs[row]`
    says so; `clone_row(t, -1)` did not, because its splice reads
    ``trs[:index + 1]`` and `-1` makes that `trs[:0]` — the copy landed
    at the TOP of the table, above the header. `clone_row(t, -1,
    count=4)` is the natural spelling of that function's own motivating
    example ("a four-row block at the end") and it silently rewrote the
    head of the table instead.

    So the negative is resolved once, here, and out of range raises an
    `AnchorError` rather than reaching a list index — which the `>=`
    guards this replaces let a negative walk straight past.
    """
    at = index + count if index < 0 else index
    if not 0 <= at < count:
        raise AnchorError(f"table {table.index} has {count} rows, "
                          f"cannot {verb} row {index}")
    return at


def set_cell(xml: str, table: Table, row: int, col: int, text: str, *,
             flatten: bool = False) -> str:
    """Rewrite one cell's text, preserving its formatting.

    `col` is a CELL index, matching ``table.rows[row][col]`` — not a grid
    column. In a row with a merged cell the two differ; see
    :meth:`Table.grid_columns`.

    The cell keeps its own run properties: the new text goes into the
    first ``w:t`` and any others are blanked, so fonts, borders and
    shading survive — EXCEPT in the two shapes where that loses what a
    results table is made of (BACKLOG S2, Misconceptions W7, 770 cells):

    * a number with STARS, ``"0.017***"``, in a table that raises its
      stars: the number goes into the plain run and the stars into a
      superscript one — the cell's own, or one cloned from the number's
      properties when the cell had none (a coefficient that has just
      become significant, a blanked cell). A table whose stars print
      full size is left that way. Blanking the superscript run and
      putting the stars in the number printed them full size, and Word
      wrapped "0.017**" / "*" in every coefficient column of Table 4;
    * a cell of TWO lines of text — a coefficient over its standard
      error, as two paragraphs or one broken by ``<w:br/>``: refused,
      because one string cannot say what goes on which line, and
      blanking the second pulled the SE onto the coefficient's line and
      left an empty one. Use :func:`set_result`; or pass
      ``flatten=True`` to write the text on the FIRST line and blank the
      rest (stars still raised). A paragraph holding only spaces or an
      NBSP is not a line.

    No gate saw either: the cell TEXT reads back exactly as written.
    A table with tracked changes is refused, as :func:`update` refuses
    one: the row index counts the table as finally shown, and a written
    run can land inside a revision.
    """
    table = _fresh(xml, table, "set_cell")
    body = xml[table.start:table.end]
    _refuse_revisions(body, table, "set_cell")
    trs = list(rows_of(body))
    row = _row_at(table, len(trs), row, "set")
    tr = trs[row]
    tcs = list(cells_of(tr.group(0)))
    if col >= len(tcs):
        raise AnchorError(f"row {row} has {len(tcs)} cells, "
                          f"cannot set column {col}")
    tc = tcs[col]
    new_tc = _write_text(tc.group(0), text, flatten=flatten,
                         raises=_raises_stars(body),
                         where=f"row {row} col {col}")
    new_tr = tr.group(0)[:tc.start()] + new_tc + tr.group(0)[tc.end():]
    new_body = body[:tr.start()] + new_tr + body[tr.end():]
    return xml[:table.start] + new_body + xml[table.end:]


#: A result: the number, and the significance stars after it.
_STARS_RE = re.compile(rf"({_NUM_RE.pattern})(\*{{0,3}})")
_SUPERSCRIPT = '<w:vertAlign w:val="superscript"/>'
#: A line break inside a paragraph — not a page or column break.
_LINE_BREAK_RE = re.compile(r'<w:br\b(?![^>]*w:type="(?:page|column)")[^>]*/>')


def _refuse_revisions(body: str, table: Table, verb: str) -> None:
    if _has_revisions(body):
        raise AnchorError(
            f"table {table.index} contains tracked changes - {verb} the "
            f"clean build and rebuild the redline from it")


def _shows(xml: str) -> bool:
    """Does this fragment print anything? Spaces and NBSP do not count —
    Word fills an empty cell paragraph with an NBSP."""
    return bool(visible_text(xml).strip())


def _lines(cell: str) -> list[re.Match[str]]:
    """The cell's paragraphs that print something, in order."""
    return [m for m in PARA_RE.finditer(cell) if _shows(m.group(0))]


def _broken(para_xml: str) -> bool:
    """Two lines in ONE paragraph: text on both sides of a ``<w:br/>``."""
    return sum(_shows(piece) for piece in
               _LINE_BREAK_RE.split(para_xml)) > 1


def _raises_stars(body: str) -> bool:
    """Does this table print its significance stars as superscript?"""
    return any(_is_superscript(m.group(0)) and "*" in visible_text(m.group(0))
               for m in RUN_RE.finditer(body))


_P_EMPTY_RE = re.compile(r"<w:p\b([^>]*)/>")
#: An equation; `m:oMathPara` always holds one.
_OMATH_OPEN_RE = re.compile(r"<m:oMath\b")


def _ensure_run(cell: str) -> str:
    """`cell`, with a run to write into if it had no text node at all.

    A blank cell is usually ``<w:tc><w:tcPr/><w:p/></w:tc>`` — 9,360 of
    81,386 cells in a 150-manuscript sample — and `set_run_text` writes
    into an existing ``w:t`` or nowhere. So filling a cloned blank row
    returned the document unchanged, and `update` reported the cell as
    CHANGED (BACKLOG S2, 2026-09-25). The new run goes at the end of the
    first paragraph, in the paragraph MARK's run properties — what Word
    itself uses for text typed into an empty paragraph.
    """
    if _T_OPEN_RE.search(cell):
        return cell
    if _OMATH_OPEN_RE.search(cell):
        # Its text is in `m:t`, which is no `w:t`: the cell is an
        # EQUATION, not a blank one, and a grown run printed the formula's
        # characters again beside it as prose (HCW's equation tables —
        # caught by `tools/writer_oracle.py` on its first run). Before
        # the grown run, the write vanished silently instead.
        raise AnchorError(
            "the cell holds an equation and no text run — set_cell writes "
            "text; edit the formula through docxkit.equations")
    m = PARA_RE.search(cell)
    empty = _P_EMPTY_RE.search(cell)
    if empty is not None and (m is None or empty.start() < m.start()):
        cell = (cell[:empty.start()] + f"<w:p{empty.group(1)}></w:p>"
                + cell[empty.end():])
        m = PARA_RE.search(cell)
    if m is None:
        raise AnchorError("the cell has no paragraph to write into")
    para_xml = m.group(0)
    rpr = ""
    if (ppr := own_properties(para_xml, "pPr")) is not None:
        for name, lo, hi in _own_children(ppr[2]):
            if name == "rPr":
                mark = ppr[2][lo:hi]
                inner = own_properties(f"<w:r>{mark}</w:r>", "rPr")
                if inner is not None:
                    rpr = f"<w:rPr>{live_properties(inner[2])}</w:rPr>"
    run = f"<w:r>{rpr}<w:t></w:t></w:r>"
    close = m.end() - len("</w:p>")
    return cell[:close] + run + cell[close:]


def _keep_raised(para_xml: str, text: str, carried: str) -> str | None:
    """`text` into the line with its raised marker left in its own run,
    or None when the line is not that shape.

    `carried` is what `update` kept from the old cell after its number.
    When that is exactly what the line's superscript runs print — a note
    marker, ``12.3`` with a raised ``a`` — the new number goes into the
    plain run and those runs are not touched. Written through
    `set_run_text` instead, the whole of ``12.4a`` landed in the plain
    run and the marker's run was emptied: it printed full size, and the
    cell read back right (review of 2026-12-20). Stars have had this
    since `_fill_result`; nothing else that is raised did.
    """
    runs = _text_runs(para_xml)
    at = next((i for i, m in enumerate(runs)
               if not _is_superscript(m.group(0))), None)
    if at is None:
        return None
    raised = [m for m in runs[at + 1:] if _is_superscript(m.group(0))]
    marks = "".join(visible_text(m.group(0)) for m in raised)
    if not marks or marks != carried.strip() or not text.endswith(marks):
        return None
    head = text[:len(text) - len(marks)]
    out, last = [], 0
    for i, m in enumerate(runs):
        if m in raised:
            continue
        out += [para_xml[last:m.start()],
                set_run_text(m.group(0), head if i == at else "")]
        last = m.end()
    return "".join(out) + para_xml[last:]


def _write_text(cell: str, text: str, *, flatten: bool, raises: bool,
                where: str, carried: str = "") -> str:
    """One cell rewritten to `text` — the writer `set_cell`, `set_row` and
    `update` share (review of 2026-09-24: `c79bea3` fixed `set_cell` and
    left the other two writing every cell through `set_run_text`).

    `raises`: the table prints its stars as superscript, so a star run is
    cloned where the cell has none. See :func:`set_cell` for the rules.
    `carried`: the suffix `update` kept from the old cell, so a raised
    marker that is that suffix stays raised (:func:`_keep_raised`).
    """
    if text:
        cell = _ensure_run(cell)
    lines = _lines(cell)
    if (len(lines) > 1 or any(_broken(m.group(0)) for m in lines)) \
            and not flatten:
        shown = " / ".join(visible_text(m.group(0)).strip()[:20]
                           for m in lines)
        raise AnchorError(
            f"{where} holds more than one line of text ({shown!r}); one "
            f"string cannot say what goes on which — use "
            f"tables.set_result(..., se=...), or flatten=True")
    result = _STARS_RE.fullmatch(text)
    target = lines[0] if lines else next(
        (m for m in PARA_RE.finditer(cell) if _text_runs(m.group(0))), None)
    if target is None:
        return set_run_text(cell, text)
    if result is None or not (
            _superscript_runs(target.group(0))
            or (raises and result.group(2))):
        # Into the printing LINE's own paragraph, not the cell's first
        # text node: a cell laid out as an NBSP spacer over its value has
        # the spacer's `w:t` first, and writing there moved the number up
        # a line and blanked the one that printed — while the cell's text
        # read back right, so no gate saw it (BACKLOG S2, 2026-09-29). A
        # spacer below the line is left as it is too.
        kept = _keep_raised(target.group(0), text, carried)
        filled = kept if kept is not None else set_run_text(
            target.group(0), text)
    else:
        filled = _fill_result(target.group(0), result.group(1),
                              result.group(2), clone=raises)
    before, after = cell[:target.start()], cell[target.end():]
    if flatten:                  # one line: every other line's words go
        before, after = set_run_text(before, ""), set_run_text(after, "")
    return before + filled + after


def _is_superscript(run_xml: str) -> bool:
    own = own_properties(run_xml, "rPr")
    return own is not None and 'w:val="superscript"' in live_properties(
        own[2]) and "<w:vertAlign" in live_properties(own[2])


#: A text node's opening tag; `\b` so `<w:tab/>` is not one.
_T_OPEN_RE = re.compile(r"<w:t\b")


def _text_runs(para_xml: str) -> list[re.Match[str]]:
    return [m for m in RUN_RE.finditer(para_xml)
            if _T_OPEN_RE.search(m.group(0))]


def _superscript_runs(para_xml: str) -> list[re.Match[str]]:
    return [m for m in _text_runs(para_xml) if _is_superscript(m.group(0))]


def _run_like(run_xml: str, text: str, *, raised: bool) -> str:
    """A NEW run with `run_xml`'s own live properties and only `text`.

    Properties, not the run: copying the whole run carried its `w:tab`,
    `w:br`, `w:noBreakHyphen` or note reference into the clone, so the
    stars printed at the next tab stop or a reference was duplicated —
    and the text read back right every time (review of 2026-09-24).
    `live_properties` leaves any tracked-change record behind.
    """
    own = own_properties(run_xml, "rPr")
    rpr = f"<w:rPr>{live_properties(own[2])}</w:rPr>" if own else ""
    run = set_run_property(f"<w:r>{rpr}<w:t></w:t></w:r>", "vertAlign",
                           _SUPERSCRIPT if raised else "")
    return set_run_text(run, text)


def _fill_result(para_xml: str, number: str, stars: str, *,
                 clone: bool = True) -> str:
    """`number` into the first plain run, `stars` into the first
    superscript run AFTER it, every other text run blanked.

    With no superscript run after the number, the stars get a new one in
    the number's properties (`clone`), or go into the number's own run
    when the table prints its stars full size. A superscript run BEFORE
    the number — a leading note marker — is not the star run: writing
    the stars there printed ``**0.017``. A line with no plain run at all
    gets one, in the first run's properties lowered.
    """
    runs = _text_runs(para_xml)
    at = next((i for i, m in enumerate(runs)
               if not _is_superscript(m.group(0))), None)
    sup = next((m for m in runs[at + 1:] if _is_superscript(m.group(0))),
               None) if at is not None else None
    plain = runs[at] if at is not None else None
    grow = ""
    if plain is None:
        if not runs:
            raise AnchorError("the cell's line has no run to write into")
        grow = _run_like(runs[0].group(0), number, raised=False)
    out, last = [], 0
    for m in runs:
        run = m.group(0)
        if m is plain:
            new = set_run_text(run, number if sup or clone or not stars
                               else number + stars)
            if sup is None and stars and clone:
                new += _run_like(run, stars, raised=True)
        elif m is sup:
            new = set_run_text(run, stars)
        else:
            new = set_run_text(run, "")
        out += [para_xml[last:m.start()], new]
        last = m.end()
    if grow:
        stars_run = _run_like(runs[0].group(0), stars, raised=True) \
            if stars else ""
        out.append(grow + stars_run)
    return "".join(out) + para_xml[last:]


def _is_italic(run_xml: str) -> bool:
    own = own_properties(run_xml, "rPr")
    return own is not None and re.search(
        r'<w:i(?:\s+w:val="(?:1|true|on)")?\s*/>',
        live_properties(own[2])) is not None


#: Everything a blank line may hold after its `w:pPr`: runs of nothing
#: but properties and empty text.
_BLANK_RUNS_RE = re.compile(
    r"(?:<w:r(?:\s[^>]*)?>"
    r"(?:<w:rPr\b[^>]*(?<!/)>(?:(?!</?w:r\b).)*?</w:rPr>|<w:rPr\b[^>]*/>)?"
    r"(?:<w:t(?:\s[^>]*)?(?<!/)>\s*</w:t>|<w:t(?:\s[^>]*)?/>)*</w:r>)+",
    re.DOTALL)


def _line_settings(para: str) -> str:
    """A paragraph's own live ``w:pPr`` children, for comparing two
    lines of one cell: without the paragraph mark's ``w:rPr``, which an
    empty paragraph often has to itself. The rsid stamps are on the
    ``w:p`` tag and so are not read at all. "" for no ``w:pPr`` and for
    an empty one alike.
    """
    own = own_properties(para, "pPr")
    if own is None:
        return ""
    inner = live_properties(own[2])
    return "".join(inner[s:e] for tag, s, e in _own_children(inner)
                   if tag != "rPr")


def _blank_line_below(cell: str, first: re.Match[str]
                      ) -> tuple[int, int] | None:
    """Where the runs of the cell's blank SE line are, or None.

    The line is the first of the cell's OWN paragraphs after `first`
    that has a run to write into. Own: a paragraph of a table nested in
    the cell is that table's, and the search walked into one and wrote
    the SE there. And blank all through — empty runs and nothing else —
    because its runs are about to be replaced: a bookmark, a break or a
    drawing beside them would go too, so such a paragraph is no
    candidate and the caller adds a line, as it always did (recheck of
    2026-12-20).

    And set as `first` is (`_line_settings`). The SE keeps the reused
    paragraph's properties, so in a blank line that is an exact 1 pt
    spacer, or left-aligned under a centred number, it printed in a
    1 pt uncentred line (second recheck, same day). Such a paragraph is
    a spacer, not the SE's line: None.
    """
    start = first.end()
    nested = element_spans(cell[start:], "tbl")
    for m in PARA_RE.finditer(cell, start):
        if any(s <= m.start() - start < e for s, e in nested):
            continue
        para = m.group(0)
        if not _text_runs(para):
            continue
        ppr = own_properties(para, "pPr")
        at = ppr[1] if ppr else para.index(">") + 1
        end = len(para) - len("</w:p>")
        if (_BLANK_RUNS_RE.fullmatch(para, at, end) is None
                or _line_settings(para) != _line_settings(first.group(0))):
            return None
        return m.start() + at, m.start() + end
    return None


def _fill_se(para_xml: str, se: str) -> str:
    """The standard error into its line, each run keeping its ROLE.

    The house line is ``(`` upright, the SE italic, ``)`` upright, and
    Word splits it into as many runs as it likes — ``['(', '0.0', '10',
    ')']``, a trailing space. Choosing the shape by counting three runs
    wrote ``(se)`` into the upright ``(`` run whenever the count was
    anything else, and the SE lost its italic: 13 of 42 in Misconceptions
    Table 6, copied from the paper's own `write_cell`. So: the first run
    holding ``(`` keeps ``(``, the last holding ``)`` keeps ``)``, and the
    SE goes into the first run between them — italic when one is. Any
    other shape gets ``(se)`` in its first run, as before.
    """
    runs = _text_runs(para_xml)
    texts = [visible_text(m.group(0)) for m in runs]
    open_at = next((i for i, t in enumerate(texts) if "(" in t), None)
    close_at = next((i for i in reversed(range(len(texts)))
                     if ")" in texts[i]), None)
    fill: dict[int, str]
    if open_at is not None and close_at is not None \
            and close_at - open_at > 1:
        middle = range(open_at + 1, close_at)
        se_at = next((i for i in middle if _is_italic(runs[i].group(0))),
                     open_at + 1)
        fill = {open_at: "(", se_at: se, close_at: ")"}
    else:
        fill = {0: f"({se})"}
    out, last = [], 0
    for i, m in enumerate(runs):
        out += [para_xml[last:m.start()],
                set_run_text(m.group(0), fill.get(i, ""))]
        last = m.end()
    return "".join(out) + para_xml[last:]


def set_result(xml: str, table: Table, row: int, col: int, number: str, *,
               stars: str = "", se: str | None = None) -> str:
    """Write an estimate into a results cell: number, stars, standard error.

    The number goes into the first line's plain run and the stars into
    its superscript run (cloned from the number's when the cell had no
    stars), so they print raised whatever the cell held before. With
    `se`, the second line gets it — "(", se, ")" across three runs, or
    "(se)" in one — and a cell with ONE line gains a second, in the first
    line's paragraph and run properties — unless the paragraph below it
    is there and blank (never filled, or emptied by ``flatten``), which
    is then the SE line and is written into. Without `se`, a second
    line is left as it was.

    Upstreamed from Misconceptions' `write_cell` (W7, 2026-09-24), which
    `set_cell` could not replace: it wrote Tables 4-6, B1 and B2 with the
    stars full size and the SE line emptied.

    The lines are the paragraphs that PRINT something — an empty spacer
    between coefficient and SE is not the SE line, and writing by raw
    paragraph index left the old SE printing under the new one. Refused:
    a cell of more than two lines, one whose lines are broken by
    ``<w:br/>`` inside a paragraph (the SE would be blanked or stranded),
    and a table with tracked changes (see :func:`set_cell`).
    """
    if stars.strip("*"):
        raise ValueError(f"set_result: stars are asterisks, not {stars!r}")
    table = _fresh(xml, table, "set_result")
    body = xml[table.start:table.end]
    _refuse_revisions(body, table, "set_result")
    trs = list(rows_of(body))
    row = _row_at(table, len(trs), row, "set")
    tr = trs[row]
    tcs = list(cells_of(tr.group(0)))
    if col >= len(tcs):
        raise AnchorError(f"row {row} has {len(tcs)} cells, "
                          f"cannot set column {col}")
    tc = tcs[col]
    cell = _ensure_run(tc.group(0))
    lines = _lines(cell)
    where = f"row {row} col {col}"
    if len(lines) > 2 or any(_broken(m.group(0)) for m in lines):
        shown = " / ".join(visible_text(m.group(0)).strip()[:20]
                           for m in lines)
        raise AnchorError(
            f"{where}: not a number over its standard error ({shown!r}) — "
            f"lines broken inside a paragraph, or more than two")
    first = lines[0] if lines else next(
        (m for m in PARA_RE.finditer(cell) if _text_runs(m.group(0))), None)
    if first is None:
        raise AnchorError(f"{where} has no run to write into")
    new_first = _fill_result(first.group(0), number, stars)
    if se is None:
        new_tc = cell[:first.start()] + new_first + cell[first.end():]
    elif len(lines) > 1:
        second = lines[1]
        new_tc = (cell[:first.start()] + new_first
                  + cell[first.end():second.start()]
                  + _fill_se(second.group(0), se) + cell[second.end():])
    else:
        runs = _text_runs(first.group(0))
        plain = next((m for m in runs if not _is_superscript(m.group(0))),
                     runs[0])
        se_run = _run_like(plain.group(0), f"({se})", raised=False)
        blank = _blank_line_below(cell, first)
        if blank is not None:
            # There and BLANK — a coefficient not estimated before, or
            # an SE `flatten` emptied — so it is the SE line. Counting
            # only lines that print, the cell "had no second line", a
            # new paragraph went in under the first and the blank one
            # stayed below: three paragraphs, a row one line taller
            # (review of 2026-12-20). It gets the run a NEW line would:
            # its own runs are a spacer's, and say nothing about an SE.
            at, end = blank
            new_tc = (cell[:first.start()] + new_first
                      + cell[first.end():at] + se_run + cell[end:])
        else:
            ppr = own_properties(first.group(0), "pPr")
            props = f"<w:pPr>{live_properties(ppr[2])}</w:pPr>" if ppr else ""
            new_tc = (cell[:first.start()] + new_first
                      + f"<w:p>{props}{se_run}</w:p>" + cell[first.end():])
    new_tr = tr.group(0)[:tc.start()] + new_tc + tr.group(0)[tc.end():]
    new_body = body[:tr.start()] + new_tr + body[tr.end():]
    return xml[:table.start] + new_body + xml[table.end:]


def _rows_replaced(xml: str, table: Table, rows: list[str]) -> str:
    """The document with this table's `w:tr` elements replaced by `rows`.

    `rows` has one entry per row, in order: the markup that takes that
    row's place, which is two rows' worth where one is being copied.

    Each row is written into its OWN span, not the table's rows into the
    span from the first `w:tr` to the last. That was one splice, and it
    assumed the rows stood side by side: a row inside a content control
    (``w:sdt``) has the control's opening tags between it and the row
    above, and the splice wrote over them — the result had a closing
    ``</w:sdt>`` and no opening one (BACKLOG S4, 2026-09-29). The spans
    are written from the LAST back, so every offset still to be used is
    in front of every write.
    """
    body = xml[table.start:table.end]
    trs = list(rows_of(body))
    if not trs:
        raise AnchorError(f"table {table.index} has no rows to write")
    for tr, new in reversed(list(zip(trs, rows, strict=True))):
        body = body[:tr.start()] + new + body[tr.end():]
    return xml[:table.start] + body + xml[table.end:]


def _tracked_row(tr: str) -> bool:
    """Is the ROW itself a tracked insertion or deletion?

    Word records that as ``w:ins`` or ``w:del`` in the row's own
    ``w:trPr``; a view then shows one row fewer than the document has.
    Two shapes hid such a row from the first version of this, and the
    wrong row was then copied without an error (second recheck of
    2026-12-20):

    - ``CT_Row`` is ``(tblPrEx, trPr, cells)``, so ``w:trPr`` is not
      always the first child. It is looked for ahead of the first cell,
      as `_xml.grid_before` looks.
    - The deletion may be recorded cell by cell — ``w:cellDel`` in
      every ``w:tcPr`` and nothing on the row. A row ALL of whose cells
      are deleted, or all inserted, is one too. One such cell is a
      column changing, and no row comes or goes.
    """
    found = list(cells_of(tr))
    cells = [tc.group(0) for tc in found]
    spans = element_spans(tr[:found[0].start()] if found else tr, "trPr")
    if spans:
        s, e = spans[0]
        head = tr[s:e]
        inner = "" if head.endswith("/>") else head[
            head.index(">") + 1:-len("</w:trPr>")]
        if any(own_child(inner, mark) is not None for mark in ("ins", "del")):
            return True
    props = [own_properties(tc, "tcPr") for tc in cells]
    return bool(cells) and any(
        all(pr is not None and own_child(pr[2], mark) is not None
            for pr in props) for mark in ("cellDel", "cellIns"))


def _vmerges(tr: str) -> dict[int, bool]:
    """The row's ``w:vMerge`` cells by grid column: True where the cell
    CONTINUES a merge, False where it starts one.

    Read from each cell's own live properties (`_xml.own_child`), so
    neither a nested table's merge nor the one a ``w:tcPrChange``
    remembers is this row's.
    """
    out: dict[int, bool] = {}
    col = grid_before(tr)
    for tc in cells_of(tr):
        own = own_properties(tc.group(0), "tcPr")
        merge = own_child(own[2], "vMerge") if own is not None else None
        if merge is not None:
            out[col] = 'w:val="restart"' not in merge
        col += cell_span(tc.group(0))
    return out


def _tied_rows(trs: Sequence[str]) -> set[int]:
    """The rows a vertical merge ties to a neighbour.

    A continuing cell ties its row to the one above. A cell that STARTS
    a merge ties its row only if the row below continues it in the same
    grid column: Word leaves ``w:val="restart"`` on a cell whose merge
    was split again, and a merge of one row has nothing to be parted
    from (recheck of 2026-12-20).
    """
    merges = [_vmerges(tr) for tr in trs]
    tied = {i for i, row in enumerate(merges) if any(row.values())}
    tied |= {i for i, row in enumerate(merges[:-1])
             if any(merges[i + 1].get(col) for col in row)}
    return tied


def reorder_rows(xml: str, table: Table, key: Callable[[list[str]], Any], *,
                 header: int = 1, last: Collection[str] = ()) -> str:
    """Permute a table's data rows by `key`, and PROVE nothing else moved.

    "Apply one country order to Tables 1, 3, 4, 5, A3 and A4" is an
    ordinary referee ask, and it was `w:tr` surgery every time: ~40 lines
    of regex per paper, with the gate written again beside it.

    `key` is called with the row's CELL TEXT — ``key=lambda c:
    order.index(c[0])`` is the usual form. `header` is how many leading
    rows stay put; `last` names the leading cell values that stay at the
    BOTTOM, which is where a total or an "all countries" row lives.

    The gate is the reason this is worth sharing. Row COUNT is preserved
    by any bug that swaps two cells, so it proves nothing; the multiset
    of every row's cells is not, and :func:`rows_preserved` compares it
    before and after. "No value changed, only the order" is then a
    claim rather than a hope.

    **Everything here speaks the table's own `view`.** `key` is called
    with the cell text as the CALLER read it, and the check re-reads the
    result the same way. Both used to take the default `final` whatever
    had been asked for, so a table read with ``view="original"`` — which
    `by_caption` and `tables_after` both offer — was permuted on one
    side of the tracked changes and audited against the other. The
    permutation was correct and the audit said ``2 row(s) LOST, 2
    GAINED``; two cells inside a ``w:ins`` was enough to produce it.

    **A row the view HIDES does not move, and does not stop the sort.**
    A row-level revision — ``w:del`` in ``trPr``, or ``w:ins`` read as
    ``original`` — means the document has one more row than the view
    does, and pairing the two lists by index would move the wrong rows
    while still passing the multiset check below. This refused instead,
    and told the caller to re-read, which reproduces the same mismatch:
    it is a property of the view, not a stale handle. So the lists are
    PAIRED, by :func:`revisions.rows_in_view` — the transform only ever
    drops rows, so its per-row answer is the mapping — and the hidden
    row keeps the slot it has. `header` counts the rows the CALLER can
    see, which is the only reading that survives a deleted row above the
    header.

    **Rows a vertical merge ties are not parted.** A ``w:vMerge`` cell
    belongs with the rows above or below it, and a continuation cell is
    empty, so a sort that moved "Poland" out from under "Europe" passed
    the multiset gate with every group label now over the wrong rows.
    A reorder that would move anything in a table whose movable rows
    hold one is refused (review of 2026-12-20).

    **A rule moves with its row.** Borders are cell properties, so the
    closing rule under the last row, or the rule opening a panel, goes
    wherever that row goes. Reorder first and rule afterwards
    (:func:`booktabs`), or rule again.
    """
    table = _fresh(xml, table, "reorder_rows")
    body = xml[table.start:table.end]
    trs = [tr.group(0) for tr in rows_of(body)]
    shown = rows_in_view(body, table.view)
    if len(shown) != len(trs) or sum(shown) != len(table.rows):
        # Not reachable through a row-level revision any more — those
        # are what `shown` accounts for. This is the transform and the
        # row walk disagreeing about what a row is, which is a defect
        # here rather than anything the caller can act on.
        raise AnchorError(
            f"table {table.index} has {len(trs)} rows in the document and "
            f"{len(table.rows)} in the {table.view} view, and they could "
            f"not be paired ({sum(shown)} of the document's rows are in "
            f"that view) — this is a docxkit bug, not a stale handle")
    # Where a MOVABLE row may land: the slots holding a visible row past
    # the header. Everything else — the header, and every row the view
    # hides — stays exactly where it is.
    slots, seen = [], 0
    for i, visible in enumerate(shown):
        if visible:
            if seen >= header:
                slots.append(i)
            seen += 1
    movable, cells = [trs[i] for i in slots], table.rows[header:]
    tail = [i for i, c in enumerate(cells) if c and c[0] in last]
    order = [i for i in range(len(movable)) if i not in tail]
    order.sort(key=lambda i: key(cells[i]))
    if [movable[i] for i in order + tail] != movable:
        tied = min(_tied_rows(trs) & set(slots), default=None)
        if tied is not None:
            raise AnchorError(
                f"reordering table {table.index} would part rows a "
                f"vertical merge ties together: document row {tied} holds "
                f"a w:vMerge cell, and the cell it continues (or the ones "
                f"continuing it) would be left under another row. Unmerge "
                f"the column, or reorder the groups by hand")
    rows = list(trs)
    for slot, i in zip(slots, order + tail, strict=True):
        rows[slot] = movable[i]
    # The RAW gate, and it is not the one below: `rows_preserved` reads
    # the view, where a hidden row is not there to be counted, so a row
    # this loop dropped or duplicated would pass it as "a correct sort
    # of the visible rows". Unreachable while the loop above only
    # ASSIGNS — kept because the bug it names (building `rows` from
    # `slots` alone, and losing every hidden row) is one refactor away,
    # and nothing else in this function would see it.
    if sorted(rows) != sorted(trs):    # pragma: no cover - defensive
        raise AnchorError(
            f"reordering table {table.index} did not permute its "
            f"document rows: {len(trs)} in, {len(rows)} out, and the "
            f"multiset differs")
    out = _rows_replaced(xml, table, rows)
    moved = read_all(out, view=table.view)[table.index]
    if not (report := rows_preserved(table, moved, skip_header=False)).ok:
        raise AnchorError(
            f"reordering table {table.index} changed its rows, not just "
            f"their order:\n{report.format()}")
    return out


#: What a COPY of a row must not repeat: the range markers
#: (`_xml._MARKER_TAG_RE`) and the runs holding a reference. Each anchor
#: names something that exists once — a bookmark, a comment's range, a
#: note — so a verbatim copy defines the name twice, or points a second
#: marker at one comment or note: cloning a paragraph six times on DSI took
#: 11 comment ranges to 17 against 11 comments, and Word reported
#: unreadable content.
_COPY_REF_RE = re.compile(
    r"<w:(?:commentReference|footnoteReference|endnoteReference)\b")
#: The paragraph ids, which Word does tolerate twice — 26 of 1,863 corpus
#: manuscripts carry a duplicate, several saved by Word itself (measured
#: 2026-10-31) — so they are dropped from the copy, for Word to mint on
#: save, rather than linted.
_COPY_ID_RE = re.compile(r'\s+w14:(?:paraId|textId)="[^"]*"')


def _as_copy(tr: str) -> str:
    """Row markup `tr` as a NEW row: no ids or anchors of the original's."""
    tr = _MARKER_TAG_RE.sub("", _COPY_ID_RE.sub("", tr))
    return RUN_RE.sub(
        lambda m: "" if _COPY_REF_RE.search(m.group(0)) else m.group(0), tr)


def clone_row(xml: str, table: Table, index: int, *, count: int = 1) -> str:
    """Copy row `index` `count` times, immediately after it.

    The other half of "add a four-row benchmark block to Table 1": a new
    row has to come from somewhere, and building one from nothing means
    inventing the cell properties — borders, shading, widths, the
    `w:tblHeader` mark — that make it look like the table it joins.
    Copying the row above inherits all of them.

    The copy carries the source row's TEXT too. Fill it with
    :func:`set_row`, which is why that takes a whole row of values: a
    cloned row half-filled is the old numbers under a new label.

    It does NOT carry what names the original: the copy's paragraphs lose
    their ``w14:paraId``/``w14:textId`` (Word mints new ones on save), and
    its bookmarks, comment ranges, comment marks and footnote or endnote
    marks are dropped. Copied verbatim they were duplicates — a bookmark
    defined twice, a second marker for one comment or note — and the
    caller stripped them by hand (BiH elderly poverty, 2026-10-27).

    Negative `index` counts from the bottom, so ``clone_row(t, -1,
    count=4)`` is the block above spelled without counting the rows.

    Offsets move, so re-read the table before the next call — the
    freshness guard says so if you forget. Two tracked changes are
    refused: a tracked-inserted or -deleted ROW anywhere in the table,
    and any revision inside the row being copied. A revision elsewhere
    in the table is no obstacle.
    """
    table = _fresh(xml, table, "clone_row")
    if count < 1:
        raise AnchorError(f"clone_row: count must be at least 1, not {count}")
    body = xml[table.start:table.end]
    # `index` counts `table.rows`, which is a VIEW, and is applied below
    # to the document's rows: with a tracked-deleted row above it the
    # row copied was not the row asked for, and the copy of a deleted
    # row changes nothing a reader of the final text sees (review of
    # 2026-12-20). The copy would also repeat the revision's `w:id`.
    # Those two arguments are the whole refusal. A formatting record or
    # a retyped word in a row that is NOT copied makes no index drift
    # and repeats no id, and refusing the table for one stopped an
    # ordinary append to any table somebody had resized a cell of
    # (recheck of 2026-12-20).
    trs = [tr.group(0) for tr in rows_of(body)]
    tracked = next((i for i, row in enumerate(trs) if _tracked_row(row)),
                   None)
    if tracked is not None:
        raise AnchorError(
            f"table {table.index} contains tracked changes to its rows - "
            f"row {tracked} is a tracked insertion or deletion, so a row "
            f"number read from one view names another row of the document. "
            f"clone_row in the clean build and rebuild the redline from it")
    index = _row_at(table, len(trs), index, "clone")
    if _has_revisions(trs[index]):
        raise AnchorError(
            f"table {table.index}: row {index} holds tracked changes, and "
            f"a copy of it would repeat each revision's w:id - clone_row "
            f"in the clean build and rebuild the redline from it")
    rows = list(trs)
    rows[index] = trs[index] + _as_copy(trs[index]) * count
    return _rows_replaced(xml, table, rows)


def set_row(xml: str, table: Table, row: int,
            values: Sequence[object], *, flatten: bool = False) -> str:
    """Write a whole row's cells, keeping each cell's formatting.

    One call per ROW, not per cell, and deliberately: a cloned row holds
    the values it was copied from, so filling three of its four cells
    leaves the fourth reading as the row above — true, plausible, and
    wrong. Passing the row states what every cell now says.

    `None` leaves a cell alone, for the row that legitimately repeats a
    value — and it is the ONLY way to leave one alone, because a short
    sequence is refused rather than zipped off the end. Negative `row`
    counts from the bottom.

    Each cell is written as :func:`set_cell` writes one — its own run
    properties kept, stars raised in a table that raises them, a
    two-line cell refused unless `flatten` — so a value split across
    runs does not keep its old tail hanging off the new one.
    """
    table = _fresh(xml, table, "set_row")
    body = xml[table.start:table.end]
    _refuse_revisions(body, table, "set_row")
    raises = _raises_stars(body)
    trs = list(rows_of(body))
    row = _row_at(table, len(trs), row, "set")
    tr = trs[row].group(0)
    tcs = list(cells_of(tr))
    if len(values) > len(tcs):
        raise AnchorError(
            f"row {row} has {len(tcs)} cells and {len(values)} values were "
            f"given — a merged cell makes a row SHORTER than the grid is "
            f"wide, and Table.grid_columns converts deliberately")
    # And SHORT is the same refusal from the other side: the trailing
    # cells would keep whatever the row was cloned from, which is the
    # half-filled row this function exists to prevent. `None` is the way
    # to leave one alone, and it says so at the call site.
    if len(values) < len(tcs):
        raise AnchorError(
            f"row {row} has {len(tcs)} cells and only {len(values)} "
            f"value(s) were given — the rest would keep the values they "
            f"were cloned from. Pass None for the cells that stay.")
    for col, (tc, value) in reversed(list(enumerate(
            zip(tcs, values, strict=True)))):
        if value is None:
            continue
        tr = (tr[:tc.start()]
              + _write_text(tc.group(0), str(value), flatten=flatten,
                            raises=raises, where=f"row {row} col {col}")
              + tr[tc.end():])
    rows = [t.group(0) for t in trs]
    rows[row] = tr
    return _rows_replaced(xml, table, rows)


def to_frame(table: Table, *, header_row: int = 0) -> Any:
    """The table as a pandas DataFrame (pandas imported only if used)."""
    import pandas as pd  # type: ignore[import-untyped]

    head = table.rows[header_row]
    data = table.rows[header_row + 1:]
    width = len(head)
    padded = [row[:width] + [""] * (width - len(row)) for row in data]
    return pd.DataFrame(padded, columns=head)


# ------------------------------------------------- rebuild from data --------
# The inverse of to_frame: results tables are regenerated from Stata or
# Python output every revision round, and each paper had its own splice
# script for it. The engine half — write the values, keep the formatting,
# refuse what does not fit, report what moved — is the same everywhere;
# WHICH table and WHICH decimals are the paper's business.


class CellChange(NamedTuple):
    """One cell :func:`update` rewrote.

    `moved` compares the incoming DATA against the old printed value, so
    it sizes the jump before rounding. There is deliberately no
    within-tolerance flag: a numeric cell's text only changes when the
    data crossed a rounding boundary, which by construction exceeds
    :func:`tolerance_for` — so "changed but within tolerance" is a
    near-empty class, and a flag that is almost always true reads as
    information while carrying none. The report being non-empty when you
    expected identical data IS the finding; `moved` tells you which
    jumps deserve reading.
    """

    row: int
    col: int
    old: str
    new: str
    moved: float | None      # |data - old printed value|, None if either
    #                          side holds no number


def _render_value(old: str, value: object, *,
                  decimal: str | None = None) -> str:
    """`value` as this cell prints it.

    A number takes the OLD text's printed shape — decimal places and
    decimal mark, thousands separators, the typographic minus, an
    explicit plus sign, the bracket it opens with (``(0.047)``,
    ``[0.038]``) and any suffix after the number (significance stars,
    ``%``, a bracketed standard error) — so a regenerated 0.3171 lands
    in a cell showing "0.32**" as "0.32**", not as a 16-digit float
    that torpedoes the layout, and in a cell showing "0,32**" as
    "0,32**". Strings are written verbatim; None empties the cell, and
    so does NaN, which is how a DataFrame spells a missing value; an
    infinity is refused (:func:`_missing_as_none`). `decimal` settles a
    ``1,234``-shaped old value, as in :func:`parse_number`.
    """
    _check_decimal(decimal)
    value = _plain_number(value)
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if not isinstance(value, int | float):
        raise TypeError(f"cell value must be str, number or None, "
                        f"not {type(value).__name__}")
    if isinstance(value, float) and not math.isfinite(value):
        # what `update` settles before it gets here, for a direct caller
        if math.isnan(value):
            return ""
        raise ValueError(f"cell value {value!r} is not a finite number")
    opened, shown, suffix = _shape(old)
    if not shown:
        # the old cell shows no number to copy the shape of
        return f"{value:g}"
    comma_decimal = _comma_is_decimal(shown, decimal)
    mark = "," if comma_decimal else "."
    whole, _, frac = shown.partition(mark)
    decimals = len(frac)
    group = next((c for c in ("," if not comma_decimal else "") + _SPACES
                  if c in whole), "")
    text = f"{value:,.{decimals}f}" if group else f"{value:.{decimals}f}"
    # Python writes "," and "."; swap in the cell's own marks in one pass.
    text = text.translate({ord(","): group, ord("."): mark})
    if not whole.lstrip("-−+") and abs(value) < 1:
        # ".25": the cell prints no leading zero, so neither does this
        text = text.replace("0" + mark, mark, 1)
    if "−" in shown:
        text = text.replace("-", "−")
    if shown.startswith("+") and value > 0:
        text = "+" + text
    return opened + text + suffix


#: The bracket a standard error, a p-value or a t-statistic opens with.
_OPEN_BRACKET_RE = re.compile(r"[(\[]\s*")


def _shape(old: str) -> tuple[str, str, str]:
    """A cell's text as (opening bracket, number as printed, the rest).

    The number is "" when the cell shows none, and then the other two
    are too. The bracket is part of the shape: a standard error on its
    own row is ``(0.047)``, which opens with no number at all, so it
    was written by the no-shape fallback — ``0.0512`` for 0.0512,
    brackets gone, at the float's own precision (review of 2026-12-20).
    A bracket that opens no number, ``(a)``, is no shape.
    """
    old = old.strip()
    opening = _OPEN_BRACKET_RE.match(old)
    opened = opening.group(0) if opening else ""
    shown = _leading(old[len(opened):])
    if not shown:
        return "", "", ""
    return opened, shown, old[len(opened) + len(shown):]


#: A number that starts a token: not the 2 of "km2", not the digits
#: after a point.
_ANOTHER_NUMBER_RE = re.compile(r"(?<![\w.])(?:\d|\.\d)")
#: What ties a second number to the first as a PAIR: a list or range
#: mark between them (comma, semicolon, slash, plus-minus, a hyphen or
#: any dash, "to", "of"), or nothing but spaces.
_PAIRED_RE = re.compile(
    r"(?:\s*(?:[,;/\u00b1\u2010-\u2015\u2212-]|(?:to|of)\b)\s*|\s+)"
    r"[-\u2212+]?(?:\d|\.\d)")


def _first_line_unraised(cell: str) -> str:
    """The text of the cell's first printing paragraph, without the runs
    that are raised or lowered.

    What `_shows_two_numbers` may look at. A note marker is a NUMBER in
    most journals and sits in a ``w:vertAlign`` run after the value; a
    second paragraph is the standard error, which has a refusal of its
    own (`_write_text`). Neither is a second number of a pair.
    """
    lines = _lines(cell)
    if not lines:
        return ""
    out = []
    for run in RUN_RE.finditer(lines[0].group(0)):
        own = own_properties(run.group(0), "rPr")
        if own is None or own_child(own[2], "vertAlign") is None:
            out.append(visible_text(run.group(0)))
    return "".join(out)


def _shows_two_numbers(cell: str) -> bool:
    """Does the cell print a PAIR: a second value tied to the one it
    leads with?

    An interval, a range, a list: ``[0.12, 0.45]``, ``0.12-0.45``,
    ``0.32 ± 0.05``, ``3 of 12``. Given ONE number, `_render_value`
    wrote it over the first and kept the rest as the "suffix" —
    ``[0.36, 0.45]``, half new and half old and as plausible as the
    truth (recheck of 2026-12-20).

    Tied means one of two things, and nothing looser — the first cut of
    this took any later digit for a second number and refused
    ``0.32**`` with a note marker 1 and ``12.5 per 1000`` (second
    recheck, same day):

    - the second number follows the first across a list or range mark,
      or across spaces alone (`_PAIRED_RE`);
    - or it stands inside the bracket the first number OPENS, with no
      word between them: ``(0.12 0.45)`` but not ``(12.5 per 1000)``.

    So a number after a word is not one (``per 1000``, ``p=0.04``,
    ``n = 120``), nor one in brackets of its own (``0.32 (0.05)``), nor
    one after stars or a percent sign. Read from the first paragraph's
    unraised runs only (`_first_line_unraised`).
    """
    opened, shown, rest = _shape(_first_line_unraised(cell))
    if not shown:
        return False
    if _PAIRED_RE.match(rest):
        return True
    if not opened:
        return False
    close = rest.find(")" if opened[0] == "(" else "]")
    inside = rest if close == -1 else rest[:close]
    more = _ANOTHER_NUMBER_RE.search(inside)
    return more is not None and not any(
        c.isalpha() for c in inside[:more.start()])


def _plain_number(value: object) -> object:
    """A real number that is not Python's own ``int`` or ``float``, as one.

    numpy's: ``df.values.tolist()`` converts a frame's cells, and that
    was the only path that did — ``df.iloc[0, 1]``, ``arr.mean()`` and
    any float32 column hand over ``np.int64`` and ``np.float32``, which
    are neither, and each was a TypeError naming "int64" (review of
    2026-12-20). Asked through the :mod:`numbers` tower, so numpy is not
    imported and a ``Fraction`` is welcome too. Anything else comes
    back as given, for the caller's own refusal.
    """
    if value is None or isinstance(value, str | int | float):
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        return float(value)
    return value


def _missing_as_none(value: object, where: str) -> object:
    """`value`, with NaN read as the missing value it is.

    A DataFrame holds a missing value as NaN — `None` put into a float
    column comes back as one — so NaN means what `None` means here: the
    cell is emptied. Printed instead, the blank cell of a model without
    that regressor read "nan", "0.32**" became "nan**", and a
    regeneration from the same data reported a change (review of
    2026-12-20). An infinity is nobody's missing value and no table
    prints one, so it is refused, with the cell named.
    """
    value = _plain_number(value)
    if isinstance(value, float) and not math.isfinite(value):
        if math.isnan(value):
            return None
        raise AnchorError(
            f"update: {where} was given {value!r}, which is not a finite "
            f"number - pass None to empty the cell")
    return value


def update(xml: str, table: Table, rows: Iterable[Sequence[object]], *,
           row0: int = 1, col0: int = 0, decimal: str | None = None,
           flatten: bool = False) -> tuple[str, list[CellChange]]:
    """Rewrite a block of `table` from `rows`, preserving formatting.

    `rows` is anything rectangular — lists of lists, or a pandas
    DataFrame directly (its ``.values`` are taken). The block lands with
    its top-left cell at (`row0`, `col0`), both CELL indices matching
    ``table.rows`` rather than grid columns (:meth:`Table.grid_columns`
    converts); the default writes the data region under a one-row
    header. Each value is rendered by
    :func:`_render_value`, so printed precision, separators and
    significance stars survive a regeneration — including a DECIMAL
    comma: a Russian cell showing ``0,31`` updated to 0.4 is written
    ``0,40``, not ``0`` as it was until the S1 fix of 2026-09-23. A
    ``1,234``-shaped cell takes the decimal mark the whole table uses
    (:func:`decimal_mark`), or `decimal` when the caller states it.

    Refuses what silent code would get wrong: a block that overruns the
    table (a vanished row means the data and the manuscript disagree —
    that is a finding, not something to pad over) and a table containing
    tracked changes (the first ``w:t`` of a revised cell can sit inside
    ``w:ins``, so the write would land inside the revision; update the
    clean build and rebuild the redline instead).

    Each changed cell is written as :func:`set_cell` writes one, so
    stars stay superscript in a table that raises them, and a two-line
    cell — a coefficient over its SE — is REFUSED unless `flatten`:
    its text is read as one string, so the old SE rode along as the
    number's suffix onto line 1 and the SE line was emptied (review of
    2026-09-24). Write those cells with :func:`set_result`.

    A NUMBER that would change a cell showing a PAIR — an interval
    ``[0.12, 0.45]``, a range, ``0.32 ± 0.05`` — is refused: it would
    replace the first and keep the rest. Pass such a cell its whole new
    text as a string. What counts as a pair is narrow
    (`_shows_two_numbers`): a figure in brackets of its own
    (``0.32 (0.05)``), a number after a word (``per 1000``), a note
    marker and a second line are not one. A value that changes nothing
    is never refused.

    Returns the new XML and a :class:`CellChange` per cell whose text
    actually changed. An update you expected to be a no-op (same data,
    regenerated) returning a non-empty report is the data and the paper
    disagreeing — read it before shipping.
    """
    values = getattr(rows, "values", None)      # a DataFrame, duck-typed
    if values is not None and hasattr(values, "tolist"):
        rows = values.tolist()
    grid: list[list[object]] = [list(r) for r in rows]
    if not grid:
        raise AnchorError("update: no rows given")

    table = _fresh(xml, table, "update")
    body = xml[table.start:table.end]
    if _has_revisions(body):
        raise AnchorError(
            f"table {table.index} contains tracked changes - update the "
            f"clean build and rebuild the redline from it")
    trs = list(rows_of(body))
    if row0 + len(grid) > len(trs):
        raise AnchorError(
            f"block of {len(grid)} rows at row {row0} overruns table "
            f"{table.index}, which has {len(trs)} rows")

    _check_decimal(decimal)
    mark = decimal or decimal_mark(
        _cell_text(tc.group(0)) for tr in trs for tc in cells_of(tr.group(0)))
    raises = _raises_stars(body)
    changes: list[CellChange] = []
    edits: list[tuple[int, int, str]] = []      # (start, end) within body
    for i, incoming in enumerate(grid):
        tr = trs[row0 + i]
        tcs = list(cells_of(tr.group(0)))
        if col0 + len(incoming) > len(tcs):
            raise AnchorError(
                f"row {row0 + i} of table {table.index} has {len(tcs)} "
                f"cells; {len(incoming)} values at column {col0} overrun it")
        for j, given in enumerate(incoming):
            tc = tcs[col0 + j]
            old = _cell_text(tc.group(0))
            value = _missing_as_none(given, f"row {row0 + i} col {col0 + j}")
            new = _render_value(old, value, decimal=mark)
            if new == old:
                # FIRST, before any refusal: the same data regenerated
                # changes nothing and must say so, whatever the cell.
                continue
            if isinstance(value, int | float) and _shows_two_numbers(
                    tc.group(0)):
                raise AnchorError(
                    f"update: row {row0 + i} col {col0 + j} of table "
                    f"{table.index} shows more than one number ({old!r}) "
                    f"and was given one ({value!r}) - which of them it "
                    f"replaces is a guess. Pass the cell's whole new text "
                    f"as a string")
            raw = float(value) if isinstance(value, int | float) \
                else parse_number(new, decimal=mark)
            was = parse_number(old, decimal=mark)
            moved = abs(raw - was) if raw is not None and was is not None \
                else None
            changes.append(CellChange(row0 + i, col0 + j, old, new, moved))
            edits.append((tr.start() + tc.start(), tr.start() + tc.end(),
                          _write_text(tc.group(0), new, flatten=flatten,
                                      raises=raises,
                                      where=f"row {row0 + i} col {col0 + j}",
                                      carried=_shape(old)[2] if isinstance(
                                          value, int | float) else "")))

    for start, end, replacement in sorted(edits, reverse=True):
        body = body[:start] + replacement + body[end:]
    return xml[:table.start] + body + xml[table.end:], changes


