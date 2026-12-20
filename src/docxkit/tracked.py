r"""Building a tracked-changes deliverable from two clean documents.

The journal wants a redline: the original, the revision, and — when the
paper works that way — a comment on every change saying why. The reliable
way to produce one is Word's own ``CompareDocuments``; hand-authored
``w:ins``/``w:del`` markup has failed to open in Word repeatedly across
these papers, so it is not attempted here.

Generating the redline from the two clean documents also means the two
deliverables cannot disagree: accepting every revision reproduces the
revised document by construction. Hand-authoring does not give that, and
on the Life Expectancy paper the tracked and clean files had silently
drifted apart in three paragraphs.

The pipeline:

1. Word compares the two documents (seconds).
2. The MATH revisions are resolved — accepted, and commented first if
   the paper annotates. This also leaves behind Word's own comment
   scaffold for step 4. Only revisions CONTAINED in an equation: see
   :func:`_accept_math_via_equations` for what accepting a merely
   overlapping one costs.
3. The package is extracted as Flat OPC, bypassing Word's save path.
4. Every remaining revision is commented in XML (:mod:`docxkit.comments`).
5. The result is linted, and REJECT-ALL must reproduce the original —
   a redline whose changes the author cannot refuse is the one failure
   a redline exists to prevent (:func:`untracked`).
6. The result is reopened in Word: it must read back exactly the comment
   count the package holds, or Word repaired it on open.

The premise the math step was built on — *Word cannot serialize a
compare result containing tracked math at all* — is not general. On LI7
(2026-08-15) both ``SaveAs2`` and Flat OPC serialized 1870 revisions
with the math left tracked, and both round-tripped exactly. Hence
``resolve_math=False``: a paper that has measured its own case can keep
the math tracked and lose nothing.
"""
from __future__ import annotations

import functools
import re
import shutil
import tempfile
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from . import comments as _comments
from . import footnotes as _footnotes
from . import guard as _guard
from . import hygiene as _hygiene
from . import revisions as _revisions  # noqa: F401  (the alias stays)
from . import word as _word
from ._tracked_gates import _PART_LABELS as _PART_LABELS
from ._tracked_gates import STRUCTURE_TAGS as STRUCTURE_TAGS
from ._tracked_gates import RejectText as RejectText
from ._tracked_gates import Unaccepted as Unaccepted
from ._tracked_gates import Untracked as Untracked
from ._tracked_gates import W as W
from ._tracked_gates import _anchors as _anchors
from ._tracked_gates import _bookmark_marks as _bookmark_marks
from ._tracked_gates import _glyph as _glyph
from ._tracked_gates import _links as _links
from ._tracked_gates import _math_texts as _math_texts
from ._tracked_gates import _paras as _paras
from ._tracked_gates import _revision_gap as _revision_gap
from ._tracked_gates import _root as _root
from ._tracked_gates import _simulate as _simulate
from ._tracked_gates import accept_structure as accept_structure
from ._tracked_gates import accepted_extras as accepted_extras
from ._tracked_gates import accepted_losses as accepted_losses
from ._tracked_gates import accepted_math as accepted_math
from ._tracked_gates import accepted_view as accepted_view
from ._tracked_gates import bookmark_additions as bookmark_additions
from ._tracked_gates import bookmark_changes as bookmark_changes
from ._tracked_gates import bookmark_names as bookmark_names
from ._tracked_gates import cell_property_changes as cell_property_changes
from ._tracked_gates import compare_collateral as compare_collateral
from ._tracked_gates import display_lost as display_lost
from ._tracked_gates import drop_kept_bookmarks as drop_kept_bookmarks
from ._tracked_gates import extent_changes as extent_changes
from ._tracked_gates import final_format_cause as final_format_cause
from ._tracked_gates import final_paragraph_cause as final_paragraph_cause
from ._tracked_gates import inserted_only_bookmarks as inserted_only_bookmarks
from ._tracked_gates import lost_media as lost_media
from ._tracked_gates import moved_note_risks as moved_note_risks
from ._tracked_gates import package_counts as package_counts
from ._tracked_gates import (
    paragraph_property_changes as paragraph_property_changes,
)
from ._tracked_gates import reject_causes as reject_causes
from ._tracked_gates import reject_structure as reject_structure
from ._tracked_gates import reject_text as reject_text
from ._tracked_gates import rejected_view as rejected_view
from ._tracked_gates import return_note_spaces as return_note_spaces
from ._tracked_gates import revisions_by_part as revisions_by_part
from ._tracked_gates import section_changes as section_changes
from ._tracked_gates import structure_counts as structure_counts
from ._tracked_gates import structure_diff as structure_diff
from ._tracked_gates import title_page_cause as title_page_cause
from ._tracked_gates import unaccepted as unaccepted
from ._tracked_gates import untracked as untracked
from ._tracked_gates import width_changes as width_changes
from ._tracked_repairs import _BOTH as _BOTH
from ._tracked_repairs import _FURNITURE_RE as _FURNITURE_RE
from ._tracked_repairs import _STORIES as _STORIES
from ._tracked_repairs import AFTER_GATES as AFTER_GATES
from ._tracked_repairs import INVARIANTS as INVARIANTS
from ._tracked_repairs import REPAIRS as REPAIRS
from ._tracked_repairs import Classifier as Classifier
from ._tracked_repairs import Repair as Repair
from ._tracked_repairs import _all_in_text_boxes as _all_in_text_boxes
from ._tracked_repairs import _anchors_in as _anchors_in
from ._tracked_repairs import _broken as _broken
from ._tracked_repairs import _carry_parts as _carry_parts
from ._tracked_repairs import _carry_rewrites as _carry_rewrites
from ._tracked_repairs import _comment_pass as _comment_pass
from ._tracked_repairs import _credit_new as _credit_new
from ._tracked_repairs import _dedupe_source as _dedupe_source
from ._tracked_repairs import _fold_math as _fold_math
from ._tracked_repairs import _hoist_links as _hoist_links
from ._tracked_repairs import _is_story as _is_story
from ._tracked_repairs import _marked as _marked
from ._tracked_repairs import _only as _only
from ._tracked_repairs import (
    _reanchor_word_comments as _reanchor_word_comments,
)
from ._tracked_repairs import _repair as _repair
from ._tracked_repairs import _return_spaces as _return_spaces
from ._tracked_repairs import _Round as _Round
from ._tracked_repairs import _seen as _seen
from ._tracked_repairs import _step_carry as _step_carry
from ._tracked_repairs import _step_comments as _step_comments
from ._tracked_repairs import _step_dropped as _step_dropped
from ._tracked_repairs import _step_glyphs as _step_glyphs
from ._tracked_repairs import _step_hoist as _step_hoist
from ._tracked_repairs import _step_people as _step_people
from ._tracked_repairs import _step_properties as _step_properties
from ._tracked_repairs import _step_replant as _step_replant
from ._tracked_repairs import _step_rewrites as _step_rewrites
from ._tracked_repairs import _step_spaces as _step_spaces
from ._tracked_repairs import _unexplained as _unexplained
from ._tracked_replant import (
    replant_reinserted_bookmarks as replant_reinserted_bookmarks,
)
from ._tracked_report import _ACCEPT_ESCAPE as _ACCEPT_ESCAPE
from ._tracked_report import _LINT_ESCAPE as _LINT_ESCAPE
from ._tracked_report import _REJECT_ESCAPE as _REJECT_ESCAPE
from ._tracked_report import DIRECT as DIRECT
from ._tracked_report import PROBE as PROBE
from ._tracked_report import PROTOCOL as PROTOCOL
from ._tracked_report import BuildPolicy as BuildPolicy
from ._tracked_report import BuildReport as BuildReport
from ._tracked_report import MathOutcome as MathOutcome
from ._tracked_report import _refuse_accept_side as _refuse_accept_side
from ._xml import (
    COMMENT_ID_RE,
    COMMENTS,
    DOCUMENT,
    Parts,
    append_before_close,
)
from .authors import initials_for
from .comments import RevisionContext
from .errors import DocumentLocked, PackageError, ScaffoldMissing
from .lint import lint_parts
from .package import (
    USER_PROPERTIES,
    backup,
    is_locked,
    read_parts,
    write_docx,
)

