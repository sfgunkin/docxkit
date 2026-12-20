"""The link BUILDER: making a document's citation apparatus.

`link_all` wires every first mention to its entry and back; `link_rest`
forward-links the later mentions; `unlink_by_anchor` tears a scheme out
so it can be rebuilt. All idempotent, so a build can run them every
round.
"""
from __future__ import annotations

import html
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from ._cite_audit import _BOOKMARK_NAME_RE, _KEY_SHAPE_RE, _name_runs
from ._cite_grammar import (
    _DEFAULT_HEADINGS,
    _LEAD,
    _REF_YEAR_RE,
    IGNORED_LEADS,
    Reference,
    _reads_as_prose,
    citations_clear_of,
    extend_to_name,
    find_citations,
    key_for,
    known_surnames,
    link_in_para,
    masked_visible_text,
    reference_head,
    references,
    resolve_lead,
    wrap_visible_span,
)
from ._cite_repair import (
    _mark_para_head,
    next_bookmark_id,
    wrap_link_in_bookmark,
)
from ._xml import (
    BOOKMARK_END_ID_RE,
    DOCUMENT,
    ENDNOTES,
    FOOTNOTES,
    PARA_RE,
    RUN_RE,
    Parts,
    hoist_links_out_of_tracked,
    internal_links,
    run_open_before,
    visible_text,
)
from .errors import AnchorError

# --------------------------------------------------- the link BUILDER ---

_ACRONYM_RE = re.compile(r"\(([A-Z]{2,})\)")

#: Word's hard limit on a bookmark NAME. Anything longer is truncated on
#: save without retargeting the anchors that point at it.
WORD_BOOKMARK_LIMIT = 40
#: The in-text partner of a reference bookmark carries a "txt" suffix, so
#: the base name has to leave room for it under the same limit.
_NAME_BUDGET = WORD_BOOKMARK_LIMIT - len("txt")

#: The note stores a mention can sit in, with the label a report gives
#: each. Which one a manuscript uses is a journal's house style — JEOA
#: takes endnotes, the LI journal footnotes — and a builder that reads
#: one of them is silent about the half it never opened rather than
#: wrong about what it read (2026-08-20; the same blindness cost
#: `refstyle` a work and `export` a whole note).
_NOTE_PARTS: tuple[tuple[str, str], ...] = ((FOOTNOTES, "fn¶"),
                                            (ENDNOTES, "en¶"))


def _hoist_tracked_links(parts: Parts) -> None:
    """Each link a wrap wrote INSIDE a tracked change, put around it
    (`_xml.hoist_links_out_of_tracked`); ids fresh across all three."""
    names = [n for n in (DOCUMENT, FOOTNOTES, ENDNOTES) if n in parts]
    for name in names:
        xml = parts[name].decode("utf-8")
        others = [parts[o].decode("utf-8") for o in names if o != name]
        new, hoisted = hoist_links_out_of_tracked(xml, others)
        if hoisted:
            parts[name] = new.encode("utf-8")


#: Cyrillic -> Latin, enough for the Russian and Kazakh names these papers
#: cite. Not a standard transliteration: it exists so a bookmark name has
#: Latin letters to be built from.
_CYRILLIC = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Е": "E", "Ж": "Zh",
    "З": "Z", "И": "I", "К": "K", "Л": "L", "М": "M", "Н": "N", "О": "O",
    "П": "P", "Р": "R", "С": "S", "Т": "T", "У": "U", "Ф": "F", "Х": "Kh",
    "Ц": "Ts", "Ч": "Ch", "Ш": "Sh", "Щ": "Shch", "Ъ": "", "Ы": "Y",
    "Ь": "", "Э": "E", "Ю": "Yu", "Я": "Ya",
    "Ә": "A", "Ғ": "G", "Қ": "K", "Ң": "N", "Ө": "O", "Ұ": "U", "Ү": "U",
    "Һ": "H", "І": "I", "Є": "Ye", "Ї": "Yi",
}
_CYRILLIC.update({k.lower(): v.lower() for k, v in list(_CYRILLIC.items())})


def _ascii_stem(surname: str) -> str:
    """The Latin letters a bookmark name is built from.

    Stripping non-ASCII outright gave "Aczél" the stem "Aczl", and a Cyrillic
    institution no stem at all — so its name became the bare year, "2026",
    which :data:`_KEY_SHAPE_RE` does not accept as a key. :func:`link_all` then
    failed to recognise its own marker on the next run and minted "2026_2",
    then "2026_3": the pass advertises idempotency and quietly lost it.

    Accents fold and Cyrillic transliterates, so the stem is stable and still
    readable. A surname with no Latin letters at all falls back to "Ref", which
    is key-shaped and therefore reusable.
    """
    out = []
    for ch in unicodedata.normalize("NFKD", surname):
        if unicodedata.combining(ch):
            continue
        out.append(_CYRILLIC.get(ch, ch))
    # LETTERS only: _KEY_SHAPE_RE's alpha group is [A-Za-z][A-Za-z.]*, so a
    # digit anywhere in the stem costs the name its key shape — which is the
    # whole point of having one.
    stem = re.sub(r"[^A-Za-z]", "", "".join(out))
    return stem or "Ref"


def _own_bookmark(para_xml: str, r: Reference, before: str = "") -> str | None:
    """The entry's OWN key-shaped bookmark, or None.

    Both the year and the surname must match. Matching on the year
    alone reuses whatever key-shaped bookmark happens to sit on the
    paragraph — a stray `Jones2020` left by an earlier round on a
    "Smith, A. (2020)" entry made link_all wire every "(Smith 2020)" in
    the text to the WRONG work, and report "linked 1" while doing it.

    `before` is the body-level XML immediately preceding the paragraph.
    :func:`_mark_para_head` writes the marker INSIDE the paragraph, but
    WORD HOISTS IT OUT when the author saves — 86 of 167 on Parental
    Style's second handback. Reading only the paragraph then found
    nothing, so link_all minted a second name for every entry and
    re-wrapped all 71 citations (`Baumrind1991_2txt`), silently doubling
    the scheme. The surname-and-year check is what makes widening the
    search safe: a marker hoisted out of the PREVIOUS entry cannot match
    this one.
    """
    stems = _stems(r)
    names: list[str] = _BOOKMARK_NAME_RE.findall(before + para_xml)
    for n in names:
        km = _KEY_SHAPE_RE.match(n)
        if km is None or n.endswith("txt") or km.group(2) != r.year:
            continue
        # the bookmark's alpha part is the surname, possibly truncated
        # (an acronym entry files under it) — one must prefix the other
        got = km.group(1).casefold()
        if any(a and (a.startswith(got) or got.startswith(a)) for a in stems):
            return n
    return _foreign_bookmark(names, r, stems)


def _foreign_bookmark(names: list[str], r: Reference,
                      stems: set[str]) -> str | None:
    """An entry's own bookmark under SOMEBODY ELSE'S naming scheme.

    A manuscript whose apparatus is 25 pairs of ``ref_<surname>_<year>``
    and ``cite_<surname>_<year>`` has every one of its works linked, and
    none of those names is key-shaped. Reading only the shape this
    module mints, `link_all` counted all 25 as unlinked, wrote 27 new
    bookmarks BESIDE them, and reported success — after which
    `audit_links` found 33 DOUBLED LINK, every citation carrying two
    nested links with the wrong one winning the click (AFI r4 batch 23).

    So the name is read through its punctuation instead: fold it to
    letters and digits, and accept it when it ENDS with this work's year
    and one of its WORDS is the surname. Both halves, for the reason the
    caller above gives — a stray marker naming another work must not be
    adopted — and the year at the END, because `2022_notes` is a name
    about something else that happens to contain the digits.

    A WORD does here what the prefix rule does in the caller above.
    Asking only whether the surname sat somewhere INSIDE the name let
    "Ho, B. (2019)" adopt a stray `ref_thompson_2019` and re-point every
    ``(Ho 2019)`` in the manuscript at Thompson's entry, reporting
    success. :func:`_cite_audit._name_runs` is that rule, shared with
    the audit that reads these names from the other end.
    """
    for n in names:
        if n.endswith("txt"):
            continue
        flat = re.sub(r"[^0-9A-Za-z]", "", n).casefold()
        if not flat.endswith(r.year):
            continue
        runs = _name_runs(n)
        if any(a and a in runs for a in stems):
            return n
    return None


