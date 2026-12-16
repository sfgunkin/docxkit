r"""What a redline must reproduce — the XML side of :mod:`docxkit.tracked`.

Split out of ``tracked.py`` on 2026-09-11; import from
:mod:`docxkit.tracked`, which re-exports every name here. Nothing in
this file opens Word: it reads a package the build already has and
answers the questions the build refuses on — does rejecting everything
give back the original (:func:`untracked`), does accepting everything
give back the clean copy (:func:`unaccepted`, :func:`accepted_losses`,
:func:`accepted_math`), what did Compare drop (:func:`compare_collateral`),
and what does the package hold (:func:`package_counts`,
:func:`structure_counts`). That is why a paper driving `tracked.build`
directly is gated by the same computation the protocol gates on — the
one copy is here, and `revision._validate` imports it too.
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # lxml is imported lazily in `_root`; named here so the stubs see
    # every walk over what it returns.
    from lxml.etree import _Element

    from .compare import Doc

from . import footnotes as _footnotes
from . import revisions as _revisions
from ._xml import (
    BOOKMARK_NAME_RE,
    BOOKMARK_TAG_RE,
    COMMENT_ID_RE,
    COMMENTS,
    DOCUMENT,
    ENDNOTES,
    FOOTNOTES,
    NOTE_DEF_RE,
    NOTE_REF_RE,
    PARA_RE,
    TEXT_PARTS,
    WORD_ANCHOR,
    Parts,
    element_spans,
    field_anchors,
    fields,
    internal_links,
    live_properties,
    own_child,
    own_properties,
    text_parts,
    visible_text,
    word_minted,
)
from .compare import BUCKETS as _BUCKETS
from .compare import compare_figures as _compare_figures
from .compare import compare_paras as _compare_paras
from .compare import load_parts as _load_parts
from .compare import pair_parts as _pair_parts
from .equations import OMATH_RE
from .hygiene import (
    CARRIED_PROPERTIES,
    _downgraded,
    prune_media,
    section_properties,
)
from .package import core_property, regenerated_by_word
from .revisions import accept as _accept
from .revisions import reject as _reject
from .revisions import revision_elements

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_MEDIA = "word/media/"


def _anchors(parts: Parts) -> tuple[set[str], set[str]]:
    """Every AUTHORED bookmark name and internal link target in a package.

    Word's own — `_Ref…`, `_Toc…`, `_Hlk…` — are left out on both sides,
    because Compare re-mints them: comparing those by name reports a
    bookmark dropped and another gained on every single build, and
    `accepted_losses` is a gate `build` REFUSES on. It would fail every
    paper that uses Insert ▸ Cross-reference, for doing nothing.
    """
    names: set[str] = set()
    targets: set[str] = set()
    for name, blob in parts.items():
        if not (name.startswith("word/") and name.endswith(".xml")):
            continue
        xml = blob.decode("utf-8", "replace")
        names |= {n for n in BOOKMARK_NAME_RE.findall(xml)
                  if not word_minted(n)}
        targets |= {a for a, _ in internal_links(xml) if not word_minted(a)}
    return names, targets


def compare_collateral(revised: Parts,
                       redline: Parts) -> list[str]:
    """What Word's Compare removed on the way from `revised` to `redline`.

    Compare rebuilds the document rather than annotating it, and what it
    declines to carry over it drops in silence. Three kinds turned up on
    ONE manuscript in one day, none of them visible in any text diff:

    * a bookmark — LI7's ``OECD2021txt``, whose start had no matching
      end, so Word discarded it and the entry's back-link pointed at
      nothing;
    * a hyperlink — the link to ``Hadiyana2021`` simply absent, 162
      links in and 161 out;
    * whole PARTS — ``word/header1.xml`` and three customXml items.

    Every one was found afterwards, by hand, because the build reported
    revisions and comments and nothing else. This is advisory and does
    NOT fail a build: Word legitimately drops an empty header and the
    customXml a template left behind, and a redline nobody can produce
    is worse than one with a note on it. But it must be SAID, because
    the alternative is finding it in the deliverable.

    **A part Word REGENERATES is not a part that was lost**, and mixing
    the two is how a real loss goes unread: the same "part dropped" line
    was printed for ``docProps/app.xml``, ``core.xml`` and ``custom.xml``
    — which Word rewrites on every save and nobody needs to care about —
    and for the customXml data store, which nothing puts back. Those are
    named separately and first, because a signal buried in ignorable
    noise is not a signal.

    **But "regenerated" is a claim about the PART, not about what was in
    it.** Word rewrites ``docProps/core.xml`` with only
    ``lastModifiedBy``/``revision``/``created``/``modified``: the part is
    present, the same size class, and every property the document
    actually carried — ``dc:title``, ``dc:creator``, ``dc:subject``,
    ``cp:keywords`` — is gone. LI7's ``dc:title`` was set deliberately in
    a batch of its own on 2026-08-08 and was missing for four days
    afterwards, twice, unnoticed: metadata is not tracked-changeable, so
    there is no revision for an author to reject and no text, link or
    format layer looks at ``docProps``. So the properties are compared
    by VALUE here, and :func:`docxkit.hygiene.carry_properties` puts
    them back in :func:`build` before this runs — what survives to be
    reported is what the carry could not reach.
    """
    # A picture is its BYTES (:func:`lost_media`), everything else its
    # name.
    lost = sorted({p for p in set(revised) - set(redline)
                   if not p.startswith(_MEDIA)}
                  | set(lost_media(revised, redline)))
    notes = [f"part LOST: {p} — nothing regenerates this; it is gone from "
             f"the redline unless you put it back"
             for p in lost if not regenerated_by_word(p)]
    notes += [f"part dropped: {p} (Word regenerates it on save)"
              for p in lost if regenerated_by_word(p)]
    was_names, was_targets = _anchors(revised)
    now_names, now_targets = _anchors(redline)
    notes += [f"bookmark dropped: {b}"
              for b in sorted(was_names - now_names)]
    notes += [f"link dropped: -> {t}"
              for t in sorted(was_targets - now_targets)]
    notes += [f"property LOST: {tag} = {was!r} — the part is there and "
              f"the value is not; nothing else in this build looks at "
              f"docProps"
              for tag in CARRIED_PROPERTIES
              if (was := core_property(revised, tag))
              and not core_property(redline, tag)]
    return notes + moved_note_risks(redline)


def lost_media(was: Parts, now: Parts) -> list[str]:
    """The ``word/media`` parts of `was` whose BYTES no picture of `now`
    holds, by their name in `was`.

    A picture is its bytes, not its name. Compare renumbers the media
    from 1, so a clean copy's image22.png is the redline's image21.png
    when the numbering has gaps (AFI r8, 2026-12-11: told image22 was
    LOST while Figure A7 drew from it under the new name). And judged
    by NAME first, a picture that really went was hidden whenever a
    renumbered one took its name — ``{image1: A, image3: B}`` against
    ``{image1: B}`` answered nothing (review of 2026-12-15).

    By DISTINCT content, not as a multiset: two parts holding the same
    bytes are one picture to a reader, and a package Word saves may
    store it once.
    """
    held = {blob for name, blob in now.items() if name.startswith(_MEDIA)}
    return sorted(name for name, blob in was.items()
                  if name.startswith(_MEDIA) and blob not in held)


#: A move's destination with its content. Open tags only, and `\b` keeps
#: `w:moveToRangeStart` out.
_MOVED_TO_RE = re.compile(r"<w:moveTo\b[^>]*(?<!/)>.*?</w:moveTo>", re.DOTALL)
#: An insertion or a move's destination, with its content.
_ADDED_RE = re.compile(r"<w:(ins|moveTo)\b[^>]*(?<!/)>.*?</w:\1>", re.DOTALL)
#: An insertion of either form, the run's or the paragraph mark's.
_INS_RE = re.compile(r"<w:ins\b")


def moved_note_risks(redline: Parts) -> list[str]:
    """Footnotes a MOVE in `redline` puts at risk, with the way out.

    LI7 SIR-3 (2026-12-13), the cumulative redline: a paragraph holding
    footnote 18 moved, and Compare wrote the note twice — the moved-from
    copy all deletion, the moved-to copy all insertion. Word's Reject
    All restored the reference and read the note from the moved-to copy,
    so the note came back EMPTY; built with moves off, the same sentence
    was a deletion and an insertion and both round trips passed (accept
    414/414 units, reject 352/352). The protocol's build said
    "Accepting is right" of such a note, and a script calling Compare
    outside it heard nothing until a real-Word round trip, 50 s later.
    So the shape is read here, where every Compare path asks.

    The shape: a note every reference to which sits inside ``w:moveTo``,
    revised, with no words outside its insertions. Measured 2026-12-14
    with Word's own ``RejectAllRevisions`` (``Document.Revisions`` is the
    main story alone, and leaves the notes untouched) on the corpus's 77
    redlines that carry a move: 10 files in this shape, 7 distinct
    redlines; in 6 Word emptied as many notes as are named here, in one
    (LI7's of 2026-08-23) none. All-DELETION notes are the shape too,
    and Word emptied them. And inside such a note, one label
    linked to two anchors is a link whose TARGET changed under the same
    words: Compare flattens its deletion and its insertion into the
    note's one insertion, and accept-all prints the label twice (the
    same round, "UN 2024" -> "UN 2024).UN 2024)."). Outside a move the
    same retarget is a clean deletion/insertion pair.
    """
    body = redline.get(DOCUMENT, b"").decode("utf-8")
    moved = {int(i) for span in _MOVED_TO_RE.findall(body)
             for i in NOTE_REF_RE["footnote"].findall(span)}
    if not moved:
        return []
    moved -= {int(i) for i in NOTE_REF_RE["footnote"].findall(
        _MOVED_TO_RE.sub("", body))}
    out: list[str] = []
    for m in NOTE_DEF_RE[FOOTNOTES].finditer(
            redline.get(FOOTNOTES, b"").decode("utf-8")):
        nid, note = int(m.group(1)), m.group(2)
        # Revised, and no words outside its insertions. All-DELETION
        # notes are in on purpose: Offshore's footnote 6 and Shifting
        # vulnerability's 16 were, and Word emptied both.
        if (nid not in moved or not _INS_RE.search(note)
                or visible_text(_ADDED_RE.sub("", note)).strip()):
            continue
        out.append(
            f"note at risk: footnote {nid} moved with its sentence, and "
            f"Compare rewrote it whole. Word's Reject All restores the "
            f"reference and can leave the note EMPTY (6 of 7 such "
            f"redlines measured). Build with moves off (`revision build "
            f"--no-moves`, `moves=False`): the sentence is then a deletion "
            f"and an insertion and the note rejects whole")
        anchors: dict[str, set[str]] = {}
        for anchor, label in internal_links(note):
            anchors.setdefault(label.strip(), set()).add(anchor)
        out += [f"note at risk: footnote {nid} links {label!r} to "
                f"{' and '.join(sorted(targets))} — a link retargeted under "
                f"the same words, which Compare flattened into the moved "
                f"note's insertion: accept-all prints the label twice. "
                f"Retarget it in a copy of the original before Compare, or "
                f"build with moves off"
                for label, targets in sorted(anchors.items())
                if label and len(targets) > 1]
    return out


def accepted_losses(revised: Parts,
                    accepted: Parts) -> list[str]:
    """Anchors the clean copy has that ACCEPTING the redline does not.

    The gap between the two checks that already exist.
    :func:`compare_collateral` compares the clean copy with the redline
    AS BUILT, so a link that survives into the redline inside a deletion
    is present there and gone the moment the author accepts;
    :func:`unaccepted` compares the accepted view with the clean copy by
    paragraph TEXT, and a bookmark or a hyperlink carries no text at
    all. A batch that moved four captions passed both while all four of
    their hyperlinks had been stripped (backlog S1, AFI 2026-08-19).

    The accepted view is the deliverable — the document the author
    reads — so this is not advisory: `build` refuses on it under
    `accept_check`, like the text comparison beside it.

    Link targets are counted by ANCHOR through :func:`internal_links`,
    which reads the element form and the field form alike, so Compare
    re-representing one as the other is not a loss and does not report
    as one.
    """
    was_names, was_targets = _anchors(revised)
    now_names, now_targets = _anchors(accepted)
    return ([f"bookmark LOST on accept: {b}"
             for b in sorted(was_names - now_names)]
            + [f"link LOST on accept: -> {t}"
               for t in sorted(was_targets - now_targets)])


_OMATHPARA_RE = re.compile(r"<m:oMathPara\b.*?</m:oMathPara>", re.DOTALL)
_MJC_RE = re.compile(r'<m:jc\b[^>]*\bm:val="(\w+)"')


def _displays(parts: Parts) -> Counter[tuple[str, str]]:
    """Each equation Word lays out as a DISPLAY, by its text and where.

    Word displays an equation in two cases: it sits in an ``m:oMathPara``
    — at that element's ``m:jc`` — or it is the ONLY content of its
    paragraph, which Word reads as display at the document's
    ``m:defJc``. "default" names that second place, and an
    ``m:oMathPara`` that states no ``m:jc`` too. An equation beside text
    is inline and is not counted.

    EACH equation of a zone, which ECMA-376 lets hold "one or more"
    ``m:oMath``: a paragraph with two of them used to be skipped whole,
    so a lost display of a two-line derivation went unreported (review
    of 2026-12-15). A paragraph holding no zone is still counted only
    when its one equation stands alone — two bare ``m:oMath`` side by
    side are not a layout this reads as display.
    """
    out: Counter[tuple[str, str]] = Counter()
    for _name, xml in text_parts(parts):
        for p in PARA_RE.finditer(xml):
            para = p.group(0)
            zones = [z.group(0) for z in _OMATHPARA_RE.finditer(para)]
            for zone in zones:
                jc = _MJC_RE.search(zone)
                where = jc.group(1) if jc is not None else "default"
                for m in OMATH_RE.finditer(zone):
                    out[(visible_text(m.group(0)), where)] += 1
            maths = OMATH_RE.findall(para)
            if (not zones and len(maths) == 1
                    and not visible_text(OMATH_RE.sub("", para)).strip()):
                out[(visible_text(maths[0]), "default")] += 1
    return out


def display_lost(revised: Parts, accepted: Parts) -> list[str]:
    """Display equations the accepted view no longer sets where the clean
    copy does.

    Word's Compare drops ``m:oMathPara``. Month_of_birth R47 (2026-12-08)
    set 19 maths-only table heads in display mode at ``m:jc right``;
    `revision ship --keep-math` passed, the batch held no
    ``m:oMathPara`` at all, and after the author's accept Word centred
    each head at the document's ``m:defJc``. The equation gate counts
    equations and their characters, so nothing said a word.

    Reported, not refused, because no redline can carry it — measured
    in Word on 2026-12-11: an ``m:oMathPara`` written into the redline
    beside the deleted text DOES reach Accept All at its ``m:jc`` while
    the file stays open, but Word's first save of the redline drops the
    element, and an accept after that centres the equation again. The
    repair is after the verdict: ``equations.display(para, jc=…)`` on
    each paragraph named here.
    """
    lost = _displays(revised) - _displays(accepted)
    came = _displays(accepted) - _displays(revised)
    out = []
    for (text, jc), n in sorted(lost.items()):
        now = sorted({where for (t, where) in came if t == text})
        out.append(f"equation {text[:_EQ_QUOTE]!r}"
                   + (f" x{n}" if n > 1 else "")
                   + f": display at {jc} in the clean copy, "
                   + (f"at {', '.join(now)} once accepted" if now
                      else "inline once accepted"))
    return out


def _math_texts(parts: Parts) -> list[str]:
    """Every equation's rendered characters, in document order."""
    return [visible_text(m.group(0))
            for _name, xml in text_parts(parts)
            for m in OMATH_RE.finditer(xml)]


