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
    HYPERLINK_ANY_RE,
    PARA_RE,
    RUN_RE,
    SECTPR_RE,
    TEXT_PARTS,
    Parts,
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
from .revisions import accept, by_author, reject, revision_elements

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
        """``ins``/``del`` marks by this author, across the text parts."""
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
    """``ins``/``del`` marks `author` holds across the text parts."""
    out: Counter[str] = Counter()
    for name in TEXT_PARTS:
        if name not in parts:
            continue
        for tag in revision_elements(parts[name].decode("utf-8")):
            kind = tag[len("<w:"):].split(None, 1)[0].rstrip("/>")
            who = _AUTHOR_ATTR_RE.search(tag)
            if kind in ("ins", "del") and who is not None \
                    and html.unescape(who.group(1)) == author:
                out[kind] += 1
    return out


def _texts(xml: str) -> list[str]:
    return [visible_text(m.group(0)) for m in PARA_RE.finditer(xml)]
