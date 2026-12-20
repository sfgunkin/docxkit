"""What an author's Word session destroyed.

Split out of the single-file ``revision.py`` on 2026-08-30. The module
is part of :mod:`docxkit.revision`; import from there.
"""
from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    # lxml arrives through `_tracked_gates._root`, lazily; named here so
    # the stubs see the walks in `_glyph` and `_counts`.
    from lxml.etree import _Element

    from ..footnotes import Footnote

from .. import tracked
from .._xml import (
    BOOKMARK_NAME_RE,
    DOCUMENT,
    ENDNOTES,
    FOOTNOTES,
    INSTR_ANCHOR_RE,
    NOTE_DEF_RE,
    NOTE_REF_RE,
    WORD_ANCHOR,
    Parts,
    ref_anchor,
    text_parts,
    visible_text,
    word_minted,
)
from ..hygiene import (
    _MATH_T_RE,
    _OMATH_RE,
    _comment_counts,
    _downgraded,
    _joined,
)

# The reject side's one text judge reads these, and it sits below the
# protocol (`tracked.reject_text`) since 2026-12-15; read back from
# there for the gates here, and for `revision._glyph`.
from ..tracked import _links
from ._common import TEXT_PARTS, M, W

_glyph = tracked._glyph

# Word's Range.Text and the raw XML spell the same document differently,
# and every difference here is presentational. Fold them before
# comparing, or the accept-paths gate reports a mismatch on every
# document containing a footnote or an equation: \x02 is a footnote
# reference mark and \x07 a cell mark; Word returns math letters from
# the Mathematical Italic block while the XML stores ASCII with m:
# markup around it; and Word gives U+2212 where the XML holds a hyphen.
#
# U+2217 is the same story one character further: Word renders the
# asterisk inside math as ASTERISK OPERATOR, which NFKC does NOT fold
# because the two are distinct characters rather than compatibility
# variants. LI7 writes its prospective-age threshold "T*" eighteen times,
# so the gate failed on that paper with ZERO revisions in the file \u2014 and
# a gate that cannot pass is one its reader learns to skip.
#
# Each entry costs a little of what the gate can see, so each one is
# here because a real document produced it. Do not add a fold on
# suspicion.
_FOLD = str.maketrans({"\u2212": "-", "\u2010": "-", "\u2011": "-",
                       "\u00a0": " ", "\u2217": "*",
                       # PRIME vs APOSTROPHE. Word's Range.Text returns
                       # U+2032 where the XML stores U+0027 in derivative
                       # notation. Parental_style writes V', S', a^E'(x)
                       # and a^X'(x) throughout its theory section, so the
                       # gate failed there with ZERO revisions in the file
                       # -- the same shape as the T* case above.
                       "\u2032": "'"})


def _norm(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).translate(_FOLD)
    return "".join(re.sub(r"[\x00-\x1f]", "", folded).split())


def _counts(root: _Element | None) -> dict[str, int]:
    if root is None:
        return {}
    return {
        "oMath": len(root.findall(".//" + M + "oMath")),
        "tables": len(root.findall(".//" + W + "tbl")),
        "ins": len(root.findall(".//" + W + "ins")),
        "del": len(root.findall(".//" + W + "del")),
        # an OMML element with no text renders as a blank box. A
        # mechanical XML accept can leave these where Word's own accept
        # prunes them, and a manuscript once shipped with visibly broken
        # equations that way.
        "empty_shells": sum(1 for om in root.iter(M + "oMath")
                            if not any((t.text or "")
                                       for t in om.iter(M + "t"))),
    }


def _bookmarks(parts: Parts) -> set[str]:
    return {n for name, blob in parts.items()
            if name in TEXT_PARTS
            for n in BOOKMARK_NAME_RE.findall(blob.decode("utf-8", "replace"))
            if not word_minted(n)}          # Word's own _Toc/_Ref names


@dataclass(frozen=True)
class Loss:
    """Structure the hand-back no longer carries, named so it can be OK'd."""

    kind: str        # link | footnote | endnote | bookmark |
                     # comment | glyph
    what: str        # the anchor, the note's text, the bookmark's name
    #: Do the WORDS this thing carried survive in the hand-back? The
    #: report's whole explanation turns on it — "the words all survive,
    #: so no content layer above shows it" is the signature of Word
    #: collapsing a paragraph, and is false of a passage the author
    #: deleted. `None` where the question does not apply (a glyph, a
    #: comment count) and the explanation must not claim either.
    words: bool | None = None
    #: How many things this one entry stands for: 1, except the "N more,
    #: unnamed" entry `_lost_notes` writes when it cannot name them all.
    #: Carried, so a reader counts losses without parsing the message
    #: back (`_cut_named` did, with a regex; review of 2026-10-24).
    count: int = 1

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.what}"

    def __str__(self) -> str:
        return f"{self.kind} {self.what[:70]!r}"


@dataclass(frozen=True)
class Relabelled:
    """A link whose ANCHOR survived and whose visible text changed."""

    anchor: str
    was: str
    now: str

    @property
    def unbalanced(self) -> str:
        """The bracket the new label opens or closes and the other does not.

        RE-LABELLED exists to say "the anchor is intact, nothing is
        lost, do not block the baseline" — which is right about the
        anchor and silent about the SPAN. An author turning a narrative
        citation parenthetical leaves Word holding the old right-hand
        boundary, so the link covers `Klimaviciute and Pestieau 2023)`:
        a closing bracket with no opening one inside the blue. That is
        damage wearing a re-label's clothes, and this is what tells the
        two apart.
        """
        from ..citations import unbalanced_span

        return unbalanced_span(self.now)

    def __str__(self) -> str:
        return f"link {self.anchor}: {self.was[:40]!r} -> {self.now[:40]!r}"


def _link_changes(working: Parts, prev: Parts,
                  ) -> tuple[list[Loss], list[Relabelled]]:
    """Links the hand-back LOST, and links it merely RE-LABELLED.

    `_links` keys a link by the (anchor, label) pair, which is right for
    finding a link Word ate — and reads an author's own edit of the
    visible text as a loss. DSI's R24.1 re-labelled four back-link
    fields on purpose («UN 2026» -> «United Nations 2026»); all four
    bookmarks were present, all four fields still named them, and
    `citations.audit_links` reported 152 links and 0 broken. `baseline`
    refused anyway, and the paper passed `--accept-loss` four times
    after checking each anchor by hand (2026-08-19).

    A gate that refuses a legitimate edit teaches the person to wave it
    through, and the next real loss goes the same way. So the pair is
    split on the one fact that decides it: a link is LOST when its
    anchor is no longer linked from anywhere in the hand-back, and
    RE-LABELLED when it is. Only the first blocks.

    Paired off one for one, so an anchor that was linked twice and comes
    back once still reports the link that went: each gone label consumes
    one gained label for the same anchor, and what is left over is a
    loss.

    **Word's own anchor is not "the same anchor".** Every ``_Ref…``
    cross-reference is keyed under one stand-in (:data:`WORD_ANCHOR`),
    since Compare re-mints the names — so for those the rule above
    paired any gone label with any gained one: Figure 4's
    cross-reference, eaten, with one to Table 5 the author inserted the
    same sitting, printed as a re-label and never refused (review of
    2026-12-20). Those are judged field by field
    (:func:`_word_changes`): one is lost when the FIELD is gone, and
    re-labelled when it stands and reads otherwise. A paper's own
    anchor is judged as before, by the anchor.
    """
    was, now = _links(prev), _links(working)
    word_lost, word_moved = _word_changes(working, prev)
    gone = sorted(
        [(anchor, label) for anchor, label in (was - now).elements()
         if anchor != WORD_ANCHOR]
        + [(WORD_ANCHOR, label) for label in word_lost])
    gained = Counter(now - was)
    still_linked = {anchor for anchor, _label in now}
    # Do the link's WORDS survive in the hand-back? That is what separates
    # the two causes a lost link has, and the report asserted one of them
    # for both. See `losses` for the measurement.
    #
    # Asked of PLAIN text, by count: a link Word ate leaves its label as
    # one more unlinked occurrence than the previous round had, and a
    # mention the author deleted leaves none. "Is the label anywhere?"
    # answered yes for every "Table 1" a paper mentions more than once:
    # on Month_of_birth four links whose sentences the author deleted
    # were listed as "the words SURVIVE", pointing at a repair that
    # linked nothing (2026-11-12). Each lost link spends one. Counted as a
    # whole label: a substring count read every "Table 12" as one more
    # "Table 1", and a new mention of another table revived the loss.
    plain_was, plain_now = _plain(prev), _plain(working)
    spare: Counter[str] = Counter()
    for _anchor, label in gone:
        key = label.strip()
        if key and key not in spare:
            spare[key] = (_occurrences(plain_now, key)
                          - _occurrences(plain_was, key))
    lost: list[Loss] = []
    relabelled = [Relabelled(WORD_ANCHOR, old, new)
                  for old, new in sorted(word_moved)]
    for anchor, label in gone:
        fresh = sorted(lab for (a, lab), n in gained.items()
                       if a == anchor and n > 0)
        if anchor != WORD_ANCHOR and anchor in still_linked and fresh:
            gained[(anchor, fresh[0])] -= 1
            relabelled.append(Relabelled(anchor, label, fresh[0]))
        else:
            key = label.strip()
            kept = bool(key) and spare[key] > 0
            if kept:
                spare[key] -= 1
            lost.append(Loss("link", f"{anchor} ({label[:40]})",
                             words=kept))
    return lost, relabelled


