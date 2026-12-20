"""The author accepted — this is the new truth.

Split out of the single-file ``revision.py`` on 2026-08-30. The module
is part of :mod:`docxkit.revision`; import from there.
"""
from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from .. import package
from .._xml import Parts
from ..errors import BaselinePending, DocumentLocked, HandbackLoss
from ..hygiene import restore_math_glyphs
from . import _ledger, _timing
from ._common import word_only_what
from ._config import Paper
from ._losses import Loss, _flag_value, _names, _unmet, losses
from ._state import State, state
from ._verdict import Verdict, _proposal, deleted_by_batch, log_batch, verdict


@dataclass(frozen=True)
class BaselineReport:
    """What :func:`baseline` recorded: the new truth, and the round's row.

    `baseline` returned the path alone until 2026-09-11, and the CLI
    re-composed the rest around it — `verdict` before the call,
    `log_batch` after, `log=False` in between — to have a row to print.
    That is the function's own body written a second time, with one
    difference: the CLI's verdict was taken BEFORE the gates and the
    math repair, so a refused baseline paid for a compare it never
    used, and a repaired one recorded the unrepaired text. The record
    is made once, here, and handed back.
    """

    prev: Path
    """``build/prev.docx``, now the manuscript's bytes."""
    verdict: Verdict | None
    """What the round changed and what the author decided — None when
    the caller asked for no record (`log=False`)."""
    row: str | None
    """The row appended to `log.md`'s batch table. None when there was
    no verdict to write, or when the log has no table to take it — the
    caller says so, rather than this writing a table nobody asked for
    (see :func:`log_batch`)."""
    deleted: tuple[Loss, ...] = ()
    """What the hand-back no longer has because the batch proposed it
    and the author accepted it (:func:`deleted_by_batch`). Recorded, not
    refused; LAST, so no field before it moved."""


def _only_in_word(current: State) -> str:
    """The sentence for pending kinds no path through this tool clears.

    The refusal below says "the author accepts or rejects them; this
    tool never does", which is true of every kind and useless for one
    of them: `accept` and `reject` leave a `w:cellMerge` exactly where
    it was (:data:`docxkit.revisions.WORD_ONLY`), so a manuscript
    carrying one reads as a proposal for ever and the reader goes
    looking for the flag that clears it. There is none, and the answer
    is not `force` either — that adopts the merge as the truth, and the
    next Compare rebuilds from accepted content and flattens it.

    Empty when the file carries none, because a sentence about a kind
    that is not there sends a reader to Word for an insertion they can
    resolve where they are.
    """
    if not current.word_only:
        return ""
    listed = ", ".join(f"w:{kind} ({n})"
                       for kind, n in sorted(current.word_only.items()))
    return (f"\nOf those, only Word can clear {listed}: `accept` and "
            f"`reject` here leave that kind standing, so no docxkit "
            f"command and no flag will settle it (see "
            f"`docxkit.revisions.WORD_ONLY` for why applying one is a "
            f"different operation). Open {current.path.name} in Word, "
            f"accept or reject {word_only_what(current.word_only)} there, "
            f"save, and run "
            f"this again. `force` would adopt it as the truth instead, "
            f"and the next Compare flattens what it adopts.")


