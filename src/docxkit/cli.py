r"""``docxkit`` command line — the one-off jobs, without a throwaway script.

    docxkit compare BUILT.docx EDITED.docx [--expect-clean] [--json R.json]
    docxkit citations PAPER.docx
    docxkit link PAPER.docx [--write] [--only NAME,...] [--alias "A=B"]
    docxkit linkfix PAPER.docx
    docxkit refstyle PAPER.docx [--chicago] [--json R.json]
    docxkit crossrefs PAPER.docx [--write] [--audit]
    docxkit authors PAPER.docx [--set NAME] [--only A,B] [--write]
    docxkit inspect PAPER.docx [--comments] [--revisions] [--furniture]
    docxkit locate PAPER.docx ANCHOR... | --revisions
    docxkit api [TOPIC] [--signatures]   # the public surface by subject
    docxkit sites PAPER.docx "sig" [--part body|footnotes]
    docxkit snapshot PAPER.docx [STEM] [--accepted] [--insertions 31,98]
    docxkit anchors PAPER.docx [SPEC] [--anchor SCOPE=TEXT] [--json R.json]
    docxkit text PAPER.docx [--tracked final|original] [--md]
    docxkit count PAPER.docx [--exclude references,tables] [--limit N]
    docxkit tasks PAPER.docx [--all] [--check] [--done ID,ID]
    docxkit figures PAPER.docx [--check]
    docxkit footnotes PAPER.docx [--check]
    docxkit smarten PAPER.docx [--write]
    docxkit house PAPER.docx [--write]
    docxkit lint PAPER.docx
    docxkit probe PAPER.docx [ANCHOR...]
    docxkit math PAPER.docx [--check]
    docxkit verify PAPER.docx
    docxkit compare-probe ORIG.docx CLEAN.docx [--moves] [--keep-math]
    docxkit pdf PAPER.docx OUT.pdf [--pages 1-3]
    docxkit fit PAPER.docx [--render] [--check]
    docxkit repack PAPER.docx [--threshold 0.6] [--max-drift 1]
    docxkit sections PAPER.docx
    docxkit pages PAPER.docx [--sheets] [--check] [--expect-sheets N]
    docxkit render-diff A.docx B.docx [--dpi 60] [--out DIR] [--pdfs]

and the single-file revision protocol, which finds its own paths in
``revision/paper.toml`` and so takes almost no arguments::

    docxkit revision status [--all] [--scan FOLDER]
    docxkit revision doctor
    docxkit revision ingest [--check] [--json R.json]
    docxkit revision build REVISED.docx [--out PATH] [--keep-math] [--no-moves]
    docxkit revision validate [BATCH.docx] [--no-word] [--render ANCHOR...]
    docxkit revision ship REVISED.docx   # both, one Word session
    docxkit revision promote [BATCH.docx]
    docxkit revision restamp [BATCH.docx] --why TEXT   # a tool changed it
    docxkit revision withdraw --why TEXT   # a proposal nobody has opened
    docxkit revision baseline [--force] [--accept-loss A,... ]...
    docxkit revision rescues [--prune KEEP]
    docxkit revision redlines
    docxkit revision init PAPER.docx [--root DIR] [--name NAME] [--working P]
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

# The command HANDLERS live in six private halves since 2026-12-20, cut
# along the groups `build_parser` already had; this module keeps the
# parser, `main`, and every name it defined, re-exported below with the
# `x as x` signal. The halves, bottom first (FACADE_HALVES in
# tests/test_layering.py): `_cli_common` (the one read and the one
# save), then `_cli_audit`, `_cli_reading`, `_cli_typesetting`,
# `_cli_word` and `_cli_revision`, which import `_cli_common` and not
# each other.
#
# Three handlers STAYED, by the rule `tracked.py` was split under: the
# suite rebinds a name on THIS module and the handler reads it from its
# own globals at call time, so moving the handler would have moved the
# seam with it. `cmd_house` (a test rebinds `cli._save`), `cmd_locate`
# with its helpers (`cli._package`, read by `_bookmarks_in`) and
# `cmd_revision_ship` (`cli.cmd_revision_build`). A name rebound on
# this module reaches the parser and those three, and nothing in a half.
from ._cli_audit import _aliases as _aliases
from ._cli_audit import _ignore as _ignore
from ._cli_audit import cmd_citations as cmd_citations
from ._cli_audit import cmd_compare as cmd_compare
from ._cli_audit import cmd_crossrefs as cmd_crossrefs
from ._cli_audit import cmd_link as cmd_link
from ._cli_audit import cmd_linkfix as cmd_linkfix
from ._cli_audit import cmd_refstyle as cmd_refstyle
from ._cli_audit import cmd_sections as cmd_sections
from ._cli_common import _SNAPSHOT_NOTE as _SNAPSHOT_NOTE
from ._cli_common import _package as _package
from ._cli_common import _prior_generations as _prior_generations
from ._cli_common import _save as _save
from ._cli_common import _write_document as _write_document
from ._cli_reading import _FURNITURE_OFF as _FURNITURE_OFF
from ._cli_reading import _print_furniture as _print_furniture
from ._cli_reading import _public_surface as _public_surface
from ._cli_reading import cmd_anchors as cmd_anchors
from ._cli_reading import cmd_api as cmd_api
from ._cli_reading import cmd_count as cmd_count
from ._cli_reading import cmd_inspect as cmd_inspect
from ._cli_reading import cmd_probe as cmd_probe
from ._cli_reading import cmd_sites as cmd_sites
from ._cli_reading import cmd_snapshot as cmd_snapshot
from ._cli_reading import cmd_tasks as cmd_tasks
from ._cli_reading import cmd_text as cmd_text
from ._cli_revision import _LOST_CUT as _LOST_CUT
from ._cli_revision import _LOST_EATEN as _LOST_EATEN
from ._cli_revision import _loss_tokens as _loss_tokens
from ._cli_revision import _paper as _paper
from ._cli_revision import _paper_gates as _paper_gates
from ._cli_revision import _render as _render
from ._cli_revision import _say_deleted as _say_deleted
from ._cli_revision import _say_footnotes as _say_footnotes
from ._cli_revision import _say_glyphs as _say_glyphs
from ._cli_revision import _say_lost as _say_lost
from ._cli_revision import _say_structure as _say_structure
from ._cli_revision import _show_state as _show_state
from ._cli_revision import _skipped_gates as _skipped_gates
from ._cli_revision import _summarize as _summarize
from ._cli_revision import _survey_row as _survey_row
from ._cli_revision import cmd_revision_baseline as cmd_revision_baseline
from ._cli_revision import cmd_revision_build as cmd_revision_build
from ._cli_revision import cmd_revision_doctor as cmd_revision_doctor
from ._cli_revision import cmd_revision_ingest as cmd_revision_ingest
from ._cli_revision import cmd_revision_init as cmd_revision_init
from ._cli_revision import cmd_revision_promote as cmd_revision_promote
from ._cli_revision import cmd_revision_redlines as cmd_revision_redlines
from ._cli_revision import cmd_revision_rescues as cmd_revision_rescues
from ._cli_revision import cmd_revision_restamp as cmd_revision_restamp
from ._cli_revision import cmd_revision_status as cmd_revision_status
from ._cli_revision import cmd_revision_survey as cmd_revision_survey
from ._cli_revision import cmd_revision_validate as cmd_revision_validate
from ._cli_revision import cmd_revision_withdraw as cmd_revision_withdraw
from ._cli_typesetting import _raised_prose as _raised_prose
from ._cli_typesetting import cmd_authors as cmd_authors
from ._cli_typesetting import cmd_figures as cmd_figures
from ._cli_typesetting import cmd_footnotes as cmd_footnotes
from ._cli_typesetting import cmd_lint as cmd_lint
from ._cli_typesetting import cmd_math as cmd_math
from ._cli_typesetting import cmd_smarten as cmd_smarten
from ._cli_word import _LEGACY_SUFFIXES as _LEGACY_SUFFIXES
from ._cli_word import _WORD_SUFFIXES as _WORD_SUFFIXES
from ._cli_word import _pages_of_pdf as _pages_of_pdf
from ._cli_word import cmd_compare_probe as cmd_compare_probe
from ._cli_word import cmd_fit as cmd_fit
from ._cli_word import cmd_pages as cmd_pages
from ._cli_word import cmd_pdf as cmd_pdf
from ._cli_word import cmd_render_diff as cmd_render_diff
from ._cli_word import cmd_repack as cmd_repack
from ._cli_word import cmd_verify as cmd_verify
from .console import utf8_console, write_json
from .errors import (
    DocxKitError,
    ExitCode,
    HandbackLoss,
    PackageError,
    ProtocolError,
)

# --- argument types -------------------------------------------------
#
# Checked HERE rather than in the command, because argparse turns an
# ArgumentTypeError into "docxkit pdf: error: argument --pages: ..." and
# exit 2, where the command turned the same mistake into a traceback with
# the user's typo nowhere in it.

def _page_range(text: str) -> tuple[int, int]:
    """``A`` or ``A-B`` — one-based, inclusive, and ordered."""
    a, sep, b = text.partition("-")
    if sep and not b.strip():
        raise argparse.ArgumentTypeError(
            f"{text!r}: a range needs a last page, e.g. 1-3 (there is no "
            f"'to the end' form; pass the page count)")
    try:
        first = int(a)
        last = int(b) if sep else first
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r}: expected a page or a range, e.g. 3 or 1-3") from None
    if first < 1:
        raise argparse.ArgumentTypeError(
            f"{text!r}: pages are numbered from 1")
    if last < first:
        raise argparse.ArgumentTypeError(
            f"{text!r}: the range ends before it begins")
    return first, last


def _word_limit(text: str) -> int:
    """A journal's word cap: a whole, non-negative number."""
    try:
        n = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r}: expected a number of words") from None
    if n < 0:
        raise argparse.ArgumentTypeError(
            f"{text}: a word limit cannot be negative")
    return n