# Kept for the papers, which import `tracked._accept`, `_reject` and
# `_simulate` (tools/consumers.txt) to build a view by hand; `build` asks
# `accepted_view` / `rejected_view` since 2026-09-29, which are the
# public spelling of the same thing.
from .revisions import accept as _accept  # noqa: F401
from .revisions import reject as _reject  # noqa: F401

# Bound directly, NOT reached through `_word`: tests replace that
# module attribute with a COM fake, and a fake has no reason to
# carry a suppression helper. The seam is for Word, not for this.
from .word import _suppress_com

# ---------------------------------------------------------------------
# The facade. `tracked.py` was one 1,494-line module until 2026-09-11;
# every name it defined stays reachable as `docxkit.tracked.<name>`,
# private helpers included, so the import path callers and tests use
# does not change. Two halves sit behind it, and they may only import
# DOWNWARDS (`tests/test_layering.py`, FACADE_HALVES): `_tracked_gates`
# (what a redline must reproduce — pure XML, no Word) and
# `_tracked_report` (what a build did, and the refusals that read it).
# A third since 2026-12-20, above both: `_tracked_repairs` (stage 2, the
# passes over Compare's output, and the XML comment pass among them).
# What stays HERE is the Word pipeline — `build`, `verify` and the math
# pass — and that is not an accident: the suite fakes Word by rebinding
# `tracked._word`, `tracked.verify`, `tracked.package_counts` and the
# rest on THIS module, and every one of those names is read by `build`
# at call time from this module's globals. A split that moved `build`
# out would have moved the seam with it, test by test.

__all__ = [
    "AFTER_GATES",
    "CARRIED_PARTS",
    "DIRECT",
    "INVARIANTS",
    "PROBE",
    "PROTOCOL",
    "REPAIRS",
    "STRUCTURE_TAGS",
    "BuildPolicy",
    "BuildReport",
    "DocumentLocked",
    "MathOutcome",
    "PackageError",
    "RejectText",
    "Repair",
    "ScaffoldMissing",
    "Unaccepted",
    "Untracked",
    "accept_structure",
    "accepted_extras",
    "accepted_losses",
    "accepted_math",
    "accepted_view",
    "annotate_in_place",
    "bookmark_additions",
    "bookmark_changes",
    "bookmark_names",
    "build",
    "cell_property_changes",
    "compare_collateral",
    "display_lost",
    "drop_kept_bookmarks",
    "extent_changes",
    "final_format_cause",
    "final_paragraph_cause",
    "inserted_only_bookmarks",
    "lost_media",
    "moved_note_risks",
    "package_counts",
    "paragraph_property_changes",
    "reject_causes",
    "reject_structure",
    "reject_text",
    "rejected_view",
    "replant_reinserted_bookmarks",
    "return_note_spaces",
    "revisions_by_part",
    "section_changes",
    "structure_counts",
    "structure_diff",
    "title_page_cause",
    "unaccepted",
    "untracked",
    "verify",
    "width_changes",
]

#: What :func:`build` copies back from the revised input when Word's
#: Compare declines to carry it: the ``customXml/`` data store, dropped
#: on every single rebuild, and the user-defined properties, which on a
#: Bank manuscript are the sensitivity label. A paper whose Compare eats
#: something else says so once — see ``[batch] carry`` in paper.toml.
CARRIED_PARTS = (_hygiene.CUSTOM_XML, USER_PROPERTIES)


def _bounded(deadline: float | None, doing: str) -> dict[str, Any]:
    """The keywords for `_word.session` — only when a ceiling is asked
    for, so a caller (or a fake) that knows no `deadline` is untouched."""
    return {"deadline": deadline, "doing": doing} if deadline else {}


def verify(path: str | Path, *,
           word_deadline: float | None = None) -> dict[str, Any]:
    """Open a document in Word and report what Word actually reads back.

    The check that matters for any tracked-changes file, however it was
    produced: Word silently "repairs" markup it dislikes, and the damage
    only shows up when the editor opens the deliverable.

    Returns the counts Word reports alongside the counts the package
    contains; when they disagree, Word altered the file on open.
    `word_deadline` bounds the session (see :func:`docxkit.word.session`).
    """
    path = Path(path)
    parts = read_parts(path)
    in_package = package_counts(parts)
    with _word.session(**_bounded(word_deadline, f"verifying {path.name}")) \
            as word, _word.open_doc(word, path) as opened:
        in_word = {
            "revisions": int(opened.Revisions.Count),
            "comments": int(opened.Comments.Count),
            "paragraphs": int(opened.Paragraphs.Count),
        }
    return {
        "path": str(path),
        "package": in_package,
        "word": in_word,
        "comments_match": in_word["comments"] == in_package["comments"],
    }


def _resolve_math(doc: Any, classify: Classifier | None,
                  generic: str | None,
                  notes: list[str] | None = None) -> MathOutcome:
    """Comment (if the paper annotates) and accept the math revisions.

    Word's save path cannot always serialize a compare result containing
    tracked math, and where it cannot, these have to go. Commenting them
    is the only chance to explain an equation change, and it leaves the
    comment scaffold the XML pass clones.

    The two routes below look like duplicates and are NOT: they select
    different revisions. Walking the equations finds revisions in a math
    RANGE; asking each revision whether it contains math finds revisions
    that CONTAIN one. Substituting the first for the second on the AFI
    paper left 41 extra revisions un-accepted (291 annotated became 332),
    so each path keeps the scan it was verified with. The equation walk
    is much cheaper — ~15ms per equation against ~20ms per revision,
    which was 27s of a 1359-revision compare — and is used where no
    comments are needed and it was validated.
    """
    notes = [] if notes is None else notes
    if classify is None:
        return _accept_math_via_equations(doc, notes)
    return _comment_and_accept_math_revisions(doc, classify, generic, notes)


