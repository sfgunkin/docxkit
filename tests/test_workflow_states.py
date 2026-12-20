"""The revision protocol's workflow states, built once and pinned.

BACKLOG, "Not four defects — one missing class of test": a batch built
on the current baseline and deliberately HELD was a state no fixture
produced, and `revision baseline` read it as the author rejecting the
batch — a wrong verdict, pre-formatted for the paper's permanent log and
hand-corrected three times (Aging_Well, 2026-08-28). The fix came with a
fixture that reached that one state. What was still missing was the SET,
built once and shared, so a future question about a verdict starts from
a state that exists instead of a fourth private way of reaching one.

The states are `conftest.py`'s `held_round`, `promoted_round`,
`accepted_round`, `rejected_round` and `partly_round`, reached through
the protocol's own verbs where a verb exists — `init`, the stamp `build`
writes, the real `promote`. Only the author's Word session is written by
hand, because the tool never accepts or rejects on their behalf.

What this file pins is what each state IS, read through the public
surface: `state`, `status`, `verdict`, the promote's record, and what
`build` and `baseline` refuse. Every assertion here is one a test
elsewhere would otherwise have to re-establish before asking its own
question.
"""
from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import make_parts, para, revision_round, run, write

from docxkit import guard, package, revision
from docxkit.errors import BaselinePending, ProtocolError, WorkingPending
from docxkit.revision import state, status, verdict


def _clean_edit(paper):
    """The next round's clean copy, staged where `build` would read it."""
    edit = paper.build_dir / "clean.docx"
    write(edit, make_parts(para(run("a new proposal"))))
    return edit


# ----------------------------------------------------------------- held

def test_HELD_is_the_truth_with_a_batch_stamped_beside_it(held_round):
    paper = held_round.paper

    assert state(paper.working).is_truth
    assert status(paper).exit_code == 0, "a held batch is not a pending one"
    assert paper.batch.is_file()
    assert guard.base_of(paper.batch) == guard.sha256(paper.prev), (
        "the batch is built on THIS baseline — the stamp `build` writes")
    assert paper.redlines() == [], "nothing was promoted"
    (row,) = revision.survey([paper.config])
    assert row.staged and row.verdict == "truth"


def test_HELD_is_not_this_rounds_proposal(held_round):
    """The state the whole entry is about. The batch is stamped against
    the current baseline — the hash guard answers yes, rightly — and it
    never reached the manuscript; its absence there reads exactly like
    a rejection, and only the promote's record can tell them apart."""
    held_round.hand_back(*held_round.baseline, "a sentence of my own")

    result = verdict(held_round.paper)

    assert result.batch is None
    assert result.outcome == "adjudicated (no batch to compare against)"
    assert "rejected" not in result.outcome


# ------------------------------------------------------------- promoted

def test_PROMOTED_is_a_proposal_and_the_record_of_one(promoted_round):
    paper = promoted_round.paper

    st = state(paper.working)
    assert not st.is_truth and st.pending == 4       # two ins, two del
    assert status(paper).exit_code == 1
    assert paper.working.read_bytes() == paper.batch.read_bytes(), (
        "the manuscript IS the batch, byte for byte")
    (redline,) = paper.redlines()
    assert redline.read_bytes() == paper.batch.read_bytes(), (
        "the record `verdict` reads: the batch's own bytes, kept")
    assert revision.rescues(paper), "and the file it replaced, kept"


def test_PROMOTED_refuses_the_next_build_and_the_baseline(promoted_round):
    """Both doors out of this state are the author's, not the tool's —
    except `withdraw`, below, for a proposal the author never opened."""
    paper = promoted_round.paper

    with pytest.raises(WorkingPending):
        revision.build(paper, _clean_edit(paper))
    with pytest.raises(BaselinePending):
        revision.baseline(paper)


# ------------------------------------------------------------ withdrawn
#
# BACKLOG S4, Month_of_birth, 2026-09-15: R1 was promoted, three
# statements in it turned out wrong before the author had opened the
# file, and every route the CLI offered refused — `build
# --allow-pending-working` then failed on `drift`, whose advice
# (baseline) would adopt the unaccepted proposal as the truth, and
# `promote` wanted a base that both the live file and the new batch
# answered to. The way out was copying a rescue over the manuscript by
# hand, after checking three hashes.

def _ledger_lines(paper):
    import json

    from docxkit.revision import _ledger
    path = _ledger.ledger_path(paper)
    return [json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()]


