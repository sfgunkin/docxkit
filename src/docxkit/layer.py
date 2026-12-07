r"""A tracked round written ON TOP of a document's pending revisions.

`tracked.build` goes through Word's Compare, and Compare reads the
revisions already in the original as accepted: a round on a document that
still carries another author's pending changes flattens them. LFP_Inflows
needed exactly that round (Decision C, 2026-11-08: seven pending
revisions by another author string) and wrote its own
``code/50_export/docx_tracked.py``; Word counted its 96 marks and
``revisions.reject(where=by_author(...))`` gave the input back. This is
that vehicle, in docxkit, on strings rather than an lxml round trip — so
an edit changes the bytes it edits and no others.

**Hand-authored markup, on purpose.** CONTRIBUTING forbids hand-authoring
``w:ins``/``w:del`` for a deliverable; the author lifted that for a
LAYERED round on 2026-12-02, with Word's own reading as the gate. So
every round is checked before it is handed back (:meth:`Layer.check`):
rejecting this author's marks must give the input's text back, paragraph
for paragraph, and the marks written must be the marks counted. The
`word`-marked test opens the result in Word and counts the same.

    layer = Layer(parts, author="Michael Lokshin")
    layer.replace("rose by 3 percent", "3", "4")
    layer.insert_after("as Table 2 shows", ", for men only")
    layer.rewrite("needs about 300,000", "must create 350,000")
    layer.insert_paragraphs(["A new paragraph."], after="The data come from")
    layer.insert_block(caption_xml + table_xml, before="Population. The")
    layer.insert_column("Table 2", 8, cells, 1064)
    out = layer.finish()            # checks, then returns the parts

What is refused, never guessed at: a context that is not in exactly one
paragraph, or not exactly once in it; a change that would touch text
inside an existing revision, a hyperlink, a field, a note reference or an
equation; an insertion point that sits at the edge of one of those.
"""
from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from difflib import SequenceMatcher
from itertools import pairwise

from ._xml import (
    DOCUMENT,
    HYPERLINK_ANY_RE,
    PARA_OPEN_RE,
    PARA_RE,
    RUN_RE,
    SECTPR_RE,
    TCW_RE,
    TEXT_PARTS,
    Parts,
    element_spans,
    field_spans,
    live_properties,
    matching_close,
    own_properties,
    run_holds_content,
    run_spans,
    split_run,
    visible_text,
)
from .equations import OMATH_RE
from .errors import AnchorError
from .paragraph import _BODY_MARKER_RE
from .revisions import accept, by_author, reject, revision_elements
from .tables import by_caption

__all__ = ["Layer", "LayerError"]


class LayerError(AnchorError):
    """An edit the layer will not write, or a round that fails its check."""


#: An element whose runs belong to something else: a pending revision of
#: any author, a link, a simple field, a content control. A run inside one
#: is never cut by this layer.
_CONTAINER_RE = re.compile(
    r"<w:(ins|del|moveFrom|moveTo|fldSimple|sdt|smartTag|customXml)\b[^>]*(?<!/)>")
#: What a run may hold and still be cut: its properties, text, and the
#: zero-width marks that print with it. Anything else — a note reference,
#: a field character, a drawing, a comment mark — refuses.
_CUTTABLE_RE = re.compile(
    r"<w:(?!(?:r|rPr|t|tab|br|cr|noBreakHyphen|softHyphen|sym|"
    r"lastRenderedPageBreak)\b)[A-Za-z]+\b")
_ID_RE = re.compile(r'\bw:id="(\d+)"')
#: Read off an opening tag `revisions.revision_elements` hands back.
_AUTHOR_ATTR_RE = re.compile(r'\bw:author="([^"]*)"')
#: The paragraph mark's run properties inside a `w:pPr`, either spelling;
#: the paired form guarded, so `<w:rPr/>` is never read as an opening tag.
_MARK_PROPS_RE = re.compile(
    r"<w:rPr\b[^>]*(?<!/)>.*?</w:rPr>|<w:rPr\b[^>]*/>", re.DOTALL)
_T_OPEN_RE = re.compile(r"<w:t(?=[\s>/])")
#: What a word-level rewrite counts as one token: a word, a run of space,
#: or any single other mark.
_TOKEN_RE = re.compile(r"\w+|\s+|[^\w\s]")
_WORD_RE = re.compile(r"\w")
#: One run property, by name: every child of a `w:rPr` but the change
#: record is an empty element.
_PROPERTY_RE = re.compile(r"<w:(\w+)(?:\s[^>]*)?/>")
#: A maths run and its content; a maths run holds no other `m:r`.
_MATH_RUN_RE = re.compile(r"(<m:r\b[^>]*(?<!/)>)(.*?)</m:r>", re.DOTALL)
#: A maths run's text, either spelling of its opening tag.
_MATH_T_RE = re.compile(r"<m:t(?:\s[^>]*)?>([^<]*)</m:t>")
#: A tab or break standing last in a deleted piece: `split_run` puts a mark
#: AT the cut on the left, so it would be deleted with the words.
_EDGE_MARK_RE = re.compile(r"<w:(?:tab|br|cr)\b[^>]*/>\s*</w:r>\s*$")


