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
paragraph, or not exactly once in it (overlapping hits counted); a change
that would touch text inside an existing revision, a hyperlink, a field,
a note reference or an equation; an insertion point that sits at the
edge of one of those, on either side; a paragraph put in after a
paragraph mark that carries an earlier round's pending revision.
"""
from __future__ import annotations

import html
import re
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from difflib import SequenceMatcher
from itertools import pairwise

from ._tracked_replant import _top_id
from ._xml import (
    DOCUMENT,
    HYPERLINK_ANY_RE,
    MARK_REVISION_RE,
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
from .authors import _W_AUTHOR_RE
from .body import _past_closers, _split_markers
from .equations import OMATH_RE
from .errors import AnchorError
from .figures import _DOCPR_ID_RE, _next_docpr_id
from .package import rels_name
from .paragraph import _BODY_MARKER_RE, _NOT_PROSE_RPR, _PARA_ID_RE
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
#: The glyphs standing last in a deleted piece, at the same cut: a
#: no-break or soft hyphen, a symbol. They belong to the word AFTER the
#: cut — "low-income", its hyphen a no-break one, with "low" replaced
#: read "middleincome" (review, 2026-12-15) — so they move to the right
#: half rather than refuse.
_EDGE_GLYPHS_RE = re.compile(
    r"(?:<w:(?:noBreakHyphen|softHyphen|sym)\b[^>]*/>\s*)+(?=</w:r>\s*$)")
#: What a paragraph SHOWS, piece by piece (:func:`_shown`): a deletion,
#: whose text counts toward `visible_text`'s offsets and prints nothing;
#: text (`w:t`, and the `m:t` `visible_text` also counts); and the
#: children that print without being text (`_xml.PRINTED_CHILDREN`, and
#: a symbol). A tab STOP in the paragraph's properties reads as a tab
#: here, harmlessly: an edit never touches its paragraph's properties,
#: so the stops head both sides of :meth:`Layer._edit`'s comparison alike.
_SHOWN_RE = re.compile(
    r"<w:del\b[^>]*(?<!/)>(?P<gone>.*?)</w:del>"
    r"|<(?:w|m):t\b[^>]*>(?P<text>[^<]*)</(?:w|m):t>"
    r"|(?P<glyph><w:(?:noBreakHyphen|softHyphen|tab|br|cr|sym)\b[^>]*/>)",
    re.DOTALL)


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
        # Above every id the PACKAGE uses, so this round's marks never
        # collide with a pending revision, a bookmark or a comment. Every
        # `word/*.xml` part: a comment edited with Track Changes on holds
        # revisions off the same counter, `lint` counts them, and a round
        # read over the body and notes alone passed `finish()` and was
        # refused by `docxkit.save` (review, 2026-12-15). No part is read
        # as other than it stands, hence the empty name.
        self._next = _top_id(parts, "", "")
        #: Ids at or below this were in the input; above it, this round's.
        self._first = self._next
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
        found = [(name, m.start(), text.index(context), _hits(text, context))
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
        if not covered:
            raise LayerError(f"nothing editable at offsets [{at}, {end})")
        reach = covered[0][1]
        for r, s, e in covered:
            _refuse_run(para, r, fenced, at, end, cut=True)
            if s > reach:
                raise LayerError(
                    f"[{at}, {end}): an equation or a link sits inside the "
                    f"span, between {reach} and {s}")
            reach = e
        if reach < end:
            raise LayerError(f"[{at}, {end}) runs past the editable text")
        return covered

    def _point(self, para: str, at: int, lean_left: bool
               ) -> tuple[tuple[re.Match[str], int, int], str]:
        """The run an insertion at visible `at` goes into, with its span:
        the one holding the text before the point (`lean_left`), else the
        first that shows text from it. And the run the words are set
        like: the one before the point wherever there is one, as Word
        sets what is typed there.

        Refused at the EDGE of what an edit may not touch, on either
        side. Only the run on the left was asked until 2026-12-15, so a
        note mark starting at the point was passed and the words went in
        before it — the note then followed the new sentence — and a
        link's left edge was taken while its right edge was refused. So
        every run that starts at the point is asked as well: one inside a
        revision, a link or a field, or one of no width holding a note
        mark, a field character or an object."""
        runs, spans, _end = run_spans(para)
        fenced = _protected(para)
        pairs = list(zip(runs, spans, strict=True))
        left = [(r, s, e) for r, (s, e) in pairs if s < at <= e]
        here = [(r, s, e) for r, (s, e) in pairs if s == at]
        shows = [x for x in here if x[2] > x[1]][:1]
        chosen = left + shows if lean_left else shows + left
        if not chosen:
            raise LayerError(f"nothing editable at offset {at}")
        for r, _s, _e in left + here:
            # the run that shows text from the point and is not cut is
            # the one thing at the point whose content stands away from it
            away = bool(shows) and r is shows[0][0] and r is not chosen[0][0]
            _refuse_run(para, r, fenced, at, at, cut=not away)
        return chosen[0], (left or chosen)[0][0].group(0)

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
              new: str, *, lean_left: bool = True) -> None:
        """Visible ``[at, end)`` of the paragraph at `start` deleted, and
        `new` inserted in its place: a replacement, a deletion (`new`
        empty) or an insertion (``at == end``). Every edit is this one.

        What prints at the cut without being text — a tab, a break, a
        no-break hyphen — has a side. `split_run` gives the left half all
        of it, so an insertion after "1." in "1.<tab>Introduction" read
        "1.<tab>1Introduction", and a replaced "low" took the no-break
        hyphen after it. An insertion goes right after the text before
        the point (`lean_left`, an :meth:`insert_after`), before what
        prints there; or, `lean_left` false, right before the text after
        it (words a :meth:`rewrite` puts in front of its text). A deleted
        piece leaves its trailing glyphs to the word after it.

        Then the paragraph's ACCEPT view must print what the edit
        promised (:func:`_promised`), or nothing is written and nothing
        counted: :meth:`check` compares the reject view's words, and
        every misplaced tab and lost hyphen above passed it. A refusal
        partway through leaves the count as it found it, or every later
        edit of the round failed :meth:`check` on a mark never written
        (review, 2026-12-15)."""
        pm = self._para(name, start)
        para = pm.group(0)
        marks, next_id = self.marks, self._next
        try:
            got = (self._inserted(para, at, new, lean_left) if at == end
                   else self._replaced(para, at, end, new))
            want = _promised(para, at, end, new, lean_left)
            if _printed(got) != want:
                raise LayerError(
                    f"{visible_text(para)[max(0, at - 10):end + 10]!r}: "
                    f"accepted, the edit would print {_printed(got)!r}, not "
                    f"the {want!r} it promised")
        except LayerError:
            self.marks, self._next = marks, next_id
            raise
        self._put(name, pm.start(), pm.end(), got)

    def _inserted(self, para: str, at: int, new: str,
                  lean_left: bool) -> str:
        """`para` with `new` tracked in at visible `at` (:meth:`_edit`)."""
        if not new:
            raise LayerError("nothing to insert")
        lean = lean_left and at > 0
        (r, s, _e), look = self._point(para, at, lean)
        if lean and s == at:            # after maths: before all of the run
            before, after = "", r.group(0)
        else:
            before, after = split_run(r.group(0), at - s)
            text_end = before.rfind("</w:t>")
            if lean and text_end >= 0:
                before, after = _shed(before, after,
                                      text_end + len("</w:t>"))
        out = ((before if run_holds_content(before) else "")
               + self._mark("ins") + self._run(look, new)
               + "</w:ins>" + after)
        return para[:r.start()] + out + para[r.end():]

    def _replaced(self, para: str, at: int, end: int, new: str) -> str:
        """`para` with visible ``[at, end)`` tracked deleted and `new`
        tracked in after it (:meth:`_edit`)."""
        covered = self._editable(para, at, end)
        first, last = covered[0][0], covered[-1][0]
        segments: list[str] = []
        for k, (r, s, e) in enumerate(covered):
            # a later run starts INSIDE the span, so what leads it goes
            # with the words on both sides of it
            before, rest = (split_run(r.group(0), max(at, s) - s) if not k
                            else ("", r.group(0)))
            mid, after = split_run(rest, min(end, e) - max(at, s))
            if r is last:
                glyphs = _EDGE_GLYPHS_RE.search(mid)
                if glyphs is not None:
                    mid, after = _shed(mid, after, glyphs.start())
                if _EDGE_MARK_RE.search(mid):
                    raise LayerError(
                        f"{visible_text(para)[at:end]!r}: a tab or a break "
                        f"ends the deleted span, and would go with it; end "
                        f"the edit before it")
            seg = before if run_holds_content(before) else ""
            # a run that prints nothing is no deletion: an empty `w:del`
            # was written for it, and counted as a mark
            seg += self._deleted(mid) if _printed(mid) else mid
            if r is last:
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
        return para[:first.start()] + out + para[last.end():]

    # ------------------------------------------------------------- edits
    def replace(self, context: str, old: str, new: str) -> None:
        """Track the deletion of `old` (once inside `context`) and the
        insertion of `new` after it. `new` may be empty: a deletion."""
        if not old or _hits(context, old) != 1:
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
        marks, next_id = self.marks, self._next
        before = dict(self.parts)
        try:
            for i1, i2, j1, j2 in reversed(_phrases(a, b)):
                # words added in FRONT of the text lead it; elsewhere they
                # follow the word before them
                self._edit(name, start, base + off[i1], base + off[i2],
                           "".join(b[j1:j2]), lean_left=i1 > 0)
        except LayerError:
            self.parts, self.marks, self._next = before, marks, next_id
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
        lo, hi, lead, tail = self._place(name, pm, after=after is not None)
        source_para = pm.group(0)
        if like is not None:
            lname, lstart, _lat = self._find(like)
            source_para = self._para(lname, lstart).group(0)
        own = own_properties(source_para, "pPr")
        ppr = live_properties(own[2]) if own else ""
        ppr = _MARK_PROPS_RE.sub("", SECTPR_RE.sub("", ppr))
        source = _prose_run(source_para)
        built = ""
        for text in texts:
            mark = self._mark("ins")[:-1] + "/>"     # the paragraph mark
            built += (f"<w:p><w:pPr>{ppr}<w:rPr>{mark}</w:rPr></w:pPr>"
                      + self._mark("ins") + self._run(source, text)
                      + "</w:ins></w:p>")
        self._put(name, lo, hi, lead + built + tail)

    def _place(self, name: str, pm: re.Match[str], *, after: bool
               ) -> tuple[int, int, str, str]:
        """Where whole blocks go beside the paragraph `pm`: put ``lead +
        blocks + tail`` in place of ``xml[lo:hi]``.

        OUTSIDE what Word writes in the gaps, as `body.insert_before` and
        `body.insert_after` place them (BACKLOG S2, 2026-09-24): before a
        paragraph, in front of the head bookmark Word hoisted out of it,
        or the new paragraph takes it and every link to the entry arrives
        one early; after one, past the ends of the ranges that wrap it.

        Refused when the paragraph mark BEFORE that point carries a
        revision from before this round: a deleted mark joins its
        paragraph to the next on accept, and the next would be ours;
        rejecting our round restores the input, so :meth:`check` passed
        it (review, 2026-12-15)."""
        xml = self._xml(name)
        if after:
            lo = hi = _past_closers(xml, pm.end())
            lead = tail = ""
            prev = pm.group(0)
        else:
            lo, lead, tail = _split_markers(xml, pm.start())
            hi = pm.start()
            end = _end_before(xml, lo)
            paras = list(PARA_RE.finditer(xml, 0, end))
            prev = paras[-1].group(0) if paras and paras[-1].end() == end \
                else ""
        own = own_properties(prev, "pPr") if prev else None
        mark = _MARK_PROPS_RE.search(live_properties(own[2])) if own else None
        for flag in MARK_REVISION_RE.findall(mark.group(0) if mark else ""):
            rid = _ID_RE.search(flag)
            if rid is None or int(rid.group(1)) <= self._first:
                raise LayerError(
                    f"{visible_text(prev)[:40]!r}: its paragraph mark carries "
                    f"a pending revision, and a paragraph put in after it "
                    f"would change what that revision does; settle it first")
        return lo, hi, lead, tail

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
        the block with a paragraph. Two tables touching INSIDE the block
        are refused for the same reason; only its edges were checked
        until 2026-12-15. Placed outside the ranges Word writes in the
        gaps, and refused after a paragraph mark carrying an earlier
        round's revision, as :meth:`insert_paragraphs` is.

        A drawing's ``wp:docPr`` id is renumbered to one no drawing in the
        package has (:func:`figures._next_docpr_id`): a picture copied
        from the document repeats it, and Word "repairs" the clash by
        dropping one of the two.
        """
        if (after is None) == (before is None):
            raise LayerError("say where: after= or before=, one of them")
        bad = _UNBLOCKABLE_RE.search(xml)
        if bad is not None:
            raise LayerError(
                f"{bad.group(0)!r} inside the block: insert_block marks "
                f"paragraphs and tables of plain runs; add links, fields "
                f"and equations once it is in")
        kinds = _whole_blocks(xml)
        if not kinds:
            raise LayerError("the block is not a sequence of whole <w:p> "
                             "and <w:tbl> elements")
        if ("tbl", "tbl") in pairwise(kinds):
            raise LayerError("the block holds a table straight after a "
                             "table, and Word joins the two; put a "
                             "paragraph between them")
        anchor = after if after is not None else before
        assert anchor is not None
        name, start, _at = self._find(anchor)
        pm = self._para(name, start)
        lo, hi, lead, tail = self._place(name, pm, after=after is not None)
        _refuse_placement(self._xml(name), lo, xml)
        marked = self._flag_rows(_PARA_ID_RE.sub("", xml))
        marked = PARA_RE.sub(lambda m: self._flag_para(m.group(0)), marked)
        # after, or the paragraphs it writes would be flagged twice
        marked = PARA_OPEN_RE.sub(self._flag_empty_para, marked)
        drawings = list(_DOCPR_ID_RE.finditer(marked))
        if drawings:
            top = _next_docpr_id(self.parts, name, self.parts.get(
                rels_name(name), b"").decode("utf-8"))
            marked = _splice(marked, [(m.start(1), m.end(1), str(top + k))
                                      for k, m in enumerate(drawings)])
        self._put(name, lo, hi, lead + marked + tail)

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
        source = _prose_run(para)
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

        Every pair is read off the equation AS IT STANDS, in one pass:
        read off the equation as the pairs before had left it, a swap
        ``[("i", "j"), ("j", "i")]`` met its own new run and was refused,
        and a chain ``[("i", "k"), ("k", "m")]`` nested a ``w:ins`` in a
        ``w:del`` and wrote one id twice (review, 2026-12-15). An
        equation inside a pending revision, a link or a field is refused,
        as prose there is.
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
        host = next((p for p in PARA_RE.finditer(self._xml(name))
                     if p.start() <= om.start() < p.end()), None)
        if host is not None and any(
                s <= om.start() - host.start() < e
                for s, e in _protected(host.group(0))):
            raise LayerError(f"{before!r}: the equation stands inside a "
                             f"pending revision, a link or a field")
        swaps: dict[str, str] = {}
        for old, new in subs:
            if not old or old == new:
                raise LayerError(f"{old!r} -> {new!r} is no change")
            if html.escape(old, quote=False) in swaps:
                raise LayerError(f"{old!r} is named twice")
            swaps[html.escape(old, quote=False)] = html.escape(
                new, quote=False)
        runs = [(m, texts[0]) for m in _MATH_RUN_RE.finditer(obj)
                if len(texts := _MATH_T_RE.findall(m.group(2))) == 1
                and texts[0] in swaps]
        for old, _new in subs:
            if html.escape(old, quote=False) not in {t for _m, t in runs}:
                raise LayerError(f"{before!r}: no maths run reads {old!r}")
        marks, next_id = self.marks, self._next
        edits = []
        for m, text in runs:
            tag, inner = m.group(1), m.group(2)
            t = _MATH_T_RE.search(inner)
            assert t is not None                # the filter above found one
            came = inner[:t.start(1)] + swaps[text] + inner[t.end(1):]
            pair = (f"{tag}{self._mark('del')}{inner}</w:del></m:r>"
                    f"{tag}{self._mark('ins')}{came}</w:ins></m:r>")
            edits.append((m.start(), m.end(), pair))
        obj = _splice(obj, edits)
        got = visible_text(accept(obj))
        if got != after or visible_text(reject(obj)) != before:
            self.marks, self._next = marks, next_id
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
        :class:`LayerError`.

        The ACCEPT view's printed text is held edit by edit, where each
        knows what it promised (:meth:`_edit`): read here, a tab on the
        wrong side of new words reads the same in the reject view."""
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


def _refuse_run(para: str, r: re.Match[str], fenced: list[tuple[int, int]],
                at: int, end: int, *, cut: bool) -> None:
    """Raise if the run `r` of `para` is inside a protected stretch
    (:func:`_protected`), or — when the edit `cut`s it, or writes at a
    point where it stands — holds a note mark, a field character or an
    object."""
    near = visible_text(para)[max(0, at - 10):end + 10]
    if any(fs <= r.start() < fe for fs, fe in fenced):
        raise LayerError(
            f"{near!r}: the edit touches a pending revision, a link or a "
            f"field, or its edge")
    if cut and _CUTTABLE_RE.search(_content(r.group(0))):
        raise LayerError(
            f"{near!r}: a run there holds a note reference, a field or an "
            f"object, which an edit neither cuts nor writes beside")


def _shed(left: str, right: str, start: int) -> tuple[str, str]:
    """The two halves of one `split_run`, with `left`'s content from
    `start` to its close moved to the FRONT of `right`'s — into a run set
    like `left` when `right` is empty."""
    close = left.rindex("</w:r>")
    moved = left[start:close]
    if not moved.strip():
        return left, right
    left = left[:start] + left[close:]
    host = right or left
    own = own_properties(host, "rPr")
    head = own[1] if own is not None else host.index(">") + 1
    if right:
        return left, right[:head] + moved + right[head:]
    return left, left[:head] + moved + "</w:r>"


def _shown(xml: str) -> list[tuple[str, str]]:
    """`xml` as ``(text, printed)`` pieces in document order
    (:data:`_SHOWN_RE`): text is both; a printing child is printed only,
    as its own tag, so two symbols differ; a deletion's text counts
    toward `visible_text`'s offsets, as `m:t` kept in a tracked equation
    does, and prints nothing."""
    out: list[tuple[str, str]] = []
    for m in _SHOWN_RE.finditer(xml):
        if m.group("gone") is not None:
            out += [(text, "") for text, _p in _shown(m.group("gone"))]
        elif m.group("text") is not None:
            text = html.unescape(m.group("text"))
            out.append((text, text))
        elif m.group("glyph") is not None:
            out.append(("", m.group("glyph")))
    return out


def _printed(xml: str) -> str:
    """What `xml` prints once every deletion in it is accepted."""
    return "".join(printed for _text, printed in _shown(xml))


def _promised(para: str, at: int, end: int, new: str, lean_left: bool
              ) -> str:
    """What `para` must print once an edit of visible ``[at, end)`` into
    `new` is accepted (:meth:`Layer._edit`): the deleted span from right
    before its first character to right after its last, and `new` there;
    an insertion right after the text before it (`lean_left`) or right
    before the text after it. What prints at a cut and is not text stays
    on the side away from the edit."""
    pieces = _shown(para)

    def place(offset: int, after_text: bool) -> int:
        seen = pos = 0
        for text, printed in pieces:
            if text and (seen < offset <= seen + len(text) if after_text
                         else offset < seen + len(text)):
                return pos + offset - seen
            seen += len(text)
            pos += len(printed)
        return pos

    printed = "".join(p for _t, p in pieces)
    lo = place(at, lean_left and at > 0 and at == end)
    hi = lo if at == end else place(end, True)
    return printed[:lo] + new + printed[hi:]


def _hits(text: str, sub: str) -> int:
    """How often `sub` is in `text`, OVERLAPPING hits counted, as
    `edit._locate_anchor` counts them: `str.count` skips them, so "1:1"
    was once in "1:1:1" and the edit went to the first (review,
    2026-12-15)."""
    return sum(1 for _m in re.finditer(f"(?={re.escape(sub)})", text))


def _prose_run(para: str) -> str:
    """The run new text in or beside `para` is set like: the first that
    shows text and is PROSE — not a link's label, a field's result or a
    note mark (`paragraph._NOT_PROSE_RPR`). `body.prose_props`'s rule
    (LI7, 2026-08-15), which the layer did not follow: copied, a
    citation's look printed new paragraphs and cells blue, linking
    nowhere (review, 2026-12-15). None at all: no look, which a reader
    sees through, rather than a link's."""
    fenced = [(m.start(), m.end()) for m in HYPERLINK_ANY_RE.finditer(para)]
    fenced += [(s, e) for s, e, _body in field_spans(para)]
    for r in RUN_RE.finditer(para):
        if (not visible_text(r.group(0))
                or any(s <= r.start() < e for s, e in fenced)):
            continue
        own = own_properties(r.group(0), "rPr")
        live = live_properties(own[2]) if own is not None else ""
        if not any(mark in live for mark in _NOT_PROSE_RPR):
            return r.group(0)
    return "<w:r></w:r>"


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
            who = _W_AUTHOR_RE.search(tag)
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