def test_WITHDRAWN_is_the_truth_again_and_the_proposal_is_KEPT(
        promoted_round):
    paper = promoted_round.paper
    proposal = paper.working.read_bytes()

    report = revision.withdraw(paper, why="three statements were wrong")

    assert paper.working.read_bytes() == paper.prev.read_bytes()
    assert state(paper.working).is_truth
    assert status(paper).exit_code == 0, "neither pending nor stale"
    (redline,) = paper.redlines()
    assert redline.read_bytes() == proposal, "the record of what was offered"
    assert report.withdrawn == redline and report.onto == paper.working
    # the batch file IS that proposal, and left staged it would be read
    # as this round's by `verdict` — "rejected in full" for a batch the
    # author never saw
    assert report.removed_batch and not paper.batch.exists()
    assert not guard.stamp_path(paper.batch).exists()
    # the stamp beside the manuscript described the proposal's bytes
    assert not guard.stamp_path(paper.working).exists()
    last = _ledger_lines(paper)[-1]
    assert last["event"] == "withdrawn"
    assert last["why"] == "three statements were wrong"
    assert last["withdrawn_sha256"] == guard.sha256(redline)
    assert last["restored_sha256"] == guard.sha256(paper.prev)


def test_WITHDRAWN_takes_the_next_promote_as_usual(promoted_round):
    """The whole point: the rebuilt proposal goes on through the
    ordinary door, with nothing forced."""
    paper = promoted_round.paper
    revision.withdraw(paper, why="rebuilding")

    write(paper.batch, make_parts(para(run("the corrected proposal"))))
    guard.stamp(paper.batch, base_sha256=guard.sha256(paper.prev))
    revision.promote(paper)

    assert paper.working.read_bytes() == paper.batch.read_bytes()
    assert len(paper.redlines()) == 2


def test_WITHDRAWN_then_an_author_round_is_not_read_as_a_rejection(
        promoted_round):
    """What removing the staged batch buys. Left in place, the author's
    own later edits would be logged as the withdrawn batch "rejected in
    full" — the Aging_Well verdict defect by another road."""
    paper = promoted_round.paper
    revision.withdraw(paper, why="rebuilding")
    promoted_round.hand_back(*promoted_round.baseline, "the author's own")

    result = verdict(paper)

    assert result.batch is None
    assert "rejected" not in result.outcome


def test_WITHDRAW_refuses_once_the_author_has_SAVED_the_proposal(
        promoted_round):
    """The one thing withdrawing may never cost is an author's work. A
    manuscript that is no longer the promoted bytes has been opened and
    saved, and whatever was decided in it is theirs."""
    paper = promoted_round.paper
    promoted_round.hand_back(*promoted_round.partly)
    before = paper.working.read_bytes()
    lines = len(_ledger_lines(paper))

    with pytest.raises(ProtocolError, match="no longer the batch"):
        revision.withdraw(paper, why="too late")

    assert paper.working.read_bytes() == before
    assert paper.batch.exists()
    assert len(_ledger_lines(paper)) == lines


def test_the_WITHDRAW_refusal_NAMES_the_route_that_is_left(promoted_round):
    """Withdrawing is gone the moment the manuscript stops being the
    promoted bytes — which happens when the author opens it to LOOK at
    it and Word saves — and the refusal named nothing after that, though
    the protocol has a route: the author adjudicates, and `baseline`
    records what they decided. Refusing correctly and saying nothing is
    how a state reads as a dead end when it is not.
    """
    promoted_round.hand_back(*promoted_round.partly)

    with pytest.raises(ProtocolError) as refused:
        revision.withdraw(promoted_round.paper, why="too late")

    said = str(refused.value)
    assert "accept or reject" in said, said
    assert "docxkit revision baseline" in said, said


def test_WITHDRAW_refuses_a_manuscript_nothing_was_promoted_onto(
        held_round):
    paper = held_round.paper
    before = paper.working.read_bytes()

    with pytest.raises(ProtocolError, match="nothing has been promoted"):
        revision.withdraw(paper, why="nothing to withdraw")

    assert paper.working.read_bytes() == before
    assert paper.batch.exists()


def test_WITHDRAW_refuses_when_the_BASELINE_is_not_what_was_replaced(
        promoted_round):
    """Restoring means putting back the file the promote replaced, and
    that is `prev` only while `prev` is still the baseline the batch was
    built on. A baseline adopted since — or a promote made with another
    `--base` — would put a different generation on the paper."""
    paper = promoted_round.paper
    write(paper.prev, make_parts(para(run("another generation"))))
    for rescue in revision.rescues(paper):
        rescue.unlink()
    before = paper.working.read_bytes()

    with pytest.raises(ProtocolError, match="was not built on"):
        revision.withdraw(paper, why="stale baseline")

    assert paper.working.read_bytes() == before