#: The FAMILY of a Word-minted anchor is the LAST run of letters before
#: the digits its name ends in, case kept: `_Ref123` is `Ref`,
#: `_ENREF_2` is `ENREF`, and `_Toc123` and `__RefHeading___Toc1` are
#: both `Toc` — the second is how LibreOffice writes a heading's anchor
#: back, and read from the front of the name it was a family of its
#: own, so a round trip through Writer was every contents line lost.
#: A name with no letters in it falls in one family with its like.
_FAMILY_RE = re.compile(r"[^\W\d_]+")

#: The WORD of a link's label is what stands before its number —
#: `Figure`, `Table`, `Section`, and nothing for a contents line — so
#: this is where the label is cut.
_LABEL_WORD_RE = re.compile(r"\d")


def _word_changes(working: Parts, prev: Parts,
                  ) -> tuple[list[str], list[tuple[str, str]]]:
    """Word's own anchors: the labels of the links that WENT, and
    ``(was, now)`` for each that stands and reads otherwise.

    **A count rule, and it gives up most of what the review's rev-3
    asked for.** Two stricter rules were written on 2026-12-20 and both
    refused innocent hand-backs, found by two independent reads: one
    asked where each link STOOD and refused every renumbering; the next
    held that a name gone is a field gone, and refused a sentence moved
    into a footnote, a caption deleted and re-inserted, a rebuilt table
    of contents and a Compare beside an `_ENREF_` that kept its name.
    All of those baselined before the pass. So:

    1. **By NAME, over the whole document**, every story together. An
       anchor that is still a link's target anywhere on the hand-back
       is that link, wherever it stands and whatever it reads — a
       sentence moves between the body and a note with its field.
       One anchor cited several times (by number, "above", by page)
       pairs its citations as step 3 does: equal label, then label
       word, then reading order.
    2. **What is left is COUNTED, per family** (:data:`_FAMILY_RE`): a
       `_Toc` link or an `_ENREF_` one never stands in for a `_Ref`.
       A family has lost something only when MORE of its links are
       unmatched on the previous side than on the hand-back, and it
       has lost the difference. A cut in one family beside an
       addition in another is therefore refused, on purpose: the link
       named really is gone, and a lone deliberate cut is refused on
       every tree.
    3. **Which ones** — the unmatched pair first by equal label, then
       within one LABEL WORD (:data:`_LABEL_WORD_RE`: a Figure with a
       Figure, a Table with a Table) in reading order, and only then
       across words; the previous-side links left without a partner
       are the ones named. The order decides what is PRINTED, never
       how many are lost. Without the middle step an ordinary
       renumbering after a re-mint — a figure and a table inserted at
       the top — printed `Figure 1 -> Table 3`, the one line that is
       the reader's signal for the residue below.

    Every pair that reads otherwise is returned for a RE-LABELLED
    line, by name or not. A link that is simply NEW has no line: the
    report has no place that says "new".

    RESIDUE — the original rev-3 defect, STILL OPEN. Within one
    family, one link eaten and another inserted leaves the count where
    it was, and reads as a re-labelling whenever the eaten link's name
    is gone: `Figure 4 -> Table 5` is printed and nothing refuses. So
    does a cross-reference flattened in the body beside one typed into
    a note. Two files cannot tell that from a caption re-inserted, and
    what Word does to `_Ref` names on a save, a field update and a
    Compare has not been measured on real prev / hand-back pairs: no
    tighter rule should be written before it is.
    """
    from .._xml import _placed_links

    def links(parts: Parts) -> list[tuple[str, str]]:
        return [(name, label) for _part, xml in text_parts(parts)
                for name, label, _start, _end
                in sorted(_placed_links(xml), key=lambda x: x[2])
                if word_minted(name)]

    def family(name: str) -> str:
        runs = _FAMILY_RE.findall(name.rstrip("0123456789"))
        return runs[-1] if runs else ""

    def label_word(label: str) -> str:
        return _LABEL_WORD_RE.split(label, maxsplit=1)[0].strip()

    lost: list[str] = []
    moved: list[tuple[str, str]] = []
    now = links(working)
    before = links(prev)
    for alike in (lambda a, b: a == b,
                  lambda a, b: label_word(a) == label_word(b),
                  lambda _a, _b: True):
        for link in list(before):
            twin = next((x for x in now
                         if x[0] == link[0] and alike(link[1], x[1])), None)
            if twin is not None:
                moved.append((link[1], twin[1]))
                before.remove(link)
                now.remove(twin)
    left: dict[str, list[str]] = {}
    for name, label in before:
        left.setdefault(family(name), []).append(label)
    for kind, old in left.items():
        new = [label for name, label in now if family(name) == kind]
        for label in list(old):
            if label in new:
                new.remove(label)
                old.remove(label)
        for word in dict.fromkeys(map(label_word, old)):
            for pair in list(zip(
                    [x for x in old if label_word(x) == word],
                    [x for x in new if label_word(x) == word],
                    strict=False)):
                moved.append(pair)
                old.remove(pair[0])
                new.remove(pair[1])
        moved += zip(old, new, strict=False)
        lost += old[len(new):]
    return lost, [(a, b) for a, b in moved if a != b]


def _plain(parts: Parts) -> str:
    """Every word a reader can see that is NOT inside a link, one stream.

    All text parts, a paragraph to a line: a citation moved from the
    body into a footnote has not been deleted. Linked words are masked,
    because a label that is still linked elsewhere is not the one that
    lost its link. ONLY links: a REF or a Zotero/EndNote field shows
    words a reader sees, and `citations.masked_visible_text` masks every
    field (it is asking where a link may go), so a label surviving in
    one read as deleted.
    """
    from .._xml import (
        _FIELD_RE,
        _HYPERLINK_EL_RE,
        INSTR_RE,
        PARA_RE,
        T_RE,
        span_holding,
    )

    def plain(para: str) -> str:
        links = [m.span() for m in _HYPERLINK_EL_RE.finditer(para)]
        links += [m.span() for m in _FIELD_RE.finditer(para)
                  if "HYPERLINK" in "".join(INSTR_RE.findall(m.group(1)))]
        return "".join(
            "\x00" * len(text) if span_holding(t.start(), links) is not None
            else text
            for t in T_RE.finditer(para)
            for text in [html.unescape(t.group(1))])

    return "\n".join(plain(m.group(0))
                     for _name, xml in text_parts(parts)
                     for m in PARA_RE.finditer(xml))