_LocateRows = tuple[list[dict[str, object]], list[str], list[str]]


def _revision_rows(doc: object, limit: int | None) -> _LocateRows:
    """(json rows, report lines, misses) for every tracked revision."""
    from .word import revision_locations
    rows: list[dict[str, object]] = []
    lines = []
    for rev in revision_locations(doc, limit=limit):
        rows.append(rev._asdict())
        text = " ".join(rev.text.split())[:60]
        lines.append(f"  {rev.number:>4}  p.{rev.page:>4}  l.{rev.line:>3}  "
                     f"[{rev.kind}] {text}")
    return rows, lines, []


def _anchor_rows(doc: object, anchors: list[str], ordered: bool
                 ) -> _LocateRows:
    """(json rows, report lines, misses) for the anchors the user gave."""
    from .word import locate_in
    located = locate_in(doc, anchors, ordered=ordered, strict=False)
    rows: list[dict[str, object]] = []
    lines = []
    for loc in located:
        rows.append(loc._asdict())
        note = "  (repeats)" if loc.repeats else ""
        lines.append(f"  p.{loc.page:>4}  l.{loc.line:>3}  "
                     f"{' '.join(loc.anchor.split())[:60]}{note}")
    hit = {loc.anchor for loc in located}
    return rows, lines, [a for a in anchors if a not in hit]


def _bookmarks_in(path: str) -> frozenset[str]:
    """Every bookmark name in the package, for telling a reader that the
    "phrase" they asked for is one.

    Read-only, and NON-FATAL, because this is an EMBELLISHMENT on a
    report that has already been computed. `locate` asks Word for the
    layout — which works on a file Word has open — prints the page
    count, and only then comes here to explain a miss. Opened for
    writing, as the `read_only` default does, this refused the moment
    Word held the file and took the whole report down with it:

        paper.docx  (12 pages)
        docxkit: paper.docx is locked (open in Word). Close it and retry.

    and no NOT FOUND lines, no `--json`, for a hint on a question that
    never needed the file writable (S4, 2026-09-16).

    So both halves. The snapshot is what keeps the hint working in the
    case it was WRITTEN for — a bookmark a hand-back had lost, asked
    for while the paper is open — and the refusal is swallowed so that
    whatever else stops this read (a zip that is not a manuscript, a
    file that has since moved) costs the reader a parenthesis rather
    than the answer. `DocxKitError` and not `Exception`: a hint may go
    missing quietly, a bug in the toolkit may not.
    """
    from ._xml import BOOKMARK_NAME_RE
    from .package import text_parts
    try:
        parts = _package(path, read_only=True)
    except DocxKitError:
        return frozenset()
    return frozenset(name for _part, xml in text_parts(parts)
                     for name in BOOKMARK_NAME_RE.findall(xml))