def _accept_math_via_equations(doc: Any,
                               notes: list[str] | None = None
                               ) -> MathOutcome:
    """Accept revisions CONTAINED in an equation, walking ``doc.OMaths``.

    CONTAINED, not overlapping, and the difference is the whole entry.
    A revision appears in an equation's ``Range.Revisions`` if it merely
    TOUCHES that range, and accepting one applies its ENTIRE span — so a
    long formatting or move revision that happens to run through an
    equation is applied whole, along with every revision inside it.

    **Measured on LI7, 2026-08-15**, one compare of the same pair: with
    the math kept tracked the package held 1870 revisions and reject-all
    reproduced the submitted paper 319/319; with the math "resolved" by
    the overlapping rule, thirteen ``Accept()`` calls left 1555 and
    reject-all FAILED on 35 units. The collateral reached the abstract,
    which contains no equation at all — its rejected text came back as
    "…in aging populations.  the theoretical foundation…", the words
    "The paper presents" simply gone and unrejectable. Nothing failed:
    the deliverable opened, the counts looked plausible, and only a
    reject-all diff against the baseline said otherwise. Hence
    :func:`untracked`, which now runs on every build.

    A revision left tracked is COUNTED and returned, not swallowed: the
    caller reports it, and if the save then refuses the math, the number
    is the first thing to look at.
    """
    notes = [] if notes is None else notes
    try:
        if not doc.OMaths.Count:
            return MathOutcome(0)
    except Exception as exc:
        notes.append(f"could not read doc.OMaths: {exc}")
        return MathOutcome(0)
    accepted = kept = 0
    for i in range(doc.OMaths.Count, 0, -1):   # backwards: accepting shifts
        try:
            math_range = doc.OMaths(i).Range
            revisions = math_range.Revisions
        except Exception as exc:
            notes.append(f"equation {i}: unreachable ({exc})")
            continue
        for j in range(revisions.Count, 0, -1):
            try:
                revision = revisions(j)
                # re-read per revision: accepting one inside the equation
                # shifts the range's own end, and a stale bound is a
                # bound that over-includes
                lo, hi = int(math_range.Start), int(math_range.End)
                span = (int(revision.Range.Start), int(revision.Range.End))
            except Exception as exc:
                notes.append(f"equation {i} revision {j}: "
                             f"could not be placed ({exc})")
                continue
            if not (lo <= span[0] and span[1] <= hi):
                kept += 1          # overlaps the equation; is not OF it
                continue
            try:
                revision.Accept()
                accepted += 1
            except Exception as exc:
                notes.append(f"equation {i} revision {j}: "
                             f"not accepted ({exc})")
    return MathOutcome(accepted, kept)


def _comment_and_accept_math_revisions(
        doc: Any, classify: Classifier, generic: str | None,
        notes: list[str] | None = None) -> MathOutcome:
    """Comment then accept each revision that CONTAINS math.

    Scans the revisions rather than the equations — see
    :func:`_resolve_math` for why the cheaper walk is not a substitute.

    This route selects a revision by what it CONTAINS, so a long one
    that runs through an equation is still applied whole, with the same
    collateral :func:`_accept_math_via_equations` documents. It is not
    narrowed here because the selection was verified revision by
    revision on AFI and narrowing it blind would change a shipped
    deliverable's shape; :func:`untracked` is what catches the case, on
    every build, before anything is published.
    """
    notes = [] if notes is None else notes
    math_revs = []
    for n, rev in enumerate(_word.revisions(doc), 1):  # enumerator: O(i)
        try:
            if rev.Range.OMaths.Count:
                math_revs.append(rev)
        except Exception as exc:
            notes.append(f"revision {n}: could not be inspected ({exc})")

    accepted = 0
    for rev in reversed(math_revs):       # last first: accepting shifts rest
        _comment_revision(doc, rev, classify, generic, notes)
        try:
            rev.Accept()
            accepted += 1
        except Exception as exc:
            notes.append(f"math revision not accepted ({exc}) — Word "
                         "cannot serialize a compare result containing "
                         "tracked math, so this build may fail to save")
    # Accepted math only. The comment scaffold used to be counted here
    # when there was no math (`seeded or _seed_scaffold(...)`), so every
    # classified prose batch read "1 math revision accepted" and
    # `revision build` refused it (review of 2026-10-14); `build` seeds
    # the scaffold itself, after this.
    return MathOutcome(accepted)


def _comment_revision(doc: Any, rev: Any, classify: Classifier,
                      generic: str | None,
                      notes: list[str] | None = None) -> None:
    """Attach the paper's comment to one revision, through Word."""
    notes = [] if notes is None else notes
    rng = rev.Range
    text = para = ""
    with _suppress_com("read a revision's own text"):
        text = rng.Text or ""
    with _suppress_com("read a revision's paragraph"):
        para = rng.Paragraphs(1).Range.Text or ""
    comment = classify(RevisionContext(
        text=text, para=para, window=para, table_index=None,
        start=-1, end=-1))
    # The fallback matters even when the paper passes generic=None: this
    # comment is also the scaffold the XML pass clones, and Word cannot
    # add one with no text, so the build would fail with ScaffoldMissing.
    # Under generic=None it is a marker `build` takes out again once the
    # XML pass has had its chance at a reason: "Revision (unclassified)"
    # here was a balloon the flag exists to prevent (review, 2026-10-14).
    try:
        doc.Comments.Add(rng, comment or generic or _comments.SCAFFOLD)
    except Exception as exc:
        # NOT cosmetic: if this was to be the scaffold, the build fails
        # later with ScaffoldMissing and no hint of the real cause
        notes.append(f'comment not added to "{text[:30]}": {exc}')


def _math_pass(doc: Any, classify: Classifier | None, generic: str | None,
               *, resolve_math: bool, comment_math: bool,
               report: BuildReport, say: Any) -> None:
    """The Word-side work between the Compare and the extraction: the
    math revisions, then the comment scaffold."""
    if resolve_math:
        math = _resolve_math(doc, classify if comment_math else None,
                             generic, report.suppressed)
        report.math_resolved, report.math_kept = math
        report.mark("resolved math revisions")
        say(f"resolved {report.math_resolved} math revisions "
            "(Word's save path may refuse to serialize them)")
        if report.math_kept:
            say(f"  {report.math_kept} revision(s) merely OVERLAP "
                f"an equation and stay tracked — accepting one "
                f"applies its whole span")
    else:
        report.mark("math left tracked")
        say("math left tracked (resolve_math=False)")
    # The scaffold is not optional for an annotated build:
    # `comments.annotate` CLONES a Word-made comment, and without one the
    # build fails later with ScaffoldMissing, a long way from the flag
    # that caused it. Seeded whenever the math pass left no comment, and
    # NEVER counted as a resolved math revision — nothing was resolved,
    # and `revision.build` refuses a batch on that number. It was, until
    # the review of 2026-10-14, whenever a classified build had no math.
    if classify is not None and not _comment_count(doc):
        _seed_scaffold(doc, classify, generic, report.suppressed)


def _comment_count(doc: Any) -> int:
    """How many comments Word's document holds; 0 when it cannot say,
    and the scaffold is then seeded, which costs one comment."""
    try:
        return int(doc.Comments.Count)
    except Exception:
        return 0