@_timing.timed("baseline")
def baseline(paper: Paper, *, force: bool = False,
             accept_loss: tuple[str, ...] = (),
             repair_math: bool = False, note: str = "",
             log: bool = True) -> BaselineReport:
    """Record the current ``working.docx`` as the new accepted truth.

    Run this after the author has accepted (or rejected) everything: it
    closes the cycle by making ``build/prev.docx`` the file the next
    batch will be compared and rejected against.

    It refuses while revisions are pending, because a baseline that
    contains a proposal is how the next Compare flattens that proposal
    into plain text. `force` is for the one legitimate case — adopting a
    file that already carries revisions the author intends to keep as
    the starting point, which is what a MIGRATION does.

    It also refuses while the file is open in Word, which `promote`
    already did and this did not. A .docx is a zip, and copying one that
    Word is part-way through rewriting captures an archive that is
    internally inconsistent — enshrined here as `prev.docx`, the file
    every later Compare and every reject-all is measured against. `force`
    does NOT override this: a locked file is not a decision the author
    has made, it is a file that cannot be copied safely.

    And it refuses while the hand-back has LOST something — a link, a
    note, a bookmark, a comment (:func:`losses`). This is the step that
    makes such a loss permanent: `prev.docx` is what the compare chain
    measures against afterwards, so a link Word ate on the way in
    becomes a link that was never there. `accept_loss` names the ones
    that are deliberate, by anchor, note text or ``kind:what`` key —
    including the case that made the check hard to write, a loss that is
    a REPAIR (LI7's link whose label had bled across a whole sentence).
    Naming something that is NOT lost is itself refused: a stale
    exemption is a switched-off gate that reads as a switched-on one.

    `force` does not override this either. The unacknowledged loss is
    exactly the case `force` would be reached for by reflex, and the
    acknowledgement costs one anchor.

    What the promoted batch itself deleted, and the author accepted, is
    not a loss and needs no flag. It is reported in
    :attr:`BaselineReport.deleted`, and only when the files prove it
    (:func:`deleted_by_batch`); in every doubtful case it stays a loss.

    `repair_math` is the one loss this tool may put back itself, and
    the reason it may is that it is not an author's decision: Word
    downgrades an equation's U+2212 on accept-and-save, `build` already
    restores the same glyph on the redline it produces, and doing it
    here is that repair on the other side of the hand-back. It rewrites
    `working.docx` — every run whose text the baseline spells with the
    glyph put back — and the gates above run against the repair, so
    anything it could NOT reach still refuses.

    It also RECORDS the round, in `log.md`'s batch table, unless
    `log=False`. That is not bookkeeping for its own sake: this is the
    moment the evidence stops existing. After adjudication the
    manuscript reads 0 pending whether every revision was accepted,
    every one rejected or half of each, and the next line of this
    function replaces the only other copy of what it grew out of. The
    verdict was reconstructible until now and unrecorded — `log.md`'s
    outcome column was filled in by hand, when it was filled in at all.
    `note` names the batch in that row; without one it takes the
    proposal's filename.

    They run against it IN MEMORY, and the write waits for all of them.
    Writing first meant that `--repair-math` on a manuscript with a
    revision still pending, or with a loss nobody had acknowledged,
    refused — correctly — having ALREADY changed the author's live
    file, and with no backup of it: the one command in this package that
    both edits `working.docx` and then declines to say so. It is backed
    up before the write now, as `build --force` and `refstyle --fix` do.
    """
    if package.is_locked(paper.working):
        raise DocumentLocked(
            f"{paper.working.name} is open in Word. Close it first — a "
            f"baseline copied mid-save is a zip nothing can reject "
            f"against.")
    # PENDING before LOST (review of 2026-10-14): a revision still
    # waiting is the author's to decide, and while one waits the batch's
    # deletions cannot be told from losses — so the loss gate below,
    # run first, sent them to `--accept-loss` the batch's own proposals.
    current = state(paper.working)
    if not current.is_truth and not force:
        where = ", ".join(f"{n} in {p.split('/')[-1]}"
                          for p, n in current.by_part.items())
        raise BaselinePending(
            f"{paper.working.name} is a proposal, not the truth: "
            f"{current.pending} revision(s) pending ({where}). The "
            f"author accepts or rejects them; this tool never does."
            + _only_in_word(current))
    repaired: Parts | None = None
    deleted: list[Loss] = []
    if paper.prev.exists():
        work, base = (package.read_parts(paper.working),
                      package.read_parts(paper.prev))
        if repair_math and restore_math_glyphs(work, base):
            repaired = work        # written below, once every gate has passed
        found = losses(work, base)
        deleted, gone = deleted_by_batch(paper, work, base, found)
        # Against everything FOUND: a flag naming the batch's own deletion
        # names something really gone, so it is not a stale exemption. And
        # against the batch's deletions AS NAMED: a cut note is named by its
        # own definition, which is what `ingest` prints and a reader copies,
        # and `found` may name it otherwise (review of 2026-10-24).
        if stale := _unmet(accept_loss, found + deleted):
            raise HandbackLoss(
                f"--accept-loss named {', '.join(stale)}, which "
                f"{paper.working.name} has NOT lost. A declared loss that "
                f"did not happen is an exemption with nothing under it, "
                f"and it would pass the next real one through in silence.")
        unacknowledged = [loss for loss in gone
                          if not any(_names(token, loss)
                                     for token in accept_loss)]
        if unacknowledged:
            # Print the token that WORKS, not a description of it. The
            # first version printed a 70-character truncation and the
            # hatch then rejected the words it had just shown.
            listed = "\n  - ".join(
                f"{loss}{' [words survive]' if loss.words else ''}"
                f"\n      --accept-loss {_flag_value(loss, found)}"
                for loss in unacknowledged)
            # Only claim the collapse where the words are actually still
            # there. Asserting it over a passage the author deleted told
            # the reader to look for damage to repair, five times in one
            # report, and every clause of it was false of those five.
            eaten = sum(1 for loss in unacknowledged if loss.words)
            cause = (
                f"{eaten} of these keep their words, marked above: that "
                f"is Word collapsing a paragraph to make an edit, and the "
                f"link can be rebuilt. Put those back"
                if eaten else
                "Put back anything Word ate — it collapses a paragraph to "
                "make an edit and takes the links in it, keeping the words")
            # The one refusal here known to be false sometimes, said
            # where it is made: see `_losses._orphaned`, the residue.
            moved = (
                " A note listed here may not be gone: a note both "
                "REWRITTEN and MOVED past another reads the same as one "
                "cut and one added, and the flag shown under it is then "
                "the answer."
                if any(loss.kind in ("footnote", "endnote")
                       for loss in unacknowledged) else "")
            raise HandbackLoss(
                f"{paper.working.name} lost {len(unacknowledged)} thing(s) "
                f"since {paper.prev.name}, and baselining makes that "
                f"permanent — the compare chain measures against prev.docx, "
                f"so a link Word ate becomes a link that was never there:"
                f"\n  - {listed}\n"
                f"{cause}, or name the deliberate ones with the flag shown "
                f"above (the first words of a note are enough; an anchor is "
                f"named whole); a loss whose WORDS are gone "
                f"is usually an editorial cut, and nothing to repair."
                f"{moved}")
    saved: Path | None = None
    if repaired is not None:
        # The verdict below reads the batch, and a batch Word holds is
        # refused there with "nothing has been changed" — which, once the
        # repair is written, is false (review of 2026-10-24). So the read
        # that can refuse is made before the write.
        if log:
            _proposal(paper)
        # `state` above read the file on disk, which is the unrepaired
        # one — and reads the same either way: restoring a glyph rewrites
        # run TEXT and touches no `w:ins` or `w:del`, so it cannot move
        # the count this gate is about.
        saved = package.backup(paper.working, tag="pre_math_repair")
        package.write_docx(paper.working, repaired)
    # BEFORE the copy: the whole computation is against the truth the
    # batch was built on, and the next line overwrites it.
    try:
        recorded = verdict(paper) if log else None
    except DocumentLocked as exc:
        if saved is None:
            raise
        raise DocumentLocked(
            f"{str(exc).split('. ')[0]}. And {paper.working.name} HAS "
            f"been changed: --repair-math restored its maths (the file "
            f"before is {saved.name}). Close it and run baseline again; the "
            f"repair will find nothing left to do.") from exc
    paper.build_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(paper.working, paper.prev)
    row = log_batch(paper, recorded, note) if recorded is not None else None
    # The round's record, written and not yet read — see `_ledger`. This
    # is the event that closes a round, and the verdict it carries is
    # the one `log_batch` just wrote into the paper's permanent log:
    # recording the INPUTS beside it is what would let a later reader
    # tell a wrong verdict from a wrong record of one.
    _ledger.record(paper, _ledger.BASELINED,
                   truth_sha256=_ledger.sha256_of(paper.prev),
                   batch=recorded.batch.name if recorded and recorded.batch
                   else None,
                   outcome=recorded.outcome if recorded else None,
                   kept=recorded.kept if recorded else None,
                   reverted=recorded.reverted if recorded else None,
                   authored=recorded.authored if recorded else None,
                   note=note or None,
                   # what was NOT refused for being the batch's own
                   # deletion — the one decision here no flag recorded
                   deleted=[loss.key for loss in deleted] or None)
    return BaselineReport(prev=paper.prev, verdict=recorded, row=row,
                          deleted=tuple(deleted))