def cmd_locate(args: argparse.Namespace) -> int:
    """Which page (and line) does this text land on, once Word lays it out?"""
    from .word import WD_STATISTIC_PAGES, open_doc, session

    phrases = list(args.phrase)
    if args.phrases_from:
        phrases += [ln.strip() for ln
                    in Path(args.phrases_from).read_text(
                        encoding="utf-8").splitlines() if ln.strip()]
    if not phrases and not args.revisions:
        print("docxkit locate: give a phrase, --phrases-from or --revisions")
        return 2

    # One session for both the lookups and the page total, so the file is
    # opened once rather than once per question.
    with session() as word, open_doc(word, args.docx) as doc:
        rows, lines, missing = (
            _revision_rows(doc, args.limit) if args.revisions
            else _anchor_rows(doc, phrases, args.ordered))
        pages = int(doc.ComputeStatistics(WD_STATISTIC_PAGES))

    print(f"{Path(args.docx).name}  ({pages} pages)")
    for line in lines:
        print(line)
    # A phrase that is really a BOOKMARK name is the miss worth
    # explaining: this command searches the laid-out words, and
    # `docxkit locate prev.docx cite_kakwani_1977` answered NOT FOUND,
    # confidently, for a bookmark that is in the file (2026-08-21).
    marks = _bookmarks_in(args.docx) if missing else frozenset()
    for phrase in missing:
        print(f"  NOT FOUND  {phrase[:60]!r}"
              + (" — that is a BOOKMARK name, not words on the page; this "
                 "searches the laid-out text (try `docxkit citations` or "
                 "`docxkit probe`)" if phrase in marks else ""))
    if args.json:
        write_json(args.json, rows)
    return 1 if missing else 0


def _insertions(text: str) -> list[int]:
    """``31,98`` -> [31, 98]: baseline paragraphs a batch inserted after."""
    try:
        got = [int(n) for n in text.split(",")]
    except ValueError:
        why = f"{text!r}: baseline paragraph numbers, comma-separated — 31,98"
        raise argparse.ArgumentTypeError(why) from None
    if any(n < 0 for n in got):
        raise argparse.ArgumentTypeError(
            f"{text!r}: a paragraph is inserted after ¶0 or a later one")
    return got


def _anchor_arg(text: str) -> object:
    """``[kind@]scope=anchor``, refused by the PARSER if it cannot be read."""
    from .snapshot import parse_anchor
    try:
        return parse_anchor(text)
    except DocxKitError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def _writes_the_file(p: argparse.ArgumentParser) -> None:
    """The escape every command on the shared write path offers.

    One helper rather than six copies, for the reason `_save` itself is
    one function: a route out that only five of them had would be a
    route that depends on which command the author reached for.
    """
    p.add_argument("--allow-existing-lint", action="store_true",
                   help="write even though the file ALREADY carried lint "
                        "findings: this edit did not cause them and no "
                        "docxkit verb repairs them. A finding the edit "
                        "INTRODUCES is still refused")


def cmd_house(args: argparse.Namespace) -> int:
    """The house typography: audit, and set it with --write.

    Exits 1 while the audit finds anything, so a paper's gate chain can
    run it, and 2 when there is nothing to read — no caption, note or
    numbered equation — because a clean audit of nothing and a clean
    audit of a paper must not look alike. `--write` applies the rules
    first and audits what it wrote.
    """
    from .house import apply, audit, scope

    parts = _package(args.docx, read_only=not args.write)
    print(Path(args.docx).name)
    read = scope(parts)
    print(f"  read {read.captions} caption(s), {read.notes} note(s), "
          f"{read.numbered_equations} numbered equation(s)")
    if read.empty:
        # its own code: "0 findings" over nothing and over a whole paper
        # must not print the same line, or exit the same way
        print("  NOTHING to check — no caption, note or numbered equation "
              "in the body; is this the paper?")
        return 2
    if args.write:
        report = apply(parts)
        print("  " + report.format())
    findings = audit(parts)
    for finding in findings:
        print(f"  ! {finding}")
    print(f"  {len(findings)} finding(s)")
    if args.write and not _save(args.docx, parts, "pre_house",
                                allow_existing=args.allow_existing_lint):
        return 1
    return 1 if findings else 0


def cmd_revision_ship(args: argparse.Namespace) -> int:
    """`build` then `validate`, in ONE process and ONE Word session.

    The two steps run back to back on every batch, in that order, and
    each was paying its own Word cold start: 13.5 s + 38.9 s on a
    one-edit AFI batch, about 52 s of 95. Nothing about them changes
    here — the same two commands, the same output, the same exit
    codes — except that the second finds Word already open.

    Stops on a failed build rather than validating whatever the previous
    batch left in `build/batch.docx`, which is the file `validate`
    defaults to and the reason this is one command and not a shell `&&`.
    """
    from .word import shared_session
    paper = _paper(args)
    # The block that OPENS the instance owns the ceiling — the deadlines
    # `build` and `validate` would each set are nested requests here and
    # ignored, so it is passed once, over both.
    with shared_session(deadline=paper.word_deadline or None,
                        doing=f"{paper.name}: build and validate"):
        if (code := cmd_revision_build(args)) != 0:
            # Third abort path, and the reason `_skipped_gates` is
            # called from each return rather than from one exit: every
            # new one has to remember. `ship` takes --run-gates too.
            return _skipped_gates(args, code)
        print()
        args.batch = str(Path(args.out) if args.out else _paper(args).batch)
        args.baseline = None
        return cmd_revision_validate(args)


def _seconds(text: str) -> float:
    """A positive timeout. 0 is refused rather than taken literally.

    Under the near-universal convention that 0 means "no timeout", a
    caller typing `--gate-timeout 0` got the opposite: `subprocess`
    raises `TimeoutExpired` immediately, so every gate reported
    `[TIMED OUT] 0.0s` without running and a clean manuscript exited 5.
    """
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{text!r}: expected a number of seconds") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(
            f"{text}: a gate timeout must be positive. There is no "
            f"'no timeout' setting — a gate that cannot be bounded can "
            f"stop a hand-back, which is what the bound is for.")
    return value