def _occurrences(text: str, label: str) -> int:
    """How often `label` stands in `text` as itself, not inside a longer
    word or number: "Table 1" is not in "Table 12" or "Table 1a"."""
    return len(re.findall(rf"(?<!\w){re.escape(label)}(?!\w)", text))


def relabelled_links(working: Parts,
                     prev: Parts) -> list[Relabelled]:
    """Links whose visible text an author changed, anchors intact.

    Reported, never refused — see :func:`_link_changes` for why the two
    are told apart at all.
    """
    return _link_changes(working, prev)[1]


def losses(working: Parts,
           prev: Parts) -> list[Loss]:
    """What an author's Word session destroyed, and no text diff shows.

    The protocol's safety claim is that ``working.docx`` is the one file
    and its state is readable. Between the hand-back and
    :func:`baseline`, nothing used to fail on lost CONTENT: `ingest`
    printed it, `validate` checked the batch (and on a hand-back there
    is no batch), and `baseline` copied.

    **LI7, 2026-08-15.** The manuscript came back missing three Figure 4
    cross-references, a European Commission 2024 citation, and footnote
    15 entire — note, reference, and the link inside it. Measured
    through the chain, nothing the toolkit built had lost them:

    ======================  =====  =====  =====
    stage                   body   note   notes
                            links  links
    ======================  =====  =====  =====
    prev                    33     15     19
    the edited clean build  33     15     19
    the Compare redline     33     15     19
    after the author's      **28** **14** **18**
    session
    ======================  =====  =====  =====

    Word had collapsed one paragraph into a single run to make four
    copyedits, and every link and the note reference in it went at once.
    Then it RENUMBERED: 19 notes became 18 with the ids still
    contiguous, so there is no gap to notice and no id to miss. Counting
    is the only way to see it, which is why the notes are matched on
    their TEXT here rather than on their id.

    Returns one entry per lost thing. Empty is the ordinary case: an
    author who edits prose loses none of this — and, since 2026-08-19,
    an author who RE-LABELS a link keeps it: see
    :func:`relabelled_links`, which is reported rather than refused.

    **A lost link has two causes, and they need opposite actions.** Word
    collapsing a paragraph strips the hyperlink and keeps the words, and
    `r2`/`r11` put such a link back. An author DELETING the sentence
    takes the words with it, and there is nothing to put back — the cut
    is the edit. `Loss.words` measures which: is the link's own label
    still visible anywhere in the hand-back? Measured 2026-09-08 on
    Aging_Well, one report holding both kinds — 4 links whose mentions
    were intact (`Robeyns2005`, `North1990`, `Box2` twice; r2/r11
    restored all four) and 5 whose mentions were gone (`Cox1987`,
    `WorldBank1994`, `Holzmann2005`, `Barr2010`, `OECD2006`, each cited
    in one place and that place cut). Reported as one list under one
    explanation, the reader either runs the repair lane hoping it covers
    everything or reads five deliberate cuts as damage.

    Notes, bookmarks, comments and glyphs leave `words` at `None`: Word
    eating a footnote takes the definition and its text together (LI7's
    note 15 above), so the question does not separate anything there and
    the report must not answer it.
    """
    out: list[Loss] = []
    out += _link_changes(working, prev)[0]
    out += _lost_notes(working, prev)
    out += _downgraded_math(working, prev)
    out += [Loss("bookmark", name)
            for name in sorted(_bookmarks(prev) - _bookmarks(working))]
    out += _lost_comments(working, prev)
    return out


def _comment_what(key: tuple[str, str]) -> str:
    """How a lost comment is NAMED: its author and its whole text."""
    return f"{key[0]}: {key[1]}"


def _lost_comments(working: Parts, prev: Parts) -> list[Loss]:
    """Comments `prev` holds that the hand-back does not — by WHICH
    comment, never by how many.

    Counted, a comment Word ate was offset by every comment the round
    ADDED, and since `[batch] classify` the protocol adds its own: two
    referee comments in `prev`, five comments in the hand-back after a
    classified batch put four balloons in, one referee comment gone with
    its anchor, and `baseline` made the loss permanent with nothing said
    (review of 2026-10-24). So a comment is its author and its text, the
    key `hygiene` already reads two copies of one note by, and the lost
    are the multiset difference.

    An EMPTY comment has no text to be known by, and is still counted.
    """
    was, now = _comment_counts(prev), _comment_counts(working)
    out = [Loss("comment", _comment_what(key))
           for key in sorted((was - now).elements())]
    empty = ((tracked.package_counts(prev)["comments"] - was.total())
             - (tracked.package_counts(working)["comments"] - now.total()))
    if empty > 0:
        out.append(Loss("comment", f"{empty} empty comment(s) gone"))
    return out


def _downgraded_math(working: Parts,
                     prev: Parts) -> list[Loss]:
    """Equation runs the author's Word session flattened to ASCII.

    Word rewrites OMML on accept-and-save as readily as on Compare, and
    downgrades U+2212 MINUS SIGN to a hyphen while it is there. It is
    not a content change and no text gate sees it: `losses` counted
    links, notes, bookmarks and comments, and the paper still rendered.

    AFI lost all four of its minus signs this way, twice — wave 1 and
    wave 2 — and `baseline` copied the result over `prev.docx` both
    times, after which the hyphens ARE the truth and the next reject-all
    measures against them. The paper's own log records the workaround as
    "not optional on this manuscript".

    Reported as a LOSS rather than repaired here, and matched the way
    `restore_math_glyphs` matches: a run the baseline has is gone, and a
    run has appeared that is exactly it with the glyphs flattened. An
    author who genuinely rewrote an equation is not reported, because
    the two texts would not correspond that way.

    **And the way it matches is by run, then by EQUATION.** The same
    save that flattens the glyph may redraw the run boundaries round it,
    which is why the repair has a second pass
    (:func:`docxkit.hygiene._restore_by_equation`). This gate had the
    first alone: `a`, U+2212, `b` in one run, handed back as the runs
    `a-` and `b`, matched no run, so
    nothing was reported, `baseline` recorded the hyphen, and the repair
    that would have found it was never asked for (review of 2026-12-20).
    An equation is named whole only when no run of it was named already,
    so one flattening stays one loss.
    """
    def texts(parts: Parts, pattern: re.Pattern[str],
              read: Callable[[re.Match[str]], str]) -> Counter[str]:
        found: Counter[str] = Counter()
        for name, blob in parts.items():
            if name.endswith(".xml"):
                found.update(read(m) for m in pattern.finditer(
                    blob.decode("utf-8", "replace")))
        return found

    def flattened(was: Counter[str], now: Counter[str],
                  ) -> list[tuple[str, str]]:
        # The text that APPEARED, by its downgraded form: Word flattens
        # a dash to a hyphen in one position and to U+2212 in another
        # (see `MATH_DOWNGRADES`), so the gained text is not always the
        # lost one downgraded — it is one that downgrades to the same
        # thing.
        gained: dict[str, str] = {}
        for text in sorted(now - was):
            gained.setdefault(_downgraded(text), text)
        return [(text, gained[_downgraded(text)])
                for text, _n in sorted((was - now).items())
                if _downgraded(text) != text and _downgraded(text) in gained]

    by_run = flattened(texts(prev, _MATH_T_RE, lambda m: m.group(2)),
                       texts(working, _MATH_T_RE, lambda m: m.group(2)))
    by_equation = flattened(
        texts(prev, _OMATH_RE, lambda m: _joined(m.group(0))),
        texts(working, _OMATH_RE, lambda m: _joined(m.group(0))))
    named = [text for text, _now in by_run]
    return [Loss("glyph", f"{text} -> {now}") for text, now in by_run] + [
        Loss("glyph", f"{text} -> {now}") for text, now in by_equation
        if not any(run in text for run in named)]


