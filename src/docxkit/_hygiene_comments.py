"""A comment that says the same thing twice.

Split out of ``hygiene.py`` on 2026-12-20; import from
:mod:`docxkit.hygiene`.

:func:`dedupe_comments` drops a repeated comment together with its
anchors in the text. :func:`_comment_key` is what "the same"
means, and :mod:`docxkit.tracked` counts by it.
"""
from __future__ import annotations

import bisect
import re
from collections import Counter

from ._hygiene_parts import _put_back
from ._xml import (
    COMMENT_RANGE_START_RE,
    COMMENT_REFERENCE_RE,
    COMMENTS,
    DOCUMENT,
    P_TAG_RE,
    Parts,
    text_parts,
    visible_text,
)


def dedupe_comments(parts: Parts) -> list[str]:
    """Drop a comment that says the same thing twice, and say which.

    Compare does not MERGE a comment present in both inputs: the
    baseline has the author's note because they wrote it, the clean
    master has it because an earlier round restored one Compare had
    dropped, and the redline hands the author their own note duplicated
    on the same table with no way to tell which copy to resolve (Word
    confirms `Comments.Count = 2`). Neither input is wrong, which is why
    this belongs to the build.

    Matched on **author plus whitespace-collapsed text, in one
    paragraph**. Never on id, which Compare renumbers; never on the
    exact anchor, since the two copies land on different runs of one
    paragraph — but on the PARAGRAPH, since a classified build gives
    many paragraphs the same reason under one author, and kept through a
    baseline those were cut to one per reason, anchors and all, by the
    next round (review of 2026-10-24). A copy with no anchor is the same
    note as any other.

    **The dropped copy's ANCHORS go with it**, from every text-bearing
    part: `commentRangeStart`, `commentRangeEnd`, and the whole run
    holding `commentReference` — the run, because a bare `<w:r>` left
    with only its `rPr` renders as nothing and is a second kind of
    litter. A reference pointing at a comment that no longer exists is
    what Word calls "the file appears to be corrupted", and it refuses
    the WHOLE document (found on Health Capacity to Work, 2026-08-24,
    bisected to the commit that wired this into `tracked.build`).

    That half was missing from the port. The paper script this
    generalises has a `strip()` beside its `duplicates()`, and only
    `duplicates()` came across — so the function was correct about the
    part it edited and silent about the one that breaks.

    The `commentsExtended` / `commentsIds` / `commentsExtensible`
    entries for the dropped copy are left orphaned, and that is safe:
    they key off paragraph ids, and Word opens, counts and threads the
    survivor correctly. Verified in Word rather than assumed — and worth
    saying plainly that the verification covered those three satellite
    parts and never looked at `document.xml`. A claim of Word
    verification sitting above a defect is worse than no claim.
    """
    return [_comment_note(key) for key in _dedupe_comment_keys(parts)]


def _dedupe_comment_keys(parts: Parts) -> list[tuple[str, str]]:
    """:func:`dedupe_comments`, answering with the FULL key of each
    dropped copy rather than its 60-character name — what a caller needs
    to ask where the copy came from without two notes that share a
    prefix reading as one."""
    xml = parts.get(COMMENTS, b"").decode("utf-8", "replace")
    if not xml:
        return []
    dropped: list[tuple[str, str]] = []
    gone: list[str] = []
    seen: dict[tuple[str, str], set[int | None]] = {}
    where = _comment_paragraphs(parts.get(DOCUMENT, b"").decode(
        "utf-8", "replace"))
    out, at = [], 0
    # `(?<!/)>` — the guard PARA_RE and RUN_RE both carry, for the same
    # reason. CT_Comment's block content is optional, so an EMPTY
    # comment is written `<w:comment w:id="2" w:author="A"/>` and
    # without the guard one match opens on it and closes on the NEXT
    # comment's `</w:comment>`. That match then carries two comments'
    # text and one of their ids: the pair reads as a duplicate, both
    # definitions are cut, and `gone` collects only the id it found —
    # so the OTHER comment's anchors stay in the body pointing at a
    # definition that no longer exists. A dangling `commentReference`
    # is what Word calls "unreadable content", which is the failure
    # this function's anchor sweep was added to prevent, arriving
    # through a different door.
    for m in _COMMENT_RE.finditer(xml):
        key = _comment_key(m.group(0))
        cid = re.search(r'w:id="(\d+)"', m.group(0))
        here = where.get(cid.group(1)) if cid else None
        places = seen.get(key)
        if places is not None and key[1] and (
                here is None or None in places or here in places):
            dropped.append(key)
            if cid:
                gone.append(cid.group(1))
            out.append(xml[at:m.start()])
            at = m.end()
            continue
        seen.setdefault(key, set()).add(here)
    if not dropped:
        return []
    out.append(xml[at:])
    parts[COMMENTS] = "".join(out).encode("utf-8")
    _drop_comment_anchors(parts, gone)
    return dropped


