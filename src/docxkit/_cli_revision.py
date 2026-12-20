r"""The single-file revision protocol, as commands: ``docxkit revision``.

Split out of ``cli.py`` on 2026-12-20; import from :mod:`docxkit.cli`,
which re-exports every name here. These are the handlers behind
`cli._add_revision_commands` and the printing they share; the protocol
itself is :mod:`docxkit.revision`, imported inside each handler.

``ship`` stays in ``cli.py``: it runs ``build`` and then ``validate``,
two tests rebind ``cli.cmd_revision_build`` under it, and it reads that
name from its own module at call time.
"""
from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from ._cli_common import _SNAPSHOT_NOTE
from .console import write_json
from .errors import HandbackLoss

# --- the single-file revision protocol -------------------------------
#
# These read revision/paper.toml and take no paths, on purpose. Every
# path the protocol needs is derivable from it, and the alternative —
# passing filenames on each call — is exactly how one paper ended up
# with twenty scripts pinned to a manuscript two generations stale.

def _paper(args: argparse.Namespace):  # type: ignore[no-untyped-def]
    from .revision import load_paper
    return load_paper(getattr(args, "paper", None))


def _show_state(label: str, st: object) -> None:
    from .revision import State
    assert isinstance(st, State)
    print(f"  {label:<9} {st.pending} pending -> {st.label.upper()}")
    for part, count in st.by_part.items():
        where = part.split("/")[-1].replace(".xml", "")
        note = "" if where == "document" else \
            "   <- Review>Next SKIPS these, and Simple Markup hides them"
        print(f"      {count:>4} in {where}{note}")
    if st.by_author:
        who = ", ".join(f"{a} ({n})" for a, n in st.by_author.items())
        print(f"      by: {who}")
    if st.word_only:
        # "1 pending" reads as "the author has not finished". For these
        # it also means "and nothing here will ever finish it": accept
        # and reject leave a `w:cellMerge` standing, so the file is a
        # proposal until somebody opens it in Word. Said where the
        # author looks first, because the alternative is a count with no
        # act that clears it (BACKLOG S1, 2026-09-18).
        listed = ", ".join(f"w:{kind} ({n})"
                           for kind, n in sorted(st.word_only.items()))
        print(f"      {listed}: only Word can clear that — accept and "
              f"reject here leave it standing")
    for kind, ids in st.notes_unordered.items():
        # Nothing else says this. The file renders correctly, the counts
        # are right and every text gate passes — and the next Compare
        # rewrites the definitions into document order, which reads as
        # the whole part having moved (81 glyph runs on AFI, blamed on
        # the batch after the one that did it).
        print(f"      {kind} definitions are NOT in document order: "
              f"{', '.join(ids[:6])}{' ...' if len(ids) > 6 else ''}"
              f" — Word's Compare will rewrite them, and the next build "
              f"reads the part as moved")


def _summarize(parts: list[str], *, keep: int = 4) -> str:
    """Part names as a line someone reads rather than skips.

    The first real staleness report listed sixteen, twelve of them
    ``word/fonts/font*.odttf`` from one tick of Word's embed-fonts box,
    on a single line. A directory that contributes more than one part is
    worth one entry.
    """
    folded: dict[str, int] = {}
    for name in parts:
        if "/" in name:                 # a part at the package ROOT has no
            folder = name.rsplit("/", 1)[0] + "/"   # directory to fold into,
            folded[folder] = folded.get(folder, 0) + 1   # and folding it
    out = [name for name in parts       # under "" dropped it from the line
           if "/" not in name or folded[name.rsplit("/", 1)[0] + "/"] == 1]
    out += [f"{folder} ({n} parts)" for folder, n in folded.items() if n > 1]
    out.sort()
    if len(out) <= keep:
        return ", ".join(out)
    return f"{', '.join(out[:keep])}, and {len(out) - keep} more"


def _survey_row(item: object) -> str:
    from .revision import Survey
    assert isinstance(item, Survey)
    marks = []
    if item.state is not None and not item.state.is_truth:
        where = ", ".join(
            f"{n} in {p.split('/')[-1].replace('.xml', '')}"
            for p, n in item.state.by_part.items())
        marks.append(f"{item.state.pending} pending ({where})")
    if item.stale:
        marks.append(f"baseline stale: {_summarize(list(item.stale))}")
    if item.staged:
        marks.append("batch staged in build/")
    if item.locked:
        marks.append("open in Word")
    if item.error:
        marks.append(item.error)
    tail = f"   {' · '.join(marks)}" if marks else ""
    # Say that it truncated. "Coercion or Persuasion? Dete" reads as a
    # name someone typed badly; the ellipsis says the row is short, not
    # the paper.
    name = item.name if len(item.name) <= 32 else item.name[:31] + "…"
    return f"  {item.verdict:<9} {name:<33}{tail}"