#: How wide a quoted equation may be before the difference in it is
#: impossible to spot. The two strings in this refusal are near-
#: identical by construction — that is what makes it a glyph problem —
#: so the reader is being asked to diff them by eye.
_EQ_QUOTE = 60


def _first_difference(was: str, now: str) -> str:
    """Where two near-identical strings part, by CODEPOINT.

    The refusal below quotes both forms, which is genuinely useful and
    is how the U+2032 gap in `MATH_DOWNGRADES` was found at all. What it
    could not say is WHICH CHARACTER differs. PRIME and APOSTROPHE are
    the same handful of pixels at a terminal's font size, and so are
    MINUS SIGN and HYPHEN-MINUS, the pair this toolkit hits most —
    which is also why the two are named here rather than shown, since
    a docstring is read in the same font as the refusal. Twenty minutes
    to diagnose what a codepoint answers in ten seconds (Aging_Well,
    2026-08-24).
    """
    import unicodedata
    for i, (a, b) in enumerate(zip(was, now, strict=False)):
        if a == b:
            continue
        return (f" — differs at char {i}: {a!r} U+{ord(a):04X} "
                f"({unicodedata.name(a, 'unnamed')}) vs {b!r} "
                f"U+{ord(b):04X} ({unicodedata.name(b, 'unnamed')})")
    if len(was) != len(now):            # one is a prefix of the other
        longer, at = (was, len(now)) if len(was) > len(now) else (now,
                                                                 len(was))
        extra = longer[at]
        return (f" — one is longer: {extra!r} U+{ord(extra):04X} "
                f"({unicodedata.name(extra, 'unnamed')}) at char {at}")
    return ""


def accepted_math(revised: Parts,
                  accepted: Parts) -> list[str]:
    """Equations the ACCEPTED view does not reproduce from the clean copy.

    Word's Compare does not treat an inline ``m:oMath`` as a unit. It
    diffs INSIDE it at character level, and on AFI (2026-08-19) it
    matched the common prefix ``-0.`` of ``-0.20`` and ``-0.398`` and
    emitted the rest as an insertion BESIDE the old digits. Accepting
    then reads ``-0.20398``: a number nobody wrote, in the deliverable,
    as though the author had asked for it.

    Every other check is blind to it by construction. :func:`unaccepted`
    compares ``w:t`` and an equation's characters are ``m:t`` — that
    reading is deliberate, and :func:`_paras` says why. The reject view
    is CORRECT here (it restores ``-0.20``), so the reject gate passes.
    The counts do not move. The equation still renders.

    So the question this asks is the narrow one nothing else does: after
    accepting, does every equation say what the clean copy says? Run
    after :func:`docxkit.hygiene.restore_math_glyphs`, so the minus sign
    Compare flattens is not reported as a corruption twice over.
    """
    was, now = _math_texts(revised), _math_texts(accepted)
    if len(was) != len(now):
        # WHICH object: Compare splits one equation into two (Aging_Well
        # R143, 2026-11-22: 253 vs 252), and the count alone sent the
        # author through 252 equations for the one a Counter names.
        gone = sorted((Counter(was) - Counter(now)).elements())
        came = sorted((Counter(now) - Counter(was)).elements())
        return [(f"the clean copy has {len(was)} equation(s) and "
                 f"accepting the redline gives {len(now)}"
                 + (f"; only in the clean copy: "
                    f"{', '.join(repr(g[:_EQ_QUOTE]) for g in gone)}"
                    if gone else "")
                 + (f"; only accepted: "
                    f"{', '.join(repr(c[:_EQ_QUOTE]) for c in came)}"
                    if came else ""))]
    return [f"equation {i}: {w[:_EQ_QUOTE]!r} in the clean copy, "
            f"{n[:_EQ_QUOTE]!r} accepted{_first_difference(w, n)}"
            for i, (w, n) in enumerate(zip(was, now, strict=True), 1)
            if w != n]


def _root(parts: Parts, name: str = DOCUMENT) -> _Element | None:
    from lxml import etree

    blob = parts.get(name)
    return etree.fromstring(blob) if blob else None


def _paras(root: _Element | None) -> list[str]:
    """Every paragraph's ``w:t`` text, in order, empties included.

    ``w:t`` ONLY, and that is a decision rather than an oversight: this
    reading is what makes the reject-all gate blind to an equation whose
    glyphs changed — an accepted math revision legitimately leaves the
    revised equation behind — while it still sees every word of prose
    the same accept took with it. The empties stay so ``¶n`` counts the
    paragraph a reader would count.

    A note part's SEPARATORS are not paragraphs a reader counts, and
    they are skipped: the rule above the first note and above its
    continuation, which Word writes as notes of their own
    (``w:type="separator"`` / ``"continuationSeparator"``) holding a
    `w:separator` mark and no text. Word's Compare writes an
    ``endnotes.xml`` of nothing but those two into the redline when
    neither input has one, so a part-by-part comparison read two empty
    paragraphs against none and refused the build on both views as
    ``endnotes ¶1: '' vs ''`` (FLOPsExport L3, 2026-11-25) — which is
    why that paper built with `accept_check=False`, and why an en dash
    Compare flattened in an equation went out unseen.
    """
    if root is None:
        return []
    return ["".join((t.text or "") for t in p.iter(W + "t"))
            for p in root.iter(W + "p")
            if not _is_separator(p.getparent())]


#: The note kinds Word writes as page furniture: the rule and its
#: continuation. `continuationNotice` is not among them — it is the
#: author's own "continued on the next page" text when it exists.
_SEPARATOR_NOTES = frozenset({"separator", "continuationSeparator"})


def _is_separator(note: _Element | None) -> bool:
    return (note is not None
            and note.tag in (W + "footnote", W + "endnote")
            and note.get(W + "type") in _SEPARATOR_NOTES)


def _simulate(parts: Parts, how: Callable[[str], str]) -> Parts:
    """XML-level accept/reject of every text-bearing part.

    Then the one thing a part-by-part walk cannot do: a note's reference
    and its definition are one object to Word and two parts to us. A
    revision that deletes a footnote empties the definition here and
    removes the reference there, and Word's own accept removes both — so
    the shell left behind is an artifact of simulating, not a difference
    between the documents. Prune it, or every such revision reads as a
    paragraph the accept failed to reproduce, quoted as `'' vs ''`
    (Aging_Well, 2026-08-31; the same shape on the reject side for a
    note the batch ADDS). Shells only: an unreferenced definition with
    words in it is a lost footnote, and it stays here to be reported.

    And the pictures, for the same reason: a deleted drawing's image is
    one object with the drawing to Word, which drops it on save, and a
    part of its own here (:func:`docxkit.hygiene.prune_media`, AFI r7's
    three replaced figures, 2026-12-11).
    """
    out = dict(parts)
    for name in TEXT_PARTS:
        if name in out:
            out[name] = how(out[name].decode("utf-8")).encode("utf-8")
    _footnotes.prune_orphans(out)
    prune_media(out, was=parts)
    return out


