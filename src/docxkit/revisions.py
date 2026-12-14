r"""Reading tracked changes, with Word's own accept/reject semantics.

Two things python-docx cannot do at all, because it only walks runs that
are direct children of a paragraph and a tracked insertion is nested
inside ``<w:ins>``: see the text of an insertion, and show either side of
a redline. A "blank" cell in a tracked document read through python-docx
is almost always this, not a real problem.

Simulating accept/reject correctly needs more than dropping ``w:ins`` and
``w:del`` blocks, and a naive version gives wrong answers on a perfectly
good deliverable:

* **A paragraph-mark revision MERGES paragraphs.** Compare encodes a
  split paragraph as an inserted mark, so rejecting it must join the
  remnant to the next paragraph rather than leave it standing. On the LE
  paper this made a bibliography entry look like it had lost its author
  and the paragraph counts come out 928 against 926 — both artifacts.
* **The mark flags live inside ``w:rPr`` and are NOT content.** Removing
  them as if they were is the bug that breaks naive handlers.
* **Moves are their own pair.** Compare writes ``w:moveFrom`` /
  ``w:moveTo``, which behave like del/ins but are invisible to code that
  only knows the latter.

The semantics here follow ``verify_tracked.py`` from the Life Expectancy
paper, which was written against Word's actual behaviour after a COM
accept-all hung for 25 minutes.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    # lxml is imported lazily in the functions below so `import docxkit`
    # does not pay for the parser; the ELEMENT type is still named, so
    # the stubs the dev extra installs see every call in this file. It
    # was `Any` throughout until 2026-09-03, which switched them off at
    # the one seam — accept/reject under the reject-all gate — where
    # they were meant to look (review, row 7).
    from lxml.etree import _Element

from ._xml import (
    MATH_OBJECTS,
    PARA_RE,
    PRINTED_CHILDREN,
    SECTPR_ORDER,
    delta_text,
    matching_close,
    used_prefixes,
    visible_text,
)
from .errors import DocxKitError

__all__ = [
    "FINAL",
    "ORIGINAL",
    "REVISION_RE",
    "WORD_ONLY",
    "DocxKitError",
    "ParagraphChange",
    "Revision",
    "accept",
    "by_author",
    "changed_paragraphs",
    "counts",
    "reject",
    "revision_elements",
    "revision_kinds",
    "revision_text",
    "rows_in_view",
    "spans",
    "text",
    "view_transform",
    "whitespace_only",
]

FINAL = "final"        # revisions accepted: what the document becomes
ORIGINAL = "original"  # revisions rejected: what it was before

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_OPEN_RE = re.compile(r"<w:(ins|del)\b[^>]*?(/?)>")
# Only these two need their real URIs: they are the namespaces this
# module looks elements up by. Every other prefix a fragment might use —
# wp14 on a drawing, w16du on a revision date, o and v on the survey
# questionnaires' VML — is opaque here, and the list of them is
# open-ended because Word adds more with each version. Chasing that list
# is what broke tables.read_all on the papers' own tracked deliverables,
# so unknown prefixes now get a placeholder URI instead: the element
# names survive serialization, which is all the text passes need.
_NS = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
       ' xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"')
_WRAPPER = "docxkitFragment"
_PLACEHOLDER = "urn:docxkit:undeclared:"
_RANGE_MARKERS = ("moveFromRangeStart", "moveFromRangeEnd",
                  "moveToRangeStart", "moveToRangeEnd")


def spans(xml: str) -> list[tuple[int, int]]:
    """(start, end) of every run-level ``w:ins`` / ``w:del``, outermost only.

    Self-closing marks are skipped. A ``<w:ins/>`` with no content is a
    property-level revision — a paragraph mark, table row, or run
    properties — which is not a text range and cannot carry a comment
    anchor. That one test is what separates the two kinds.
    """
    out, pos = [], 0
    while (m := _OPEN_RE.search(xml, pos)):
        if m.group(2) == "/":
            pos = m.end()
            continue
        end = matching_close(xml, m.end(), m.group(1))
        out.append((m.start(), end))
        pos = end                       # nested revisions ride along
    return out


def counts(xml: str) -> tuple[int, int]:
    """(insertions, deletions) as element counts.

    Useful as a health check on a deliverable: a redline whose counts have
    collapsed to single digits was opened in Word and accepted.
    """
    return (len(re.findall(r"<w:ins ", xml)),
            len(re.findall(r"<w:del ", xml)))


def _fragment_declarations(xml: str) -> str:
    """xmlns declarations covering every prefix the fragment uses."""
    declared = set(re.findall(r'xmlns:([\w.-]+)=', _NS))
    extra = "".join(f' xmlns:{p}="{_PLACEHOLDER}{p}"'
                    for p in sorted(used_prefixes(xml) - declared))
    return _NS + extra


def _parse(xml: str) -> tuple[_Element, bool]:
    """Parse a document or a bare fragment; True if it was wrapped.

    The BOM matters: ``str.lstrip()`` does not remove U+FEFF, so a
    document written with one looked like a fragment, got wrapped, and
    then had an XML declaration in the middle of an element.
    """
    from lxml import etree

    # str.lstrip() does not remove U+FEFF, so a document written with
    # a BOM looked like a fragment: it got wrapped, and then had an XML
    # declaration in the middle of an element.
    stripped = xml.lstrip("\ufeff \t\r\n")
    if stripped.startswith(("<?xml", "<w:document")):
        return etree.fromstring(stripped.encode("utf-8")), False
    wrapped = f"<{_WRAPPER} {_fragment_declarations(xml)}>{xml}</{_WRAPPER}>"
    return etree.fromstring(wrapped.encode("utf-8")), True


def _serialize(root: _Element, was_wrapped: bool) -> str:
    from lxml import etree

    if not was_wrapped:
        return str(etree.tostring(root, encoding="unicode"))
    return "".join(etree.tostring(child, encoding="unicode")
                   for child in root)


#: Parents whose `w:ins`/`w:del` child is a FLAG on the thing itself, not a
#: wrapper around content: `w:rPr` flags a paragraph mark, `w:trPr` a row.
#: Both share the element name with the content form, and treating either as
#: content is what breaks naive handlers — a row flag removed as if it were a
#: wrapper leaves the row standing, so an inserted table survived rejection.
_FLAG_PARENTS = (W + "rPr", W + "trPr")


#: Position markers that belong to the DOCUMENT, not to the revision
#: they happen to sit inside. Word writes a moved paragraph's citation
#: anchors INSIDE its `w:moveTo`, so rejecting the move removed the
#: element and took them with it — measured on DSI (2026-08-19): 127
#: bookmarks in the baseline, 125 in the rejected view, and the
#: bidirectional citation links the paper depends on quietly
#: one-directional. That compared the engine's view with the baseline,
#: not with Word, whose Reject All drops a bookmark spanning only moved
#: text (2026-11-22, :func:`_doomed_bookmarks`, which removes those
#: first); what is lifted is the rest. Comment markers are the same
#: shape: a comment whose range start is inside a rejected insertion is
#: one Word reports as damaged.
_ANCHOR_TAGS = ("bookmarkStart", "bookmarkEnd", "commentRangeStart",
                "commentRangeEnd", "commentReference")

#: Of those, the markers a BLOCK may hold. The four range markers are
#: `EG_RangeMarkupElements`, which `EG_BlockLevelElts` admits directly —
#: Word writes a `w:bookmarkStart` between two block elements itself.
#: `w:commentReference` is not one: it is run INNER content, valid only
#: inside a `w:r`, so lifting one to where a dropped PARAGRAPH stood
#: would put an element where the schema has no place for it.
_BLOCK_ANCHORS = tuple(t for t in _ANCHOR_TAGS if t != "commentReference")


def _lift_anchors(el: _Element,
                  tags: tuple[str, ...] = _ANCHOR_TAGS) -> None:
    """Move `el`'s position markers out to where `el` stands.

    Called before a revision element is REMOVED. The markers keep their
    order and their nesting relative to each other, so a start still
    precedes its end; what they no longer wrap is the text, because on
    a move that text is being restored somewhere else. Gate 5 is what
    says whether that is acceptable — `reject-all == baseline` sees both
    the count (`structure_counts`) and the empty paragraph left behind
    (`_paras`), which is the honest answer for a move this tool cannot
    undo cleanly.

    `tags` narrows what is lifted to what the destination can legally
    hold — see :data:`_BLOCK_ANCHORS`.
    """
    wanted = {W + tag for tag in tags}
    # `iter()` walks in document order, so the markers keep theirs and a
    # start still precedes its end
    markers = [m for m in el.iter() if m.tag in wanted]
    if not markers:
        return
    parent = el.getparent()
    if parent is None:
        return
    at = list(parent).index(el)
    for offset, marker in enumerate(markers):
        _parent(marker).remove(marker)
        parent.insert(at + offset, marker)


def _lift_math_anchors(el: _Element) -> None:
    """:func:`_lift_anchors` for something removed from inside an EQUATION.

    The range markers go where `el` stood, which an equation admits. A
    ``w:commentReference`` is run content, and lifted bare it sat
    directly under ``m:oMath`` or ``m:e``, where the schema has no place
    for it (review of 2026-11-01); it goes in a math run of its own.
    """
    _lift_anchors(el, _BLOCK_ANCHORS)
    refs = list(el.iter(W + "commentReference"))
    parent = el.getparent()
    if not refs or parent is None:
        return
    at = list(parent).index(el)
    for offset, ref in enumerate(refs):
        _parent(ref).remove(ref)
        holder = el.makeelement(MATH + "r", {})
        holder.append(ref)
        parent.insert(at + offset, holder)


#: What counts as CONTENT between a bookmark's start and its end, for
#: :func:`_doomed_bookmarks`. A field's own characters are content: a
#: bookmark round a citation whose result was deleted and whose code
#: survives is one Word keeps (Aging_Well 2026-08-27, `Olshansky2006txt`).
#: So is every run child that prints (`_xml.PRINTED_CHILDREN`, and the
#: marks a note, a page number or a positional tab put on the page): a
#: kept hyphen between two cuts kept nothing here before 2026-10-14.
#: A paragraph mark is content too, and is not an element; see
#: :func:`_marks_between`.
_BOOKMARKED = frozenset(W + tag for tag in (
    "t", "delText", "instrText", "delInstrText", "fldChar", "fldSimple",
    *PRINTED_CHILDREN, "sym", "drawing", "object", "pict",
    "footnoteReference", "endnoteReference", "footnoteRef", "endnoteRef",
    "ptab", "pgNum", "separator", "continuationSeparator", "dayShort",
    "dayLong", "monthShort", "monthLong", "yearShort", "yearLong",
    )) | {MATH + "t"}

_TEXT_BEARING = frozenset({W + "t", W + "delText", MATH + "t"})


def _doomed_bookmarks(root: _Element, tags: tuple[str, ...],
                      wants: Callable[[_Element, str], bool]
                      ) -> list[_Element]:
    """The start and end of each bookmark whose content all goes.

    `tags` are the sides the view removes: ``del`` and ``moveFrom`` on
    accept, ``ins`` and ``moveTo`` on reject (the move side only when
    the view applies moves, which a selective one never does). Word
    drops a bookmark with what it spans, and this engine
    kept it — measured 2026-10-12 against Word's Accept All and Reject
    All on the 116 kept redlines on this machine: 71 bookmarks in 15
    redlines were in this view and not Word's, the house ``*txt``
    back-link targets round a deleted citation for the most part, and
    none the other way. This rule predicts Word on 231 of the 232 views.

    A bookmark goes when its span holds content and every piece of it
    sits inside a removed side. One that spans surviving content stays,
    and so does an EMPTY one inside a revision — Word kept both of the
    two it met (HPPA 2026-10-10, `Findsent2011txt`, `Saisana2005txt`).
    A paragraph mark that stays between the two ends is surviving
    content, and so is a cell end, which is the last paragraph's mark.

    A move is removed content like any other. Measured 2026-11-22 on
    every distinct redline on this machine with a bookmark inside a
    move: 15 bookmarks inside a ``w:moveTo`` in 6 redlines, Compare's
    (`Lee2009txt`, Month_of_birth R28; `Brown2019txt`, Aging_Well; nine
    in one Loneliness Index redline), all gone from Word's Reject All;
    10 inside a ``w:moveFrom`` in 6 author-tracked files (`Alesina2019txt`,
    Political Budget Cycles; `Bradley2021txt`, Misconceptions), all gone
    from its Accept All. The engine kept all 25, so `revision ship`'s
    reject gate passed on back-links Word breaks (backlog S1). Every one
    spanned moved text only; :func:`_lift_anchors` still keeps a marker
    whose span reaches outside the move, or holds nothing.
    """
    if next(root.iter(W + "bookmarkStart"), None) is None:
        return []
    removed = _removed_content(root, tags, wants)
    if not removed:
        return []        # nothing goes, so nothing can go with it
    doomed: list[_Element] = []
    for start, end in _emptied_spans(root, "bookmark", removed, tags,
                                     wants):
        doomed.extend((start, end))
    return doomed


def _removed_content(root: _Element, tags: tuple[str, ...],
                     wants: Callable[[_Element, str], bool]
                     ) -> set[_Element]:
    """Every piece of content (:data:`_BOOKMARKED`) and every comment
    reference the view that removes `tags` takes out of `root`."""
    removed: set[_Element] = set()
    for el in root.iter(*(W + tag for tag in tags)):
        parent = el.getparent()
        if parent is not None and parent.tag not in _FLAG_PARENTS \
                and wants(el, _local(str(el.tag))):
            removed.update(_removed_with(el).iter(
                *_BOOKMARKED, W + "commentReference"))
    return removed


def _emptied_spans(root: _Element, kind: str, removed: set[_Element],
                   tags: tuple[str, ...],
                   wants: Callable[[_Element, str], bool]
                   ) -> list[tuple[_Element, _Element]]:
    """The (start, end) of each ``bookmark`` or ``comment`` range whose
    content all goes: it holds content, every piece of it is in
    `removed`, and no paragraph mark that stays lies between its ends
    (one flagged with any of `tags` goes).

    A flat pass over the tags that matter, not a recursive walk of every
    element: that walk cost 27-82 % of a whole accept or reject on the
    kept redlines (2026-10-14), and its self-referencing closure kept
    the parsed tree alive until the cycle collector ran.
    """
    first, last = ((W + "bookmarkStart", W + "bookmarkEnd") if kind ==
                   "bookmark" else (W + "commentRangeStart",
                                    W + "commentRangeEnd"))
    opened: dict[str | None, _Span] = {}
    candidates: list[tuple[_Element, _Element]] = []
    for el in root.iter(first, last, *_BOOKMARKED):
        if el.tag == first:
            opened[el.get(W + "id")] = _Span(el)
        elif el.tag == last:
            span = opened.pop(el.get(W + "id"), None)
            if span is not None and span.removed and not span.kept:
                candidates.append((span.start, el))
        elif opened and not (el.tag == W + "tab"     # a stop, not a tab
                             and _parent(el).tag == W + "tabs"):
            size = len(el.text or "") if el.tag in _TEXT_BEARING else 1
            gone = el in removed
            for span in opened.values():
                if gone:
                    span.removed += size
                else:
                    span.kept += size
    order = _Order(root) if candidates else None
    return [(start, end) for start, end in candidates
            if not _marks_between(root, start, end, tags, wants,
                                  order=order)]


_COMMENT_MARKS = tuple(W + t for t in ("commentRangeStart",
                                       "commentRangeEnd", "commentReference"))


def _doomed_comments(root: _Element, tags: tuple[str, ...],
                     wants: Callable[[_Element, str], bool]
                     ) -> list[_Element]:
    """Every marker of each comment Word drops with what it is on.

    `tags` are the sides the view removes: ``del`` and ``moveFrom`` on
    accept, ``ins`` on reject. Word deletes a comment outright — its
    range, its reference and its entry in ``comments.xml`` — when either
    its whole range goes (the bookmark rule) or its REFERENCE goes,
    whatever the range still holds: a comment whose reference run was
    typed in under tracking is gone on Reject All with its range of
    untouched text.

    Measured 2026-11-02 against Word's Accept All and Reject All, keyed
    by author, minute and text because Word renumbers every comment, on
    the 368 redlines on this machine that hold comments (backlog S2).
    The engine kept every comment — 2,055 that Word's Accept All drops,
    1,915 that its Reject All does — and matched Word on 267 accepted
    and 249 rejected views; this rule matches 362 and 356. The range
    rule alone matched 335 and 329, the reference rule alone 305 and
    300. It drops a comment Word keeps 3 times, all on reject: two in a
    tool-built redline whose comments are all by "Claude", one whose
    range opens inside a content control. What it still keeps that Word
    drops — 8 accepted and 12 rejected views, a few comments each — is a
    marker whose comment has no entry at all, an empty comment, a
    rejected move, and a handful with no pattern found.

    A move counts on accept: a comment on the text a ``moveFrom`` takes
    away goes, 4 views more and none wrong. Not on reject, where Word
    dropped one in a ``moveTo`` and kept others of the same shape, and
    including them traded 4 views right for 4 wrong. Under `where`,
    moves are never applied (:func:`accept`), so they never count.

    The engine views one part, so ``comments.xml`` keeps the dropped
    comment's entry; nothing reads the views for comments today.
    """
    if next(root.iter(W + "commentRangeStart", W + "commentReference"),
            None) is None:
        return []
    removed = _removed_content(root, tags, wants)
    if not removed:
        return []
    ids = {el.get(W + "id") for el in removed
           if el.tag == W + "commentReference"}
    ids |= {end.get(W + "id")
            for _, end in _emptied_spans(root, "comment", removed,
                                         tags[:1], wants)}
    return [el for el in root.iter(*_COMMENT_MARKS) if el.get(W + "id") in ids]


def _drop_comment_mark(mark: _Element) -> None:
    """Remove one comment marker, and a reference's run with it when the
    run holds nothing else (`hygiene._drop_comment_anchors`' rule)."""
    holder = _parent(mark)
    holder.remove(mark)
    if mark.tag == W + "commentReference" and \
            holder.tag in (W + "r", MATH + "r") and all(
                child.tag in (W + "rPr", MATH + "rPr") for child in holder):
        _parent(holder).remove(holder)


class _Order:
    """Document-order positions, and each paragraph with the position of
    its last descendant — where its mark sits — computed ONCE for every
    candidate a simulation asks about. Built per candidate it cost 20 s
    of a 20 MB view with 100 candidates, 0.27 s hoisted (review of
    2026-10-24)."""

    def __init__(self, root: _Element) -> None:
        self.at = {el: i for i, el in enumerate(root.iter())}
        self.paras: list[tuple[int, int, _Element]] = []
        for para in root.iter(W + "p"):
            last = para
            while len(last):
                last = last[-1]
            self.paras.append((self.at[para], self.at[last], para))


def _paragraph_of(el: _Element) -> _Element | None:
    """The nearest ``w:p`` holding `el`, or None at block level."""
    return next(el.iterancestors(W + "p"), None)


def _marks_between(root: _Element, start: _Element, end: _Element,
                   flags: tuple[str, ...],
                   wants: Callable[[_Element, str], bool],
                   *, order: _Order | None = None) -> bool:
    """Does a paragraph mark that STAYS lie between `start` and `end`?

    Asked only of a bookmark whose every other piece of content goes,
    which is rare, so the document-order positions are paid for only
    then — once per simulation (:class:`_Order`). A paragraph's mark
    sits after its last descendant; it stays unless its own ``w:rPr``
    flag is a side going (`flags`) and `wants` it — under a predicate a deleted
    mark left pending is still there.
    """
    if _paragraph_of(start) is _paragraph_of(end) is not None:
        return False                 # one paragraph: no mark between
    order = order or _Order(root)
    lo, hi = order.at[start], order.at[end]
    for at_para, at_last, para in order.paras:
        if at_para > hi:
            break
        # the mark follows `last`, so a start that IS `last` precedes it
        if not lo <= at_last < hi:
            continue
        mark = _mark_flag(para, flags)
        if mark is None or not wants(mark, "paragraph-mark"):
            return True
    return False


class _Span:
    """One open bookmark, and how much of what it spans goes and stays."""

    __slots__ = ("kept", "removed", "start")

    def __init__(self, start: _Element) -> None:
        self.start = start
        self.removed = 0
        self.kept = 0


def _parent(el: _Element) -> _Element:
    """The parent of an element this engine found UNDER a root.

    Every element a revision pass removes or unwraps was reached by
    iterating a root, so it has one — and `_parse` wraps a bare
    fragment in a root for exactly that reason. Said here rather than
    assumed at fifteen call sites: `getparent()` is ``_Element | None``,
    and while the annotations were `Any` the checkers could not see the
    fourteen sites that used the value unchecked, or the one that
    checked it AFTER (`_drop_row`, 2026-09-03).
    """
    parent = el.getparent()
    if parent is None:
        raise DocxKitError(
            f"revisions: {_local(str(el.tag))} has no parent — a revision "
            f"element cannot be the root")
    return parent


def _content_elements(root: _Element, tag: str) -> list[_Element]:
    """Elements of `tag` that wrap CONTENT, not a property-level flag."""
    return [el for el in root.iter(W + tag)
            if (parent := el.getparent()) is not None
            and parent.tag not in _FLAG_PARENTS]


@dataclass(frozen=True)
class Revision:
    """What a selective accept/reject predicate gets to decide on."""

    kind: str      # "ins" | "del" | "paragraph-mark"
    author: str
    date: str
    text: str      # the text the revision spans; "" for a paragraph mark


Where = Callable[[Revision], bool]

_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


def _info(el: _Element, kind: str) -> Revision:
    # The text the revision SPANS: for a math object's own flag that is
    # the object, which goes or stays with it — not the flag's empty
    # `w:rPr`, which showed a predicate `text=''` for a whole subscript
    # (review of 2026-11-01).
    text = "".join(t.text or "" for t in _removed_with(el).iter(
        W + "t", W + "delText", _M + "t"))
    return Revision(kind=kind,
                    author=el.get(W + "author", ""),
                    date=el.get(W + "date", ""),
                    text=text)


def by_author(*names: str) -> Where:
    """Predicate: the revision was made by one of `names`."""
    wanted = set(names)
    return lambda r: r.author in wanted


def whitespace_only(r: Revision) -> bool:
    """Predicate: an ins/del whose entire text is whitespace.

    The respacing noise a Compare with whitespace ON produces — safe to
    accept in bulk so the author reviews only substance. A paragraph
    mark is NOT whitespace by this rule: accepting one merges paragraphs,
    which is never a trivial change.
    """
    return r.kind in ("ins", "del") and r.text != "" and r.text.strip() == ""


def _unwrap(el: _Element) -> None:
    parent = _parent(el)
    at = list(parent).index(el)
    for child in list(el):
        parent.insert(at, child)
        at += 1
    parent.remove(el)


class ParagraphChange(NamedTuple):
    """One paragraph that a revision operation actually altered."""

    # `paragraph`, not `index`: a NamedTuple field called index shadows
    # tuple.index, which both type checkers reject and which would make
    # the method unreachable on every instance.
    paragraph: int          # 0-based position in the BEFORE document
    before: str             # "" when the paragraph was added
    after: str              # "" when the paragraph was removed


def changed_paragraphs(before: str, after: str) -> list[ParagraphChange]:
    """Which paragraphs a revision operation actually changed, by TEXT.

    The check to run after a selective accept or reject, because the
    obvious one lies. Word reports how many revisions it processed, and
    that number answers a different question: rejecting one author's
    changes through ``Revisions(i).Reject()`` reported 4 of 9 handled,
    while the paragraph-level insert/delete pairs came out as plain
    untracked text and only the run-level edits reverted. Nothing was
    corrupt and the count looked reasonable, which is what made it hard
    to see. Text is the thing the reader gets; count it instead.

    Paragraphs are aligned by content rather than by index, because
    accepting an inserted paragraph mark MERGES two paragraphs — under
    index pairing every paragraph after the merge reads as changed.
    """
    old = [visible_text(m.group(0)) for m in PARA_RE.finditer(before)]
    new = [visible_text(m.group(0)) for m in PARA_RE.finditer(after)]
    out: list[ParagraphChange] = []
    for tag, i1, i2, j1, j2 in SequenceMatcher(
            None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        width = max(i2 - i1, j2 - j1)
        for k in range(width):
            out.append(ParagraphChange(
                paragraph=i1 + k,
                before=old[i1 + k] if i1 + k < i2 else "",
                after=new[j1 + k] if j1 + k < j2 else ""))
    return out


def _removed_with(el: _Element) -> _Element:
    """What goes when the revision `el` is removed: `el` itself, or the
    equation OBJECT whose ``m:ctrlPr`` it sits in.

    Word records a math object an author typed with tracking on — a
    subscript, a fraction, a delimiter — as one flag in the object's own
    properties, ``<m:sSubPr><m:ctrlPr><w:ins><w:rPr/></w:ins>``, and
    leaves its runs unmarked; its Reject All then removes the object
    whole. Read as a wrapper round that `w:rPr`, the flag alone went and
    the object stayed: 66 subscripts and 15 equations in AFI's
    `afi_v11_ABLA.docx` survived a rejection Word's did not (measured
    with Word as the oracle, 2026-10-31). Only the flag in an object's
    OWN properties (`m:sSub` / `m:sSubPr`); one in an argument's
    ``m:ctrlPr`` flags no object and is still the flag alone.

    The flag may be nested: an object one author typed and another
    deleted is ``m:ctrlPr/w:ins/w:del`` (`CT_MathCtrlIns` admits the
    `w:del`), and the inner deletion removes the object as surely as
    the outer insertion does. Read as the flag alone, accepting it
    unwrapped the insertion and kept the object (review of 2026-11-01).
    """
    ctrl = el.getparent()
    while ctrl is not None and ctrl.tag in (W + "ins", W + "del"):
        ctrl = ctrl.getparent()
    if ctrl is None or ctrl.tag != MATH + "ctrlPr":
        return el
    props = ctrl.getparent()
    owner = props.getparent() if props is not None else None
    if (owner is None or props is None
            or _local(str(owner.tag)) not in MATH_OBJECTS
            or props.tag != owner.tag + "Pr"):
        return el
    return owner


def _enclosing_math(el: _Element) -> _Element | None:
    """The ``m:oMath`` this element sits in, if any."""
    node = el.getparent()
    while node is not None:
        if node.tag == MATH + "oMath":
            return node
        node = node.getparent()
    return None


def _glyphs(root: _Element) -> str:
    r"""Every math glyph in document order — the pruning invariant.

    An ``m:t`` with no text carries no glyph, and is skipped for the
    same reason :func:`_has_glyph` reads plain truthiness: the two have
    to agree about what a GLYPH is. They did not, and an author's empty
    run in an equation was the difference — `_has_glyph` called it a
    shell and the prune removed it, `_glyphs` counted it and the guard
    below then reported the removal as a change to the maths, so
    `accept` refused the whole document (2026-09-16).

    The ``\x00`` between them is still load-bearing: it keeps one run
    holding `ab` distinct from two holding `a` and `b`, so a prune that
    regrouped the glyphs a reader sees would not pass unnoticed.
    """
    return "\x00".join(text for t in root.iter(MATH + "t")
                       if (text := t.text))


def _has_glyph(el: _Element) -> bool:
    """Any descendant ``m:t`` carrying text.

    Plain truthiness, so U+00A0 counts: a non-breaking space in an
    equation is a deliberate spacer, and pruning it changes the render.
    """
    return any(t.text for t in el.iter(MATH + "t"))


#: What a REJECT prunes: empty math runs, and nothing structural.
_REJECT_PRUNES = frozenset({"r"})

#: Besides a glyph, what keeps a math object or an equation from being an
#: empty shell: anything else that prints or anchors a note (a run holding
#: only a `w:footnoteReference` has no `m:t`, and the prune deleted it from
#: every touched equation — MDI's comment 97 lost its reference so), a
#: comment's reference, and a revision still PENDING because a `where=`
#: predicate declined it, which the prune removed with its glyphless
#: object (review of 2026-11-01).
_SHELL_KEEPS = tuple(sorted(
    (_BOOKMARKED - _TEXT_BEARING) | {W + t for t in (
        "commentReference", "ins", "del", "moveFrom", "moveTo")}))


def _holds_content(el: _Element) -> bool:
    """A glyph, or anything in :data:`_SHELL_KEEPS`."""
    return _has_glyph(el) or next(el.iter(*_SHELL_KEEPS), None) is not None


def _drop_equation(om: _Element) -> None:
    """Remove an equation left with nothing in it, and keep what it marked.

    Its range markers go where it stood — or, inside a display block,
    where the block stands, since ``m:oMathPara`` holds equations only;
    a ``bookmarkStart`` lifted into the equation from an object removed
    a moment before went with it, and left a lone ``bookmarkEnd``
    (review of 2026-11-01). A display block left with no equation goes
    too: ``m:oMathPara`` requires one.
    """
    parent = _parent(om)
    para = parent if parent.tag == MATH + "oMathPara" else None
    outer = para if para is not None else om
    host = _parent(outer)
    at = list(host).index(outer)
    wanted = {W + tag for tag in _BLOCK_ANCHORS}
    for offset, marker in enumerate(
            [m for m in om.iter() if m.tag in wanted]):
        _parent(marker).remove(marker)
        host.insert(at + offset, marker)
    parent.remove(om)
    if para is not None and para.find(MATH + "oMath") is None:
        host.remove(para)


def _prune_math(maths: list[_Element], *, mode: str) -> None:
    """Drop the empty skeletons a removed revision leaves behind.

    Deleting the runs inside a fraction leaves ``<m:f><m:num/><m:den/>
    </m:f>`` standing, and Word renders that as an empty fraction box
    beside the surviving content — a visibly broken equation from a
    document the toolkit called clean. Word's own AcceptAllRevisions
    prunes these, which is exactly why the fault only ever appeared on
    the XML path, and why it took a visual render to catch.

    **Reject All does not** (measured 2026-10-31 with
    `tools/view_oracle.py --word`, 831 redlines). Rejecting the runs an
    author typed into an existing ``m:d`` or ``m:f`` leaves the object
    standing in Word, glyphless — four ``()`` and a fraction box in
    CC_age_gap's `ACC6_ARINA_07102024.docx`, which the engine pruned and
    Word kept. So on reject only empty math RUNS go (``_REJECT_PRUNES``;
    pruning nothing broke 45 files Word agrees with), and an equation
    left with no glyph at all still goes whole in both views: keeping
    those put the engine off Word in 94 files. An object Word records as
    typed whole is a different case, and goes with its flag — see
    :func:`_removed_with`.

    Only objects are pruned, never the slots they live in, and only
    inside equations a removal actually touched — a legitimately empty
    ``m:f`` elsewhere in the document is the author's business.

    Bottom-up, so a fraction emptied only by pruning its own children is
    seen as empty in the same pass.
    """
    kinds = MATH_OBJECTS if mode == FINAL else _REJECT_PRUNES
    for om in maths:
        if om.getparent() is None:
            continue                       # a nested one, already dropped
        before = _glyphs(om)
        for el in reversed(list(om.iter())):
            if el is om or el.getparent() is None:
                continue             # om itself, or gone with an ancestor
            # A comment or a processing instruction answers a CALLABLE
            # for `.tag`, and `_local` then `rsplit`s it — an
            # AttributeError naming cython, raised at an author whose
            # manuscript is the thing that failed (2026-09-16). Neither
            # is an equation object, so neither is the prune's business.
            if (isinstance(el.tag, str) and _local(el.tag) in kinds
                    and not _holds_content(el)):
                _lift_anchors(el, _BLOCK_ANCHORS)
                _parent(el).remove(el)
        if _glyphs(om) != before:          # never possible; never silent
            raise DocxKitError(
                "revisions: pruning an empty equation shell changed the "
                f"glyphs {before!r} -> {_glyphs(om)!r}")
        if not _holds_content(om):
            _drop_equation(om)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _mark_flag(para: _Element, tags: tuple[str, ...]) -> _Element | None:
    """The paragraph-mark revision element inside ``pPr/rPr``, if any."""
    ppr = para.find(W + "pPr")
    rpr = None if ppr is None else ppr.find(W + "rPr")
    if rpr is None:
        return None
    return next((el for t in tags
                 if (el := rpr.find(W + t)) is not None), None)


def _row_flag(row: _Element, tags: tuple[str, ...]) -> _Element | None:
    """The row-level revision element inside ``trPr``, if any."""
    trpr = row.find(W + "trPr")
    if trpr is None:
        return None
    return next((el for t in tags
                 if (el := trpr.find(W + t)) is not None), None)


def _lift_half_bookmarks(el: _Element) -> None:
    """Move out of `el`, to its place in its parent, every bookmark start
    or end whose partner is not inside `el` too.

    A row or a cell that goes took them with it, and left the other half
    behind: a ``bookmarkEnd`` pointing at no start, or a target whose
    start moved past the place it marks (review of 2026-10-24, two real
    files). A table row and a table both admit range markup between
    their children, so the half that stays has somewhere to stand.
    """
    seen: dict[str | None, list[_Element]] = {}
    for mark in el.iter(W + "bookmarkStart", W + "bookmarkEnd"):
        seen.setdefault(mark.get(W + "id"), []).append(mark)
    lonely = [marks[0] for marks in seen.values() if len(marks) == 1]
    if not lonely:
        return
    holder = _parent(el)
    at = holder.index(el)
    for mark in lonely:
        _parent(mark).remove(mark)
        holder.insert(at, mark)
        at += 1


def _drop_row(row: _Element) -> None:
    """Remove a row, and the table with it if nothing is left.

    Word deletes a table whose every row goes; leaving an empty ``w:tbl``
    behind would report one more table than the document has and, on the
    reject side, would not restore the baseline. Half a bookmark the row
    holds stays (:func:`_lift_half_bookmarks`).
    """
    table = next(row.iterancestors(W + "tbl"), None)   # before it detaches
    _lift_half_bookmarks(row)
    holder = _parent(row)
    holder.remove(row)
    # A row in a content control: the control goes with its last row,
    # rather than standing empty in the table (BACKLOG S4, 2026-09-29).
    if holder.tag == W + "sdtContent" and not any(
            isinstance(child.tag, str) for child in holder):
        sdt = holder.getparent()
        if sdt is not None and sdt.getparent() is not None:
            _parent(sdt).remove(sdt)
    if table is not None and not _own_rows(table):
        parent = table.getparent()
        if parent is not None:
            parent.remove(table)


#: A CELL's own revision flag, inside `w:tcPr`. Same shape as the row's
#: in `trPr` and named differently, so `_row_flag` cannot answer for it:
#: an accepted `w:cellDel` takes the whole `w:tc` with it.
#:
#: `w:cellMerge` is deliberately absent. It records a merge or a split,
#: not an appearance or a disappearance, and applying it means
#: recomputing `gridSpan` and `vMerge` across the row — a different
#: operation with a different failure mode, and no manuscript in the
#: corpus carries one to measure against. See :data:`WORD_ONLY` for what
#: that exclusion costs the caller, and what is done about it.
_CELL_FLAG = {"del": "cellDel", "ins": "cellIns"}


#: Pending kinds this package COUNTS and cannot APPLY: `accept` and
#: `reject` leave them exactly where they were, so no view derived here
#: resolves one and no path through this toolkit clears it. Only Word
#: can.
#:
#: The one member is `w:cellMerge`, for the reason argued above
#: `_CELL_FLAG`, and that judgement stands. What did not stand is
#: leaving the fact unsaid: `revision.state` counts a cell merge as
#: pending — rightly, it is an open verdict, and Word's Compare would
#: flatten it into the next baseline exactly as it would an insertion —
#: and `accept` then reported success and changed nothing, so a
#: manuscript whose only tracked change was a merge was a proposal for
#: ever and every refusal quoted a number the author could not act on
#: (BACKLOG S1, 2026-09-18).
#:
#: So the kinds are named here, `State.word_only` reports them apart
#: from the count, and the refusals that read that count say which of
#: them Word has to resolve. A kind leaves this tuple the day the
#: simulator learns to apply it, and `tests/test_revision_state.py`
#: holds it to that from both ends.
#:
#: `w:numberingChange` joined it on 2026-10-12, the same day it was first
#: COUNTED. It is not a snapshot like the `*PrChange` records: it sits in
#: `w:numPr` with the old number's TEXT in `w:original`, so there is no
#: element to put back, and the generic reject would empty the `w:numPr`
#: around it. Not counting it was the worse answer — a list renumbered
#: under tracking read as truth.
WORD_ONLY = ("cellMerge", "numberingChange")


def _cell_flags(cell: _Element, tags: tuple[str, ...]) -> list[_Element]:
    """EVERY cell-level revision element inside ``tcPr``, for these tags.

    A list rather than the first, because a rejected ``w:tcPrChange``
    can leave two: the snapshot brings its own ``w:cellDel`` and
    :data:`_OUTSIDE_SNAPSHOT` carries the live one across beside it.
    Removing one of a pair leaves the view still reporting a revision.
    """
    tcpr = cell.find(W + "tcPr")
    if tcpr is None:
        return []
    return [el for t in tags if (name := _CELL_FLAG.get(t))
            for el in tcpr.findall(W + name)]


def _grid_span(cell: _Element) -> int:
    """How many grid columns this cell occupies."""
    span = cell.find(f"{W}tcPr/{W}gridSpan")
    if span is None:
        return 1
    try:
        return max(1, int(span.get(W + "val", "1")))
    except ValueError:
        return 1


def _apply_cell_changes(root: _Element, vanish: tuple[str, ...],
                        keep: tuple[str, ...],
                        wants: Callable[[_Element, str], bool],
                        regridded: Sequence[_Element] = ()) -> None:
    """:func:`_apply_cell_revisions` over every table in the tree.

    Its own function for the reason the other extractions here are:
    inline, the two lines took `_simulate_where` from 24 to 25 and
    `test_complexity_debt` refused the commit. `regridded` are the grids
    whose ``w:tblGridChange`` this pass already applied; the caller holds
    the proxies, so ``is`` finds them again.
    """
    for table in list(root.iter(W + "tbl")):
        grid = table.find(W + "tblGrid")
        _apply_cell_revisions(table, vanish, keep, wants,
                              regridded=any(grid is g for g in regridded))


def _apply_cell_revisions(table: _Element, vanish: tuple[str, ...],
                          keep: tuple[str, ...],
                          wants: Callable[[_Element, str], bool],
                          *, regridded: bool = False) -> None:
    """Apply the CELL-level revisions in one table.

    Word serializes a deleted COLUMN cell-wise: every row keeps its
    ``w:tc``, marked ``w:cellDel`` in its ``w:tcPr`` with the content
    inside ``w:del``. Nothing here walked that. Accepting removed the
    content and left the emptied cell and its empty ``w:p`` standing, so
    "accept every revision" had four paragraphs the clean copy did not
    and `tracked.build`'s accept gate refused a batch Word itself
    accepts correctly (Aging_Well R79, 2026-09-02):

        UNACCEPTED body ¶44: intended ''  accepted ''

    Same family as the footnote-deletion shells `prune_orphans` cleans
    up: the deliverable is fine and the XML approximation of Word's
    accept is what was short.

    **The grid is corrected only when the deletion IS a column.** A
    table's ``w:tblGrid`` declares the columns the rows lay out against,
    so dropping a cell per row without dropping a ``w:gridCol`` leaves a
    phantom column. But cells can be deleted raggedly — different grid
    positions in different rows — and there is no column to remove then.
    Guessing one would corrupt the geometry of a table that is merely
    edited, so a ragged deletion takes its cells and leaves the grid
    alone.

    **Nor when a ``w:tblGridChange`` was applied** (`regridded`): the
    grid is then the one the view states, the old one restored on a
    reject, the new one kept on an accept, and trimming it removed a
    second column. A tracked column inserted at position 0 rejected to a
    one-column grid under a two-column table; at the END of the row the
    doomed index was past the restored grid, which is why LFP_Inflows'
    ninth column (2026-12-04) measured right and hid it.

    **A rejected INSERTED cell leaves its width to its neighbour**: the
    one on its left, the one on its right when it was first. Measured in
    Word 2026-12-08 (Reject All, then the table Word saved): new widths
    3000 | 3000 | 3360 rejected to 3000 | 6360, and 3360 | 3000 | 3000 to
    6360 | 3000. A column inserted at a neighbour's expense therefore
    rejects to the old table exactly, and that is the form
    `layer.Layer.insert_column` writes. Widths are added only where both
    are in twips; the grid follows when the cells went as a column. A
    rejected DELETION is not touched: the cell stays, nothing moves.
    """
    rows = table.findall(W + "tr")
    if not rows:
        return
    doomed: list[frozenset[int]] = []
    widened = False                  # an inserted cell left its width
    for row in rows:
        at = 0
        gone: set[int] = set()
        for cell in row.findall(W + "tc"):
            span = _grid_span(cell)
            doomed_here = [f for f in _cell_flags(cell, vanish)
                           if wants(f, "cell")]
            if doomed_here:
                gone.update(range(at, at + span))
                _lift_half_bookmarks(cell)
                inserted = any(f.tag == W + "cellIns" for f in doomed_here)
                if inserted:
                    _leave_width(cell)
                widened = widened or inserted
                row.remove(cell)
            else:
                # The SURVIVING side's mark is not content, so nothing
                # above reaches it: an accepted table kept one
                # `w:cellIns` per inserted cell and still reported it as
                # a revision. Applying one means removing its markup on
                # both sides — the same rule the row and paragraph-mark
                # handlers follow.
                for kept in _cell_flags(cell, keep):
                    if wants(kept, "cell"):
                        _parent(kept).remove(kept)
            at += span
        doomed.append(frozenset(gone))

    if not doomed[0] or len(set(doomed)) != 1 or regridded:
        return          # nothing went, raggedly, or the grid is settled
    grid = table.find(W + "tblGrid")
    if grid is None:
        return
    cols = grid.findall(W + "gridCol")
    if widened:
        stays = [i for i in range(len(cols)) if i not in doomed[0]]
        for i in sorted(doomed[0]):
            to = _neighbour(stays, i)
            if i < len(cols) and to is not None:
                _add_width(cols[to], cols[i], W + "w")
    for i, col in reversed(list(enumerate(cols))):
        if i in doomed[0]:
            grid.remove(col)


def _neighbour(kept: list[int], i: int) -> int | None:
    """The kept grid column a removed column `i` leaves its width to:
    the nearest on its left, else the nearest on its right."""
    left = [k for k in kept if k < i]
    right = [k for k in kept if k > i]
    return left[-1] if left else (right[0] if right else None)


def _leave_width(cell: _Element) -> None:
    """Add the inserted `cell`'s width to the cell Word gives it to on a
    reject: the previous ``w:tc`` in the row, else the next one. A cell
    already removed is no longer a sibling, so two adjacent inserted
    cells both reach the first that stays."""
    prev = cell.getprevious()
    while prev is not None and prev.tag != W + "tc":
        prev = prev.getprevious()
    to = prev
    if to is None:
        nxt = cell.getnext()
        while nxt is not None and nxt.tag != W + "tc":
            nxt = nxt.getnext()
        to = nxt
    if to is None:
        return
    mine, theirs = _twips_width(cell), _twips_width(to)
    if mine is not None and theirs is not None:
        _add_width(theirs, mine, W + "w")


def _twips_width(cell: _Element) -> _Element | None:
    """The cell's own ``w:tcW`` when it is in twips, else None: a
    percentage or an auto width has nothing to add."""
    tcw = cell.find(f"{W}tcPr/{W}tcW")
    if tcw is None or tcw.get(W + "type", "dxa") != "dxa":
        return None
    return tcw


def _add_width(to: _Element, source: _Element, attr: str) -> None:
    """`to`'s `attr` += `source`'s, both read as whole twips."""
    try:
        total = int(to.get(attr, "")) + int(source.get(attr, ""))
    except ValueError:
        return
    to.set(attr, str(total))


def _merge_into_next(para: _Element) -> None:
    """Word: losing a paragraph mark joins this paragraph to the next."""
    parent = _parent(para)
    nxt = para.getnext()
    while nxt is not None and nxt.tag not in (W + "p", W + "tbl"):
        nxt = nxt.getnext()
    if nxt is None or nxt.tag != W + "p":
        # Nothing can take what it holds — but the position markers are
        # the DOCUMENT's, not the dying paragraph's, so they stay where
        # it stood rather than going with it. Rejecting a moved
        # paragraph that preceded a TABLE dropped the pair Word had put
        # inside the `w:moveTo`: bookmarkStart x0 where the same
        # document followed by a PARAGRAPH keeps x1, and where the
        # baseline has one of each. In this corpus that bookmark is a
        # live `HYPERLINK` target, not litter (2026-09-16).
        _lift_anchors(para, _BLOCK_ANCHORS)
        parent.remove(para)
        return
    at = 0
    nxt_ppr = nxt.find(W + "pPr")
    if nxt_ppr is not None:
        at = list(nxt).index(nxt_ppr) + 1
    for child in list(para):
        if child.tag == W + "pPr":
            continue                    # the surviving paragraph's own wins
        nxt.insert(at, child)
        at += 1
    parent.remove(para)


#: Content revisions — an insertion, a deletion, a move. Read through
#: `_CONTENT_RE`, the insertion and deletion NAMES whole and in any
#: spelling: as the strings `<w:ins ` and `<w:ins/` a name a tab or a
#: newline ended was no revision (2026-09-17), and `<w:ins` alone also
#: begins `<w:insideH`, a table border. The moves were read as the bare
#: names `w:moveFrom`/`w:moveTo`, which happen to begin the RANGE markers
#: too: the markers belong here — `accept` and `reject` remove them, and
#: a document holding only those still needs applying — so they are
#: spelled out rather than caught by a prefix. `test_revision_state`
#: holds this list and `_REVISION_NAMES` together.
_CONTENT_MARKERS = ("<w:ins", "<w:del", "<w:moveFrom", "<w:moveTo")
_CONTENT_RE = re.compile(
    r"<w:(?:ins|del|moveFrom|moveTo|moveFromRangeStart|moveFromRangeEnd"
    r"|moveToRangeStart|moveToRangeEnd)(?=[\s/>])")
#: FORMATTING revisions. Word records a property change as a snapshot of
#: the OLD properties nested inside the new ones — `w:tcPrChange` holds a
#: whole `w:tcPr`. A cell whose only revision is one of these carries no
#: content marker at all, so a guard that looked for insertions alone
#: called the table clean and let a writer edit the historical snapshot.
#: A CELL's own flag belongs here rather than among the content markers:
#: it sits in `w:tcPr` like the other property revisions, and a cell
#: whose content was already empty carries nothing else at all.
_PROPERTY_MARKERS = ("<w:tcPrChange", "<w:trPrChange", "<w:tblPrChange",
                     "<w:tblPrExChange", "<w:pPrChange", "<w:rPrChange",
                     "<w:sectPrChange", "<w:tblGridChange",
                     "<w:numberingChange",
                     "<w:cellIns", "<w:cellDel", "<w:cellMerge")


#: Every element whose presence means a tracked change is PENDING, as one
#: pattern rather than as a predicate — because a caller that needs to
#: COUNT them, or read their authors, cannot use the booleans below and
#: was therefore writing its own narrower list.
#:
#: `revision.state` did exactly that: it counted `<w:ins ` and `<w:del `
#: alone, so a manuscript whose only pending change was a MOVE or a
#: FORMATTING change reported "0 pending -> TRUTH". That is the number the
#: protocol decides everything on. `build` refuses a baseline with pending
#: revisions because Word's Compare rebuilds a redline from ACCEPTED
#: content — so the guard that stops an author's open verdicts being
#: flattened into plain text was blind to five of the seven ways a verdict
#: can be open.
#:
#: The lookahead is load-bearing: without it `w:moveFrom` also matches
#: `w:moveFromRangeStart`, and a move would be counted twice.
#:
#: The cell trio was the EIGHTH way, found while teaching accept/reject
#: to apply them (2026-09-02). A `w:cellDel` is the whole record of a
#: deleted cell — Word writes no content marker for one that was already
#: empty, and none at all for a `w:cellMerge` — so a table whose column
#: deletion had nothing in it read as 0 pending, which is the number the
#: protocol decides everything on. Same defect as the move, one more
#: spelling.
#:
#: And a ninth and tenth, `tblPrExChange` and `numberingChange`, found
#: 2026-10-12 by comparing these lists with the SCHEMA rather than with
#: one another: a row's tracked `w:tblPrEx` change read as 0 pending, was
#: kept by accept and was not undone by reject (CC_age_gap's redline of
#: 2026-10-03). `test_revision_state` now holds the schema's list.
_REVISION_NAMES = ("ins", "del", "moveFrom", "moveTo", "tcPrChange",
                   "trPrChange", "tblPrChange", "tblPrExChange",
                   "pPrChange", "rPrChange", "sectPrChange",
                   "tblGridChange", "numberingChange",
                   "cellIns", "cellDel", "cellMerge")
REVISION_RE = re.compile(
    r"<w:(?:" + "|".join(_REVISION_NAMES) + r")(?=[ />])[^>]*>")


def revision_elements(xml: str) -> list[str]:
    """Every pending-revision element in `xml`, as its opening tag.

    The tag rather than a count, so a caller can read `w:author` off it —
    which is the whole reason the narrower copy existed.
    """
    return REVISION_RE.findall(xml)


#: The element's own name, off an opening tag :func:`revision_elements`
#: hands back.
_KIND_RE = re.compile(r"<w:(\w+)")


def revision_kinds(xml: str) -> dict[str, int]:
    """Those elements grouped by NAME: `{"rPrChange": 35, "ins": 2}`.

    `revision_elements` answers which elements are pending; a REFUSAL
    has to answer of what kind, because "36 revision(s) pending" over a
    file whose changes are all `w:rPrChange` sends an author through the
    body looking for an insertion that is not there — and ten of the
    fourteen kinds are invisible in Word's Simple Markup until they look
    for them. Read off the same tags as the count, so the two can never
    disagree about what is pending.

    Written once here rather than beside each reader: `_state` had this
    regex for `word_only` and `revision/_build` needed it for the
    refusal that BACKLOG S1 is about, which is two copies of one rule.
    """
    found: dict[str, int] = {}
    for tag in revision_elements(xml):
        if named := _KIND_RE.match(tag):
            found[named.group(1)] = found.get(named.group(1), 0) + 1
    return found


def _has_content_revisions(xml: str) -> bool:
    """An insertion, deletion or move — what accept/reject simulate."""
    return _CONTENT_RE.search(xml) is not None


def _has_revisions(xml: str) -> bool:
    """ANY tracked change, including a formatting-only one."""
    return (_has_content_revisions(xml)
            or any(marker in xml for marker in _PROPERTY_MARKERS))


#: The FORMATTING revisions, and what applying one means. Word records
#: a property change as a SNAPSHOT of the old properties nested inside
#: the new ones::
#:
#:     <w:rPr><w:sz w:val="20"/>
#:       <w:rPrChange …><w:rPr><w:sz w:val="24"/></w:rPr></w:rPrChange>
#:     </w:rPr>
#:
#: — the live properties are 10pt and the record says they were 12pt. So
#: accepting is dropping the record, and rejecting is putting the
#: snapshot back. Neither happened here for as long as this module
#: existed: both simulations passed a `*PrChange` straight through, so
#: an XML-accepted file still counted as a proposal, and `reject-all ==
#: baseline` — the gate that proves an author's veto is real — could not
#: fail on a formatting-only batch. `state` has known all seven kinds
#: since `22d5181`; the simulator knew three.
_PROPERTY_CHANGES = ("rPrChange", "pPrChange", "tcPrChange", "trPrChange",
                     "tblPrChange", "tblPrExChange", "sectPrChange",
                     "tblGridChange")

#: What the SNAPSHOT cannot hold, and where it sits in the live element.
#: A reject replaces the live properties with the snapshot's, so anything
#: the snapshot's own content model excludes has to be carried across by
#: hand or it is silently lost:
#:
#: * `pPrChange/pPr` is CT_PPrBase — no `w:rPr` (the paragraph MARK's own
#:   run properties, which carry the mark's insert/delete flag) and no
#:   `w:sectPr` (a section break lives there);
#: * `sectPrChange/sectPr` is CT_SectPrBase, which drops every header and
#:   footer reference — a rejected section-formatting change would take
#:   the running heads with it;
#: * a `w:tcPr`/`w:trPr` also carries the cell's and the row's own
#:   tracked insert/delete flags, and the row handler above needs the
#:   row's to still be there.
#:
#: The side says where they go back: CT_SectPr puts its references
#: FIRST, CT_PPr and CT_TcPr put theirs LAST.
_OUTSIDE_SNAPSHOT: dict[str, tuple[tuple[str, ...], str]] = {
    "pPrChange": (("rPr", "sectPr"), "last"),
    "sectPrChange": (("headerReference", "footerReference"), "first"),
    "tcPrChange": (("cellIns", "cellDel", "cellMerge"), "last"),
    "trPrChange": (("ins", "del"), "last"),
}


def _apply_property_changes(root: _Element, mode: str,
                            wants: Callable[[_Element, str], bool]
                            ) -> list[_Element]:
    """Accept or reject every formatting revision in the tree.

    Returns the ``w:tblGrid`` elements whose ``w:tblGridChange`` it
    applied: their grid is now the one the view states, which the cell
    pass must not trim a second time (:func:`_apply_cell_revisions`).
    """
    regridded: list[_Element] = []
    for tag in _PROPERTY_CHANGES:
        for change in list(root.iter(W + tag)):
            parent = change.getparent()
            if parent is None or not wants(change, tag):
                continue
            if tag == "tblGridChange":
                regridded.append(parent)
            title = tag == "sectPrChange" and _title_page(parent, change)
            if mode == FINAL:
                parent.remove(change)      # the live properties stay
                if title:
                    _keep_title_page(parent)
                continue
            names, side = _OUTSIDE_SNAPSHOT.get(tag, ((), "last"))
            carried = [c for c in parent if c is not change
                       and isinstance(c.tag, str)
                       and c.tag.rsplit("}", 1)[-1] in names]
            # the snapshot is the child the record's schema NAMES — `w:rPr`
            # in a `w:rPrChange`, `w:tblGrid` in a `w:tblGridChange` — and a
            # record with none says "there were no properties", for which
            # emptying the parent is exactly right. Not the first child:
            # XML allows a comment anywhere (2026-09-16), and markup
            # compatibility an ignorable extension element (2026-09-17),
            # and with either AHEAD of the snapshot the first child was
            # restored in its place — no properties, so the run came back
            # with none and nothing said. The first of two snapshots is
            # the one Word reads.
            snapshot = change.find(W + tag.removesuffix("Change"))
            for child in list(parent):
                parent.remove(child)
            for child in (snapshot if snapshot is not None else ()):
                parent.append(child)
            for i, child in enumerate(carried):
                if side == "first":
                    parent.insert(i, child)
                else:
                    parent.append(child)
            if title:
                _keep_title_page(parent)
    return regridded


_OFF_VALUES = ("0", "false", "off")


def _title_page(sect: _Element, change: _Element) -> bool:
    """Does Word give this section a different first page, reading the
    live properties AND the snapshot a ``w:sectPrChange`` keeps?

    Word does not track ``w:titlePg``. Measured on AFI r14 (2026-12-13),
    four variants of one Compare redline, each read as opened, after
    Accept All and after Reject All: with the flag in the live
    properties only, in the snapshot only, or in both, Word reported a
    different first page in all three views; with it in neither, in
    none. So the flag is ON when either place says so, in BOTH views —
    and a simulation that put the snapshot back on reject dropped a flag
    Word keeps, and disagreed with it about which footer page 1 prints.
    """
    snapshot = change.find(W + "sectPr")
    places = [c for c in sect if c is not change]
    places += list(snapshot) if snapshot is not None else []
    return any(c.tag == W + "titlePg"
               and c.get(W + "val", "1").lower() not in _OFF_VALUES
               for c in places)


def _keep_title_page(sect: _Element) -> None:
    """Put an ON ``w:titlePg`` in `sect`, in its schema slot, replacing
    any it holds (:func:`_title_page` says why it must be there)."""
    for old in sect.findall(W + "titlePg"):
        sect.remove(old)
    flag = sect.makeelement(W + "titlePg", {})
    rank = SECTPR_ORDER.index("titlePg")
    for i, child in enumerate(sect):
        name = (child.tag.rsplit("}", 1)[-1] if isinstance(child.tag, str)
                else "")
        if name in SECTPR_ORDER and SECTPR_ORDER.index(name) > rank:
            sect.insert(i, flag)
            return
    sect.append(flag)


def _simulate(xml: str, mode: str, where: Where | None = None) -> str:
    # The predicate-free views are CACHED: the audits and the sweep ask
    # for the same view of the same document several times in a row, and
    # simulating a 1,400-revision redline costs ~50ms each time. CPython
    # caches a str's hash, so repeat lookups on the same object are
    # near-free; maxsize stays small because each entry is a
    # megabyte-scale string.
    if where is None:
        return _simulate_clean(xml, mode)
    return _simulate_where(xml, mode, where)


@lru_cache(maxsize=4)
def _simulate_clean(xml: str, mode: str) -> str:
    return _simulate_where(xml, mode, None)


def _apply_content(root: _Element, vanish: tuple[str, ...],
                   keep: tuple[str, ...],
                   wants: Callable[[_Element, str], bool], *,
                   mode: str, selective: bool) -> list[_Element]:
    """Remove the side that goes and untrack the side that stays.

    Returns the equations a removal reached into, collected BEFORE the
    element leaves the tree so the caller's prune can be confined to
    them — which is the whole reason this hands something back.

    `selective` is "a predicate is in force". Under one MOVES are never
    touched: a ``moveFrom`` and its ``moveTo`` are one revision in two
    places, and applying one side alone rewrites the document into
    something neither version says. See :func:`accept`.
    """
    touched: list[_Element] = []
    for tag in vanish:
        for el in _content_elements(root, tag):
            if selective and tag in ("moveFrom", "moveTo"):
                continue               # moves are a pair; see accept()
            if wants(el, tag):
                gone = _removed_with(el)
                if gone.getparent() is None:
                    continue       # an object a second flag already took
                om = _enclosing_math(gone)
                if om is not None and not any(om is seen for seen in touched):
                    touched.append(om)
                if om is None:
                    _lift_anchors(gone)
                else:
                    _lift_math_anchors(gone)
                _parent(gone).remove(gone)
    for tag in keep:
        for el in _content_elements(root, tag):
            if selective and tag in ("moveFrom", "moveTo"):
                continue           # the pair is left whole; see accept()
            if not wants(el, tag):
                continue
            if mode == ORIGINAL:
                # restore this deletion's text to ordinary runs; global
                # conversion would also de-track the deletions a
                # predicate chose to LEAVE. A deleted FIELD's instruction
                # is `w:delInstrText`, and left as it is the field comes
                # back with no instruction any reader sees: a deleted
                # `HYPERLINK \l` stayed dead where Word's Reject All
                # restores it (review of 2026-10-10)
                for dt in list(el.iter(W + "delText", W + "delInstrText")):
                    dt.tag = W + ("t" if dt.tag == W + "delText"
                                  else "instrText")
            _unwrap(el)
    return touched


def _apply_rows(root: _Element, vanish: tuple[str, ...], keep: tuple[str, ...],
                wants: Callable[[_Element, str], bool]) -> None:
    """Table ROWS carry their own revision flag, in `trPr`, and it is the
    whole row that appears or disappears — an inserted table is encoded
    as nothing but flagged rows, so a simulation blind to them leaves
    the entire table standing (emptied of text) where Word removes it.

    Called BEFORE :func:`_apply_marks`: a row that goes takes its
    paragraphs with it.
    """
    for row in list(root.iter(W + "tr")):
        flag = _row_flag(row, vanish)
        if flag is not None and wants(flag, "row"):
            _drop_row(row)
            continue
        kept = _row_flag(row, keep)
        if kept is not None and wants(kept, "row"):
            _parent(kept).remove(kept)


def _apply_marks(root: _Element, vanish: tuple[str, ...],
                 keep: tuple[str, ...],
                 wants: Callable[[_Element, str], bool]) -> None:
    """Paragraph-MARK revisions, which are not content.

    The surviving side's flag is not content either, so unwrapping runs
    never reaches it: an accepted document kept one `w:ins` per inserted
    paragraph mark and still reported those as revisions. Applying a
    revision means removing its markup on both sides.
    """
    for para in list(root.iter(W + "p")):
        flag = _mark_flag(para, vanish)
        if flag is not None and wants(flag, "paragraph-mark"):
            _merge_into_next(para)
            continue
        kept = _mark_flag(para, keep)
        if kept is not None and wants(kept, "paragraph-mark"):
            _parent(kept).remove(kept)


def _simulate_where(xml: str, mode: str, where: Where | None = None) -> str:
    # A document with no revisions is its own accepted AND rejected view,
    # so there is nothing to simulate. Worth checking first: most
    # manuscripts are clean, and parsing a 1.7MB part to discover that
    # costs ~20ms every time — per table, in tables.read_all.
    #
    # This asked `_has_content_revisions`, on the reasoning that a
    # formatting snapshot is not something a text simulation can apply.
    # It is: see `_apply_property_changes`. A batch of nothing but
    # `w:rPrChange` came back byte-identical from BOTH views, which is
    # what let gate 5 pass on it without deciding anything.
    if not _has_revisions(xml):
        return xml
    root, wrapped = _parse(xml)
    vanish, keep = (("del", "moveFrom"), ("ins", "moveTo")) \
        if mode == FINAL else (("ins", "moveTo"), ("del", "moveFrom"))

    # Asked once per revision and remembered: the bookmark pass and the
    # content pass both consult it, and `where` may be a person's
    # judgment or an expensive lookup (review 2026-10-14). Keyed on the
    # element itself, which the dict keeps alive, so its identity holds.
    decided: dict[tuple[_Element, str], bool] = {}

    def wants(el: _Element, kind: str) -> bool:
        if where is None:
            return True
        key = (el, kind)
        if key not in decided:
            decided[key] = where(_info(el, kind))
        return decided[key]

    # BEFORE the content goes: `_apply_content` lifts a removed span's
    # markers out to where it stood, and what decides whether Word keeps
    # a bookmark is what it spanned while the revision was still there.
    # A selective view never applies a move, so its moved text stays.
    sides = vanish if where is None else vanish[:1]
    for marker in _doomed_bookmarks(root, sides, wants):
        _parent(marker).remove(marker)
    moves = ("moveFrom",) if mode == FINAL and where is None else ()
    for marker in _doomed_comments(root, (vanish[0], *moves), wants):
        _drop_comment_mark(marker)
    touched = _apply_content(root, vanish, keep, wants,
                             mode=mode, selective=where is not None)
    if where is None:
        for tag in _RANGE_MARKERS:
            for el in list(root.iter(W + tag)):
                _parent(el).remove(el)
    if touched:
        _prune_math(touched, mode=mode)
    _apply_rows(root, vanish, keep, wants)
    _apply_marks(root, vanish, keep, wants)

    # LAST, so the row and paragraph-mark handlers above still see the
    # `w:ins`/`w:del` flags a rejected `trPrChange`/`pPrChange` restore
    # would otherwise have moved out from under them.
    regridded = _apply_property_changes(root, mode, wants)

    # CELLS after it, which is the opposite placement and measured
    # rather than chosen. A `w:tcPrChange`'s SNAPSHOT carries its own
    # `w:cellDel` — Word records the cell's pre-change properties
    # including the delete mark — so a reject that runs the restore
    # afterwards puts back a flag stripped before it, and the rejected
    # view still reported a revision (Aging_Well R79). The vanish side
    # survives the restore either way: `_OUTSIDE_SNAPSHOT` carries the
    # live `cellIns`/`cellDel` across on purpose, which is what makes
    # this order safe where it is not for the row.
    _apply_cell_changes(root, vanish, keep, wants, regridded)
    return _serialize(root, wrapped)


def accept(xml: str, *, where: Where | None = None) -> str:
    """The document with revisions accepted.

    `where` accepts selectively: only revisions the predicate approves
    are applied and the rest stay tracked, which is the author-round
    workflow — accept the noise (:func:`whitespace_only`, or one
    author's edits via :func:`by_author`), leave the substance pending
    for a human. Under a predicate MOVES are never touched: a
    ``moveFrom`` and its ``moveTo`` are one revision in two places, and
    applying one side alone rewrites the document into something neither
    version says. Accept or reject moves with the full pass.
    """
    return _simulate(xml, FINAL, where)


def reject(xml: str, *, where: Where | None = None) -> str:
    """The document with revisions rejected.

    Insertions are dropped and deleted text is restored to ordinary runs,
    which is what makes the result readable as normal text. `where`
    rejects selectively, with the same move caveat as :func:`accept`.
    """
    return _simulate(xml, ORIGINAL, where)


def view_transform(view: str) -> Callable[[str], str]:
    """:func:`accept` for ``final``, :func:`reject` for ``original``.

    The one place the view names are validated — four modules used to
    carry their own copy of this dispatch, which is one modules'-worth
    of drift per error message.
    """
    if view == FINAL:
        return accept
    if view == ORIGINAL:
        return reject
    raise ValueError(f"view must be {FINAL!r} or {ORIGINAL!r}")


def rows_in_view(table_xml: str, view: str) -> list[bool]:
    """For each of a table's OWN rows, in order: is it in `view`?

    The raw→view row mapping, and the reason it exists: a table's rows
    in the document and its rows in a VIEW are not the same list. A row
    whose ``w:trPr`` carries ``w:del`` is gone from ``final``, one
    carrying ``w:ins`` is gone from ``original``, and a caller holding
    both — raw ``w:tr`` elements on one side, `Table.rows` on the
    other — cannot pair them by index.

    :func:`accept` and :func:`reject` only ever DROP rows here; nothing
    adds or reorders them. So a per-row answer is the whole mapping: the
    True entries, in order, are the view's rows.

    Nested tables are not this table's rows, matching ``tables.rows_of``
    — the two are read together, so they have to agree about what a row
    is.
    """
    view_transform(view)                   # validates the view name
    vanish = ("del", "moveFrom") if view == FINAL else ("ins", "moveTo")
    root, wrapped = _parse(table_xml)
    tbl = root.find(W + "tbl") if wrapped else root
    if tbl is None:
        return []
    return [_row_flag(tr, vanish) is None for tr in _own_rows(tbl)]


def _own_rows(tbl: _Element) -> list[_Element]:
    """The table's OWN rows, in order — at any depth but a nested table's.

    Not ``tbl.findall(W + "tr")``, which is direct children only and
    misses a row in a content control (``w:sdt`` > ``w:sdtContent`` >
    ``w:tr``), as templates write repeating sections. `rows_of` finds that
    row and `accept`/`reject` drop it, so this counted one row fewer than
    both, and `reorder_rows` refused the table as "a docxkit bug"
    (BACKLOG S4, 2026-09-29).
    """
    return [tr for tr in tbl.iter(W + "tr")
            if next(tr.iterancestors(W + "tbl"), None) is tbl]


def text(xml: str, view: str = FINAL) -> list[str]:
    """Visible text per paragraph, on one side of the tracked changes."""
    view_transform(view)                # validates; _simulate takes the name
    return list(_text_cached(xml, view))


@lru_cache(maxsize=8)
def _text_cached(xml: str, view: str) -> tuple[str, ...]:
    # Cached for the same reason as _simulate_clean; the walk over ~900
    # paragraphs costs ~7ms per call and callers repeat it. The public
    # function copies to a list so a caller mutating its result cannot
    # poison the cache.
    out = []
    for m in PARA_RE.finditer(_simulate(xml, view)):
        if (t := visible_text(m.group(0))).strip():
            out.append(t)
    return tuple(out)


def revision_text(xml: str, span: tuple[int, int]) -> str:
    """Text a single revision spans, insertions and deletions alike."""
    return delta_text(xml[span[0]:span[1]])
