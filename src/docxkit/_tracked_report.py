"""What a build did, and the refusals that read it.

Split out of ``tracked.py`` on 2026-09-11; import from
:mod:`docxkit.tracked`. :class:`BuildReport` is what :func:`tracked.build`
fills in phase by phase and hands back; :func:`_refuse_accept_side` is
the accept-side gate's voice — three questions about the ACCEPTED view,
kept together because the answer to all three is the same: that view
is what the author reads, so a difference there is not a note to print
and continue past.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import NamedTuple

from . import footnotes as _footnotes
from ._report import Finding, Severity, blocking_of
from ._tracked_gates import Unaccepted, Untracked
from .errors import PackageError

#: How to build the file anyway — and the warning that goes with it.
#:
#: It used to say "Pass accept_check=False", which is a Python keyword
#: argument. The CLI's flags are `--allow-math-resolve`,
#: `--allow-stale-baseline`, `--keep-math`, `--allow-pending-baseline`
#: and `--force`, none of which is it, so a CLI reader had been told to
#: do something the CLI does not offer — and the honest workaround,
#: writing a throwaway script that imports `docxkit.revision`, is the
#: thing the CLI exists to avoid.
#:
#: The second sentence is the half worth keeping. Met 2026-08-29 on
#: Life_Expectancy, where the refusal was RIGHT — two unterminated
#: bookmarks Compare would have dropped — and the repair was to fix the
#: manuscript, not to bypass the gate.
#:
#: And a caller passing a `policy` turns the switch off IN the policy —
#: ``dataclasses.replace(policy, accept_check=False)`` — since a switch
#: passed beside a policy that disagrees with it is refused (review of
#: 2026-12-15: the advice was a TypeError for exactly those callers).
_ACCEPT_ESCAPE = (
    "To build it anyway and look at it, call `tracked.build(..., "
    "accept_check=False)` from Python — with a `policy`, "
    "`dataclasses.replace(policy, accept_check=False)`; the CLI has no "
    "flag for this on purpose. The refusal is usually right, and the "
    "repair is usually in the manuscript rather than in the switch.")

#: The reject side's way out, said the same way.
_REJECT_ESCAPE = (
    "Pass reject_check=False — with a `policy`, "
    "`dataclasses.replace(policy, reject_check=False)` — to build the "
    "file anyway and inspect it.")

#: The same sentence for the LINT gate, which had no escape at all.
#:
#: Found by the refusal audit of 2026-09-18: it named no action, no
#: command and no switch, and unlike its three siblings it took no
#: parameter either, so there was nothing to pass even from Python —
#: and a refused build writes nothing, so it left not so much as an
#: artefact to look at. Measured over 400 real manuscripts, 20 carry a
#: finding of a class no docxkit verb repairs (empty `m:oMath` shells,
#: empty `w:ins`/`w:del`), which is how reachable the dead end was.
#:
#: What the escape COSTS is spelled out rather than implied, because
#: this gate's claim is the strongest one in the build: not that the
#: deliverable is wrong, but that Word will refuse to open it.
_LINT_ESCAPE = (
    "To build it anyway and look at it, call `tracked.build(..., "
    "lint_check=False)` from Python — with a `policy`, "
    "`dataclasses.replace(policy, lint_check=False)`; the CLI has no "
    "flag for this on purpose. What that costs is this gate's whole "
    "claim: the package "
    "may be one Word will not open at all, and the findings above are "
    "the classes that say so here rather than in a dialog on a "
    "reader's screen.")


def _also_unaccepted(report: BuildReport) -> str:
    """The paragraphs, when the ANCHOR refusal fires ahead of them.

    An anchor does not go missing on its own: it goes with the words
    that carried it. On Aging_Well (2026-08-31) a scored move truncated
    a paragraph in the accepted view — a clause, a link and the sentence
    after it — and the build refused with `link LOST on accept: ->
    Ravallion2011`, which names the smallest visible symptom of it. The
    reader spends the round on the link.

    So when both findings are present, the anchor refusal carries the
    paragraphs too, and names the switch that fixed that case.
    """
    if not report.unaccepted:
        return ""
    listed = "\n  ".join(str(u) for u in report.unaccepted)
    return (f"\n{len(report.unaccepted)} paragraph(s) also differ, and they "
            f"are the finding to read first — an anchor goes missing with "
            f"the words that carried it:\n  {listed}\n"
            f"Word's move detection can truncate a paragraph it scored as "
            f"moved. If this round relocated a passage, rebuild with "
            f"moves=False (`revision build --no-moves`) before looking "
            f"anywhere else. ")


def _refuse_accept_side(report: BuildReport, revised: str, *,
                        math_only: bool = False) -> None:
    """Raise for whatever the ACCEPTED view does not reproduce.

    Three questions about one view, kept together because the answer to
    all three is the same: the accepted document is what the author
    reads, so a difference there is not a note to print and continue
    past. They are separate checks because each is blind to the others —
    the text comparison cannot see an anchor, the anchor comparison
    cannot see a number, and neither reads `m:t`.

    `math_only` runs the last of them alone, because the equations can
    only be judged after the glyph restore.
    """
    if not math_only and report.accepted_losses:
        listed = "\n  ".join(report.accepted_losses)
        raise PackageError(
            f"accepting every revision LOSES anchors the clean copy "
            f"has:\n  {listed}\n"
            f"A bookmark and a hyperlink carry no text, so the paragraph "
            f"comparison beside this one cannot see them go, and they "
            f"are present in the redline as built — inside a deletion, "
            f"until the author accepts it. " + _also_unaccepted(report)
            + _ACCEPT_ESCAPE)
    if not math_only and report.orphan_notes:
        listed = "\n  ".join(str(o) for o in report.orphan_notes)
        raise PackageError(
            f"accepting every revision leaves {len(report.orphan_notes)} "
            f"note definition(s) with nothing referencing them:\n  "
            f"{listed}\n"
            f"The marker was deleted and the words were not, so the note "
            f"is in the file and on no page. Delete the note in the CLEAN "
            f"copy — reference and definition together, which is what "
            f"Word does when you delete the marker — and rebuild. "
            + _ACCEPT_ESCAPE)
    if not math_only and report.unaccepted:
        listed = "\n  ".join(str(u) for u in report.unaccepted)
        raise PackageError(
            f"accepting every revision does NOT reproduce {revised} — "
            f"{len(report.unaccepted)} paragraph(s) differ, so the "
            f"deliverable the author reads is not the document this "
            f"redline was built from:\n  {listed}\n"
            f"Word rewriting content while it derives the redline is the "
            f"usual cause, and the reject-all gate cannot see it: "
            f"rejecting deletes the insertion the damage is inside. "
            + _ACCEPT_ESCAPE)
    if not math_only and report.furniture:
        listed = "\n  ".join(report.furniture)
        raise PackageError(
            f"the redline does not print the page furniture of {revised}:"
            f"\n  {listed}\n"
            f"Compare drops headers and footers and renumbers the one it "
            f"keeps, so a part carried back by name can land on another "
            f"type's reference (Month_of_birth R33: the PAGE footer became "
            f"the even one). No text gate reads a footer. Check [batch] "
            f"carry lists every header/footer the parts gate called LOST. "
            + _ACCEPT_ESCAPE)
    if report.accepted_math:
        listed = "\n  ".join(report.accepted_math)
        raise PackageError(
            f"accepting every revision does not reproduce the EQUATIONS "
            f"of {revised}:\n  {listed}\n"
            f"Word's Compare diffs inside an inline m:oMath at character "
            f"level, so a changed number can come out as the old digits "
            f"with the new ones inserted beside them. Apply the math "
            f"edit to the built batch instead. " + _ACCEPT_ESCAPE)


@dataclass(frozen=True)
class BuildPolicy:
    """Which of `tracked.build`'s findings REFUSE to publish, as one value.

    The five switches `build` has always taken, which turn off a REFUSAL
    and never the check: the findings are computed and reported either
    way. They were ten booleans among twenty parameters, and three
    callers each spelled out the same combination (REVIEW_2026-11-20
    #1), so the combinations have names:

    * :data:`DIRECT` — a paper calling `build` itself: every gate refuses.
    * :data:`PROTOCOL` — `revision build`: the reject side is REPORTED and
      left to `revision validate`, which can see a moved footnote
      reference that makes an unrejectable paragraph legitimate.
    * :data:`PROBE` — `compare-probe`: nothing refuses, the deliverable
      is always written, Word is not asked to reopen it.

    ``dataclasses.replace(PROTOCOL, force=True)`` for one change.
    """

    reject_check: bool = True
    accept_check: bool = True
    lint_check: bool = True
    verify_in_word: bool = True
    force: bool = False


DIRECT = BuildPolicy()
PROTOCOL = BuildPolicy(reject_check=False)
PROBE = BuildPolicy(reject_check=False, accept_check=False,
                    lint_check=False, verify_in_word=False, force=True)


#: The report's lists that `build` REFUSES on under its default
#: switches, in the order it asks them, each with the word a report
#: prints before one of its items. The one place that says which lists
#: block: the report itself has no verdict, so every reader that wants
#: one re-derived it, and `docxkit compare-probe` re-derived five of
#: these seven — "both views reproduce their documents", exit 0, over
#: an accept that lost a link or orphaned a note, the two losses the
#: build treats as fatal (REVIEW_2026-09-28 §2). Every other list field
#: is named in `ADVISORY`, and a test holds the two to the class, so a
#: new list has to be put on one side or the other.
BLOCKING: tuple[tuple[str, str], ...] = (
    ("lint", "LINT"),
    ("structure_diff", "STRUCTURE"),
    ("accepted_structure", "ACCEPTED_STRUCTURE"),
    ("unrejectable", "UNREJECTABLE"),
    ("unrejectable_links", "UNREJECTABLE_LINK"),
    ("unrejectable_glyphs", "UNREJECTABLE_GLYPH"),
    ("accepted_losses", "ANCHOR"),
    ("orphan_notes", "ORPHAN"),
    ("unaccepted", "UNACCEPTED"),
    ("furniture", "FURNITURE"),
    ("accepted_math", "MATH"),
)

#: The lists a build reports and never refuses on: what it repaired,
#: carried back, or could only note. See `BLOCKING`.
ADVISORY: tuple[str, ...] = (
    "suppressed", "dropped", "carried", "carried_from_baseline",
    "carried_properties", "shown_markup", "restored_glyphs",
    "declined_glyphs", "display_lost", "accepted_extras",
    "returned_spaces",
    "replanted_bookmarks", "replanted_elsewhere", "hoisted_links",
    "deduped_comments", "uncommented", "repair_breaks", "phases",
)

#: The advisory lists that want a person's LOOK — a Word call that
#: failed and was skipped, a thing Compare dropped, a change no balloon
#: explains — rather than a note of a repair made. `phases` is timing,
#: not a finding, and is left out.
_WARNINGS = frozenset({"suppressed", "dropped", "declined_glyphs",
                       "display_lost", "accepted_extras", "uncommented",
                       "repair_breaks", "replanted_elsewhere"})


class BuildReport:
    """What a redline build did, and how long each phase took."""

    def __init__(self) -> None:
        #: Every pending revision the built package carries, of every
        #: kind and in every text-bearing part. Word's own
        #: `Revisions.Count` — which is what this used to hold — walks
        #: the MAIN STORY only, so a batch of 25 footnote formatting
        #: revisions reported 0 and read as a Compare that had failed.
        #: Kept beside it as `body_revisions`, labelled, because the two
        #: disagreeing is worth seeing rather than resolving silently.
        self.revisions = 0
        self.body_revisions = 0
        self.math_resolved = 0
        #: Revisions that TOUCH an equation and were left tracked because
        #: they are not of it. Accepting these is what cost LI7 315
        #: revisions — see :func:`_accept_math_via_equations`.
        self.math_kept = 0
        self.comments_added = 0
        self.unclassified = 0
        #: What a classified build's balloons cannot reach — moves,
        #: property-only changes, revisions in notes or headers — said in
        #: words (`comments._unreachable`). The classifier was never
        #: asked about these, and "unclassified: 0" read as though it had
        #: been (review of 2026-10-24).
        self.uncommented: list[str] = []
        self.comments_total = 0
        self.verified_comments: int | None = None
        self.verified_revisions: int | None = None
        #: What Word refused to do. Every COM call here is wrapped in a
        #: suppression because one hostile revision must not abort a
        #: 1400-revision build — but suppressing SILENTLY let a
        #: half-finished build report success-shaped numbers, so what
        #: was swallowed is recorded and printed.
        self.suppressed: list[str] = []
        #: What Word's Compare removed rather than carried over — parts,
        #: bookmarks, links. See :func:`compare_collateral`. Advisory:
        #: some of it is legitimate tidying, and only a person can tell.
        self.dropped: list[str] = []
        #: What the offline lint found in the assembled package — the
        #: "Word says the file is corrupted" classes, caught before
        #: anything is written. Always computed, like the two gates
        #: below: `lint_check` turns off the REFUSAL, not the check, so
        #: a build that asked for the artefact still carries the reason
        #: it was refused.
        self.lint: list[str] = []
        #: Paragraphs a reject-all does not restore. Always computed, so
        #: the report carries the finding either way; NOT advisory when
        #: `reject_check` is on, which is the default — the build then
        #: refuses to publish while this is non-empty.
        self.unrejectable: list[Untracked] = []
        #: Links a reject-all does not give back as the original has
        #: them — lost, retargeted or gained — from the reject side's one
        #: text judge, :func:`docxkit.tracked.reject_text`, which
        #: `revision validate` asks too. Refused with `reject_check`; a
        #: direct build had no link judge until 2026-12-15, and published
        #: a redline whose Reject All lost one.
        self.unrejectable_links: list[str] = []
        #: Text parts whose CHARACTERS a reject-all does not give back,
        #: once Word's own downgrade inside an equation is taken out —
        #: an equation changed with no revision on it. Asked only of a
        #: build that resolved no math: an accepted math revision is one
        #: the author was never offered, by design, and the math pass
        #: says how many. Refused with `reject_check`.
        self.unrejectable_glyphs: list[str] = []
        #: Paragraphs an accept-all does not reproduce from the CLEAN
        #: copy. Always computed, and not advisory while `accept_check`
        #: is on: a defect Compare baked into an insertion is invisible
        #: to `unrejectable`, because rejecting deletes the insertion
        #: before that comparison happens. See :func:`unaccepted`.
        self.unaccepted: list[Unaccepted] = []
        #: The glyph-less carriers — tables, rows, section breaks by
        #: count, bookmarks by NAME — that the REJECTED view does not
        #: carry as the original does. See
        #: :func:`docxkit.tracked.reject_structure`. Refused with
        #: `reject_check`.
        self.structure_diff: list[str] = []
        #: The same carriers, of the ACCEPTED view against the clean copy
        #: (:func:`docxkit.tracked.accept_structure`). A list of its own
        #: since 2026-12-15: its lines were prefixed ``accepted:`` into
        #: `structure_diff` and refused only under `reject_check`, which
        #: `revision build` turns off — and no later gate reads that view.
        #: Refused with `accept_check`.
        self.accepted_structure: list[str] = []
        #: Equations the ACCEPTED view does not reproduce from the
        #: clean copy. Refused with `accept_check`. See
        #: :func:`accepted_math`.
        self.accepted_math: list[str] = []
        #: Display equations the accepted view no longer sets where the
        #: clean copy does — Compare drops ``m:oMathPara``. Reported,
        #: never refused. See :func:`display_lost`.
        self.display_lost: list[str] = []
        #: Bookmarks the ACCEPTED view keeps that the clean copy deleted;
        #: never refused, because the reject side needs them. See
        #: :func:`accepted_extras`.
        self.accepted_extras: list[str] = []
        #: Headers and footers the ACCEPTED view prints differently from
        #: the clean copy, section by section and type by type. Refused
        #: with `accept_check`. See :func:`docxkit.hygiene.furniture_changes`.
        self.furniture: list[str] = []
        #: Bookmarks and internal links the CLEAN copy has and the
        #: ACCEPTED view does not. Refused with `accept_check`, because
        #: the accepted view is the deliverable. See
        #: :func:`accepted_losses`.
        self.accepted_losses: list[str] = []
        #: Note definitions the ACCEPTED view keeps with nothing left
        #: pointing at them, and words still in them: a footnote whose
        #: marker went and whose text stayed, which renders nowhere and
        #: reads as lost. The empty shells accepting leaves behind are
        #: pruned instead — see :func:`_simulate` and
        #: :func:`docxkit.footnotes.orphans`.
        self.orphan_notes: list[_footnotes.Orphan] = []
        #: Part-trees Compare dropped and the build put BACK — the
        #: customXml data store, by default. See
        #: :func:`docxkit.hygiene.restore_parts`.
        self.carried: list[str] = []
        #: Part-trees neither the redline NOR the clean copy still has,
        #: taken from the BASELINE. Named apart from `carried` because
        #: it is a different sentence: this build went back a version
        #: for these, and that is the one case where an author might
        #: want to look. See the note on the fallback in `build`.
        self.carried_from_baseline: list[str] = []
        #: Core properties Compare's regenerated ``docProps/core.xml``
        #: no longer carried, and the build copied back by VALUE. See
        #: :func:`docxkit.hygiene.carry_properties`.
        self.carried_properties: list[str] = []
        #: View settings Word persisted from the Compare window, which
        #: would have opened the redline with its markup hidden. See
        #: :func:`docxkit.hygiene.show_markup`.
        self.shown_markup: list[str] = []
        #: Math runs whose glyph Word flattened while rewriting the
        #: OMML, put back from what a source really spells. See
        #: :func:`docxkit.hygiene.restore_math_glyphs`.
        self.restored_glyphs: list[str] = []
        #: Equations left as Word flattened them because the sources
        #: spell them more than one way and the build holds none of
        #: those spellings. See the `declined` of
        #: :func:`docxkit.hygiene.restore_math_glyphs`.
        self.declined_glyphs: list[str] = []
        #: Spaces Compare deleted after a note mark and the build gave
        #: back. See :func:`return_note_spaces`.
        self.returned_spaces: list[str] = []
        #: Bookmarks of the original that Compare left only on text it
        #: deleted and inserted again, set over both copies so rejecting
        #: keeps them. See
        #: :func:`docxkit.tracked.replant_reinserted_bookmarks`.
        self.replanted_bookmarks: list[str] = []
        #: The bookmarks that replant holds in the rejected view only on
        #: OTHER words — the deletion beside the label, where no single
        #: range can mark both copies (Month_of_birth R27) — kept out of
        #: the list above. A WARNING, not a note: a back-link
        #: from the reference list lands next to the citation on reject,
        #: not on it, and the author should know before the verdict.
        self.replanted_elsewhere: list[str] = []
        #: Links Compare wrote INSIDE a run-level tracked change (a
        #: `w:moveTo` over a composed paragraph, Month_of_birth R35),
        #: turned inside out so the link wraps the change. See
        #: :func:`docxkit._xml.hoist_links_out_of_tracked`.
        self.hoisted_links: list[str] = []
        #: Comments Compare kept TWICE because both inputs carried them.
        #: See :func:`docxkit.hygiene.dedupe_comments`.
        self.deduped_comments: list[str] = []
        #: A post-Compare repair that changed what it declares it keeps
        #: (`tracked.REPAIRS`), named so a gate failing after the repairs
        #: says which pass did it. A warning, not a refusal: the gates
        #: that read the views still decide.
        self.repair_breaks: list[str] = []
        self.phases: list[tuple[str, float]] = []
        self._t0 = self._last = time.perf_counter()

    def mark(self, label: str) -> None:
        now = time.perf_counter()
        self.phases.append((label, now - self._last))
        self._last = now

    @property
    def seconds(self) -> float:
        return time.perf_counter() - self._t0

    def findings(self) -> list[Finding]:
        """Everything the build found, as :class:`~docxkit._report.Finding`.

        The `BLOCKING` lists first, in the build's order and at blocking
        severity, labelled as a report prints them; then the advisory
        lists, the two that want a look as warnings and the repairs as
        notes. Built from the two tables, so a list on neither side
        cannot be read here either — the test that holds `BLOCKING |
        ADVISORY` to the class holds this too.
        """
        out = [Finding(label, str(item)) for field, label in BLOCKING
               for item in getattr(self, field)]
        for field in ADVISORY:
            if field == "phases":
                continue
            severity = (Severity.WARNING if field in _WARNINGS
                        else Severity.NOTE)
            out += [Finding(field.upper(), str(item), severity)
                    for item in getattr(self, field)]
        return out

    def blocking(self) -> list[Finding]:
        """Every finding a default build would have refused on, labelled.

        Empty means the build as run would have written the file with
        every gate on — which is what a caller that turned the refusals
        off (to look at the artefact) still needs to be told.
        """
        return blocking_of(self.findings())

    @property
    def ok(self) -> bool:
        """Nothing a default build refuses on."""
        return not self.blocking()

    def format(self) -> str:
        lines = [f"  [{secs:6.1f}s] {label}" for label, secs in self.phases]
        lines.append(f"revisions {self.revisions}, comments "
                     f"{self.comments_total} ({self.unclassified} "
                     f"unclassified), {self.seconds:.0f}s total")
        if self.suppressed:
            lines.append(f"  {len(self.suppressed)} Word call(s) failed "
                         "and were skipped:")
            lines += [f"    - {note}" for note in self.suppressed[:10]]
            if len(self.suppressed) > 10:
                lines.append(f"    ... and {len(self.suppressed) - 10} more")
        if self.math_kept:
            lines.append(f"  {self.math_kept} revision(s) overlap an "
                         "equation without being of it, and stay tracked")
        if self.carried:
            lines.append(f"  carried back across the Compare: "
                         f"{', '.join(self.carried)}")
        if self.carried_from_baseline:
            lines.append(f"  the clean copy had lost these too, so they "
                         f"come from the BASELINE: "
                         f"{', '.join(self.carried_from_baseline)}")
        if self.carried_properties:
            lines.append(f"  properties carried back into core.xml: "
                         f"{', '.join(self.carried_properties)}")
        for note in self.shown_markup:
            lines.append(f"  view: {note}")
        if self.dropped:
            lines.append(f"  Word's Compare dropped {len(self.dropped)} "
                         "thing(s) the revised copy had:")
            lines += [f"    - {note}" for note in self.dropped[:10]]
            if len(self.dropped) > 10:
                lines.append(f"    ... and {len(self.dropped) - 10} more")
        return "\n".join(lines)


class MathOutcome(NamedTuple):
    """What the math pass accepted, and what it deliberately left alone."""

    accepted: int
    kept: int = 0