def _protected(para: str) -> list[tuple[int, int]]:
    """``(start, end)`` of every stretch of `para` this layer must not cut."""
    spans = [(m.start(), matching_close(para, m.end(), m.group(1)))
             for m in _CONTAINER_RE.finditer(para)]
    spans += [(m.start(), m.end()) for m in HYPERLINK_ANY_RE.finditer(para)]
    spans += [(s, e) for s, e, _body in field_spans(para)]
    return spans


class Layer:
    """One author's tracked round, on top of whatever the parts carry."""

    def __init__(self, parts: Parts, author: str, *,
                 date: str | None = None,
                 strip: Sequence[str] = ()) -> None:
        """`strip` names run properties an inserted run does NOT copy from
        the text it is set like: ``("highlight",)`` where the author marks
        passages in yellow (LFP_Inflows), so new words are not marked."""
        if not author:
            raise LayerError("a tracked round needs an author")
        self.before = dict(parts)
        self.parts = dict(parts)
        self.author = author
        self.date = date or datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        self._strip = frozenset(strip)
        # Above every id the package uses, so this round's marks never
        # collide with a pending revision, a bookmark or a comment.
        self._next = max((int(i) for name in TEXT_PARTS if name in parts
                          for i in _ID_RE.findall(
                              parts[name].decode("utf-8"))), default=0)
        self.marks = 0

    # ------------------------------------------------------------ helpers
    def _xml(self, name: str) -> str:
        return self.parts[name].decode("utf-8")

    def _mark(self, kind: str) -> str:
        self._next += 1
        self.marks += 1
        return (f'<w:{kind} w:id="{self._next}" '
                f'w:author="{html.escape(self.author)}" '
                f'w:date="{self.date}">')

    def _find(self, context: str) -> tuple[str, int, int]:
        """``(part, paragraph start, offset)`` of the one paragraph, in the
        body or the notes, whose visible text holds `context` once."""
        found = [(name, m.start(), text.index(context), text.count(context))
                 for name in TEXT_PARTS if name in self.parts
                 for m in PARA_RE.finditer(self._xml(name))
                 if context in (text := visible_text(m.group(0)))]
        total = sum(n for *_rest, n in found)
        if total != 1:
            raise LayerError(f"{context!r} is in the text {total} times; "
                             f"a layered edit needs it exactly once")
        name, start, at, _n = found[0]
        return name, start, at

    def _para(self, name: str, start: int) -> re.Match[str]:
        m = PARA_RE.match(self._xml(name), start)
        assert m is not None                # `start` came from `_find`
        return m

    def _editable(self, para: str, at: int, end: int
                  ) -> list[tuple[re.Match[str], int, int]]:
        """The runs covering visible ``[at, end)``, each with its span,
        refused unless every one is a plain run the span covers in full
        between them."""
        runs, spans, _end = run_spans(para)
        fenced = _protected(para)
        covered = [(r, s, e) for r, (s, e) in zip(runs, spans, strict=True)
                   if e > at and s < end]
        if at == end:                   # an insertion point
            covered = [(r, s, e) for r, (s, e) in zip(runs, spans,
                                                       strict=True)
                       if s < at <= e] or [
                (r, s, e) for r, (s, e) in zip(runs, spans, strict=True)
                if s == at and e > s]
        if not covered:
            raise LayerError(f"nothing editable at offsets [{at}, {end})")
        reach = covered[0][1]
        for r, s, e in covered:
            if any(fs <= r.start() < fe for fs, fe in fenced):
                raise LayerError(
                    f"{visible_text(para)[max(0, at - 10):end + 10]!r}: the "
                    f"edit touches a pending revision, a link or a field")
            if _CUTTABLE_RE.search(_content(r.group(0))):
                raise LayerError(
                    f"{visible_text(r.group(0))!r}: the run holds a note "
                    f"reference, a field or an object, and is not cut")
            if s > reach:
                raise LayerError(
                    f"[{at}, {end}): an equation or a link sits inside the "
                    f"span, between {reach} and {s}")
            reach = e
        if at != end and reach < end:
            raise LayerError(f"[{at}, {end}) runs past the editable text")
        return covered

    def _run(self, source: str, text: str) -> str:
        """A run of `text` set like `source`: its live properties, less
        what the layer was told to strip."""
        own = own_properties(source, "rPr")
        rpr = live_properties(own[2]) if own else ""
        if self._strip:
            rpr = _PROPERTY_RE.sub(
                lambda m: "" if m.group(1) in self._strip else m.group(0), rpr)
        props = f"<w:rPr>{rpr}</w:rPr>" if rpr else ""
        return (f'<w:r>{props}<w:t xml:space="preserve">'
                f"{html.escape(text, quote=False)}</w:t></w:r>")

    def _deleted(self, run: str) -> str:
        """`run` as a tracked deletion of itself."""
        body = _T_OPEN_RE.sub("<w:delText", run).replace(
            "</w:t>", "</w:delText>")
        return f"{self._mark('del')}{body}</w:del>"

    def _put(self, name: str, start: int, end: int, new: str) -> None:
        xml = self._xml(name)
        self.parts[name] = (xml[:start] + new + xml[end:]).encode("utf-8")

    def _edit(self, name: str, start: int, at: int, end: int,
              new: str) -> None:
        """Visible ``[at, end)`` of the paragraph at `start` deleted, and
        `new` inserted in its place: a replacement, a deletion (`new`
        empty) or an insertion (``at == end``). Every edit is this one."""
        pm = self._para(name, start)
        para = pm.group(0)
        covered = self._editable(para, at, end)
        first, last = covered[0][0], covered[-1][0]
        if at == end:
            if not new:
                raise LayerError("nothing to insert")
            r, s, _e = covered[0]
            before, after = split_run(r.group(0), at - s)
            out = ((before if run_holds_content(before) else "")
                   + self._mark("ins") + self._run(r.group(0), new)
                   + "</w:ins>" + after)
            self._put(name, pm.start(), pm.end(),
                      para[:r.start()] + out + para[r.end():])
            return
        segments: list[str] = []
        for k, (r, s, e) in enumerate(covered):
            before, rest = split_run(r.group(0), max(at, s) - s)
            mid, after = split_run(rest, min(end, e) - max(at, s))
            if _EDGE_MARK_RE.search(mid):
                raise LayerError(
                    f"{visible_text(para)[at:end]!r}: a tab or a break ends "
                    f"the deleted span, and would go with it; end the edit "
                    f"before it")
            seg = before if run_holds_content(before) else ""
            seg += self._deleted(mid)
            if k == len(covered) - 1:
                if new:
                    seg += (self._mark("ins") + self._run(first.group(0), new)
                            + "</w:ins>")
                if run_holds_content(after):
                    seg += after
            segments.append(seg)
        # what stood BETWEEN the covered runs (bookmarks, proofErr) stays
        between = [para[a.end():b.start()] for (a, _s, _e), (b, _t, _u)
                   in pairwise(covered)]
        out = segments[0] + "".join(
            gap + seg for gap, seg in zip(between, segments[1:], strict=True))
        self._put(name, pm.start(), pm.end(),
                  para[:first.start()] + out + para[last.end():])

    # ------------------------------------------------------------- edits
    def replace(self, context: str, old: str, new: str) -> None:
        """Track the deletion of `old` (once inside `context`) and the
        insertion of `new` after it. `new` may be empty: a deletion."""
        if context.count(old) != 1 or not old:
            raise LayerError(f"{old!r} is not exactly once in {context!r}")
        name, start, at = self._find(context)
        at += context.index(old)
        self._edit(name, start, at, at + len(old), new)

    def insert_after(self, anchor: str, new: str) -> None:
        """Track the insertion of `new` right after `anchor`."""
        if not new:
            raise LayerError("nothing to insert")
        name, start, at = self._find(anchor)
        self._edit(name, start, at + len(anchor), at + len(anchor), new)

    def rewrite(self, old: str, new: str) -> None:
        """Rewrite the visible text `old` (once, in the body or a note)
        into `new` as WORD-LEVEL tracked changes.

        The word diff a reader can follow, not one deletion of the whole
        sentence: tokens are words, runs of space and single marks, and
        an unchanged stretch holding at most one word between two changes
        is folded into them, so the redline reads in phrases. Applied
        right to left, so each offset still holds when its turn comes.
        LFP_Inflows' `Reviser.diff_edit`, which carried every prose round
        of that paper from 2026-11-12, on this layer's checks.
        """
        if old == new:
            raise LayerError(f"{old!r} is unchanged")
        name, start, base = self._find(old)
        a, b = _TOKEN_RE.findall(old), _TOKEN_RE.findall(new)
        off = [0]
        for tok in a:
            off.append(off[-1] + len(tok))
        marks = self.marks
        before = dict(self.parts)
        try:
            for i1, i2, j1, j2 in reversed(_phrases(a, b)):
                self._edit(name, start, base + off[i1], base + off[i2],
                           "".join(b[j1:j2]))
        except LayerError:
            self.parts, self.marks = before, marks
            raise

    def insert_paragraphs(self, texts: Sequence[str], *,
                          after: str | None = None,
                          before: str | None = None,
                          like: str | None = None) -> None:
        """Track new paragraphs, one per text, after the paragraph holding
        `after` or before the one holding `before`, set like the paragraph
        holding `like` (the anchor, by default): its paragraph properties
        (never its section break or its revision history) and its first
        run's look. A heading goes above another heading `before` it,
        `like` it."""
        if not texts:
            raise LayerError("no paragraphs to insert")
        if (after is None) == (before is None):
            raise LayerError("say where: after= or before=, one of them")
        anchor = after if after is not None else before
        assert anchor is not None
        name, start, _at = self._find(anchor)
        pm = self._para(name, start)
        source_para = pm.group(0)
        if like is not None:
            lname, lstart, _lat = self._find(like)
            source_para = self._para(lname, lstart).group(0)
        own = own_properties(source_para, "pPr")
        ppr = live_properties(own[2]) if own else ""
        ppr = _MARK_PROPS_RE.sub("", SECTPR_RE.sub("", ppr))
        source = next((r.group(0) for r in RUN_RE.finditer(source_para)
                       if visible_text(r.group(0))), "<w:r></w:r>")
        built = ""
        for text in texts:
            mark = self._mark("ins")[:-1] + "/>"     # the paragraph mark
            built += (f"<w:p><w:pPr>{ppr}<w:rPr>{mark}</w:rPr></w:pPr>"
                      + self._mark("ins") + self._run(source, text)
                      + "</w:ins></w:p>")
        at = pm.end() if after is not None else pm.start()
        self._put(name, at, at, built)

    def insert_block(self, xml: str, *, after: str | None = None,
                     before: str | None = None) -> None:
        """Track `xml` — whole paragraphs and tables, written plain — as
        inserted, after the paragraph holding `after` or before the one
        holding `before`.

        What :meth:`insert_paragraphs` cannot write: a table, or a caption
        whose label run looks unlike its title. LFP_Inflows' Box 1
        (2026-12-06) reached into ``_mark``, ``_find`` and ``_put`` for it.
        Marked in the form Word writes an inserted table, and Word read it
        so (Reject All gave the base text with 3 tables, Accept All 4):
        each row flagged in its ``w:trPr``, each paragraph mark in its
        ``w:rPr``, each paragraph's content inside one ``w:ins``.

        Refused inside the block, rather than marked by a guess: a pending
        revision, a link, a field, an equation, a text box, a section
        break, and the anchors a copy would duplicate (bookmarks, comment
        ranges, note references). Link the block afterwards, on the text
        it leaves. The ids Word gives paragraphs and rows (``w14:paraId``,
        ``w14:textId``) are dropped, for Word to assign anew.

        Refused where it would land: a table straight after a table, or a
        table with no paragraph after it. Word joins two adjacent tables
        into one, and a cell or the document must end in a paragraph. End
        the block with a paragraph.
        """
        if (after is None) == (before is None):
            raise LayerError("say where: after= or before=, one of them")
        bad = _UNBLOCKABLE_RE.search(xml)
        if bad is not None:
            raise LayerError(
                f"{bad.group(0)!r} inside the block: insert_block marks "
                f"paragraphs and tables of plain runs; add links, fields "
                f"and equations once it is in")
        if not _whole_blocks(xml):
            raise LayerError("the block is not a sequence of whole <w:p> "
                             "and <w:tbl> elements")
        anchor = after if after is not None else before
        assert anchor is not None
        name, start, _at = self._find(anchor)
        pm = self._para(name, start)
        at = pm.end() if after is not None else pm.start()
        _refuse_placement(self._xml(name), at, xml)
        marked = self._flag_rows(_PARA_IDS_RE.sub("", xml))
        marked = PARA_RE.sub(lambda m: self._flag_para(m.group(0)), marked)
        # after, or the paragraphs it writes would be flagged twice
        marked = PARA_OPEN_RE.sub(self._flag_empty_para, marked)
        self._put(name, at, at, marked)

    def insert_column(self, caption: str, at: int, cells: Sequence[str],
                      width: int) -> None:
        """Track a new column at cell index `at` of the table `caption`
        names (``"Table 2"``): `cells` top to bottom, header first,
        `width` twips wide and taken from ONE column, the one on its left
        (on its right when `at` is 0). Every other column keeps its width.

        One donor because of what Word's Reject All does with a rejected
        inserted cell: it gives the cell's width to that same neighbour.
        Narrowed by exactly that much, the neighbour comes back to its old
        width, and the table rejects exactly — measured 2026-12-08 at the
        first, a middle and the last position, on two and eight columns.
        Every other form measured wrong:

        * Compare does not track a cell's width, so Reject All keeps the
          new, narrower widths on the old columns (LFP_Inflows, 12-04).
        * Word's own tracked ``Columns.Add`` writes no ``w:cellIns``, so
          Reject All leaves an empty column.
        * Every old cell re-sized with a ``w:tcPrChange`` holding its old
          ``w:tcPr``, plus a ``w:tblGridChange`` (LFP_Inflows Table 2,
          2026-12-04): Word's restore and its merge collide. Rejected, the
          column left of the new one is 360 twips too wide, or two rows
          keep a 360-twip cell; at any widths, autofit or fixed.

        To spread the width over several columns, have this accepted and
        re-size the columns afterwards; a width is not tracked.

        Written: each new cell ``w:cellIns``, its paragraph mark and run
        inside ``w:ins``, set like the donor's cell; the donor's cells and
        grid column narrower by `width`. Checked before it is written:
        :func:`revisions.reject` (which applies Word's merge) gives the old
        cells, widths and grid back, :func:`revisions.accept` the new ones.
        Refused: merged cells, a nested table, a pending revision in the
        table, a donor no wider than `width` or without a width in twips.
        """
        xml = self._xml(DOCUMENT)
        table = by_caption(xml, caption)
        old = xml[table.start:table.end]
        marks, next_id = self.marks, self._next
        try:
            new = self._with_column(old, at, list(cells), width)
            want = _shape(old)
            if _shape(reject(new)) != want:
                raise LayerError(f"{caption}: rejecting the new column does "
                                 f"not give the table back")
            if _shape(accept(new)) != _widened(want, at, list(cells), width):
                raise LayerError(f"{caption}: accepting the new column does "
                                 f"not read as the new table")
        except LayerError:
            self.marks, self._next = marks, next_id
            raise
        self._put(DOCUMENT, table.start, table.end, new)

    def _flag(self) -> str:
        """An inserted-mark FLAG: a row's or a paragraph mark's."""
        return self._mark("ins")[:-1] + "/>"

    def _flag_rows(self, xml: str) -> str:
        """`xml` with every row flagged inserted, a nested table's too.
        The flag ends the row's ``w:trPr`` (CT_TrPr puts the revision
        after the properties), which follows any ``w:tblPrEx``; a row
        with no ``w:trPr`` gets one there."""
        edits: list[tuple[int, int, str]] = []
        for m in _ROW_OPEN_RE.finditer(xml):
            if m.group(1):                      # <w:tr/>: no row to flag
                continue
            row = xml[m.start():matching_close(xml, m.end(), "tr")]
            ex = own_properties(row, "tblPrEx")
            cut = ex[1] if ex is not None else len(m.group(0))
            # the row's open tag again, so `own_properties` reads the
            # child after the exceptions as the row's own
            pr = own_properties(m.group(0) + row[cut:], "trPr")
            at = m.start() + cut
            if pr is None:
                edits.append((at, at, f"<w:trPr>{self._flag()}</w:trPr>"))
                continue
            lo, hi = (at + pr[0] - len(m.group(0)),
                      at + pr[1] - len(m.group(0)))
            edits.append((lo, hi, f"<w:trPr>{pr[2]}{self._flag()}</w:trPr>"))
        return _splice(xml, edits)

    def _flag_empty_para(self, m: re.Match[str]) -> str:
        """An empty ``<w:p/>`` opened, its mark flagged; any other
        paragraph's open tag as it is."""
        if not m.group(1):
            return m.group(0)
        return (m.group(0)[:-2].rstrip() + "><w:pPr><w:rPr>"
                f"{self._flag()}</w:rPr></w:pPr></w:p>")

    def _flag_para(self, para: str) -> str:
        """`para` with its mark flagged and its content inside a `w:ins`."""
        own = own_properties(para, "pPr")
        head = para.index(">") + 1
        if own is None:
            ppr, body_at = "<w:pPr></w:pPr>", head
        else:
            ppr, body_at = para[own[0]:own[1]], own[1]
        body = para[body_at:-len("</w:p>")]
        content = (self._mark("ins") + body + "</w:ins>"
                   if RUN_RE.search(body) else body)
        return para[:head] + _mark_rpr(ppr, self._flag()) + content + "</w:p>"

    def _with_column(self, tbl: str, at: int, cells: list[str],
                     width: int) -> str:
        """`tbl` with the tracked column in it (:meth:`insert_column`):
        only the donor's widths change in place, and the new cells and
        grid column go in beside them."""
        grid = _GRID_RE.search(tbl)
        if grid is None:
            raise LayerError("the table has no <w:tblGrid>")
        cols = list(_GRID_COL_RE.finditer(tbl, grid.start(), grid.end()))
        _refuse_column(tbl, at, cells, width, len(cols))
        donor = at - 1 if at else 0
        cut = cols[at].start() if at < len(cols) else cols[-1].end()
        col = cols[donor]
        out = _splice(tbl, [(col.start(), col.end(),
                             _narrowed(col.group(0), width, "grid column")),
                            (cut, cut, f'<w:gridCol w:w="{width}"/>')])
        return _splice(out, [
            (s, e, self._row_with_cell(out[s:e], at, donor, text, width))
            for (s, e), text in zip(element_spans(out, "tr"), cells,
                                    strict=True)])

    def _row_with_cell(self, row: str, at: int, donor: int, text: str,
                       width: int) -> str:
        """`row` with its donor cell narrowed and the new cell in."""
        tcs = element_spans(row, "tc")
        if not at <= len(tcs) or donor >= len(tcs):
            raise LayerError(f"a row holds {len(tcs)} cell(s); column {at} "
                             f"does not fit it")
        start, end = tcs[donor]
        cell = row[start:end]
        own = own_properties(cell, "tcPr")
        tcw = TCW_RE.search(cell, own[0], own[1]) if own is not None else None
        if tcw is None or not _IN_TWIPS_RE.search(tcw.group(0)):
            raise LayerError("the column that gives the width has a cell "
                             "without a width in twips")
        cut = tcs[at][0] if at < len(tcs) else tcs[-1][1]
        return _splice(row, [
            (start + tcw.start(), start + tcw.end(),
             _narrowed(tcw.group(0), width, "cell")),
            (cut, cut, self._new_cell(cell, text, width))])

    def _new_cell(self, template: str, text: str, width: int) -> str:
        """A cell set like `template`, holding `text`, tracked inserted."""
        para_m = PARA_RE.search(template)
        if para_m is None:
            raise LayerError("the cell beside the new column holds no "
                             "paragraph to set the new cells like")
        para = para_m.group(0)
        source = next((r.group(0) for r in RUN_RE.finditer(para)
                       if visible_text(r.group(0))), "<w:r></w:r>")
        pown = own_properties(para, "pPr")
        ppr = "<w:pPr></w:pPr>" if pown is None else para[pown[0]:pown[1]]
        own = own_properties(template, "tcPr")
        tcpr = (_set_width(own[2] if own is not None else "", width)
                + self._mark("cellIns")[:-1] + "/>")
        return (f"<w:tc><w:tcPr>{tcpr}</w:tcPr><w:p>"
                + _mark_rpr(ppr, self._flag()) + self._mark("ins")
                + self._run(source, text) + "</w:ins></w:p></w:tc>")

    def math(self, before: str, subs: Sequence[tuple[str, str]],
             after: str) -> None:
        """Track a change of characters INSIDE one equation.

        `before` is the equation's whole text as it reads now and must
        name exactly one ``m:oMath``; each ``(old, new)`` swaps every math
        run whose text is exactly `old`; `after` is what the equation must
        read once accepted, and anything else refuses.

        Compare cannot do this. It does not hold an inline equation as a
        unit, and on Aging_Well R143 (2026-11-22) it put ``f_j/∂c_ij``
        (primed) in an ``m:oMath`` of its own, one object too many on
        accept. Written
        here in WORD's own form, measured by editing an equation in Word
        with Track Changes on (LFP_Inflows, 2026-11-14): the old run's
        whole content inside ``w:del`` — its ``m:t`` stays an ``m:t`` —
        and a copy with the new text inside ``w:ins`` beside it. The
        structure around the runs is not touched.
        """
        hits = [(name, m) for name in TEXT_PARTS if name in self.parts
                for m in OMATH_RE.finditer(self._xml(name))
                if visible_text(m.group(0)) == before]
        if len(hits) != 1:
            raise LayerError(f"{len(hits)} equation(s) read {before!r}; a "
                             f"layered maths edit needs exactly one")
        ((name, om),) = hits
        obj = om.group(0)
        if _CONTAINER_RE.search(obj):
            raise LayerError(f"{before!r}: the equation already carries a "
                             f"revision; edit it in Word")
        marks = self.marks
        for old, new in subs:
            if not old or old == new:
                raise LayerError(f"{old!r} -> {new!r} is no change")
            runs = [m for m in _MATH_RUN_RE.finditer(obj)
                    if _MATH_T_RE.findall(m.group(2)) == [
                        html.escape(old, quote=False)]]
            if not runs:
                self.marks = marks
                raise LayerError(f"{before!r}: no maths run reads {old!r}")
            for m in reversed(runs):
                tag, inner = m.group(1), m.group(2)
                t = _MATH_T_RE.search(inner)
                assert t is not None            # the filter above found one
                came = (inner[:t.start(1)] + html.escape(new, quote=False)
                        + inner[t.end(1):])
                pair = (f"{tag}{self._mark('del')}{inner}</w:del></m:r>"
                        f"{tag}{self._mark('ins')}{came}</w:ins></m:r>")
                obj = obj[:m.start()] + pair + obj[m.end():]
        got = visible_text(accept(obj))
        if got != after or visible_text(reject(obj)) != before:
            self.marks = marks
            raise LayerError(f"{before!r}: accepting the edit reads "
                             f"{got!r}, not {after!r}")
        self._put(name, om.start(), om.end(), obj)

    # ------------------------------------------------------------- gates
    def counts(self) -> Counter[str]:
        """The marks a layer writes (:data:`_WRITTEN`), by this author,
        across the text parts."""
        return _by(self.parts, self.author)

    def check(self) -> None:
        """Count exactly the marks written; reject this author's marks and
        get the input back, reading as it did with them rejected too (the
        input may be a Compare batch by the same author, R143's case); and
        hold as many equations accepted as before. Raises
        :class:`LayerError`."""
        had = _by(self.before, self.author)
        written = sum(self.counts().values()) - sum(had.values())
        if written != self.marks:
            raise LayerError(f"wrote {self.marks} mark(s), the parts hold "
                             f"{written} more by {self.author!r}")
        mine = by_author(self.author)
        for name in TEXT_PARTS:
            if name not in self.parts:
                continue
            now = self.parts[name].decode("utf-8")
            was = self.before[name].decode("utf-8")
            # every paragraph, a table's cells' included: a table that
            # survived rejection as rows of emptied cells is a list of
            # extra empty paragraphs here, so a block left behind fails
            if _texts(reject(now, where=mine)) != _texts(
                    reject(was, where=mine)):
                raise LayerError(
                    f"{name}: rejecting {self.author!r} does not give the "
                    f"input back")
            if len(OMATH_RE.findall(accept(now))) != len(
                    OMATH_RE.findall(accept(was))):
                raise LayerError(
                    f"{name}: accepting the round changes how many "
                    f"equations there are")

    def finish(self) -> Parts:
        """The parts, after :meth:`check`."""
        self.check()
        return dict(self.parts)