def accepted_view(parts: Parts) -> Parts:
    """The package as its reader sees it with every revision ACCEPTED.

    Every text-bearing part, notes included, with the shells a deleted
    note leaves pruned — see :func:`_simulate`. A copy: `parts` is not
    touched. Public since 2026-09-29; papers had been importing
    `tracked._simulate` and passing `revisions.accept` themselves
    (REVIEW_2026-09-28 §5), and `revisions._simulate` is another thing
    with the same name.
    """
    # `revisions.accept` looked up at CALL time, as the protocol did when
    # it spelled this `_simulate(parts, revisions.accept)`: its
    # regression tests break the accept to prove a gate notices, and a
    # function bound at import would never see the break.
    return _simulate(parts, _revisions.accept)


def rejected_view(parts: Parts) -> Parts:
    """The package with every revision REJECTED — what a reject-all gives
    back, which a redline must reproduce as its original. A copy."""
    return _simulate(parts, _revisions.reject)


@dataclass(frozen=True)
class Untracked:
    """A paragraph the batch changed with NO revision mark on it."""

    part: str               # "body", "footnotes" or "endnotes"
    index: int              # paragraph index in the rejected view, 0-based
    baseline: str           # what the baseline says there
    batch: str              # what rejecting everything leaves

    def __str__(self) -> str:
        where = f"{self.part} ¶{self.index + 1}"
        return (f"{where}: baseline {self.baseline[:70]!r}\n"
                f"{' ' * len(where)}  batch    {self.batch[:70]!r}")


@dataclass(frozen=True)
class Unaccepted:
    """A paragraph accept-all does NOT reproduce from the clean copy."""

    part: str               # "body", "footnotes" or "endnotes"
    index: int              # paragraph index in the accepted view, 0-based
    intended: str           # what the revised document says there
    accepted: str           # what accepting everything leaves

    def __str__(self) -> str:
        where = f"{self.part} ¶{self.index + 1}"
        return (f"{where}: intended {self.intended[:70]!r}\n"
                f"{' ' * len(where)}  accepted {self.accepted[:70]!r}")


#: What each simulated part is CALLED in a finding — "body ¶12". Keyed
#: rather than zipped: `_mismatched_paras` walks `TEXT_PARTS`, and a
#: part added there without a name here fails loudly in the gate's own
#: tests instead of being reported under its neighbour's label.
_PART_LABELS = {DOCUMENT: "body", FOOTNOTES: "footnotes",
               ENDNOTES: "endnotes"}


def _mismatched_paras[R](got: Parts, want: Parts,
                         make: Callable[[str, int, str, str], R], limit: int,
                         fold: Callable[[str], str] | None = None) -> list[R]:
    """Paragraph-by-paragraph differences between two simulated views.

    One walk for both gates: the reject side compares against the
    baseline and the accept side against the clean copy, and the only
    thing that differs is which record says so — and, on the accept
    side, whether runs of whitespace count (see :func:`unaccepted`).
    """
    keep = fold or (lambda t: t)
    out: list[R] = []
    # Every part `_simulate` accepted or rejected, keyed by part name so
    # a fourth one cannot arrive unlabelled — and for the reason
    # `revision.TEXT_PARTS` gives beside its own list: a gate that reads
    # the body and the footnotes calls a mangled ENDNOTE a clean build,
    # and endnotes are where several journals put the whole apparatus.
    for name in TEXT_PARTS:
        label = _PART_LABELS[name]
        mine = [keep(t) for t in _paras(_root(got, name))]
        theirs = [keep(t) for t in _paras(_root(want, name))]
        # The usual answer, and the dear one to reach the long way:
        # `autojunk=False` makes the matcher quadratic in REPEATED
        # paragraphs, and a table's empty cells are thousands of equal
        # ones — 17.7 s of a 19.4 s post-Compare build at 3,600 of them,
        # over two lists that were equal (review of 2026-12-15). Equal
        # lists have no opcode but "equal", so the answer is unchanged.
        if mine == theirs:
            continue
        for tag, i1, i2, j1, j2 in SequenceMatcher(
                None, theirs, mine, autojunk=False).get_opcodes():
            if tag == "equal":
                continue
            for k in range(max(i2 - i1, j2 - j1)):
                out.append(make(
                    label, j1 + k,
                    theirs[i1 + k] if i1 + k < i2 else "",
                    mine[j1 + k] if j1 + k < j2 else ""))
                if len(out) >= limit:
                    return out
    return out


#: Compare's shape when a full stop moves in front of a note mark:
#: ``[mark]<del>. </del><r><t>Japan`` — the deletion took the SPACE too,
#: and the next run starts on the word. Groups: the mark's run end, the
#: deletion up to its text, the text kept deleted, the space, the
#: deletion's close, the next run up to its `w:t`, that tag's rest.
_NOTE_SPACE_RE = re.compile(
    r"(<w:(?:footnote|endnote)Reference\b[^>]*/></w:r>)"
    r"(<w:del\b[^>]*><w:r\b[^>]*>"
    r"(?:<w:rPr\b[^>]*(?<!/)>(?:(?!</w:rPr>).)*</w:rPr>)?"
    r"<w:delText\b[^>]*>)([^<]*?)([ \t]+)(</w:delText></w:r></w:del>)"
    r"(<w:r\b[^>]*>(?:<w:rPr\b[^>]*(?<!/)>(?:(?!</w:rPr>).)*</w:rPr>)?<w:t)"
    r"((?:\s[^>]*)?>)(?=[^\s<])",
    re.DOTALL)


def _return_space(m: re.Match[str]) -> str:
    kept = m.group(3)
    deletion = m.group(2) + kept + m.group(5) if kept else ""
    attrs = m.group(7)                  # ">" or ' a="b">'
    if "xml:space" not in attrs:
        attrs = ' xml:space="preserve"' + attrs
    return m.group(1) + deletion + m.group(6) + attrs + m.group(4)


def return_note_spaces(parts: Parts, revised: Parts, *,
                       fold_space: bool = False) -> list[str]:
    """Give back the space Compare deletes after a note mark.

    Moving a full stop in front of a footnote mark — ``2017)[mark].
    Japan`` to ``2017).[mark] Japan`` — Compare inserts ``).`` before the
    mark and deletes ``. `` after it, the SPACE included, so accepting
    reads ``.Japan`` (Misconceptions C28; reproduced 2026-09-25 by
    rebuilding r1 against the clean r2 through Word — in isolation the
    same edit came out right). The deletion is shrunk to what the clean
    copy really removed and the space goes, untracked, to the start of
    the next run: rejecting still gives the original's ``. ``, accepting
    gives the clean copy's space.

    Applied one candidate at a time and KEPT only when it lowers the
    number of paragraphs accept-all fails to reproduce, so a document
    that really means ``.[mark]Word`` is left as it is. Returns what was
    repaired.
    """
    xml = parts[DOCUMENT].decode("utf-8")
    candidates = list(_NOTE_SPACE_RE.finditer(xml))
    if not candidates:
        return []

    def failing(body: str) -> int:
        return len(unaccepted({**parts, DOCUMENT: body.encode("utf-8")},
                              revised, limit=1 << 30,
                              fold_space=fold_space))

    before = failing(xml)
    done: list[str] = []
    for m in reversed(candidates):
        if not before:
            break
        trial = xml[:m.start()] + _return_space(m) + xml[m.end():]
        after = failing(trial)
        if after < before:
            xml, before = trial, after
            word = m.string[m.end():m.end() + 30].split("<")[0].split()
            done.append(f"returned the space after a note mark, before "
                        f"{(word[0] if word else '')!r}")
    if done:
        parts[DOCUMENT] = xml.encode("utf-8")
    return done


def unaccepted(parts: Parts, revised: Parts, *,
               limit: int = 8,
               fold_space: bool = False) -> list[Unaccepted]:
    """Paragraphs where accept-all does NOT reproduce `revised`.

    The mirror of :func:`untracked`, and it covers what that cannot by
    construction. Rejecting removes every insertion, so a defect INSIDE
    an insertion is deleted before the reject comparison happens and
    cannot appear there however wrong it is; the tag counts do not move
    either, since a mangled run is still one paragraph in one cell. The
    build then reports success, `reject-all == baseline` passes BY NAME,
    and the corruption ships in the ACCEPTED document — which is the one
    the author reads.

    That Word's Compare alters content while deriving a redline is not
    hypothetical: `hygiene.restore_math_glyphs` exists because it
    flattens U+2212 to an ASCII hyphen (AFI: 2 in the baseline, 0 in the
    build), and `compare_collateral` exists because it drops bookmarks,
    links and whole parts (LI7). Both were found by hand, after the
    fact.

    `fold_space` collapses runs of whitespace before comparing, which is
    right — and necessary — for a build made with ``whitespace=False``:
    Word then treats respacing as no revision at all, so accepting
    leaves the ORIGINAL's spacing where the clean copy had changed it.
    Every word-level difference is still seen. `build` passes it for
    exactly that case and compares exactly otherwise.
    """
    return _mismatched_paras(
        _simulate(parts, _accept), revised, Unaccepted, limit,
        (lambda t: " ".join(t.split())) if fold_space else None)


_INTERTAG_WS_RE = re.compile(r">\s+<")
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


#: CT_TcBorders' sequence, by local name; `start`/`end` are the bidi
#: spellings of `left`/`right` and sit in their places.
_BORDER_ORDER = {name: i for i, names in enumerate(
    (("top",), ("start", "left"), ("bottom",), ("end", "right"),
     ("insideH",), ("insideV",), ("tl2br",), ("tr2bl",)))
    for name in names}
#: an edge Word does not draw — what else it says about itself is noise
_UNDRAWN = frozenset({"nil", "none"})


def _same_props(a: str, b: str, *,
                without: frozenset[str] = frozenset()) -> bool:
    """Two property contents equal as XML: attribute order and the
    whitespace between tags are not properties — and neither is how a
    BORDER is spelled. An undrawn edge's size, space and colour mean
    nothing, and edges out of schema order mean the same edges: Word
    writes both back in its own form on save, and comparing them
    literally refused every redline of a booktabs table (ep3_sc,
    2026-11-03: 358 cells, with no table moved at all).

    `without` names children, by local name, that the caller has
    settled another way and that are left out of both sides."""
    if a == b:  # the same text: nothing to canonicalise
        return True
    from lxml import etree

    def canon(inner: str) -> bytes:
        wrapped = (f'<w:tcPr xmlns:w="{W_NS}">'
                   f"{_INTERTAG_WS_RE.sub('><', inner.strip())}</w:tcPr>")
        root = etree.fromstring(wrapped)
        for child in [c for c in root if isinstance(c.tag, str)
                      and etree.QName(c).localname in without]:
            root.remove(child)
        for box in root.iter(f"{{{W_NS}}}tcBorders"):
            edges = list(box)
            for edge in edges:
                if edge.get(f"{{{W_NS}}}val") in _UNDRAWN:
                    for attr in ("sz", "space", "color", "themeColor",
                                 "themeTint", "themeShade", "shadow",
                                 "frame"):
                        if f"{{{W_NS}}}{attr}" in edge.attrib:
                            del edge.attrib[f"{{{W_NS}}}{attr}"]
            edges.sort(key=lambda e: _BORDER_ORDER.get(
                etree.QName(e).localname if isinstance(e.tag, str) else "",
                len(_BORDER_ORDER)))
            box[:] = edges
        # The cell's own properties in one order too: `w:tcPr` holds each
        # child at most once, and Word writes them back in schema order
        # (afi_v13 replay, 2026-12-15: three cells refused for a
        # `gridSpan` written before its `tcW`). A comment or processing
        # instruction, which Word does not write here, sorts ahead of the
        # elements: its `tag` is a factory whose repr opens on `<`.
        root[:] = sorted(root, key=lambda e: str(e.tag))
        return etree.tostring(root, method="c14n")

    try:
        return canon(a) == canon(b)
    except etree.XMLSyntaxError:        # a prefix we did not declare
        return False