#: The particles a surname may OPEN on, in either case: the entry says
#: "Van der Linden", the text "van der Linden", and a key often drops them.
_LEADING_PARTICLES_RE = re.compile(rf"^(?:(?:{_LEAD}|della)\s+)+",
                                   re.IGNORECASE)


def _stems(r: Reference) -> set[str]:
    """The spellings a bookmark may file this work's surname under.

    BOTH stems: the current one, and the strip-only stem earlier runs
    minted. A document linked before `_ascii_stem` existed carries
    «Aczl1966», and recognising only «Aczel» would orphan it and mint a
    second marker.

    And each of them for the surname WITHOUT its leading particles too.
    Misconceptions files "Van der Linden, S. (2015)" as ``Linden2015``,
    the usual citation-key habit, and with only «vanderlinden» to go on
    the entry's own bookmark was not recognised: a whole-document pass
    minted a second one beside it, and ``only=["Linden2015"]`` selected
    nothing and said nothing (BACKLOG, 2026-10-25; filed as a case
    mismatch, which it was not — "Van" and "van" fail alike).
    """
    out: set[str] = set()
    for name in {r.surname, _LEADING_PARTICLES_RE.sub("", r.surname)}:
        out |= {_ascii_stem(name).casefold(),
                re.sub(r"[^0-9A-Za-z]", "", name).casefold()}
    return out


def _names_work(name: str, r: Reference, stems: set[str]) -> bool:
    """Does this bookmark NAME name this work — in either end's form?

    :func:`_foreign_bookmark`'s rule, with the ``txt`` suffix allowed:
    that function is looking for the ENTRY's marker and a name ending in
    ``txt`` is the other end, while this is asked of both ends.
    """
    flat = re.sub(r"[^0-9A-Za-z]", "", name).casefold().removesuffix("txt")
    return flat.endswith(r.year) and any(a and a in _name_runs(name)
                                         for a in stems)


def _pair_rule(entry: str, twin: str) -> tuple[str, str] | None:
    """How this document turns an entry's name into its in-text twin.

    Two shapes occur. This module's own appends ``txt``
    (``Halliday2020`` / ``Halliday2020txt``); a paper's own swaps a
    prefix (``ref_noone_2018`` / ``cite_noone_2018``). Both reduce to a
    pair of prefixes over a shared tail, with ``("", "")`` standing for
    the suffix rule — there is no third shape in any manuscript here,
    and inventing one would be a guess where the rest of this is
    evidence.
    """
    if twin == entry + "txt":
        return ("", "")
    i = 0
    while (i < min(len(entry), len(twin))
           and entry[len(entry) - 1 - i] == twin[len(twin) - 1 - i]):
        i += 1
    tail = entry[len(entry) - i:]
    if i < 4 or not re.search(r"[A-Za-z]", tail):
        return None            # too little shared to be a convention
    return (entry[:len(entry) - i], twin[:len(twin) - i])


def _twin_of(entry: str, rule: tuple[str, str] | None) -> str:
    """The in-text bookmark this document would pair with `entry`."""
    if rule is None or rule == ("", ""):  # no rule: the twin adds txt
        return entry + "txt"
    was, now = rule
    return now + entry[len(was):] if entry.startswith(was) else entry + "txt"


def _entry_of(twin: str, rule: tuple[str, str] | None) -> str | None:
    """…and back: the entry name whose twin is `twin`, if the rule says."""
    if rule is None or rule == ("", ""):  # no rule: the entry drops txt
        return twin[:-3] if twin.endswith("txt") else None
    was, now = rule
    return was + twin[len(now):] if twin.startswith(now) else None


def _entry_keys(r: Reference) -> set[str]:
    """Every citation key this entry can answer to.

    Beyond the canonical key, an entry licenses (found on LE le15 and
    API10):

    - the acronym it names itself by — "Health Promotion Board (HPB).
      (2023)." is what "(HPB 2023)" cites;
    - its all-caps lead token — "UNDP (United Nations Development
      Programme). (2025)." files under the acronym itself, which falls
      out of the word-run rule below rather than needing its own;
    - its own initialism — "United Nations, Department of..." is cited
      "(UN 2024)" and "World Health Organization" "(WHO 2015)"; the
      reader connects those without a map, so the audit must too;
    - every word RUN of a multi-word institutional name, because the
      citation grammar refuses free capitalised adjacency (or "As
      Smith" would be a surname): a narrative "World Bank (2025a)" is
      captured as "Bank (2025a)", and "(World Bank 2024)" must find
      the entry filed under "World Bank Group".

    An abbreviation that is neither named nor an initialism — a paper
    citing "(GoK 2021)" for "Government of Kazakhstan" — stays a
    finding; that map is the paper's, passed via ``aliases``.
    """
    keys = {r.key}
    m = _REF_YEAR_RE.search(r.text)
    head = r.text[:m.start()] if m else r.text
    for acro in _ACRONYM_RE.findall(head):
        keys.add(key_for(acro, r.year))
    words = r.surname.split()
    # The all-caps lead token needs no rule of its own. It had one, and
    # four mutants lived in it because it could not change the answer:
    # with a single word `words[0]` IS the surname, so its key is
    # `r.key`; with more, the word RUN at i=0, j=1 is exactly that word.
    # Found the same way as `label_extent`'s dead leftward walk
    # (2026-08-16), and `test_an_ALL_CAPS_lead_token_is_a_key_of_its_own`
    # holds the behaviour it was meant to provide.
    if len(words) > 1:
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                keys.add(key_for(" ".join(words[i:j]), r.year))
        initials = "".join(w[0] for w in words if w[0].isupper())
        if len(initials) >= 2:
            keys.add(key_for(initials, r.year))
    return keys


@dataclass
class LinkAllReport:
    """What :func:`link_all` did, and what it left for a human."""

    linked: list[str] = field(default_factory=list)      # "name @ ¶n"
    already: list[str] = field(default_factory=list)     # linked before
    backlinked: list[str] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)   # cite, no entry
    skipped: list[str] = field(default_factory=list)     # anchor trouble
    #: Mentions whose forward link SURVIVED while the `<Key>txt`
    #: bookmark under it did not, and which had that bookmark rebuilt
    #: where the link sits. Counted apart from `linked`, because nothing
    #: new points anywhere: something that already pointed somewhere can
    #: be followed back again.
    repaired: list[str] = field(default_factory=list)
    suspect: list[str] = field(default_factory=list)     # entry reads as prose
    #: Entry bookmarks this pass WROTE. A caller that expected to link
    #: two new works can see a third name here — which is how the
    #: Misconceptions run should have shown its two strays (BACKLOG S2,
    #: 2026-09-26), rather than an audit reporting them later.
    marked: list[str] = field(default_factory=list)

    def format(self) -> str:
        more = f", suspect {len(self.suspect)}" if self.suspect else ""
        lines = [(f"linked {len(self.linked)}, already linked "
                  f"{len(self.already)}, back-links added "
                  f"{len(self.backlinked)}, unmatched "
                  f"{len(self.unmatched)}, skipped {len(self.skipped)}{more}")]
        if self.marked:
            lines.append(f"  entry bookmarks written: "
                         f"{', '.join(self.marked)}")
        if self.repaired:
            lines.append(f"  half-linked, bookmark rebuilt under the "
                         f"surviving link: {', '.join(self.repaired)}")
        for tag, items in (("UNMATCHED", self.unmatched),
                           ("SUSPECT", self.suspect),
                           ("SKIPPED", self.skipped)):
            lines += [f"  {tag}: {x}" for x in items]
        return "\n".join(lines)