def test_WITHDRAW_of_an_UNSTAMPED_proposal_is_proved_by_its_RESCUE(
        held_round):
    """The hand-authored vehicle carries no stamp to say what it was
    built on. The rescue the promote took says what it REPLACED, and a
    rescue holding the baseline's bytes is the same proof."""
    paper = held_round.paper
    guard.stamp_path(paper.batch).unlink()
    revision.promote(paper)

    revision.withdraw(paper, why="hand-authored, withdrawn")

    assert paper.working.read_bytes() == paper.prev.read_bytes()


def test_WITHDRAW_leaves_a_batch_REBUILT_since_alone(promoted_round):
    """Only the withdrawn batch is unstaged. One rebuilt on the baseline
    before withdrawing is the next proposal, not litter."""
    paper = promoted_round.paper
    write(paper.batch, make_parts(para(run("already rebuilt"))))
    guard.stamp(paper.batch, base_sha256=guard.sha256(paper.prev))
    rebuilt = paper.batch.read_bytes()

    report = revision.withdraw(paper, why="rebuilt first")

    assert not report.removed_batch
    assert paper.batch.read_bytes() == rebuilt
    assert guard.stamp_path(paper.batch).exists()


def test_WITHDRAW_needs_its_baseline(promoted_round):
    paper = promoted_round.paper
    paper.prev.unlink()

    with pytest.raises(ProtocolError, match="missing"):
        revision.withdraw(paper, why="no baseline")


def test_WITHDRAW_that_did_not_LAND_says_where_the_proposal_still_is(
        promoted_round, monkeypatch):
    """A copy that did not land has put neither generation on the paper,
    and the one thing worth saying is where the proposal's bytes are.
    Nothing after it runs: the ledger is not told of a withdrawal that
    did not happen, and the staged batch stays."""
    import shutil

    paper = promoted_round.paper
    lines = len(_ledger_lines(paper))
    monkeypatch.setattr(shutil, "copyfile",
                        lambda _s, d, *a, **k: d.write_bytes(b"half"))

    with pytest.raises(ProtocolError, match="still holds the proposal"):
        revision.withdraw(paper, why="bad disk")

    assert len(_ledger_lines(paper)) == lines
    assert paper.batch.exists()


def test_WITHDRAW_refuses_while_word_holds_the_manuscript(promoted_round,
                                                           monkeypatch):
    from docxkit.errors import DocumentLocked

    paper = promoted_round.paper
    monkeypatch.setattr(revision.package, "is_locked", lambda _p: True)
    before = paper.working.read_bytes()

    with pytest.raises(DocumentLocked):
        revision.withdraw(paper, why="open in Word")

    assert paper.working.read_bytes() == before


def _deny(monkeypatch, path: Path) -> None:
    """Refuse every read of `path`: its hash, and a byte copy of it."""
    import shutil

    held, real, real_copy = path.resolve(), guard.sha256, shutil.copyfile

    def sha256(p):
        if Path(p).resolve() == held:
            raise PermissionError(13, "Permission denied", str(p))
        return real(p)

    def copyfile(src, dst, *args, **kwargs):
        if Path(src).resolve() == held:
            raise PermissionError(13, "Permission denied", str(src))
        return real_copy(src, dst, *args, **kwargs)

    monkeypatch.setattr(guard, "sha256", sha256)
    monkeypatch.setattr(shutil, "copyfile", copyfile)
    monkeypatch.setattr(package, "_back_off", lambda *_a: None)


def _word_holds(monkeypatch, path: Path, *, deny_read: bool) -> None:
    """Fake Word holding `path`: locked, and — as its share mode can —
    refusing the read too when `deny_read`, of the file and of a copy."""
    held = path.resolve()
    if deny_read:
        _deny(monkeypatch, path)
    monkeypatch.setattr(revision.package, "is_locked",
                        lambda p: Path(p).resolve() == held)


def test_WITHDRAW_answers_a_manuscript_Word_will_not_let_it_READ_as_locked(
        promoted_round, monkeypatch):
    """The test above fakes the lock and leaves the file READABLE. Word
    can deny the read as well — HPPA_Index, 2026-10-09: the hash raised a
    bare PermissionError and the CLI printed "internal error", exit 70,
    where `promote` answers the same state with `DocumentLocked`."""
    from docxkit.errors import DocumentLocked

    paper = promoted_round.paper
    before = paper.working.read_bytes()
    _word_holds(monkeypatch, paper.working, deny_read=True)

    with pytest.raises(DocumentLocked, match="will not let it be read"):
        revision.withdraw(paper, why="open in Word")

    assert paper.working.read_bytes() == before