def _cell_props(xml: str) -> list[list[list[str]]]:
    """Every table's rows' cells' LIVE ``w:tcPr`` content, outermost
    tables only (a nested table rides inside its cell)."""
    out: list[list[list[str]]] = []
    for s, e in element_spans(xml, "tbl"):
        tbl = xml[s:e]
        rows: list[list[str]] = []
        for a, b in element_spans(tbl, "tr"):
            tr = tbl[a:b]
            cells: list[str] = []
            for c, d in element_spans(tr, "tc"):
                pr = own_properties(tr[c:d], "tcPr")
                cells.append(live_properties(pr[2]) if pr else "")
            rows.append(cells)
        out.append(rows)
    return out


_GRID_COL_RE = re.compile(r'<w:gridCol\b[^>]*?\bw:w="(\d+)"')
_VAL_RE = re.compile(r'\bw:val="(\d+)"')


def _grid_of(tbl: str) -> list[int] | None:
    """The table's LIVE grid, column widths in order, or None.

    `w:tblGrid` comes before the first row, so the search stops there and
    a nested table's grid is never read; the old grid a tracked change
    keeps in `w:tblGridChange` is cut out first."""
    rows = element_spans(tbl, "tr")
    head = tbl[:rows[0][0]] if rows else tbl
    spans = element_spans(head, "tblGrid")
    if not spans:
        return None
    grid = head[spans[0][0]:spans[0][1]]
    for s, e in reversed(element_spans(grid, "tblGridChange")):
        grid = grid[:s] + grid[e:]
    return [int(w) for w in _GRID_COL_RE.findall(grid)]


def _count(props: str, tag: str, absent: int) -> int:
    """`w:val` of the live `tag` child of `props`, `absent` when there is
    none (the schema's defaults: 1 for `gridSpan`, 0 for `gridBefore`)."""
    child = own_child(props, tag)
    m = _VAL_RE.search(child) if child is not None else None
    return int(m.group(1)) if m else absent


def _cell_edges(xml: str) -> list[list[list[tuple[int, int] | None]]]:
    """Every cell's left and right EDGE on its table's live grid, in the
    shape `_cell_props` returns: the sums of the `w:gridCol` widths
    before the cell and through it, after the row's `w:gridBefore`.
    None where the grid does not cover the cell, or there is none."""
    out: list[list[list[tuple[int, int] | None]]] = []
    for s, e in element_spans(xml, "tbl"):
        tbl = xml[s:e]
        cols = _grid_of(tbl)
        edges = [0]
        for width in cols or []:
            edges.append(edges[-1] + width)
        rows: list[list[tuple[int, int] | None]] = []
        for a, b in element_spans(tbl, "tr"):
            tr = tbl[a:b]
            # the row's own `w:trPr` sits before its first cell, after a
            # `w:tblPrEx` when there is one; its content, tags cut off
            tcs = element_spans(tr, "tc")
            trpr = element_spans(tr[:tcs[0][0]] if tcs else tr, "trPr")
            at = 0
            if trpr:
                elem = tr[trpr[0][0]:trpr[0][1]]
                at = _count(elem[elem.find(">") + 1:-len("</w:trPr>")],
                            "gridBefore", 0)
            cells: list[tuple[int, int] | None] = []
            for c, d in tcs:
                pr = own_properties(tr[c:d], "tcPr")
                span = _count(pr[2], "gridSpan", 1) if pr else 1
                cells.append((edges[at], edges[at + span])
                             if cols and at + span < len(edges) else None)
                at += span
            rows.append(cells)
        out.append(rows)
    return out


def _same_cell(was: str, now: str, same_edges: bool) -> bool:
    """One cell's properties, `w:gridSpan` read for what it MEANS;
    `same_edges` says the cell covers the same edges on both grids.

    Word's Compare lays a table it changed on a grid fine enough for
    both versions, so a view's cell can span two of its columns where
    the source's spanned one of its own: le_aspir's replay refused 76
    cells for that alone, and a render of the source, of the simulated
    view and of Word's own Reject All moved no word by 0.3 pt. Where
    the cell covers the same EDGES on its grid it is the same cell, and
    its span is spelling. Where the edges differ it is not: on flops the
    same re-grid left cells covering other edges, and Word's own Reject
    All prints those tables up to 116 pt off the original — so that
    stays a difference, as does any cell with no grid to read."""
    if _same_props(was, now):
        return True
    return same_edges and _same_props(was, now,
                                      without=frozenset({"gridSpan"}))


def cell_property_changes(base: Parts, view: Parts) -> list[str]:
    """Cells whose properties `view` does not reproduce from `base`.

    The structure counts do not look inside ``w:tcPr``, and neither do
    the text gates, so a cell's vertical alignment, shading or borders
    could change in either view of a redline with nothing refusing it.
    What exposed the gap: a paper's hand-written repair added twelve
    ``w:tcPrChange`` records to a redline Word had built, ten of which
    recorded no change and two of which recorded widths the original
    never had — reject-all put them back, and every gate passed
    (Misconceptions r2, 2026-09-25). Word's own Compare DOES track a cell
    property: measured on a copy of that manuscript, one changed
    ``w:vAlign`` came back as ``w:tcPrChange`` records, and both views
    reproduced their documents cell for cell.

    Compared by position, table by table; a view whose tables, rows or
    cells do not line up with `base` is left to the structure counts,
    which already report it.
    """
    base_xml = base[DOCUMENT].decode("utf-8")
    view_xml = view[DOCUMENT].decode("utf-8")
    was, now = _cell_props(base_xml), _cell_props(view_xml)
    if [[len(r) for r in t] for t in was] != [[len(r) for r in t]
                                             for t in now]:
        return []
    at, then = _cell_edges(base_xml), _cell_edges(view_xml)
    moved = [(t, r, c)
             for t, (ta, tb, ea, eb) in enumerate(
                 zip(was, now, at, then, strict=True))
             for r, (ra, rb, xa, xb) in enumerate(
                 zip(ta, tb, ea, eb, strict=True))
             for c, (ca, cb, wa, wb) in enumerate(
                 zip(ra, rb, xa, xb, strict=True))
             # no grid to read the span on: compared as written
             if not _same_cell(ca, cb, wa is not None and wa == wb)]
    if not moved:
        return []
    where = ", ".join(f"table {t + 1} row {r + 1} cell {c + 1}"
                      for t, r, c in moved[:4])
    more = f" and {len(moved) - 4} more" if len(moved) > 4 else ""
    return [f"cell properties: {len(moved)} cell(s) differ — {where}{more}"]


def _load_compare(raw: Parts) -> Doc:
    """compare's reading of `raw`, read once for each distinct package.

    A refused build asked for the same two documents twice: the
    paragraph gate read the original and the rejected view, and
    `final_format_cause` read both again for the body's last paragraph.
    The afi_v13 and flops replays loaded four times where two documents
    exist, about 0.3 s a load. Keyed by every part's bytes, so a package
    that changed in any part is read afresh; what comes back is only
    read, never written (compare's own diff writes into its report).
    """
    return _loaded(tuple(sorted(raw.items())))


@lru_cache(maxsize=4)
def _loaded(items: tuple[tuple[str, bytes], ...]) -> Doc:
    return _load_parts(dict(items))


def paragraph_property_changes(base: Parts, view: Parts) -> list[str]:
    """Paragraphs whose resolved properties `view` does not reproduce
    from `base`: indent, spacing, alignment, keep-with-next, style.

    Every other reject-side comparison reads characters, links, bookmarks
    or counts, and a format-only round changes none of them. AFI r13
    (2026-12-13) changed 34 paragraphs' ``w:pPr`` — notes justified,
    Source lines losing their indent — and Compare wrote 33
    ``w:pPrChange`` records. The one it left out was the body's LAST
    paragraph, so Reject All kept that paragraph's new indent, and
    `tracked.build` published the redline and `revision validate` said
    PASS. Only `docxkit compare --expect-clean` on an XML reject saw it.

    So this is that comparison — compare's PARAGRAPH layer, resolved
    through the style cascade, with a picture paragraph paired by its
    caption — rather than a second reading of ``w:pPr``: two readings of
    "what does this paragraph look like" would disagree on the same
    redline, and the one people check by hand is compare's. Paragraphs
    whose TEXT differs are the text gates' to report, and are left out.
    """
    a, b = _load_compare(base), _load_compare(view)
    report: dict[str, list[dict[str, object]]] = {k: [] for k in _BUCKETS}
    for pa, pb in _pair_parts(a.parts, b.parts):
        if pa is not None and pb is not None:
            _compare_paras(pa.paras, pb.paras, report, pa.label,
                           surviving=frozenset())
            _compare_figures(pa, pb, report)
    moved = report["paragraph"]
    if not moved:
        return []

    def said(entry: dict[str, object]) -> str:
        where = entry.get("part")
        return (f"{entry['context']!r}{f' ({where})' if where else ''}: "
                f"{entry['from'] or '(none)'} -> {entry['to'] or '(none)'}")

    listed = "; ".join(said(e) for e in moved[:4])
    more = f" and {len(moved) - 4} more" if len(moved) > 4 else ""
    return [(f"paragraph properties: {len(moved)} paragraph(s) differ — "
            f"{listed}{more}")]


def section_changes(base: Parts, view: Parts) -> list[str]:
    """Sections whose page geometry or switches `view` does not reproduce
    from `base` (:func:`docxkit.hygiene.section_properties`).

    A section's size, orientation, margins and "different first page"
    are not characters, counts or paragraph properties, so every other
    comparison here passed AFI r14 (2026-12-13): its redline's last
    section kept a first-page flag the clean copy had dropped, in both
    views, and `docxkit compare` showed it only as an ungated FURNITURE
    line. Compared by position; a view with a section more or fewer is
    left to the structure counts, which count the ``w:sectPr``.
    """
    was, now = section_properties(base), section_properties(view)
    if len(was) != len(now):
        return []
    out = []
    for at, (a, b) in enumerate(zip(was, now, strict=True)):
        moved = sorted(k for k in set(a) | set(b) if a.get(k) != b.get(k))
        if moved:
            said = ", ".join(f"{k} {a.get(k, '(none)')} -> "
                             f"{b.get(k, '(none)')}" for k in moved)
            out.append(f"section {at + 1} of {len(was)}: {said}")
    return [f"section properties: {line}" for line in out]