def _whole_blocks(xml: str) -> list[str]:
    """The kinds (``"p"``, ``"tbl"``) of the whole ``w:p``/``w:tbl``
    elements `xml` is, in order; empty unless it is one or more of them
    and nothing else between them but white space."""
    pos, kinds = 0, []
    while pos < len(xml.rstrip()):
        m = _BLOCK_OPEN_RE.match(xml, pos)
        if m is None:
            return []
        try:
            pos = m.end() if m.group(2) else matching_close(
                xml, m.end(), m.group(1))
        except ValueError:                  # never closed
            return []
        kinds.append(m.group(1))
    return kinds


def _end_before(part: str, at: int) -> int:
    """Where the last block before `at` ends: the range markers Word
    writes between blocks (`paragraph`'s `_BODY_MARKER_RE`) are no block,
    and are looked past."""
    before = part[:at].rstrip()
    while before.endswith("/>"):
        lt = before.rfind("<")
        if _BODY_MARKER_RE.fullmatch(before[lt:]) is None:
            break
        before = before[:lt].rstrip()
    return len(before)


def _refuse_placement(part: str, at: int, block: str) -> None:
    """Raise if the block, put in at `at`, would make a table Word joins
    to its neighbour, or leave a table with no paragraph after it. The
    range markers Word writes between blocks (`paragraph`'s
    `_BODY_MARKER_RE`) are no block, and are looked past."""
    nxt = at
    while (m := _BODY_MARKER_RE.match(part, nxt)) is not None:
        nxt = m.end()
    before = part[:_end_before(part, at)]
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