def test_WITHDRAW_of_a_SAVED_manuscript_still_open_says_it_was_adjudicated(
        promoted_round, monkeypatch):
    """Word shares an open file for reading on a local path, so the
    common case is readable. The author saved and kept it open: what
    they need to hear is that withdrawing is no longer possible, not
    "close it first" — which sent them to close Word only to learn that
    (review of 71a6a1c, 2026-10-10)."""
    paper = promoted_round.paper
    write(paper.working, make_parts(para(run("the author's save"))))
    _word_holds(monkeypatch, paper.working, deny_read=False)

    with pytest.raises(ProtocolError, match="no longer the batch"):
        revision.withdraw(paper, why="saved and open")


def test_WITHDRAW_refuses_BEFORE_writing_when_Word_holds_the_staged_batch(
        promoted_round, monkeypatch):
    """`batch.docx` was unlinked AFTER the manuscript had been restored
    and its stamp removed, so a batch open in Word killed withdraw half
    done: no ledger event, batch still staged, and a re-run called the
    restored manuscript "opened and saved since"."""
    from docxkit.errors import DocumentLocked

    paper = promoted_round.paper
    before, lines = paper.working.read_bytes(), len(_ledger_lines(paper))
    _word_holds(monkeypatch, paper.batch, deny_read=False)

    with pytest.raises(DocumentLocked, match="nothing has been changed"):
        revision.withdraw(paper, why="batch open in Word")

    assert paper.working.read_bytes() == before
    assert guard.stamp_path(paper.working).exists()
    assert paper.batch.exists()
    assert len(_ledger_lines(paper)) == lines


def test_WITHDRAW_unstages_a_READ_ONLY_batch_and_finishes(promoted_round):
    """Review 2026-10-14, finding 12. `is_locked` answers False for a
    READ-ONLY file by design (OneDrive sets the bit mid-write), so the
    check above let it through and `unlink` raised WinError 5 after the
    manuscript was restored and its stamp gone: exit 70, the batch still
    staged, no WITHDRAWN event, and a re-run advising `baseline`, which
    logs a proposal the author never saw as "rejected in full"."""
    import os
    import stat

    paper = promoted_round.paper
    os.chmod(paper.batch, stat.S_IREAD)
    try:
        report = revision.withdraw(paper, why="read-only batch")
    finally:
        if paper.batch.exists():
            os.chmod(paper.batch, stat.S_IREAD | stat.S_IWRITE)

    assert report.removed_batch
    assert not paper.batch.exists()
    assert _ledger_lines(paper)[-1]["event"] == "withdrawn"


def test_WITHDRAW_does_not_READ_a_rebuilt_batch_Word_holds(promoted_round,
                                                          monkeypatch):
    """A batch rebuilt since, and open in Word with the read denied, is
    not the proposal: it is a different size. Hashing it first raised
    DocumentLocked for a file withdraw was never going to touch."""
    paper = promoted_round.paper
    write(paper.batch, make_parts(para(run("already rebuilt, and longer "
                                           "than the proposal was"))))
    _word_holds(monkeypatch, paper.batch, deny_read=True)

    report = revision.withdraw(paper, why="rebuilt and open")

    assert not report.removed_batch
    assert paper.batch.exists()


def test_a_PERMISSION_error_on_a_file_nothing_holds_is_not_called_Word(
        promoted_round, monkeypatch):
    """Only a file `is_locked` agrees is held becomes DocumentLocked; any
    other PermissionError is something else and is not dressed up — nor
    let through bare, which the CLI reports as an internal error (review
    of 2026-10-24): it is a file that cannot be read, named."""
    from docxkit.errors import DocumentLocked, PackageError

    paper = promoted_round.paper
    _deny(monkeypatch, paper.working)
    monkeypatch.setattr(revision.package, "is_locked", lambda _p: False)

    with pytest.raises(PackageError, match="cannot read") as caught:
        revision.withdraw(paper, why="an ACL, not Word")

    assert not isinstance(caught.value, DocumentLocked)


def test_a_denial_RIDDEN_OUT_reads_the_file(promoted_round, monkeypatch):
    """A denial with nothing holding the file — OneDrive, a scanner — is
    waited out on `read_parts`' schedule, not refused on the first try."""
    paper = promoted_round.paper
    held, real = paper.working.resolve(), guard.sha256
    tries: list[object] = []

    def sha256(p):
        if Path(p).resolve() == held and len(tries) < 2:
            tries.append(p)
            raise PermissionError(13, "Permission denied", str(p))
        return real(p)

    monkeypatch.setattr(guard, "sha256", sha256)
    monkeypatch.setattr(package, "_back_off", lambda *_a: None)

    report = revision.withdraw(paper, why="a scanner had it a moment")

    assert len(tries) == 2 and report.removed_batch


