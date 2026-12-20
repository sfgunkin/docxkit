r"""Shifting exhibit numbers: captions, mentions, bookmarks, fields.

Inserting "Table 3" into a paper with ten tables means every later
table's caption, every prose mention of it, both of its cross-reference
bookmarks and every field pointing at them must move up by one — and a
miss is invisible until a referee follows "see Table 7" to the wrong
exhibit. The mechanics are the same in every paper; only WHICH exhibit
is being inserted is the paper's decision.

Two properties the implementation is built around:

* **Every replacement is computed from the original number in place**, a
  single pass with a callback — never "replace 5 with 6, then 6 with 7",
  which double-shifts whatever it touches twice.
* **Only the digits are rewritten.** The label word stays exactly as the
  prose inflects it («таблице 4» keeps its case ending), and the
  replacement is located through the paragraph's VISIBLE text, so a
  number Word split across runs still shifts.

Numbers in list or range constructions ("Tables 5–7", "Tables 5 and 6")
are left alone and reported instead: shifting the labelled 5 while the
bare 7 stays put corrupts the sentence, and only the author knows what
it should now say.
"""
from __future__ import annotations

import html
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import pairwise
from typing import NamedTuple

from ._xml import (
    _PRINTED_RE,
    DOCUMENT,
    FOOTNOTES,
    RUN_RE,
    Parts,
    escape,
    overlaps,
    text_parts,
)
from .crossrefs import LABEL_FORMS, NUMBER_END, find_captions
from .errors import AnchorError
from .find import COUNT_UNIT, paragraphs
from .footnotes import _reserved as _reserved_note

__all__ = [
    "AnchorError",
    "ShiftReport",
    "audit",
    "audit_parts",
    "footnote_audit",
    "footnote_order",
    "footnotes",
    "numbers_in_order",
    "remap",
    "remap_parts",
    "shift",
    "shift_parts",
]

# a mention number engaged in a range or list — the continuation the
# labelled match must not have after it. A comma before a DECIMAL is not
# a list: "the estimate of Table 23, 0.217" read as "Tables 23, 0…" and
# was left unshifted (Month_of_birth R12), and results prose puts a
# number after an exhibit mention all the time — "(Table 9, 0.171)".
_CONTINUATION = (r"\s*(?:[-–—]|,(?!\s*\d+[.,]\d)|\band\b|\bи\b)"
                 r"\s*[A-Za-z]?\d")


@dataclass
class ShiftReport:
    """What :func:`shift` changed, and what it refused to guess at."""

    mentions: int = 0        # prose + caption occurrences rewritten
    bookmarks: int = 0       # w:name attributes
    anchors: int = 0         # w:anchor attributes on hyperlinks
    fields: int = 0          # REF instructions in field code
    flagged: list[str] = field(default_factory=list)

    def format(self) -> str:
        lines = [(f"mentions {self.mentions}, "
                  f"bookmarks {self.bookmarks}, "
                  f"anchors {self.anchors}, fields {self.fields}")]
        lines += [f"  left for the author: {snippet}"
                  for snippet in self.flagged]
        return "\n".join(lines)


def _mention_re(label: str, prefix: str) -> re.Pattern[str]:
    # NUMBER_END, not a bare (?!\d): shifting "Table 1" used to rewrite
    # the 1 of "Table 1.1" and "Table 1A" too, silently renumbering an
    # exhibit the caller never named. Those are FLAGGED instead now.
    form = LABEL_FORMS.get(label, re.escape(label) + "s?")
    return re.compile(
        rf"\b(?:{form})\s+{re.escape(prefix)}(\d+){NUMBER_END}",
        re.IGNORECASE)


#: a number this module will not shift: "1A", "1.1" — a numbering scheme
#: it does not model, and guessing at one corrupts the manuscript.
#: NOT `\w`: that class includes digits, so `\d+` would give one back and the
#: "suffix" would match it — every TWO-DIGIT exhibit was flagged as a scheme
#: this module refuses to touch. Single-digit exhibits shifted; everything from
#: ten upwards was reported as the author's problem, in every paper long enough
#: to have ten of them.
_SUFFIXED = r"(?:\.\w|[^\W\d_])"