def _comment_paragraphs(doc: str) -> dict[str, int]:
    """Comment id -> the offset of the paragraph its anchor opens in:
    the last ``w:p`` to open before its range start, else its reference
    mark."""
    opens = [m.start() for m in P_TAG_RE.finditer(doc)
             if m.group(0) != "</w:p>" and not m.group(1)]
    marks = sorted([*COMMENT_RANGE_START_RE.finditer(doc),
                    *COMMENT_REFERENCE_RE.finditer(doc)],
                   key=lambda m: (m.re is COMMENT_REFERENCE_RE, m.start()))
    out: dict[str, int] = {}
    for m in marks:
        if m.group(1) not in out:
            i = bisect.bisect_right(opens, m.start()) - 1
            out[m.group(1)] = opens[i] if i >= 0 else -1
    return out


# `(?<!/)>` — the guard PARA_RE and RUN_RE both carry; see the note in
# `dedupe_comments` for what an EMPTY comment does without it.
_COMMENT_RE = re.compile(r"<w:comment\b[^>]*(?<!/)>.*?</w:comment>",
                         re.DOTALL)


def _comment_key(comment_xml: str) -> tuple[str, str]:
    """What makes two comments the SAME note: author and collapsed text.

    Through `visible_text`, not a bare `w:t` scrape: one copy written by
    the author's Word and one restored by an earlier round from another
    writer differ in ESCAPING — `&quot;` against a literal `"` — and two
    spellings of one note are the duplicate `dedupe_comments` exists to
    find, not two notes.
    """
    author = re.search(r'w:author="([^"]*)"', comment_xml)
    return (author.group(1) if author else "",
            " ".join(visible_text(comment_xml).split()))


def _comment_note(key: tuple[str, str]) -> str:
    """How a de-duplicated comment is NAMED in a report."""
    return f"{key[0]}: {key[1][:60]}"


def _comment_counts(parts: Parts) -> Counter[tuple[str, str]]:
    """How many times a package holds each comment, by the key
    `dedupe_comments` reads — so a caller can ask where a dropped copy
    CAME from with the same reading of what makes two comments one."""
    xml = parts.get(COMMENTS, b"").decode("utf-8", "replace")
    return Counter(key for key in map(
        _comment_key, (m.group(0) for m in _COMMENT_RE.finditer(xml)))
        if key[1])


def _drop_comment_anchors(parts: Parts, ids: list[str]) -> None:
    """Remove every anchor for `ids` from the text-bearing parts.

    Three things per id, and the third is a RUN rather than an element:
    the reference sits inside a run of its own, and deleting only the
    `<w:commentReference/>` leaves a `<w:r>` carrying nothing but its
    `rPr`, which renders as nothing and is litter of a second kind.

    Every text part, not `document.xml`: a comment can be anchored in a
    footnote, and an endnote is where several journals put the whole
    apparatus.
    """
    if not ids:
        return
    # ONE pass over each part for ALL the ids. The loops used to nest
    # the other way round, so N duplicate comments meant N decodes of
    # every text part and 2N runs of the tempered-lookahead pattern
    # below, which is the costliest regex in this module. Measured at
    # 71 ms for forty ids on a small body — nobody was waiting on it.
    # What earns the change is that the shape invites being copied.
    #
    # Any spelling of an anchor: another producer closes it ` />` or
    # gives a range `w:displacedByCustomXml` after the id, and an exact
    # `w:id="…"/>` left those behind pointing at a dropped comment. And
    # `(?<!/)>` on the run: `<w:r w:rsidR="…"/>` is an EMPTY run, and taken
    # as the reference run's open tag the cut ran from it across whatever
    # lay between — a paragraph boundary, merging two paragraphs
    # (2026-09-17).
    which = "|".join(re.escape(cid) for cid in ids)
    anchor = re.compile(rf'<w:commentRange(?:Start|End)\b[^>]*'
                        rf'\bw:id="(?:{which})"[^>]*/>')
    reference = re.compile(
        rf"<w:r(?: [^>]*)?(?<!/)>(?:(?!</w:r>).)*?"
        rf'<w:commentReference\b[^>]*\bw:id="(?:{which})"[^>]*/>'
        rf"(?:(?!</w:r>).)*?</w:r>", re.DOTALL)
    for name, xml in text_parts(parts):
        _put_back(parts, name, xml, reference.sub("", anchor.sub("", xml)))