def title_page_cause(structure: list[str]) -> str:
    """Why a section's "different first page" cannot round-trip, when
    that is what the structure gate refused.

    Word does not track ``w:titlePg``: wherever a redline holds the flag
    — the live properties, Compare's ``w:sectPrChange`` snapshot, or
    both — Word gives the section a different first page as opened,
    after Accept All and after Reject All (AFI r14, four variants
    measured, 2026-12-13). So a round that switches it on or off for a
    section is wrong in one of the two views whatever the markup, and
    no repair of the redline can fix that.
    """
    if not any("section properties:" in s and "titlePg" in s
               for s in structure):
        return ""
    return ("A section's \"different first page\" (w:titlePg) differs "
            "between the original and the revision, and Word does not "
            "track that switch: whatever the redline holds, Word applies "
            "it in BOTH views, so accept or reject will be wrong. Keep the "
            "flag as the original has it, and make the change a FOOTER "
            "change instead — point the section's first-page footer at "
            "the part that prints what the revision wants (AFI r14's "
            "build_r14.py did this), which Compare tracks.")


_EXTENT_RE = re.compile(r"<wp:extent\b([^>]*)/>")
_CX_RE = re.compile(r'\bcx="(\d+)"')
_CY_RE = re.compile(r'\bcy="(\d+)"')


def _extents(xml: str) -> list[tuple[str, str]]:
    """Every drawing's size, in document order. By attribute, not by
    spelling: ``cy`` before ``cx`` is the same extent."""
    out = []
    for m in _EXTENT_RE.finditer(xml):
        cx, cy = _CX_RE.search(m.group(1)), _CY_RE.search(m.group(1))
        out.append((cx.group(1) if cx else "", cy.group(1) if cy else ""))
    return out


def extent_changes(base: Parts, view: Parts) -> list[str]:
    """Drawings whose SIZE `view` does not reproduce from `base`.

    A resized picture is not a character, a count or a paragraph
    property, so every other comparison here passes it. On AFI r13 the 16
    resizes came through as picture deletion + insertion pairs, which a
    reject undoes; this is for the redline where one does not. Compared
    by position over the body; a view with a drawing more or fewer is
    left to the structure counts, which already say so.
    """
    was = _extents(base.get(DOCUMENT, b"").decode("utf-8"))
    now = _extents(view.get(DOCUMENT, b"").decode("utf-8"))
    if len(was) != len(now):
        return []
    moved = [i for i, (x, y) in enumerate(zip(was, now, strict=True))
             if x != y]
    if not moved:
        return []
    where = ", ".join(f"drawing {i + 1} {was[i][0]}x{was[i][1]} -> "
                      f"{now[i][0]}x{now[i][1]}" for i in moved[:4])
    more = f" and {len(moved) - 4} more" if len(moved) > 4 else ""
    return [(f"drawing extents: {len(moved)} drawing(s) resized — "
            f"{where}{more}")]


_GRID_W_RE = re.compile(r'<w:gridCol\b[^>]*\bw:w="(\d+)"')
_TCW_W_RE = re.compile(r'<w:tcW\b[^>]*\bw:w="(\d+)"')
_CELL_TEXT_RE = re.compile(r"<w:t(?:\s[^>]*)?>([^<]*)</w:t>")


def _tables_by_text(xml: str) -> list[tuple[str, tuple[str, ...]]]:
    """Every outermost table as (its text, its widths): the grid's
    ``w:gridCol`` values followed by every cell's ``w:tcW``."""
    out = []
    for s, e in element_spans(xml, "tbl"):
        tbl = xml[s:e]
        text = "\x1f".join(_CELL_TEXT_RE.findall(tbl))
        widths = (*_GRID_W_RE.findall(tbl), "|", *_TCW_W_RE.findall(tbl))
        out.append((text, widths))
    return out


def width_changes(base_xml: str, edit_xml: str) -> list[int]:
    """Baseline table numbers (1-based) whose TEXT the edit keeps and
    whose column widths it changes.

    Word's Compare tracks neither ``w:gridCol`` nor ``w:tcW``: new widths
    are baked into the redline, rejecting everything keeps them, and
    `revision validate` fails the batch only at the end, after the
    Compare has been paid for (CC_age_gap R2, 2026-10-03:
    `tables.fit_columns` on one table, "cell properties: 54 cell(s)
    differ"). Asked before the build so it can be said while it is cheap.

    Tables are paired by their text, not their position, so an inserted
    or deleted table does not misalign every pair after it; a table whose
    text changed is not paired at all — its widths may have changed with
    it, and that is the redline's business.
    """
    edit = _tables_by_text(edit_xml)
    unused = list(range(len(edit)))
    changed = []
    for n, (text, widths) in enumerate(_tables_by_text(base_xml), 1):
        match = next((i for i in unused if edit[i][0] == text), None)
        if match is None:
            continue
        unused.remove(match)
        if edit[match][1] != widths:
            changed.append(n)
    return changed


def untracked(parts: Parts, baseline: Parts, *,
              limit: int = 8) -> list[Untracked]:
    """Paragraphs where reject-all does NOT reproduce the baseline.

    The batch changed them and no revision covers the change, so the
    author cannot refuse it — and the headline revision count says
    nothing about it. Parental Style shipped a merged, rewritten
    math-bearing paragraph this way while its batch read "7 revisions, 6
    of them in the body": all six were two word-swaps in an unrelated
    paragraph, and the central edit had no marks at all. LI7 shipped 315
    revisions' worth the same way, from an over-eager math accept.

    The same computation gate 5 already performs, named and returned
    rather than reduced to a boolean — which is what made the failure
    cost a bespoke difflib script to diagnose. Three callers: :func:`build`
    REFUSES to publish on it, `revision.build` reports it before the
    handback (it turns the refusal off, and says why), and gate 5 says it
    after. It lives here, in the module that MAKES redlines, so that a
    paper driving `build` directly is gated too — LI7 was, and the check
    it needed sat one layer up, in a protocol it does not use.
    """
    return _mismatched_paras(_simulate(parts, _reject), baseline,
                             Untracked, limit)


_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"

#: What Word's ``Range.Text`` returns where an INLINE ``w:drawing``
#: sits: one U+002F SOLIDUS, measured on a synthetic package whose only
#: content was a picture and two letters (``'A/B\r'``, ord 47).
#:
#: This is deliberately NOT a fold in `revision._norm`. Folding ``/``
#: away would blind the gate to every "and/or" and every URL in the
#: manuscript; emitting the same character the other side emits keeps
#: both.
#:
#: Three things the same probe settled, each of which would otherwise
#: have been guessed:
#:
#: * an ANCHORED drawing (``wp:anchor``, a floating figure) contributes
#:   NOTHING — it is not in the text stream at all;
#: * the legacy inline forms, ``w:pict`` and ``w:object``, give U+0001
#:   instead, which `_norm` already strips as a control character. They
#:   need no placeholder, and giving them this one would break them;
#: * a TEXT BOX's prose is a different STORY, and `doc.Paragraphs` does
#:   not walk it — hence `main_story` below.
_DRAWING_GLYPH = "/"


def _glyph(root: _Element | None, *, main_story: bool = False,
           downgrade_math: bool = False) -> str:
    """Every rendered character, prose and math alike, in document order.

    Moved here from `revision._losses` on 2026-12-15 with :func:`_links`,
    so the reject side's text judge (:func:`reject_text`) is one function
    both `build` and `revision validate` call.

    `downgrade_math` flattens the EQUATION text through
    :data:`~docxkit.hygiene.MATH_DOWNGRADES` and leaves the prose as it
    is — the question `validate` asks of a glyph difference: is every
    one of them a character Word flattens inside an equation? Downgrading
    the whole stream answered a different one once the table gained the
    dashes (2026-11-25), because prose is full of en dashes, and an
    edit that turned one into a hyphen would have been labelled Word's
    doing.

    `main_story` narrows the walk to what Word's ``doc.Paragraphs``
    covers, for the gate that compares this stream against Word's own:
    a text box is a separate story, so its prose is absent from
    ``Range.Text`` while it sits in ``document.xml`` like any other
    paragraph. Left in, the gate reports a difference for every text box
    in the manuscript — and it is off by default because the XML-to-XML
    gate above WANTS that prose compared.

    Pruning `w:txbxContent` also disposes of an `mc:AlternateContent`
    hazard for free: Word writes a shape's text twice, once under
    `mc:Choice` and once in the VML `mc:Fallback`, and only one of them
    is ever rendered.
    """
    if root is None:
        return ""
    out: list[str] = []
    stack: list[_Element] = [root]
    while stack:
        el = stack.pop()
        # `object`, not the stubs' `str`: a comment's tag is the FUNCTION
        # `etree.Comment`, and the guard below is live on every file
        # Word wrote with one in it
        tag: object = el.tag
        if not isinstance(tag, str):
            continue                       # a comment or a PI
        if tag == W + "t":
            out.append(el.text or "")
            continue                       # a leaf: nothing below it
        if tag == _M + "t":
            out.append(_downgraded(el.text or "") if downgrade_math
                       else el.text or "")
            continue
        if tag == W + "drawing":
            if el.find(_WP + "inline") is not None:
                out.append(_DRAWING_GLYPH)
        elif main_story and tag == W + "txbxContent":
            continue
        stack.extend(reversed(list(el)))   # depth-first, document order
    return "".join(out)


def _links(parts: Parts) -> Counter[tuple[str, str]]:
    """``(anchor, label)`` for every internal link, every text part.

    The fourth thing gate 5 compares, and the one it was blind to: the
    words of a link can come back from reject-all without the link, and
    paragraphs and glyphs both compare TEXT. Parental Style T4(3) came
    back 227 links against the baseline's 229, with `reject-all`
    reporting OK and `citations` ALL CHECKS PASSED — both later
    mentions, so nothing dangled — and the author two links short with
    nothing anywhere saying so (2026-08-12).

    That measurement, and Aging_Well R24's after it, were taken through
    THIS package's reject, and until 2026-10-12 it did not restore a
    deleted field's ``w:delInstrText`` — which is how Compare writes
    almost every link it deletes. Word's Reject All does restore it. So
    "Compare does not rebuild a link inside a rejected deletion", which
    this docstring said, was the model's defect and not Word's; a link
    still LOST here is one that went with no tracked change around it.

    Measured with Word afterwards (2026-10-12): Reject All on each of
    the 115 kept redlines on this machine, 17 of them carrying 119
    deleted link fields, gave the same multiset as this package's
    reject on 114 (21,772 links against 21,773).
    The 115th (HPPA 2026-10-10) differs by a HYPERLINK field nested in
    another to the same anchor, which Word's reject keeps as one link.
    The build warning that predicted those losses ("shorten the move")
    was retired the same day.

    Counted as a MULTISET of pairs, not as a total: a link that survives
    at a different place is not a link that was lost, and a total hides
    a swap. Both link forms are read, because Word rewrites a field into
    an element on every author save and the two must not read as one
    lost and one gained.
    """
    out: Counter[tuple[str, str]] = Counter()
    for _name, xml in text_parts(parts):
        # Word's own anchor is re-minted on every Compare, so the NAME
        # is not a fact about the document; the visible label is, and it
        # is what a reader would miss. Keyed under one stand-in, a
        # cross-reference that really went still reports as lost, and a
        # rebuild of the same one does not.
        out.update((WORD_ANCHOR if word_minted(a) else a, label)
                   for a, label in internal_links(xml))
    return out