def _prose_entries(entries: list[Reference]) -> list[str]:
    """Report entries whose author field reads as a sentence.

    Back matter the block bounds failed to exclude, usually — and it is
    dangerous rather than untidy, because `_entry_keys` licenses every
    word RUN of a supposed institutional name, so a real citation
    resolves through one of them and lands on a data-availability line
    instead of on a work. Reported, not refused: the rule cannot be made
    to hold across scripts (see `_reads_as_prose`), and refusing on a
    rule that is wrong somewhere would drop real entries.
    """
    return [f"¶{r.index + 1} is filed under {r.surname[:60]!r}, which reads "
            f"as a sentence rather than an author — if it is not a "
            f"reference, the block runs past where it should end, and a "
            f"citation can resolve to it"
            for r in entries if _reads_as_prose(r.surname)]


def _named(r: Reference, convention: Callable[[str, str], str] | None,
           taken: set[str], report: LinkAllReport) -> str:
    """The paper's name for this entry, or the one this module mints.

    The convention wins where it can, and says so where it cannot:
    a collision mis-targets a link, and a name over Word's cap is
    truncated ON SAVE with every hyperlink left pointing at the full
    name — both silent, both worse than an unconventional name.
    """
    if convention is None:
        return _mint_name(r, taken)
    proposed = convention(r.surname, r.year)
    if len(proposed) > _NAME_BUDGET:
        report.skipped.append(
            f"{proposed!r} is {len(proposed)} characters and its in-text "
            f"twin {proposed}txt would pass Word's {WORD_BOOKMARK_LIMIT}-"
            f"character cap, which Word applies ON SAVE without retargeting "
            f"the links — minted instead")
    elif proposed in taken or proposed + "txt" in taken:
        report.skipped.append(
            f"{proposed!r} is already taken by another anchor — minted "
            f"instead, because a collision mis-targets a link")
    else:
        return proposed
    return _mint_name(r, taken)


def _own_name_map(entries: list[Reference],
                  where: Callable[[Reference], tuple[str, str]],
                  targeted: set[str] | None = None,
                  ) -> dict[int, str]:
    """Each entry's own bookmark, by paragraph index; absent if none.

    Two passes, because of the YEAR LETTER. A paper citing two works by
    one author in one year writes 2023a and 2023b, and its bookmarks
    were usually minted BEFORE the split — AFI carries
    `ref_maestas_mp_2023` and `ref_maestas_2023` for exactly that pair.
    :func:`_foreign_bookmark` requires the folded name to END with the
    work's year, and "refmaestas2023" does not end with "2023b", so
    neither entry matched its own marker: `link_rest` skipped five
    mentions with "entry has no bookmark", which is false and sends the
    reader looking for a bookmark that is there (batch 28, 2026-08-21).

    So the second pass retries with the BARE year — and refuses when two
    entries reach for the same name, or when the name is already some
    other entry's. Two works by one author in one year is precisely when
    a wrong guess is undetectable, and the letter is the discriminator
    the fold throws away.

    And a third, given the names some link `targeted`: see
    :func:`_targeted_heads`.
    """
    out: dict[int, str] = {}
    lettered: list[Reference] = []
    for r in entries:
        para, before = where(r)
        if own := _own_bookmark(para, r, before):
            out[r.index] = own
        elif r.year[:4] != r.year:
            lettered.append(r)
    claimed = set(out.values())
    relaxed: dict[int, str] = {}
    for r in lettered:
        para, before = where(r)
        got = _own_bookmark(para, replace(r, year=r.year[:4]), before)
        if got is not None and got not in claimed:
            relaxed[r.index] = got
    reached = Counter(relaxed.values())
    out.update({i: n for i, n in relaxed.items() if reached[n] == 1})
    if targeted:
        out.update(_targeted_heads(entries, where, targeted,
                                   claimed=set(out.values()), done=out))
    return out


def _confined(name: str, xml: str) -> bool:
    """Do `name`'s start AND end both sit in `xml` — a bookmark that marks
    this stretch and nothing beyond it?"""
    for start in _BM_START_TAG_RE.finditer(xml):
        tag = start.group(0)
        named = _BOOKMARK_NAME_RE.search(tag)
        if named is None or named.group(1) != name:
            continue
        bid = _BM_ID_ATTR_RE.search(tag)
        return bid is not None and bid.group(1) in \
            BOOKMARK_END_ID_RE.findall(xml, start.end())
    return False


_BM_START_TAG_RE = re.compile(r"<w:bookmarkStart\b[^>]*/>")
_BM_ID_ATTR_RE = re.compile(r'\bw:id="(\d+)"')


def _targeted_heads(entries: list[Reference],
                    where: Callable[[Reference], tuple[str, str]],
                    targeted: set[str], *, claimed: set[str],
                    done: dict[int, str]) -> dict[int, str]:
    """The third pass: a bookmark a LINK already targets, on this entry.

    Both passes above read the NAME, and a paper's own key need not spell
    the work: `WNA2023` for the World Nuclear Association, `WorldBank2024`
    on an entry whose year was later corrected to 2026. Neither matched,
    so `link_all(only=…)` minted `WorldNuclearAssociation2023` and
    `WorldBank2026` beside them — markers nothing targets, which the audit
    then reported as REF WITHOUT CITE (Misconceptions W12, BACKLOG S2
    2026-09-26). A link pointing at the entry's head is stronger evidence
    than any name: the text already reaches this work by it.

    Adopted only when it is unambiguous — exactly one such bookmark, start
    AND end inside the entry's paragraph or the gap Word hoists a head
    marker into (so a bookmark spanning the whole reference list is not
    one entry's), not Word's own `_` names, not an in-text `txt` twin, and
    not a name another entry already owns.
    """
    out: dict[int, str] = {}
    for r in entries:
        if r.index in done:
            continue
        para, before = where(r)
        xml = before + para
        found = [n for n in dict.fromkeys(_BOOKMARK_NAME_RE.findall(xml))
                 if n in targeted and not n.endswith("txt")
                 and not n.startswith("_") and n not in claimed
                 and _confined(n, xml)]
        if len(found) == 1:
            out[r.index] = found[0]
            claimed.add(found[0])
    return out


def _adopted(r: Reference, convention: Callable[[str, str], str] | None,
             taken: set[str], targeted: set[str] | None) -> str | None:
    """The convention's name for `r`, when a link already reaches for it.

    The mirror of the half-linked repair. There, Word took the in-text
    bookmark and left the link; here the ENTRY never had its bookmark,
    and a mention links to the name the paper's convention gives the
    work. That link names no bookmark, so nothing reaches the entry; the
    name is free, and it is the only one that can be right.

    Read as anything else it went wrong both ways (LI7 SIR-2, 2026-12-11,
    "(UN 2019b)" linked to `UN2019b`). Taken as a fresh convention name,
    the mention read as `already` linked, its `UN2019btxt` was never
    written, and the back-link was removed as dangling. With that twin
    wrapped by hand first, the twin made the name a COLLISION, the entry
    was minted `UnitedNations2019b`, and the mention's link still
    reached nothing.

    So the name is adopted and its twin is DEMANDED, which makes
    :class:`_Mentions` wrap the surviving link rather than call it done.
    The twin may already exist: it is this pair's own half, not
    another's.
    """
    if convention is None or not targeted:
        return None
    proposed = convention(r.surname, r.year)
    if proposed in targeted and proposed not in taken \
            and len(proposed) <= _NAME_BUDGET:
        return proposed
    return None