def test_WITHDRAW_restores_a_READ_ONLY_manuscript(promoted_round):
    """Review 2026-10-24, finding 12. OneDrive leaves working.docx
    read-only; `is_locked` says no lock, by design, and the copy raised a
    bare PermissionError — exit 70 — after the batch's bit had been
    flipped."""
    import os
    import stat

    paper = promoted_round.paper
    os.chmod(paper.working, stat.S_IREAD)
    try:
        report = revision.withdraw(paper, why="read-only manuscript")
    finally:
        os.chmod(paper.working, stat.S_IREAD | stat.S_IWRITE)

    assert report.removed_batch
    assert guard.sha256(paper.working) == guard.sha256(paper.prev)
    assert _ledger_lines(paper)[-1]["event"] == "withdrawn"


def test_WITHDRAW_of_a_READ_ONLY_batch_something_HOLDS_writes_nothing(
        promoted_round, monkeypatch):
    """Review 2026-10-24, finding 12, the other half. Read-only AND held:
    `is_locked` sees no lock, the manuscript was restored and its stamp
    removed, and the unlink then failed — the half-finished withdraw the
    10-14 fix meant to rule out. The batch is moved aside first, and a
    move something refuses refuses the withdraw, with nothing written."""
    import os

    from docxkit.errors import DocumentLocked

    paper = promoted_round.paper
    before, lines = paper.working.read_bytes(), len(_ledger_lines(paper))
    held, real = paper.batch.resolve(), os.replace

    def replace(src, dst):
        if Path(src).resolve() == held:
            raise PermissionError(32, "in use by another process", str(src))
        return real(src, dst)

    monkeypatch.setattr(os, "replace", replace)

    with pytest.raises(DocumentLocked, match="nothing has been changed"):
        revision.withdraw(paper, why="batch held")

    assert paper.working.read_bytes() == before
    assert guard.stamp_path(paper.working).exists()
    assert paper.batch.exists()
    assert len(_ledger_lines(paper)) == lines


@pytest.mark.parametrize("lands", ["refused", "half"])
def test_WITHDRAW_that_fails_with_a_REBUILT_batch_leaves_it_alone(
        promoted_round, monkeypatch, lands):
    """A batch rebuilt since is not moved aside, so a copy that fails —
    refused, or landing half — has nothing to put back."""
    import shutil

    from docxkit.errors import DocumentLocked

    paper = promoted_round.paper
    write(paper.batch, make_parts(para(run("already rebuilt, and longer "
                                           "than the proposal was"))))
    rebuilt = paper.batch.read_bytes()
    target, real = paper.working.resolve(), shutil.copyfile

    def copyfile(src, dst, *args, **kwargs):
        if Path(dst).resolve() != target:
            return real(src, dst, *args, **kwargs)
        if lands == "refused":
            raise PermissionError(13, "Permission denied", str(dst))
        Path(dst).write_bytes(b"half")
        return dst

    monkeypatch.setattr(shutil, "copyfile", copyfile)

    with pytest.raises((ProtocolError, DocumentLocked)):
        revision.withdraw(paper, why="rebuilt, then a bad disk")

    assert paper.batch.read_bytes() == rebuilt


def test_PROMOTE_onto_a_READ_ONLY_manuscript_lands(held_round):
    """Review 2026-10-24 (pre-existing). The copy onto a read-only
    manuscript failed after the redline had been kept, and `verdict`
    read that redline as "this batch reached the manuscript"."""
    import os
    import stat

    paper = held_round.paper
    os.chmod(paper.working, stat.S_IREAD)
    try:
        revision.promote(paper)
    finally:
        os.chmod(paper.working, stat.S_IREAD | stat.S_IWRITE)

    assert paper.working.read_bytes() == paper.batch.read_bytes()


def test_PROMOTE_whose_copy_is_REFUSED_keeps_no_redline(held_round,
                                                        monkeypatch):
    """A copy that fails takes the kept redline back out, so nothing
    records a promote that did not happen. Something HOLDS the
    manuscript: the rename over it is refused as the write into it is
    (`promote` tries the one and then the other since 2026-12-20)."""
    import os
    import shutil

    from docxkit.errors import DocumentLocked

    paper = held_round.paper
    before = paper.working.read_bytes()
    target = paper.working.resolve()
    real, real_replace = shutil.copyfile, os.replace

    def copyfile(src, dst, *args, **kwargs):
        if Path(dst).resolve() == target:
            raise PermissionError(13, "Permission denied", str(dst))
        return real(src, dst, *args, **kwargs)

    def replace(src, dst, *args, **kwargs):
        if Path(dst).resolve() == target:
            raise PermissionError(13, "Permission denied", str(dst))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", copyfile)
    monkeypatch.setattr(os, "replace", replace)

    with pytest.raises(DocumentLocked, match="as it was"):
        revision.promote(paper)

    assert paper.working.read_bytes() == before
    assert paper.redlines() == []


