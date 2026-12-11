"""The vocabulary the rest of the protocol shares.

Split out of the single-file ``revision.py`` on 2026-08-30. The module
is part of :mod:`docxkit.revision`; import from there.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from datetime import date, datetime
from pathlib import Path

from .._xml import DOCUMENT, ENDNOTES, FOOTNOTES, Parts

#: A `[section]` header on a line of its own, which is how every config
#: this package writes spells one. A key written in dotted form
#: (`paper.working = …`) or an inline table would not be seen — and is
#: not silently ignored either: `_set_key` inserts the key it was asked
#: for, and `load_paper` then reads the LAST definition, so the intended
#: value wins rather than a duplicate being written into a file that
#: already said something else. Here rather than in `_init` because
#: `doctor` reads the config by line too, and sits below `_init`.
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


#: Parts that carry revisable text. ``document.xml`` is not the whole
#: manuscript: Word's Review > Next button walks the body only, and both
#: Simple Markup and No Markup hide footnote balloons entirely, so a
#: revision left in a footnote is invisible from the author's chair
#: while still making the file a proposal rather than the truth. Any
#: count that reads only the body will call such a file "truth" and let
#: the next batch flatten it.
TEXT_PARTS = (DOCUMENT, FOOTNOTES,
              ENDNOTES)


def word_only_what(kinds: dict[str, int]) -> str:
    """What to look for in Word to clear the `WORD_ONLY` kinds in `kinds`.

    A merged cell is a table change and a ``numberingChange`` a list's
    numbering; both refusals said "the table change" of either (review
    of 2026-10-14), which sends a reader with a numbering change through
    the tables."""
    said = [what for kind, what in (("cellMerge", "the merged-cell change"),
                                    ("numberingChange",
                                     "the numbering change"))
            if kinds.get(kind)]
    return " and ".join(said) or "those changes"


#: Parts a Word save rewrites whether or not anything was edited —
#: rsids, the editing-time total, the namespace prefix order. Reporting
#: these as author edits cried wolf on every round-trip.
SAVE_NOISE = ("docProps/app.xml", "docProps/core.xml", "word/settings.xml")


_CONFIG = "paper.toml"


_DIR = "revision"


#: Directories a paper keeps SPENT builders in, skipped unless
#: ``[doctor] skip`` says otherwise. "applied" is already the protocol's
#: word for a batch that has been used, and under the forward-only rule
#: a spent script naming an old generation is the record rather than a
#: defect. AFI reported 134 selections with three worth reading, and
#: about 130 of the rest were an archive of exactly this kind. Both
#: places, joined to `Paper.root`, which CONTAINS `revision/`: the
#: layout every paper uses keeps them in `revision/scripts/applied`, and
#: the root-level name alone skipped nothing on any of them
#: (Month_of_birth 2026-12-09: 139 selections, 134 of them spent).
_DOCTOR_SPENT = ("scripts/applied", f"{_DIR}/scripts/applied")


#: How many rescue copies survive a promote, newest first. Five covers
#: "undo the last few promotes", which is all a rescue is for: anything
#: older is better served by the safekit vault, the attic and git, none
#: of which sit in the author's working folder.
RESCUE_KEEP = 5


#: Seconds one Word session may take for a build or a validate before
#: its hidden instance is killed and the step fails (``[batch]
#: word_deadline``; 0 means no ceiling). Word's save path can hang
#: indefinitely and a Compare can too; a batch that waits forever is a
#: batch nobody notices. Ten minutes is generous: a one-edit AFI batch
#: measured 95 s for build and validate together, cold starts included.
WORD_DEADLINE = 600.0


#: Rescue copies are named by TIME, not by a counter, and that is not a
#: cosmetic choice. The counter form takes the first FREE number, so the
#: moment pruning removes 1 to 3 the next promote writes a *new* file
#: called ``_rescue1``, older than the ``_rescue5`` beside it. Numbering and
#: pruning cannot both be right. A timestamp sorts correctly no matter
#: what has been deleted.
#:
#: **Every name is the same width, down to the microsecond**, which is
#: what makes sorting them as strings give chronological order. The first
#: version stamped whole seconds and appended ``-2``, ``-3`` on collision,
#: and that inverted the order it existed to preserve: ``-`` (0x2D) sorts
#: before ``.`` (0x2E), so ``…224455-2.docx`` came before
#: ``…224455.docx`` and the OLDEST copy read as the newest. Seven promotes
#: inside one second on a real paper is how that surfaced — prune then
#: deletes from the wrong end, which for an undo file is the whole game.
#:
#: Sorting by mtime instead is not an option either: `shutil.copy2`
#: carries the SOURCE's timestamp onto the copy, so every rescue would
#: claim the manuscript's mtime rather than its own.
_RESCUE_STAMP = "%Y%m%d-%H%M%S-%f"


_RESCUE_GLOB = "*_rescue_*"


#: The stamp `_promote._stamped` writes into a copy's name, read back.
#: One expression for BOTH kinds — the rescue copies and the kept
#: redlines are named the same way and have to be read the same way,
#: and the reading lives here because `_config` lists the redlines and
#: sits below `_promote`, which lists the rescues.
_STAMPED_RE = re.compile(r"_(rescue|redline)_(\d{8}-\d{6}-\d{6})(?=\.|$)")


def _stamp_of(path: Path, kind: str) -> str | None:
    """The moment this copy was written, or None if we did not write it.

    `kind` is `"rescue"` or `"redline"`, and it is checked rather than
    matched loosely: the two folders are listed separately, and a name
    carrying the other word is a copy somebody made, not one of ours.
    """
    m = _STAMPED_RE.search(path.stem + ".")
    return m.group(2) if m is not None and m.group(1) == kind else None


def _written_at(path: Path, kind: str) -> datetime:
    """When a copy was made: its stamp, or failing that its mtime.

    The stamp is preferred wherever there is one, and that is the whole
    reason the names carry one — an mtime is rewritten by a copy, and
    these folders live on a sync-on-demand drive. For a copy the tool
    did not write there is no stamp and the mtime is the best available
    answer; it is only used to ORDER a listing, never to decide what a
    promote wrote or what a prune may delete. Both of those ask
    :func:`_stamp_of` instead.
    """
    stamp = _stamp_of(path, kind)
    if stamp is not None:
        return datetime.strptime(stamp, _RESCUE_STAMP)
    return datetime.fromtimestamp(path.stat().st_mtime)


WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"


def _today() -> str:
    return date.today().isoformat()


def _readable_hash(path: Path) -> str:
    """`guard.sha256`, with Word's deny-read answered as a refusal.

    A file Word holds may refuse the read as well as the write. That is
    a state the user can fix, not a defect, so it is :class:`DocumentLocked`
    — and only when `is_locked` agrees: a PermissionError on a file
    nothing holds is something else, and is not dressed up as Word.
    `withdraw` had it first (HPPA_Index, 2026-10-09); `verdict` and the
    batch-deletion excuse read the same batch, and a lock swallowed there
    turned the batch's own accepted deletions into LOSSES, with advice
    that then crashed (review of 2026-10-14).

    **And a refusal only when nothing else reads it** (review of
    2026-10-24). Refusing at once made the read-only `revision ingest`,
    which snapshots ``working.docx`` so it can run while Word holds it,
    die with no report whenever Word held ``batch.docx`` — though a byte
    COPY of a file Word holds reads (see :func:`package.readable`) and
    hashes the same. So: a denial with nothing holding the file is ridden
    out on `read_parts`' schedule (OneDrive and a virus scanner both
    raise one), then the copy is hashed, and only a file neither reads
    is refused — :class:`DocumentLocked` when Word holds it, and a
    :class:`PackageError` naming the file otherwise, never the bare
    `PermissionError` that reached the CLI as an internal error.
    """
    from .. import guard, package
    from ..errors import DocumentLocked, PackageError

    retries, delay = 6, 0.2
    denied: PermissionError | None = None
    for attempt in range(retries):
        try:
            return guard.sha256(path)
        except PermissionError as exc:
            denied = exc
            if package.is_locked(path):
                break                      # Word's: no wait will end it
            package._back_off(attempt, retries, delay)
    with tempfile.TemporaryDirectory(prefix="docxkit_hash_") as tmp:
        copy = Path(tmp) / path.name
        try:
            shutil.copyfile(path, copy)
        except OSError:
            pass
        else:
            return guard.sha256(copy)
    if package.is_locked(path):
        raise DocumentLocked(
            f"{path.name} is open in Word, which will not let it be "
            f"read. Close it and run this again — nothing has been "
            f"changed.") from None
    raise PackageError(
        f"cannot read {path.name} ({denied}). Close whatever holds it "
        f"and run this again — nothing has been changed.") from denied


def _readable_parts(path: Path) -> Parts:
    """`package.read_parts`, through a snapshot when Word holds `path`.

    The batch is read where `_readable_hash` hashed it: a proposal that
    hashes through a copy but cannot be read as one crashed `verdict`
    straight after the hash had passed.
    """
    from .. import package

    with package.readable(path) as (target, _copied):
        return package.read_parts(target)