def _bookmark_names(entries: list[Reference],
                    paras: list[re.Match[str]],
                    gaps: dict[int, str], *,
                    taken: set[str],
                    naming: Callable[[str, str], str] | None,
                    report: LinkAllReport,
                    targeted: set[str] | None = None,
                    ) -> tuple[dict[int, str], dict[str, str], set[str]]:
    """Each entry's bookmark name, and the in-text twin it pairs with.

    In order: the entry's OWN marker; the name a dangling link in the
    document DEMANDS; the paper's convention; a minted name. Every step
    but the last is a fact read off the file.

    Keyed by the entry's PARAGRAPH, not by its surname+year key. Two
    entries can share a key and routinely do — "Smith, J. (2020)" and
    "Smith, A. (2020)" are two people, and a reference list that has
    dropped its 2020a/2020b suffixes has two entries reading the same.
    Keying the names by `r.key` overwrote the first with the second, so
    BOTH paragraphs were marked with one name: two bookmarks of the same
    name in one document, which Word resolves by keeping whichever it
    finds first, and every link to it then lands on a coin flip. The
    report said "linked 1, back-links added 2, skipped 0" (found by a
    test written for the mutation-survivor entry, 2026-08-16).

    **What does the DOCUMENT call a work's two bookmarks?** An entry's
    own back-link names its in-text twin whether or not that twin still
    exists, and a Word round-trip with track changes off deletes
    in-text bookmarks while leaving those back-links pointing at them
    (AFI's r4 hand-back: 12 links and 7 bookmarks gone, every word on
    the page intact). Minting a fresh name there reported `linked 7` —
    success — for a run that left all six back-links broken and added
    seven orphans beside them under a scheme the paper does not use.

    A dangling link naming this work is not a guess about a scheme; it
    is the only name that can be right. And where the ENTRY's marker is
    the one Word ate, the twin the back-link demands names it through
    the same rule backwards — learned by MAJORITY from the pairs that
    are still whole, so one damaged pair cannot teach the wrong shape.
    """
    own_names = _own_name_map(
        entries, lambda r: (paras[r.index].group(0), gaps[r.index]),
        targeted)
    twins: dict[int, str] = {}
    for r in entries:
        stems = _stems(r)
        asked = next((a for a, _ in internal_links(paras[r.index].group(0))
                      if _names_work(a, r, stems)), None)
        if asked is not None:
            twins[r.index] = asked
    votes = Counter(
        rule for i, twin in twins.items()
        if (own := own_names.get(i)) and twin in taken
        and (rule := _pair_rule(own, twin)) is not None)
    rule = votes.most_common(1)[0][0] if votes else None

    names: dict[int, str] = {}
    twin_name: dict[str, str] = {}
    demanded_twin: set[str] = set()
    for r in entries:
        asked = twins.get(r.index)
        if asked is None and r.index not in own_names:
            # No back-link either — but the in-text BOOKMARK may still be
            # there. `Kahlon2021txt` in the prose with no `Kahlon2021` at
            # the entry is what `_dedup_name` turned into `Kahlon2021_2`,
            # minting a second scheme beside the live one (li7: two of
            # them). A name the document already carries and that names
            # this work is evidence, exactly as the back-link is.
            asked = next((n for n in sorted(taken)
                          if _names_work(n, r, _stems(r))
                          and (e := _entry_of(n, rule)) and e not in taken),
                         None)
        demanded = _entry_of(asked, rule) if asked is not None else None
        if demanded in taken:
            demanded = None              # already somebody else's bookmark
        adopted = _adopted(r, naming, taken, targeted)
        names[r.index] = (own_names.get(r.index) or demanded or adopted
                          or _named(r, naming, taken, report))
        twin_name[names[r.index]] = asked or _twin_of(names[r.index], rule)
        if asked is not None or names[r.index] == adopted:
            demanded_twin.add(names[r.index])
        taken.add(names[r.index])
    return names, twin_name, demanded_twin


def _wanted(only: Collection[str] | None, entries: list[Reference],
            names: dict[int, str]) -> set[str] | None:
    """The keys `only` selects — by key, surname or bookmark name.

    A bookmark name in the document's convention counts whether or not
    the entry carries it yet: ``Linden2015`` selects "Van der Linden, S.
    (2015)" by its stem and year, as the name `link_all` would adopt.
    """
    if only is None:
        return None
    asked = {str(o).casefold() for o in only}
    return {r.key for r in entries
            if ({r.key.casefold(), r.surname.casefold(),
                 names[r.index].casefold()}
                | {s + r.year for s in _stems(r)}) & asked}


class _Planned(NamedTuple):
    """One mention the scan decided to wire, and WHERE it found it.

    `at` is the mention's offset in the paragraph's visible text. The
    plan carried the words alone until 2026-12-20, and the wiring looked
    for them again: the first run of those characters is not the
    citation the scan read when another work's citation ends in them —
    "(Lee and Smith 2020)" ahead of "(Smith 2020)", "McDonald (2020)"
    ahead of "Donald (2020)" — so the link and the `<Key>txt` bookmark
    went on the tail of the other work, and the report said linked.
    An offset survives the wiring of its neighbours: a wrap adds markup
    and no visible character.

    An EMPTY `cite` is the repair of a half-linked mention (see
    :func:`_wire_mentions`): the link is there, so there is no place to
    find, and `at` stays -1.
    """

    cite: str
    name: str
    at: int = -1


#: paragraph index -> the mentions to wire in it, in reading order
_Plan = dict[int, list[_Planned]]


def _plan_notes(notes: dict[str, str],
                scan: Callable[[list[re.Match[str]],
                                _Plan,
                                tuple[int, int] | None], None],
                ) -> tuple[dict[str, list[re.Match[str]]],
                           dict[str, _Plan]]:
    """Each note part's paragraphs, and the plan `scan` makes for them.

    No `skip`: a note holds mentions and never the reference block, so
    every paragraph in it is prose. (The body's scan skips the entries,
    which is what stops an entry linking to itself.)
    """
    paras = {name: list(PARA_RE.finditer(xml)) if xml else []
             for name, xml in notes.items()}
    plans: dict[str, _Plan] = {
        name: {} for name, _ in _NOTE_PARTS}
    for name, _ in _NOTE_PARTS:
        scan(paras[name], plans[name], None)
    return paras, plans


def _rebuild_notes(notes: dict[str, str],
                   note_paras: dict[str, list[re.Match[str]]],
                   note_plans: dict[str, _Plan],
                   rebuild: Callable[[int, str, str], str]) -> None:
    """Rewrite each note part bottom-up, from the plan made for it.

    In `link_all` rather than beside it until the second note store
    arrived, and out here now for the reason the debt list in
    `tests/test_complexity_debt.py` exists: a loop per part is three
    more branches in a function that was already the third most complex
    in the package.
    """
    for name, label in _NOTE_PARTS:
        xml = notes[name]
        for i in sorted(note_plans[name], reverse=True):
            m = note_paras[name][i]
            xml = (xml[:m.start()] + rebuild(i, m.group(0), label)
                   + xml[m.end():])
        notes[name] = xml