def _notes(parts: Parts, part: str, kind: str) -> list[Footnote]:
    from ..footnotes import find_all

    blob = parts.get(part)
    if blob is None:
        return []
    return [f for f in find_all(blob.decode("utf-8", "replace"), kind=kind)
            if f.text]


def _lost_notes(working: Parts,
                prev: Parts) -> list[Loss]:
    """Notes the hand-back no longer HAS — never merely reworded ones.

    The first version compared note TEXT as a multiset, so editing one
    character inside a footnote read as the old note having vanished.
    LI7 hit it the same day (2026-08-15) and it BLOCKED the paper: gate
    D4 split a section, footnote 13's "throughout Sections 4-6" became
    "4-7", and `baseline` refused to record a manuscript that had lost
    nothing. Text is the right identity for a link LABEL and the wrong
    one for a note, because a note is prose an author edits.

    So the decision is made on the REFERENCE: a note whose marker is
    still in the body has not been lost, however much its wording
    changed. Never by id, because Word renumbers ids on save — that is
    the whole reason the ids cannot be trusted here (see
    :func:`docxkit.renumber.footnotes`).

    **And not by the count alone**, which is what stood in for the
    reference until 2026-12-20: ``len(was) - len(now)``. A note Word ate
    in a sitting where the author also typed one counted zero, and
    `baseline` made it permanent — the net count the comment gate was
    cured of on 2026-10-24. So each old note is looked for
    (:func:`_orphaned`): by its words, then by its PLACE among the notes
    that came back word for word, then by most of its words anywhere.
    One with no counterpart is the loss, however many notes there are
    now. With nothing added that is the count, as before.

    The text is still used to SAY which note went, and a note whose
    wording another note still carries ("Ibid.") is counted and not
    named.
    """
    out: list[Loss] = []
    for kind, part in (("footnote", FOOTNOTES), ("endnote", ENDNOTES)):
        was = _notes(prev, part, kind)
        now = _notes(working, part, kind)
        orphans = _orphaned([f.text for f in was], [f.text for f in now])
        gone = len(orphans)
        if gone <= 0:
            continue
        # which ones: the orphans first, then — best effort — the other
        # notes whose text no longer appears anywhere. A note whose text
        # IS still there cannot be told from its twin, so say plainly
        # when we cannot name them.
        texts = Counter(f.text for f in now)
        first = sorted(text for text in orphans if not texts[text])
        rest = Counter(f.text for f in was if not texts[f.text])
        rest.subtract(first)
        named = (first + sorted((+rest).elements()))[:gone]
        out += [Loss(kind, text) for text in named]
        if len(named) < gone:
            out.append(Loss(kind,
                            f"{gone - len(named)} more, unnamed — "
                            f"{len(was)} {kind}s before, {len(now)} now",
                            count=gone - len(named)))
    return out


#: The share of its words a note must keep to be the same note in
#: ANOTHER place. Word tokens, so punctuation and a changed number do
#: not count against it: two unrelated notes of these papers share a
#: fifth of their words at most ("the", "of", "is"), and a note with one
#: word changed keeps nine tenths. In its own place no share is asked.
_SAME_NOTE = 0.6


def _orphaned(was: Sequence[str], now: Sequence[str]) -> list[str]:
    """The notes of `was` no note of `now` stands for, by their text.

    A note that came back word for word is itself, wherever it stands.
    Of the rest, an old and a new note are one note when they stand in
    the same PLACE — after the same number of word-for-word notes, which
    is where the reference is, since Word writes the notes in reference
    order — or keep :data:`_SAME_NOTE` of their words. Paired off best
    match first, one for one.

    The residue, and it is the old defect in its last corner: a note
    eaten and another typed between the same two unchanged notes read
    as one note reworded.

    And the residue the other way, a FALSE refusal (recheck of
    2026-12-20, N5-N7): a note REWRITTEN past :data:`_SAME_NOTE` whose
    sentence also MOVED past an unchanged note — [A, X, B] handed back
    as [A, B, Y] — has neither its place nor its words, and is reported
    lost. Nothing in the two files tells it from X deleted and Y added,
    which is the loss this function exists to refuse, so it stays
    refused; `baseline` says so in its refusal and the printed
    ``--accept-loss`` value is the way on.
    """
    def unmatched(texts: Sequence[str],
                  others: Sequence[str]) -> list[tuple[int, str]]:
        spare, kept = Counter(others), 0
        out: list[tuple[int, str]] = []
        for text in texts:
            if spare[text] > 0:
                spare[text] -= 1
                kept += 1
            else:
                out.append((kept, text))
        return out

    old, new = unmatched(was, now), unmatched(now, was)
    if not old or not new:
        return [text for _place, text in old]
    words = [re.findall(r"\w+", text.lower()) for _place, text in old + new]
    pairs: list[tuple[float, bool, int, int]] = []
    for i, (place, _text) in enumerate(old):
        for j, (there, _other) in enumerate(new):
            share = SequenceMatcher(None, words[i], words[len(old) + j],
                                    autojunk=False).ratio()
            if place == there or share >= _SAME_NOTE:
                pairs.append((share, place == there, i, j))
    met: set[int] = set()
    taken: set[int] = set()
    for _share, _here, i, j in sorted(pairs, key=lambda p: (-p[0], not p[1],
                                                            p[2], p[3])):
        if i not in met and j not in taken:
            met.add(i)
            taken.add(j)
    return [text for i, (_place, text) in enumerate(old) if i not in met]


#: The kinds a batch can propose deleting, so the only ones
#: :func:`batch_deletions` may excuse. A glyph Word flattened is never a
#: batch's proposal. A comment is, since 2026-10-24: a batch that does
#: not carry a comment of the truth took it out, and the author was
#: never offered it.
BATCH_KINDS = ("footnote", "endnote", "bookmark", "link", "comment")


def _structure(parts: Parts, kind: str) -> Counter[str | tuple[str, str]]:
    """Everything of `kind` in `parts`, as the multiset `losses` reads."""
    found: Counter[str | tuple[str, str]] = Counter()
    if kind in ("footnote", "endnote"):
        part = FOOTNOTES if kind == "footnote" else ENDNOTES
        # Read through Word's glyph downgrades. One note's equation came
        # back with U+2212 as a hyphen (Month_of_birth R41), which made
        # the accepted view and the hand-back unequal, and so every note
        # the batch cut a LOSS — while the flattened glyph was already
        # reported as its own `glyph` loss. The downgrade is that loss,
        # not a note that came or went.
        found.update(_downgraded(f.text) for f in _notes(parts, part, kind))
    elif kind == "bookmark":
        found.update(_bookmarks(parts))
    else:
        found.update(_links(parts))
    return found


#: Where a run of text sits in a proposal: kept, inserted or deleted.
_SAME, _INS, _DEL = 0, 1, 2
_STATE_OF = {W + "ins": _INS, W + "moveTo": _INS,
             W + "del": _DEL, W + "moveFrom": _DEL}
#: Unchanged characters either side of a deletion that the hand-back
#: must still hold, folded by `_norm`. Enough that a short sentence
#: elsewhere cannot stand in for the place; short enough that a copyedit
#: a sentence away does not hide it.
_CONTEXT = 20


