r"""Commands that go through Word, or through its render.

Split out of ``cli.py`` on 2026-12-20; import from :mod:`docxkit.cli`,
which re-exports every name here. These are the handlers behind
`cli._add_word_commands`: ``verify``, ``compare-probe``, ``pdf``,
``pages``, ``render-diff``, ``repack`` and ``fit``. :mod:`docxkit.word`
is imported inside each handler, as it was, so the CLI still starts
without pywin32.
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from ._cli_common import _package
from ._xml import Parts
from .errors import DocxKitError, PackageError


def cmd_verify(args: argparse.Namespace) -> int:
    """Does Word read this file back as written, or repair it on open?"""
    from .tracked import verify
    report = verify(args.docx)
    pkg, wrd = report["package"], report["word"]
    print(f"{Path(args.docx).name}")
    print(f"  package : {pkg['insertions']} ins / {pkg['deletions']} del / "
          f"{pkg['comments']} comments")
    print(f"  Word    : {wrd['revisions']} revisions / {wrd['comments']} "
          f"comments / {wrd['paragraphs']} paragraphs")
    if not report["comments_match"]:
        print("  VERDICT : MISMATCH - Word altered the file on open")
        return 1
    if pkg["comments"] == 0:
        # Word merges adjacent revisions, so its revision count legitimately
        # differs from the element count; comments are the one exact
        # cross-check, and with none there is nothing to compare.
        print("  VERDICT : opened without error (no comments to cross-check; "
              "revision counts differ legitimately - Word merges adjacent "
              "revisions)")
        return 0
    print("  VERDICT : clean - Word reads back every comment the package "
          "holds")
    return 0


def cmd_compare_probe(args: argparse.Namespace) -> int:
    """What Word's Compare makes of an edit — measured on COPIES.

    Three BACKLOG claims about Compare were settled on 2026-09-25, each by
    a throwaway script (copy, build with every gate off, read both views),
    and one of the three was false. This is that script: the two inputs
    are copied to a temporary directory, the redline is built there with
    the gates REPORTING rather than refusing, and nothing is written
    beside the inputs unless ``--keep`` names a file. Exit 1 when either
    view fails to reproduce its document.
    """
    import shutil
    import tempfile

    from . import tracked
    from ._report import Severity
    from ._xml import DOCUMENT
    from .package import read_parts
    from .revisions import revision_kinds
    with tempfile.TemporaryDirectory() as tmp:
        orig, clean = Path(tmp) / "original.docx", Path(tmp) / "clean.docx"
        out = Path(tmp) / "redline.docx"
        shutil.copyfile(args.original, orig)
        shutil.copyfile(args.clean, clean)
        report = tracked.build(
            orig, clean, out, None, author="compare-probe",
            policy=tracked.PROBE, moves=args.moves,
            resolve_math=not args.keep_math)
        kinds = revision_kinds(read_parts(out)[DOCUMENT].decode("utf-8"))
        if args.keep:
            shutil.copyfile(out, args.keep)
    print(f"{Path(args.original).name} -> {Path(args.clean).name}")
    print(f"  revisions: {report.revisions}  "
          f"{', '.join(f'{k} {n}' for k, n in sorted(kinds.items()))}")
    for note in (report.returned_spaces + report.restored_glyphs
                 + report.replanted_bookmarks):
        print(f"  repaired: {note}")
    for note in report.declined_glyphs:
        print(f"  NOT repaired: {note}")
    # Every WARNING, from the report's own table like the findings below.
    # When the R27 replant's note moved off `replanted_bookmarks` into
    # its own warning list (2026-12-15), the hand-picked line above
    # stopped printing it — the shape the next comment records.
    for finding in report.findings():
        if (finding.severity is Severity.WARNING
                and finding.code != "DECLINED_GLYPHS"):
            print(f"  warning: {finding}")
    # Every list the build would have refused on, from the report's own
    # table — picking five by hand here missed the lost anchor and the
    # orphaned note, and printed the success verdict over both.
    findings = [str(finding) for finding in report.blocking()]
    for line in findings:
        print(f"  {line}")
    if args.keep:
        print(f"  redline kept: {args.keep}")
    print("  VERDICT : " + ("both views reproduce their documents"
                            if not findings else
                            f"{len(findings)} finding(s)"))
    return 1 if findings else 0


def cmd_pdf(args: argparse.Namespace) -> int:
    """Render through Word, with the markup when the file has revisions.

    The library's `export_pdf` defaults to the content view for the
    equation check, and says markup is "not optional" for a redline —
    but this command had no way to ask for it, so a redline rendered
    from the CLI came out as 63 clean pages: no strikethrough, no change
    bars, nothing saying the markup was left out (FLOPsExport L3,
    2026-11-25). Unset, the view follows the PACKAGE: markup when it
    holds a revision, the content otherwise. Either way the line printed
    names the view, because the PDF itself cannot.
    """
    from .package import read_parts
    from .tracked import package_counts
    from .word import export_pdf
    first, last = args.pages or (None, None)
    pending = package_counts(read_parts(args.docx))["revisions"]
    markup = pending > 0 if args.markup is None else args.markup
    out = export_pdf(args.docx, args.out, first=first, last=last,
                     markup=markup)
    view = ("with revision markup" if markup else
            "content only, no markup" + (f" — the file holds {pending} "
                                         f"revision(s)" if pending else ""))
    print(f"wrote {out} ({out.stat().st_size} bytes), {view}")
    return 0


def cmd_repack(args: argparse.Namespace) -> int:
    """Which sheet is mostly empty, and what placement would fill it."""
    import shutil
    import tempfile
    from pathlib import Path as _Path

    from .package import is_locked, write_docx
    from .pages import page_texts
    from .repack import repack
    from .word import shared_session

    name = _Path(args.docx).name
    if is_locked(args.docx):
        # The one read-only command that does NOT fall back to a
        # snapshot: every number it prints is about the page layout, and
        # a report on sheets the author cannot see is worse than none.
        raise PackageError(
            f"{name} is open in Word. Close it and retry: `repack` measures "
            f"the layout, and a snapshot would describe sheets the author "
            f"cannot see")
    parts = _package(args.docx)
    labels = tuple(w.strip() for w in args.labels.split(",") if w.strip())
    staging = _Path(tempfile.mkdtemp(prefix="docxkit_repack_"))
    trials = [0]

    def render(trial: Parts) -> list[str]:
        # Each candidate is a DIFFERENT document, so the render has to go
        # through the trial's own bytes: `fit` renders the file on disk
        # because its parts never change, and that shortcut is wrong here.
        trials[0] += 1
        path = staging / f"trial{trials[0]}.docx"
        write_docx(path, trial)
        try:
            return page_texts(path)
        except DocxKitError:
            raise
        except Exception as exc:        # a COM error is not docxkit's
            raise DocxKitError(
                f"Word could not render {path.name}: {exc}") from exc

    try:
        # ONE Word for the whole search. A trial is a render, and each
        # render used to start and quit its own Word: nine cold starts
        # for one short sheet with the default eight candidates.
        with shared_session(doing=f"{name}: repack"):
            report = repack(parts, render=render, labels=labels,
                            threshold=args.threshold,
                            max_drift=args.max_drift,
                            max_candidates=args.max_candidates)
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    print(name)
    print("  " + report.format().replace("\n", "\n  "))
    best = report.best
    if best is not None:
        print(f"\n  Nothing was changed. The best of these moves {best.name} "
              f"to just after the paragraph\n  {best.after!r}. Apply it by "
              "hand — `placement.exhibit_block` is the span — and\n  "
              "re-render; the placement is an editorial call, so it is "
              "yours to make.")
    elif report.moves:
        print("\n  Nothing was changed, and none of these helps: the layout "
              "stays as it is.")
    return 0


def cmd_fit(args: argparse.Namespace) -> int:
    """Does every exhibit obey the house fit rule? --check to gate on it."""
    from .placement import audit

    render: Callable[[Parts], list[str]] | None = None
    if args.render:
        from .pages import page_texts

        def _render(_parts: Parts) -> list[str]:
            # The parts are the file's own; render the FILE, which is the
            # same document and one conversion cheaper. It must be the
            # sheets' TEXT: `audit` looks for each caption in it, and
            # `sheets` rows (number, orientation, corner) hold none.
            return page_texts(args.docx)

        render = _render

    report = audit(_package(args.docx, read_only=True), render=render)
    print(Path(args.docx).name)
    print("  " + report.format().replace("\n", "\n  "))
    if not args.check:
        return 0
    if not report.ok:
        print("\n  The rule is `placement.keep_together` / `tables.house`, "
              "and nothing\n  audited for its ABSENCE until now: a house "
              "rule enforceable only by\n  remembering to run a writer is "
              "one that decays. Aging_Well's Table 1\n  was hand-typed and "
              "dropped in whole, so no build ever styled it.")
    return 2 if not report.ok else 0


def cmd_render_diff(args: argparse.Namespace) -> int:
    """Two renders page by page; exit 0 only when every sheet matches.

    The rebuild that should change nothing: `compare` can be clean while
    a property it does not read moves a page (bih, 2026-11-09).
    """
    from .pages import compare_renders, render_diff
    if args.pdfs:
        diff = compare_renders(args.a, args.b, dpi=args.dpi, out=args.out)
    else:
        diff = render_diff(args.a, args.b, dpi=args.dpi, out=args.out)
    print(diff.format())
    return 0 if diff.same else 1


def cmd_pages(args: argparse.Namespace) -> int:
    """The page COUNT, or -- with --check -- what the render looks like."""
    expect = getattr(args, "expect_sheets", None)
    # A sheet count to hold the render to IS a check. Without --check the
    # command printed the page count and returned before reading it, so
    # `pages PAPER --expect-sheets 34` passed whatever the render (code
    # review, 2026-09-13).
    check = args.check or expect is not None
    kind = Path(args.docx).suffix.lower()
    if kind == ".pdf":
        return _pages_of_pdf(args, check=check, expect=expect)
    if kind not in _WORD_SUFFIXES + _LEGACY_SUFFIXES:
        raise PackageError(
            f"pages renders a Word document (.docx, .docm, .dotx, .dotm, "
            f".doc, .dot, .rtf) or reads a PDF; {args.docx} is neither. "
            f"Word would CONVERT it first, and the sheets would be the "
            f"conversion's.")
    if not (check or args.sheets):
        from .word import page_count
        print(page_count(args.docx))
        return 0

    from .pages import caption_problems, problems, sheets_and_texts
    # ONE render for both: the rows say what each sheet looks like and the
    # texts say where each caption landed, and Word takes seconds a paper.
    rows, texts = sheets_and_texts(args.docx, keep_pdf=args.keep_pdf)
    print(f"{len(rows)} sheet(s)")
    for row in rows:
        print(f"  {row}")
    corner = getattr(args, "corner", "lower right")
    found = problems(rows, corner=None if corner == "any" else corner,
                     expect_sheets=expect)
    # Through `_package`, read-only. This was a bare `read_parts` on the
    # live path — the one package read in the CLI that never went near
    # `_package` at all — so it refused the moment Word held the file,
    # AFTER the render had been paid for and the sheet table printed,
    # and the verdict a caller gates on was lost to a check that only
    # reads (S4, 2026-09-16). Word renders a document it already has
    # open; nothing on this path writes.
    if kind in _LEGACY_SUFFIXES:
        print("  (captions not checked: they are read from the package, "
              "and a .doc or .rtf is not one)")
    else:
        found += caption_problems(_package(args.docx, read_only=True),
                                  rows, texts)
    for note in found:
        print(f"  ** {note}")
    if not check:
        return 0
    if found:
        print("\nPagination cannot be inferred from the markup: two "
              "plausible causes for a blank page were derived from the "
              "XML on Parental_style and BOTH were falsified by "
              "re-rendering. Fix, then re-run this.")
    return 2 if found else 0


#: What `pages` hands to Word. Anything else Word CONVERTS before it lays
#: it out — a PDF through its PDF Reflow — and the sheets are then the
#: conversion's, not the paper's.
_WORD_SUFFIXES = (".docx", ".docm", ".dotx", ".dotm")


#: Word lays these out natively too — they rendered before the refusal
#: above existed — but they are not packages, so the caption check,
#: which reads the package, cannot run on them (review, 2026-12-08).
_LEGACY_SUFFIXES = (".doc", ".dot", ".rtf")


def _pages_of_pdf(args: argparse.Namespace, *, check: bool,
                  expect: int | None) -> int:
    """`pages` on a PDF: its own sheets, read by PyMuPDF, no Word.

    It went to Word until 2026-12-07, which opened the PDF through its
    Reflow conversion: the first run printed 49 rows that were the
    conversion's sheets and not the paper's, the second sat on a
    `WINWORD.EXE /Automation` for more than two minutes until it was
    killed by hand, and nothing said the input was the wrong kind
    (Month_of_birth). Every sheet check reads the render; only the
    caption check needs the document, so that one is said to be skipped.
    """
    from .pages import problems, read_pdf
    if getattr(args, "keep_pdf", None):
        print(f"  (--keep-pdf ignored: {args.docx} is the PDF already)")
    rows = read_pdf(args.docx)
    if not (check or args.sheets):
        print(len(rows))
        return 0
    print(f"{len(rows)} sheet(s)")
    for row in rows:
        print(f"  {row}")
    corner = getattr(args, "corner", "lower right")
    found = problems(rows, corner=None if corner == "any" else corner,
                     expect_sheets=expect)
    for note in found:
        print(f"  ** {note}")
    print("  (captions not checked: that needs the .docx the PDF was "
          "rendered from)")
    if not check:
        return 0
    return 2 if found else 0
