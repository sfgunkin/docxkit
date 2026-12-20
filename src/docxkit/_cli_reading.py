r"""Reading a manuscript without changing it.

Split out of ``cli.py`` on 2026-12-20; import from :mod:`docxkit.cli`,
which re-exports every name here. These are the handlers behind
`cli._add_reading_commands`: ``inspect``, ``text``, ``sites``,
``snapshot``, ``anchors``, ``api``, ``tasks``, ``count`` and ``probe``.
``tasks --done`` is the one that writes, through the shared save.

``locate`` belongs to the same group and stays in ``cli.py``: a test
rebinds ``cli._package`` to reach `_bookmarks_in`, which reads that name
from its own module at call time.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from ._cli_common import _package, _save
from ._xml import (
    BOOKMARK_END_ID_RE,
    BOOKMARK_START_ID_RE,
    COMMENT_ID_RE,
    COMMENTS,
    DOCUMENT,
    Parts,
)
from .console import write_json
from .find import P_RE, text_of


def cmd_inspect(args: argparse.Namespace) -> int:
    parts = _package(args.docx, read_only=True)
    names = list(parts)
    doc = parts[DOCUMENT].decode("utf-8")
    com = parts.get(COMMENTS, b"").decode("utf-8")
    from .revisions import counts
    from .tables import _table_spans
    ins, dele = counts(doc)
    starts = BOOKMARK_START_ID_RE.findall(doc)
    ends = BOOKMARK_END_ID_RE.findall(doc)
    # \b, not ">": an oMath can carry attributes, and the bare-tag form
    # undercounted AFI v13 by two
    omath = len(re.findall(r"<m:oMath[ >]", doc))
    n_com = len(COMMENT_ID_RE.findall(com))
    # Top-level, and nested said separately: a plain count of the open tag
    # disagreed with `tables.read_all`, which is what a reader goes on to
    # index, and a questionnaire's inner tables made the gap large.
    top = len(_table_spans(doc))
    # Every table's open tag in any spelling, as `_table_spans` reads the
    # top-level ones: counted as `<w:tbl>`, a table declaring its own
    # namespace was missed here and found there (2026-09-17).
    nested = len(re.findall(r"<w:tbl\b[^>]*(?<!/)>", doc)) - top
    print(f"{Path(args.docx).name}")
    print(f"  parts       {len(names)}")
    print(f"  paragraphs  {len(P_RE.findall(doc))}")
    print(f"  tables      {top}{f'  (+{nested} nested)' if nested else ''}")
    print(f"  equations   {omath}")
    print(f"  revisions   {ins} ins / {dele} del")
    print(f"  bookmarks   {len(starts)}/{len(ends)}"
          f"{'  UNBALANCED' if sorted(starts) != sorted(ends) else ''}")
    print(f"  comments    {n_com}")
    # A setting, not content: nothing above can see it, and a redline
    # that opens with its markup hidden reads as a clean manuscript. 128
    # of 3,113 files on this machine did (2026-11-25), found by a scan
    # written by hand because no command said so. Reported, never
    # repaired: an author's own No Markup save is theirs.
    from .hygiene import hidden_markup
    hidden = hidden_markup(parts)
    view = f"markup HIDDEN  {hidden}" if hidden else "markup shown"
    print(f"  view        {view}")
    if args.furniture:
        _print_furniture(parts)
    if args.comments and com:
        # One line per comment the count above counted, an EMPTY
        # `<w:comment .../>` included: read as an open tag it ran on to
        # the next comment's close, and two comments printed as one.
        for m in re.finditer(r"<w:comment [^>]*?"
                             r"(?:(/)>|(?<!/)>(.*?)</w:comment>)", com,
                             re.DOTALL):
            said = text_of(m.group(2) or "").strip()[:110]
            print(f"    - {said or '(empty)'}")
    if args.revisions:
        from .revisions import revision_text, spans
        for span in spans(doc)[:200]:
            kind = "ins" if doc[span[0]:span[0] + 6] == "<w:ins" else "del"
            print(f"    [{kind}] {revision_text(doc, span)[:100]!r}")
    return 0


_FURNITURE_OFF = {"even": "even pages are off", "first": "no titlePg here"}


def _print_furniture(parts: Parts) -> None:
    """One line per section, kind and type: the part it prints and what
    that part holds (text | field codes | pictures). A slot Word does not
    print is said so, with the reason, because Month_of_birth's wrong
    even footer (R33, found 2026-11-28) was invisible for exactly that
    reason. Before this a probe had to be written by hand each time."""
    from .hygiene import _furniture_print, furniture
    slots = furniture(parts)
    if not slots:
        print("  furniture   none")
        return
    blank = _furniture_print(b"")
    print("  furniture   (text | field codes | pictures)")
    for s in slots:
        notes = [] if s.stated else ["inherited"]
        if not s.shows:
            notes.append(f"NOT PRINTED: {_FURNITURE_OFF[s.type]}")
        said = f"  ({'; '.join(notes)})" if notes else ""
        holds = "(blank)" if s.prints == blank else f"[{s.prints}]"
        print(f"    section {s.section}  {s.kind:<6} {s.type:<7}  "
              f"{s.part.removeprefix('word/'):<12}  {holds}{said}")


def cmd_text(args: argparse.Namespace) -> int:
    """Dump visible text from one side of the tracked changes."""
    parts = _package(args.docx, read_only=True)
    if args.md:
        from .export import to_markdown
        print(to_markdown(parts, view=args.tracked), end="")
        return 0
    from .revisions import text
    doc = parts[DOCUMENT].decode("utf-8")
    for line in text(doc, args.tracked):
        print(line)
    return 0


def cmd_sites(args: argparse.Namespace) -> int:
    """Survey the paragraph an edit is about to be written against."""
    from .find import site
    parts = _package(args.docx, read_only=True)
    from ._xml import ENDNOTES, FOOTNOTES
    wanted = {"body": DOCUMENT, "footnotes": FOOTNOTES,
              "endnotes": ENDNOTES}[args.part]
    if wanted not in parts:
        print(f"no {wanted} in this package")
        return 1
    found = site(parts[wanted].decode("utf-8"), args.signature,
                 normalize=args.normalize)
    print(found.format())
    return 0 if found.matches == 1 else 1


def cmd_snapshot(args: argparse.Namespace) -> int:
    """Freeze a manuscript as text and structure, before a round edits it."""
    from .snapshot import snapshot
    got = snapshot(_package(args.docx, read_only=True),
                   accepted=args.accepted, insertions=args.insertions)
    if args.stem:
        for path in got.write(args.stem):
            print(f"  wrote {path}")
    else:
        print("\n".join([*got.lines, "", *got.notes]))
    body = got.structure["body"]
    print(f"{body['paragraphs']} paragraphs ({body['empty_paragraphs']} "
          f"empty, unnumbered) · {body['tables']} tables · {body['oMath']} "
          f"equations · {got.structure['footnotes']['notes']} footnotes · "
          f"{got.structure['endnotes']['notes']} endnotes")
    return 0


def cmd_anchors(args: argparse.Namespace) -> int:
    """Resolve a protocol's anchors: exactly once, in the paragraph named."""
    from .snapshot import read_spec, resolve
    wanted = [*(read_spec(args.spec) if args.spec else []), *args.anchor]
    if not wanted:
        print("docxkit anchors: give a SPEC file or --anchor "
              "[kind@]scope=anchor", file=sys.stderr)
        return 2
    results = resolve(_package(args.docx, read_only=True), wanted,
                      normalize=args.normalize, insertions=args.insertions)
    for r in results:
        print(r.format())
    stops = sum(not r.ok for r in results)
    print(f"{len(results)} anchors: {len(results) - stops} OK, {stops} STOP")
    if args.json:
        write_json(args.json, results)
    return 1 if stops else 0