#: A year, with its disambiguating letter: "2010a" carries no WORD.
_YEARS_RE = re.compile(r"\d{4}[a-z]?")


def _paired_links(was: Counter[tuple[str, str]],
                  now: Counter[tuple[str, str]], targets: Counter[str],
                  ) -> tuple[list[tuple[str, str]],
                             list[tuple[str, str, str]],
                             list[tuple[str, str]]]:
    """The links reject-all lost, the ones it only RENAMED — lost
    ``(anchor, label)``, retargeted ``(old, new, label)`` — and the
    gained ``(anchor, label)`` no rename explains.

    A link the baseline has as ``Box2`` and the rejected view as
    ``Box3``, with the same words, is a rename. A round that renumbers a
    box as tracked text renames its anchor pair untracked after the
    promote, since Compare cannot carry bookmarks, and every link still
    resolves on both verdicts. Reported as LOST, it was handed the
    rejected-deletion explanation, and a reader went looking for a
    deletion that did not exist (Aging_Well R133, 2026-10-08).

    Paired on the LABEL: a lost ``(X, label)`` meets a gained
    ``(Y, label)``, one for one. The verdict does not move — the
    rejected view still differs from the baseline — only the line that
    explains it.

    "Not a link lost" is a strong thing to print, so the pairing must
    earn it (review of 2026-10-08). The label has to carry a WORD: an
    empty one, or a year-only citation label like ``2010``, is shared
    by unrelated links, and pairing on it turns a real loss into a
    rename. And the new anchor has to EXIST in the rejected view
    (`targets`): a gained link pointing nowhere is not a link that
    still resolves.
    """
    candidates = [g for g in (now - was).elements()
                  if any(ch.isalpha() for ch in _YEARS_RE.sub("", g[1]))
                  and targets[g[0]]]
    gained = list((now - was).elements())
    lost: list[tuple[str, str]] = []
    retargeted: list[tuple[str, str, str]] = []
    for anchor, label in sorted((was - now).elements()):
        match = next((g for g in candidates if g[1] == label), None)
        if match is None:
            lost.append((anchor, label))
            continue
        candidates.remove(match)
        gained.remove(match)
        retargeted.append((anchor, match[0], label))
    return lost, retargeted, sorted(gained)


@dataclass(frozen=True)
class RejectText:
    """What the REJECTED view's words, characters and links do to the
    baseline's — the reject side's one TEXT judge, :func:`reject_text`.

    `build` and `revision validate` each read these for themselves until
    2026-12-15, and they disagreed: validate compared the body's
    paragraphs and the body's and footnotes' characters, so an ENDNOTE
    rewritten with no revision on it passed gate 5 while `build`
    refused it; and only validate compared links, so a direct build
    published a redline whose Reject All lost one. One judge now, as
    :func:`reject_structure` is for structure, and each ladder applies
    its own policy to the answer.
    """

    #: Every text part's paragraphs (``w:t``) equal, part by part.
    paragraphs: bool
    #: Each text part's characters, prose and maths (:func:`_glyph`):
    #: ``part name -> (baseline, rejected)``, every part of
    #: `TEXT_PARTS`, an absent one as "".
    glyphs: dict[str, tuple[str, str]]
    #: The same, with each EQUATION's text downgraded the way Word
    #: re-serialises it, for the parts that differ even so: a difference
    #: here is not Word's substitution.
    beyond_math: dict[str, tuple[str, str]]
    #: The internal links, ``(anchor, label)``, as a multiset each side.
    links_was: Counter[tuple[str, str]]
    links_now: Counter[tuple[str, str]]
    #: Of those: lost, renamed under the same words (`old -> new`), and
    #: gained with no loss to pair — see :func:`_paired_links`.
    lost_links: list[str]
    retargeted_links: list[str]
    gained_links: list[str]

    @property
    def links(self) -> bool:
        """The rejected view carries the baseline's links, every one."""
        return self.links_was == self.links_now

    def glyphs_equal(self, part: str) -> bool:
        was, now = self.glyphs[part]
        return was == now

    @property
    def ok(self) -> bool:
        return (self.paragraphs and self.links
                and all(self.glyphs_equal(p) for p in self.glyphs))

    def link_findings(self) -> list[str]:
        """Every link difference, said for a refusal."""
        return ([f"link LOST on reject: {x}" for x in self.lost_links]
                + [f"link RETARGETED on reject: {x}"
                   for x in self.retargeted_links]
                + [f"link GAINED on reject: {x}" for x in self.gained_links])

    def glyph_findings(self) -> list[str]:
        """Each part whose characters differ beyond Word's downgrade."""
        return [f"{_PART_LABELS[name]}: the characters differ"
                f"{_first_difference(was, now)}"
                for name, (was, now) in self.beyond_math.items()]


def reject_text(base: Parts, rejected: Parts) -> RejectText:
    """The REJECTED view's text against `base`'s: paragraphs and
    characters over EVERY text part, and the links. See
    :class:`RejectText`."""
    paragraphs = True
    glyphs: dict[str, tuple[str, str]] = {}
    beyond: dict[str, tuple[str, str]] = {}
    for name in TEXT_PARTS:
        was_root, now_root = _root(base, name), _root(rejected, name)
        paragraphs = paragraphs and _paras(was_root) == _paras(now_root)
        glyphs[name] = (_glyph(was_root), _glyph(now_root))
        if glyphs[name][0] != glyphs[name][1]:
            folded = (_glyph(was_root, downgrade_math=True),
                      _glyph(now_root, downgrade_math=True))
            if folded[0] != folded[1]:
                beyond[name] = folded
    was, now = _links(base), _links(rejected)
    lost, retargeted, gained = _paired_links(was, now,
                                             bookmark_names(rejected))
    return RejectText(
        paragraphs=paragraphs, glyphs=glyphs, beyond_math=beyond,
        links_was=was, links_now=now,
        lost_links=[f"-> {a} ({label[:40]!r})" for a, label in lost],
        retargeted_links=[f"{old} -> {new} ({label[:40]!r})"
                          for old, new, label in retargeted],
        gained_links=[f"-> {a} ({label[:40]!r})" for a, label in gained])


def package_counts(parts: Parts) -> dict[str, int]:
    """What the PACKAGE holds: insertions, deletions, comments.

    Half of the "did Word repair this file?" check, and the half that
    actually detects the damage — Word's side is just a number it hands
    back. Pure, so it can be tested without Word, which is why it lives
    here instead of inline in :func:`verify` and :func:`build`, where it
    had been written twice.
    """
    # EVERY text-bearing part, not just the body. A batch that edits only a
    # footnote used to report "0 pending revisions" — the number this project
    # reads to decide whether a document is at truth — while the footnote
    # carried three. Word counts them; this must agree with Word.
    text_xml = "".join(xml for _name, xml in text_parts(parts))
    com_xml = parts.get(COMMENTS, b"").decode("utf-8")
    return {
        # The name, then anything that ends it: counted as `<w:ins ` with
        # a space, an insertion whose name a tab or a newline ended was
        # counted zero (2026-09-17).
        "insertions": len(re.findall(r"<w:ins(?=[\s/>])", text_xml)),
        "deletions": len(re.findall(r"<w:del(?=[\s/>])", text_xml)),
        # not count("<w:comment w:id=") — attribute order is not
        # meaningful in XML, and the id-second form counted as zero
        "comments": len(COMMENT_ID_RE.findall(com_xml)),
        # EVERY KIND, not just ins/del. A batch of nothing but footnote
        # `w:rPrChange` reported "revisions: 0" and read as a Compare
        # that had failed — the documented shape of the math refusal —
        # while carrying 25. Same lesson as the parts above, one axis
        # over: the two counts that decide whether a file is settled must
        # know the same seven kinds `revision.state` does.
        "revisions": len(revision_elements(text_xml)),
    }


def revisions_by_part(parts: Parts) -> dict[str, int]:
    """Revision elements per text-bearing part; empty parts omitted.

    :func:`package_counts` gives the total and Word gives the body's,
    and the two disagree for TWO different reasons — revisions outside
    the main story, and Word GROUPING adjacent ones inside it. Neither
    number can tell them apart, so a build that guessed sent a reader to
    inspect a footnotes part holding nothing (AFI r4 batch 13: 33 and
    15, and `footnotes.xml` was empty).
    """
    return {name: n for name, xml in text_parts(parts)
            if (n := len(revision_elements(xml)))}


def _revision_gap(parts: Parts, body: int, total: int) -> str:
    """Why Word's body count and the package's total differ, in full.

    Both causes are named, and only when they are actually present. A
    message that attributes the whole gap to footnotes is right often
    enough to be trusted, which is what makes being wrong about it
    expensive.
    """
    per_part = revisions_by_part(parts)
    lines = [(f"Word counts {body} in the body; the package holds {total} "
              f"revision elements")]
    lines += [(f"{n} of them are in {name}, where Word's own count and "
               f"Review > Next do not go")
              for name, n in per_part.items() if name != DOCUMENT]
    grouped = per_part.get(DOCUMENT, 0) - body
    if grouped > 0:
        lines.append(
            f"the remaining {grouped} are in {DOCUMENT} too: Word GROUPS "
            f"adjacent revisions, so one thing to accept can be several "
            f"elements")
    return "\n".join(f"  ({line})" for line in lines)


#: What a docx carries that a reader never reads AS CHARACTERS.
#:
#: `reject-all == baseline` — the gate that proves a batch is fully
#: reviewable — compared paragraph text, the glyph stream, footnotes and
#: links, and passed three different losses on one manuscript round (DSI,
#: 2026-08-19): a table DUPLICATED by a move (27 -> 28, in the accepted
#: and the rejected view alike), a moved paragraph's three citation
#: bookmarks dropped on reject (127 -> 125), and a destroyed section
#: break. None of them is a character, so none of them was compared.
#:
#: `w:hyperlink` is deliberately NOT here: Word rewrites a caption's
#: HYPERLINK FIELD into an element on an ordinary edit, the count moves,
#: and nothing is lost — `_links` already compares links by (anchor,
#: label) across both forms, which is the comparison that means
#: something.
STRUCTURE_TAGS = ("tbl", "tr", "tc", "bookmarkStart", "sectPr",
                  "drawing", "footnoteReference")


def structure_counts(parts: Parts) -> dict[str, int]:
    """Every glyph-less carrier in the package, counted.

    The sibling of :func:`package_counts`, and pure for the same reason:
    the check that needs it runs before Word is asked anything, and five
    paper scripts had copied a `counts()` helper to do this by hand.

    EVERY text-bearing part, as everywhere else here — a section break
    lives in the body, a bookmark can sit in a footnote, and a batch that
    edits only a note must not read as a batch that changed nothing.
    """
    text_xml = "".join(xml for _name, xml in text_parts(parts))
    # `<w:tr\b` does not match `<w:trPr` — the boundary is between two
    # word characters, so there is none — and the same holds for tbl/tc.
    return {tag: len(re.findall(rf"<w:{tag}\b", text_xml))
            for tag in STRUCTURE_TAGS}


