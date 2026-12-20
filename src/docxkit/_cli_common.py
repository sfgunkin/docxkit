r"""How a command reads a manuscript, and how it saves one.

Split out of ``cli.py`` on 2026-12-20; import from :mod:`docxkit.cli`,
which re-exports every name here. :func:`_package` is the one read —
live for a command that goes on to write, a snapshot when Word holds
the file and the command only reports — and :func:`_save` is the one
save, printed. Every other ``_cli_*`` half imports from this one, and
this one imports none of them.
"""
from __future__ import annotations

import os
from pathlib import Path

from ._xml import DOCUMENT, Parts
from .errors import PackageError

_SNAPSHOT_NOTE = (
    "  read from a SNAPSHOT: the author has the file open in Word, so this\n"
    "  describes the moment the copy was taken, not whatever they have "
    "typed since.")


def _package(path: str, *, read_only: bool = False) -> Parts:
    """Every part of a manuscript, or a refusal a reader can act on.

    `read_parts` already turns a missing file or a non-zip into a
    `PackageError` that ``main`` prints as one line — but `inspect`,
    `text` and `figures` opened the zip themselves and handed back a raw
    `BadZipFile` traceback instead. A zip that is not a Word document
    reached even further, dying on a `KeyError` naming a part the user
    never mentioned.

    **`read_only=True` reads a SNAPSHOT when Word holds the file**, and
    says so. The precedent is `revision status` and `ingest`, which
    learned this on 2026-08-21 — and the fix stopped at those two, so
    `citations`, `refstyle`, `crossrefs`, `math --check`,
    `footnotes --check` and `lint` all still exited 1 with "close it and
    retry". The author having the manuscript open is not an edge case,
    it is the NORMAL state during adjudication, which is exactly when
    someone wants to know whether a citation still resolves. A
    `[verify]` list that can only run when nobody is working on the
    paper is a list that gets run less.

    Not the default, and deliberately: a command that goes on to WRITE
    must read the live file, or it would compute its edit from one
    generation and save it over another.

    **The banner is printed LAST, and that order is the rule.** It is a
    promise that a result follows, so a run that cannot produce one must
    not carry it: `citations` printed the lock refusal AND the banner
    (Aging_Well, 2026-08-28) and its output then had the shape of every
    other gate's — a banner and no findings, which is what a clean run
    also looks like. A caller reading the tail of a six-gate sweep could
    not tell "clean" from "did not run" without counting lines. Once
    this returns, the manuscript is in memory and no lock downstream can
    refuse anything; what a command must not do is print the banner and
    then read the PATH again, which is exactly what `citations` did.
    """
    from .package import read_parts, readable
    copied = False
    if read_only:
        with readable(path) as (target, copied):
            parts = read_parts(target)
    else:
        parts = read_parts(path)
    if DOCUMENT not in parts:
        raise PackageError(
            f"{Path(path).name} is a zip, but not a Word document: "
            f"it has no {DOCUMENT}")
    if copied:
        print(_SNAPSHOT_NOTE)
    return parts


def _prior_generations(path: str) -> Path | None:
    """Where this paper keeps prior generations, or None for beside it.

    Beside the manuscript is right for a file the author keeps in a
    folder of their own. It is wrong in a revision-protocol folder,
    whose first rule is ONE file: `working.docx` never changes name,
    round names live in git tags and `export/`, and `build/rescue/` is
    where earlier generations go. `docxkit smarten working.docx --write`
    dropped `working_pre_smarten1.docx` beside it (Aging_Well,
    2026-08-29) — exactly the second .docx that rule exists to prevent,
    one keystroke from being the file the author opens next. It was
    moved by hand, which is a workaround and not a resolution.

    Resolved from ``paper.toml``, the way `revision status` finds its
    own paths, and only for the file that config NAMES as the working
    manuscript: a build artifact or an export that happens to sit under
    the same project keeps its backup beside itself.
    """
    from .revision import ProtocolError, load_paper
    target = Path(path).resolve()
    try:
        paper = load_paper(target.parent)
    except (ProtocolError, OSError, ValueError):
        return None           # no protocol here, or an unreadable config
    return paper.rescue_dir if paper.working.resolve() == target else None


def _save(path: str, parts: Parts, tag: str, *,
          allow_existing: bool = False) -> bool:
    """THE save path, printed: :func:`docxkit.save.save` does the work.

    Every mutating command lands here, because the three that did not
    each guaranteed something different and a document accepted by one
    was refused by another:

    * ``link`` and ``authors`` linted but skipped ``preserve_space``, so
      a PRE-EXISTING fragile edge space — nothing to do with the edit
      being made — failed their lint and blocked the write. That is what
      the step exists to prevent, found by smartening le14, whose
      references carried four;
    * ``tasks --done`` wrote with NEITHER, which is the gap P0-5 closed
      for ``link`` and did not notice here. Lint is the only thing that
      catches spliced markup Word will not open, offline.

    The policy moved into the library on 2026-09-29, so the papers'
    `edit_in_place` saves the same way; what stays here is the printing
    and where the backup goes (:func:`_prior_generations`). Returns False
    when the lint refused, in which case nothing was written and the
    previous file stands. `allow_existing` is ``--allow-existing-lint``.
    """
    from .save import save
    report = save(path, parts, backup_tag=tag,
                  backup_into=_prior_generations(path),
                  allow_existing_lint=allow_existing)
    if report.protected:
        print(f"  protected {report.protected} edge-whitespace run(s) "
              f"(preserve_space)")
    # The refusal audit of 2026-09-18: a refusal printed one line under
    # the command's report of its own work reads as the edit having
    # broken the file. It usually has not, so each finding says whose it
    # is.
    for problem in report.fresh:
        print(f"  - {problem}")
    for problem in report.existing:
        print(f"  - {problem}   (already in the file)")
    if not report.written:
        print(report.refusal(flag="--allow-existing-lint"))
        return False
    if report.existing:
        print(f"  {len(report.existing)} finding(s) above were already in "
              f"{Path(path).name} and are left as they are "
              f"(--allow-existing-lint)")
    assert report.backup is not None       # a tag always asks for one
    # Relative to the manuscript, because that is what makes the
    # DIFFERENCE legible: a bare name reads as "beside your file"
    # wherever it actually went.
    kept = os.path.relpath(report.backup, Path(path).resolve().parent)
    print(f"  written; previous version kept at {kept}")
    return True


def _write_document(path: str, parts: Parts, doc_xml: str,
                    tag: str, *, allow_existing: bool = False) -> bool:
    """:func:`_save`, for a command holding an edited ``document.xml``."""
    parts[DOCUMENT] = doc_xml.encode("utf-8")
    return _save(path, parts, tag, allow_existing=allow_existing)