def _seed_scaffold(doc: Any, classify: Classifier | None,
                   generic: str | None,
                   notes: list[str] | None = None) -> int:
    """Ensure ONE Word-made comment exists, for the XML pass to clone.

    The comment parts, styles and relationships have to come from Word
    itself; hand-rolling them is how a file ends up repaired on open.

    The classifier is NOT asked here. The XML pass re-decides this
    balloon with the context Word cannot give — the window, the offsets
    (:func:`_reanchor_word_comments`) — so asking here as well put the
    same revision to the classifier twice. A paper classifier that hands
    each reason out once (AFI r10/r11's ``once()``, the usual way to stop
    one reason stacking on twenty revisions) spent it on this call and
    answered None to the one that counts, and the balloon was removed:
    "comments: 49 added", validate PASS, and the abstract's revision had
    none (AFI r11, 2026-12-12). `classify` only says whether the build
    is annotated at all. The text is `generic`, or the marker the build
    removes when nothing replaces it.
    """
    notes = [] if notes is None else notes
    if classify is None:
        return 0
    try:
        if not doc.Revisions.Count:
            return 0
        doc.Comments.Add(doc.Revisions(1).Range,
                         generic or _comments.SCAFFOLD)
    except Exception as exc:
        # NOT cosmetic: the build fails later with ScaffoldMissing, a long
        # way from this
        notes.append(f"no comment scaffold could be seeded ({exc}) — the "
                     "XML pass has nothing to clone and will refuse")
        return 0
    return 1


def _clear_staging(staging: Path, building: Path, published: bool,
                   say: Callable[[str], None]) -> None:
    """Tidy up after a build, keeping the artefact when one was REFUSED.

    A refused build is the one worth looking at, and this used to delete
    it. Word answering "the file appears to be corrupted" from `verify`
    left nothing to open, so the only way to see what it had been given
    was to rebuild with `verify_in_word=False` — which is how a
    comment-anchor defect cost a bisect rather than a look, twice in one
    day (2026-08-24).

    On success the file has already been renamed to `out`, so the unlink
    is a no-op and only the failure path ever loses anything. The kept
    file is a `~` temp name that the next build overwrites, so the cost
    of keeping it is one stale file at worst.
    """
    shutil.rmtree(staging, ignore_errors=True)
    if published:
        building.unlink(missing_ok=True)
    elif building.exists():
        say(f"  the refused build is kept at {building.name} — open it to "
            f"see what Word was given; the next build overwrites it")


def _furniture(accepted: Parts, revised_parts: Parts,
               say: Callable[[str], None]) -> list[str]:
    """What the accepted view's headers and footers print that the clean
    copy's do not, said as it is found. See
    :func:`docxkit.hygiene.furniture_changes`."""
    found = _hygiene.furniture_changes(accepted, revised_parts)
    for item in found:
        say(f"  FURNITURE {item}")
    return found


def _structure_refusal(diffs: list[str], *, view: str = "rejected",
                       escape: str = _REJECT_ESCAPE) -> str:
    """Why the structure gate refused, and what to try — which depends on
    WHAT differs. Only cell properties, and no table, row or cell came
    or went: no block was duplicated, so the move advice is wrong
    (ep3_sc, 2026-11-03 — `moves=False` failed identically, and so did a
    build that moved no table at all).

    `view` names the side the lines are about — each side has its own
    list since 2026-12-15, and its own way out (`escape`)."""
    listed = "\n  ".join(diffs)
    if all(d.startswith("cell properties:") for d in diffs):
        return (f"the redline's {view} view does not carry the same CELL "
                f"PROPERTIES as the document it must reproduce:\n  "
                f"{listed}\n"
                f"No table, row or cell was added or lost, so this is not "
                f"a move: Word rewrote those cells' w:tcPr while deriving "
                f"the redline. The usual cause is a property spelled in a "
                f"form Word normalises on save — save the clean copy "
                f"through Word once and compare a cell's tcPr before and "
                f"after. " + escape)
    return (f"the redline's {view} view does not carry the same STRUCTURE "
            f"as the document it must reproduce:\n  {listed}\n"
            f"A move is the usual cause: Word's Compare answers a "
            f"moved block by writing the table twice and marking "
            f"neither copy, so neither accepting nor rejecting "
            f"removes the duplicate. Build with moves=False "
            f"(`revision build --no-moves`), which takes Word's move "
            f"detection out of it and shows the block as a deletion "
            f"and an insertion; or move it in the CLEAN copy in a "
            f"separate round. " + escape)


# ------------------------------------------------------- build's stages
#
# `build` was one 377-line function with twenty parameters, ten of them
# booleans, holding the pipeline and the refusal policy together
# (REVIEW_2026-11-20 #1 and #2). It is now five stages — compare in
# Word, repair, judge, refuse, publish — read top to bottom in `build`,
# and a declared list of the repairs between the first two. The order
# of every step, every progress line and every refusal is what it was:
# a replay of seven real Compare outputs through both versions (all
# refusals off, and the defaults) gives byte-identical packages, the
# same findings and the same progress lines.


#: The five switches a :class:`BuildPolicy` holds, as `build` spells them.
_SWITCHES = frozenset({"reject_check", "accept_check", "lint_check",
                       "verify_in_word", "force"})
#: Which of them the current `build` call WROTE. Every one, outside a
#: call through :func:`_stating_switches` — the reading that refuses
#: rather than drops.
_STATED: ContextVar[frozenset[str]] = ContextVar("_STATED",
                                                 default=_SWITCHES)


def _stating_switches[**P](fn: Callable[P, BuildReport]
                           ) -> Callable[P, BuildReport]:
    """`fn`, told which of its policy switches the caller wrote.

    A switch written as its default could not be told from one left out,
    and :func:`_resolve_policy` needs to. Moving the defaults to None says
    it in the signature, but a changed default is a changed API to every
    paper that imports `build` (`tools/api_check.py` measured five), so
    the defaults stay and the call is read instead: the switches are
    keyword-only, so one the caller wrote is in `kwargs`.
    """
    @functools.wraps(fn)
    def call(*args: P.args, **kwargs: P.kwargs) -> BuildReport:
        token = _STATED.set(_SWITCHES & kwargs.keys())
        try:
            return fn(*args, **kwargs)
        finally:
            _STATED.reset(token)
    return call


def _resolve_policy(policy: BuildPolicy | None, **stated: bool
                    ) -> BuildPolicy:
    """`policy`, or the policy the switches the caller WROTE spell — and
    a switch beside a policy only when the two AGREE.

    `stated` holds only the switches written at the call
    (:func:`_stating_switches`). Until 2026-12-15 every switch arrived,
    at its default when left out, and only one moved OFF its default was
    seen: ``policy=PROTOCOL, reject_check=True`` dropped the True in
    silence and published an unrejectable redline, while
    ``policy=PROTOCOL, reject_check=False`` — the same answer twice —
    was refused. Two answers that differ make one of them a lie in the
    caller's source, so that is what refuses.
    """
    if policy is None:
        return BuildPolicy(**stated)
    if disagree := {k: v for k, v in stated.items()
                    if v != getattr(policy, k)}:
        listed = ", ".join(f"{k}={v}" for k, v in disagree.items())
        raise TypeError(f"`policy` and a switch beside it disagree "
                        f"(policy={policy}, {listed}): pass one answer — "
                        f"dataclasses.replace(policy, {listed}) if the "
                        f"switch is the one you mean")
    return policy