def structure_diff(was: dict[str, int], now: dict[str, int], *,
                   skip: tuple[str, ...] = ()) -> list[str]:
    """``"tbl: 27 -> 28"`` for every count that moved, in tag order.

    `skip` leaves tags out — the gates pass ``("bookmarkStart",)`` and
    judge bookmarks by name instead, in :func:`bookmark_changes`.
    """
    return [f"{tag}: {was.get(tag, 0)} -> {now.get(tag, 0)}"
            for tag in STRUCTURE_TAGS
            if tag not in skip and was.get(tag, 0) != now.get(tag, 0)]


def bookmark_names(parts: Parts) -> Counter[str]:
    """How many times each bookmark name is defined, across the text parts."""
    return Counter(name for _part, xml in text_parts(parts)
                   for name in BOOKMARK_NAME_RE.findall(xml))


#: A TOC entry's page number: ``PAGEREF _Toc123 \h``. `field_anchors`
#: reads ``REF`` and ``HYPERLINK \l``; this is the third field that
#: prints "Error! Bookmark not defined." when its target goes.
_PAGEREF_RE = re.compile(r"\bPAGEREF\s+(?:\"([^\"]+)\"|([^\s\\\"]+))")


def _depended_on(parts: Parts) -> set[str]:
    """Every bookmark name something in `parts` still points at: a link
    in either form, a cross-reference with or without ``\\h``, a TOC's
    page reference."""
    names: set[str] = set()
    for _part, xml in text_parts(parts):
        names.update(a for a, _ in internal_links(xml))
        names.update(a for a, _ in field_anchors(xml, clickable=False))
        for f in fields(xml):
            names.update(m.group(1) or m.group(2)
                         for m in _PAGEREF_RE.finditer(f.instr))
    return names


def accepted_extras(revised: Parts, accepted: Parts) -> list[str]:
    """Bookmarks the ACCEPTED view keeps that the clean copy deleted.

    A bookmark is not revisable: Compare deletes the text round one and
    leaves the bookmark standing in both views, so accepting a round that
    deleted a reference entry keeps the entry's bookmarks — on nothing,
    or on whatever now follows them. :func:`bookmark_changes` allows
    exactly that (the original explains them), and the REJECT side needs
    them, so the redline must keep them and the build cannot refuse.
    AFI r8 (2026-12-11) deleted seven entries; three bookmarks hoisted
    between paragraphs survived the accept, each covering the NEXT
    entry, and `docxkit citations` reported REF WITHOUT CITE x3 on the
    file the author accepted while the clean build passed. Named here so
    the repair after the verdict is a call, not a discovery:
    :func:`drop_kept_bookmarks`. Word's own `_`-names are left out.

    A name the clean copy still defines, kept MORE often than it has it,
    is a duplicate rather than a deletion, and said as one: "the clean
    copy deleted it" was false of it, and the repair it prescribed
    skipped every name the clean copy defines, so the advice did nothing
    (review of 2026-12-15). The repair now drops the surplus copies.
    """
    was, now = bookmark_names(revised), bookmark_names(accepted)
    out = []
    for name in sorted(now):
        if now[name] <= was[name] or word_minted(name):
            continue
        if was[name]:
            out.append(
                f"bookmark DUPLICATED on accept: {name!r} — {now[name]} "
                f"copies where the clean copy has {was[name]}, so a link to "
                f"it lands on whichever Word reads first; after the verdict, "
                f"tracked.drop_kept_bookmarks(parts, clean) drops the "
                f"surplus and keeps the copy on the clean copy's words")
        else:
            out.append(
                f"bookmark KEPT on accept: {name!r} — the clean copy deleted "
                f"it, and no redline can (the reject side needs it); after "
                f"the verdict, tracked.drop_kept_bookmarks(parts, clean)")
    return out


#: One attribute of a bookmark tag, read after the tag is found whole:
#: Word writes the attributes in either order.
_BM_NAME_RE = re.compile(r'\bw:name="([^"]*)"')
_BM_ID_RE = re.compile(r'\bw:id="([^"]*)"')


def _bookmark_marks(xml: str) -> list[tuple[str, str]]:
    """``(name, the words it marks)`` for every bookmark in `xml`, in the
    order the starts stand; a start no end closes marks "". One walk
    over the tags, ends paired to starts by id."""
    marks: list[tuple[str, str]] = []
    open_: dict[str, list[tuple[int, int]]] = {}     # id -> (slot, from)
    for tag in BOOKMARK_TAG_RE.finditer(xml):
        bid = _BM_ID_RE.search(tag.group(0))
        key = bid.group(1) if bid is not None else ""
        if tag.group(0).startswith("<w:bookmarkStart"):
            named = _BM_NAME_RE.search(tag.group(0))
            if named is not None:
                open_.setdefault(key, []).append((len(marks), tag.end()))
                marks.append((named.group(1), ""))
        elif open_.get(key):
            slot, start = open_[key].pop(0)
            marks[slot] = (marks[slot][0],
                           visible_text(xml[start:tag.start()]))
    return marks


def _bookmark_starts(xml: str, name: str) -> list[tuple[int, int, str]]:
    """``(start, end, marked text)`` of every start tag of `name` in
    `xml`, in document order; a start no end closes marks ""."""
    found = []
    for tag in BOOKMARK_TAG_RE.finditer(xml):
        if not tag.group(0).startswith("<w:bookmarkStart"):
            continue
        named = _BM_NAME_RE.search(tag.group(0))
        if named is None or named.group(1) != name:
            continue
        end = _end_of(xml, tag)
        found.append((tag.start(), tag.end(), visible_text(
            xml[tag.end():end.start() if end else tag.end()])))
    return found


def _end_of(xml: str, start: re.Match[str]) -> re.Match[str] | None:
    """The ``w:bookmarkEnd`` that closes the bookmark `start` opens — the
    first after it carrying its id — or None."""
    bid = _BM_ID_RE.search(start.group(0))
    if bid is None:
        return None
    for tag in BOOKMARK_TAG_RE.finditer(xml, start.end()):
        found = _BM_ID_RE.search(tag.group(0))
        if (tag.group(0).startswith("<w:bookmarkEnd") and found is not None
                and found.group(1) == bid.group(1)):
            return tag
    return None


def _drop_start_at(xml: str, at: int) -> str:
    """`xml` without the bookmark whose start tag begins at `at`: the
    start, and the first end after it carrying its id. A start no end
    closes goes alone — it used to raise (`delete_bookmark: end of …
    not unique`), and an unterminated bookmark is the commonest stray."""
    start = BOOKMARK_TAG_RE.match(xml, at)
    assert start is not None, at
    if (end := _end_of(xml, start)) is not None:
        xml = xml[:end.start()] + xml[end.end():]
    return xml[:start.start()] + xml[start.end():]


def drop_kept_bookmarks(parts: Parts, clean: Parts) -> list[str]:
    """Delete from the ACCEPTED `parts` the bookmarks `clean` does not
    define, and the copies of a name beyond as many as `clean` has; in
    place. Returns the names.

    The repair :func:`accepted_extras` names, for after the author's
    verdict, when the accepted file is the document. A name `clean` does
    not define that something still links to is left: deleting it would
    turn a stray bookmark into a dead link, which is the worse of the
    two. Of a duplicated name, the copies on words `clean`'s copies do
    not mark go first, the last of them first; one copy always stays,
    so a link to it still lands.
    """
    keep = bookmark_names(clean)
    have = bookmark_names(parts)
    wanted = _depended_on(parts)
    marks: dict[str, set[str]] = {}
    for _part, xml in text_parts(clean):
        for name in set(BOOKMARK_NAME_RE.findall(xml)):
            marks.setdefault(name, set()).update(
                text for _s, _e, text in _bookmark_starts(xml, name))
    gone: list[str] = []
    for part, was in text_parts(parts):
        xml = was
        for name in sorted(set(BOOKMARK_NAME_RE.findall(was))):
            surplus = have[name] - keep[name]
            if (surplus <= 0 or word_minted(name)
                    or (not keep[name] and name in wanted)):
                continue
            starts = _bookmark_starts(xml, name)
            # stray words first, then from the back: the first copy of a
            # name is the one Word reads
            chosen = sorted(starts, key=lambda s: (
                s[2] in marks.get(name, ()), -s[0]))[:surplus]
            for at, _end, _text in sorted(chosen, reverse=True):
                xml = _drop_start_at(xml, at)  # back to front: offsets hold
            have[name] -= len(chosen)
            gone.append(name)
        if xml != was:
            parts[part] = xml.encode("utf-8")
    return sorted(set(gone))


def bookmark_additions(original: Parts, clean: Parts) -> list[str]:
    """The bookmark names `clean` has more of than `original`, one entry
    per extra occurrence — what `tracked.build` stamps for `validate`
    (:func:`docxkit.guard.bookmarks_added`)."""
    return sorted((bookmark_names(clean) - bookmark_names(original))
                  .elements())


#: A lost-bookmark line as :func:`bookmark_changes` writes it. Both
#: ladders hand over the REJECTED view's list alone since 2026-12-15 —
#: `build` used to prefix each view's lines into one list — and the
#: prefixed spelling is still read, for a caller that kept it.
_LOST_RE = re.compile(r"^(?:rejected: )?bookmarkStart: lost (.+)$")


def inserted_only_bookmarks(diffs: list[str], redline: Parts) -> str:
    """Why the REJECTED view lost bookmarks the redline still holds.

    A bookmark is not revisable, so one present in the redline and gone
    after reject-all can only have sat on text Compare INSERTED: it
    deleted the stretch that carried the bookmark and wrote it again, and
    the bookmark went with the new copy. Measured twice on Month_of_birth
    (2026-11-19, backlog S2): R19 trimmed words on both sides of a kept
    first-mention label (`Chen2021txt`), and R17 relocated 25 exhibits
    with ``--no-moves``. Neither clean edit was wrong, and the refusal
    said only "bookmarkStart lost".

    Or it sat on text the round MOVED: Word's Reject All drops a
    bookmark spanning only a ``w:moveTo`` (25 of 25, 2026-11-22,
    `revisions._doomed_bookmarks`), and the copy it restores carries
    none. That has a paragraph of its own, since no build repair covers
    it. Returns the paragraph(s) to add to the refusal, or ``""`` when
    no lost bookmark is in the redline.
    """
    lost: list[str] = []
    for d in diffs:
        if m := _LOST_RE.match(d):
            lost += re.findall(r"'([^']+)'", m.group(1))
    xml = "".join(x for _name, x in text_parts(redline))
    held = [n for n in lost if f'w:name="{n}"' in xml]
    if not held:
        return ""
    # whole tags, read after: Word writes the attributes in either order
    starts: dict[str, tuple[str, int]] = {}
    for tag in re.finditer(r"<w:bookmarkStart\b[^>]*>", xml):
        name_m = re.search(r'\bw:name="([^"]*)"', tag.group(0))
        id_m = re.search(r'\bw:id="([^"]*)"', tag.group(0))
        if name_m and id_m:
            starts.setdefault(name_m.group(1), (id_m.group(1), tag.end()))
    moved = [n for n in held if n in starts and _moved_at(xml, starts[n][1])]
    paragraphs = []
    if moved:
        names, more = _shown(moved, xml, starts)
        paragraphs.append(
            f"{names}{more} sat on text the round MOVED (inside a "
            f"w:moveTo): Word's Reject All drops a bookmark that spans "
            f"moved text only, and the copy it moves back carries none, so "
            f"rejecting the round breaks the link to it. The build has no "
            f"repair for a move. Built with moves off, the moved text is a "
            f"deletion and an insertion, and the replant holds such a "
            f"bookmark when a deletion touches the insertion.")
    held = [n for n in held if n not in moved]
    if held:
        paragraphs.append(_reinserted_cause(*_shown(held, xml, starts)))
    return "\n".join(paragraphs)