def cmd_revision_survey(args: argparse.Namespace) -> int:
    """Every registered paper in one view — `status --all`.

    The protocol is single-paper by design, and with nine papers on it
    the question an author actually has is which of them is waiting.
    Nine `status` invocations was the previous answer.

    Rows worst first, and the exit code is the worst row's — both are
    `revision.survey_exit_code`'s; this prints.
    """
    from .revision import (
        registered,
        registry_path,
        scan,
        survey,
        survey_exit_code,
    )
    for root in args.scan or []:
        found = scan(root)
        print(f"scanned {root}: {len(found)} paper(s)")
    configs = registered()
    if not configs:
        print(f"no papers registered yet ({registry_path()}).\n"
              f"`docxkit revision status --all --scan <FOLDER>` walks a "
              f"folder and adds what it finds;\n`revision init` registers "
              f"a new paper by itself.")
        return 0
    rows = survey(configs)
    rows.sort(key=lambda r: (r.rank, r.name.lower()))
    left = [row for row in rows if row.verdict == "leftover"]
    for row in rows:
        if row.verdict != "leftover":
            print(_survey_row(row))
    papers = len(rows) - len(left)
    print(f"\n  {papers} paper(s) · {registry_path()}")
    if left:
        # One line, not a row each: a scaffold a test left in TEMP is
        # nothing to act on, and 22 of them buried the nine real rows.
        print(f"  {len(left)} leftover(s): registered from TEMP, folder "
              f"since cleaned away — delete their lines from the "
              f"registry, or leave them; they change no exit code.")
    return survey_exit_code(rows)


def cmd_revision_status(args: argparse.Namespace) -> int:
    """Truth or proposal? The one question the layout answers by itself.

    Exit 0 means both: settled AND built on a current baseline. A truth
    whose baseline has drifted exits 4, not 0 — the whole point of a
    non-zero status is to let a script refuse to start a batch, and a
    batch on a stale base is refused by `promote` only after a Word
    Compare has been paid for.

    So a run that could not ASK the second question does not exit 0
    either. With the file open in Word the counts come from a snapshot
    and the drift check cannot run at all; it exits 1 and says which
    answer is missing, rather than printing the two lines that a settled,
    current paper prints.
    """
    if getattr(args, "all", False) or getattr(args, "scan", None):
        return cmd_revision_survey(args)
    from .revision import status
    paper = _paper(args)
    print(f"{paper.name}\n  {paper.working}")
    # Every DECISION here is `revision.status`; this renders it. The
    # locked-file defect below was fixed inside this function on
    # 2026-08-31 and could only be tested through `argv`, with the exit
    # code as the one contract a script could read — which is what the
    # structural review of 2026-09-01 asked to move, command by command.
    report = status(paper)
    st = report.working
    if st.from_snapshot:
        print(_SNAPSHOT_NOTE)
    _show_state("working", st)
    if report.prev is None:
        print("  prev      MISSING - no baseline to compare or reject "
              "against; run `docxkit revision baseline`")
        return report.exit_code
    _show_state("prev", report.prev)
    # The drift check needs the file's SAVED bytes and `drift` reads
    # them directly, so under a lock it raised and the command died —
    # after printing two "0 pending -> TRUTH" lines, which is exactly
    # the shape of a healthy, current baseline. Measured on Aging_Well,
    # 2026-08-30: the same pair, seconds apart, answered "both sides
    # settled" locked and "** baseline STALE: word/ (8 parts) **"
    # closed. The counts are right either way — they come from the
    # snapshot — and it is the missing check that has to be named, not
    # inferred from a warning that did not appear.
    #
    # Exit 1, which is what the lock produced before, so nothing
    # gating on this command changes its mind: what changed is that the
    # reader is told which question went unanswered.
    if not report.drift_checked:
        print("\n  drift     NOT CHECKED - the file is open in Word and "
              "this comparison\n            needs its saved bytes. The "
              "counts above are the snapshot's and\n            are right; "
              "whether prev.docx is still the baseline this paper\n"
              "            grew out of is unknown. Close the file and "
              "re-run.")
        return report.exit_code
    stale = list(report.stale)
    if stale:
        print(f"\n  ** baseline STALE: {_summarize(stale)} differ(s) **")
        print(f"     Both files count 0 pending, and they are not the same "
              f"paper -\n     prev.docx is not what {paper.working.name} "
              f"grew out of. Building a batch\n     on it compares against "
              f"the wrong base. First:\n"
              "       docxkit revision ingest     (what changed, read-only)"
              "\n       docxkit revision baseline   (record it as the new "
              "truth)")
    return report.exit_code