@dataclass(frozen=True)
class _Mentions:
    """The state a mention scan reads, lifted out of :func:`link_all`.

    Nine values, all decided before the scan and none of them the
    scan's own — which is why this is a carrier and not a class with
    behaviour: `link_all` still owns the pass, and `_plan_notes` calls
    :meth:`scan` for the note parts through the same bound method.

    Lifted because the closure pushed `link_all` over the complexity
    threshold the debt list pinned it at, and that list may only shrink.

    Frozen like the package's other value types: the fields are bound
    once by `link_all` and never rebound. What moves is what is INSIDE
    two of them — the report being appended to and the set of keys
    already claimed — and both are the scan's whole output.
    """

    report: LinkAllReport
    answers: dict[str, str]
    by_key: dict[str, list[Reference]]
    names: dict[int, str]
    claimed: set[str]
    linked_anchors: set[str]
    filed_as: dict[str, str]
    ignored: set[str]
    wanted: set[str] | None
    unmarked: set[str]
    """Entry names whose in-text TWIN bookmark does not exist.

    "Already linked" is a fact about a MENTION, and this pass reads it as
    one about the work: any surviving link to the entry made the whole
    work `already`. Word drops links UNEVENLY — it took the FIRST
    Maestas mention and left one twelve pages on — so the work read as
    finished while the bookmark that belongs on its first mention was
    never written and the entry's back-link stayed broken (AFI r4
    hand-back, measured after the repair below landed). A work whose
    twin is missing is a candidate however many of its other mentions
    are linked.
    """

    def _surnames(self) -> tuple[str, ...]:
        """What the reference list parsed, for the in-text scanner.

        Derived rather than carried: this is a frozen record of nine
        values decided before the scan, and a tenth that is a view of
        one of the others would be a second place for the same fact.
        """
        return known_surnames(ref for refs in self.by_key.values()
                              for ref in refs)

    def scan(self, matches: list[re.Match[str]],
             into: _Plan,
             skip: tuple[int, int] | None) -> None:
        for i, m in enumerate(matches):
            if skip and skip[0] <= i <= skip[1]:
                continue
            text = visible_text(m.group(0))
            # What is already a link here, by WHERE it sits. A citation
            # inside one must not be wrapped again: nesting is exactly
            # the shape `audit_links` calls DOUBLED LINK, and the click
            # goes to the OUTER link, so the new one is both invisible
            # and wrong. The audit knows the defect; the writer should
            # not be able to create it (AFI r4 batch 23, 33 of them in
            # one pass).
            #
            # By place and not by the words a link shows: "Smith 2020"
            # is a substring of the label "Lee and Smith 2020", and
            # asked of the label a new "(Smith 2020)" beside that link
            # was refused as nested, its key claimed, and the work left
            # unlinked for good (review, 2026-12-20).
            masked = masked_visible_text(m.group(0))
            for found in find_citations(text, self._surnames()):
                c = resolve_lead(found, known=self.answers,
                                 ignore=self.ignored)
                if c.surname.casefold() in self.ignored:
                    continue
                key = self.answers.get(
                    key_for(self.filed_as.get(c.surname, c.surname), c.year))
                if key is None:
                    self.report.unmatched.append(
                        f"{text[c.start:c.end]!r} (¶{i + 1})")
                    continue
                if key in self.claimed:
                    continue
                if self.wanted is not None and key not in self.wanted:
                    continue
                # Two entries under one key: the citation names both and
                # this pass cannot choose. Linking it to either sends the
                # reader to a work the sentence may not mean, silently --
                # so it is REPORTED, which is what an author can act on.
                hits = self.by_key[key]
                if len(hits) > 1:
                    self.report.unmatched.append(
                        f"{text[c.start:c.end]!r} (¶{i + 1}) "
                        + _ambiguity(hits))
                    continue
                self.claimed.add(key)
                name = self.names[hits[0].index]
                if name in self.linked_anchors and name not in self.unmarked:
                    self.report.already.append(name)
                    continue
                # AFTER that: a mention already linked to its OWN anchor
                # is `already`, not a refusal. What is left here is a
                # citation sitting inside SOMEBODY ELSE'S link.
                cited = text[c.start:c.end]
                if "\x00" in masked[c.start:c.end]:
                    # HALF-LINKED, and not the same thing as skipped.
                    # `unmarked` says a link DEMANDS this work's in-text
                    # twin and no such bookmark exists — the state an
                    # author round produces, since Word rewrites the
                    # paragraph and takes the bookmark while leaving the
                    # link. Rebuilding the bookmark around the link that
                    # is already there adds no second link, so the
                    # nesting this branch refuses cannot happen.
                    #
                    # An empty `cite` is the plan's way of saying so:
                    # wrap only, do not link. Without it the entry's
                    # back-link points at a bookmark that is not there —
                    # `citations` reports BROKEN LINK, `link_all` reports
                    # a benign skip, and both exit 0 (Aging_Well, R11).
                    if name in self.unmarked:
                        into.setdefault(i, []).append(_Planned("", name))
                        continue
                    self.report.skipped.append(
                        f"{cited!r} (\u00b6{i + 1}) is already inside a "
                        f"link — wrapping it would nest one link in "
                        f"another, and the click goes to the outer one")
                    continue
                c = extend_to_name(text, c, hits[0].surname)
                into.setdefault(i, []).append(
                    _Planned(text[c.start:c.end], name, c.start))


def _answers(entries: list[Reference],
             ) -> tuple[dict[str, str], dict[str, list[Reference]]]:
    """Which entries each citation key reaches: `(answers, by_key)`.

    `answers` maps every key a citation can be written under to the key
    its entries are filed by, and `by_key` holds those entries. One
    entry is a link; several are a citation this pass cannot choose
    between, and :func:`_ambiguity` says so.

    Two rules, in this order, and both were missing while the keys were
    handed out by `setdefault` in list order (review, 2026-12-20):

    * **An entry's OWN key is its own.** Every word run of an
      institution's name is a key (:func:`_entry_keys`), so "Government
      of Kazakhstan" licenses "Kazakhstan" — and, listed first, took
      "(Kazakhstan 2020)" from the entry filed under exactly that name.
    * **A short form two entries license belongs to neither.** "UN" is
      a word of "UN Women" and the initials of "United Nations"; the
      first in the list won, was linked and bookmarked, and the report
      said linked. Filed under the short form itself, with both entries,
      it is the two-Smiths case and is reported the same way. The
      paper's `aliases` settle it: they map to a surname, which is an
      exact key.
    """
    by_key: dict[str, list[Reference]] = {}
    for r in entries:
        by_key.setdefault(r.key, []).append(r)
    licensed: dict[str, dict[str, Reference]] = {}
    for r in entries:
        for k in _entry_keys(r):
            if k not in by_key:
                licensed.setdefault(k, {}).setdefault(r.key, r)
    answers = {key: key for key in by_key}
    for k, owners in licensed.items():
        if len(owners) == 1:
            answers[k] = next(iter(owners))
        else:
            answers[k] = k
            by_key[k] = list(owners.values())
    return answers, by_key


def _ambiguity(hits: list[Reference]) -> str:
    """What a report says of a citation several entries answer to.

    One wording for both passes, because `link_rest` had none: it kept
    one entry per key and linked to it (review, 2026-12-20).

    Two entries under ONE key want a year letter. Two under different
    keys, reached through a short form both license, do not: the remedy
    there is to write the name out, or to tell the pass which is meant.
    """
    if len({r.key for r in hits}) == 1:
        return (f"matches {len(hits)} entries "
                f"({hits[0].surname} {hits[0].year}) "
                f"-- give them 'a'/'b' year suffixes to tell them apart")
    named = "; ".join(f"{r.surname} {r.year}" for r in hits)
    return (f"matches {len(hits)} entries ({named}) -- the short form "
            f"names more than one work: cite the one meant by its full "
            f"name, or map it with `aliases`")


def _wire_mentions(para: str, items: list[_Planned], *, at: str,
                   twin_name: dict[str, str], bids: Iterator[int],
                   report: LinkAllReport) -> str:
    """Wire this paragraph's planned mentions, and say which kind each was.

    Two kinds, told apart by whether `cite` is empty.

    A cite means the ordinary job: make the mention a link, then wrap it
    in the `<Key>txt` bookmark the entry's back-link points at. Both
    halves of the pair, in one place, because a pair built by two passes
    is a pair that can be half built.

    An EMPTY cite means the forward link is already there and only the
    bookmark is missing — the state an author round produces, since Word
    rewrites a paragraph and takes the bookmark while leaving the link.
    Rebuilding it around the link that survives adds no second link, so
    it is a repair and is counted as one: nothing new points anywhere,
    and something that already pointed somewhere can be followed back
    again.
    """
    for cite, name, found_at in items:
        repeats = 0
        try:
            if cite:
                para, repeats = _link_first_plain(para, cite, name, found_at)
            para = wrap_link_in_bookmark(
                para, name, twin_name[name], next(bids),
                which="first" if repeats else "only")
        except AnchorError as exc:
            report.skipped.append(f"{cite!r} {at}: {exc}")
            continue
        where = report.linked if cite else report.repaired
        where.append(f"{name} @ {at}" + (
            f" (the first of {repeats + 1} in the paragraph)"
            if repeats else ""))
    return para