def _content(run: str) -> str:
    """`run` without its own ``w:rPr``: what it HOLDS, which is what may
    stop a cut. Its properties are `w:b`, `w:rFonts`, `w:highlight` …,
    and read as content they made every formatted run uncuttable."""
    own = own_properties(run, "rPr")
    return run if own is None else run[:own[0]] + run[own[1]:]


def _phrases(a: list[str], b: list[str]
             ) -> list[tuple[int, int, int, int]]:
    """The changed stretches of token lists `a` -> `b`, ``(i1, i2, j1,
    j2)``, adjacent changes merged and an unchanged stretch of at most one
    word between two changes folded in, so a redline reads in phrases."""
    merged: list[list[int | str]] = []
    for op in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        tag, i1, i2, j1, j2 = op
        if tag == "equal":
            merged.append([tag, i1, i2, j1, j2])
            continue
        if (len(merged) >= 2 and merged[-1][0] == "equal"
                and merged[-2][0] != "equal"
                and sum(1 for tok in a[int(merged[-1][1]):int(merged[-1][2])]
                        if _WORD_RE.match(tok)) <= 1):
            merged.pop()
            prev = merged.pop()
            merged.append(["replace", prev[1], i2, prev[3], j2])
        elif merged and merged[-1][0] != "equal":
            prev = merged.pop()
            merged.append(["replace", prev[1], i2, prev[3], j2])
        else:
            merged.append([tag, i1, i2, j1, j2])
    return [(int(i1), int(i2), int(j1), int(j2))
            for tag, i1, i2, j1, j2 in merged if tag != "equal"]