def test_WITHDRAW_whose_copy_is_REFUSED_puts_the_batch_back(promoted_round,
                                                           monkeypatch):
    """The manuscript cannot be written: nothing has changed, and the
    batch moved aside for the unlink is back where it was."""
    import shutil

    from docxkit.errors import DocumentLocked

    paper = promoted_round.paper
    before, lines = paper.working.read_bytes(), len(_ledger_lines(paper))
    target, real = paper.working.resolve(), shutil.copyfile

    def copyfile(src, dst, *args, **kwargs):
        if Path(dst).resolve() == target:
            raise PermissionError(13, "Permission denied", str(dst))
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(shutil, "copyfile", copyfile)

    with pytest.raises(DocumentLocked, match="nothing has been changed"):
        revision.withdraw(paper, why="manuscript unwritable")

    assert paper.working.read_bytes() == before
    assert paper.batch.exists()
    assert len(_ledger_lines(paper)) == lines


# --- which digest sorts first, and which redline is read -----------------
#
# From the first valid `revision/_promote` sweep (2026-09-18). Every
# check `withdraw` makes compares two hex digests with `==` or `!=`, and
# an ordering in place of either still holds for whichever half of all
# content a single fixture happens to land in — so these build the half
# the fixtures above do not, on both sides where both are reachable.


def _content_hashing(build: Callable[[int], bytes], *,
                     below: str | None = None,
                     above: str | None = None) -> bytes:
    """Bytes from `build(n)` whose sha256 sorts as asked.

    `build` is called with 0, 1, 2 … until one lands on the named side
    of the digests given, which is at most a few tries and is the same
    content on every run.
    """
    import hashlib

    for n in range(1000):
        blob = build(n)
        digest = hashlib.sha256(blob).hexdigest()
        if ((below is None or digest < below)
                and (above is None or digest > above)):
            return blob
    raise AssertionError("no content hashed to the side asked for")


def _a_docx(scratch: Path, text: str) -> Callable[[int], bytes]:
    """A builder for `_content_hashing`: a one-paragraph .docx."""
    def build(n: int) -> bytes:
        write(scratch, make_parts(para(run(f"{text} {n}"))))
        return scratch.read_bytes()
    return build


def _some_bytes(n: int) -> bytes:
    """A builder for `_content_hashing`: what a failed copy left."""
    return b"a copy that stopped part way %d" % n


def test_a_fixture_docx_is_the_SAME_BYTES_whatever_the_clock(
        tmp_path, monkeypatch):
    """`_content_hashing` promises the same content on every run, and
    the digests it compares, the fixture's and the one it searches for,
    are both of documents `write` built. While `write` stamped entries
    with the clock, both moved every two seconds, and a rescue whose
    digest landed near the bottom of the range left none of the 1,000
    tries below it: the RESCUE test failed at random. The clock moves
    a day between the two builds here, because two builds inside one
    second matched even then."""
    import time

    a_day_later = iter([1_000_000_000.0, 1_000_086_400.0])
    monkeypatch.setattr(time, "time",
                        lambda: next(a_day_later, 1_000_086_400.0))
    build = _a_docx(tmp_path / "scratch.docx", "the same sentence")

    assert build(3) == build(3)


def test_WITHDRAW_takes_back_the_NEWEST_of_several_kept_redlines(
        promoted_round):
    """`build/redlines/` is the record of every round, so from the second
    promote on it holds more than one — and the manuscript carries the
    last of them. Reading the first instead refuses a withdrawal that is
    in order, and says the author saved a file they never opened."""
    paper = promoted_round.paper
    revision.withdraw(paper, why="the first proposal was wrong")
    write(paper.batch, make_parts(para(run("the corrected proposal"))))
    guard.stamp(paper.batch, base_sha256=guard.sha256(paper.prev))
    revision.promote(paper)
    kept = paper.redlines()
    assert len(kept) == 2 and kept[0].read_bytes() != kept[1].read_bytes()

    report = revision.withdraw(paper, why="wrong as well")

    assert report.withdrawn == kept[-1]
    assert paper.working.read_bytes() == paper.prev.read_bytes()


def test_WITHDRAW_reads_the_last_PROMOTE_not_the_last_name_in_the_folder(
        promoted_round):
    """`build/redlines/` is the record of every round and nothing prunes
    it, so a copy a session leaves there stays. A name that is not a
    stamp sorts where its first character puts it — every letter above
    the digits a stamp starts with — and its mtime says whatever the
    copy said, so neither can make it the last promote. Read as one, it
    had `withdraw` compare the manuscript with the wrong file and tell
    the author they saved a proposal they never opened."""
    import os
    import shutil

    paper = promoted_round.paper
    revision.withdraw(paper, why="the first proposal was wrong")
    write(paper.batch, make_parts(para(run("the corrected proposal"))))
    guard.stamp(paper.batch, base_sha256=guard.sha256(paper.prev))
    revision.promote(paper)
    first, newest = paper.redlines()
    labelled = (paper.redline_dir
                / f"{paper.working.stem}_redline_R1_withdrawn.docx")
    shutil.copy2(first, labelled)
    os.utime(labelled, None)         # kept just now, and of the old round

    report = revision.withdraw(paper, why="the second was wrong too")

    assert report.withdrawn == newest
    assert paper.working.read_bytes() == paper.prev.read_bytes()
    assert labelled.is_file(), "the session's own copy is not this to touch"