def _build_args(parser: argparse.ArgumentParser) -> None:
    """Every argument the BUILD half takes, declared once.

    `ship` runs `build` and then `validate`, and `cmd_revision_ship`
    delegates to `cmd_revision_build`, which reads `args.<flag>` — so a
    flag added to one parser and not the other is not a gap, it is an
    `AttributeError` on every ship. That is exactly what
    `--allow-stale-baseline` did the day it was added: four tests, and
    it would have been every real run.

    The two parsers were one parser written twice. This is the same
    "walk the change to every reader of the fact" lesson the backlog
    records five instances of — except here the walk can be deleted
    instead of remembered.
    """
    parser.add_argument("revised", help="the edited CLEAN copy of prev.docx")
    parser.add_argument("--out", metavar="PATH",
                        help="default: revision/build/batch.docx")
    parser.add_argument("--allow-math-resolve", action="store_true",
                        help="ship equations Word baked in unreviewable "
                             "(they almost never are meant to be)")
    parser.add_argument("--allow-stale-baseline", action="store_true",
                        help="build even though prev.docx is no longer what "
                             "the manuscript grew out of (the redline would "
                             "show the author's own edits as proposals)")
    # The other answer to the math refusal, and the better one: keep the
    # equation revisions TRACKED instead of accepting them. Measured on
    # LI7 (2026-08-15) — the Flat OPC route serialized 1870 revisions
    # with the math kept, reject-all included.
    parser.add_argument("--keep-math", action="store_true",
                        help="leave equation revisions TRACKED rather than "
                             "accepting them (try this before "
                             "--allow-math-resolve)")
    # Word's move detection is a heuristic, and a wrong one truncates
    # the paragraph it scored as moved — measured on Aging_Well, where
    # the accepted view lost a clause, a link and the sentence after it,
    # and the same pair with moves off reproduced it exactly. Until this
    # flag existed a round that MOVED a passage could not be built
    # through the CLI at all: the accept gate refused it, correctly, and
    # the only switch on offer turned the gate off.
    parser.add_argument("--no-moves", action="store_true",
                        help="compare without Word's move detection (a "
                             "longer redline, and the answer when a round "
                             "that RELOCATES text fails the accept gate)")
    parser.add_argument("--allow-pending-baseline", action="store_true",
                        help="absorb the baseline's pending revisions "
                             "deliberately")
    # Its own switch rather than a widening of the one above: the two
    # states want opposite advice, and a flag that turned off both would
    # be reached for over the commoner one and silence the rarer.
    parser.add_argument("--allow-pending-working", action="store_true",
                        help="build over a promoted batch the author has "
                             "not adjudicated (their open verdict is "
                             "decided for them either way)")
    # The staleness refusal has named this flag since it was written,
    # and `build --help` did not list it: the one way out the reader was
    # told about was `error: unrecognized arguments: --force`. The backup
    # is taken either way, so the previous batch survives.
    parser.add_argument("--force", action="store_true",
                        help="rebuild over a batch.docx that was edited "
                             "since docxkit wrote it (a backup is taken "
                             "first)")


#: What `add_subparsers` returns. argparse names no public type for it,
#: and every group below adds its commands to it.
type _Commands = argparse._SubParsersAction[argparse.ArgumentParser]


def _add_audit_commands(sub: _Commands) -> None:
    """The diff, and the audits of a paper's apparatus: citations and their
    links, the reference format, exhibit cross-references, section numbers."""
    p = sub.add_parser("compare", help="multi-layer diff of two .docx")
    p.add_argument("built")
    p.add_argument("edited")
    p.add_argument("--json", metavar="PATH")
    p.add_argument("--expect-clean", action="store_true")
    p.set_defaults(fn=cmd_compare)

    p = sub.add_parser("citations", help="citation / reference link audit")
    p.add_argument("docx")
    p.add_argument("--ignore", metavar="WORD,...", default="",
                   help="capitalised words this paper's prose puts before "
                        '"and" — "<Word> and <Source> (Year)" reads as a '
                        "two-author citation, and an UNLINKED manuscript "
                        "has no apparatus to settle it with")
    p.add_argument("--later-mentions", action="store_true",
                   help="also report every LATER mention of a linked work "
                        "that is plain text (house style differs by paper, "
                        "so it is off by default; the mention count prints "
                        "either way)")
    p.set_defaults(fn=cmd_citations)

    p = sub.add_parser(
        "link",
        help="build citation<->entry links document-wide (dry by default)")
    p.add_argument("docx")
    p.add_argument("--write", action="store_true")
    p.add_argument("--alias", action="append", metavar="CITED=FILED",
                   help='e.g. --alias "WHO=World Health Organization"')
    p.add_argument("--only", metavar="NAME,...", default="",
                   help="wire these works only — key, surname or bookmark "
                        "name. A repair is usually six citations, not a "
                        "document")
    p.add_argument("--all", action="store_true",
                   help="link EVERY later mention too (forward links, "
                        "`citations.link_rest`), not only each work's "
                        "first; whether later mentions link is the "
                        "paper's house style")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_link)

    p = sub.add_parser(
        "linkfix",
        help="classify link-audit findings into a proposed repair plan")
    p.add_argument("docx")
    p.set_defaults(fn=cmd_linkfix)

    p = sub.add_parser(
        "refstyle",
        help="citation / reference FORMAT audit (house author-date style)")
    p.add_argument("docx")
    p.add_argument("--chicago", action="store_true",
                   help="AFI's variant: full names, bare year, "
                        "et al. from 4 authors")
    p.add_argument("--fix", action="store_true",
                   help="write the mechanical fixes: punctuation and "
                        "glyphs in the entries (never a name), the list "
                        "alphabetised, and the house layout — new page, "
                        '0.5" hanging indent, 4 pt after '
                        "(a backup is taken first)")
    p.add_argument("--json", metavar="PATH")
    p.add_argument("--alias", action="append", metavar="CITED=FILED",
                   help='e.g. --alias "WHO=World Health Organization" — '
                        "without it the acronym in the prose and the full "
                        "name in the list read as two different works")
    p.add_argument("--ignore", metavar="WORD,...", default="",
                   help="capitalised words this paper's prose puts before "
                        '"and" — "<Word> and <Source> (Year)" reads as a '
                        "two-author citation, and an UNLINKED manuscript "
                        "has no apparatus to settle it with")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_refstyle)

    p = sub.add_parser(
        "crossrefs",
        help="link figures/tables to their first mention (and back)")
    p.add_argument("docx")
    p.add_argument("--write", action="store_true",
                   help="save the result; without it this is a dry run")
    p.add_argument("--audit", action="store_true",
                   help="report the current state and change nothing")
    p.add_argument("--labels", metavar="WORD,...", default="",
                   help="what THIS paper calls its exhibits — "
                        "\"Figure,Table,Box\". Default: "
                        "Figure,Table and the Russian pair")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_crossrefs)

    p = sub.add_parser(
        "sections",
        help="the section numbering, and every mention of it: headings "
             "run 1..N, every 'Section N' resolves (exit 1 on a breach)")
    p.add_argument("docx")
    p.set_defaults(fn=cmd_sections)