#: Where a part's text begins and ends, in a reading. A cut at the first
#: or last text of a part has nothing unchanged on that side, and read
#: without these its accepted reading was the other side alone — words
#: every hand-back holds, accepted or not (review of 2026-10-24). With
#: them, a cut at the end of the part is shown accepted only by a
#: hand-back that ENDS where the proposal accepted ends. Control
#: characters, so `_norm` never produces either.
_START, _END = "\x00", "\x01"


class _Mark(NamedTuple):
    """A note reference, a bookmark start or a link, where it sits in a
    stream."""

    kind: str        # footnote | endnote | bookmark | link
    key: str         # the note's id, the bookmark's name, the anchor
    state: int
    at: int          # index into the stream's text pieces it precedes


def _link_state(el: _Element, state: int) -> int:
    """A `w:hyperlink`'s state: its own, or DELETED when every word it
    shows is — Compare deletes a link's label inside the element as
    readily as it deletes the element."""
    if state != _SAME:
        return state
    shown = [t.tag for t in el.iter(W + "t", W + "delText")]
    return _DEL if shown and all(t == W + "delText" for t in shown) \
        else state


def _stream(root: _Element | None,
            ) -> tuple[list[tuple[str, int]], list[_Mark]]:
    """A part's text in document order, each piece with its state, and
    the note references, bookmark starts and internal links between the
    pieces.

    A link is marked where it starts: a ``w:hyperlink`` by its anchor, a
    field by the anchor its instruction names — read from ``instrText``
    and ``delInstrText`` both, since Compare writes almost every link it
    deletes as a field whose code is deleted with it — once the field's
    ``separate`` (or its ``end``) says the instruction is complete.
    """
    texts: list[tuple[str, int]] = []
    marks: list[_Mark] = []
    if root is None:
        return texts, marks
    note_kind = {W + "footnoteReference": "footnote",
                 W + "endnoteReference": "endnote"}
    fields: list[tuple[list[str], int] | None] = []    # instr, its state
    stack: list[tuple[_Element, int]] = [(root, _SAME)]
    while stack:
        el, state = stack.pop()
        tag: object = el.tag
        if not isinstance(tag, str):
            continue                       # a comment or a PI
        if tag in (W + "t", W + "delText", M + "t"):
            texts.append((el.text or "", state))
            continue
        if tag in note_kind:
            marks.append(_Mark(note_kind[tag], el.get(W + "id") or "",
                               state, len(texts)))
            continue
        if tag == W + "bookmarkStart":
            marks.append(_Mark("bookmark", el.get(W + "name") or "",
                               state, len(texts)))
            continue
        if tag == W + "fldChar":
            kind = el.get(W + "fldCharType")
            if kind == "begin":
                fields.append(([], state))
            elif kind in ("separate", "end") and fields:
                _field_mark(fields, marks, len(texts))
                if kind == "end":
                    fields.pop()
            continue
        if tag in (W + "instrText", W + "delInstrText"):
            if fields and fields[-1] is not None:
                instr, _ = fields[-1]
                if not instr:
                    fields[-1] = (instr, state)
                instr.append(el.text or "")
            continue                       # code, not text a reader sees
        if tag in (W + "rPrChange", W + "pPrChange"):
            continue                       # no text a reader sees
        if tag == W + "hyperlink" and el.get(W + "anchor"):
            marks.append(_Mark("link", el.get(W + "anchor") or "",
                               _link_state(el, state), len(texts)))
        inner = _STATE_OF.get(tag, state) if len(el) else state
        stack.extend((kid, inner) for kid in reversed(list(el)))
    return texts, marks


def _field_mark(fields: list[tuple[list[str], int] | None],
                marks: list[_Mark], at: int) -> None:
    """Mark the innermost open field as a link, once, if it is one."""
    top = fields[-1]
    if top is None:
        return                             # already marked, or not a link
    instr, state = top
    code = "".join(instr)
    hm = INSTR_ANCHOR_RE.search(code)
    anchor = hm.group(1) if hm else ref_anchor(code)
    if anchor is not None:
        marks.append(_Mark("link", anchor, state, at))
    fields[-1] = None


def _once(needle: str, hay: str) -> bool:
    """Does `needle` occur in `hay` exactly once, overlaps counted?"""
    at = hay.find(needle)
    return at >= 0 and hay.find(needle, at + 1) < 0


def _reading(texts: Sequence[tuple[str, int]], drop: int) -> str:
    """A whole stream as one reading, its ends marked."""
    return _START + _norm("".join(t for t, s in texts if s != drop)) + _END


def _accepted_here(texts: Sequence[tuple[str, int]], at: int,
                   handback: str, proposed: str) -> bool | None:
    """Does the hand-back read the proposal ACCEPTED at `at`, and not
    rejected?

    The changed text around `at` and `_CONTEXT` unchanged characters
    either side — or the part's own end, where it comes first — read
    both ways. Accepted, the hand-back holds the first reading and not
    the second. Anything else is not evidence, and the caller keeps the
    loss: the cut rejected, the place copyedited, a cut with no words
    (both readings are one), and a reading that is not ONE place — found
    twice in the hand-back, or twice in the proposal accepted
    (`proposed`), as a context repeated by duplicated table rows is
    (review of 2026-10-24).

    `None` for the cut with no words: both readings are one, so the place
    is no evidence either way. Not False, which is evidence AGAINST —
    :func:`batch_deletions` trusts a mark-only cut on the author's call
    (2026-12-02) and must still refuse a cut the words show rejected.
    """
    def changed(i: int) -> bool:
        text, state = texts[i]
        return state != _SAME or not _norm(text)

    lo, hi = at, at
    while lo > 0 and changed(lo - 1):
        lo -= 1
    while hi < len(texts) and changed(hi):
        hi += 1
    for step in (-1, 1):
        kept = 0
        while kept < _CONTEXT:
            i = lo - 1 if step < 0 else hi
            if not 0 <= i < len(texts):
                break
            if texts[i][1] == _SAME:
                kept += len(_norm(texts[i][0]))
            if step < 0:
                lo -= 1
            else:
                hi += 1
    head = _START if lo == 0 else ""
    tail = _END if hi == len(texts) else ""
    window = texts[lo:hi]
    accepted = head + _norm("".join(t for t, s in window if s != _DEL)) + tail
    rejected = head + _norm("".join(t for t, s in window if s != _INS)) + tail
    if accepted == rejected:
        return None
    return (_once(accepted, handback)
            and _once(accepted, proposed) and rejected not in handback)


_Read = tuple[list[tuple[str, int]], list[_Mark], str, str]


def _places(proposal: Parts, working: Parts,
            wanted: Callable[[_Mark], bool],
            read: dict[str, _Read] | None = None,
            ) -> list[tuple[_Mark, bool | None]]:
    """Every `wanted` mark in the proposal's text parts, each with
    whether the hand-back shows its place ACCEPTED (:func:`_accepted_here`).

    A key the proposal holds twice in one part — a note id, a bookmark
    name — is no identity, and is never shown. A link's anchor is not
    one either (a citation repeated), and need not be: a link is shown
    by its place alone.

    `read` keeps each part's parse for the next call: `batch_deletions`
    asks once per kind, and parsed both packages afresh every time —
    3.9 to 5.1 s of a 10 MB hand-back (review of 2026-10-24).
    """
    from ..tracked import _root

    read = {} if read is None else read
    out: list[tuple[_Mark, bool | None]] = []
    for name in TEXT_PARTS:
        if name not in read:
            texts, marks = _stream(_root(proposal, name))
            here, _ = _stream(_root(working, name))
            read[name] = (texts, marks, _reading(here, _DEL),
                          _reading(texts, _DEL))
        texts, marks, handback, proposed = read[name]
        chosen = [m for m in marks if wanted(m)]
        if not chosen:
            continue
        seen = Counter((m.kind, m.key) for m in marks)
        for mark in chosen:
            unique = mark.kind == "link" or seen[(mark.kind, mark.key)] == 1
            out.append((mark, _accepted_here(texts, mark.at, handback,
                                             proposed) if unique else False))
    return out