def test_WITHDRAW_does_not_take_a_hand_named_copy_for_a_promote(held_round):
    """The same reading at the other end. A file somebody put in the
    folder is not a proposal this tool put on the manuscript, and there
    is nothing to withdraw — `prune_rescues` makes the same distinction
    before it deletes anything."""
    paper = held_round.paper
    paper.redline_dir.mkdir(parents=True, exist_ok=True)
    write(paper.redline_dir / f"{paper.working.stem}_redline_by_hand.docx",
          make_parts(para(run("a copy somebody kept"))))
    before = paper.working.read_bytes()

    with pytest.raises(ProtocolError, match="nothing has been promoted"):
        revision.withdraw(paper, why="not a promote")

    assert paper.working.read_bytes() == before


def test_WITHDRAW_refuses_a_saved_manuscript_that_sorts_BELOW_the_redline(
        promoted_round, tmp_path):
    """A manuscript that is not the promoted bytes has been opened and
    saved, and which of the two digests sorts first says nothing about
    that. `!=` read as `<` refuses only where the redline sorts first —
    the half every other fixture here lands in — and on this one it
    restores the baseline over the author's own work without a word."""
    paper = promoted_round.paper
    (newest,) = paper.redlines()
    saved = _content_hashing(_a_docx(tmp_path / "scratch.docx",
                                     "the author's own sentence"),
                             below=guard.sha256(newest))
    paper.working.write_bytes(saved)
    lines = len(_ledger_lines(paper))

    with pytest.raises(ProtocolError, match="no longer the batch"):
        revision.withdraw(paper, why="too late")

    assert paper.working.read_bytes() == saved
    assert len(_ledger_lines(paper)) == lines


@pytest.mark.parametrize("side", ["below", "above"])
def test_WITHDRAW_refuses_a_RESCUE_that_is_not_the_baselines_bytes(
        held_round, tmp_path, side):
    """The rescue stands in for a missing stamp only while it holds the
    BASELINE's bytes — that is the promote saying what it replaced.
    `==` read as an ordering takes every rescue on one side of the
    baseline's digest as that proof, so the baseline here is built on
    both sides of it; `is not` takes any rescue at all, and this refuses
    on either. The message is the unstamped one, which is also what
    reading `built_on is not None` backwards turns into a TypeError."""
    paper = held_round.paper
    guard.stamp_path(paper.batch).unlink()       # the hand-authored vehicle
    revision.promote(paper)
    (rescue,) = revision.rescues(paper)
    bound = {"below": {"below": guard.sha256(rescue)},
             "above": {"above": guard.sha256(rescue)}}[side]
    paper.prev.write_bytes(_content_hashing(
        _a_docx(tmp_path / "scratch.docx", "another generation"), **bound))
    before = paper.working.read_bytes()

    with pytest.raises(ProtocolError, match="was not built on") as refused:
        revision.withdraw(paper, why="the rescue is of another generation")

    assert "carries no stamp" in str(refused.value), refused.value
    assert paper.working.read_bytes() == before


def test_WITHDRAW_does_not_let_a_rescue_OVERRIDE_a_stamp(promoted_round):
    """A rescue is proof for the unstamped vehicle, and only for that. A
    proposal whose stamp names another baseline was built somewhere
    else, and a rescue holding these bytes does not make `prev` the file
    that promote replaced — `and` read as `or` makes the rescue proof
    for a stamped proposal too, and puts a generation on the paper."""
    paper = promoted_round.paper
    assert any(guard.sha256(r) == guard.sha256(paper.prev)
               for r in revision.rescues(paper)), "the rescue is the baseline"
    guard.stamp(paper.working, base_sha256="0" * 64)   # another --base
    before = paper.working.read_bytes()

    with pytest.raises(ProtocolError, match="was not built on") as refused:
        revision.withdraw(paper, why="the stamp names another baseline")

    assert "its stamp names" in str(refused.value), refused.value
    assert paper.working.read_bytes() == before