def _flag_re(label: str, prefix: str) -> re.Pattern[str]:
    form = LABEL_FORMS.get(label, re.escape(label) + "s?")
    return re.compile(
        rf"\b(?:{form})\s+{re.escape(prefix)}\d+"
        rf"(?:{_CONTINUATION}|{_SUFFIXED})",
        re.IGNORECASE)


def _count_re(label: str, prefix: str) -> re.Pattern[str]:
    """A mention followed by a COUNT, which `_CONTINUATION` reads as a
    list: "In Table 3, 12 percent of households".

    Narrow on purpose, because the two mistakes do not cost the same. A
    list read as one mention is shifted in half — the labelled 3 moves
    and the bare 4 stays — and nobody is told; a mention read as a list
    is flagged and left for the author. So this claims only what cannot
    be a list: the label as the caller spelled it, which is the
    SINGULAR ("Tables 3, 12 …" stays a list, and so does every inflected
    form, whose number this cannot tell), one integer after the comma,
    and then a UNIT (`find.COUNT_UNIT`, which says why nothing looser:
    "then a word" took "Table 3, 4 show the results" for a mention and
    a count, and shifted it to "Table 4, 4 show" with nothing flagged).
    """
    return re.compile(
        rf"\b{re.escape(label)}\s+{re.escape(prefix)}\d+,\s*\d+"
        rf"{COUNT_UNIT}",
        re.IGNORECASE)