def _add_reading_commands(sub: _Commands) -> None:
    """Reading a manuscript without changing it: its structure, where a
    phrase is, snapshots and anchors, the API by subject, text, tasks,
    word counts, the probe."""
    p = sub.add_parser("inspect", help="structural summary")
    p.add_argument("docx")
    p.add_argument("--comments", action="store_true")
    p.add_argument("--revisions", action="store_true")
    p.add_argument("--furniture", action="store_true",
                   help="each section's headers and footers: the part "
                        "and what it prints")
    p.set_defaults(fn=cmd_inspect)

    p = sub.add_parser(
        "locate", help="page/line of a phrase, laid out (needs Word)")
    p.add_argument("docx")
    p.add_argument("phrase", nargs="*",
                   help="visible text to find; repeatable. NOT a bookmark "
                        "name — this searches the laid-out words")
    p.add_argument("--phrases-from", "--anchors-from", dest="phrases_from",
                   metavar="FILE",
                   help="read phrases from a file, one per line")
    p.add_argument("--revisions", action="store_true",
                   help="locate every tracked revision instead "
                        "(the redline's own pages)")
    p.add_argument("--limit", type=int, metavar="N",
                   help="stop after N revisions")
    p.add_argument("--ordered", action="store_true",
                   help="phrases are in document order: search forward from "
                        "the last hit, which is faster and picks the right "
                        "occurrence of a repeated phrase")
    p.add_argument("--json", metavar="PATH")
    p.set_defaults(fn=cmd_locate)

    p = sub.add_parser(
        "sites", help="what is AT an edit site: matches, link labels, maths")
    p.add_argument("docx")
    p.add_argument("signature", help="the visible text an edit anchors on")
    p.add_argument("--part", choices=("body", "footnotes", "endnotes"),
                   default="body")
    p.add_argument("--normalize", action="store_true",
                   help="fold Word's typographic substitutions before "
                        "matching, as para_slice(normalize=True) does")
    p.set_defaults(fn=cmd_sites)

    p = sub.add_parser(
        "snapshot", help="freeze a manuscript as text + structure: [P31], "
                         "[T4:2,3], one ⟦MATH⟧ per equation, link targets")
    p.add_argument("docx")
    p.add_argument("stem", nargs="?", default="",
                   help="write STEM.txt, STEM_notes.txt and "
                        "STEM_structure.json; without it the dump prints")
    p.add_argument("--accepted", action="store_true",
                   help="the view with every revision accepted")
    p.add_argument("--insertions", type=_insertions, default=[],
                   metavar="N,...",
                   help="number in BASELINE numbering: one paragraph was "
                        "inserted after each baseline ¶N listed (31,98)")
    p.set_defaults(fn=cmd_snapshot)

    p = sub.add_parser(
        "anchors", help="resolve a protocol's anchors: exactly once, in the "
                        "paragraph named (exit 1 on a STOP)")
    p.add_argument("docx")
    p.add_argument("spec", nargs="?", default="",
                   help="one anchor per line: scope<TAB>kind<TAB>anchor, "
                        "optionally with a step name first")
    p.add_argument("--anchor", action="append", default=[],
                   type=_anchor_arg, metavar="[KIND@]SCOPE=TEXT",
                   help='repeatable, e.g. "P31=the old words" or '
                        '"append@P5=last words."')
    p.add_argument("--normalize", action="store_true",
                   help="fold Word's typographic substitutions first")
    p.add_argument("--insertions", type=_insertions, default=[],
                   metavar="N,...",
                   help="address paragraphs in BASELINE numbering, as "
                        "snapshot --insertions labels them")
    p.add_argument("--json", metavar="PATH")
    p.set_defaults(fn=cmd_anchors)

    p = sub.add_parser(
        "api", help="the public surface by SUBJECT: docxkit api bookmark")
    p.add_argument("topic", nargs="?", default="",
                   help="a word to look for in the names and their summaries")
    p.add_argument("--signatures", action="store_true",
                   help="show each one's parameters")
    p.set_defaults(fn=cmd_api)

    p = sub.add_parser("text", help="dump the visible text")
    p.add_argument("docx")
    p.add_argument("--tracked", choices=("final", "original"),
                   default="final",
                   help="which side of tracked changes to show")
    p.add_argument("--md", action="store_true",
                   help="structured markdown: headings, pipe tables, "
                        "LaTeX equations, footnotes")
    p.set_defaults(fn=cmd_text)

    p = sub.add_parser(
        "tasks", help="margin comments as a checklist")
    p.add_argument("docx")
    p.add_argument("--all", action="store_true",
                   help="show resolved threads too")
    p.add_argument("--check", action="store_true",
                   help="exit 1 while any thread is open (submission gate)")
    p.add_argument("--done", metavar="ID,ID,...",
                   help="mark these comment ids resolved and save "
                        "(a backup is taken first)")
    p.add_argument("--json", metavar="PATH")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_tasks)

    p = sub.add_parser(
        "count", help="word count by bucket, journal-cap style")
    p.add_argument("docx")
    p.add_argument("--exclude", metavar="A,B,...",
                   help="buckets to leave out of the counted total, e.g. "
                        "references,tables,captions,footnotes,appendix")
    p.add_argument("--limit", type=_word_limit, metavar="N",
                   help="with --exclude: exit 1 if the counted total "
                        "exceeds N words")
    p.add_argument("--tracked", choices=("final", "original"),
                   default="final",
                   help="which side of tracked changes to count")
    p.add_argument("--json", metavar="PATH")
    p.set_defaults(fn=cmd_count)

    p = sub.add_parser(
        "probe", help="link form, exhibit blocks, sections, run splits")
    p.add_argument("docx")
    p.add_argument("phrase", nargs="*",
                   help="phrases to show the run split for")
    p.set_defaults(fn=cmd_probe)