def _compare_in_word(original: Path, revised: Path, flat: Path,
                     building: Path, *, report: BuildReport,
                     say: Callable[[str], None], author: str,
                     whitespace: bool, formatting: bool, moves: bool,
                     classify: Classifier | None, generic: str | None,
                     resolve_math: bool, comment_math: bool,
                     word_deadline: float | None) -> Parts:
    """Stage 1: Word's Compare and the math pass, out as a package.

    The only stage that needs Word, and it releases Word before the
    package is read.
    """
    with _word.session(**_bounded(
            word_deadline,
            f"comparing {Path(revised).name} against "
            f"{Path(original).name}")) as word, \
            _word.open_doc(word, original) as orig, \
            _word.open_doc(word, revised) as rev:
        cmp_ = _word.compare_documents(
            word, orig, rev, author=author,
            whitespace=whitespace, formatting=formatting, moves=moves)
        report.mark("compared")
        _word.draft_view(cmp_)

        _math_pass(cmp_, classify, generic, resolve_math=resolve_math,
                   comment_math=comment_math, report=report, say=say)
        for note in report.suppressed:
            say(f"  WARNING: {note}")

        # Word's body count, of the document about to be EXTRACTED —
        # the one the package is counted from below. It was read
        # straight after the Compare, and every revision the math
        # pass accepted then counted in Word's figure and in no
        # element of the package: the note compared two documents,
        # its grouping remainder came out short by the math
        # accepted, and when that equalled the footnote and grouping
        # gap it said nothing at all. Re-read from Word rather than
        # decremented, because an accept applies its whole span and
        # can take other revisions with it (see
        # `_accept_math_via_equations`), and Word's grouping is what
        # the note exists to report.
        report.body_revisions = int(cmp_.Revisions.Count)

        # NOTE: keep orig/rev OPEN until after the extraction — the
        # compare result lazily references their parts, and closing
        # them first makes Content.WordOpenXML raise "A file error
        # has occurred".
        _word.extract_flat_opc(cmp_, flat)
        report.mark("extracted Flat OPC")
        with _suppress_com("close the compare result"):
            cmp_.Close(SaveChanges=0)

    n_parts = _word.flat_opc_to_docx(flat, building)
    report.mark(f"packed {n_parts} parts")

    parts = read_parts(building)
    # The count that matters, read off the PACKAGE: every kind, every
    # text-bearing part. Word's is the body only, so it is said aloud
    # separately when the two disagree rather than quietly replaced.
    report.revisions = package_counts(parts)["revisions"]
    say(f"revisions: {report.revisions}")
    if report.body_revisions != report.revisions:
        say(_revision_gap(parts, report.body_revisions, report.revisions))
    return parts


# --------------------------------------------- stages 3 and 4: judge, refuse

def _lint_gate(run: _Round, policy: BuildPolicy) -> None:
    """The offline gate, judged and refused before the views are read."""
    # catch the "Word says unreadable content" classes offline,
    # before the file is written and long before anyone opens it
    run.report.lint = lint_parts(run.parts)
    if run.report.lint and policy.lint_check:
        listed = "\n  - ".join(run.report.lint)
        raise PackageError(
            f"the package would not open cleanly in Word:\n  - {listed}\n"
            + _LINT_ESCAPE)
    for problem in run.report.lint:
        run.say(f"  LINT (kept, lint_check=False): {problem}")


def _judge_views(run: _Round) -> tuple[Parts, Parts]:
    """Stage 3: every finding about the two views; nothing refused yet.

    Returns the accepted and rejected views, which the refusals and the
    equation gate read again.
    """
    parts, report, say = run.parts, run.report, run.say
    # The gate the whole deliverable exists for: everything in it
    # must be REFUSABLE. A redline that cannot be rejected back to
    # the original carries edits the author was never offered, and
    # every other signal here reads as success while it does — LI7
    # shipped one, and found it two rounds later with a hand-written
    # difflib script.
    report.unrejectable = untracked(parts, run.original)
    # What a MOVE can duplicate, and what neither view can undo.
    # Word's Compare answers a moved block by writing the table
    # TWICE and marking neither copy: on DSI (2026-08-19) a redline
    # carried 28 tables against the baseline's 27 and BOTH accept and
    # reject left 28, so the author could not get rid of it and
    # nothing said it was there. A move whose rows Word DOES flag is
    # handled — `revisions._row_flag` reads `w:trPr` — and this is
    # the shape it cannot: an unmarked copy is not a revision, so it
    # is refused rather than resolved.
    accepted = accepted_view(parts)
    rejected = rejected_view(parts)
    # Bookmarks by NAME, each view against the one it reproduces:
    # Compare carries the clean copy's bookmark additions into both
    # views and its deletions into neither (`bookmark_changes`). The
    # rejected side is `reject_structure`, the judge `revision
    # validate` asks too; each side is a list of its own, refused under
    # its own switch.
    report.structure_diff = reject_structure(run.original, rejected,
                                             run.revised)
    report.accepted_structure = accept_structure(run.revised, accepted,
                                                 run.original)
    # The reject side's TEXT, beyond the paragraphs `untracked` lists:
    # the links and the characters, over every text part — the judge
    # gate 5 asks too (`reject_text`). The characters only where no math
    # was resolved: an accepted math revision is one the author was not
    # offered by design, and the math pass has already said how many.
    text = reject_text(run.original, rejected)
    report.unrejectable_links = text.link_findings()
    if not report.math_resolved:
        report.unrejectable_glyphs = text.glyph_findings()
    # The carriers those counts do not hold: a hyperlink is not in
    # STRUCTURE_TAGS, because Word legitimately re-represents a
    # field-form link as an element and counting the tag would
    # refuse that. Anchors are compared by NAME instead, which is
    # blind to which form carries them.
    report.accepted_losses = accepted_losses(run.revised, accepted)
    # And the carrier neither of those reads: a definition whose
    # only reference the accept removed. `_simulate` has already
    # dropped the empty shells, so what is left here has words in
    # it — a footnote that will render nowhere. Measured against
    # the CLEAN copy rather than reported outright, because a
    # manuscript that already carries one is not this build's doing.
    report.orphan_notes = [
        o for o in _footnotes.orphans(accepted)
        if o not in set(_footnotes.orphans(run.revised))]
    # And the same question of the OTHER view. `revised_parts` is
    # the clean document this redline claims to reproduce; what an
    # accept leaves has to be it, word for word.
    report.unaccepted = unaccepted(parts, run.revised,
                                   fold_space=not run.whitespace)
    # And the parts no text gate opens: what each section's header
    # and footer prints. Compare renumbers the one it keeps, and the
    # carry used to pair by name (Month_of_birth R33).
    report.furniture = _furniture(accepted, run.revised, say)
    report.mark("checked reject-all against the original")
    for para in report.unrejectable:
        say(f"  UNREJECTABLE {para}")
    for line in report.unrejectable_links + report.unrejectable_glyphs:
        say(f"  UNREJECTABLE {line}")
    # Said as found, whatever refuses: `revision build` turned the
    # reject side off and nothing said the accept side's structure.
    for line in report.accepted_structure:
        say(f"  STRUCTURE once accepted: {line}")
    for missed in report.unaccepted:
        say(f"  UNACCEPTED {missed}")
    return accepted, rejected