def _by(parts: Parts, author: str) -> Counter[str]:
    """The marks of the kinds a layer writes (:data:`_WRITTEN`) that
    `author` holds across the text parts, by kind.

    Those kinds only. A formatting record (`w:rPrChange`, `w:pPrChange`)
    by the same author from an earlier round is copied into every piece
    of a run an edit splits, so counting it made a correct replace inside
    an italicised word fail the count (review, 2026-12-08)."""
    out: Counter[str] = Counter()
    for name in TEXT_PARTS:
        if name not in parts:
            continue
        for tag in revision_elements(parts[name].decode("utf-8")):
            kind = tag[len("<w:"):].split(None, 1)[0].rstrip("/>")
            who = _AUTHOR_ATTR_RE.search(tag)
            if (kind in _WRITTEN and who is not None
                    and html.unescape(who.group(1)) == author):
                out[kind] += 1
    return out


#: The revision kinds a layer writes: text and paragraph marks, and the
#: cells of a tracked column.
_WRITTEN = frozenset({"ins", "del", "cellIns"})


def _texts(xml: str) -> list[str]:
    return [visible_text(m.group(0)) for m in PARA_RE.finditer(xml)]


#: What `insert_block` will not mark: a revision of any kind, a link, a
#: field, an equation, a text box (its paragraphs nest inside a run) and a
#: section break (it belongs to the paragraph AFTER which the block goes).
_UNBLOCKABLE_RE = re.compile(
    r"<w:(?:ins|del|moveFrom|moveTo|cellIns|cellDel|cellMerge|\w+Change"
    r"|sectPr|hyperlink|fldSimple|fldChar|instrText|sdt|txbxContent"
    r"|bookmarkStart|bookmarkEnd|commentRangeStart|commentRangeEnd"
    r"|commentReference|footnoteReference|endnoteReference)\b"
    r"|<m:oMath\b")