def _add_typesetting_commands(sub: _Commands) -> None:
    """Checks of the typesetting, and the writes beside them: lint, maths,
    footnotes, figures, quotes, house style, authors."""
    p = sub.add_parser("lint",
                       help="structural checks (no Word needed)")
    p.add_argument("docx")
    p.add_argument("--strict", action="store_true",
                   help="fail on advisory findings too (Word opens the "
                        "file; these are wrong, not broken)")
    p.set_defaults(fn=cmd_lint)

    p = sub.add_parser(
        "math", help="symbols typeset as prose instead of OMML")
    p.add_argument("docx")
    p.add_argument("--check", action="store_true",
                   help="exit 1 if anything is found")
    p.add_argument("--in-tables", action="store_true",
                   help="count maths-only TABLE CELLS as display equations "
                        "too (a notation table is not stranded maths)")
    p.set_defaults(fn=cmd_math)

    p = sub.add_parser(
        "footnotes", help="the size the footnotes agree on, and who does not")
    p.add_argument("docx")
    p.add_argument("--check", action="store_true",
                   help="exit 1 if a footnote disagrees with the rest")
    p.set_defaults(fn=cmd_footnotes)

    p = sub.add_parser(
        "figures", help="figures and their alt text")
    p.add_argument("docx")
    p.add_argument("--check", action="store_true",
                   help="exit 1 if any drawing lacks alt text")
    p.set_defaults(fn=cmd_figures)

    p = sub.add_parser(
        "smarten", help="straight quotes -> typographic, the safe cases")
    p.add_argument("docx")
    p.add_argument("--write", action="store_true",
                   help="save the result; without it this is a dry run")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_smarten)

    p = sub.add_parser(
        "house",
        help="house typography — captions, notes, the Abstract, numbered "
             "equations: audit, and set with --write")
    p.add_argument("docx")
    p.add_argument("--write", action="store_true",
                   help="apply the rules and save; without it, audit only")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_house)

    p = sub.add_parser(
        "authors",
        help="who is credited with the changes; --set restamps them")
    p.add_argument("docx")
    p.add_argument("--set", metavar="NAME",
                   help='credit every change and comment to NAME')
    p.add_argument("--initials", metavar="XX",
                   help="comment initials; derived from the name by default")
    p.add_argument("--only", metavar="A,B",
                   help="restamp only these existing authors, leaving a "
                        "real co-author's edits credited to them")
    p.add_argument("--write", action="store_true",
                   help="save the result; without it this is a dry run")
    _writes_the_file(p)
    p.set_defaults(fn=cmd_authors)


def _add_word_commands(sub: _Commands) -> None:
    """Commands that go through Word or its render: verify, compare-probe,
    pdf, pages, render-diff, repack, fit (which renders with --render)."""
    p = sub.add_parser("verify",
                       help="does Word read this back unchanged? (needs Word)")
    p.add_argument("docx")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser(
        "compare-probe",
        help="what Word's Compare makes of an edit, built on COPIES with "
             "the gates reporting (needs Word)")
    p.add_argument("original")
    p.add_argument("clean")
    p.add_argument("--moves", action="store_true",
                   help="let Compare detect moves (the protocol builds "
                        "without)")
    p.add_argument("--keep-math", action="store_true",
                   help="leave math revisions tracked (resolve_math=False)")
    p.add_argument("--keep", metavar="REDLINE.docx",
                   help="also save the redline here")
    p.set_defaults(fn=cmd_compare_probe)

    p = sub.add_parser("pdf", help="render to PDF via Word")
    p.add_argument("docx")
    p.add_argument("out")
    p.add_argument("--pages", metavar="A-B", type=_page_range,
                   help="a page or an inclusive range, e.g. 3 or 1-3")
    p.add_argument("--markup", action=argparse.BooleanOptionalAction,
                   default=None,
                   help="render revision marks (default: when the file "
                        "has revisions)")
    p.set_defaults(fn=cmd_pdf)

    p = sub.add_parser("pages",
                       help="laid-out page count, or --check the render")
    p.add_argument("docx")
    # The count alone shipped two pagination defects: nothing said which
    # sheets are blank, what each one PRINTS, or which way round it is.
    p.add_argument("--sheets", action="store_true",
                   help="one row per sheet: orientation, printed number, "
                        "BLANK (renders through Word)")
    p.add_argument("--check", action="store_true",
                   help="exit 2 on a blank sheet, a numbering restart, a "
                        "gap in the printed sequence, a number printed "
                        "in the wrong corner, or a figure caption a sheet "
                        "break parted from its figure")
    p.add_argument("--expect-sheets", type=int, metavar="N",
                   help="a problem when the render has any other number "
                        "of sheets, for a paper whose length is known; "
                        "implies --check")
    p.add_argument("--corner", default="lower right",
                   metavar='"lower right"|any',
                   help="where the page number belongs, checked against "
                        "the RENDER; the house rule is a right-aligned "
                        'footer. "any" turns the check off')
    p.add_argument("--keep-pdf", metavar="PATH",
                   help="keep the render instead of using a temp file; "
                        "a folder gets <document name>.pdf")
    p.set_defaults(fn=cmd_pages)

    p = sub.add_parser(
        "render-diff",
        help="two documents rendered through Word, compared sheet by "
             "sheet as pixels; exit 1 on any difference")
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--dpi", type=int, default=60,
                   help="render resolution for the comparison (60)")
    p.add_argument("--out", metavar="DIR",
                   help="write both sides of every differing sheet here")
    p.add_argument("--pdfs", action="store_true",
                   help="A and B are PDFs already rendered; skip Word")
    p.set_defaults(fn=cmd_render_diff)

    # The defaults are `repack.DEFAULT_THRESHOLD` and
    # `repack.DEFAULT_MAX_CANDIDATES`, restated: importing them here
    # pulled lxml into every CLI start, and a test pins the two pairs.
    p = sub.add_parser(
        "repack",
        help="which sheet is mostly empty, and which exhibit's placement "
             "would fill it (renders; reports, changes nothing)")
    p.add_argument("docx")
    p.add_argument("--threshold", type=float, default=0.6,
                   help="a sheet under this share of the fullest TEXT sheet "
                        "is reported (default %(default)s)")
    p.add_argument("--max-drift", type=int, default=1,
                   help="how many sheets an exhibit may sit from the text "
                        "that first mentions it (default %(default)s)")
    p.add_argument("--max-candidates", type=int, default=8,
                   help="placements to try per under-filled sheet; each one "
                        "is a full render (default %(default)s)")
    p.add_argument("--labels", default="Figure,Table,Box",
                   help="caption words to recognise; a Box is an exhibit "
                        "only when named (default %(default)s)")
    p.set_defaults(fn=cmd_repack)

    p = sub.add_parser(
        "fit",
        help="audit the house fit rule: cantSplit, keepNext, and (with "
             "--render) what actually straddles a sheet")
    p.add_argument("docx")
    p.add_argument("--render", action="store_true",
                   help="also render and report the exhibits that STRADDLE "
                        "a boundary — the only way to catch a table too "
                        "tall to fit at all, which no property can save")
    p.add_argument("--check", action="store_true",
                   help="exit 2 when an exhibit breaks the rule, so a "
                        "paper's [verify] block can carry it")
    p.set_defaults(fn=cmd_fit)