#: What a run child that is not `w:t` reads as when a MENTION is looked
#: for: the whitespace, or the hyphen, a reader sees there. Read as
#: nothing — which is `visible_text`'s reading, right for an anchor —
#: `See Table 3<w:br/>for the estimates` is `Table 3for`, a suffixed
#: number this module refuses to shift, and `Tables 5<w:noBreakHyphen/>7`
#: is Table 57.
_READ_AS = {"tab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "-"}


class _Node(NamedTuple):
    """One `w:t` of a paragraph's runs: where its open tag and its body
    stand in the XML, where its text starts in the reading, the text."""

    tag: int
    start: int
    end: int
    at: int
    text: str


def _reading(para_xml: str) -> tuple[str, list[_Node]]:
    """The paragraph's RUN text as a mention is read, and its `w:t` nodes.

    A run is not always one `w:t`: Word stores a tab typed inside one
    formatting run as `<w:t>Table 3:</w:t><w:tab/><w:t>Title</w:t>`, and
    a line break the same way. So the unit an edit is mapped back to is
    the `w:t`, never the run — rewriting the run through `set_run_text`
    put all of its text in the first `w:t`, and the title crossed the
    tab (review, 2026-12-20).
    """
    out: list[str] = []
    nodes: list[_Node] = []
    cursor = 0
    for r in RUN_RE.finditer(para_xml):
        for m in _PRINTED_RE.finditer(r.group(0)):
            if m.group(1) is not None:
                text = html.unescape(m.group(1))
                nodes.append(_Node(r.start() + m.start(),
                                   r.start() + m.start(1),
                                   r.start() + m.end(1), cursor, text))
            else:
                text = _READ_AS.get(m.group(2) or "", "")
            out.append(text)
            cursor += len(text)
    return "".join(out), nodes


def _mention_text(para_xml: str) -> str:
    """What `_mention_re` and `_flag_re` are matched against."""
    return _reading(para_xml)[0]


def _shift_in_para(para_xml: str, pattern: re.Pattern[str],
                   remap_fn: Callable[[int], int], *,
                   count: re.Pattern[str] | None = None) -> tuple[str, int]:
    """Rewrite the DIGIT spans of qualifying mentions in one paragraph.

    `count` is :func:`_count_re` for the label: a mention it matches is
    one mention, whatever `_CONTINUATION` makes of the number after its
    comma. Without it every such mention is a list, as it was.

    Matches are located in the paragraph's text as :func:`_reading`
    gives it and mapped back to the `w:t` nodes, so fragmentation does
    not hide a mention; the digits of one number may themselves span
    nodes. Replacements are applied to the per-node texts from the
    highest offset down, which keeps every earlier offset valid however
    the lengths change, and only a node whose text changed is rewritten.
    """
    visible, nodes = _reading(para_xml)
    texts = [n.text for n in nodes]
    # `texts` mutates as edits land, so offsets index these ORIGINALS
    lens = [len(t) for t in texts]
    starts = [n.at for n in nodes]

    hits = []
    for m in pattern.finditer(visible):
        n = int(m.group(1))
        if remap_fn(n) == n:
            continue
        if (re.match(_CONTINUATION, visible[m.end():])
                and not (count and count.match(visible, m.start()))):
            continue                    # range/list: flagged by the caller
        hits.append((m.span(1), n))
    if not hits:
        return para_xml, 0

    changed = set()
    for (a, b), n in sorted(hits, reverse=True):
        new = str(remap_fn(n))
        # nodes overlapping the digit span, first gets the new text
        first = True
        for i in range(len(nodes)):
            rs, re_ = starts[i], starts[i] + lens[i]
            if not overlaps((rs, re_), (a, b)):
                continue
            head = texts[i][:max(0, a - rs)]
            tail = texts[i][max(0, min(len(texts[i]), b - rs)):]
            texts[i] = head + (new if first else "") + tail
            changed.add(i)
            first = False

    out = para_xml
    for i in sorted(changed, reverse=True):
        node, body = nodes[i], texts[i]
        open_tag = para_xml[node.tag:node.start]
        # a `w:t` left opening or closing on a space loses it on Word's
        # next save unless it says to keep it (`set_run_text`'s rule)
        if body != body.strip() and "xml:space" not in open_tag:
            open_tag = '<w:t xml:space="preserve">'
        out = out[:node.tag] + open_tag + escape(body) + out[node.end:]
    return out, len(hits)


def _shift_names(xml: str, label: str, prefix: str,
                 remap_fn: Callable[[int], int]) -> tuple[str, int, int, int]:
    """Bookmark names, hyperlink anchors and REF fields, one pass each."""
    base = re.escape(label) + re.escape(prefix)
    counts = {"w:name": 0, "w:anchor": 0, "ref": 0}

    def bump(number: str) -> str:
        return str(remap_fn(int(number)))

    attr_re = re.compile(rf'((?:w:name|w:anchor)="){base}(\d+)(txt)?(")')

    def attr_sub(m: re.Match[str]) -> str:
        new = bump(m.group(2))
        if new != m.group(2):
            counts["w:name" if m.group(1).startswith('w:name') else
                   "w:anchor"] += 1
        return (m.group(1) + label + prefix + new + (m.group(3) or "")
                + m.group(4))

    xml = attr_re.sub(attr_sub, xml)

    # REF fields and the HYPERLINK-field form of an internal link. BOTH are
    # needed: `crossrefs.link` writes `HYPERLINK \l "Table3txt"` field
    # instructions, not w:anchor attributes, and renaming the bookmarks
    # without them leaves every link pointing at the exhibit that used to
    # hold the name. Under a PERMUTATION nothing dangles — the set of names
    # is unchanged — so an audit sees no broken anchors and the reader is
    # simply sent to the wrong table.
    #
    # PAGEREF and NOTEREF name a bookmark exactly as REF does, and `\bREF`
    # cannot begin inside either: "on page 12" went on naming `Table3`
    # after the bookmark had become `Table4` (review, 2026-12-20).
    field_re = re.compile(
        rf'(\b(?:PAGEREF|NOTEREF|REF)\s+|\bHYPERLINK\s+\\l\s+"){base}'
        rf'(\d+)(txt)?\b')

    def field_sub(m: re.Match[str]) -> str:
        new = bump(m.group(2))
        if new != m.group(2):
            counts["ref"] += 1
        return m.group(1) + label + prefix + new + (m.group(3) or "")

    xml = field_re.sub(field_sub, xml)
    return xml, counts["w:name"], counts["w:anchor"], counts["ref"]


def shift(xml: str, label: str, *, frm: int, by: int = 1,
          prefix: str = "") -> tuple[str, ShiftReport]:
    """Shift every `label` exhibit numbered >= `frm` by `by`.

    To INSERT a new Table 3, shift first — ``shift(xml, "Table",
    frm=3)`` — then insert the caption into the freed number. To REMOVE
    Table 3, delete its caption and block, then ``shift(xml, "Table",
    frm=4, by=-1)``.

    `prefix` handles appendix numbering: ``prefix="A"`` shifts
    "Table A3" and the ``TableA3`` bookmarks, and leaves the main
    sequence alone. Integer numbering only — a "Table 3.2" scheme never
    appears in these papers and is not guessed at.

    Refuses a shift that would collide two captions (removing Table 3's
    number without removing its caption first), and refuses ``by=0``.
    Returns the new XML and a :class:`ShiftReport`; read ``flagged``
    before shipping — those are the range and list mentions ("Tables
    5–7") only the author can rewrite.
    """
    _check_shift(xml, label, frm, by, prefix)
    return _apply(xml, label, prefix,
                  lambda n: n + by if n >= frm else n)


def _check_shift(xml: str, label: str, frm: int, by: int,
                 prefix: str) -> None:
    """:func:`shift`'s refusals, read off the part that holds the
    captions."""
    if by == 0:
        raise AnchorError("shift: by=0 would rewrite nothing")
    if frm + by < 1:
        raise AnchorError(f"shift: {frm} by {by} produces numbers below 1")

    numbers = []
    for cap in find_captions(xml, labels=(label,)):
        if prefix and not cap.number.startswith(prefix):
            continue
        digits = cap.number[len(prefix):]
        if digits.isdigit():
            numbers.append(int(digits))
    shifted = {n + by if n >= frm else n for n in numbers}
    if len(shifted) < len(set(numbers)):
        raise AnchorError(
            f"shift: captions {sorted(set(numbers))} would collide at "
            f"{sorted(shifted)} - remove or renumber the caption in the "
            f"way first")


def shift_parts(parts: Parts, label: str, *, frm: int, by: int = 1,
                prefix: str = "") -> ShiftReport:
    """:func:`shift` across every text-bearing part, in place.

    What :func:`remap_parts` is to :func:`remap`, and for the same
    reason: a mention lives wherever prose does. The captions are read
    from the body, which is where the collision check needs them, and
    every refusal is made before any part is written.
    """
    _check_shift(parts[DOCUMENT].decode("utf-8"), label, frm, by, prefix)
    total = ShiftReport()
    for name, xml in text_parts(parts):
        new_xml, rep = _apply(xml, label, prefix,
                              lambda n: n + by if n >= frm else n)
        parts[name] = new_xml.encode("utf-8")
        total.mentions += rep.mentions
        total.bookmarks += rep.bookmarks
        total.anchors += rep.anchors
        total.fields += rep.fields
        total.flagged += rep.flagged
    return total


def _apply(xml: str, label: str, prefix: str,
           remap_fn: Callable[[int], int]) -> tuple[str, ShiftReport]:
    """The one pass both `shift` and `remap` run: mentions, then names."""
    report = ShiftReport()
    mention = _mention_re(label, prefix)
    flag = _flag_re(label, prefix)
    count = _count_re(label, prefix)
    out = []
    for p in paragraphs(xml):
        text = _mention_text(p.group(0))
        if any(not count.match(text, m.start()) for m in flag.finditer(text)):
            report.flagged.append(" ".join(text.split())[:80])
        if not mention.search(text):
            continue
        new_para, n = _shift_in_para(p.group(0), mention, remap_fn,
                                     count=count)
        if n:
            report.mentions += n
            out.append((p.start(), p.end(), new_para))

    for start, end, new_para in reversed(out):
        xml = xml[:start] + new_para + xml[end:]

    xml, names, anchors, refs = _shift_names(xml, label, prefix, remap_fn)
    report.bookmarks, report.anchors, report.fields = names, anchors, refs
    return xml, report


def numbers_in_order(xml: str, label: str, *,
                     prefix: str = "") -> list[int]:
    """The caption numbers of `label`, in DOCUMENT ORDER."""
    out = []
    for cap in find_captions(xml, labels=(label,)):
        if prefix and not cap.number.startswith(prefix):
            continue
        digits = cap.number[len(prefix):]
        if digits.isdigit():
            out.append(int(digits))
    return out


def audit(xml: str, label: str, *, prefix: str = "") -> list[str]:
    """Problems with `label`'s numbering — empty list means it is sound.

    THE CHECK THAT CATCHES A REORDER. Numbering a new exhibit "one past
    the highest so far" keeps numbers UNIQUE, which is what a build
    normally asserts, and says nothing about whether they still run in
    reading order. DSI numbered two new tables 11 and 12 into §6.2 while
    §6.3 already held 9 and 10, so the captions read
    1..8, 11, 12, 9, 10 — every number unique, every cross-reference
    resolving, and the sequence backwards where the sections meet. A
    reader meets Table 11 before Table 9.

    Reports three things: numbers out of document order, gaps and
    duplicates, and mentions of a number no caption defines.
    """
    problems = []
    nums = numbers_in_order(xml, label, prefix=prefix)
    if nums != sorted(nums):
        problems.append(
            f"{label}: captions are not in document order: {nums}")
    if sorted(nums) != list(range(1, len(nums) + 1)):
        problems.append(
            f"{label}: numbering is not 1..{len(nums)}: {sorted(nums)}")
    defined = set(nums)
    mention = _mention_re(label, prefix)
    seen: set[int] = set()
    for p in paragraphs(xml):
        for m in mention.finditer(_mention_text(p.group(0))):
            seen.add(int(m.group(1)))
    for n in sorted(seen - defined):
        problems.append(
            f"{label}: the text mentions {n}, but no caption defines it")
    return problems


def remap_parts(parts: Parts, label: str, mapping: dict[int, int],
                *, prefix: str = "") -> ShiftReport:
    """:func:`remap` across every text-bearing part, in place.

    A mention lives wherever prose does — DSI's footnote 7 went on saying
    «в таблице 9» after the table it names had become 11, and nothing dangled
    because 9 still existed elsewhere. Captions are read from the body (the
    collision check needs them) and the rewrite reaches the footnotes and
    endnotes too.
    """
    if not mapping:
        raise AnchorError("remap: empty mapping")
    doc = parts[DOCUMENT].decode("utf-8")
    # ONE check, against the BODY, whichever part is being rewritten:
    # captions live there and a footnote holds mentions only. This used
    # to be a branch — `remap` for the body, `_check_permutation` plus
    # `_apply` for everything else — and `remap` IS those two calls, so
    # the two arms differed only in which XML the check read. For the
    # body they were the same string; for a footnote the check was
    # vacuous either way, because a footnote has no captions in it.
    # Eight mutants lived in that condition on 2026-08-17 because
    # swapping the arms changed nothing (found the same way as
    # `label_extent`'s dead walk and `_entry_keys`' lead token).
    _check_permutation(mapping, doc, label, prefix)
    total = ShiftReport()
    for name, xml in text_parts(parts):
        new_xml, rep = _apply(xml, label, prefix,
                              lambda n: mapping.get(n, n))
        parts[name] = new_xml.encode("utf-8")
        total.mentions += rep.mentions
        total.bookmarks += rep.bookmarks
        total.anchors += rep.anchors
        total.fields += rep.fields
        total.flagged += rep.flagged
    return total


def audit_parts(parts: Parts, label: str, *,
                prefix: str = "") -> list[str]:
    """:func:`audit` with mentions read from every text-bearing part."""
    doc = parts[DOCUMENT].decode("utf-8")
    problems = audit(doc, label, prefix=prefix)
    defined = set(numbers_in_order(doc, label, prefix=prefix))
    mention = _mention_re(label, prefix)
    for name, xml in text_parts(parts):
        if name == DOCUMENT:
            continue
        seen = set()
        for p in paragraphs(xml):
            for m in mention.finditer(_mention_text(p.group(0))):
                seen.add(int(m.group(1)))
        for n in sorted(seen - defined):
            problems.append(
                f"{label}: {name} mentions {n}, but no caption defines it")
    return problems


def _check_permutation(mapping: dict[int, int], doc: str, label: str,
                       prefix: str) -> None:
    if len(set(mapping.values())) != len(mapping):
        raise AnchorError(f"remap: {mapping} sends two numbers to one")
    nums = set(numbers_in_order(doc, label, prefix=prefix))
    if len({mapping.get(n, n) for n in nums}) != len(nums):
        raise AnchorError(f"remap: {sorted(nums)} under {mapping} collides")


def remap(xml: str, label: str, mapping: dict[int, int], *,
          prefix: str = "") -> tuple[str, ShiftReport]:
    """Renumber by an arbitrary MAPPING — captions, mentions, bookmarks,
    anchors and REF fields together.

    :func:`shift` moves a tail and cannot express a swap, which is what a
    reorder needs: putting DSI's §6.2 tables before §6.3's meant
    9→11, 10→12, 11→9, 12→10 at once. Doing that as two shifts is not
    possible and doing it as sequential replacements double-renumbers
    whatever the first pass already touched.

    Atomic by construction, and for the same reason `shift` is: every
    replacement is computed from the ORIGINAL number in a single pass, so
    a permutation needs no temporary numbers.

    The mapping must be a permutation of the numbers it touches —
    otherwise two captions would end up sharing a number, which is the
    failure this function exists to repair.
    """
    if not mapping:
        raise AnchorError("remap: empty mapping")
    _check_permutation(mapping, xml, label, prefix)
    return _apply(xml, label, prefix, lambda n: mapping.get(n, n))


# ------------------------------------------------- footnote ids ----------
#
# A different namespace with the same problem, and nothing addressed it.
# A footnote's DISPLAYED number comes from where its reference sits, so
# Word does not care what the `w:id` is and neither does any gate here:
# restore a note the author deleted and it takes the next FREE id while
# its reference sits fifteenth, and the paper still reads correctly.
#
# What cares is anything that ADDRESSES a footnote by id. LI7's
# acceptance suite does, re-keyed to baseline numbering, so an id out of
# reference order silently shifted what `acc_fn["16"]` returned and two
# criteria began failing on footnotes nobody had touched (2026-08-15).
# The content was never wrong; the index into it was. Restoring the
# invariant is the fix rather than loosening the test: ids following
# reference order is what every other note in that manuscript does, what
# its submitted baseline does, and what Word produces unaided.

_FN_REF_RE = re.compile(r'(<w:footnoteReference\b[^>]*?w:id=")(-?\d+)(")')
_FN_NOTE_RE = re.compile(r'(<w:footnote\b[^>]*?w:id=")(-?\d+)(")')
# A whole note element, the EMPTY `<w:footnote w:id="1"/>` included: it
# holds an id and a place in the order like any other. Read as an open
# tag it ran on to the next note's close, so the note after it was never
# counted as stored and moved only as the empty one's tail (2026-09-17).
_FN_EL_RE = re.compile(r'<w:footnote\b[^>]*?w:id="(-?\d+)"[^>]*?'
                       r"(?:(/)>|(?<!/)>.*?</w:footnote>)", re.DOTALL)
def _is_reserved(m: re.Match[str]) -> bool:
    """Word's separator and continuation notes, by TYPE as well as id.

    They have no reference, so they are never renumbered and never sorted
    into the sequence. This module had its own `{0, -1}` after
    `footnotes._reserved` learned that a `continuationNotice` takes id 1
    (Misconceptions, 2026-09-23); read as a real note, that one collided
    with the first renumbered note, and `footnotes()` refused 3 of 12
    corpus manuscripts with "did not settle" (writer oracle, 2026-11-15).
    """
    return _reserved_note(m.group(1), m.group(0))


def footnote_order(parts: Parts) -> tuple[list[int], list[int]]:
    """``(ids in REFERENCE order, ids as the notes part STORES them)``.

    The two disagreeing is the defect; both are returned because the
    report a reader wants names them side by side.
    """
    doc = parts.get(DOCUMENT, b"").decode("utf-8", "replace")
    notes = parts.get(FOOTNOTES, b"").decode("utf-8", "replace")
    referenced = [int(m.group(2)) for m in _FN_REF_RE.finditer(doc)]
    stored = [int(m.group(1)) for m in _FN_EL_RE.finditer(notes)
              if not _is_reserved(m)]
    return referenced, stored


def footnote_audit(parts: Parts) -> list[str]:
    """Where the footnote ids and the reference order disagree.

    The check that would have caught it, and cheap enough to run in any
    gate ladder: a note that exists with no reference, a reference with
    no note, and ids that do not ascend in reference order.
    """
    referenced, stored = footnote_order(parts)
    out: list[str] = []
    if not referenced and not stored:
        return out
    seen = set(referenced)
    out += [f"note {i} has no reference in the body"
            for i in stored if i not in seen]
    out += [f"reference to footnote {i}, which has no note"
            for i in referenced if i not in set(stored)]
    if referenced != sorted(referenced):
        at = next(n for n, (a, b) in enumerate(pairwise(referenced))
                  if b < a)
        out.append(
            f"footnote ids do not follow reference order: "
            f"{referenced[max(at - 1, 0):at + 3]} at reference {at + 1} of "
            f"{len(referenced)} — anything addressing a note BY ID is "
            f"reading the wrong one")
    return out


def footnotes(parts: Parts) -> dict[int, int]:
    """Renumber footnote ids into reference order. Returns what moved.

    Mutates `parts`: the references in ``document.xml``, the ids in
    ``footnotes.xml``, and the ORDER the note elements are stored in —
    Word does not require the last one, but a note stored out of
    sequence is what made this hard to see in the first place.

    Structural, and carries no revision: an id is not text, so this
    ships as a clean edit rather than through a redline.

    The remap goes through a PLACEHOLDER. A direct substitution collides
    — 19 -> 15 while 15 -> 16 shares the same id space — and the second
    pass would then rewrite what the first had already moved.
    """
    doc = parts.get(DOCUMENT, b"").decode("utf-8", "replace")
    notes = parts.get(FOOTNOTES, b"").decode("utf-8", "replace")
    referenced, stored = footnote_order(parts)
    if not referenced:
        return {}
    missing = sorted(set(referenced) - set(stored))
    if missing:
        raise AnchorError(
            f"footnotes: reference(s) to {missing}, which no note defines "
            f"— renumbering would point them somewhere else again")
    # One note, one reference: a note referenced twice (both ends of a
    # tracked move keep the reference) has no single place in the order,
    # and counting it twice leaves a gap in the ids.
    doubled = sorted({i for i in referenced if referenced.count(i) > 1})
    if doubled:
        raise AnchorError(
            f"footnotes: note(s) {doubled} are referenced more than once, "
            f"so they have no one place in the reference order — settle "
            f"the tracked move, or remove the extra reference")
    # The first id the separators leave free: 1 when they are -1 and 0,
    # as Word usually numbers them, 2 behind a continuationNotice at 1.
    first = 1 + max([0] + [int(m.group(1)) for m in _FN_EL_RE.finditer(notes)
                           if _is_reserved(m)])
    mapping = {old: new for new, old in enumerate(referenced, start=first)}
    moved = {old: new for old, new in mapping.items() if old != new}
    if not moved:
        return {}
    # A note nobody references is the ordinary way this fails, and it is
    # not a fault in the renumbering: the spare note keeps an id the
    # pass may want, and two notes on one id is worse than a refusal.
    # Asked BEFORE anything is rewritten, and of the ids as they stand:
    # asked afterwards, a spare note whose id the pass had just handed
    # to another was hidden by the collision, the refusal read "did not
    # settle", and `parts` was left holding two notes on one id (review,
    # 2026-12-20).
    spare = sorted(set(stored) - set(referenced))
    if spare:
        raise AnchorError(
            f"footnotes: note(s) {spare} have no reference in the body, "
            f"so renumbering the rest would leave them holding ids it "
            f"needs — delete them, or add the references. "
            f"`footnote_audit` lists them.")

    def remap_ids(xml: str, pattern: re.Pattern[str]) -> str:
        xml = pattern.sub(
            lambda m: (m.group(1) + f"@{mapping[int(m.group(2))]}@"
                       + m.group(3)) if int(m.group(2)) in mapping
            else m.group(0), xml)
        return re.sub(r'"@(-?\d+)@"', r'"\1"', xml)

    doc = remap_ids(doc, _FN_REF_RE)
    notes = remap_ids(notes, _FN_NOTE_RE)

    elements = list(_FN_EL_RE.finditer(notes))
    if elements:
        reserved = [m.group(0) for m in elements if _is_reserved(m)]
        real = sorted((m for m in elements if not _is_reserved(m)),
                      key=lambda m: int(m.group(1)))
        head = notes[:elements[0].start()]
        tail = notes[elements[-1].end():]
        notes = (head + "".join(reserved)
                 + "".join(m.group(0) for m in real) + tail)

    # The backstop reads the RESULT before `parts` holds it: a refusal
    # leaves the package as it was handed in.
    done = {DOCUMENT: doc.encode("utf-8"), FOOTNOTES: notes.encode("utf-8")}
    after, stored_after = footnote_order(done)
    if after != sorted(after) or stored_after != after:
        raise AnchorError(
            f"footnotes: renumbering did not settle — references "
            f"{after}, notes {stored_after}")
    parts.update(done)
    return moved