def _refuse(run: _Round, policy: BuildPolicy, rejected: Parts,
            original_name: str, revised_name: str) -> None:
    """Stage 4: raise for what `policy` refuses, in the build's order."""
    report = run.report
    if report.structure_diff and policy.reject_check:
        causes = reject_causes(report.structure_diff, run.parts, rejected,
                               run.original, run.revised)
        raise PackageError(_structure_refusal(report.structure_diff)
                           + "".join(f"\n{c}" for c in causes))
    # Where the accepted lines always stood in a direct build — beside
    # the rejected ones — and refused under the ACCEPT switch now.
    if report.accepted_structure and policy.accept_check:
        raise PackageError(_structure_refusal(
            report.accepted_structure, view="accepted",
            escape=_ACCEPT_ESCAPE))
    if report.unrejectable and policy.reject_check:
        listed = "\n  ".join(str(u) for u in report.unrejectable)
        final = "\n".join(reject_causes(report.structure_diff, run.parts,
                                        rejected, run.original,
                                        run.revised))
        raise PackageError(
            f"rejecting every revision does NOT reproduce "
            f"{original_name} — {len(report.unrejectable)} paragraph(s) "
            f"differ with no revision on them, so the author cannot "
            f"refuse those edits:\n  {listed}\n"
            + (f"{final}\n" if final else
               "An over-eager math accept is the usual cause: try "
               "resolve_math=False. ")
            + _REJECT_ESCAPE)
    if (found := report.unrejectable_links + report.unrejectable_glyphs) \
            and policy.reject_check:
        listed = "\n  ".join(found)
        raise PackageError(
            f"rejecting every revision does NOT reproduce "
            f"{original_name}'s links and characters, though every "
            f"paragraph's words come back:\n  {listed}\n"
            f"A link carries no words of its own and an equation's "
            f"characters are not a paragraph's, so the paragraph "
            f"comparison cannot see either go; `revision validate` reads "
            f"both. " + _REJECT_ESCAPE)
    if policy.accept_check:
        _refuse_accept_side(report, revised_name)


# --------------------------------------------------- stage 5: publish

def _write_and_verify(run: _Round, building: Path, policy: BuildPolicy,
                      word_deadline: float | None) -> None:
    """Write the staged deliverable and, when asked, have Word reopen it."""
    report = run.report
    write_docx(building, run.parts)
    report.comments_total = package_counts(run.parts)["comments"]
    if not policy.verify_in_word:
        return
    # the keyword only when a ceiling is asked for — `_bounded`'s
    # rule, so a fake `verify` that knows no keyword is untouched
    checked = verify(building, **({"word_deadline": word_deadline}
                                  if word_deadline else {}))
    report.verified_comments = checked["word"]["comments"]
    report.verified_revisions = checked["word"]["revisions"]
    if not checked["comments_match"]:
        raise PackageError(
            f"Word read back {report.verified_comments} comments, "
            f"the package holds {report.comments_total} — it was "
            "repaired on open")
    report.mark("verified in Word")
    run.say(f"verified in Word: {report.verified_comments} comments, "
            f"{report.verified_revisions} revisions in the body")