def _add_revision_commands(sub: _Commands) -> None:
    """The single-file revision protocol: `docxkit revision <step>`."""
    p = sub.add_parser(
        "revision",
        help="the single-file protocol: one manuscript, two states")
    rev = p.add_subparsers(dest="rcmd", required=True)

    def _rev(name: str, fn: object, help_: str) -> argparse.ArgumentParser:
        r = rev.add_parser(name, help=help_)
        # every one of these finds its own paths in revision/paper.toml;
        # --paper is only for driving a paper from outside its tree
        r.add_argument("--paper", metavar="DIR",
                       help="the project root (default: search upwards "
                            "from the working directory)")
        r.set_defaults(fn=fn)
        return r

    r = _rev("status", cmd_revision_status,
             "truth or proposal? (exit 1 pending or unchecked, 4 stale "
             "baseline)")
    r.add_argument("--all", action="store_true",
                   help="survey every registered paper instead of one")
    r.add_argument("--scan", metavar="FOLDER", action="append",
                   help="walk FOLDER for paper.toml, register what is "
                        "found, then survey (repeatable)")

    r = _rev("doctor", cmd_revision_doctor,
             "who else in the repo selects a manuscript (exit 2 on a finding)")
    r.add_argument("--literals", action="store_true",
                   help="list the literal selections too, not just the "
                        "patterns (a spent builder naming an old "
                        "generation is the record, not a defect)")

    r = _rev("ingest", cmd_revision_ingest,
             "what the author changed since the last truth (read-only)")
    r.add_argument("--json", metavar="PATH")
    # Reporting a loss and exiting 0 is what let six of them scroll past
    # on LI7. The report stays read-only either way; only the exit code
    # changes, so this is safe to wire into a paper's own gate list.
    r.add_argument("--check", action="store_true",
                   help=f"exit {int(HandbackLoss.exit_code)} when the "
                        "hand-back LOST a link, a note, a bookmark or a "
                        "comment")

    r = _rev("build", cmd_revision_build,
             "clean edit -> redline, via Word Compare")
    _build_args(r)

    r = _rev("validate", cmd_revision_validate, "run the gate ladder")
    r.add_argument("batch", nargs="?",
                   help="default: revision/build/batch.docx")
    r.add_argument("--baseline", metavar="PATH",
                   help="default: revision/build/prev.docx")
    r.add_argument("--no-word", action="store_true",
                   help="offline gates only; skips the two that need Word")
    r.add_argument("--render", metavar="ANCHOR", nargs="+", default=[],
                   help="rasterise the ACCEPTED page each anchor falls on "
                        "(needs Word and PyMuPDF): the eye gate no markup "
                        "check can make. The pages of the equations the "
                        "batch adds or changes are rendered without asking "
                        "([verify] render_math)")
    r.add_argument("--run-gates", action="store_true",
                   help="also run [verify] commands from paper.toml, as\n"
                        "spelled, from the project root (exit 5 if one fails)")
    r.add_argument("--gate-timeout", type=_seconds, default=900,
                   metavar="SECONDS", help="per gate; default 900")

    r = _rev("ship", cmd_revision_ship,
             "build then validate, in one process and one Word session")
    _build_args(r)
    r.add_argument("--no-word", action="store_true",
                   help="offline gates only for the validate half")
    r.add_argument("--render", metavar="ANCHOR", nargs="+", default=[])
    r.add_argument("--run-gates", action="store_true",
                   help="also run [verify] commands from paper.toml, as\n"
                        "spelled, from the project root (exit 5 if one fails)")
    r.add_argument("--gate-timeout", type=_seconds, default=900,
                   metavar="SECONDS", help="per gate; default 900")

    r = _rev("promote", cmd_revision_promote,
             "put a validated batch onto the manuscript")
    r.add_argument("batch", nargs="?")
    r.add_argument("--base", metavar="PATH",
                   help="the baseline the batch was built on")

    r = _rev("restamp", cmd_revision_restamp,
             "a docxkit tool changed the batch after build: record it")
    r.add_argument("batch", nargs="?",
                   help="default: revision/build/batch.docx")
    r.add_argument("--why", required=True, metavar="TEXT",
                   help="what the tool did; kept in the stamp and carried "
                        "beside the manuscript by promote")

    r = _rev("withdraw", cmd_revision_withdraw,
             "take back a promoted proposal the author has not opened")
    r.add_argument("--why", required=True, metavar="TEXT",
                   help="recorded in build/ledger.jsonl")

    r = _rev("baseline", cmd_revision_baseline,
             "the author accepted: record the manuscript as the new truth")
    r.add_argument("--note", default="", metavar="TEXT",
                   help="what to call this round in log.md's batch table "
                        "(default: the batch filename)")
    r.add_argument("--no-log", action="store_true",
                   help="do not append a row to log.md")
    r.add_argument("--force", action="store_true",
                   help="adopt a file that still carries revisions "
                        "(migration only)")
    # `action="append"` AND the comma split, because the tool prints one
    # suggested flag per loss, each on its own line, and the form a
    # reader copies out of that list is one flag per loss. Argparse kept
    # only the last, so the command refused again with the list one
    # shorter and nothing said why — the natural reading of "I named
    # four, it now says three" is that the anchors failed to match.
    # `default=None`, not `[]`: `append` mutates the default in place
    # and it would accumulate across parses in one process.
    r.add_argument("--accept-loss", metavar="ANCHOR,...", action="append",
                   default=None,
                   help="the hand-back lost these DELIBERATELY (anchor, "
                        "note text, or kind:what); repeatable, or one "
                        "comma-separated list; naming one that is "
                        "still present is itself refused")
    r.add_argument("--repair-math", action="store_true",
                   help="put back the equation glyphs Word downgraded on "
                        "the author's save, before the loss gate runs")

    _rev("redlines", cmd_revision_redlines,
         "the kept redlines in build/redlines/: what each batch proposed")

    r = _rev("rescues", cmd_revision_rescues,
             "the undo copies promote leaves in build/rescue/")
    r.add_argument("--prune", type=int, metavar="KEEP", nargs="?", const=0,
                   help="delete all but the newest KEEP (default 0: all)")

    r = rev.add_parser("init",
                       help="scaffold the layout around a manuscript")
    r.add_argument("source", help="the paper as it stands today")
    r.add_argument("--root", metavar="DIR",
                   help="project root (default: the manuscript's folder)")
    r.add_argument("--working", metavar="PATH",
                   help="copy the manuscript here and revise THAT (default: "
                        "adopt the author's file in place, under its own "
                        "name)")
    r.add_argument("--name", metavar="NAME")
    r.add_argument("--author", default="", metavar="NAME",
                   help="who tracked changes are credited to "
                        "(new config: Revision)")
    r.add_argument("--language", default="", metavar="XX",
                   help="new config: en")
    r.add_argument("--attic", metavar="PATH",
                   help="where retired snapshots go")
    r.add_argument("--force", action="store_true",
                   help="rewrite an existing configuration")
    r.set_defaults(fn=cmd_revision_init)