def batch_deletions(gone: Sequence[Loss], working: Parts, prev: Parts,
                    proposal: Parts) -> tuple[list[Loss], list[Loss]]:
    """``(deleted by the batch, still lost)``: `gone`, split in two.

    HPPA_Index, 2026-10-09: a batch deleted footnote 8, the author
    accepted it, and `baseline` refused with ``LOST (1)`` until it was
    handed ``--accept-loss`` for the batch's own proposal. The loss gate
    is there for what WORD ate, and an exemption typed every round is the
    habit that waves the next real loss through.

    **One loss is never matched to one deletion**, which is what the
    first attempt did (344f49c, reverted in 4deb0f9): a `Loss.key` is
    not an identity. A repeated citation shares one key, and a reworded
    note's old text is named as lost beside the note Word really ate.
    So a whole KIND is excused or none of it, and only when the files
    prove the hand-back is the proposal with every change of that kind
    accepted:

    * the proposal's REJECTED view holds exactly what `prev` holds, so
      it was built on this truth;
    * its ACCEPTED view holds exactly what `working` holds, so nothing
      else of that kind came or went. A note the author reworded, a
      deletion rejected, a link Word stripped, any of these breaks the
      equality, and every loss of that kind then blocks as before.

    **And the equality is not enough, because it is a count** (review
    of 2026-10-14). The author REJECTS the cut of "Claim 2." and its
    note, Word collapses the paragraph and eats the note anyway, and the
    hand-back's notes equal the accepted view's to the letter; two notes
    of the same words, the batch cutting one and Word eating the other,
    do the same. So each deletion the batch made has to be shown
    ACCEPTED at its own place: the words around it read as the proposal
    accepted and not as it rejected (:func:`_accepted_here`).
    A note is excused only when EVERY note of its kind the batch cut is
    shown so, because the loss list cannot say which note is which; a
    LINK the same way, every link the batch cut, since an anchor is no
    identity either (a citation repeated). A bookmark, whose name is its
    identity, one by one — and against `prev` alone, not the accepted
    view: `revision build` asks for a bookmark Compare restored to be
    deleted by hand after the promote, and doing so made the bookmarks
    unequal and every bookmark the batch cut LOST (review of
    2026-10-24). A cut with no words in it — the reference mark alone,
    HPPA's footnote 8 — reads the same accepted, or rejected with its
    note eaten by Word, and so cannot be shown. It was kept a loss until
    2026-12-02; it is now TRUSTED when the kind is built on the truth
    and its accepted view equals the hand-back, which is the author's
    call after Month_of_birth R41 had to name six notes by hand, four of
    them mark-only. The residue — rejected, and the note then eaten by
    Word — is the accepted risk. A cut whose words show it rejected still
    refuses the whole kind.

    A link was excused on the equality and "its words are gone" alone
    until 2026-10-24, the one kind the place was never asked of: the
    author rejected a cut and RETYPED the citation in it, the link went
    with the retyping, the label no longer read verbatim, and the round
    baselined with the link recorded as the batch's deletion. Shown at
    its place, a rejected cut is not, and a citation whose label is
    still on the page elsewhere needs no special rule: Word stripping
    that other copy breaks the equality, and a rejected cut is no
    accepted one.

    A COMMENT has no tracked change, so no place to show: one the truth
    holds and the proposal does not, the batch took out, and the author
    was never offered it. As many of each as the proposal lacks, and no
    more — a comment the proposal still carried and the hand-back does
    not is Word's or the author's doing, and stays a loss.

    The views have to read the structure the way Word does, and that was
    measured (2026-10-12) with Word's Accept All and Reject All on 116
    kept redlines: notes on all of them, links on all but one (a doubled
    nested field), and bookmarks once `revisions` dropped the ones Word
    drops with their content. A disagreement makes a kind unequal, so
    it refuses rather than excuses.
    """
    from ..tracked import accepted_view, rejected_view

    kinds = {loss.kind for loss in gone if loss.kind in BATCH_KINDS}
    if not kinds:
        return [], list(gone)
    accepted, rejected = accepted_view(proposal), rejected_view(proposal)
    built_on = {kind for kind in kinds - {"comment"}
                if _structure(rejected, kind) == _structure(prev, kind)}
    equal = {kind for kind in built_on
             if _structure(accepted, kind) == _structure(working, kind)}
    shown: dict[str, list[Loss]] = {}
    read: dict[str, _Read] = {}
    for kind in sorted(equal & {"footnote", "endnote"}):
        cut = _places(proposal, working, _cut_of(kind), read)
        # A cut with no words (`None`) is trusted here and nowhere else:
        # the kind is built on the truth and its accepted view IS the
        # hand-back, and the residue — a mark-only cut rejected whose note
        # Word then ate — is the author's accepted risk (2026-12-02, after
        # Month_of_birth R41 named six notes by hand, four of them
        # mark-only). One cut the words show REJECTED still refuses all.
        if cut and all(ok is not False for _m, ok in cut):
            shown[kind] = _cut_named(kind, {m.key for m, _ok in cut},
                                     rejected, gone)
    links = "link" in equal and _links_shown(proposal, working, accepted,
                                             rejected, read)
    marks: set[str] = set()
    if "bookmark" in built_on:
        removed = _bookmarks(rejected) - _bookmarks(accepted)
        marks = {m.key for m, ok in _places(
            proposal, working,
            lambda m: m.kind == "bookmark" and m.key in removed, read) if ok}
    comments = _comments_cut(prev, proposal) if "comment" in kinds \
        else Counter()
    excused = [loss for loss in gone
               if (loss.kind in shown)
               or (loss.kind == "bookmark" and loss.what in marks)
               or (loss.kind == "link" and links)
               or (loss.kind == "comment" and _take(comments, loss.what))]
    still = [loss for loss in gone if not any(loss is d for d in excused)]
    deleted = [loss for loss in excused if loss.kind not in shown]
    for named in shown.values():
        deleted += named
    return deleted, still


def _cut_of(kind: str) -> Callable[[_Mark], bool]:
    """Is a mark a `kind` note reference the proposal deletes?"""
    return lambda m: m.kind == kind and m.state == _DEL


def _links_shown(proposal: Parts, working: Parts, accepted: Parts,
                 rejected: Parts, read: dict[str, _Read]) -> bool:
    """Is every link the batch cut shown ACCEPTED at its own place?

    And are the links this reads as cut the ones the views say the
    accept removes, anchor for anchor? A link this stream cannot see
    would otherwise be excused without being asked about: a disagreement
    refuses.
    """
    def anchors(links: Counter[tuple[str, str]]) -> Counter[str]:
        return Counter(a for a, _label in links.elements())

    def named(mark: _Mark) -> str:
        return WORD_ANCHOR if word_minted(mark.key) else mark.key

    removed = anchors(_links(rejected)) - anchors(_links(accepted))
    placed = _places(proposal, working, lambda m: m.kind == "link"
                     and m.state != _SAME, read)
    cut = Counter(named(m) for m, _ok in placed if m.state == _DEL)
    put = Counter(named(m) for m, _ok in placed if m.state == _INS)
    return (bool(removed) and cut - put == removed
            and all(ok for m, ok in placed
                    if m.state == _DEL and named(m) in removed))


def _comments_cut(prev: Parts, proposal: Parts) -> Counter[str]:
    """The comments of the truth the proposal does not carry, by name."""
    return Counter(_comment_what(key) for key in (
        _comment_counts(prev) - _comment_counts(proposal)).elements())


def _take(budget: Counter[str], what: str) -> bool:
    """Spend one of `what` from `budget`, if there is one to spend."""
    if budget[what] <= 0:
        return False
    budget[what] -= 1
    return True