def _public_surface() -> list[tuple[str, str, str, str]]:
    """(module, name, signature, first docstring line) for the package.

    Read off `__all__` and the objects themselves, so it cannot go
    stale: a curated index of what exists is a second thing to keep
    right, and the reason this command exists is that the first one was
    not kept right either.
    """
    import importlib
    import inspect
    import pkgutil

    import docxkit

    rows: list[tuple[str, str, str, str]] = []
    for info in pkgutil.iter_modules(docxkit.__path__):
        if info.name.startswith("_") or info.name == "cli":
            continue
        try:
            mod = importlib.import_module(f"docxkit.{info.name}")
        except ImportError:                  # pragma: no cover - optional dep
            continue
        for name in sorted(getattr(mod, "__all__", ())):
            obj = getattr(mod, name, None)
            try:
                sig = str(inspect.signature(obj)) if callable(obj) else ""
            except (TypeError, ValueError):  # pragma: no cover - C callables
                sig = ""
            doc = (getattr(obj, "__doc__", None) or "").strip()
            rows.append((info.name, name, sig,
                         doc.splitlines()[0] if doc else ""))
    return rows


def cmd_api(args: argparse.Namespace) -> int:
    """The public surface, by SUBJECT rather than by task.

    64 scripts across the four papers hand-write `<w:bookmarkStart>`
    while a bookmark API sits in `citations`, filed there because
    citations were what first needed one. A module that cannot be FOUND
    is a module that gets rewritten, and the rewrite is worse: the
    hand-rolled version misses the case the supported path handles.
    """
    if not args.topic:
        # The whole surface is ~200 lines and nobody reads it. What a
        # reader wants with no topic is where to LOOK.
        import importlib
        import pkgutil

        import docxkit
        for info in sorted(pkgutil.iter_modules(docxkit.__path__),
                           key=lambda i: i.name):
            if info.name.startswith("_") or info.name == "cli":
                continue
            doc = (importlib.import_module(
                f"docxkit.{info.name}").__doc__ or "").strip()
            first = doc.splitlines()[0] if doc else ""
            print(f"  {info.name:<12}  {first}")
        print("\n  a topic narrows it: docxkit api bookmark")
        return 0
    rows = _public_surface()
    topic = args.topic.casefold()
    # Every field, and each earns it: the SIGNATURE answers "which of
    # these takes a caption" (`exhibit_block`'s summary does not say the
    # word), and the MODULE name answers `docxkit api tables`, which is
    # what a reader who already knows where to look will type.
    hits = [r for r in rows
            if any(topic in field.casefold() for field in r)]
    if not hits:
        print(f"nothing in the public surface mentions {args.topic!r}. "
              f"`docxkit api` with no topic lists every module.")
        return 1
    width = max(len(name) for _m, name, _s, _d in hits)
    for module in sorted({m for m, _n, _s, _d in hits}):
        print(module)
        for _m, name, sig, doc in [r for r in hits if r[0] == module]:
            print(f"  {name:<{width}}  {doc}" if not args.signatures
                  else f"  {name}{sig}\n      {doc}")
    return 0


