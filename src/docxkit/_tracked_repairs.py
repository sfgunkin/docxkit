"""The repairs `tracked.build` runs on Word's Compare output: stage 2.

Between the comparison and the gates, a declared list of passes
(:data:`REPAIRS`, and :data:`AFTER_GATES` once the gates have spoken)
puts back what Compare dropped or rewrote, comments the revisions, and
checks after each pass that it kept what it declares it keeps
(:func:`_repair`, :data:`INVARIANTS`). No Word here: every pass works on
the parts.

Moved out of `tracked.py` on 2026-12-20, each function as it stood —
the module split REVIEW_2026-12-15 offered. `tracked` re-exports every
name, so `docxkit.tracked.<name>` still resolves, and `build` stays in
the facade with the Word seam.

One thing did move with the code: a pass reads its helpers from THIS
module's globals. A test that replaces one a pass calls — say
`compare_collateral`, for `_step_dropped` — must replace it here;
rebinding the name on `tracked` no longer reaches the pass.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from . import comments as _comments
from . import hygiene as _hygiene
from . import revisions as _revisions
from ._tracked_gates import (
    _bookmark_marks,
    compare_collateral,
    return_note_spaces,
)
from ._tracked_replant import replant_reinserted_bookmarks
from ._tracked_report import BuildReport
from ._xml import (
    COMMENTS,
    DOCUMENT,
    ENDNOTES,
    FOOTNOTES,
    Parts,
    element_spans,
    hoist_links_out_of_tracked,
    internal_links,
    visible_text,
)
from .authors import initials_for, prune_people
from .comments import RevisionContext
from .errors import ScaffoldMissing

Classifier = Callable[[RevisionContext], str | None]


@dataclass(frozen=True)
class _Round:
    """One build between its stages: the redline being repaired, the two
    documents it must reproduce, and what is said about it.

    Frozen: a stage changes the PACKAGE (`parts`, in place) and the
    report, never which package or which report the round is about."""

    parts: Parts
    original: Parts
    revised: Parts
    report: BuildReport
    say: Callable[[str], None]
    carry: tuple[str, ...]
    whitespace: bool
    classify: Classifier | None
    generic: str | None
    tables: str
    author: str


def _comment_pass(parts: Parts, classify: Classifier, *,
                  generic: str | None, tables: str, author: str,
                  inputs: tuple[Parts, ...], report: BuildReport,
                  say: Any) -> None:
    """The XML half of an annotated build: a balloon per revision.

    Four things the review of 2026-10-14 found missing here, each one
    already true of :func:`annotate_in_place`:

    * **No scaffold, nothing to comment.** Word seeds a comment on
      revision 1 of the BODY; a batch whose only change is a footnote
      has none, and `annotate` then died on ``KeyError:
      word/comments.xml`` after the full Compare. A body with no span
      has nothing this pass can anchor, so it is said and skipped; a
      body with spans and no scaffold is refused by name.
    * **Credit.** Clones copied the template's author, and the template
      is Word's user's seed or a referee's comment carried in. Every
      comment the inputs do not explain is credited to `author`.
    * **`generic=None` means bare.** Word's comments under that flag
      read :data:`docxkit.comments.SCAFFOLD`; `reclassify` gives each
      one the classifier's second chance, with the XML context, and
      whatever still reads it is removed.
    * The template itself is cut down to one paragraph
      (`comments._plain`).

    And three the review of 2026-10-24 found, each the two comment paths
    drifting apart again:

    * **Word's own comments on a span are re-decided here.** The comment
      Word seeds on its revision 1 — and any its maths pass left on a
      revision it could not accept — was a span `annotate` skipped as
      anchored. Under `generic=None` its one second chance was
      `reclassify`, which showed the classifier the marker tag: no text,
      a window ending before the revision, so revision 1 went bare or
      took a neighbour's reason; and where Word's revision 1 was several
      XML spans, each sat inside two balloons. Its anchors come out, and
      it becomes the balloon of the first span it covered, with the
      reason THIS pass decides, or goes when there is none.
    * **What no balloon reaches is said**, not counted as classified:
      moves, property-only changes and every revision in a note were
      never shown to the classifier while the build printed
      "unclassified: 0" (:attr:`BuildReport.uncommented`).
    * Comments this pass wrote are credited once, here; `_credit_new`
      takes the rest, ``dateUtc`` with them.
    """
    doc = parts[DOCUMENT].decode("utf-8")
    if not _comments.has_scaffold(parts):
        if not _revisions.spans(doc):
            report.mark("no body revision to comment")
            say("comments: none — the body carries no revision a comment "
                "can anchor on")
            return
        raise ScaffoldMissing(
            "the redline has revisions to comment and no comment to clone: "
            "Word did not seed one. "
            + ("Every revision of the body is inside a text box, which "
               "Word's Revisions collection does not list, so it had none "
               "to seed on; comment those by hand"
               if _all_in_text_boxes(doc) else
               "See the WARNING lines above for what Word said"))
    credit = _comments.Credit(author, initials_for(author),
                              _comments._now())
    uncommented = _comments._unreachable(parts)
    reuse = _reanchor_word_comments(parts, inputs)
    added, unclassified = _comments._annotate(
        parts, classify, generic=generic, tables=tables, credit=credit,
        reuse=reuse)
    if not generic:
        bare = [cid for cid in _marked(parts, _comments.SCAFFOLD)
                if cid in _unexplained(parts, inputs)]
        _comments.remove(parts, bare)
        unclassified += len(bare)
    _credit_new(parts, inputs, credit)
    report.comments_added, report.unclassified = added, unclassified
    report.uncommented = uncommented
    report.mark(f"annotated {added} revisions in XML")
    say(f"comments: {added} added, unclassified: {unclassified}")
    for what in uncommented:
        say(f"  no balloon can reach {what}: the classifier was not asked "
            f"about it")


def _all_in_text_boxes(doc: str) -> bool:
    """Is every revision span of `doc` inside a text box?"""
    boxes = element_spans(doc, "txbxContent")
    spans = _revisions.spans(doc)
    return bool(spans) and all(any(lo <= s < hi for lo, hi in boxes)
                               for s, _e in spans)


def _unexplained(parts: Parts, inputs: tuple[Parts, ...]) -> set[str]:
    """Ids of the comments no input explains — the ones this build's Word
    session or its XML pass wrote.

    Counted the way the de-duplication counts (`_hygiene._comment_key`):
    each input copy of a note explains one copy here, and only what is
    left over was written by this build."""
    held = sum((_hygiene._comment_counts(p) for p in inputs), Counter())
    com = parts.get(COMMENTS, b"").decode("utf-8")
    out: set[str] = set()
    for m in _comments._COMMENT_RE.finditer(com):
        key = _hygiene._comment_key(m.group(0))
        if held[key] > 0:
            held[key] -= 1
        elif key[1]:                # nothing here writes a comment of no text
            out.add(m.group(2))
    return out


def _reanchor_word_comments(parts: Parts,
                            inputs: tuple[Parts, ...]) -> dict[int, str]:
    """The comments Word made in this build that sit on a revision span,
    anchors taken out: span index -> comment id, for `_annotate` to
    re-decide (see :func:`_comment_pass`).

    Each goes to the FIRST span its range opened on; a span two of them
    claim keeps the first, and the second is left where Word put it."""
    doc = parts[DOCUMENT].decode("utf-8")
    com = parts.get(COMMENTS, b"").decode("utf-8")
    word = _unexplained(parts, inputs) - _comments._ours_by(com, None)
    if not word:
        return {}
    starts = [s for s, _e in _revisions.spans(doc)]
    reuse: dict[int, str] = {}
    for r in _comments._ranges(doc):
        if r.cid not in word:
            continue
        first = next((i for i, s in enumerate(starts)
                      if r.start - _comments._ANCHOR_SLACK <= s < r.end),
                     None)
        if first is not None and first not in reuse:
            reuse[first] = r.cid
    for cid in reuse.values():
        doc = _comments._anchor_re("commentRangeStart", cid).sub("", doc)
        doc = _comments._anchor_re("commentRangeEnd", cid).sub("", doc)
        doc = _comments._drop_reference_run(doc, cid)
    parts[DOCUMENT] = doc.encode("utf-8")
    # the spans are counted again on the doc without those anchors, and an
    # anchor is no span, so the indices still hold
    return reuse


def _marked(parts: Parts, text: str) -> list[str]:
    """Ids of the comments whose whole text is `text`."""
    com = parts.get(COMMENTS, b"").decode("utf-8")
    return [m.group(2) for m in _comments._COMMENT_RE.finditer(com)
            if " ".join(visible_text(m.group(3)).split()) == text]


def _credit_new(parts: Parts, inputs: tuple[Parts, ...],
                credit: _comments.Credit) -> int:
    """`credit` on every comment no input explains that this pass did not
    already credit — Word's — returns how many.

    Its ``dateUtc`` moves with its ``w:date``: restamped alone, a Word
    comment read two times an hour apart (review of 2026-10-24)."""
    com = parts.get(COMMENTS, b"").decode("utf-8")
    mine = _unexplained(parts, inputs) - _comments._ours_by(com, None)
    if mine:
        com = _comments._restamp(com, mine, credit)
        side = {name: parts[name].decode("utf-8")
                for name, _close in _comments._SIDE_PARTS if name in parts}
        for cid in mine:
            _comments._set_date_utc(com, side, cid,
                                    _comments._utc_of(credit.date))
        parts[COMMENTS] = com.encode("utf-8")
        for name, xml in side.items():
            parts[name] = xml.encode("utf-8")
    return len(mine)


def _return_spaces(parts: Parts, revised_parts: Parts, report: BuildReport,
                   say: Any, *, fold_space: bool) -> None:
    """The space Compare deletes after a note mark, given back BEFORE the
    gates read the redline — a Compare artefact, not an edit. See
    :func:`return_note_spaces`."""
    report.returned_spaces = return_note_spaces(parts, revised_parts,
                                                fold_space=fold_space)
    for note in report.returned_spaces:
        say(f"  {note} (Compare deleted it with the full stop)")


def _carry_rewrites(parts: Parts, original_parts: Parts,
                    revised_parts: Parts, report: BuildReport,
                    say: Any) -> None:
    """What Compare REWRITES rather than drops, so nothing else sees it.

    `compare_collateral` answers "what is missing", and neither of these
    is missing. `settings.xml` is present and rebuilt with Track Changes
    off; the comments part is present and carrying one note twice. Both
    reach the author, and both were per-paper scripts before they were
    here (HCW's `dedupe_comments.py` and the settings patch in its
    `redline.py`).

    **A duplicate is not always the inputs'.** The math pass comments
    every resolved math revision through Word, before this runs, and a
    paragraph holding two of them gets the same rule's text twice. AFI r7
    (2026-10-05) had no comment in either input, and every build said it
    had de-duplicated one "present in BOTH inputs" — a cause that could
    not be true, sending its reader to inspect two clean files. So each
    dropped note is COUNTED in the redline and in each input, on its full
    key, and named by where its copies came from.
    """
    if _hygiene.keep_tracking(parts, original_parts):
        report.carried_properties.append("w:trackRevisions")
        say("  carried across: Track Changes was ON and Compare wrote a "
            "fresh settings.xml with it off — an author editing a "
            "'tracked' manuscript whose typing is not being recorded is "
            "the quietest way to lose a round")
    # The view, from the same rebuilt settings part: Word persists the
    # Compare window's Draft view with markup hidden, and a redline that
    # opens looking clean has failed at the one thing it is for.
    report.shown_markup = _hygiene.show_markup(parts, revised_parts)
    for note in report.shown_markup:
        say(f"  {note}")
    made = _hygiene._comment_counts(parts)
    dropped = _hygiene._dedupe_comment_keys(parts)
    report.deduped_comments = [_hygiene._comment_note(k) for k in dropped]
    in_original = _hygiene._comment_counts(original_parts)
    in_revised = _hygiene._comment_counts(revised_parts)
    for key, note in zip(dropped, report.deduped_comments, strict=True):
        source = _dedupe_source(made[key], in_original[key],
                                in_revised[key])
        say(f"  de-duplicated a comment {source}: {note}")


def _dedupe_source(copies: int, in_original: int, in_revised: int) -> str:
    """Where the copies of a comment the build found twice came from.

    COUNTS, not membership: Compare carries each input's comments, so
    the inputs explain at most ``in_original + in_revised`` copies and
    only what is left over was written by the build. A note the revised
    input already held twice is that input's duplicate, and blaming the
    math pass for it was the same false cause this exists to remove
    (review of 2026-10-08).
    """
    held = in_original + in_revised
    if copies > held:
        if not held:
            return ("in NEITHER input — this build's math pass wrote it "
                    "twice (Word comments each resolved math revision, "
                    "and two in one paragraph draw the same rule)")
        which = ("baseline and revised inputs" if in_original and in_revised
                 else "baseline input" if in_original else "revised input")
        return (f"in the {which}, and written again by this build's math "
                f"pass")
    if in_original and in_revised:
        return "present in BOTH inputs"
    which = "baseline" if in_original else "revised"
    return f"already held twice by the {which} input"


def _carry_parts(parts: Parts, revised_parts: Parts,
                 original_parts: Parts, *, carry: tuple[str, ...],
                 report: BuildReport, say: Callable[[str], None]) -> None:
    """Put back what Compare dropped, from the clean copy or the baseline.

    Two sources on purpose. The clean copy is the usual one and is not
    always A source: when Word ate the part THERE too, restoring from it
    restores nothing and every gate agrees, because every gate compares
    the redline against that same clean copy. The baseline still has it,
    so it is asked second and reported apart — "this build went back a
    version for these" is a different sentence, and the one case where
    an author might want to look.

    Whether to fall back at all is a judgment, and it was made on
    measurement. Across 197 manuscripts in these projects `customXml/`
    holds Word's `<b:Sources>` bibliography store in 146 of them and
    `docProps/custom.xml` holds `ZOTERO_PREF` in 68 — the database
    behind every CITATION field, and what makes Zotero recognise a
    document as one it manages. Six carry an MSIP sensitivity label
    besides. Losing any of it stops the author's citation workflow with
    nothing red anywhere.

    Against that, "the author deleted it deliberately" is a thin story
    for these particular parts: Word barely exposes custom properties
    and does not expose the data store at all, so it is not something a
    prose edit does on purpose. The way to MEAN it stays explicit —
    `strip_parts`, and `[batch] carry` for a paper that wants something
    else.
    """
    # Names first, against the CLEAN copy only — the copy the parts gates
    # compare with. Compare renumbers the headers and footers it keeps,
    # so until they carry the clean copy's names a name it dropped can
    # be one it reused, and carrying that name restores nothing (LI7
    # SIR-3). The baseline pass below must not rename them back.
    for move in _hygiene.unrenumber_furniture(parts, revised_parts):
        say(f"  renamed back: {move} (Compare renumbers the headers and "
            f"footers it keeps; this one prints what the clean copy's "
            f"part of that name prints, at the same section and type)")
    report.carried = _hygiene.restore_parts(parts, revised_parts,
                                            prefixes=carry)
    for name in report.carried:
        # It said "it is not referenced from the body, so it goes back
        # with its content type and a free rId". True of the data
        # store, and false of the two parts where it matters: a header
        # or footer IS referenced from the body, from the section
        # properties, and that reference is the whole difficulty. The
        # sentence sent the one reader who would have looked at the
        # sectPr somewhere else.
        say(f"  carried across: {name} (Compare drops it; it goes back "
            f"with its content type, a free rId and — for a header or "
            f"footer — its section reference, reconciled against the "
            f"baseline's type map rather than appended beside whatever "
            f"Compare re-typed)")
    report.carried_from_baseline = _hygiene.restore_parts(
        parts, original_parts, prefixes=carry)
    for name in report.carried_from_baseline:
        say(f"  carried from the BASELINE: {name} (the clean copy no "
            f"longer has it either — `strip_parts` is how to mean "
            f"its removal)")


def _hoist_links(parts: Parts) -> list[str]:
    """Every link Compare left INSIDE a run-level tracked change, hoisted.

    `w:ins`, `w:del`, `w:moveTo` and `w:moveFrom` hold runs, not links
    (lint rule 4b). :func:`docxkit._xml.hoist_links_out_of_tracked` puts
    the link around the change and splits the change at it, with fresh
    ids unique across the package; the visible text, the link and its
    target are untouched, and so is every part with no such link (byte
    for byte). One note per part repaired.
    """
    names = [n for n in parts
             if n.startswith("word/") and n.endswith(".xml")]
    notes: list[str] = []
    for name in names:
        xml = parts[name].decode("utf-8")
        if "<w:hyperlink" not in xml:
            continue
        others = [parts[o].decode("utf-8") for o in names if o != name]
        new, hoisted = hoist_links_out_of_tracked(xml, others)
        if hoisted:
            parts[name] = new.encode("utf-8")
            notes.append(f"{name}: {hoisted} link(s) Compare wrote inside a "
                         f"tracked change, now wrapped around it")
    return notes


# ---------------------------------------------------- stage 2: repairs

#: The stories a repair's invariant is measured on: what the author reads.
_STORIES = (DOCUMENT, FOOTNOTES, ENDNOTES)
#: And what every page prints. No repair but the carry exists to change
#: a header or footer, and none was measured there until 2026-12-15.
_FURNITURE_RE = re.compile(r"word/(?:header|footer)\d*\.xml")


def _is_story(name: str) -> bool:
    return name in _STORIES or _FURNITURE_RE.fullmatch(name) is not None


def _fold_math(xml: str) -> str:
    """`xml` with each EQUATION's text downgraded the way Word
    re-serialises it — and the prose as it is: folding the whole
    paragraph excused an edited prose en dash as Word's doing, the
    narrowing `validate` made on 2026-11-25 (review of 2026-12-15)."""
    return _hygiene._MATH_T_RE.sub(
        lambda m: m.group(1) + _hygiene._downgraded(m.group(2)) + m.group(3),
        xml)


def _anchors_in(xml: str) -> tuple[tuple[tuple[str, str], ...],
                                   tuple[tuple[str, str], ...]]:
    """Every bookmark as (name, the words it marks) and every internal
    link as (target, label) in one view's XML, sorted. A link with no
    words is left out: it is nothing a reader sees or clicks, and the
    hoist leaves one in the view that drops the change it wrapped."""
    return (tuple(sorted(_bookmark_marks(xml))),
            tuple(sorted((a, label) for a, label in internal_links(xml)
                         if label.strip())))


def _seen(parts: Parts, words: tuple[str, ...],
          anchors: tuple[str, ...] = (), *, body_only: bool = False,
          fold: bool = False) -> tuple[object, ...]:
    """Each story's visible text in each of `words`' views, then its
    anchors in each of `anchors`' (:func:`_anchors_in`); equations
    folded to Word's downgrades when `fold`. The header and footer parts
    are stories too, unless `body_only`."""
    names = [DOCUMENT] if body_only else (
        [n for n in _STORIES if n in parts]
        + sorted(n for n in parts if _FURNITURE_RE.fullmatch(n)))
    out: list[object] = []
    for name in names:
        if name not in parts:
            continue
        xml = parts[name].decode("utf-8")
        if fold:
            xml = _fold_math(xml)
        out += [tuple(_revisions.text(xml, view)) for view in words]
        out += [_anchors_in(_revisions.view_transform(view)(xml))
                for view in anchors]
    return tuple(out)


_BOTH = (_revisions.FINAL, _revisions.ORIGINAL)

#: What a repair may declare it keeps, each as the measure taken before
#: and after the pass. "nothing" is a READER: no part may change at all.
#:
#: The ANCHORS are what most of the repairs can actually break, and the
#: words were all they declared until 2026-12-15: the replant moves
#: bookmark ranges, the hoist rewrites links, the comment pass and the
#: carried rewrites cut anchors in and out — and a bookmark onto other
#: words, or a link onto another target, keeps every word in place. So
#: each view's bookmarks by (name, marked words) and links by (target,
#: label). Comment anchors are not among them: placing and removing
#: those is what two of these passes are for.
INVARIANTS: dict[str, Callable[[Parts], object]] = {
    "the body's words": lambda p: _seen(p, _BOTH, body_only=True),
    "the words": lambda p: _seen(p, _BOTH),
    "the rejected words": lambda p: _seen(p, (_revisions.ORIGINAL,)),
    "the words, math glyphs aside": lambda p: _seen(p, _BOTH, fold=True),
    "the words and anchors": lambda p: _seen(p, _BOTH, _BOTH),
    # the replant's own: it GIVES the rejected view a bookmark, which is
    # the repair, and must leave the accepted one where it was
    "the words, and the accepted anchors": lambda p: _seen(
        p, _BOTH, (_revisions.FINAL,)),
}


@dataclass(frozen=True)
class Repair:
    """One pass over Compare's output, and the invariant it declares.

    Each pass still proves its own safety where it judges a candidate
    (`return_note_spaces` keeps a space only when fewer paragraphs fail
    to accept); what this adds is the CENTRAL check after each pass, so
    a gate that fails after the repairs can be traced to the pass that
    changed what it said it would not (`BuildReport.repair_breaks`).
    """

    name: str
    run: Callable[[_Round], None]
    keeps: str          # "nothing", or a key of INVARIANTS


def _step_carry(run: _Round) -> None:
    # The data store is not referenced from the body, so putting it
    # back is three mechanical edits and no judgment — which is
    # exactly the sort of thing that belongs here rather than in a
    # paper's script directory, hand-run after every single build.
    _carry_parts(run.parts, run.revised, run.original, carry=run.carry,
                 report=run.report, say=run.say)


def _step_properties(run: _Round) -> None:
    # And the same argument one level down, on the FIELDS of
    # docProps/core.xml: Word rebuilds that part with its own four
    # save fields and nothing else, so a titled manuscript becomes an
    # untitled deliverable with the part still in place. Timestamps
    # are left to the redline; only what the document says about
    # itself is carried.
    run.report.carried_properties = _hygiene.carry_properties(run.parts,
                                                              run.revised)
    if run.report.carried_properties:
        run.say(f"  carried across: "
                f"{', '.join(run.report.carried_properties)} "
                f"(Compare regenerates core.xml with only its own save "
                f"fields; metadata is not tracked-changeable, so nothing "
                f"else would ever report this)")


def _step_rewrites(run: _Round) -> None:
    _carry_rewrites(run.parts, run.original, run.revised, run.report,
                    run.say)


def _step_spaces(run: _Round) -> None:
    _return_spaces(run.parts, run.revised, run.report, run.say,
                   fold_space=not run.whitespace)


def _step_replant(run: _Round) -> None:
    run.report.replanted_bookmarks = replant_reinserted_bookmarks(
        run.parts, run.original, elsewhere=run.report.replanted_elsewhere)
    for note in run.report.replanted_bookmarks:
        run.say(f"  {note}")
    # The R27 shape holds the marker on OTHER words when rejected: a
    # warning, so it reads beside what Compare dropped rather than among
    # the repairs that need no look.
    for note in run.report.replanted_elsewhere:
        run.say(f"  WARNING: {note}")


def _step_dropped(run: _Round) -> None:
    run.report.dropped = compare_collateral(run.revised, run.parts)
    for note in run.report.dropped:
        run.say(f"  WARNING: Compare {note}")


def _step_comments(run: _Round) -> None:
    if run.classify is not None:
        _comment_pass(run.parts, run.classify, generic=run.generic,
                      tables=run.tables, author=run.author,
                      inputs=(run.original, run.revised),
                      report=run.report, say=run.say)


def _step_people(run: _Round) -> None:
    # Compare runs as the machine's Office user, and Word registers that
    # user in people.xml even when every revision and comment is
    # credited to `author` — AFI r8 (2026-12-11) shipped the local
    # user's name that way. After the comment pass, which is the last
    # step that can credit anyone.
    for name in prune_people(run.parts):
        run.say(f"  people.xml: dropped {name!r}, who is credited with "
                f"no change or comment")


def _step_hoist(run: _Round) -> None:
    # Compare can mark a paragraph composed from moved stretches as ONE
    # `w:moveTo` and leave a link of it as a direct child: on
    # Month_of_birth R35 (2026-11-27) the citation Calonico et al.
    # (2019) sat inside the move, lint rule 4b refused, and a clean
    # edit that passed every gate could not ship. The writers already
    # turn such a link inside out; Compare's output gets the same
    # repair here, before the lint that would refuse it.
    run.report.hoisted_links = _hoist_links(run.parts)
    for note in run.report.hoisted_links:
        run.say(f"  {note}")


def _step_glyphs(run: _Round) -> None:
    # Word rewrites the OMML while deriving the redline and flattens
    # U+2212 to an ASCII hyphen doing it — measured on AFI: 2 minus
    # signs in the baseline, 0 in the built batch, and the 57 in the
    # PROSE of both untouched. Nothing else sees it: the text layer
    # reads the same words, `validate`'s glyph gate says only that
    # SOMETHING moved, and the equation still renders. Put back only
    # what a source really spells that way (see the docstring for
    # what is deliberately not inferred).
    run.report.restored_glyphs = _hygiene.restore_math_glyphs(
        run.parts, run.revised, run.original,
        declined=run.report.declined_glyphs)
    for note in run.report.restored_glyphs:
        run.say(f"  restored math glyph — {note}")
    for note in run.report.declined_glyphs:
        run.say(f"  math glyph NOT restored — {note}")


#: The repairs before the gates, in the order they run. Order is part
#: of the contract: the carry comes first because every later pass reads
#: the package it completes, the space and the bookmark repairs judge
#: their candidates against the views, and the hoist runs last because
#: it exists to clear the lint that follows. `dropped` is a READER at
#: the point Compare's losses are still Compare's.
REPAIRS: tuple[Repair, ...] = (
    Repair("carry parts", _step_carry, "the body's words"),
    Repair("carry properties", _step_properties, "the words"),
    Repair("carry rewrites", _step_rewrites, "the words and anchors"),
    Repair("return note spaces", _step_spaces, "the rejected words"),
    Repair("replant bookmarks", _step_replant,
           "the words, and the accepted anchors"),
    Repair("what Compare dropped", _step_dropped, "nothing"),
    Repair("comment revisions", _step_comments, "the words and anchors"),
    Repair("people registry", _step_people, "the words and anchors"),
    Repair("hoist links", _step_hoist, "the words and anchors"),
)

#: After the gates: the glyph restore reads the gates' verdict as given,
#: and the equation gate reads its result.
AFTER_GATES: tuple[Repair, ...] = (
    Repair("restore math glyphs", _step_glyphs,
           "the words, math glyphs aside"),
)


def _broken(keeps: str, before: Parts, after: Parts) -> str:
    """What a pass changed that its invariant says it keeps, or ""."""
    changed = sorted(n for n in before.keys() | after.keys()
                     if before.get(n) is not after.get(n)
                     and before.get(n) != after.get(n))
    if not changed:
        return ""
    if keeps == "nothing":
        return f"the package ({', '.join(changed[:4])})"
    if not any(_is_story(n) for n in changed):
        return ""
    # Measured over the parts the pass CHANGED: one it left alone reads
    # the same either side, and every view of it is a simulation —
    # twice the views since the anchors joined the words.
    touched = set(changed)
    measure = INVARIANTS[keeps]
    return keeps if measure(_only(before, touched)) != measure(
        _only(after, touched)) else ""


def _only(parts: Parts, names: set[str]) -> Parts:
    return {n: blob for n, blob in parts.items() if n in names}


def _repair(run: _Round, passes: tuple[Repair, ...]) -> None:
    """Stage 2: run `passes` in order, checking each one's invariant."""
    for step in passes:
        before = dict(run.parts)
        step.run(run)
        if broke := _broken(step.keeps, before, run.parts):
            note = f"{step.name} changed {broke}, which it declares it keeps"
            run.report.repair_breaks.append(note)
            run.say(f"  WARNING: repair {note}")