def _cut_named(kind: str, cut: set[str], rejected: Parts,
               gone: Sequence[Loss]) -> list[Loss]:
    """The `kind` notes the batch cut, named by THEIR words.

    `_lost_notes` names a lost note best-effort, by the texts the
    hand-back no longer has, and a note the batch REWORDED is one of
    those: excused under that name, the ledger recorded the reworded
    note as deleted and not the one that went (review of 2026-10-14).
    Here the cut is known by its reference, so it is named by its own
    definition — when there is one per loss. Otherwise the batch added
    notes as well, and the best-effort names stand.
    """
    part = FOOTNOTES if kind == "footnote" else ENDNOTES
    named = [Loss(kind, f.text) for f in _notes(rejected, part, kind)
             if f.id in cut]
    counted = [loss for loss in gone if loss.kind == kind]
    lost = sum(loss.count for loss in counted)
    return sorted(named, key=lambda x: x.what) if len(named) == lost \
        else counted


def _unmet(accepted: tuple[str, ...], found: list[Loss]) -> list[str]:
    """Declared losses that did NOT happen.

    A stale exemption is worse than no exemption: it is a switched-off
    gate that reads as a switched-on one, and the next real loss goes
    through it silently. So naming something that is still present is
    itself a refusal.

    Matched by PREFIX, in both directions, because the refusal prints a
    truncated description and a reader copies what they were shown. A
    hatch that will not accept the message's own words is not a hatch —
    LI7 tried all three documented forms of the same footnote and every
    one came back "has NOT lost" while the refusal insisted it had
    (2026-08-15).
    """
    return [token for token in accepted
            if not any(_names(token, loss) for loss in found)]


#: Characters that end a single-quoted shell string: PowerShell takes the
#: curly single quotes as quotes too.
_QUOTE_CHARS = "'\u2018\u2019\u201a\u201b"

#: A comma that SEPARATES the items of one ``--accept-loss`` value: not
#: one followed by a space, which is prose ("Of these, 771 …"), and not
#: one between digits ("2,504"). THE definition, read by the CLI that
#: splits the value (`cli._loss_tokens`, where it lived until
#: 2026-12-20) and by :func:`_flag_value`, which prints one.
_LIST_COMMA_RE = re.compile(r"(?<!\d),(?!\s)|,(?![\s\d])")


def _flag_value(loss: Loss, among: Sequence[Loss]) -> str:
    """The ``--accept-loss`` value to print for `loss`, quoted for a shell.

    A prefix is enough, so it stops before the first quote character:
    "footnote:A pupil" + U+2019 + "s …" printed whole ends a PowerShell
    string at the curly apostrophe (Month_of_birth R41). The shortened
    prefix is used only while it names `loss` alone among `among`;
    otherwise the full key is printed as before, and the reader quotes it.

    And before the first comma the CLI would SPLIT the value at
    (review of 2026-12-20): "footnote:The pair (a,b) is drawn …" was
    printed whole, read back as two tokens, and the second refused as
    a loss that never happened. Where the prefix before such a comma
    does not name the loss alone, the full key is printed all the same;
    the command line cannot carry it and ``baseline(accept_loss=…)``
    can.

    Sixty characters, or as many as it takes to hold the whole of a
    link's anchor: :func:`_names` takes no part of one.
    """
    key = loss.key[:max(60, len(loss.kind) + 1 + len(_whole(loss)))]
    cut = next((i for i, c in enumerate(key) if c in _QUOTE_CHARS), len(key))
    if (comma := _LIST_COMMA_RE.search(key)) is not None:
        cut = min(cut, comma.start())
    if cut == len(key):
        return f"'{key}'"
    short = key[:cut].rstrip()
    others = [x for x in among if x is not loss and _names(short, x)]
    if short and _names(short, loss) and not others:
        return f"'{short}'"
    return repr(key)


def _names(token: str, loss: Loss) -> bool:
    """Does `token` identify `loss`? Prefixes count, either way round.

    Prefixes of what the loss IS — ``what``, with or without its
    ``kind:`` in front — because the refusal prints a cut description
    and a reader copies what they were shown. Not prefixes of the KIND,
    and not part of a NAME (review of 2026-12-20). The match used to
    run against the whole key, so ``--accept-loss link``, and ``l``,
    named every lost link in the paper and the baseline went through;
    and ``Smith2020`` named the lost link to ``Smith2020a`` beside its
    own. A link is named by its anchor entire, with as much of the
    label after it as the reader likes; a bookmark by its name and
    nothing else. Text — a note, a comment, a glyph — has no such
    boundary, and any prefix of it names it, as documented.
    """
    token = token.strip()
    head = f"{loss.kind}:"
    whole = _whole(loss)
    for said in {token, token.removeprefix(head).strip()}:
        if not said or len(said) < len(whole):
            continue
        if loss.what.startswith(said):
            return True
        if said.startswith(loss.what) and loss.kind != "bookmark":
            return True
    return False


def _whole(loss: Loss) -> str:
    """The part of `loss.what` a token has to cover entire: a link's
    anchor, a bookmark's name. Empty for a loss described by its text."""
    if loss.kind == "link":
        return loss.what.split(" (", 1)[0]
    return loss.what if loss.kind == "bookmark" else ""


def restored_bookmarks(baseline: Parts, clean: Parts,
                       built: Parts) -> list[str]:
    """Bookmarks the clean edit REMOVED and Compare put back.

    Word's Compare carries bookmarks over from the ORIGINAL side, so a
    deletion made in the clean copy is silently undone in the redline —
    and nothing in the counts shows it, because a bookmark is not
    tracked content. The orphan `Lari2023` survived two full rounds that
    way, and dropping the `Conley1999` and `Ingoglia2021` entries hit it
    again: `citations` on the built batch reported STALE BOOKMARK and
    REF WITHOUT CITE for entries that were no longer in the document.

    Three sides are needed, and the BASELINE is the one that makes the
    answer mean something: "in the build, not in the clean edit" also
    describes a name Word MINTED during the compare, and reporting that
    as the author's deletion sends them looking for an edit they never
    made. Only a name the baseline already carried is one the clean edit
    can have removed.

    And the build is read ACCEPTED (review of 2026-10-14). A bookmark
    round words the clean edit deleted sits round a ``w:del`` in the
    redline, and accepting drops it with them, as Word does
    (2026-10-12). Read off the raw redline, it was reported here and
    the author told to delete it by hand after the promote — which
    removes a back-link target from a deletion they can still REJECT.
    """
    return sorted((_bookmarks(baseline)
                   & _bookmarks(tracked.accepted_view(built)))
                  - _bookmarks(clean))


#: A footnote Compare emitted as one insertion with nothing to delete.
#: The shape of a note definition is `_xml`'s to state.
_MOVED_NOTE_RE = NOTE_DEF_RE[FOOTNOTES]