def cmd_revision_doctor(args: argparse.Namespace) -> int:
    """Who else in the repo thinks they know where the manuscript is.

    Exits 2 on a finding, so a migration can gate on it. It has to run
    on a tree that is otherwise GREEN, because that is the state it
    exists to break: the AFI suite that selected a manuscript three
    generations stale was red only by luck, and would have stayed green
    had the two generations agreed on the counts it happened to check.
    """
    from .revision import doctor
    paper = _paper(args)
    found = doctor(paper)
    print(f"{paper.name}")
    print(f"  declared  {paper.working}")
    if not found:
        print("  nothing else in the project selects a manuscript")
        return 0

    keys = [d for d in found if d.kind == "key"]
    patterns = [d for d in found if d.kind == "pattern"]
    literals = [d for d in found if d.kind == "literal"]

    # KEYS and PATTERNS in full, literals counted. The first version
    # printed all of them and AFI answered with 134 lines, three of which
    # mattered; about 130 were spent builders and a shipped replication
    # package, which under the forward-only rule are the record rather
    # than a defect. An unreadable gate is one people switch off.
    if keys:
        print(f"\n{len(keys)} config key(s) within a typo of one the "
              f"protocol reads — a misspelt key takes its\ndefault in "
              f"silence, so the value written here is not the one in "
              f"force.")
        for doubt in keys:
            print(f"  {doubt}")
    if patterns:
        print(f"\n{len(patterns)} PATTERN selection(s) — these name no "
              f"file, so a rename does\nnot break them: they quietly "
              f"select whatever else is on disk.")
        for doubt in patterns:
            print(f"  {doubt}")
    if literals and args.literals:
        print(f"\n{len(literals)} literal selection(s):")
        for doubt in literals:
            print(f"  {doubt}")
    elif literals:
        print(f"\n{len(literals)} literal selection(s) not shown — "
              f"`--literals` to list them.\nA spent builder naming an "
              f"old generation is the record, not a defect;\ndeclare its "
              f"folder under `[doctor] skip` in paper.toml to retire it.")
    return 2


#: The two things a lost link can BE, and they need opposite actions.
#: Reported as one list under the first of these, which is false of the
#: second in every clause — the words did not survive, no script can
#: restore them, and the content layers above did show it: the deletion
#: is in the same report's `text` section a few lines up.
_LOST_EATEN = ("Word does this silently when it collapses a paragraph to "
               "make an edit;\n   the words all survive, so no content "
               "layer above shows it — which is\n   also what lets the "
               "link be rebuilt (`citations.link_all`).")


_LOST_CUT = ("The WORDS are gone too, so this is not Word's doing: the "
             "passage itself\n   was deleted, and that deletion is in the "
             "text section above. Nothing to\n   put back — check each was "
             "meant, then name it with --accept-loss.")


def _say_lost(lost: Sequence[object]) -> None:
    """The LOST block, grouped by whether the words survived."""
    def words(loss: object) -> bool | None:
        return getattr(loss, "words", None)

    print(f"\n== LOST ({len(lost)}) ==")
    groups = [(_LOST_EATEN, [x for x in lost if words(x) is True]),
              (_LOST_CUT, [x for x in lost if words(x) is False]),
              ("", [x for x in lost if words(x) is None])]
    filled = [(why, items) for why, items in groups if items]
    for why, items in filled:
        # Headed only when the list is MIXED, which is the case the one
        # explanation got wrong: a report of 4 links Word ate and 5 the
        # author cut, described as though all 9 kept their words. A list
        # that is all one kind reads better flat.
        if len(filled) > 1:
            kind = ("the words SURVIVE" if why is _LOST_EATEN else
                    "the words are GONE" if why is _LOST_CUT else "structure")
            print(f"   -- {kind} ({len(items)})")
        for loss in items:
            print("   ", loss)
        if why:
            print(f"   {why}")
    print("   `revision baseline` will refuse until these are restored or "
          "named with\n   --accept-loss.")


def _say_deleted(deleted: Sequence[object]) -> None:
    """What went because the batch proposed it — said, never refused."""
    print(f"\n== DELETED BY THE BATCH ({len(deleted)}) ==")
    for loss in deleted:
        print("   ", loss)
    # Not "accepted it whole": the rest of the batch may have been
    # rejected, and what was shown is each of THESE accepted where it
    # was made (review of 2026-10-24).
    print("   The promoted batch deleted these, and the hand-back shows "
          "each deletion\n   accepted where it was made, so they are not "
          "losses: `baseline` records them\n   and does not refuse.")


def cmd_revision_ingest(args: argparse.Namespace) -> int:
    """What did the author change while I was away? (read-only)"""
    from .revision import ingest
    paper = _paper(args)
    report = ingest(paper.working, paper.prev, paper=paper)
    print(f"{paper.name}: {paper.prev.name} -> {paper.working.name}")
    if report.from_snapshot:
        print(_SNAPSHOT_NOTE)

    print("\n== content ==")
    for bucket, items in report.content.items():
        if not items:
            continue
        print(f"-- {bucket} ({len(items)})")
        for item in items[:12]:
            print("   ", str(item)[:200])
        if len(items) > 12:
            print(f"    ... and {len(items) - 12} more")
    if report.untouched:
        print(f"   no differences - {paper.working.name} is still the "
              f"baseline")

    print("\n== package ==")
    if report.added:
        print("   added  :", report.added)
    if report.removed:
        print("   removed:", report.removed)
    print("   changed:", report.changed_parts or "(only save-noise)")
    if report.resaved:
        print(f"   re-saved, meaning unchanged: {report.resaved} part(s)")
    if report.style_edit:
        print("   ** a STYLE-level edit, not just content **")

    if report.lost:
        _say_lost(report.lost)

    if report.deleted:
        _say_deleted(report.deleted)

    if report.relabelled:
        print(f"\n== RE-LABELLED ({len(report.relabelled)}) ==")
        for change in report.relabelled:
            print("   ", change)
        print("   The anchors are intact and still linked, so nothing is "
              "lost and\n   `revision baseline` does not refuse: an author "
              "editing the visible\n   text of a citation is an ordinary "
              "edit, not damage.")
        # …unless the new label does not close what it opens. Then the
        # anchor is fine and the SPAN has reached past its mention, and
        # this section's whole message — nothing is lost — is the one
        # thing that would send a reader past it.
        if odd := [c for c in report.relabelled if c.unbalanced]:
            print(f"\n   BUT {len(odd)} of these left the span "
                  f"UNBALANCED, which is not a re-label:")
            for change in odd:
                print(f"     {change.anchor}: {change.now[:48]!r} carries "
                      f"an unmatched {change.unbalanced!r}")
            print("   The link has reached past its mention — run "
                  "`docxkit citations` for\n   the UNBALANCED SPAN "
                  "findings, and repair the spans before the baseline.")

    print("\n== state ==")
    _show_state("working", report.working_state)
    _show_state("prev", report.prev_state)
    if report.working_state.is_truth and not report.untouched:
        print("\n   The author has accepted everything. Record it as the "
              "new truth:\n     docxkit revision baseline")
    if args.json:
        write_json(args.json, {
            "content": report.content,
            "changed_parts": report.changed_parts,
            "working_pending": report.working_state.pending,
            "lost": [loss.key for loss in report.lost],
            "deleted": [loss.key for loss in report.deleted],
        })
    # HandbackLoss.exit_code: `ingest --check` and the `baseline` refusal
    # report the same finding, so a script reads one number for it
    return HandbackLoss.exit_code if (args.check and report.lost) else 0