#: The ids Word gives a paragraph or a row. A block copied from the
#: document would repeat them; Word assigns new ones where there are none.
_PARA_IDS_RE = re.compile(r'\s+w14:(?:paraId|textId)="[^"]*"')
#: A row's opening tag, capturing the slash of an empty `<w:tr/>`.
_ROW_OPEN_RE = re.compile(r"<w:tr\b[^>]*?(/?)>")
_BLOCK_OPEN_RE = re.compile(r"\s*<w:(p|tbl)\b[^>]*?(/?)>")
_GRID_RE = re.compile(r"<w:tblGrid\b[^>]*>(.*?)</w:tblGrid>", re.DOTALL)
_GRID_COL_RE = re.compile(r"<w:gridCol\b[^>]*/>")
#: A ``w:tcW`` in twips: typed ``dxa``, or untyped, which defaults to it.
_IN_TWIPS_RE = re.compile(r'w:type="dxa"|^(?!.*w:type=)')
_W_ATTR_RE = re.compile(r'\bw:w="(-?\d+)"')
#: What makes a cell's index differ from its grid column, or a cell span
#: more than one: a column placed by cell index would land wrong in it.
_MERGED_RE = re.compile(
    r"<w:(?:gridSpan|vMerge|hMerge|gridBefore|gridAfter)\b")