def _link_first_plain(para: str, cite: str, name: str,
                      at: int) -> tuple[str, int]:
    """Link the plain `cite` the scan found at `at`; say how many follow.

    A first mention is not ambiguous because the paragraph repeats it:
    the first in document order is the first mention. Refusing it, as a
    unique-anchor locate must, skipped the work, and the back-link built
    for it was then removed as dangling — a reworded introduction that
    named "Lokshin (2026)" twice lost its link both ways
    (LFP_Inflows_ECA, 2026-11-12). The repeats are `link_rest`'s.

    AT THE OFFSET, not at the first run of the same characters: see
    :class:`_Planned`. What stands there must still be the citation and
    still be plain — anything else means the paragraph is not the one
    the scan read, and a link written on a guess is the defect.
    """
    plain = masked_visible_text(para)
    end = at + len(cite)
    if at < 0 or plain[at:end] != cite:
        raise AnchorError(
            f"link_all: {cite!r} is not plain text at offset {at} of "
            f"({visible_text(para)[:40]!r})")
    return wrap_visible_span(para, at, end, name), plain.count(cite, end)


def link_all(parts: Parts, *,
             aliases: dict[str, str] | None = None,
             heading: str | tuple[str, ...] = _DEFAULT_HEADINGS,
             ignore: frozenset[str] | set[str] = IGNORED_LEADS,
             naming: Callable[[str, str], str] | None = None,
             only: Collection[str] | None = None,
             ) -> LinkAllReport:
    """Build the bidirectional citation-link apparatus document-wide.

    The v2 scope docxkit deferred at birth: for every reference entry, a
    ``<SurnameYear>`` bookmark on the entry (an entry's own key-shaped
    bookmark is REUSED, so an existing convention wins) and a back-link
    from its author-year head; for every work's FIRST in-text mention
    (body first, then footnotes), a hyperlink to the entry wrapped in
    the ``<name>txt`` bookmark. Later mentions stay unlinked — ONE
    convention, not every paper's: an LFP_Inflows author wanted every
    mention linked and found the 30 plain ones by reading (2026-11-09),
    so follow with :func:`link_rest` when the paper links them all
    (`docxkit link --all`). Anything already linked is left exactly as
    found, so a partially-linked paper is topped up, not rebuilt, and a
    second run is a no-op.

    Anchors that cannot be resolved safely (an unfindable head) are
    REPORTED and skipped, never guessed at. A citation repeated inside
    its first paragraph is not one of them: its first occurrence is the
    first mention, and the report says how many follow it. Exhibits
    are :func:`docxkit.crossrefs.link`'s job.

    `naming` is the paper's own CONVENTION: ``(surname, year) ->
    bookmark name``. The names minted here are this module's —
    ``UnitedNations2024``, ``Schunemann2017_2`` — and a manuscript that
    already wires 79 pairs as ``Kanbur2007`` / ``Kanbur2007txt`` had no
    way to say so, so its six new citations were hand-wired instead
    (LI7, 2026-08-15). An entry's OWN key-shaped bookmark still wins
    over both: an existing anchor is never renamed. A convention that
    collides with a name already taken, or that Word's 40-character cap
    would truncate, falls back to the minted form and SAYS so — a
    truncated bookmark orphans every link pointing at it, silently.

    `only` scopes the pass to named works: keys (``kanbur_2007``),
    surnames, or bookmark names. Everything else is left exactly as
    found, which is what a repair of six citations needs — the same
    builder took one paper's audit from 26 findings to 56 when it was
    turned loose on the whole document. The reference block is still
    read whole, because that is what tells prose from entries.
    """
    doc = parts[DOCUMENT].decode("utf-8")
    notes = {name: parts.get(name, b"").decode("utf-8")
             for name, _ in _NOTE_PARTS}
    report = LinkAllReport()
    filed_as = aliases or {}
    ignored = {s.casefold() for s in ignore}

    paras = list(PARA_RE.finditer(doc))
    texts = [visible_text(m.group(0)) for m in paras]
    entries = references(texts, heading=heading)
    if not entries:
        report.skipped.append("no reference section found")
        return report

    report.suspect += _prose_entries(entries)
    bid = next_bookmark_id(doc, *notes.values())
    # EVERY part that can hold one, not the body alone. A bookmark is
    # unique document-wide, and a work cited only in a footnote carries
    # its in-text twin in `footnotes.xml` — so a body-only reading calls
    # that name free (and mints a duplicate) and calls its twin missing
    # (and would rebuild one). `linked_anchors` below already reads the
    # notes; this is the same document seen from the other side.
    taken = set(_BOOKMARK_NAME_RE.findall(doc))
    taken |= {n for xml in notes.values() if xml
              for n in _BOOKMARK_NAME_RE.findall(xml)}
    linked_anchors = {a for m in paras for a, _ in internal_links(m.group(0))}
    linked_anchors |= {a for xml in notes.values() if xml
                       for a, _ in internal_links(xml)}

    # The body-level XML just before each paragraph: where Word leaves a
    # marker it has hoisted out of the paragraph head on save.
    gaps = {i: doc[(paras[i - 1].end() if i else 0):m.start()]
            for i, m in enumerate(paras)}

    names, twin_name, demanded = _bookmark_names(
        entries, paras, gaps, taken=taken, naming=naming, report=report,
        targeted=linked_anchors)
    answers, by_key = _answers(entries)

    # The whole reference block is read either way: `only` decides what
    # is WRITTEN, not what is understood, and the block's bounds below
    # are what tell an entry from a sentence.
    wanted = _wanted(only, entries, names)
    # A work named in `only` and matching no entry was dropped without a
    # word: the caller listed it BECAUSE it is broken, and "linked 3"
    # read as success for the other three (Misconceptions W21).
    report.skipped += [f"only: {o!r} names no reference entry"
                       for o in (only or ())
                       if not _wanted([o], entries, names)]

    # First mentions: body prose (outside the reference block), then
    # footnotes. Planned per paragraph, applied bottom-up so earlier
    # offsets stay valid.
    head_idx = min(r.index for r in entries)
    last_idx = max(r.index for r in entries)
    claimed: set[str] = set()
    plan: _Plan = {}       # para -> [(cite, name)]
    by_label = {label: name for name, label in _NOTE_PARTS}

    # A work whose in-text twin is DEMANDED by a link and does not
    # exist needs its first mention wired even if a later one survived:
    # see `_Mentions.unmarked`. Demanded, not merely absent — a document
    # that carries no in-text bookmarks at all is a convention, not a
    # loss, and re-wiring its linked mentions would nest link in link.
    unmarked = {name for name in demanded if twin_name[name] not in taken}
    scan = _Mentions(
        report, answers, by_key, names, claimed, linked_anchors,
        filed_as, ignored, wanted, unmarked).scan

    scan(paras, plan, (head_idx, last_idx))
    note_paras, note_plans = _plan_notes(notes, scan)

    # ONE bottom-up pass per part: earlier offsets stay valid however
    # much a later paragraph grows (table notes can sit BELOW the
    # reference block, so entry and prose edits interleave).
    by_entry = {r.index: r for r in entries}
    bids = iter(range(bid, bid + 4096))

    def rebuild(i: int, para: str, where: str) -> str:
        if (r := by_entry.get(i)) is not None and where == "¶" \
                and (wanted is None or r.key in wanted):
            name = names[r.index]
            # the gap counts too: a marker Word hoisted out of this
            # paragraph is still this entry's marker, and adding a second
            # one inside would leave two bookmarks of the same name
            if name not in set(_BOOKMARK_NAME_RE.findall(gaps[i] + para)):
                para = _mark_para_head(para, name, next(bids))
                report.marked.append(name)
            # Back-link only entries whose in-text end exists or is being
            # built: back-linking an UNCITED entry writes a dangling
            # <name>txt target — 19 of them on the Missing Market dry
            # run before this guard.
            twin = twin_name[name]
            if (r.key in claimed or twin in taken) \
                    and not internal_links(para):
                # Kept although an entry that PARSED always has a head —
                # `reference_head` reads the year with the expression
                # that made the paragraph an entry, so the two cannot
                # disagree. It is a guard across a module boundary, not
                # a branch with a case behind it: `references` decides
                # what an entry is and this decides what to wrap, and a
                # later edit to either is exactly how they drifted apart
                # the first time.
                head = reference_head(texts[i])
                if head is None:      # pragma: no cover - unreachable
                    report.skipped.append(f"no head on entry ¶{i + 1}")
                else:
                    try:
                        para = link_in_para(para, head, twin)
                        report.backlinked.append(name)
                    except AnchorError as exc:
                        report.skipped.append(f"back-link ¶{i + 1}: {exc}")
        here = plan if where == "¶" else note_plans[by_label[where]]
        return _wire_mentions(para, here.get(i, []), at=f"{where}{i + 1}",
                              twin_name=twin_name, bids=bids, report=report)

    todo = sorted(set(plan) | set(by_entry), reverse=True)
    for i in todo:
        m = paras[i]
        doc = doc[:m.start()] + rebuild(i, m.group(0), "¶") + doc[m.end():]
    _rebuild_notes(notes, note_paras, note_plans, rebuild)

    # A back-link is decided from `claimed`, which is filled while
    # PLANNING; the in-text wrap that creates its <name>txt target runs
    # later in the same pass and can legitimately refuse (a citation
    # occurring twice in one paragraph is ambiguous, so link_in_para
    # raises). Entries are rebuilt bottom-up, and the reference list sits
    # BELOW the prose, so the back-link is already written by then.
    # Shipping it anyway leaves a dangling anchor — silent, and only an
    # audit finds it (Parental Style 2026-08-05: Bhalotra and Clarke,
    # welded by hand). Undo any back-link whose target never appeared.
    if report.backlinked:
        marks = set(_BOOKMARK_NAME_RE.findall(doc))
        for xml in notes.values():
            marks |= set(_BOOKMARK_NAME_RE.findall(xml))
        for name in list(report.backlinked):
            twin = twin_name[name]
            if twin in marks:
                continue
            doc, _, _ = unlink_by_anchor(doc, rf"^{re.escape(twin)}$")
            report.backlinked.remove(name)
            report.skipped.append(
                f"back-link {name}: its in-text mention was not wrapped, "
                f"so {twin} does not exist — back-link removed")

    for name, _ in _NOTE_PARTS:
        if note_plans[name]:
            parts[name] = notes[name].encode("utf-8")
    parts[DOCUMENT] = doc.encode("utf-8")
    _hoist_tracked_links(parts)
    return report