def cmd_tasks(args: argparse.Namespace) -> int:
    """The margin comments as a work list; --check gates a submission."""
    from .comments import set_done, threads

    parts = _package(args.docx, read_only=not args.done)
    if args.done:
        n = set_done(parts, [i.strip() for i in args.done.split(",")])
        if n == 0:
            print("no comment matched those ids; nothing written")
            return 1
        if not _save(args.docx, parts, "pre_tasks",
                     allow_existing=args.allow_existing_lint):
            return 1
        print(f"marked {n} comment(s) done")
        return 0

    found = threads(parts)
    open_threads = [t for t in found if not t.done]
    print(f"{Path(args.docx).name}  ({len(found)} thread(s), "
          f"{len(open_threads)} open)")
    for t in found:
        if t.done and not args.all:
            continue
        box = "x" if t.done else " "
        head = f"  [{box}] #{t.comment.cid} {t.comment.author}: "
        line = " ".join(t.comment.text.split())[:70]
        print(head + line)
        if t.comment.anchor:
            print(f"        on: {' '.join(t.comment.anchor.split())[:60]!r}")
        for r in t.replies:
            print(f"        re: {r.author}: "
                  f"{' '.join(r.text.split())[:60]}")
    if args.json:
        rows = [{
            "cid": t.comment.cid, "author": t.comment.author,
            "date": t.comment.date, "text": t.comment.text,
            "anchor": t.comment.anchor, "done": t.done,
            "replies": [{"cid": r.cid, "author": r.author, "text": r.text}
                        for r in t.replies],
        } for t in found]
        write_json(args.json, rows)
    if args.check and open_threads:
        print(f"CHECK FAILED: {len(open_threads)} open comment thread(s) - "
              f"a submission should carry none")
        return 1
    return 0


def cmd_count(args: argparse.Namespace) -> int:
    """Bucketed word count — the number a journal cap is phrased in."""
    from .wordcount import count
    counts = count(_package(args.docx, read_only=True), view=args.tracked)
    print(Path(args.docx).name)
    for name, n in counts.as_dict().items():
        print(f"  {name:<11}{n:>8,}")
    print(f"  {'total':<11}{counts.total():>8,}")
    drop = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
    counted = counts.total(exclude=drop)
    if drop:
        print(f"  {'counted':<11}{counted:>8,}  "
              f"(excluding {', '.join(drop)})")
    # Written BEFORE the verdict: the report used to sit after the
    # over-limit `return 1`, so the one run whose numbers a caller most
    # wants to read — the failing one — was the run that produced no
    # file. That is the failure `console.json_default` exists to prevent, in
    # another form: the work all done and the record never written.
    if args.json:
        write_json(args.json, counts.as_dict())
    # the cap applies to whatever is being counted: the exclusion set if
    # one was given, the full total otherwise
    if args.limit is not None and counted > args.limit:
        # `is not None`, not truthiness: `--limit 0` is a real cap that
        # every document exceeds, and it used to read as "no limit set"
        print(f"  OVER the {args.limit:,}-word limit by "
              f"{counted - args.limit:,}")
        return 1
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    """What shape is this manuscript? Run it BEFORE choosing an approach."""
    from .probe import probe
    # a zip with no document.xml died on KeyError — and the parts are
    # PASSED on, or this reads the live path a second time and refuses
    # the moment Word holds it
    parts = _package(args.docx, read_only=True)
    print(probe(args.docx, tuple(args.phrase), parts=parts).report())
    return 0