def cmd_revision_build(args: argparse.Namespace) -> int:
    """Clean edit -> redline, via Word Compare."""
    from .revision import build
    paper = _paper(args)
    report = build(paper, args.revised, args.out,
                   allow_math_resolve=args.allow_math_resolve,
                   allow_pending_baseline=args.allow_pending_baseline,
                   allow_pending_working=args.allow_pending_working,
                   allow_stale_baseline=args.allow_stale_baseline,
                   resolve_math=not args.keep_math,
                   moves=not args.no_moves,
                   force=args.force,
                   progress=lambda line: print("   ", line))
    out = Path(args.out) if args.out else paper.batch
    print(f"\nbuilt {out} ({report.revisions} revisions)")
    print(f"\nNow run:  docxkit revision validate {out}")
    return 0


def _say_footnotes(report: object) -> None:
    """The footnote half of gate 5, keyed on what was MEASURED.

    `moved_footnotes` finds a shape — a definition Compare emitted as
    one insertion with no matching deletion — and the warning claimed
    the outcome: *"rejecting empties the note, so gate 5 will fail on
    it."* The shape is necessary and not sufficient, and this report's
    own reject-all layer already holds the answer, so the two could
    contradict each other two lines apart. Twice on Aging_Well they did,
    beside a genuine LINKS mismatch, where it reads as a second blocking
    finding and the batch gets thrown away.
    """
    for note in getattr(report, "emptied_footnotes", []):
        print(f"   footnote {note}: the whole note is one insertion with "
              f"no deletion — its REFERENCE moved, so rejecting empties it")
    # The "(… reject-all restores it — not part of this mismatch)" line
    # went on 2026-12-11: the shape is now the WHOLE note inserted, which
    # no reject restores, so it was only ever said of a note with a word
    # added (Month_of_birth R48).


def _say_structure(report: object) -> None:
    """Gate 5's structure lines, and the named cause when one is known
    (`reject_causes`: a bookmark Compare left only on inserted text, the
    body's final paragraph — backlog S2, 2026-11-19)."""
    from .revision import ValidateReport
    assert isinstance(report, ValidateReport)
    for moved in report.structure_diff:
        print(f"   STRUCTURE {moved}: the rejected batch does not "
              f"carry what the baseline does, and it is not a "
              f"character — a move can duplicate a table or drop a "
              f"paragraph's bookmarks, and the text gates see "
              f"neither")
    for cause in report.reject_causes:
        print(f"   CAUSE {cause}")


def _say_glyphs(report: object) -> None:
    """The glyph half of gate 5, with the VIEW it is about named.

    A boolean for a 68,000-character stream says only that SOMETHING
    moved; on AFI the answer was two characters. And which view it is
    about is the rest of the question: Word downgrades U+2212 to a
    hyphen while re-serialising an equation, `build` puts it back in the
    accepted document — the one that ships — and the rejected one keeps
    what Compare wrote. Printing `glyphs: False` without saying so reads
    as a defect in the edit, and it failed three consecutive rounds on a
    manuscript whose author had touched nothing.
    """
    for run in getattr(report, "glyph_diff", []):
        print(f"   GLYPH (reject-all vs baseline) {run}")
    if getattr(report, "glyph_math_only", False):
        print("   every GLYPH above is a math character Word downgrades "
              "when it re-serialises an equation, not an edit: the "
              "ACCEPTED view has them restored and the REJECTED one "
              "does not.")


def _skipped_gates(args: argparse.Namespace, code: int) -> int:
    """Say that `--run-gates` did not get to run them.

    Four paths reach it: a batch built on another baseline (the FIRST
    abort, and the one this function was written for and did not
    cover), a lint failure, a batch Word cannot open, and a `ship`
    whose build half failed. None is a reason to run the paper's own
    checks — the thing under test is unshippable either way — but
    silence after a flag was passed reads as "they ran and were fine",
    which is the one thing it must not read as.

    Called from each return rather than from one exit point, which is
    structurally prone to missing the next one somebody adds. It has
    missed two already.
    """
    if getattr(args, "run_gates", False) and _paper(args).gates:
        print("\n== the paper's own gates ==  NOT run: the ladder aborted "
              "above")
    return code