def _whole_blocks(xml: str) -> bool:
    """Is `xml` one or more whole ``w:p``/``w:tbl`` elements and nothing
    else between them but white space?"""
    pos, blocks = 0, 0
    while pos < len(xml.rstrip()):
        m = _BLOCK_OPEN_RE.match(xml, pos)
        if m is None:
            return False
        try:
            pos = m.end() if m.group(2) else matching_close(
                xml, m.end(), m.group(1))
        except ValueError:                  # never closed
            return False
        blocks += 1
    return blocks > 0


def _refuse_placement(part: str, at: int, block: str) -> None:
    """Raise if the block, put in at `at`, would make a table Word joins
    to its neighbour, or leave a table with no paragraph after it. The
    range markers Word writes between blocks (`paragraph`'s
    `_BODY_MARKER_RE`) are no block, and are looked past."""
    nxt = at
    while (m := _BODY_MARKER_RE.match(part, nxt)) is not None:
        nxt = m.end()
    before = part[:at].rstrip()
    while before.endswith("/>"):
        lt = before.rfind("<")
        if _BODY_MARKER_RE.fullmatch(before[lt:]) is None:
            break
        before = before[:lt].rstrip()
    first = _BLOCK_OPEN_RE.match(block)
    after = _BLOCK_OPEN_RE.match(part, nxt)
    if (first is not None and first.group(1) == "tbl"
            and before.endswith("</w:tbl>")):
        raise LayerError("the block would open with a table straight after "
                         "a table, and Word joins the two; start it with a "
                         "paragraph")
    if block.rstrip().endswith("</w:tbl>") and (
            after is None or after.group(1) != "p"):
        raise LayerError("the block would end with a table that no "
                         "paragraph follows (a table, the end of a cell or "
                         "of the document); end it with a paragraph")