#: A ``w:moveTo`` tag, open, close or self-closed (a paragraph-mark flag);
#: `\b` keeps ``w:moveToRangeStart`` out.
_MOVE_TO_RE = re.compile(r"<(/?)w:moveTo\b[^>]*?(/?)>")


def _moved_at(xml: str, at: int) -> bool:
    """Is offset `at` inside an open ``w:moveTo`` element?"""
    depth = 0
    for m in _MOVE_TO_RE.finditer(xml, 0, at):
        if not m.group(2):
            depth += -1 if m.group(1) else 1
    return depth > 0


def _shown(names: list[str], xml: str,
           starts: dict[str, tuple[str, int]]) -> tuple[str, str]:
    """The first six `names` with the text each bookmark marks, and the
    "and N more" for the rest."""
    shown = []
    for name in names[:6]:
        label = ""
        if name in starts:
            bid, at = starts[name]
            end = re.search(rf'<w:bookmarkEnd\b[^>]*\bw:id="{re.escape(bid)}"',
                            xml[at:])
            if end:
                label = visible_text(xml[at:at + end.start()])[:40]
        shown.append(f"{name} ({label!r})" if label else name)
    more = f" and {len(names) - 6} more" if len(names) > 6 else ""
    return ", ".join(shown), more


def _reinserted_cause(shown: str, more: str) -> str:
    """:func:`inserted_only_bookmarks`' paragraph for a re-inserted copy."""
    return (f"Compare re-inserted the text carrying {shown}"
            f"{more}: it deleted that stretch and wrote it again, so the "
            f"bookmark exists only on the INSERTED copy and rejecting the "
            f"round drops it. The clean edit is not wrong. Two shapes are "
            f"known to do it: kept text between two deletions (a trim on "
            f"both sides of a citation it keeps), and a bookmarked block "
            f"relocated with moves off. The build repairs the first "
            f"(replant_reinserted_bookmarks): over both copies when the "
            f"deleted copy is the insertion's neighbour (bookmark tags "
            f"between them aside) and holds the text once, else on a "
            f"deleted run with visible text that touches the insertion, "
            f"which then holds it in the rejected view. This one fit "
            f"neither: no deletion touches the insertion, or the label "
            f"is not a run of its own. Moves on and off and Word's "
            f"character-level comparison were all measured; none keeps "
            f"the bookmark.")


def reject_structure(base: Parts, rejected: Parts,
                     carried: Parts | Counter[str]) -> list[str]:
    """What the REJECTED view does to `base`'s structure that `carried`
    does not explain: tables, rows and section breaks by count,
    bookmarks by name (:func:`bookmark_changes`), cell properties.

    The reject side's one judge. `tracked.build` asks it with the clean
    copy as the witness and `revision validate` with the baseline plus
    what the build stamped, and until 2026-11-28 each wrote the three
    calls out for itself, so a new cause had to be wired into both
    (`e810cc7` touched both files for one) and the day it reached only
    one, the two would give different verdicts on the same redline.
    """
    return (structure_diff(structure_counts(base),
                           structure_counts(rejected),
                           skip=("bookmarkStart",))
            + bookmark_changes(base, rejected, carried)
            + cell_property_changes(base, rejected)
            + paragraph_property_changes(base, rejected)
            + extent_changes(base, rejected)
            + section_changes(base, rejected))


def accept_structure(clean: Parts, accepted: Parts,
                     original: Parts) -> list[str]:
    """What the ACCEPTED view does to `clean`'s structure that `original`
    does not explain: cell properties, sections, tables, rows, drawings
    and section breaks by count, bookmarks by name.

    The accept side's judge, kept as a list of its own. `build` used to
    prefix these lines ``accepted:`` into the reject side's list and
    refuse the whole list under `reject_check` — so `revision build`,
    which turns that refusal off and has no later gate reading the
    accepted view, published a redline whose accept lost a drawing and
    said nothing (review of 2026-12-15). It is refused under
    `accept_check` now, beside the accepted text it belongs with.
    """
    return (cell_property_changes(clean, accepted)
            + section_changes(clean, accepted)
            + structure_diff(structure_counts(clean),
                             structure_counts(accepted),
                             skip=("bookmarkStart",))
            + bookmark_changes(clean, accepted, original))


def reject_causes(structure: list[str], redline: Parts, rejected: Parts,
                  base: Parts, clean: Parts) -> list[str]:
    """The NAMED causes of a reject-side refusal, in the order said.

    `structure` is :func:`reject_structure`'s answer; `clean` is the
    document the redline accepts to, the clean copy when the caller has
    it (`build`) and the accepted view when it does not (`validate`).
    Asked only once a refusal is certain: each cause reads the views
    again. A new cause goes here, and both ladders say it.
    """
    return [c for c in (inserted_only_bookmarks(structure, redline),
                        final_paragraph_cause(rejected, base, clean),
                        final_format_cause(structure, rejected, base),
                        title_page_cause(structure))
            if c]


def final_format_cause(structure: list[str], rejected: Parts,
                       original: Parts) -> str:
    """Why a paragraph-property change survives the reject, when the
    paragraph is the body's LAST one.

    Compare writes a ``w:pPrChange`` for every paragraph whose properties
    changed except that one: AFI r13 (2026-12-13) had 34 changed and 33
    recorded, the missing one directly before the body's final
    ``w:sectPr``. The refusal alone names the paragraph; this says it is
    Compare's gap rather than the round's, and what the paper did.
    Returns ``""`` unless `structure` holds a paragraph-property finding
    and the last body paragraph is one of them.
    """
    if not any("paragraph properties:" in s for s in structure):
        return ""
    was = [p for p in _load_compare(original).parts if p.label == "body"]
    now = [p for p in _load_compare(rejected).parts if p.label == "body"]
    if not was or not now or not was[0].paras or not now[0].paras:
        return ""
    last, kept = was[0].paras[-1], now[0].paras[-1]
    if last.text != kept.text or (last.ppr == kept.ppr
                                  and last.pstyle == kept.pstyle):
        return ""
    return (f"The body's LAST paragraph ({last.text[:50]!r}) changed its "
            f"properties and Compare recorded no w:pPrChange for it — "
            f"measured on AFI r13, where it wrote one for every other "
            f"changed paragraph. Reject All keeps the new look. The paper's "
            f"repair was to give it the w:pPrChange Compare wrote on a "
            f"sibling with the same old properties, then prove both views: "
            f"`docxkit compare` on the XML reject and accept, and Word's "
            f"Reject All.")


def final_paragraph_cause(rejected: Parts, original: Parts,
                          revised: Parts) -> str:
    """Why the original's LAST body paragraph cannot be rejected back.

    Month_of_birth R17 (2026-11-19, backlog S2): Table A3's note was the
    body's last paragraph and Table 24's took its place. Built with
    moves on, rejecting the round left the old last paragraph EMPTY,
    with or without the label changes; the same pair built with moves
    off rejected it correctly. The refusal said only UNREJECTABLE.
    Returns the paragraph to add to the refusal, or ``""`` when the
    body's last paragraph did not change or the REJECTED view still
    holds it.

    Read off the rejected view itself rather than off :func:`untracked`,
    whose list stops at eight: an R17-sized round has more than eight
    mismatches before the end, and the final paragraph was never among
    them (review, 2026-11-19).
    """
    was = _paras(_root(original))
    now = _paras(_root(revised))
    if not was or not now or was[-1] == now[-1] or not was[-1].strip():
        return ""
    if was[-1] in set(_paras(_root(rejected))):
        return ""
    return (f"The body's FINAL paragraph changed ({was[-1][:50]!r} was "
            f"last, {now[-1][:50]!r} is now), and that is the paragraph "
            f"rejecting cannot bring back. Where this was measured, a "
            f"build with moves on left it empty and the same pair built "
            f"with moves off (`--no-moves`) rejected it correctly.")


def bookmark_changes(base: Parts, view: Parts,
                     carried: Parts | Counter[str]) -> list[str]:
    """What `view` does to `base`'s bookmarks that `carried` does not explain.

    A bookmark is not revisable. Compare carries the clean copy's bookmark
    ADDITIONS into both views and its DELETIONS into neither, so counting
    them refused every batch that linked a citation: Misconceptions
    (2026-09-24) rejected to 165 bookmarks against the original's 121, the
    44 extra being exactly the ones the clean copy added (`link_all` makes
    two per work) — and a batch that deleted a reference entry accepted to
    two MORE than the clean copy, `McNemar1947` and its `txt`. With
    `reject_check` the only switch, the text gate went off with it.

    So by NAME, and each view against the document it must reproduce:

    * the REJECTED view against the original, where anything gained must
      be an addition of the clean copy — ``carried`` is the clean copy (or
      the accepted view, which adds the same names to the original);
    * the ACCEPTED view against the clean copy, where anything gained must
      be a deletion — ``carried`` is the original.

    ``carried`` may also be the witness's bookmark COUNTS, which is how
    `revision validate` passes the baseline plus what the build stamped
    as the clean copy's additions — it has no clean copy of its own, and
    the redline's accepted view is no witness: a bookmark is not
    revisable, so that view holds every name the rejected one does and
    the "gained" test could never fire (review of 2026-09-24).

    Anything LOST is refused on either side: that is the DSI class, three
    citation bookmarks a move dropped on reject. Word's own `_Ref`/`_Toc`
    /`_Hlk` names are re-minted on every save (:func:`_xml.word_minted`),
    so they are judged by COUNT, with the same allowance — EXCEPT a lost
    one that a field or link in `view` still names. That is not a
    re-minted name; it is a cross-reference that will print "Error!
    Reference source not found." on the next field update, and a count
    let any `_Ref` the clean copy added hide it.
    """
    other = carried if isinstance(carried, Counter) \
        else bookmark_names(carried)
    was, now = bookmark_names(base), bookmark_names(view)
    out: list[str] = []
    named = [n for n in (was | now | other) if not word_minted(n)]
    lost = sorted(n for n in named if now[n] < was[n])
    if orphaned := sorted(n for n in was if word_minted(n)
                          and now[n] < was[n] and n in _depended_on(view)):
        lost = sorted(lost + orphaned)
    gained = sorted(n for n in named
                    if now[n] > was[n] + max(0, other[n] - was[n]))
    if lost:
        out.append(f"bookmarkStart: lost {', '.join(map(repr, lost))}")
    if gained:
        out.append(f"bookmarkStart: gained {', '.join(map(repr, gained))}, "
                   f"which the other document does not explain")

    def minted(names: Counter[str]) -> int:
        return sum(k for n, k in names.items() if word_minted(n))

    b, v, c = minted(was), minted(now), minted(other)
    if not b <= v <= b + max(0, c - b):
        out.append(f"bookmarkStart (Word's own _ names): {b} -> {v}")
    return out