def moved_footnotes(parts: Parts,
                    baseline: Parts) -> list[int]:
    """Footnote ids whose whole body Compare wrapped in ``w:ins``.

    When a footnote's REFERENCE moves — same note, new position in the
    text — Word's Compare treats the note as brand new: its body is one
    insertion with **no matching deletion**. Accepting is right;
    rejecting empties the footnote, so a batch carrying one cannot pass
    gate 5 and the reason is invisible in the counts (Parental Style
    2026-08-10, footnote 2 re-anchored onto a new opening sentence).

    A footnote that carries insertions AND deletions is an ordinary
    edit; one that is new in this batch is a genuinely new note. So the
    shape is: insertions, no deletions, the id already had text in the
    baseline, and nothing visible is left once the insertions are taken
    out. The last clause is the WHOLE body: without it a note someone
    only added a word to was the shape too, and `ship` said its
    reference moved (Month_of_birth R48, 2026-12-08: footnote 12, one
    inserted " statistically", the rest of the note untouched).

    "New in this batch" is read off the REFERENCE, not the id: a note
    whose every reference sits inside an insertion goes when its
    reference goes, so it did not move — it was added. The id alone
    misses it whenever the batch renumbers: Aging_Well R155 (2026-12-14)
    added note 10 and pushed the old 10-15 to 11-16, the new note took
    over an id the baseline used, and the build said rejecting emptied
    it.
    """
    was = {int(m.group(1)): visible_text(m.group(2))
           for m in _MOVED_NOTE_RE.finditer(
               baseline.get(FOOTNOTES, b"").decode("utf-8"))}
    added = _added_notes(parts)
    out: list[int] = []
    for m in _MOVED_NOTE_RE.finditer(
            parts.get(FOOTNOTES, b"").decode("utf-8")):
        nid, body = int(m.group(1)), m.group(2)
        if nid < 1 or nid in added or not was.get(nid, "").strip():
            continue                    # separators, and notes that are new
        # Either name in any spelling: asked for `<w:ins ` and `<w:del `,
        # an insertion whose name a tab or a newline ended was none.
        if re.search(r"<w:ins(?=[\s/>])", body) \
                and not re.search(r"<w:del(?=[\s/>])", body) \
                and not visible_text(_INSERTED_RE.sub("", body)).strip():
            out.append(nid)
    return out


#: What a reject removes: an insertion or a move's destination, with its
#: content. Open tags only — a paragraph mark's `<w:ins …/>` holds none.
_INSERTED_RE = re.compile(
    r"<w:(ins|moveTo)(?=[\s/>])[^>]*(?<!/)>.*?</w:\1>", re.DOTALL)


def emptied_footnotes(rejected: Parts,
                      baseline: Parts,
                      candidates: Sequence[int]) -> list[int]:
    """Of `candidates`, the notes reject-all REALLY empties.

    :func:`moved_footnotes` finds a shape — a definition Compare emitted
    as one insertion with no matching deletion — and that shape was
    reported as though it were the outcome: *"rejecting empties the
    note, so gate 5 will fail on it."* It is not the outcome. The shape
    is necessary and not sufficient, and the reject-all layer beside it
    already holds the answer.

    Measured twice on Aging_Well, both times contradicted two lines
    later by ``'footnotes': True`` in the same run. 2026-09-03,
    footnote 2, when a batch ADDED a note and pushed the later
    definitions down; 2026-09-07 (R108), footnote 12, when no note was
    added at all — a task deleted a sentence from the paragraph
    carrying reference 12, Compare re-emitted the definition, reference
    order was ``2..13`` before and after, and reject-all restored the
    note byte for byte. Printed beside a genuine LINKS mismatch, the
    warning reads as a second blocking finding.

    So: reject, and compare the note's own words against the baseline's.
    What comes back is the condition the message describes — a
    definition rejecting would empty — and nothing else.

    **Which baseline note is "the note's own" is read off the reference
    order** when both bodies reference the same number of notes: Word
    numbers notes by where their references stand, and a batch that adds
    one renumbers every note after it. Paired by id, Aging_Well R155
    (2026-12-14) set the rejected view's id 10 — which no longer exists,
    its reference rejected with the note — against the baseline's ASCOT
    note 10, which had come back word for word as id 11. A candidate no
    reference to which survives the reject is a note the reject removes
    whole, reference and all; nothing is left to be empty. Where the
    counts differ the pairing cannot hold, and the id is what is left.
    """
    def words(parts: Parts) -> dict[int, str]:
        return {int(m.group(1)): visible_text(m.group(2)).strip()
                for m in _MOVED_NOTE_RE.finditer(
                    parts.get(FOOTNOTES, b"").decode("utf-8"))}

    was, now = words(baseline), words(rejected)
    order_now, order_was = _note_order(rejected), _note_order(baseline)
    paired = (dict(zip(order_now, order_was, strict=True))
              if order_now and len(order_now) == len(order_was) else None)
    out: list[int] = []
    for nid in candidates:
        if paired is None:
            own = nid
        elif nid in paired:
            own = paired[nid]
        else:
            continue
        if now.get(nid, "") != was.get(own, ""):
            out.append(nid)
    return out


def _note_order(parts: Parts) -> list[int]:
    """The body's footnote ids in the order their references stand."""
    body = parts.get(DOCUMENT, b"").decode("utf-8")
    return [int(i) for i in NOTE_REF_RE["footnote"].findall(body)]


def _added_notes(parts: Parts) -> set[int]:
    """Footnotes every reference to which sits inside an insertion.

    Rejecting takes the reference and the note with it: a note the batch
    ADDED, whatever id it was given. A note the body does not reference
    at all is not one — nothing says where it stands.
    """
    body = parts.get(DOCUMENT, b"").decode("utf-8")
    kept = set(NOTE_REF_RE["footnote"].findall(_INSERTED_RE.sub("", body)))
    return {int(i) for i in NOTE_REF_RE["footnote"].findall(body)
            if i not in kept}


def _shown(text: str, *, limit: int = 12) -> str:
    """A run of characters, with its code points when it is short.

    The code points are the point: a hyphen-minus and a MINUS SIGN print
    identically in a terminal at 10pt, and telling them apart is the
    whole finding.
    """
    cut = text[:limit]
    tail = "..." if len(text) > limit else ""
    points = (" " + " ".join(f"U+{ord(c):04X}" for c in cut)
              if 0 < len(cut) <= 4 else "")
    return f"{cut + tail!r}{points}"


def glyph_runs(before: str, after: str, *, limit: int = 6,
               context: int = 24) -> list[str]:
    """Where two rendered-character streams differ, in reading order.

    The glyph gate compares two streams tens of thousands of characters
    long and answers with one boolean, which tells its reader only that
    SOMETHING moved. On AFI the answer was two characters — a minus sign
    Word's Compare had rewritten as a hyphen inside an equation — and
    finding them took a bespoke difflib script over private imports,
    three builds after the gate first went red.

    `limit` runs, because a batch that really did lose a paragraph would
    otherwise print the paragraph; the count of the rest is kept.

    Only what lies BETWEEN the first and the last difference is diffed.
    The matcher is quadratic in what it is given, and given both whole
    streams one changed glyph cost 0.19 s at 4.4k characters, 3.6 s at
    17.7k and 36-39 s at 53k (review of 2026-12-20, rev-12). The shared
    start and end are cut off first and the offsets counted from the
    start of the stream as before. Where the text repeats beside the
    change this DESCRIBES it differently, and shorter: `abcdabcd` ->
    `abceabcd` was an insertion of `abce` at 0 and a deletion of `abcd`
    at 4, because difflib takes the longest block first and the longest
    lay on another diagonal; it is now `at 3: 'd' -> 'e'`. Whether there
    is a difference is the gate's own comparison and does not pass
    through here. The author took the shorter reading on 2026-12-20.
    """
    if before == after:
        return []
    out: list[str] = []
    most = min(len(before), len(after))
    head = 0
    while head < most and before[head] == after[head]:
        head += 1
    tail = 0
    while (tail < most - head
           and before[len(before) - 1 - tail] == after[len(after) - 1 - tail]):
        tail += 1
    blocks = SequenceMatcher(None, before[head:len(before) - tail],
                             after[head:len(after) - tail],
                             autojunk=False).get_opcodes()
    changed = [(op[1] + head, op[2] + head, op[3] + head, op[4] + head)
               for op in blocks if op[0] != "equal"]
    for i1, i2, j1, j2 in changed[:limit]:
        lead = before[max(0, i1 - context):i1].replace("\n", " ")
        out.append(f"at {i1}: {_shown(before[i1:i2])} -> "
                   f"{_shown(after[j1:j2])}   after ...{lead}")
    if len(changed) > limit:
        out.append(f"... and {len(changed) - limit} more run(s)")
    return out
