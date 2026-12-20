r"""The diff, and the audits of a paper's apparatus.

Split out of ``cli.py`` on 2026-12-20; import from :mod:`docxkit.cli`,
which re-exports every name here. These are the handlers behind
`cli._add_audit_commands`: ``compare``, ``citations``, ``link``,
``linkfix``, ``refstyle``, ``crossrefs`` and ``sections``, with the two
argument readers they share (:func:`_aliases`, :func:`_ignore`). The
parser that names them stays in ``cli.py``.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from ._cli_common import _package, _save, _write_document
from ._xml import DOCUMENT, ENDNOTES, FOOTNOTES
from .console import write_json
from .errors import DocxKitError


def cmd_compare(args: argparse.Namespace) -> int:
    from .compare import compare_docs, load_parts, render
    # Both sides checked FIRST. `compare.load` reads only the text parts
    # it knows, so two files that are not manuscripts compared as two
    # empty documents and reported no differences — and `--expect-clean`
    # in CI passed on them. A gate that cannot fail on garbage input is
    # not a gate.
    #
    # And each side is read ONCE, through the read-only path: `load`
    # opened the zip again itself, so a comparison against the file the
    # author has open in Word refused — the one moment an author round
    # is adjudicated. `load_parts` takes the package this already holds
    # and is given the real path, so the report names the manuscript
    # rather than the temporary copy it may have been read from.
    sides = [load_parts(_package(side, read_only=True), side)
             for side in (args.built, args.edited)]
    rep = compare_docs(*sides)
    if args.json:
        write_json(args.json, rep)
    # compare is a verbatim port and untyped; render returns the exit code
    return int(render(rep, args.expect_clean))


def cmd_citations(args: argparse.Namespace) -> int:
    from .citations import check_citations
    # The parts are PASSED on, not just validated: read twice, the
    # second read was of the live path and refused the moment Word held
    # it — under the snapshot banner the first read had already printed.
    parts = _package(args.docx, read_only=True)
    # A REDLINE is audited as its reader will have it: every revision
    # accepted. Bookmarks cannot be tracked, so the `<key>txt` pair round a
    # deleted citation stays live in the XML, and the audit paired it with
    # the deleted field and the deleted entry — a correct proposal failed
    # four ways where its accepted view printed ALL CHECKS PASSED
    # (Aging_Well R153, 2026-12-01, backlog S4).
    from ._xml import MARK_REVISION_RE, TEXT_PARTS
    from .revisions import spans
    from .tracked import accepted_view
    texts = [parts[n].decode("utf-8", "replace")
             for n in TEXT_PARTS if n in parts]
    redline = any(spans(t) or MARK_REVISION_RE.search(t) for t in texts)
    found = check_citations(args.docx,
                            parts=accepted_view(parts) if redline else parts,
                            later_mentions=args.later_mentions,
                            ignore=_ignore(args), accepted=redline)
    return 1 if found > 0 else 0


def _aliases(args: argparse.Namespace) -> dict[str, str]:
    """--alias CITED=FILED, for every command that cross-checks the two sides.

    `link` took it and `refstyle` did not, so the same document that linked
    cleanly was audited as citing three works it has no entries for, and
    listing three entries nothing cites.

    Each entry is checked: `--alias WHO` (no ``=``) used to reach `dict()`
    as a one-element sequence and come back as a bare ValueError
    traceback, and `--alias WHO=` mapped the acronym to nothing at all,
    which reads in the audit as an entry no one cites.
    """
    pairs = getattr(args, "alias", None) or []
    out: dict[str, str] = {}
    for kv in pairs:
        cited, sep, filed = kv.partition("=")
        cited, filed = cited.strip(), filed.strip()
        if not sep or not cited or not filed:
            raise DocxKitError(
                f"--alias {kv!r}: expected CITED=FILED, as in "
                f'--alias "WHO=World Health Organization"')
        # A repeat that AGREES is harmless (two commands sharing a script);
        # one that disagrees is a mistake with a silent winner.
        if out.get(cited, filed) != filed:
            raise DocxKitError(
                f"--alias {cited!r} given twice, as {out[cited]!r} and "
                f"{filed!r}: pick one")
        out[cited] = filed
    return out


def cmd_link(args: argparse.Namespace) -> int:
    """Build the bidirectional citation-link apparatus document-wide.

    Dry by default: reports what it WOULD do. ``--write`` applies, with
    a numbered backup beside the manuscript.
    """
    from .citations import link_all, link_rest
    # `read_only` follows the FLAG, as it does in `authors` and `tasks`:
    # the dry run is a report and answers from a snapshot, and only the
    # writing form needs the file to itself. It was an unconditional
    # read, so `link` on a manuscript the author had open refused to say
    # what it WOULD do — the `citations` defect of 2026-08-23, in the
    # command citations sends people to next.
    parts = _package(args.docx, read_only=not args.write)
    # --only scopes a REPAIR. Turned loose on a whole manuscript this
    # builder took one paper's audit from 26 findings to 56, so "wire
    # these six" has to be sayable.
    only = [t.strip() for t in (args.only or "").split(",") if t.strip()]
    if only and args.all:
        raise DocxKitError("--all links every later mention of every work; "
                           "it cannot be scoped with --only")
    report = link_all(parts, aliases=_aliases(args), only=only or None)
    print(report.format())
    if not only:
        # SAY what first-mention linking left plain. Whether later
        # mentions link is the paper's house style, and the summary above
        # read as "citations linked" on LFP_Inflows with 30 of 58 mentions
        # plain — the author found them one at a time (2026-11-09). The
        # count is `link_rest` run on a copy, so it is what --all links.
        if args.all:
            rest = link_rest(parts, aliases=_aliases(args))
            print(rest.format())
        else:
            later = link_rest(dict(parts), aliases=_aliases(args))
            if later.linked:
                print(f"  {len(later.linked)} later mention(s) left plain "
                      f"— pass --all to link them as well")
    if not args.write:
        print("(dry run — nothing written; pass --write to apply)")
        return 0
    # Link surgery splices hyperlink and bookmark elements across runs,
    # which is precisely the class that has produced an unopenable file
    # here before — and lint is the only gate that catches it offline.
    return 0 if _save(args.docx, parts, "pre_link",
                      allow_existing=args.allow_existing_lint) else 1


def cmd_linkfix(args: argparse.Namespace) -> int:
    """The audit's findings classified into proposed repairs — a plan
    for a human to review, never an edit."""
    from .citations import repair_plan
    # "never an edit" — so there is no invocation of this that needs the
    # file to itself, and it read it as though there were.
    print(repair_plan(_package(args.docx, read_only=True)))
    return 0


def cmd_refstyle(args: argparse.Namespace) -> int:
    """Citation and reference FORMAT, against the house author-date style.

    ``citations`` audits the links; this audits the writing — initials,
    "and" not "&", "(2020).", en-dashes, alphabetical order, and the
    cited/listed cross-check.
    """
    from .refstyle import CHICAGO, HOUSE, audit, convert, layout, refile
    style = CHICAGO if args.chicago else HOUSE
    parts = _package(args.docx, read_only=not getattr(args, "fix", False))
    print(Path(args.docx).name)
    if args.fix:
        # BEFORE the audit, so what is printed is what is LEFT
        # rather than what was there: a report of findings this
        # command has just repaired reads as a failed run.
        #
        # Text, then order, then layout — each one reads the list the
        # one before it left, and only the last two move paragraphs.
        written = convert(parts, style)
        print("  " + written.format().replace("\n", "\n  "))
        filed = refile(parts)
        print("  " + filed.format().replace("\n", "\n  "))
        set_out = layout(parts)
        print("  " + set_out.format().replace("\n", "\n  "))
        if ((written.changed or filed.moved or set_out.wrote)
                and not _save(args.docx, parts, "pre_refstyle",
                              allow_existing=args.allow_existing_lint)):
            return 1
    report = audit(parts, style, aliases=_aliases(args),
                   ignore=_ignore(args))
    print("  " + report.format().replace("\n", "\n  "))
    if args.json:
        write_json(args.json, report.as_rows())
    return 1 if report.issues else 0


def _ignore(args: argparse.Namespace) -> frozenset[str]:
    """`IGNORED_LEADS` plus the words THIS paper's prose puts before "and".

    The grammar reads "<Capitalised noun> and <Source> (Year)" as a
    two-author citation, and in an UNLINKED manuscript there is no fact
    to settle it with: *"consolidated from standardized national Labor
    Force Surveys and ILOSTAT (2024) data"* is reported as a citation of
    "Surveys and ILOSTAT", against a list that holds ILOSTAT — a
    `missing-ref` a reader acts on by hunting for a reference that is
    already there, and one the paper cannot clear (Aging_Well,
    2026-08-21).

    A LINKED manuscript settles it from its own apparatus: a link to an
    entry is the document saying what it means, and `_trust_the_links`
    re-reads the span at the label's offsets. An unlinked one has to be
    told, and that is the right side of the seam — which words a paper's
    prose puts before "and" is the paper's vocabulary, not the engine's.
    The other answer is to run `docxkit link --write` first.
    """
    from .citations import IGNORED_LEADS
    extra = {w.strip() for w in (getattr(args, "ignore", "") or "").split(",")
             if w.strip()}
    return frozenset(IGNORED_LEADS | extra)


def cmd_crossrefs(args: argparse.Namespace) -> int:
    """Link every figure and table to its first mention, and back."""
    from . import crossrefs

    parts = _package(args.docx,
                      read_only=getattr(args, "audit", False)
                      or not getattr(args, "write", False))
    doc = parts[DOCUMENT].decode("utf-8")
    name = Path(args.docx).name
    # every other bookmarked part: a footnote-only citation keeps its
    # in-text bookmark there while the body links to it — and a new
    # bookmark id minted from the body ALONE can collide with one
    # already living there, which Word opens with a repair warning.
    # link() takes these for exactly that reason; this path used to
    # pass them only to audit().
    others = [v.decode("utf-8") for k, v in parts.items()
              if k in (FOOTNOTES, ENDNOTES)]
    # The labels a paper's own exhibits carry. `crossrefs.link` has taken
    # them since it was written — Aging_Well's fifth exhibit is a BOX,
    # and the caption grammar fits it — but the command baked
    # DEFAULT_LABELS in, so the paper needed a script to pass a tuple.
    labels = tuple(w.strip() for w in (args.labels or "").split(",")
                   if w.strip()) or crossrefs.DEFAULT_LABELS

    if args.audit:
        state = crossrefs.audit(doc, also=others, labels=labels)
        # WHICH labels, always. `--labels` REPLACES the defaults rather
        # than extending them, so a run that examined one exhibit kind
        # of three printed the same shape of clean report as one that
        # examined all three: 4 linked / 0 unlinked and 2 linked / 0
        # unlinked are both "nothing is unlinked" to a reader, and only
        # one of them means it.
        print(f"{name}   labels: {', '.join(labels)}")
        for key in ("linked", "unlinked", "caption_only", "note_only",
                    "mention_only", "dangling"):
            found = state[key]
            print(f"  {key:<16} {len(found):>3}"
                  f"{'  ' + ', '.join(found) if found else ''}")
        # One finding per line: these carry a sentence, not a name, and
        # `misnamed` was computed and never printed at all — a check
        # nobody can read is a check nobody runs.
        for key in ("misnamed", "misplaced_anchor", "fieldless"):
            print(f"  {key:<16} {len(state[key]):>3}")
            for line in state[key]:
                print(f"    {line}")
        # `fieldless` gates: a caption that types its number in a
        # series that computes them is the defect that printed two
        # "Table 3"s while every other check reported zero.
        return 1 if (state["dangling"] or state["misplaced_anchor"]
                     or state["fieldless"]) else 0

    linked, report = crossrefs.link(doc, other_parts=others, labels=labels)
    print(name)
    print("  " + report.format().replace("\n", "\n  "))

    if not args.write:
        print("  (dry run - pass --write to save)")
        return 0 if report.complete else 1

    if not _write_document(args.docx, parts, linked, "pre_crossrefs",
                           allow_existing=args.allow_existing_lint):
        return 1
    return 0 if report.complete else 1


def cmd_sections(args: argparse.Namespace) -> int:
    """The section numbering and every mention of it; exit 1 on a breach."""
    from .sections import audit

    report = audit(_package(args.docx, read_only=True))
    print(Path(args.docx).name)
    print("  " + report.format().replace("\n", "\n  "))
    if not report.ok:
        print("\n  A merged or deleted heading renumbers the sections in the "
              "reader's head and\n  nowhere in the file. Restore the heading, "
              "or renumber the headings AND every\n  mention in one pass: "
              "docxkit.sections.renumber(parts, merged_into={...}).")
    return 0 if report.ok else 1