def _dedup_name(name: str, taken: set[str]) -> str:
    if name not in taken and name + "txt" not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def _mint_name(r: Reference, taken: set[str]) -> str:
    """A bookmark name Word will not truncate.

    Word caps a bookmark name at :data:`WORD_BOOKMARK_LIMIT` characters
    when it SAVES, and does not retarget the hyperlinks that pointed at
    the full name — every anchor is silently orphaned, and the document
    still opens, so only an audit finds it. Institutional authors blow
    the limit easily: "State Committee of the Republic of Uzbekistan on
    Statistics and United Nations Children's Fund (UNICEF)" + year mints
    a 90-character name (Parental Style, 2026-08-05: four entries, eight
    dead anchors, discovered only when the author saved in Word).

    Only the alpha part is truncated, so the name keeps the shape
    ``<alpha><year>[_N]`` that :data:`_KEY_SHAPE_RE` requires, and
    :func:`_own_bookmark` still recognises it on a later run because it
    matches the surname by prefix in either direction.
    """
    alpha = _ascii_stem(r.surname)
    for n in range(1, 100):
        suffix = "" if n == 1 else f"_{n}"
        keep = _NAME_BUDGET - len(r.year) - len(suffix)
        if keep < 1:
            break
        name = alpha[:keep] + r.year + suffix
        if name not in taken and name + "txt" not in taken:
            return name
    # Pathological: uniqueness beats the cap, because a name collision
    # mis-targets a link while an over-long one merely breaks it.
    return _dedup_name(alpha + r.year, taken)


@dataclass
class LinkRestReport:
    """What :func:`link_rest` did with the later mentions."""

    linked: list[str] = field(default_factory=list)      # "name @ ¶n"
    unmatched: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def format(self) -> str:
        lines = [(f"further mentions linked {len(self.linked)}, "
                  f"unmatched {len(self.unmatched)}, "
                  f"skipped {len(self.skipped)}")]
        for tag, items in (("UNMATCHED", self.unmatched),
                           ("SKIPPED", self.skipped)):
            lines += [f"  {tag}: {x}" for x in items]
        return "\n".join(lines)


def _entry_names_from_document(doc: str, entries: list[Reference],
                               paras: list[re.Match[str]],
                               ) -> dict[str, str]:
    """entry key -> the bookmark name its paragraph actually carries.

    :func:`link_all` bookmarks every entry, so after it has run the
    document itself is the authority on anchor names; re-deriving them
    from surnames would silently diverge on a deduplicated name.

    The BODY-LEVEL gap before each entry counts as the entry's own, the
    same way :func:`link_all` reads it. Word hoists a collapsed bookmark
    out of the paragraph it marks, so a settled manuscript keeps
    ``…</w:p><w:bookmarkStart/><w:bookmarkEnd/><w:p …>`` — and reading
    the paragraph alone found nothing, so :func:`link_rest` declined
    every later mention of those works with "entry has no bookmark".
    Nine mentions across six works on Parental Style (2026-08-11), which
    the author noticed before any tool did: the later-mention layer had
    quietly stopped being maintained. `_own_bookmark` requires the
    surname AND the year to match, which is what makes the wider search
    safe — a marker hoisted out of the previous entry cannot match this
    one.
    """
    return {r.key: own for r, own in _own_bookmarks(doc, entries, paras)}


def _own_bookmarks(doc: str, entries: list[Reference],
                   paras: list[re.Match[str]]
                   ) -> list[tuple[Reference, str]]:
    """Every entry that carries its own bookmark, and the name of it.

    THE walk, returning PAIRS rather than a mapping, because its two
    callers cannot share a container. `_entry_names_from_document`
    wants `key -> name` and `citations.repair_plan` wants the set of
    live names — and two entries under one key have two distinct names
    (`Kanbur2007` and `Kanbur2007_2`), so a dict keyed by `r.key` keeps
    only the second. `repair_plan` reading that dict would find the
    first name unaccounted for and propose it for deletion as debris,
    which is the 2026-08-09 failure its own comment describes: a live
    reference proposed for deletion.

    So the duplication here was load-bearing in one direction and not
    the other. What is shared is the WALK — including the body-level
    gap Word hoists a marker into, whose arithmetic is pinned by
    `tests/test_cite_anchor_reuse.py`.
    """
    def where(r: Reference) -> tuple[str, str]:
        m = paras[r.index]
        return m.group(0), doc[(paras[r.index - 1].end()
                                if r.index else 0):m.start()]

    own = _own_name_map(entries, where,
                        {a for a, _ in internal_links(doc)})
    return [(r, own[r.index]) for r in entries if r.index in own]