def _mark_rpr(ppr: str, flag: str) -> str:
    """The ``w:pPr`` element `ppr` with `flag` first in its paragraph
    mark's ``w:rPr`` (CT_ParaRPr puts the revision before the
    properties), a ``w:rPr`` written when it has none."""
    if ppr.endswith("/>"):
        return f"<w:pPr><w:rPr>{flag}</w:rPr></w:pPr>"
    m = _MARK_PROPS_RE.search(ppr)
    if m is None:
        return ppr[:-len("</w:pPr>")] + f"<w:rPr>{flag}</w:rPr></w:pPr>"
    rpr = m.group(0)
    if rpr.endswith("/>"):
        new = f"<w:rPr>{flag}</w:rPr>"
    else:
        cut = rpr.index(">") + 1
        new = rpr[:cut] + flag + rpr[cut:]
    return ppr[:m.start()] + new + ppr[m.end():]


def _set_width(tcpr: str, width: int) -> str:
    """The INSIDE of a ``w:tcPr`` with its ``w:tcW`` set to `width` twips:
    replaced where there is one, else second after a ``w:cnfStyle`` and
    first otherwise — CT_TcPr's order."""
    tcw = f'<w:tcW w:w="{width}" w:type="dxa"/>'
    if TCW_RE.search(tcpr):
        return TCW_RE.sub(tcw, tcpr, count=1)
    cnf = re.match(r"<w:cnfStyle\b[^>]*/>", tcpr)
    cut = cnf.end() if cnf else 0
    return tcpr[:cut] + tcw + tcpr[cut:]


