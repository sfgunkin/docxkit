r"""Checks of the typesetting, and the writes beside them.

Split out of ``cli.py`` on 2026-12-20; import from :mod:`docxkit.cli`,
which re-exports every name here. These are the handlers behind
`cli._add_typesetting_commands`: ``lint``, ``math``, ``footnotes``,
``figures``, ``smarten`` and ``authors``.

``house`` belongs to the same group and stays in ``cli.py``: a test
rebinds ``cli._save`` under it, and the handler reads that name from its
own module at call time.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from ._cli_common import _package, _save
from ._xml import DOCUMENT, FOOTNOTES, Parts
from .find import P_RE


def cmd_math(args: argparse.Namespace) -> int:
    """Symbols as prose, and display equations Word will set inline."""
    from .equations import (
        display_equations,
        document_symbols,
        inline_display,
        prose_math,
        tokens,
    )
    doc = _package(args.docx, read_only=True)[DOCUMENT].decode("utf-8")
    findings = prose_math(doc)
    vocabulary = "".join(sorted(document_symbols(doc)))
    print(f"{Path(args.docx).name}  (math vocabulary: "
          f"{vocabulary or 'none — the document typesets no symbols'})")

    # A separate question from prose-math, and invisible to every other
    # check: a bare m:oMath is INLINE to Word, and the house rule is
    # display + centred. Word promotes a lone one on save SOMETIMES,
    # which is why it has to be set rather than trusted.
    displays = display_equations(doc, in_tables=args.in_tables)
    stranded = inline_display(doc, in_tables=args.in_tables)
    at = {m.start(): i for i, m in enumerate(P_RE.finditer(doc), 1)}
    print(f"  {len(displays)} display equation(s), "
          f"{len(stranded)} still in INLINE mode")
    # A redline is classified on its ACCEPTED side — a paragraph on its
    # way out reads as maths-only once `visible_text` drops its
    # `w:delText`, and used to be reported as a stranded display with a
    # remedy that would have wrapped an equation being deleted. Say so:
    # a count that silently answers about a different view of the file
    # than the one named on the command line is the shape this file's
    # backlog keeps finding.
    if re.search(r"<w:del(?=[\s/>])", doc):
        print("  (tracked file — read on its ACCEPTED side, so a "
              "paragraph being deleted is not a finding)")
    # Say what was left out. A notation table is the ordinary reason a
    # paper has maths-only cells, and excluding them silently reads as
    # "there are none" — the shape this file's backlog keeps finding.
    if not args.in_tables:
        skipped = (len(display_equations(doc, in_tables=True))
                   - len(displays))
        if skipped:
            print(f"  ({skipped} maths-only paragraph(s) inside tables not "
                  "counted — a cell is not a stranded display; --in-tables "
                  "to include them)")
    for m in stranded:
        print(f"     ¶{at[m.start()]:<5} {tokens(m.group(0))[:60]!r}")
    if stranded:
        print("     -> equations.display(para) wraps them in m:oMathPara "
              "(one m:oMath per paragraph; it refuses more)")

    if not findings:
        print("  clean — every symbol in the text is OMML")
        return 1 if (args.check and stranded) else 0
    order = ["split expression", "typed script", "symbol", "interval"]
    for kind in order:
        group = [f for f in findings if f.kind == kind]
        if not group:
            continue
        print(f"\n{kind.upper()} ({len(group)})")
        for f in group:
            print(f"  ¶{f.para:<5} {f.symbol!r}")
            print(f"        …{f.context}…")
    print(f"\n{len(findings)} finding(s). Advisory: the house rule is that "
          "a symbol belongs in an\nequation, but only a person can tell a "
          "model parameter from a label.")
    return 1 if args.check else 0


def cmd_figures(args: argparse.Namespace) -> int:
    """Figures and their alt text; --check gates on missing descriptions."""
    from .figures import alt_texts, caption_side
    doc = _package(args.docx, read_only=True)[DOCUMENT].decode("utf-8")
    drawings = alt_texts(doc)
    missing = [d for d in drawings if d.missing]
    # Which convention was read, because it decides every attribution
    # below it and the paper is the only thing that knows if it is
    # wrong. Silence here is what made "(no caption window)" read as
    # "this drawing has no caption" on a paper whose captions all sit
    # one paragraph away, on the other side.
    sits = "above" if caption_side(doc) == "after" else "below"
    print(f"{Path(args.docx).name}  ({len(drawings)} drawing(s), "
          f"{len(missing)} without alt text; captions read as sitting "
          f"{sits} their figures)")
    for d in drawings:
        mark = " " if not d.missing else "!"
        where = d.caption or f"(no caption {sits} it)"
        has_alt = (d.descr or "").strip()
        alt = f" alt: {(d.descr or '')[:50]!r}" if has_alt else ""
        print(f"  {mark} {where[:56]}  [{d.name or d.embed or '?'}]{alt}")
    if args.check and missing:
        print(f"CHECK FAILED: {len(missing)} drawing(s) without alt text")
        return 1
    return 0


def cmd_footnotes(args: argparse.Namespace) -> int:
    """What the footnotes are set in, and which one disagrees."""
    from .footnotes import fonts, sizes
    parts = _package(args.docx, read_only=True)
    notes = parts.get(FOOTNOTES)
    if not notes:
        print(f"{Path(args.docx).name}: no footnotes part")
        return 0
    xml = notes.decode("utf-8")
    # WITH the styles: a run that states nothing, in a paragraph whose
    # pStyle supplies a size, is not a finding. Without them every
    # style-formatted footnote reads as an outlier.
    styles = parts.get("word/styles.xml")
    report = sizes(xml, styles_xml=styles.decode("utf-8") if styles else None)
    print(f"{Path(args.docx).name}\n{report.format()}")
    print("\n== every face and size a run states ==")
    for key, count in sorted(fonts(xml).items(), key=lambda kv: -kv[1]):
        print(f"  {count:>5}  {key}")
    if args.check and not report.ok:
        n, m = len(report.outliers), len(report.mark_outliers)
        # The two findings need different repairs, so the failure says
        # which it met: `set_font` writes the BODY runs, and a mark that
        # resolves differently is usually a paragraph that lost its
        # FootnoteText style rather than anything stated on the mark.
        what = []
        if n:
            what.append(f"{n} footnote(s) do not agree with the rest — "
                        f"footnotes.set_font(xml, size=...) writes the size "
                        f"onto every run")
        if m:
            what.append(f"{m} reference MARK(s) resolve differently from the "
                        f"other marks — check the paragraph's w:pStyle "
                        f"before writing anything onto the mark")
        print("\nCHECK FAILED: " + "\n  ".join(what))
        return 1
    return 0


def cmd_smarten(args: argparse.Namespace) -> int:
    """Straight quotes to typographic ones; dry run unless --write."""
    from .hygiene import smarten_parts

    parts = _package(args.docx, read_only=not args.write)
    before = dict(parts)
    report = smarten_parts(parts)
    print(Path(args.docx).name)
    print("  " + report.format().replace("\n", "\n  "))
    if not args.write:
        print("  (dry run - pass --write to save)")
        return 0
    if parts == before:
        print("  nothing to write")
        return 0
    return 0 if _save(args.docx, parts, "pre_smarten",
                      allow_existing=args.allow_existing_lint) else 1


def cmd_authors(args: argparse.Namespace) -> int:
    """Who the document credits; ``--set`` restamps every one of them."""
    from .authors import read_authors, set_author

    parts = _package(args.docx,
                     read_only=not getattr(args, "write", False))
    print(Path(args.docx).name)
    for who, n in read_authors(parts).most_common():
        print(f"  {n:5}  {who}")
    if not read_authors(parts):
        print("  (no tracked changes or comments)")
    if not args.set:
        return 0

    only = set(args.only.split(",")) if args.only else None
    report = set_author(parts, args.set, initials=args.initials, only=only)
    print(f"  -> {args.set}: {report.revisions} change(s), "
          f"{report.comments} comment initial(s), "
          f"{report.properties} document propert(ies), "
          f"{report.people} people entr(ies)")
    if not args.write:
        print("  (dry run - pass --write to save)")
        return 0
    return 0 if _save(args.docx, parts, "pre_authors",
                      allow_existing=args.allow_existing_lint) else 1


def _raised_prose(parts: Parts) -> list[str]:
    """Advisory findings from :func:`styles.raised_prose`, for `lint`.

    Joined HERE rather than inside `lint.audit_parts`, which is where it
    reads: `lint` and `styles` are siblings in the layering, so `lint`
    may not import it, and the answer is unreachable without
    ``word/styles.xml`` — a run that carries no ``w:vertAlign`` of its
    own reads as clean in every lxml root `audit` is handed. The command
    is the layer that may see both.

    Advisory, and firmly so. Word opens the file, and the toolkit has no
    command that clears this: it is a formatting mistake for a person to
    fix, which is the shape `lint.audit` was split out of `lint` for.
    """
    from .styles import raised_prose
    return [f"{r.where}: prose renders {r.value} — it wears the "
            f"{r.style} character style, which supplies it, and states "
            f"no w:vertAlign of its own: {r.text[:60]!r}"
            for r in raised_prose(parts)]


def cmd_lint(args: argparse.Namespace) -> int:
    """Structural checks for the markup Word refuses to open, and the
    findings it opens fine and reads wrongly."""
    from .lint import audit_parts, lint_parts
    parts = _package(args.docx, read_only=True)
    problems = lint_parts(parts)
    advisory = audit_parts(parts) + _raised_prose(parts)
    print(f"{Path(args.docx).name}")
    if not problems and not advisory:
        print("  clean - no structural problems found")
        return 0
    for problem in problems:
        print(f"  - {problem}")
    # Named apart from the refusals, because they ARE apart: nothing
    # declines to write a document over these, and saying so is what
    # keeps the word "REFUSED" meaning one thing.
    if advisory:
        print("  advisory - Word opens the file; these are wrong, not broken:")
        for problem in advisory:
            print(f"  - {problem}")
        if not args.strict:
            print("  (advisory only; --strict to fail on these too)")
    # Advisory findings do not fail the command. `lint.audit` was split
    # out of `lint` precisely because the bookmark check bricked every
    # mutating command on a manuscript that already had a duplicate —
    # and returning 1 here put that gate straight back for any CI or
    # paper script keyed on `docxkit lint`, on a condition the toolkit
    # still offers no command to clear. --strict is for a caller who
    # HAS cleared them and wants them kept clear.
    return 1 if problems or (advisory and args.strict) else 0