@_stating_switches
def build(original: str | Path, revised: str | Path, out: str | Path,
          classify: Classifier | None = None,
          *, author: str = "Revision", generic: str | None = _comments.GENERIC,
          tables: str = _comments.COALESCE,
          whitespace: bool = True, formatting: bool = True,
          moves: bool = True,
          resolve_math: bool = True, reject_check: bool = True,
          accept_check: bool = True, lint_check: bool = True,
          verify_in_word: bool = True, force: bool = False,
          carry: tuple[str, ...] = CARRIED_PARTS,
          progress: Callable[[str], None] | None = None,
          word_deadline: float | None = None,
          comment_math: bool = True,
          policy: BuildPolicy | None = None,
          ) -> BuildReport:
    """Produce a tracked-changes docx at `out` from `original` -> `revised`.

    `classify` receives each revision and returns its comment text (or
    None to fall back to `generic`). Pass ``classify=None`` for a plain
    redline with no comments at all — not every paper annotates, and 1300
    "unclassified" balloons would be worse than silence. Pass
    ``generic=None`` to keep the matched comments but leave unmatched
    revisions bare.

    `tables` handles the case a modified table creates: Word makes every
    changed cell its own revision, so a regenerated table arrives as
    hundreds of them. The default coalesces those to one balloon per
    distinct comment per table. Pass ``tables=comments.ALL`` only to
    reproduce a deliverable built before that existed.

    `moves` is Word's move detection, and it is a heuristic that can
    produce a wrong deliverable rather than merely a differently-shaped
    one: on Aging_Well a scored move truncated the moved paragraph in
    the ACCEPTED view, taking a clause, a hyperlink and the sentence
    after it, and the same pair with ``moves=False`` reproduced the
    paragraph exactly. The accept-side gate below is what catches it —
    if this build refuses with a lost anchor or an unreproduced
    paragraph and the round moved a passage, try ``moves=False`` before
    anything else.

    `resolve_math` accepts the revisions inside an equation, because
    Word's save path may refuse to serialize them. Pass ``False`` where
    the paper has MEASURED that it does not have to: on LI7 the Flat OPC
    route carried 1870 revisions with the math tracked and reject-all
    reproduced the submitted paper exactly, while resolving the math cost
    315 revisions. Every accepted revision is one the author can no
    longer refuse, so the burden of proof is on resolving, not on
    keeping.

    `comment_math` decides WHICH math is resolved when `classify` is
    given. True (the AFI behaviour) comments each revision that CONTAINS
    an equation through Word and accepts it; False resolves exactly what
    an unannotated build does, the revisions CONTAINED in one, and
    comments none of them. :func:`_resolve_math` says why the two scans
    are not substitutes. `revision build` passes False: it refuses any
    resolved math anyway, and a classifier must not change which
    revisions a batch gives up.

    `reject_check` is the gate that would have caught that: rejecting
    every revision in the built package must reproduce `original`, and
    the build refuses to publish when it does not (:func:`untracked`).
    Turn it off only to obtain the artifact for diagnosis — the paragraph
    listing in the error says what differs without it.

    `accept_check` is the same gate on the other side: ACCEPTING every
    revision must reproduce `revised`, the clean document the redline
    was derived from. The reject side cannot cover for it — rejecting
    removes every insertion, so a defect Compare baked INSIDE one is
    deleted before that comparison happens and cannot appear there
    however wrong it is — and the accepted document is the one the
    author reads. A build made with ``whitespace=False`` compares with
    runs of whitespace collapsed, because Word then treats respacing as
    no revision and accepting legitimately leaves the original's
    spacing. See :func:`unaccepted`.

    `lint_check` is the offline gate on the package itself — the
    "unreadable content" classes, caught here rather than in a dialog
    on a reader's screen. It is the strongest claim the build makes, so
    it is the last one to turn off; pass ``False`` only to obtain the
    artefact for diagnosis. It had no switch at all until 2026-09-18,
    which made a refusal here the one dead end in this function: the
    two gates below can be turned off, the findings this one reports
    are classes no docxkit verb repairs, and nothing is written, so the
    round produced nothing to look at either. Like them, it turns off
    the REFUSAL and not the check — `report.lint` carries the findings
    and the progress line says them.

    `verify_in_word` reopens the result and fails the build if Word had to
    repair it. `force` overrides the refusal to overwrite a deliverable
    that has been edited since it was built.

    Those five switches are a :class:`BuildPolicy`; `policy` passes them
    as one value. A switch left out of the call takes the policy's
    answer — DIRECT's, without one — and a switch passed beside a policy
    must agree with it (:func:`_resolve_policy`).

    `carry` names part-trees to copy back from `revised` when Compare
    drops them: the ``customXml/`` data store, which it drops on every
    single rebuild, and ``docProps/custom.xml``, whose user-defined
    properties carry a Bank manuscript's sensitivity label. Pass
    ``carry=()`` to get the raw Compare output and only a warning. See
    :func:`docxkit.hygiene.restore_parts` for why the default is not
    "warn and leave it to the reader".

    **Widening it to a header or a footer is a decision, not a default.**
    Those are reached from a ``w:headerReference`` in the section
    properties as well as through a relationship, and Compare rewrites
    the sectPr when it rebuilds the document. `restore_parts` puts that
    reference back — reading the type off the source's own sectPr — or
    refuses; what it cannot do is tell you whether the section the
    reference lands in is still the section the author meant. That case
    wants a person to look at the rendered page.
    """
    written = _STATED.get()
    policy = _resolve_policy(policy, **{
        name: value for name, value in (
            ("reject_check", reject_check), ("accept_check", accept_check),
            ("lint_check", lint_check), ("verify_in_word", verify_in_word),
            ("force", force))
        if name in written})
    original, revised, out = Path(original), Path(revised), Path(out)
    report = BuildReport()
    say = progress or (lambda _: None)

    if (saved := _guard.check(out, force=policy.force)) is not None:
        say(f"note: previous deliverable backed up to {saved.name}")

    # Build BESIDE the target and move it into place only once every gate
    # has passed. Writing the deliverable first and validating it second
    # means a failed lint or a Word repair leaves the previous good
    # redline already destroyed — and guard.check only takes a backup
    # when the file looks hand-edited, so the ordinary case has no copy
    # to fall back to. Staging in `out`'s own directory keeps the final
    # move atomic; a temp directory could be on another volume.
    staging = Path(tempfile.mkdtemp(prefix="docxkit_tracked_"))
    building = out.with_name(f"~{out.stem}.building{out.suffix}")
    published = False
    try:
        parts = _compare_in_word(
            original, revised, staging / "flat.xml", building,
            report=report, say=say, author=author, whitespace=whitespace,
            formatting=formatting, moves=moves, classify=classify,
            generic=generic, resolve_math=resolve_math,
            comment_math=comment_math, word_deadline=word_deadline)
        # Both inputs ONCE, for every stage below; none of them writes to
        # either. What Compare declined to carry is judged against the
        # REVISED one, the document the redline must reproduce.
        run = _Round(parts=parts, original=read_parts(original),
                     revised=read_parts(revised), report=report, say=say,
                     carry=carry, whitespace=whitespace, classify=classify,
                     generic=generic, tables=tables, author=author)
        _repair(run, REPAIRS)
        _lint_gate(run, policy)
        _, rejected = _judge_views(run)
        _refuse(run, policy, rejected, original.name, revised.name)
        _repair(run, AFTER_GATES)
        # AFTER the glyph restore, and after the write below would be too
        # late. Compare diffs INSIDE an inline equation, so accepting can
        # leave a number nobody wrote — see `accepted_math`. Refused with
        # the other accept-side gate, because a wrong number in the
        # deliverable is not something to report and continue past.
        accepted = accepted_view(run.parts)
        report.accepted_math = accepted_math(run.revised, accepted)
        # Not refused: no redline can hold display mode through the
        # author's first save (see `display_lost`), so the build cannot
        # fix it — it can only name each one for the repair after the
        # verdict.
        report.display_lost = display_lost(run.revised, accepted)
        for note in report.display_lost:
            say(f"  WARNING: {note}")
        # Not refused either: a bookmark is not revisable, and the
        # reject side needs what the accept side should not keep.
        report.accepted_extras = accepted_extras(run.revised, accepted)
        for note in report.accepted_extras:
            say(f"  WARNING: {note}")
        if policy.accept_check:
            _refuse_accept_side(report, revised.name, math_only=True)

        _write_and_verify(run, building, policy, word_deadline)
        building.replace(out)          # every gate passed: publish
        published = True
        # `base_sha256` is the batch's link to the BASELINE it was built
        # on. The names alone cannot answer "is this batch about the
        # current truth" — `prev.docx` is a path whose content changes
        # on every `baseline` — and without it a refused build left the
        # PREVIOUS redline in place for `validate` and `promote` to take
        # as this one (Aging_Well R5). See `guard.base_of`.
        # `bookmarks_added` is what `revision validate` judges a gained
        # bookmark against: it has no clean copy, and only this call does.
        _guard.stamp(out, original=original.name, revised=revised.name,
                     base_sha256=_guard.sha256(original),
                     bookmarks_added=bookmark_additions(run.original,
                                                        run.revised))
        return report
    finally:
        _clear_staging(staging, building, published, say)


# ------------------------------------------------- comment in place

#: What a comment needs besides its anchors in `document.xml`: the four
#: comment parts and the people list, grafted from Word's seed copy.
_COMMENT_MACHINERY = ("word/comments", "word/people.xml")

#: Parts an in-place annotation may GROW, and only by appending before
#: their closing tag: the styles a comment uses, and the wiring of the
#: grafted parts.
_APPENDED = ("word/styles.xml", "[Content_Types].xml",
             "word/_rels/document.xml.rels")


