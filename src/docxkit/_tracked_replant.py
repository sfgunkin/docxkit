"""A bookmark Compare moved onto RE-INSERTED text, set back over both copies.

Month_of_birth R19 (2026-11-19, backlog S2) trimmed words on both sides of
a first-mention label it kept, ``Chen and Park 2021`` inside its marker
bookmark ``Chen2021txt``. Word's Compare did not keep the label as common
text: it deleted the whole stretch, label included, and inserted
``"; " + label + ")."`` after it, with the bookmark only inside the
``w:ins``. Rejecting the round then dropped the bookmark, and the build
refused, correctly, on a clean edit that was not wrong. Compare at word
and at character level, with moves on and off, all did the same.

The repair rests on one property, measured on that redline in Word and in
the XML views (2026-11-19): **the order of an adjacent ``w:del`` and
``w:ins`` is invisible to both views** — accepting drops the one, rejecting
the other. So Word's own two elements are split at the label and
interleaved, and the bookmark is set over the pair::

    del[pre] ins[pre] <bookmarkStart> del[label] ins[label] <bookmarkEnd>
    ins[post] del[post]

Rejecting leaves the bookmark on the deleted copy, accepting on the
inserted one, and both views keep it over exactly the label: Word's
Accept All and Reject All gave ``'Chen and Park 2021'`` both ways. No
revision content is written — every run is one Compare wrote, in the
element kind Compare put it in — which is what CONTRIBUTING's rule against
hand-authored ``w:ins``/``w:del`` protects. The two placements that do
not reorder were measured too and each fails one view: the bookmark on
the deleted copy alone is lost on accept (Word and XML agree), and one
spanning both copies in Compare's order wraps the whole deleted sentence
on reject.

Each candidate is kept only when both views' visible text is unchanged
and both now hold the bookmark; anything else is left for the build's
refusal, which still names the cause (:func:`inserted_only_bookmarks`).

**Bookmark tags between the pair** (Month_of_birth R23, 2026-11-20). "(Table
A7 and Figure 4)." became "(Figure 4).", and Compare wrote
``del[Table A7 and Figure 4).] <start TableA7txt/> <start Figure4txt/>
<end TableA7txt/> ins[Figure 4 <end Figure4txt/> ).]``: the start of the
lost bookmark sits BETWEEN the two elements and only its end inside the
``w:ins``. Rejecting keeps that start, and only that, so the bookmark is
lost the same way. A gap of bookmark tags is therefore allowed between the
pair. The lost bookmark's half in it moves to the edge of the ``w:ins`` it
touches, which is the same place in the accepted view and nothing in the
rejected one. What remains of the gap must be point bookmarks (a start
followed directly by its own end), which cover no text. The gap goes back
on the side that leaves its accepted position as it was: in front of the
pair when the deletion comes first, after it when the insertion does.

**A marker wrapping the insertion from OUTSIDE** (Month_of_birth R51,
2026-12-08, backlog S4). "(Kun.uz 2025; UzDaily 2026)" lost its first
citation field and "; ". Compare deleted both fields and inserted the kept
one, writing ``UzDaily2026txt``'s start between the pair and its end AFTER
the ``w:ins``::

    del[field1 ; field2] <start> ins[field2] <end>

So the one tag on the insertion's far side is pulled to its edge as well,
and the R19 interleave splits the deletion at the field. Measured in Word
on that shape (2026-12-12): Accept All and Reject All both kept the
bookmark over ``'UzDaily 2026'``, with one field and two respectively.

**The label carried AWAY from its deleted copy** (Month_of_birth R27,
2026-11-20, backlog S2). A restructure moved ``(Lee and Lemieux 2010)``
four sentences on, and Compare wrote the deleted copy early and the
marked copy inside a later ``w:ins``, with kept text between. No single
bookmark can then mark the label in both views: Word's bookmark is one
range over the all-markup text, and a range holding both copies holds
the kept text between them, which both views show. Two other placements
were measured in Word on that redline and fail:

* the same name planted a second time, on the deleted copy: Word keeps
  ONE bookmark of a name (the inserted copy's), the other is dead
  weight in the XML, and Reject All drops the marker as before;
* the deleted copy alone: lost on accept (the R19 measurement above).

What works is the R19 property again, used on a different deletion: the
deleted run that touches the insertion is swapped in front of (or
behind) the label and drawn into the bookmark::

    del[D… d] ins[X <start> L <end> Y]
      ->  del[D…] ins[X] <start> del[d] ins[L] <end> ins[Y]

Accepting drops ``d`` and the bookmark is exactly the label; rejecting
drops the insertions and the bookmark is ``d``. Word on R27: Accept All
``'Lee and Lemieux 2010'`` and ``'Republic of Uzbekistan 1997'``,
Reject All ``'if selection'`` and ``','``, both bookmarks kept. **The
rejected view's marker is therefore on the wrong words** — a back-link
from the reference list lands next to where the citation will go, not
on the citation the baseline had. That is the price of the round being
shippable at all, so the build NAMES it for each bookmark (the note says
which words hold it) rather than passing it silently, and the exact
route is always tried first. Only one run is drawn in, the one that
touches the insertion, and it must show text: Word drops a range with
nothing a view keeps.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import chain

from . import revisions as _revisions
from ._xml import (
    BOOKMARK_NAME_RE,
    BOOKMARK_TAG_RE,
    TEXT_PARTS,
    Parts,
    visible_text,
)

#: One top-level child of a ``w:ins``/``w:del`` as Compare writes it: a
#: run, or an empty element (a bookmark tag). Anything else — a nested
#: revision, a move range, a smart tag — fails the cover check and the
#: candidate is left alone.
_CHILD_RE = re.compile(
    r"(?P<run><w:r\b[^>]*/>|<w:r\b[^>]*(?<!/)>.*?</w:r>)"
    r"|<w:[A-Za-z]+\b[^>]*/>",
    re.DOTALL)
#: An element's body that never crosses its own close tag.
_DEL = r"(?P<do><w:del\b[^>]*(?<!/)>)(?P<db>(?:(?!</w:del>).)*)</w:del>"
_INS = r"(?P<io><w:ins\b[^>]*(?<!/)>)(?P<ib>(?:(?!</w:ins>).)*)</w:ins>"
#: Bookmark tags and nothing else between the two (R23's shape).
_GAP = r"(?P<gap>(?:<w:bookmark(?:Start|End)\b[^>]*/>)*)"
#: A deletion and an insertion with only bookmark tags between them, in
#: either order: Compare writes the deletion first.
_DEL_INS_RE = re.compile(_DEL + _GAP + _INS, re.DOTALL)
_INS_DEL_RE = re.compile(_INS + _GAP + _DEL, re.DOTALL)
_ID_RE = re.compile(r'\bw:id="(\d+)"')
_TAG_RE = BOOKMARK_TAG_RE


def _children(body: str) -> tuple[list[str], set[int]] | None:
    """`body` as its top-level children and which of them are runs, or
    None if anything else is in it."""
    found = list(_CHILD_RE.finditer(body))
    if "".join(m.group(0) for m in found) != body:
        return None
    return ([m.group(0) for m in found],
            {i for i, m in enumerate(found) if m.group("run")})


def _sig(run: str) -> str:
    """A run as the accepted view would read it, its own tag's attributes
    (rsids) dropped: the deleted copy of a label and the inserted one
    compare equal."""
    run = "<w:r>" + run[run.index(">") + 1:]
    return (run.replace("<w:delText", "<w:t").replace("</w:delText>", "</w:t>")
            .replace("<w:delInstrText", "<w:instrText")
            .replace("</w:delInstrText>", "</w:instrText>"))


@dataclass(frozen=True)
class _Candidate:
    name: str
    start: int          # span of the del + ins pair in the part
    end: int
    rewritten: str
    #: The deleted text that holds the bookmark in the rejected view when
    #: it is NOT the label's own deleted copy (the neighbour route), else "".
    held_by: str = ""


def _label_span(kids: list[str], runs: set[int],
                name: str) -> tuple[int, int] | None:
    """Indexes of `name`'s start and end among an insertion's children,
    when exactly one pair is there and only runs lie between them."""
    starts = [i for i, k in enumerate(kids)
              if k.startswith("<w:bookmarkStart") and f'w:name="{name}"' in k]
    if len(starts) != 1:
        return None
    a = starts[0]
    bid = _ID_RE.search(kids[a])
    if not bid:
        return None
    end_id = f'w:id="{bid.group(1)}"'
    ends = [i for i, k in enumerate(kids)
            if k.startswith("<w:bookmarkEnd") and end_id in k]
    if len(ends) != 1 or ends[0] < a:
        return None
    b = ends[0]
    inner = range(a + 1, b)
    if not inner or any(i not in runs for i in inner):
        return None
    return a, b


def _wrapper(next_id: Iterator[int]) -> Callable[[str, list[str], str], str]:
    def wrap(opener: str, kids: list[str], kind: str) -> str:
        if not kids:
            return ""
        return (_ID_RE.sub(f'w:id="{next(next_id)}"', opener, count=1)
                + "".join(kids) + f"</w:{kind}>")
    return wrap


def _rewrite(ins_open: str, ins: tuple[list[str], set[int]], del_open: str,
             dele: tuple[list[str], set[int]], *, name: str,
             next_id: Iterator[int]) -> str | None:
    """The interleaved pair, or None when the label is not in the deletion
    exactly once."""
    (ins_kids, ins_runs), (del_kids, del_runs) = ins, dele
    span = _label_span(ins_kids, ins_runs, name)
    if span is None:
        return None
    a, b = span
    label = [_sig(ins_kids[i]) for i in range(a + 1, b)]
    sigs = [(i, _sig(k)) for i, k in enumerate(del_kids) if i in del_runs]
    hits = [n for n in range(len(sigs) - len(label) + 1)
            if [s for _, s in sigs[n:n + len(label)]] == label]
    if len(hits) != 1:
        return None
    d0 = sigs[hits[0]][0]
    d1 = sigs[hits[0] + len(label) - 1][0] + 1
    wrap = _wrapper(next_id)

    return (wrap(del_open, del_kids[:d0], "del")
            + wrap(ins_open, ins_kids[:a], "ins")
            + ins_kids[a]
            + wrap(del_open, del_kids[d0:d1], "del")
            + wrap(ins_open, ins_kids[a + 1:b], "ins")
            + ins_kids[b]
            + wrap(ins_open, ins_kids[b + 1:], "ins")
            + wrap(del_open, del_kids[d1:], "del"))


def _rewrite_neighbour(ins_open: str, ins: tuple[list[str], set[int]],
                       del_open: str, dele: tuple[list[str], set[int]], *,
                       name: str, ins_first: bool,
                       next_id: Iterator[int]) -> tuple[str, str] | None:
    """The pair with the deleted run that touches the insertion moved
    against the label, inside the bookmark; and that run's text. None when
    that run carries no visible text.

    With the deletion first, ``del[D… d] ins[X L Y]`` becomes
    ``del[D…] ins[X] <start> del[d] ins[L] <end> ins[Y]``; with the
    insertion first, ``ins[X L Y] del[d …D]`` becomes
    ``ins[X] <start> ins[L] del[d] <end> ins[Y] del[…D]``. Each step swaps
    an adjacent deletion and insertion, which neither view can see.
    """
    (ins_kids, ins_runs), (del_kids, del_runs) = ins, dele
    span = _label_span(ins_kids, ins_runs, name)
    if span is None or not del_kids:
        return None
    a, b = span
    k = 0 if ins_first else len(del_kids) - 1
    if k not in del_runs:
        return None
    held = visible_text(_sig(del_kids[k]))
    if not held.strip():
        return None
    wrap = _wrapper(next_id)
    start, end = ins_kids[a], ins_kids[b]
    x, label, y = ins_kids[:a], ins_kids[a + 1:b], ins_kids[b + 1:]
    if ins_first:
        new = (wrap(ins_open, x, "ins") + start + wrap(ins_open, label, "ins")
               + wrap(del_open, del_kids[:1], "del") + end
               + wrap(ins_open, y, "ins")
               + wrap(del_open, del_kids[1:], "del"))
    else:
        new = (wrap(del_open, del_kids[:k], "del") + wrap(ins_open, x, "ins")
               + start + wrap(del_open, del_kids[k:], "del")
               + wrap(ins_open, label, "ins") + end + wrap(ins_open, y, "ins"))
    return new, held


def _is_points(tags: list[str]) -> bool:
    """Every start in `tags` directly followed by its own end, and nothing
    else: bookmarks that cover no text, so moving them moves no range."""
    if len(tags) % 2:
        return False
    for start, end in zip(tags[::2], tags[1::2], strict=True):
        sid, eid = _ID_RE.search(start), _ID_RE.search(end)
        if (not start.startswith("<w:bookmarkStart")
                or not end.startswith("<w:bookmarkEnd")
                or sid is None or eid is None or sid.group(1) != eid.group(1)):
            return False
    return True


def _pull(gap: list[str], ins_body: str, name: str, *,
          ins_first: bool, far: str = ""
          ) -> tuple[str, list[str], bool] | None:
    """`ins_body` with `name`'s halves outside it moved to its edges, what
    stays in the gap, and whether `far` was used; None when the rest of the
    gap is not point bookmarks or a half is on the wrong side.

    A half can be in the gap (the R23 shape), or be `far`: the one tag
    directly on the insertion's OTHER side, after it when the deletion
    comes first. Month_of_birth R51 (2026-12-08): "(Kun.uz 2025; UzDaily
    2026)" lost its first citation field, and Compare deleted both fields
    and inserted the kept one with ``UzDaily2026txt``'s start in the gap
    and its end after the ``w:ins``. The bookmark held inserted text only,
    and rejecting dropped it.
    """
    tags = gap + _TAG_RE.findall(ins_body) + ([far] if far else [])
    starts = [t for t in tags if t.startswith("<w:bookmarkStart")
              and f'w:name="{name}"' in t]
    bid = _ID_RE.search(starts[0]) if len(starts) == 1 else None
    if bid is None:
        return None
    ends = [t for t in tags if t.startswith("<w:bookmarkEnd")
            and f'w:id="{bid.group(1)}"' in t]
    if len(ends) != 1:
        return None
    moved = [t for t in (starts[0], ends[0]) if t in gap]
    used = bool(far) and far in (starts[0], ends[0])
    rest = [t for t in gap if t not in moved]
    if len(moved) > 1 or not _is_points(rest):
        return None
    if used:
        # `_far_tag` reads only the half that edge can take: a start in
        # front when the insertion comes first, an end behind when not
        ins_body = far + ins_body if ins_first else ins_body + far
    if not moved:
        return ins_body, rest, used
    if moved[0] is starts[0]:           # a start before the insertion
        return None if ins_first else (moved[0] + ins_body, rest, used)
    return (ins_body + moved[0], rest, used) if ins_first else None


def _neighbour_candidates(xml: str, lost: set[str],
                          next_id: Iterator[int]) -> Iterator[_Candidate]:
    """Each lost bookmark inside a ``w:ins`` that directly touches a
    ``w:del`` whose run next to it is NOT the label's copy, with that run
    drawn into the bookmark (see the module docstring, R27)."""
    for pattern, ins_first in ((_DEL_INS_RE, False), (_INS_DEL_RE, True)):
        for m in pattern.finditer(xml):
            if m.group("gap"):
                continue
            names = [n for n in BOOKMARK_NAME_RE.findall(m.group("ib"))
                     if n in lost]
            dele = _children(m.group("db")) if names else None
            ins = _children(m.group("ib")) if dele is not None else None
            if dele is None or ins is None:
                continue
            for name in dict.fromkeys(names):
                got = _rewrite_neighbour(m.group("io"), ins, m.group("do"),
                                         dele, name=name, ins_first=ins_first,
                                         next_id=next_id)
                if got is not None:
                    yield _Candidate(name, m.start(), m.end(), got[0],
                                     held_by=got[1])


def _candidates(xml: str, lost: set[str],
                next_id: Iterator[int]) -> Iterator[_Candidate]:
    """Each lost bookmark sitting inside a ``w:ins`` that has a ``w:del``
    for a neighbour, either side, with that pair rewritten. Bookmark tags
    between the two are allowed as the module docstring says."""
    for pattern, ins_first in ((_DEL_INS_RE, False), (_INS_DEL_RE, True)):
        for m in pattern.finditer(xml):
            gap = _TAG_RE.findall(m.group("gap"))
            far = _far_tag(xml, m.start(), m.end(), ins_first=ins_first)
            # the far tag too: before an insertion that comes first it is
            # a START, the only half that carries the name
            names = [n for n in BOOKMARK_NAME_RE.findall(
                         m.group("ib") + m.group("gap") + far) if n in lost]
            dele = _children(m.group("db")) if names else None
            if dele is None:
                continue
            for name in dict.fromkeys(names):
                pulled = _pull(gap, m.group("ib"), name, ins_first=ins_first,
                               far=far)
                ins = _children(pulled[0]) if pulled else None
                if pulled is None or ins is None:
                    continue
                new = _rewrite(m.group("io"), ins, m.group("do"), dele,
                               name=name, next_id=next_id)
                if new is not None:
                    rest = "".join(pulled[1])
                    new = new + rest if ins_first else rest + new
                    start, end = m.start(), m.end()
                    if pulled[2]:
                        start -= len(far) if ins_first else 0
                        end += 0 if ins_first else len(far)
                    yield _Candidate(name, start, end, new)


#: One bookmark tag, read at the far edge of an insertion.
_END_AT_RE = re.compile(r"<w:bookmarkEnd\b[^>]*/>")
_START_BEFORE_RE = re.compile(r"<w:bookmarkStart\b[^>]*/>\Z")


def _far_tag(xml: str, start: int, end: int, *, ins_first: bool) -> str:
    """The bookmark tag directly on the insertion's far side of a pair at
    ``xml[start:end]``: an end right after it when the deletion comes
    first, a start right before it when the insertion does; else ""."""
    if ins_first:
        m = _START_BEFORE_RE.search(xml, max(0, start - 400), start)
    else:
        m = _END_AT_RE.match(xml, end)
    return m.group(0) if m else ""


def _names(xml: str) -> set[str]:
    return set(BOOKMARK_NAME_RE.findall(xml))


def _marked(xml: str, name: str) -> str | None:
    """The visible text `name` wraps in `xml`, or None when it is absent."""
    m = re.search(rf'<w:bookmarkStart\b[^>]*w:name="{re.escape(name)}"[^>]*/>',
                  xml)
    bid = _ID_RE.search(m.group(0)) if m else None
    if m is None or bid is None:
        return None
    end = re.search(rf'<w:bookmarkEnd\b[^>]*w:id="{bid.group(1)}"[^>]*/>',
                    xml[m.end():])
    return visible_text(xml[m.end():m.end() + end.start()]) if end else None


def _note(c: _Candidate, part: str, label: str) -> str:
    if not c.held_by:
        return (f"bookmark {c.name!r}: Compare deleted the text it marks and "
                f"inserted it again; set over both copies so rejecting keeps "
                f"it ({part})")
    return (f"bookmark {c.name!r}: Compare carried the text it marks away "
            f"from its deleted copy; it stays on the inserted {label!r}, and "
            f"the adjacent deletion {c.held_by!r} holds it in the rejected "
            f"view (rejecting puts the marker THERE, not on {label!r}) "
            f"({part})")


def _top_id(parts: Parts, part: str, xml: str) -> int:
    """The highest ``w:id`` in the whole PACKAGE, `part` read as `xml`.

    Revision ids are unique across parts — the lint's rule 8, because
    Word merges or drops revisions that share one — so a fresh id has
    to clear every part, not the one being repaired. Taken over the one
    part, a footnote replant on Month_of_birth R51 minted 144 while the
    body already held ``w:ins w:id="144"``; the lint refused the build,
    and every paper whose body ids run above its footnotes' would have
    been refused the same way (2026-12-08). Every ``word/*.xml`` part is
    read, bookmark and comment ids included: a fresh id only has to be
    unused, and over-reaching costs nothing.
    """
    ids = [int(i) for i in _ID_RE.findall(xml)]
    for name, data in parts.items():
        if name != part and name.startswith("word/") and name.endswith(
                ".xml"):
            ids.extend(int(i) for i in _ID_RE.findall(
                data.decode("utf-8", "replace")))
    return max(ids, default=0)


def replant_reinserted_bookmarks(parts: Parts, original: Parts, *,
                                 elsewhere: list[str] | None = None,
                                 ) -> list[str]:
    """Set each bookmark of `original` that rejecting `parts` would lose,
    because Compare re-inserted the text it marks next to the deleted
    copy, over both copies. Rewrites `parts` in place; returns what was
    repaired. See the module docstring for the measurement it rests on.

    `elsewhere`, when given, takes the R27 repairs INSTEAD of the return
    value: the bookmarks the rejected view now holds on other words than
    the baseline's. `build` says those as warnings — the note alone was
    a line among the repairs, for a marker that moves on reject.
    """
    wanted = set().union(*(_names(original[p].decode("utf-8"))
                           for p in TEXT_PARTS if p in original))
    done: list[str] = []
    for part in TEXT_PARTS:
        if part not in parts:
            continue
        xml = parts[part].decode("utf-8")
        if not _DEL_INS_RE.search(xml) and not _INS_DEL_RE.search(xml):
            continue
        tried: set[str] = set()
        while True:
            rejected = _revisions.reject(xml)
            lost = (wanted & _names(xml)) - _names(rejected) - tried
            if not lost:
                break
            top = _top_id(parts, part, xml)
            fresh = iter(range(top + 1, top + 1_000_000))
            accepted = _revisions.accept(xml)
            # the exact route first: a neighbour is the fallback for a
            # label whose deleted copy is not next to it
            for c in chain(_candidates(xml, lost, fresh),
                           _neighbour_candidates(xml, lost, fresh)):
                trial = xml[:c.start] + c.rewritten + xml[c.end:]
                t_acc = _revisions.accept(trial)
                t_rej = _revisions.reject(trial)
                label = _marked(accepted, c.name)
                if (visible_text(t_acc) == visible_text(accepted)
                        and visible_text(t_rej) == visible_text(rejected)
                        and label and _marked(t_acc, c.name) == label
                        and (_marked(t_rej, c.name) or "").strip()):
                    xml = trial
                    (elsewhere if c.held_by and elsewhere is not None
                     else done).append(_note(c, part, label))
                    break
                tried.add(c.name)
            else:
                break
        if xml != parts[part].decode("utf-8"):
            parts[part] = xml.encode("utf-8")
    return done