def _paper_gates(args: argparse.Namespace, report: object) -> None:
    """The paper's OWN gates, after the ladder — listed, or run.

    Separate from the ladder in the output as well as in the code,
    because they answer different questions: everything above is about
    the BATCH, and these are about the paper. Listing them when they
    were not run is deliberate — a list of unrun checks is a reminder,
    and silence reads as "nothing to run".

    What ran lands on `report.gates`, and the verdict is the report's
    (`ValidateReport.exit_code`); this prints as each gate finishes.
    """
    from .revision import ValidateReport
    assert isinstance(report, ValidateReport)
    paper = _paper(args)
    if not paper.gates:
        if getattr(args, "run_gates", False):
            print("\n== the paper's own gates ==  none listed in paper.toml")
        return
    if not getattr(args, "run_gates", False):
        print(f"\n== the paper's own gates ==  {len(paper.gates)} listed, "
              f"NOT run (--run-gates)")
        for command in paper.gates:
            print(f"   · {command}")
        return

    from .revision import run_gates
    print(f"\n== the paper's own gates ==  {len(paper.gates)}, from the "
          f"project root")
    # A heartbeat, because `capture_output` swallows everything the gate
    # prints: a 12-minute pytest suite under a 900s timeout showed an
    # empty terminal, indistinguishable from a hang.
    def say(line: str) -> None:
        print(f"   · {line.removeprefix('gate: ')}", flush=True)

    for gate in run_gates(paper, timeout=args.gate_timeout, progress=say):
        report.gates.append(gate)
        print(f"     [{gate.verdict}] {gate.seconds}s")
        for line in ([] if gate.ok else gate.output.splitlines()):
            print(f"        {line}")
    failed = sum(1 for gate in report.gates if not gate.ok)
    if failed:
        print(f"\n{failed} of {len(paper.gates)} of the paper's gates "
              f"failed.")


def _render(args: argparse.Namespace, paper: object, report: object,
            target: Path) -> None:
    """The eye gate: the anchors asked for, and the equation pages.

    Two sources, one section. `--render ANCHOR` names pages by hand;
    `report.math_anchors` names the pages of the equations the batch
    adds or changes, and a paper renders those by DEFAULT (`[verify]
    render_math`) — the opt-in stayed unused while four defects only a
    page can show went through a green ladder. Never the exit code:
    what a render finds is for a person to read.

    Said aloud when it does NOT run, as `_skipped_gates` says its gates
    did not: under `--no-word` there is no Word to render with, and a
    silence there reads as "no equations changed".
    """
    from .revision import Paper, ValidateReport, render_accepted
    assert isinstance(paper, Paper) and isinstance(report, ValidateReport)
    anchors = list(args.render)
    auto = [a for a in report.math_anchors if a not in anchors]
    if auto and paper.render_math and args.no_word:
        print(f"\n== render ==  {len(auto)} equation page(s) NOT rendered "
              f"(--no-word)")
    elif auto and paper.render_math:
        anchors += auto
    if not anchors:
        return
    why = (f" — {len(auto)} for equations the batch adds or changes"
           if auto and paper.render_math and not args.no_word else "")
    print(f"\n== render ==  {len(anchors)} anchor(s), accepted view{why}")
    try:
        made = render_accepted(target, anchors)
    except ImportError as exc:
        # The reader is an optional extra. Not a failure of the batch —
        # the ladder above has spoken — but not silence either.
        print(f"   not rendered: {exc}")
        return
    for anchor, png in made.items():
        print(f"   {anchor!r} -> {png.name}" if png
              else f"   {anchor!r}: on no page — check the wording")