def annotate_in_place(path: str | Path,
                      blocks: Iterable[_comments.Block], *, author: str,
                      seed: Callable[[Path, Path], None] | None = None,
                      backup_into: str | Path | None = None,
                      partial: bool = False,
                      deadline: float | None = 900) -> int:
    """Comment a PENDING proposal where it is, one balloon per block.

    `deadline` bounds the Word session that seeds a comment (seconds;
    None for none) — a paper's ``[batch] word_deadline``, where it was a
    fixed 900 s (review of 2026-10-24).

    HPPA_Index, 2026-10-10: with a 2,136-revision proposal on the
    manuscript, the author asked for a comment on every change saying
    why. Rebuilding was out: `withdraw` refuses a proposal the author
    has opened and saved, and a rebuild replaces the bytes they saved.
    Comments change no text and no revision, so they can go into the
    author's own file. The paper did it with a 500-line script over
    `comments`' private functions; this is that script's mechanism, and
    :func:`docxkit.comments.annotate_blocks` is its parts-level half
    (`blocks`, coverage, anchoring, credit).

    **The package written is the author's, never Word's.** A file with
    no comments has no scaffold to clone, so `seed` (Word, by default)
    adds one comment to a COPY. Only the comment parts and the styles
    they use are grafted back. Word's save of that copy dropped six parts
    on HPPA (`docProps` core, app and custom, and the customXml store),
    with its text, revisions and counts all perfect, so only a parts
    diff saw it. The seed's comment becomes the first block's balloon.

    It refuses, writing nothing, unless every part other than
    `document.xml` (which `annotate_blocks` holds to its anchors) is
    byte-identical or is comment machinery (:data:`_COMMENT_MACHINERY`,
    :data:`_APPENDED`). The blocks are checked before Word is started,
    and the file is backed up before it is written — into `backup_into`
    when given, which a protocol manuscript wants to be its
    ``build/rescue/`` (`Paper.rescue_dir`), not beside ``working.docx``.
    Returns the number of comments added. `partial` is
    :func:`docxkit.comments.annotate_blocks`'.

    **The file is the author's while Word runs**, which can be 100 s
    cold. It is hashed when read and again before it is replaced, and a
    file saved in between is refused rather than overwritten with the
    bytes read before (review of 2026-10-14): the HPPA script this came
    from checked the same hash, and the library had dropped it. And it
    is LINTED: no finding the file did not already carry may be added.
    """
    path = Path(path)
    blocks = [(list(indices), text) for indices, text in blocks]
    if is_locked(path):
        raise DocumentLocked(f"{path.name} is open in Word; close it first")
    read_hash = _guard.sha256(path)
    before = read_parts(path)
    parts = dict(before)
    # every refusal first — the cover, a re-run, a change no block can
    # name — before a Word session is paid for; only the coverage one
    # used to come first (review of 2026-10-24)
    _comments._check_blocks(parts, blocks, author=author, partial=partial)
    reuse = None
    if not _comments.has_scaffold(parts):
        _no_empty_comments(parts, path)
        seeded = _seeded(path, seed or functools.partial(
            _seed_in_word, deadline=deadline))
        _graft_comment_parts(parts, seeded)
        _graft_styles(parts, seeded)
        ids = COMMENT_ID_RE.findall(
            parts.get(COMMENTS, b"").decode("utf-8"))
        if len(ids) != 1:
            raise ScaffoldMissing(f"the seed copy carries {len(ids)} "
                                  f"comments, not the one it was given")
        reuse = ids[0]
    added = _comments.annotate_blocks(parts, blocks, author=author,
                                      initials=initials_for(author),
                                      reuse=reuse, partial=partial)
    _only_comments_changed(before, parts)
    if new := sorted(set(lint_parts(parts)) - set(lint_parts(before))):
        raise PackageError("annotating would leave the package unclean:\n  - "
                           + "\n  - ".join(new) + "\nnothing was written")
    if is_locked(path):
        raise DocumentLocked(f"{path.name} was opened in Word while the "
                             f"comments were made; nothing was written")
    if _guard.sha256(path) != read_hash:
        raise PackageError(f"{path.name} changed on disk while the comments "
                           f"were made (saved in Word, or synced); nothing "
                           f"was written, so run it again on the new file")
    backup(path, tag="pre_annotate", into=backup_into)
    try:
        write_docx(path, parts)
    except PermissionError as exc:
        raise DocumentLocked(f"{path.name} could not be written ({exc}); "
                             f"the backup holds the file as it was") from exc
    return len(added)


def _no_empty_comments(parts: Parts, path: Path) -> None:
    """Refuse a comments part holding comments with nothing to clone.

    Word renumbers every comment when it saves the seeded copy, so a
    seed grafted beside them would collide with their anchors here."""
    if found := COMMENT_ID_RE.findall(parts.get(COMMENTS, b"").decode(
            "utf-8")):
        raise ScaffoldMissing(
            f"{path.name}'s comments.xml holds {len(found)} empty "
            f"comment(s) and none with text to clone, and Word's seed "
            f"would renumber them. Remove them (docxkit.comments.remove) "
            f"or add one comment in Word, then run again")


def _graft_comment_parts(parts: Parts, seeded: Parts) -> None:
    """The seed's comment machinery into `parts`.

    A part the manuscript already has is REPLACED when it holds no
    comment — the RU Life_Expectancy working copy carries an empty
    ``<w:comments/>`` (its ``[batch] carry`` lists the part, and
    `comments.remove` leaves the same state), and `restore_parts`,
    which only fills gaps, kept the empty one: a Word session paid for,
    then "the seed copy carries 0 comments" every time. Its
    relationship and content type are already in place."""
    for name in seeded:
        if name in parts and name.startswith("word/comments"):
            parts[name] = seeded[name]
    _hygiene.restore_parts(parts, seeded, prefixes=_COMMENT_MACHINERY)


def _seed_in_word(src: Path, dst: Path, *,
                  deadline: float | None = 900) -> None:
    """One Word-made comment on revision 1 of `src`, saved to `dst`.

    Through Flat OPC, which sidesteps the save hang; `src` is a copy.
    `deadline` is :func:`annotate_in_place`'s — a paper passes its
    ``[batch] word_deadline`` — and 900 s when it is not given."""
    with tempfile.TemporaryDirectory(prefix="docxkit_seed_") as td:
        flat = Path(td) / "seed.xml"
        with _word.session(deadline=deadline,
                           doing="seeding a comment") as app, \
                _word.open_doc(app, src, read_only=False, local=False) as doc:
            doc.Comments.Add(doc.Revisions(1).Range, "seed")
            _word.extract_flat_opc(doc, flat)
        _word.flat_opc_to_docx(flat, dst)


def _seeded(path: Path, seed: Callable[[Path, Path], None]) -> Parts:
    """The parts of a seeded COPY of `path`; the copy is deleted."""
    with tempfile.TemporaryDirectory(prefix="docxkit_seed_") as td:
        copy, out = Path(td) / f"copy{path.suffix}", Path(td) / "seeded.docx"
        shutil.copy2(path, copy)
        seed(copy, out)
        return read_parts(out)


# `(?<!/)>`: an empty `<w:style …/>` (0 of 37,698 in Word's files, and
# legal) opened a match that ran on to the NEXT style's close, which then
# read as one new style and was appended twice (review of 2026-10-24).
_STYLE_RE = re.compile(
    r'(<w:style [^>]*w:styleId="([^"]+)"[^>]*(?<!/)>.*?</w:style>)',
    re.DOTALL)


def _graft_styles(parts: Parts, source: Parts) -> list[str]:
    """The styles Word added with the seed (`CommentText`, …), appended."""
    styles = "word/styles.xml"
    if styles not in parts or styles not in source:
        return []
    have = parts[styles].decode("utf-8")
    ids = {sid for _xml, sid in _STYLE_RE.findall(have)}
    add = [(xml, sid) for xml, sid in
           _STYLE_RE.findall(source[styles].decode("utf-8"))
           if sid not in ids]
    if add:
        parts[styles] = append_before_close(
            have, "</w:styles>", "".join(x for x, _ in add)).encode("utf-8")
    return [sid for _xml, sid in add]


def _only_comments_changed(before: Parts, after: Parts) -> None:
    """Refuse unless only comment machinery changed outside the body."""
    for name, blob in before.items():
        if name == DOCUMENT or name.startswith(_COMMENT_MACHINERY):
            continue
        now = after.get(name)
        if now is None:
            raise PackageError(f"annotating dropped {name}; nothing was "
                               f"written")
        if now == blob:
            continue
        old = blob.decode("utf-8", "replace")
        cut = old.rfind("</")
        if name not in _APPENDED or cut < 0 or not now.decode(
                "utf-8", "replace").startswith(old[:cut]):
            raise PackageError(f"annotating changed {name}; nothing was "
                               f"written")
    if extra := sorted(n for n in set(after) - set(before)
                       if not n.startswith(_COMMENT_MACHINERY)
                       and not n.startswith("word/_rels/")):
        raise PackageError(f"annotating added {extra}; nothing was written")