def link_rest(parts: Parts, *,
              aliases: dict[str, str] | None = None,
              heading: str | tuple[str, ...] = _DEFAULT_HEADINGS,
              ignore: frozenset[str] | set[str] = IGNORED_LEADS,
              ) -> LinkRestReport:
    """Hyperlink every citation :func:`link_all` left plain.

    :func:`link_all` links each work's FIRST mention and bookmarks it;
    house style for later mentions differs by paper, so this second pass
    is separate and optional: every remaining plain citation gets a
    forward hyperlink to its entry — no bookmark, no back-link. Run it
    AFTER :func:`link_all` (it resolves anchor names from the entry
    bookmarks link_all wrote) and it is idempotent, because a linked
    citation is masked out of the next scan.
    """
    doc = parts[DOCUMENT].decode("utf-8")
    notes = {name: parts.get(name, b"").decode("utf-8")
             for name, _ in _NOTE_PARTS}
    report = LinkRestReport()
    filed_as = aliases or {}
    ignored = {s.casefold() for s in ignore}

    paras = list(PARA_RE.finditer(doc))
    texts = [visible_text(m.group(0)) for m in paras]
    entries = references(texts, heading=heading)
    if not entries:
        report.skipped.append("no reference section found")
        return report
    # By ENTRY, not by key: two entries under one surname and year carry
    # two names, and a mapping keyed by `r.key` keeps the last of them —
    # which is the entry every "(Smith 2020)" was then linked to, the
    # choice `link_all` had refused to make a moment before.
    names = {r.index: own for r, own in _own_bookmarks(doc, entries, paras)}
    if not names:
        report.skipped.append(
            "entries carry no bookmarks — run link_all first")
        return report
    answers, by_key = _answers(entries)
    head_idx = min(r.index for r in entries)
    last_idx = max(r.index for r in entries)
    # What the ENTRIES say the surnames are. The in-text grammar
    # cannot infer a surname of two capitalised words and must not
    # guess at one; told, it matches "de São José et al. (2019)"
    # whole instead of linking "José et al. (2019)" and leaving the
    # rest of the name black.
    #
    # `known_surnames`, as `link_all` and the audit ask it: the lead
    # surnames AND each co-author's of two words. This pass kept the
    # lead surnames alone after the other two were given the reader
    # (2026-12-15), so a later "Ajwad and Berger Gonzalez (2018)" was
    # read as "Gonzalez (2018)" here and nowhere else — reported
    # unmatched, or linked to a Gonzalez the list also holds.
    surnames = known_surnames(entries)

    def rewrite(part: str, matches: list[re.Match[str]],
                skip: tuple[int, int] | None, where: str) -> str:
        for i in range(len(matches) - 1, -1, -1):
            if skip and skip[0] <= i <= skip[1]:
                continue
            para = matches[i].group(0)
            masked = masked_visible_text(para)
            text = visible_text(para)
            todo: list[tuple[int, int, str]] = []
            for found in citations_clear_of(text, masked, surnames):
                c = resolve_lead(found, known=answers, ignore=ignored)
                if c.surname.casefold() in ignored:
                    continue
                key = answers.get(
                    key_for(filed_as.get(c.surname, c.surname), c.year))
                if key is None:
                    report.unmatched.append(
                        f"{text[c.start:c.end]!r} ({where}{i + 1})")
                    continue
                hits = by_key[key]
                if hits[1:]:              # more than one entry answers
                    report.unmatched.append(
                        f"{text[c.start:c.end]!r} ({where}{i + 1}) "
                        + _ambiguity(hits))
                    continue
                name = names.get(hits[0].index)
                if name is None:
                    report.skipped.append(
                        f"{text[c.start:c.end]!r} ({where}{i + 1}): entry "
                        "has no bookmark")
                    continue
                # Widen over the institution's name, but not into an
                # existing link: the narrow span already cleared the mask,
                # so falling back to it links less prettily, never worse.
                wide = extend_to_name(text, c, hits[0].surname)
                if "\x00" not in masked[wide.start:wide.end]:
                    c = wide
                todo.append((c.start, c.end, name))
            for at, end, name in sorted(todo, reverse=True):
                try:
                    para = wrap_visible_span(para, at, end, name)
                    report.linked.append(f"{name} @ {where}{i + 1}")
                except AnchorError as exc:
                    report.skipped.append(f"{where}{i + 1}: {exc}")
            m = matches[i]
            part = part[:m.start()] + para + part[m.end():]
        return part

    doc = rewrite(doc, paras, (head_idx, last_idx), "¶")
    for name, label in _NOTE_PARTS:
        xml = notes[name]
        if xml:
            parts[name] = rewrite(
                xml, list(PARA_RE.finditer(xml)), None, label).encode("utf-8")
    parts[DOCUMENT] = doc.encode("utf-8")
    _hoist_tracked_links(parts)
    return report


def unlink_by_anchor(xml: str, pattern: str) -> tuple[str, int, int]:
    """Unwrap internal links whose anchor matches `pattern`; drop the
    matching bookmarks.

    The normalisation opener: a document arrives with a legacy linking
    scheme (Google Docs exports anchor citations at ``bookmark=id.…``)
    and the clean scheme should replace it wholesale, dead anchors
    included. BOTH link forms are handled — a Google export writes some
    of its links as ``fldChar HYPERLINK`` fields (the reference entries,
    on Parental Style), and an element-only pass leaves those in place,
    where they silently veto :func:`link_all`'s entry back-links.
    Returns ``(xml, links_unwrapped, bookmarks_removed)``.

    **The label loses the link's STYLE with the link.** ``Hyperlink`` /
    ``FollowedHyperlink`` is what the link looked like, not formatting
    of the words, and left on them it prints them blue and underlined,
    linking nowhere — and :func:`docxkit.edit.replace_in_para` refuses
    them as a link's label, so the re-cite that follows an unlink could
    not run (LI7 SIR-4, 2026-12-13; until then this said run properties
    were "left as they are"). Explicit ``w:color`` / ``w:u`` on a run are
    still left alone: stripping a legacy link's own colouring is a
    formatting decision, not a linking one.
    """
    anchor_re = re.compile(pattern)
    from ._xml import (
        _FIELD_RE,
        _HYPERLINK_EL_RE,
        _HYPERLINK_GHOST_RE,
        INSTR_ANCHOR_RE,
        INSTR_RE,
    )
    from .edit import _drop_link_style
    unwrapped = 0

    def _unwrap(m: re.Match[str]) -> str:
        nonlocal unwrapped
        if not anchor_re.search(html.unescape(m.group(1))):
            return m.group(0)
        unwrapped += 1
        return _drop_link_style(m.group(2))

    def _drop_ghost(m: re.Match[str]) -> str:
        # a self-closing empty hyperlink: nothing visible, pure junk
        nonlocal unwrapped
        if not anchor_re.search(html.unescape(m.group(1))):
            return m.group(0)
        unwrapped += 1
        return ""

    xml = _HYPERLINK_EL_RE.sub(_unwrap, xml)
    xml = _HYPERLINK_GHOST_RE.sub(_drop_ghost, xml)

    # field form: widen each matching span to whole runs, then drop the
    # scaffolding runs (fldChar, instrText) and keep the label runs
    out: list[str] = []
    pos = 0
    for m in _FIELD_RE.finditer(xml):
        instr = html.unescape("".join(INSTR_RE.findall(m.group(1))))
        am = INSTR_ANCHOR_RE.search(instr)
        if am is None or not anchor_re.search(am.group(1)):
            continue
        s = run_open_before(xml, m.start())
        e = xml.find("</w:r>", m.end())
        if s < 0 or e < 0 or s < pos:      # pragma: no cover - defensive
            continue
        e += len("</w:r>")
        span = RUN_RE.sub(
            lambda rm: ("" if ("<w:fldChar" in rm.group(0)
                               or "<w:instrText" in rm.group(0))
                        else rm.group(0)),
            xml[s:e])
        out.append(xml[pos:s])
        out.append(_drop_link_style(span))
        pos = e
        unwrapped += 1
    out.append(xml[pos:])
    xml = "".join(out)

    removed = 0
    for bm in list(re.finditer(
            r'<w:bookmarkStart[^>]*w:name="([^"]+)"[^>]*/>', xml)):
        if not anchor_re.search(html.unescape(bm.group(1))):
            continue
        bid = re.search(r'w:id="(\d+)"', bm.group(0))
        xml = xml.replace(bm.group(0), "", 1)
        if bid is not None:
            xml = re.sub(
                rf'<w:bookmarkEnd[^>]*w:id="{bid.group(1)}"[^>]*/>',
                "", xml, count=1)
        removed += 1
    return xml, unwrapped, removed