def cmd_revision_validate(args: argparse.Namespace) -> int:
    """The gate ladder. Gate 5 is the one that proves reviewability.

    Every DECISION here is `revision.validate`'s — which gate stopped
    the ladder (`ValidateReport.aborted`) and what a script is told
    (`ValidateReport.exit_code`); this prints. One precondition stays:
    a batch that is not there is not a batch the ladder can be asked
    about.
    """
    from . import guard as _g
    from .revision import state, validate
    paper = _paper(args)
    target = Path(args.batch) if args.batch else paper.batch
    base = Path(args.baseline) if args.baseline else paper.prev
    if not target.exists():
        # A TRUTH state is the normal state of a paper between rounds,
        # and there is no batch in it. The raw `cannot read …batch.docx:
        # [Errno 2]` reads as a broken installation or a lost file
        # rather than as "there is nothing pending" — it cost a real
        # detour on Life_Expectancy, whose round-2 protocol listed this
        # command as a PRECONDITION to be run green before any edit.
        # The protocol author reasonably assumed a gate ladder could be
        # run on a clean paper.
        here = state(paper.working) if paper.working.exists() else None
        print(f"no batch to validate: {target} is not there.")
        if here is not None:
            print(f"{paper.working.name} holds {here.pending} pending "
                  f"revision(s) — {here.label}.")
        print("`docxkit revision status` is the check for a paper between "
              "rounds; `revision build` is what makes a batch.")
        return 3
    # Timed HERE rather than in `revision.validate`, which takes two
    # paths and never sees a Paper — so it has neither a root to record
    # into nor the paper's opt-out. This is the layer that resolved
    # both. Same for `ingest`, and for the same reason.
    from .revision import _timing
    with _timing.session("validate", paper):
        report = validate(target, base if base.exists() else None,
                          use_word=not args.no_word,
                          word_deadline=paper.word_deadline or None)

    print(f"{target.name}")
    if report.stamp_describes_batch is False:
        # First, because it is about the file as a whole and `promote`
        # refuses on it — a PASS below would otherwise be the last word.
        print(f"== stamp ==  {target.name} has changed since `revision "
              f"build` stamped it")
        print("   the gates below read it as it is; `promote` will refuse "
              "it until the change is accounted for. A docxkit tool pass "
              "(relink, glyph repair): `docxkit revision restamp --why "
              "\"...\"`. A Word session: rebuild.")
    if report.aborted == "baseline":
        print(f"== baseline ==  {target.name} was NOT built on {base.name}")
        print(f"   it says it was built on {report.built_on[:16]}, and "
              f"{base.name} is {_g.sha256(base)[:16]}")
        print("   every gate below compares the two, so the whole ladder "
              "would describe a batch nobody is working on. Rebuild on "
              "this baseline — or, if the last build was REFUSED, delete "
              "the stale batch first.")
        code = _skipped_gates(args, report.exit_code)
        print("\nVERDICT: FAIL")
        return code
    print("== lint ==", "clean" if not report.lint
          else f"{len(report.lint)} problem(s)")
    for problem in report.lint:
        print("   FAIL:", problem)
    if report.aborted == "lint":
        print("\nABORT before Word - fix lint first.")
        return _skipped_gates(args, report.exit_code)
    print("== counts ==", report.counts)
    if report.aborted == "word":
        print("== Word ==  FAILED (corrupted):", report.word_error)
        return _skipped_gates(args, report.exit_code)
    if report.word_opened:
        # "in the body" is not a hedge: Word's Revisions collection walks
        # the main story, so a footnote-only batch reads 0 here while the
        # package count above says 25. Two numbers, both true, and the
        # unlabelled one read as "Compare produced nothing".
        print(f"== Word ==  opened, {report.word_revisions} revision "
              f"group(s) in the body")
    print("== accept-all ==", report.accepted)
    if report.empty_shells:
        print("   ** WARNING: empty OMML shells after accept **")
    if report.lost_parts:
        print(f"== parts ==  {len(report.lost_parts)} in the baseline and "
              f"NOT in the batch")
        for part in report.lost_parts:
            print(f"   LOST {part}")
        # Named at the layer the reader is STANDING on. This is
        # `revision validate`, so the paper is on the protocol and the
        # protocol drives the carry: pointing at `restore_parts` sent a
        # second session two floors down to write a per-paper script
        # for a paper that was already using `[batch] carry` three
        # lines above where it was looking (2026-08-24). The function
        # is the mechanism; the config is the instruction.
        print("   Word's Compare rebuilds rather than annotates and drops "
              "what it will not carry; promote would copy this batch over "
              "the manuscript, so the part goes with it.\n"
              "   Add it to [batch] carry in paper.toml and rebuild. The "
              "build then restores the part WITH its Content-Types "
              "override, a relationship on an id free in the target, and "
              "— for a header or footer — the section reference that puts "
              "it on the page. Copying the file alone is enough for some "
              "parts and not others: a footer restored without its sectPr "
              "reference is present, referenced by nothing, on no page, "
              "and this gate goes green because the file is there.")
    if report.hidden_markup:
        print(f"== view ==  the batch opens with revisions HIDDEN: "
              f"{report.hidden_markup}\n"
              "   A reader sees a clean-looking manuscript. Rebuild with "
              "this docxkit — `tracked.build` removes the setting — or "
              "run `hygiene.show_markup` over the batch.")
    if report.reject_matches_baseline is not None:
        verdict = "OK" if report.reject_matches_baseline else "MISMATCH"
        print(f"== reject-all == baseline ?  {report.reject_detail} "
              f"-> {verdict}")
        if report.bookmarks_judged is False:
            print("   bookmarks the rejected batch GAINED were not judged: "
                  "its stamp predates the record of what the clean copy "
                  "added, and without it every gain looks explained. "
                  "Rebuild to judge them.")
        if not report.reject_matches_baseline:
            print("   the batch is NOT fully reviewable: rejecting "
                  "everything does not restore the baseline")
            # Three booleans do not say whether the batch is salvageable
            # or has to ship clean, which is the decision waiting on
            # them — and finding out cost a bespoke difflib script.
            _say_footnotes(report)
            for u in report.reject_diff:
                print(f"   {u}")
            _say_glyphs(report)
            _say_structure(report)
            for link in report.lost_links:
                print(f"   LINK LOST {link}: the baseline has this "
                      f"hyperlink and the rejected batch does not — it "
                      f"went with no tracked change around it, so "
                      f"rejecting everything cannot bring it back")
            for link in report.retargeted_links:
                print(f"   LINK RETARGETED {link}: the rejected batch "
                      f"carries this link, with the same words, under a "
                      f"new anchor — a bookmark renamed outside the "
                      f"tracked changes, not a link lost")
    if report.accept_paths_agree is not None:
        print("== XML accept == Word accept ?",
              "OK" if report.accept_paths_agree else "MISMATCH")
    _render(args, paper, report, target)
    # The paper's own gates are listed (or run) by `_paper_gates` below,
    # in ONE section rather than two: this used to print its own "run
    # these too" list, so with --run-gates the reader got the commands
    # once as a reminder and again with their verdicts.
    # The verdict is printed AFTER the paper's gates and reflects them.
    # It used to print here, before `_paper_gates` ran, so a run whose
    # paper gates failed said "VERDICT: PASS" and then exited 5 — and
    # both the log template and the README treat that line as the
    # answer.
    _paper_gates(args, report)
    print("\nVERDICT:", "PASS" if report.exit_code == 0 else "FAIL")
    return report.exit_code