def _refuse_column(tbl: str, at: int, cells: list[str], width: int,
                   ncols: int) -> None:
    """Raise unless a column can be written into `tbl` as asked."""
    if revision_elements(tbl):
        raise LayerError("the table carries pending revisions; settle "
                         "them first")
    if element_spans(tbl[tbl.index(">") + 1:], "tbl"):
        raise LayerError("the table holds a nested table")
    if _MERGED_RE.search(tbl):
        raise LayerError("the table has merged cells, or rows offset in "
                         "its grid; a column of whole "
                         "cells cannot be placed in it")
    if not ncols or not 0 <= at <= ncols:
        raise LayerError(f"column {at} is outside a table of {ncols}")
    if width <= 0:
        raise LayerError(f"a column {width} twips wide")
    rows = len(element_spans(tbl, "tr"))
    if len(cells) != rows:
        raise LayerError(f"{len(cells)} cell(s) for {rows} row(s)")


def _splice(text: str, edits: list[tuple[int, int, str]]) -> str:
    """`text` with each ``(start, end, new)`` span replaced, the edits
    applied from the end so no offset moves under another. At one start
    the replacement goes before the insertion, which then lands in front
    of what replaced it."""
    for lo, hi, new in sorted(edits, key=lambda e: (e[0], e[1]),
                              reverse=True):
        text = text[:lo] + new + text[hi:]
    return text


def _narrowed(tag: str, width: int, what: str) -> str:
    """The element `tag` with its ``w:w`` smaller by `width` twips."""
    m = _W_ATTR_RE.search(tag)
    if m is None:
        raise LayerError(f"the {what} that gives the width has none")
    had = int(m.group(1))
    if had <= width:
        raise LayerError(f"the {what} that gives the width is {had} twips; "
                         f"it cannot give {width}")
    return tag[:m.start(1)] + str(had - width) + tag[m.end(1):]


def _widened(shape: tuple[list[list[str]], list[list[int]], list[int]],
             at: int, cells: list[str], width: int
             ) -> tuple[list[list[str]], list[list[int]], list[int]]:
    """`shape` (:func:`_shape`) as it reads with the column in."""
    donor = at - 1 if at else 0

    def take(widths: list[int]) -> list[int]:
        out = list(widths)
        out[donor] -= width
        out.insert(at, width)
        return out

    rows, widths, grid = shape
    return ([[*r[:at], c, *r[at:]] for r, c in zip(rows, cells, strict=True)],
            [take(w) for w in widths], take(grid))


def _shape(tbl: str) -> tuple[list[list[str]], list[list[int]], list[int]]:
    """A table as a reader meets it: each row's cell texts, each cell's
    width, and the grid."""
    trs = [tbl[s:e] for s, e in element_spans(tbl, "tr")]
    rows = [[visible_text(r[s:e]) for s, e in element_spans(r, "tc")]
            for r in trs]
    widths = []
    for r in trs:
        row = []
        for s, e in element_spans(r, "tc"):
            own = own_properties(r[s:e], "tcPr")
            tcw = TCW_RE.search(own[2]) if own is not None else None
            w = _W_ATTR_RE.search(tcw.group(0)) if tcw is not None else None
            row.append(int(w.group(1)) if w is not None else 0)
        widths.append(row)
    grid = _GRID_RE.search(tbl)      # no record: pending ones are refused
    cols = [int(w.group(1)) for c in _GRID_COL_RE.findall(
        grid.group(1) if grid else "") if (w := _W_ATTR_RE.search(c))]
    return rows, widths, cols