@pytest.mark.parametrize("side", ["below", "above"])
def test_WITHDRAW_that_did_not_land_refuses_whichever_way_it_hashes(
        promoted_round, monkeypatch, tmp_path, side):
    """The copy that did not land, on both sides of the baseline's
    digest. `!=` read as an ordering refuses one side and, on the other,
    leaves the manuscript holding bytes neither generation wrote while
    the ledger records a withdrawal and the staged batch goes."""
    import shutil

    paper = promoted_round.paper
    base_hash = guard.sha256(paper.prev)
    bound = {"below": {"below": base_hash}, "above": {"above": base_hash}}
    landed = _content_hashing(_some_bytes, **bound[side])
    lines = len(_ledger_lines(paper))
    monkeypatch.setattr(shutil, "copyfile",
                        lambda _s, d, *a, **k: d.write_bytes(landed))

    with pytest.raises(ProtocolError, match="still holds the proposal"):
        revision.withdraw(paper, why="bad disk")

    assert len(_ledger_lines(paper)) == lines
    assert paper.batch.exists()
    assert guard.stamp_path(paper.working).exists(), \
        "nothing after the landing check ran"


def test_WITHDRAW_leaves_a_REBUILT_batch_that_sorts_ABOVE_the_proposal(
        promoted_round, tmp_path):
    """Only the withdrawn proposal is unstaged, and `==` is the whole of
    "the same bytes". `>=` in its place unstages every rebuilt batch
    whose digest sorts above the proposal's — the next round's work
    deleted, and the ledger saying this round did it."""
    paper = promoted_round.paper
    rebuilt = _content_hashing(_a_docx(tmp_path / "scratch.docx",
                                       "already rebuilt"),
                               above=guard.sha256(paper.working))
    paper.batch.write_bytes(rebuilt)
    guard.stamp(paper.batch, base_sha256=guard.sha256(paper.prev))

    report = revision.withdraw(paper, why="rebuilt first")

    assert not report.removed_batch
    assert paper.batch.read_bytes() == rebuilt
    assert guard.stamp_path(paper.batch).exists()
    assert _ledger_lines(paper)[-1]["removed_batch"] is False


# ------------------------------------------------------------- accepted

def test_ACCEPTED_reads_as_accepted_in_full(accepted_round):
    result = verdict(accepted_round.paper)

    assert (result.kept, result.reverted, result.authored) == (2, 0, 0)
    assert result.outcome == "accepted in full"
    assert "2 ¶ changed" in result.summary()
    assert "from 4 revisions (2 ins, 2 del)" in result.summary()


def test_ACCEPTED_is_settled_on_a_baseline_it_has_OUTGROWN(accepted_round):
    """Both files read 0 pending and they are not the same paper: the
    state `drift` exists for, and the one `baseline` closes."""
    paper = accepted_round.paper
    assert status(paper).exit_code == 4

    report = revision.baseline(paper, note="R1")

    assert report.row and "accepted in full" in report.row
    assert status(paper).exit_code == 0


# ------------------------------------------------------------- rejected

def test_REJECTED_reads_as_rejected_in_full(rejected_round):
    result = verdict(rejected_round.paper)

    assert (result.kept, result.reverted) == (0, 2)
    assert result.outcome == "rejected in full"


def test_REJECTED_and_HELD_leave_the_SAME_manuscript(rejected_round,
                                                     tmp_path):
    """Content cannot tell the two apart. The record can, and does.

    A second, independent round for the held side: asking for
    `held_round` beside `rejected_round` hands back the SAME round —
    the held one is the rejected one's ancestor fixture, promoted in
    between — which is a fact about pytest and not about the protocol.
    """
    held = revision_round(tmp_path, name="held")
    assert (package.read_parts(rejected_round.paper.working)
            == package.read_parts(held.paper.working))

    assert verdict(rejected_round.paper).outcome == "rejected in full"
    assert verdict(held.paper).batch is None


def test_REJECTED_is_still_a_round_worth_a_row(rejected_round):
    """Nothing visible changed, so `status` calls the baseline current
    — and the log still gets the verdict, because "the author said no
    to all of it" is a fact about the round."""
    paper = rejected_round.paper
    assert status(paper).exit_code == 0

    report = revision.baseline(paper, note="R1")

    assert report.row and "rejected in full" in report.row


# --------------------------------------------------------------- partly

def test_PARTLY_reads_as_one_of_two_kept(partly_round):
    result = verdict(partly_round.paper)

    assert (result.kept, result.reverted) == (1, 1)
    assert result.outcome == "1 of 2 kept as proposed"
    assert "1 ¶ changed" in result.summary()


def test_PARTLY_is_settled_and_stale_like_an_accept(partly_round):
    paper = partly_round.paper
    assert state(paper.working).is_truth
    assert status(paper).exit_code == 4

    report = revision.baseline(paper, note="R1")

    assert report.row and "1 of 2 kept as proposed" in report.row