def cmd_revision_promote(args: argparse.Namespace) -> int:
    """Put a validated batch onto the manuscript, lock- and hash-guarded."""
    from .revision import promote
    paper = _paper(args)
    report = promote(paper, args.batch, args.base)
    # The hash, so that "the promoted file differs from the batch" can
    # be settled by re-hashing rather than by reading paragraphs — which
    # is how a promote was once filed as rewriting one (see `promote`).
    from .guard import sha256
    print(f"promoted {report.promoted.name} -> {report.onto.name} "
          f"(sha256 {sha256(report.onto)[:16]}, the batch's own bytes)")
    if report.stamp is not None:
        print(f"stamp carried beside it: {report.stamp.name}")
    print(f"rescue copy of the previous live file: "
          f"{report.rescue.relative_to(paper.root)}")
    print(f"redline kept (never pruned): "
          f"{report.redline.relative_to(paper.root)}")
    if report.pruned:
        print(f"pruned {len(report.pruned)} older rescue(s), keeping "
              f"{paper.rescue_keep}")
    for path in report.unpruned:
        print(f"could not remove {path.name} (something holds it): it "
              f"stays, and the next promote tries again")
    print(f"\n{report.onto.name} is now a PROPOSAL. The author adjudicates "
          f"it in Word;\nthis tool never accepts on their behalf.")
    return 0


def cmd_revision_restamp(args: argparse.Namespace) -> int:
    """A docxkit tool changed the batch after `build`: say so in its stamp.

    `guard.restamp` for a paper's cycle, which had to import `guard` to
    get past `promote`'s refusal (DSI, 2026-09-16). Refuses a batch with
    no stamp: there is no build record to amend, and an unstamped batch
    promotes without one.
    """
    from . import guard as _g
    paper = _paper(args)
    target = Path(args.batch) if args.batch else paper.batch
    if not target.is_file():
        print(f"no batch to restamp: {target} is not there.")
        return 3
    said = _g.describes(target)
    if said is None:
        print(f"{target.name} has no readable stamp beside it, so there is "
              f"no build record to amend — and an unstamped batch promotes "
              f"without one. Nothing written.")
        return 1
    if said:
        print(f"{target.name} is the bytes its stamp describes; nothing to "
              f"restamp.")
        return 0
    stamp = _g.restamp(target, why=args.why)
    print(f"restamped {target.name} (sha256 {_g.sha256(target)[:16]}): "
          f"{args.why}")
    print(f"the repair is recorded in {stamp.name}; `revision promote` "
          f"will carry it beside the manuscript.")
    return 0


def cmd_revision_withdraw(args: argparse.Namespace) -> int:
    """Take back a promoted proposal the author has not opened."""
    from .revision import withdraw
    paper = _paper(args)
    report = withdraw(paper, why=args.why)
    print(f"withdrew {report.withdrawn.name}: {report.onto.name} is the "
          f"baseline again ({paper.prev.name}'s bytes)")
    print(f"the proposal stays on record: "
          f"{report.withdrawn.relative_to(paper.root)}")
    if report.removed_batch:
        print(f"unstaged {paper.batch.name}, which was that proposal")
    print("\nBuild the replacement and promote it as usual.")
    return 0


def cmd_revision_rescues(args: argparse.Namespace) -> int:
    """List the undo copies, and optionally thin them."""
    from .revision import prune_rescues, rescues
    paper = _paper(args)
    if args.prune is not None:
        gone = prune_rescues(paper, args.prune)
        for path in gone:
            print(f"  removed {path.name}")
        print(f"pruned {len(gone)}, keeping {max(0, args.prune)}")
        return 0
    found = rescues(paper)
    if not found:
        print(f"no rescue copies in {paper.rescue_dir}")
        return 0
    print(f"{paper.rescue_dir}  (keeping {paper.rescue_keep})")
    for path in found:
        print(f"  {path.name:<44} {path.stat().st_size:>9,} bytes")
    return 0