def build_parser() -> argparse.ArgumentParser:
    """Every command the CLI offers, as a parser nobody has run yet.

    Split out of :func:`main` so the command list can be ENUMERATED.
    `tests/test_cli_guards.py` sweeps every subcommand against a file
    Word holds and asserts one contract for all of them — answer from a
    snapshot and say so, or refuse in a way a clean run cannot be
    mistaken for. A hand-written list of commands to sweep is a list
    that stops covering the next command somebody adds, which is the
    property that sweep exists to have (BACKLOG: "one missing class of
    test: nothing exercises the toolkit AS A WORKFLOW").
    """
    ap = argparse.ArgumentParser(
        prog="docxkit", description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add_audit_commands(sub)
    _add_reading_commands(sub)
    _add_typesetting_commands(sub)
    _add_word_commands(sub)
    _add_revision_commands(sub)
    return ap


#: The arguments that name a file the command READS, under whatever
#: command they belong to. Each is an input wherever it appears.
_INPUTS = ("docx", "built", "edited", "original", "clean", "spec",
           "phrases_from")


def _check_inputs(args: argparse.Namespace) -> None:
    """Refuse a missing input before the command runs, as a refusal.

    Twenty-five commands already said `cannot read <path>` and exited 1,
    because `read_parts` refuses. Five did not: `pdf`, `pages` and
    `locate` copy the input to a temp before anything reads it,
    `compare-probe` copies both, and `anchors` opens its spec. A missing
    path left each one as "internal error … a bug in docxkit", exit 70 —
    sending the reader to debug the toolkit over a wrong path, and
    indistinguishable from a real crash in a script's exit-code check
    (Aging_Well R135, 2026-10-08). The net cannot be the exception
    itself: on Windows `shutil.copy2` raises WinError 3 with no
    filename, so nothing downstream knows which path was missing.

    The same wording and code as `read_parts`, so a script sees ONE
    answer to "the file is not there" from every command.
    """
    for dest in _INPUTS:
        value = getattr(args, dest, None)
        for path in value if isinstance(value, list) else [value]:
            if isinstance(path, str) and path and not Path(path).exists():
                raise PackageError(
                    f"cannot read {path}: no such file or folder")


def main() -> None:
    utf8_console()
    args = build_parser().parse_args()
    try:
        _check_inputs(args)
        sys.exit(args.fn(args))
    except ProtocolError as exc:
        # a distinct code per refusal, so a caller can tell WHICH one it
        # hit without parsing English
        print(f"docxkit: {exc}", file=sys.stderr)
        sys.exit(exc.exit_code)
    except DocxKitError as exc:
        sys.exit(f"docxkit: {exc}")
    except Exception as exc:
        # Outside the family: a bug in docxkit, not a finding about the
        # document, and a traceback with exit 1 read exactly like "the
        # check found something" (REVIEW_2026-09-28 §2 counted fifteen
        # bare ValueErrors, an int() of a config value, a raw ZipFile).
        # KeyboardInterrupt and SystemExit are not Exceptions and pass.
        if os.environ.get("DOCXKIT_TRACEBACK"):
            raise
        print(f"docxkit: internal error — {type(exc).__name__}: {exc}\n"
              f"  This is a bug in docxkit, not a finding about your "
              f"document. Set DOCXKIT_TRACEBACK=1 to see where it is.",
              file=sys.stderr)
        sys.exit(ExitCode.INTERNAL)


if __name__ == "__main__":
    main()