def cmd_revision_redlines(args: argparse.Namespace) -> int:
    """List the kept redlines: what each batch actually proposed."""
    from .revision import redlines
    paper = _paper(args)
    found = redlines(paper)
    if not found:
        print(f"no redlines in {paper.redline_dir}")
        print("Kept from the first promote after docxkit learned to keep "
              "them; a paper whose batches all predate that has none.")
        return 0
    print(f"{paper.redline_dir}  (never pruned)")
    for path in found:
        print(f"  {path.name:<46} {path.stat().st_size:>9,} bytes")
    print(f"\n{len(found)} redline(s). Each is the batch as the author was "
          f"handed it — open one to see what a round proposed, including "
          f"what was rejected.")
    return 0


def _loss_tokens(chunk: str) -> list[str]:
    """The tokens of one ``--accept-loss`` value.

    A note is named by its text, and a note's text has commas in it. Split
    on every comma, "footnote:Of these, 771 are observed …" became two
    tokens, and baseline refused the second as a loss that never happened
    (Month_of_birth R41, BACKLOG S4 2026-11-29). Anchors and keys hold no
    spaces, so the documented ``A,B`` list still splits.

    WHICH comma separates is defined beside the code that prints the
    flag (`revision._losses._LIST_COMMA_RE`), so the two cannot differ.
    """
    from .revision._losses import _LIST_COMMA_RE
    return [t.strip() for t in _LIST_COMMA_RE.split(chunk) if t.strip()]


def cmd_revision_baseline(args: argparse.Namespace) -> int:
    """The author accepted: record the manuscript as the new truth."""
    from .revision import baseline
    paper = _paper(args)
    # Both forms, and mixtures of them: one flag per loss (what the
    # refusal prints, one line each) and one comma-separated list (what
    # the help has always documented).
    accepted = tuple(t for chunk in (args.accept_loss or [])
                     for t in _loss_tokens(chunk))
    report = baseline(paper, force=args.force, accept_loss=accepted,
                      repair_math=args.repair_math, note=args.note,
                      log=not args.no_log)
    for token in accepted:
        print(f"  accepted loss: {token}")
    for loss in report.deleted:
        print(f"  deleted by the batch: {loss}")
    print(f"baseline updated: {report.prev}")
    if report.verdict is not None and report.row:
        print(f"\nlogged: {report.row.strip()}")
    elif report.verdict is not None:
        print("\nlog.md has no batch table to append to — record this "
              "round by hand:\n"
              f"  {report.verdict.summary()} · {report.verdict.outcome}")
    return 0


def cmd_revision_init(args: argparse.Namespace) -> int:
    """Scaffold the layout around a manuscript that has not migrated."""
    from .revision import _CONFIG, _DIR, init
    from .revision._registry import listed, refusal
    source = Path(args.source).resolve()
    root = Path(args.root).resolve() if args.root else source.parent
    # Asked BEFORE the call: afterwards the config exists either way, and
    # what a reader needs to know is which of the two things happened.
    rewrite = (root / _DIR / _CONFIG).is_file()
    paper = init(root, args.source, working=args.working or "",
                 name=args.name or "", author=args.author,
                 language=args.language, attic=args.attic, force=args.force)
    adopted = paper.working == source
    # `init` registers the paper, and `register` refuses one under TEMP
    # with a False that `init` has nowhere to put. Said here, under the
    # first line, or the paper is scaffolded, reported done, and absent
    # from `status --all` with nothing on screen to say why. Asked of the
    # REGISTRY first: a paper it already lists is listed, whatever the
    # TEMP rule would refuse today (review of 2026-11-01).
    unlisted = "" if listed(paper.config) else refusal(paper.config)
    print(f"updated {paper.config}" if rewrite
          else f"scaffolded {paper.config.parent}")
    if unlisted:
        print(f"  NOT REGISTERED: {unlisted}")

    if rewrite:
        kept = paper.config.parent
        saved = sorted((kept.glob(f"{paper.config.stem}_pre_init*"
                                  f"{paper.config.suffix}")),
                       key=lambda p: p.stat().st_mtime)
        print(f"  the paper   : {paper.working}")
        print("  only the keys you gave were rewritten; every other key, "
              "section\n  and comment is unchanged, and log.md and "
              "build/prev.docx were not\n  touched — they are the paper's "
              "history and its baseline.")
        # Unguarded on purpose. `rewrite` IS `config.exists()`, read
        # before the call, and `init` backs the config up under exactly
        # that condition — so by the time this prints there is always one
        # to name. It was `if saved:` until 2026-08-24, which is a branch
        # nothing can take: the third dead guard this package has grown
        # out of a construction invariant, and the first found by a
        # COVERAGE floor rather than by a mutation sweep, because a
        # branch that cannot be taken is exactly a floor that cannot be
        # reached.
        print(f"  previous config: {saved[-1].name}")
        return 0

    print(f"  the paper   : {paper.working}"
          f"{'  (adopted in place — not copied)' if adopted else ''}")
    print("  build/prev.docx (baseline, same bytes)")
    if adopted:
        print("\nYour file keeps its name and its folder; revision/ holds the "
              "machinery\nonly. paper.toml is the one line that says where "
              "the paper is.")
        return 0
    print(f"\n{source.name} was COPIED, not moved: it is still in "
          f"{source.parent}\nand nothing reads it any more. Retire it to the "
          "record once the paper's\nown gates pass against the new location.")
    return 0
