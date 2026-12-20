r"""Bidirectional Figure/Table cross-references.

Every figure and table mentioned in the text should be clickable, and the
object should link back to where it was discussed. That needs a bookmark
at each end and a hyperlink in each direction:

===============  ==========================================  ==============
where            bookmark                                    links to
===============  ==========================================  ==============
in-text mention  ``Table1txt``  (object name + ``txt``)       ``Table1``
the caption      ``Table1``     (the object name)             ``Table1txt``
===============  ==========================================  ==============

So "as shown in Table 1" becomes a link to the table, and the table's
"Table 1." caption label becomes a link back to that sentence.

Only the FIRST mention is linked. Bookmark names are unique within a
document, so `Table1txt` can only mark one place; the first mention is
where a reader wants to jump back to anyway.

Four rules here are not obvious, and each one came from a document that
broke without it:

* **"Figure 1" must not match "Figure 10".** The mention pattern ends
  with a negative lookahead on another digit.
* **A caption is a label, a number, AND a separator** ("Figure 7." or
  "Таблица 2:"). Merely starting with "Figure" is not enough — an
  ordinary sentence does too, and counting those found 18 figures in a
  14-figure paper.
* **Caption paragraphs are skipped when hunting the first mention**, or
  every object links to itself.
* **Splitting a run keeps its original properties.** The label becomes
  its own run and the text around it keeps the formatting it had;
  rebuilding the run from scratch silently drops italics and language
  tags.

Word bookmark names admit only letters, digits and underscore, so a
number like "3.2" becomes ``Table3_2``. Everything is idempotent: a
document already linked is left alone, which is what makes this safe to
run on every build.
"""
from __future__ import annotations

import html
import re
from bisect import bisect_right
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from typing import NamedTuple

from ._xml import (
    BOOKMARK_ID_RE,
    HYPERLINK_ANY_RE,
    HYPERLINK_OPEN_RE,
    INSTR_RE,
    PARA_RE,
    RUN_RE,
    T_RE,
    WT_RE,
    field_anchors,
    field_spans,
    hoist_links_out_of_tracked,
    live_properties,
    own_properties,
    printed_text,
    run_open_before,
    visible_text,
)
from .citations import delete_bookmark, next_bookmark_id, wrap_link_in_bookmark
from .errors import AnchorError, ConversionGap

# The caption DEFINITION lives in `find`, one layer down, because
# `_table_core` and `placement` classify by it too and both are this
# module's siblings — a sibling import is the edge the layering gate
# refuses, and a second spelling of the regex is the drift this file's
# own docstring records having had three times. Re-exported here: every
# caller spells it `crossrefs.caption_re`. The MENTION grammar followed
# it there on 2026-09-11 (`exhibits` anchors by it, a layer below), and
# `LABEL_FORMS` / `NUMBER_END` are re-exported the same way.
from .find import (
    DEFAULT_LABELS,
    LABEL_FORMS,
    NUMBER_END,
    caption_re,
    continuation_re,
    mention_re,
)

__all__ = [
    "DEFAULT_LABELS",
    "LABEL_FORMS",
    "NUMBER_END",
    "AnchorError",
    "Caption",
    "ConversionGap",
    "LinkReport",
    "anchor_names",
    "audit",
    "caption_bookmarks",
    "caption_re",
    "field_targets",
    "fieldless",
    "find_captions",
    "house_link_colour",
    "link",
    "link_more",
    "link_notes",
    "reaching",
    "unlink",
]

_SUFFIX = "txt"
_BOOKMARK_RE = BOOKMARK_ID_RE          # the shared definition
# and so is this one. It carried a comment pointing AT the twin in _xml
# rather than using it — an acknowledged duplicate is still a duplicate,
# and the ghost guard is exactly the kind of detail that gets fixed in
# one copy.
_HYPERLINK_RE = HYPERLINK_ANY_RE
# The shared definition again, and the guard is why: a self-closing
# `<w:hyperlink w:anchor="…"/>` is the shell Word leaves of a link it
# emptied. Nothing on the page shows it and nothing clicks it, so it
# neither reaches a bookmark nor mentions an exhibit; read as a link it
# did both (18 anchors in 18 of 2,954 corpus packages are reached by
# nothing else, 2026-09-17).
_LINK_OPEN_RE = HYPERLINK_OPEN_RE
# `(?<!/)>`: the pre-fix PARA_RE spelling, which reads a self-closing
# `<w:p/>` as an open tag — 32 of 899 manuscripts carry one. Latent
# here, since the one caller is only ever handed a caption paragraph and
# a caption has text; fixed anyway, because "latent" is a claim about
# today's callers.
_P_OPEN_RE = re.compile(r"<w:p\b[^>]*(?<!/)>")
# a bookmark name Word will accept: letters, digits, underscore
_UNSAFE_RE = re.compile(r"[^0-9A-Za-z_]")


def anchor_names(label: str, number: str) -> tuple[str, str]:
    """``("Table", "1")`` -> ``("Table1", "Table1txt")``.

    The first is the bookmark on the object's caption, the second the
    bookmark on the in-text mention.
    """
    name = f"{label}{_UNSAFE_RE.sub('_', number)}"
    return name, name + _SUFFIX


@dataclass(frozen=True)
class Caption:
    """A caption paragraph: what it labels, and where it sits."""

    label: str                  # "Figure" / "Table"
    number: str                 # "1", "A2", "3.2"
    text: str                   # the caption's visible text
    start: int                  # span of the <w:p> within the part
    end: int

    @property
    def name(self) -> str:
        """The bookmark on this caption — ``Table1``."""
        return anchor_names(self.label, self.number)[0]

    @property
    def mention_name(self) -> str:
        """The bookmark on the in-text mention — ``Table1txt``."""
        return anchor_names(self.label, self.number)[1]

    @property
    def prefix(self) -> str:
        """The label as it reads in the caption — ``Table 1``."""
        return f"{self.label} {self.number}"


@dataclass
class LinkReport:
    """What :func:`link` did, per object."""

    linked: list[str] = field(default_factory=list)
    already_linked: list[str] = field(default_factory=list)
    no_mention: list[str] = field(default_factory=list)
    no_caption: list[str] = field(default_factory=list)
    #: Anchors already reached by a HYPERLINK FIELD. link() cannot see
    #: those, so it treats the object as unlinked and adds an element
    #: link on top — two schemes over one caption. Reported rather than
    #: raised: linking the REST of the document is still worth doing.
    field_form: list[str] = field(default_factory=list)
    #: Objects whose forward link SURVIVED while the `<key>txt` bookmark
    #: under it did not — the state an author round produces, since Word
    #: rewrites a paragraph and takes the bookmark with it. Rebuilding
    #: that bookmark where the surviving link sits is a repair and not a
    #: second link, so it is counted apart from `linked`: nothing new
    #: points anywhere, something that already pointed somewhere can be
    #: followed back again. When the caption had no back-link either, the
    #: repair writes that one too, and the object is in `linked` as well:
    #: that link IS new.
    repaired: list[str] = field(default_factory=list)
    notes: dict[str, str] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        """True when every caption found a mention to pair with."""
        return not self.no_mention and not self.no_caption

    def format(self) -> str:
        lines = [(f"linked {len(self.linked)}, already linked "
                  f"{len(self.already_linked)}")]
        if self.repaired:
            lines.append(f"  half-linked, bookmark rebuilt under the "
                         f"surviving link: {', '.join(self.repaired)}")
        if self.no_mention:
            lines.append(f"  no in-text mention: {', '.join(self.no_mention)}")
        if self.no_caption:
            lines.append(f"  mentioned but no caption: "
                         f"{', '.join(self.no_caption)}")
        if self.field_form:
            lines.append(f"  ALREADY LINKED BY A WORD FIELD, which link() "
                         f"cannot see — check for a doubled link: "
                         f"{', '.join(self.field_form)}")
        for name, note in sorted(self.notes.items()):
            lines.append(f"  {name}: {note}")
        return "\n".join(lines)


@lru_cache(maxsize=256)
def _named_bookmark(name: str) -> re.Pattern[str]:
    """``<w:bookmarkStart ... w:name="NAME">`` — the element, not the text.

    Attribute order is not meaningful, so w:name may precede w:id.
    """
    return re.compile(rf'<w:bookmarkStart\b[^>]*w:name="{re.escape(name)}"')


def _next_bookmark_id(xml: str, others: Sequence[str] = ()) -> int:
    """The next free bookmark id ACROSS the package.

    Bookmark ids must be unique document-wide, not part-wide: a figure
    bookmark minted from the body alone can collide with one already
    living in footnotes.xml, and Word pairs start/end by id.
    :mod:`docxkit.citations` has always passed every part here; this
    module used to pass only the body.
    """
    return next_bookmark_id(xml, *others)


def find_captions(xml: str, *,
                  labels: tuple[str, ...] = DEFAULT_LABELS) -> list[Caption]:
    """Every caption paragraph, in document order.

    Cached: audit() runs on top of this and callers ask for both in the
    same breath, which re-walked every paragraph of the document.
    Caption is frozen, so sharing instances is safe; the public list is
    a copy so a caller mutating it cannot poison the cache.
    """
    return list(_find_captions(xml, labels))


#: The run children a caption's separator may be followed by instead of
#: a space, and what `_find_captions` reads them as.
_AS_WHITESPACE = {"tab": "\t", "br": "\n", "cr": "\n"}
_BREAKING_CHILD_RE = re.compile(r"<w:(?:tab|br|cr)\b")


@lru_cache(maxsize=8)
def _find_captions(xml: str,
                   labels: tuple[str, ...]) -> tuple[Caption, ...]:
    pattern = caption_re(labels)
    out = []
    for p in PARA_RE.finditer(xml):
        text = visible_text(p.group(0)).strip()
        m = pattern.match(text)
        if m is None and _BREAKING_CHILD_RE.search(p.group(0)):
            # `Table 1.<tab>Means`: a tab or a line break after the
            # separator is the whitespace `caption_re` asks for, and
            # `visible_text` reads it as nothing. `exhibits.text_of` has
            # read it since that module was written; this reader had
            # not, so the two disagreed about which captions a paper
            # has, and `renumber` counted without this one (review,
            # 2026-12-20). Only the MATCH is read this way — `text`
            # stays the reading every offset is written against.
            m = pattern.match(
                printed_text(p.group(0), printing=_AS_WHITESPACE).strip())
        if m is not None:
            out.append(Caption(label=m.group(1), number=m.group(2),
                               text=text, start=p.start(), end=p.end()))
    return tuple(out)


_RSTYLE_RE = re.compile(r"<w:rStyle [^>]*/>")
_HYPERLINK_STYLE = '<w:rStyle w:val="Hyperlink"/>'


def _with_hyperlink_style(rpr: str) -> str:
    """Run properties with the Hyperlink character style added.

    Idempotent, and never leaves TWO rStyle children: the schema allows
    one, and a run can arrive already styled. :func:`unlink_by_anchor`
    deliberately leaves run properties alone when it unwraps a link
    ("stripping a legacy link's explicit colouring is a formatting
    decision, not a linking one"), so a wipe-and-rebuild round hands
    every former link run straight back here still carrying its
    Hyperlink style. Prepending unconditionally built an rPr Word's
    schema rejects — 24 of them on Parental Style's R2 pass, and
    nothing but a lint run would have said so.
    """
    if not rpr:
        return f"<w:rPr>{_HYPERLINK_STYLE}</w:rPr>"
    if rpr.endswith("/>"):
        # `<w:rPr/>` is real Word output, and a pattern written for the
        # paired form calls it absent — the fourth instance of that shape
        # in this package (`set_run_text`, `package.set_core_property`,
        # `lint`'s check 7c). Handed back unchanged, the run becomes a
        # link wearing no Hyperlink style, which reads as plain text.
        return f"{rpr[:-2]}>{_HYPERLINK_STYLE}</w:rPr>"
    open_end = rpr.index(">") + 1
    close_at = rpr.rindex("</w:rPr>")
    inner = rpr[open_end:close_at]
    # The LIVE properties only. `w:rPrChange` holds a snapshot of the
    # formatting a tracked change replaced, and it is a `w:rPr` inside a
    # `w:rPr`: a run whose only `w:rStyle` sits in there had the
    # Hyperlink style written into the historical record while the
    # properties the page shows got none — the defect `_run_italic` and
    # `_run_vert_align` each learned separately.
    hits = list(_RSTYLE_RE.finditer(live_properties(inner)))
    if hits:
        # a run becoming a hyperlink carries the Hyperlink style; any
        # other character style already on it is replaced, never doubled
        for m in reversed(hits[1:]):
            inner = inner[:m.start()] + inner[m.end():]
        inner = (inner[:hits[0].start()] + _HYPERLINK_STYLE
                 + inner[hits[0].end():])
    else:
        inner = _HYPERLINK_STYLE + inner       # w:rStyle opens EG_RPrBase
    return rpr[:open_end] + inner + rpr[close_at:]


_COLOR_RE = re.compile(r"<w:color\b[^>]*/>")
_ANCHOR_ATTR_RE = re.compile(r'\s*w:anchor="([^"]*)"')
_FIELD_ANCHOR_RE = re.compile(r'HYPERLINK\s+\\l\s+"([^"]+)"')
_SEPARATE_RE = re.compile(r'w:fldCharType="separate"')
#: what follows `w:color` in EG_RPrBase: a colour goes before the first
#: of these a run states, or last
_AFTER_COLOR = ("spacing", "w", "kern", "position", "sz", "szCs",
                "highlight", "u", "effect", "bdr", "shd", "fitText",
                "vertAlign", "rtl", "cs", "em", "lang", "eastAsianLayout",
                "specVanish", "oMath", "rPrChange")
_AFTER_COLOR_RE = re.compile(rf"<w:(?:{'|'.join(_AFTER_COLOR)})\b")


def _run_colour(run: str) -> str:
    """The `w:color` element a run states in its live properties, or ""."""
    own = own_properties(run, "rPr")
    if own is None:
        return ""
    m = _COLOR_RE.search(live_properties(own[2]))
    return m.group(0) if m else ""


def _first_text_run(xml: str) -> str | None:
    return next((r.group(0) for r in RUN_RE.finditer(xml)
                 if WT_RE.search(r.group(0))), None)


def house_link_colour(xml: str, names: Iterable[str]) -> str | None:
    """The colour the part's links to `names` are set in, by majority.

    ``"<w:color …/>"`` when more than half of them state that colour,
    ``""`` when more than half state none (the Hyperlink style's own),
    ``None`` when there are no such links or no majority. Both link forms
    are read, the element and the ``HYPERLINK \\l`` field."""
    wanted = set(names)
    seen: list[str] = []
    for hm in _HYPERLINK_RE.finditer(xml):
        anchor = _ANCHOR_ATTR_RE.search(hm.group(0)[:hm.group(0).find(">")])
        run = _first_text_run(hm.group(0))
        if anchor and anchor.group(1) in wanted and run is not None:
            seen.append(_run_colour(run))
    for _start, _end, body in field_spans(xml):
        target = _FIELD_ANCHOR_RE.search(" ".join(INSTR_RE.findall(body)))
        sep = _SEPARATE_RE.search(body)
        if target is None or sep is None or target.group(1) not in wanted:
            continue
        run = _first_text_run(body[sep.end():])
        if run is not None:
            seen.append(_run_colour(run))
    if not seen:
        return None
    colour, n = Counter(seen).most_common(1)[0]
    return colour if 2 * n > len(seen) else None


def _set_colour(run: str, colour: str) -> str:
    """`run` with its live colour replaced by `colour` ("" removes it)."""
    own = own_properties(run, "rPr")
    if own is None:
        return (run if not colour else
                run.replace(">", f"><w:rPr>{colour}</w:rPr>", 1))
    start, end, inner = own
    live = live_properties(inner)
    rest = inner[len(live):]
    live = _COLOR_RE.sub("", live)
    if colour:
        at = _AFTER_COLOR_RE.search(live)
        cut = at.start() if at else len(live)
        live = live[:cut] + colour + live[cut:]
    old = run[start:end]
    if old.endswith("/>"):
        new = f"<w:rPr>{live}{rest}</w:rPr>" if live or rest else ""
    else:
        new = old[:old.index(">") + 1] + live + rest + "</w:rPr>"
    return run[:start] + new + run[end:]


def _dress_new_links(before: str, after: str, names: Iterable[str]) -> str:
    """Set each link to `names` that `after` has and `before` did not in
    the colour the part's existing links to them are set in.

    A rebuilt link took its run properties from the run it split, so a
    paragraph whose colour Word had dropped gave a link in the style's
    blue among 34 black ones (Month_of_birth R44, 2026-11-30, backlog
    S4). Only NEW links are touched — a link the author already had keeps
    its bytes — and with no majority to follow nothing is."""
    wanted = set(names)
    colour = house_link_colour(before, wanted)
    if colour is None:
        return after

    def key(block: str) -> str:
        return _ANCHOR_ATTR_RE.sub("", block, count=1)

    new = (Counter(key(m.group(0)) for m in _HYPERLINK_RE.finditer(after))
           - Counter(key(m.group(0)) for m in _HYPERLINK_RE.finditer(before)))
    if not new:
        return after
    for hm in reversed(list(_HYPERLINK_RE.finditer(after))):
        block = hm.group(0)
        anchor = _ANCHOR_ATTR_RE.search(block[:block.find(">")])
        if (anchor is None or anchor.group(1) not in wanted
                or new[key(block)] <= 0):
            continue
        new[key(block)] -= 1
        dressed = RUN_RE.sub(lambda r: (_set_colour(r.group(0), colour)
                                        if WT_RE.search(r.group(0))
                                        else r.group(0)), block)
        after = after[:hm.start()] + dressed + after[hm.end():]
    return after


class _RunParts(NamedTuple):
    """One run, cut around the ``w:t`` a label was found in."""

    open_tag: str
    rpr: str
    pre: str            # children between the properties and that w:t
    post: str           # children between that w:t and </w:r>


def _run_parts(run_xml: str, t_start: int, t_end: int) -> _RunParts:
    """Split a run so that NOTHING in it is lost when it is rebuilt.

    A ``w:r`` is not "properties plus one ``w:t``". It may hold several
    text nodes — Word splits them at rsid boundaries — and alongside
    them a ``w:br``, a ``w:tab``, a ``w:drawing``, a ``w:footnoteReference``
    or a rendered page break. Rebuilding the run from its open tag, its
    properties and the ONE matched ``w:t`` silently drops every one of
    those: a caption stored as ``<w:t>Table 1. </w:t><w:t>Results</w:t>``
    came back reading "Table 1." with the title gone, and no text-level
    check would show it because the linker is not supposed to change
    text at all.

    `pre` rides with the first fragment emitted and `post` with the
    last, so the run's children keep their order and their count.
    """
    open_tag = run_xml[: run_xml.index(">") + 1]
    rpr_m = own_properties(run_xml, "rPr")
    rpr = run_xml[rpr_m[0]:rpr_m[1]] if rpr_m else ""
    body_from = rpr_m[1] if rpr_m else len(open_tag)
    close = run_xml.rfind("</w:r>")
    body_to = close if close != -1 else len(run_xml)
    return _RunParts(open_tag=open_tag, rpr=rpr,
                     pre=run_xml[body_from:t_start],
                     post=run_xml[t_end:body_to])


def _split_run_at(run_xml: str, content: str, m: re.Match[str], *,
                  t_span: tuple[int, int], anchor: str,
                  bookmark_name: str, bid: int, mark: bool = True) -> str:
    """Rewrite one run so the matched label is a bookmarked hyperlink.

    The text before and after the label keeps the run's own open tag and
    properties; only the label itself gains the Hyperlink character
    style. Rebuilding the surrounding text as a bare run instead is how
    italics and language tags get dropped.
    """
    cut = _run_parts(run_xml, *t_span)
    link_rpr = _with_hyperlink_style(cut.rpr)

    # NB: `content` is the RAW text of a w:t — already XML-escaped,
    # because it was read straight out of the document. Escaping it again
    # turns a caption reading "Income & wealth" into one reading
    # "Income &amp; wealth" ON THE PAGE. Found by the property suite.
    before, label, after = (content[:m.start()], content[m.start():m.end()],
                            content[m.end():])
    parts = []
    head = cut.pre                      # attaches to whatever comes first
    if before:
        parts.append(f'{cut.open_tag}{cut.rpr}{head}'
                     f'<w:t xml:space="preserve">{before}</w:t></w:r>')
        head = ""
    parts.append(
        (f'<w:bookmarkStart w:id="{bid}" w:name="{bookmark_name}"/>'
         if mark else "")
        + f'<w:hyperlink w:anchor="{anchor}">{cut.open_tag}{link_rpr}{head}'
        f'<w:t xml:space="preserve">{label}</w:t></w:r></w:hyperlink>'
        + (f'<w:bookmarkEnd w:id="{bid}"/>' if mark else ""))
    tail = (f'<w:t xml:space="preserve">{after}</w:t>' if after else "")
    if tail or cut.post:
        parts.append(f"{cut.open_tag}{cut.rpr}{tail}{cut.post}</w:r>")
    return "".join(parts)


def _link_mention(para_xml: str, cap: Caption, bid: int,
                  own_anchors: frozenset[str] = frozenset(),
                  *, mark: bool = True) -> tuple[str, str]:
    """Bookmark and hyperlink the label inside one paragraph.

    Returns (new_paragraph, what_happened).

    `mark=False` writes the LINK and not the bookmark, for the repair of
    a mention whose link Word ate: the ``<key>txt`` marker survived
    (Word keeps bookmarks and drops run-level hyperlinks), and a second
    one under the same name is a duplicate no gate would enjoy.
    """
    pattern = mention_re(cap.label, cap.number)
    anchor, name = cap.name, cap.mention_name

    # The label may already be a hyperlink — a manual cross-reference, or
    # an earlier tool using a different naming scheme.
    for hm in _HYPERLINK_RE.finditer(para_xml):
        if not pattern.search("".join(T_RE.findall(hm.group(0)))):
            continue
        block = hm.group(0)
        existing = re.search(r'w:anchor="([^"]+)"', block)
        mode = "wrapped an existing hyperlink"
        if existing is not None and existing.group(1) != anchor:
            old = existing.group(1)
            if old in own_anchors:
                # A bookmark under a different name on THIS object's own
                # caption — AFI's `fig4_caption`, say. Same destination,
                # so point it at the conventional name.
                block = block.replace(f'w:anchor="{old}"',
                                      f'w:anchor="{anchor}"', 1)
                mode = f"retargeted legacy anchor {old!r}"
            else:
                # Points at something else entirely. AFI's "Figure 9.a"
                # deliberately links to Figure 7's caption; overwriting
                # that would silently break the author's cross-reference.
                mode = f"kept the author's own anchor {old!r}"
        open_mark = (f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
                     if mark else "")
        close_mark = f'<w:bookmarkEnd w:id="{bid}"/>' if mark else ""
        return (para_xml[:hm.start()] + open_mark + block + close_mark
                + para_xml[hm.end():]), mode

    # Plain text: find the <w:t> holding the label and split its run.
    for tm in WT_RE.finditer(para_xml):
        m = pattern.search(tm.group(1))
        if m is None:
            continue
        # The run's open tag in any spelling (`_xml.RUN_OPEN_RE`): found as
        # the last `<w:r>` or `<w:r ` before the text, a run whose name a
        # tab or a newline ended was no run at all (2026-09-17).
        r_open = run_open_before(para_xml, tm.start())
        if r_open < 0:
            continue
        r_close = para_xml.find("</w:r>", tm.end()) + len("</w:r>")
        run = para_xml[r_open:r_close]
        return (para_xml[:r_open]
                + _split_run_at(run, tm.group(1), m,
                                t_span=(tm.start() - r_open,
                                        tm.end() - r_open),
                                anchor=anchor, bookmark_name=name, bid=bid,
                                mark=mark)
                + para_xml[r_close:]), "linked"
    return _link_split_mention(para_xml, pattern, anchor, name, bid,
                               mark=mark)


#: a placeholder anchor no document carries, so the link just written
#: can be found again without guessing which one it was
_PENDING = "docxkit-pending-mention"
#: any prefixed element tag: open, close or empty
_ANY_TAG_RE = re.compile(r"<(/?)([A-Za-z][\w.-]*:[\w.-]+)\b[^>]*?(/?)>")


def _open_elements(xml: str, stop: int) -> list[str] | None:
    """The elements still open at `stop`, outermost first; None if the
    markup before it does not nest."""
    stack: list[str] = []
    for m in _ANY_TAG_RE.finditer(xml, 0, stop):
        if m.group(3):
            continue
        if not m.group(1):
            stack.append(m.group(2))
        elif not stack or stack.pop() != m.group(2):
            return None
    return stack


def _safe_wrap(para_xml: str, at: int, end: int,
               anchor: str) -> tuple[str, int, int] | None:
    """`para_xml` with the visible span ``[at, end)`` linked to `anchor`,
    and where the link sits — or None when the link would not be a
    well-formed child of the paragraph itself.

    `wrap_visible_span` slices between the first and last run it covers,
    and a span that starts or ends inside a container — a tracked
    `w:ins`/`w:del` (a co-author renumbering "Table [del 2][ins 3]"), a
    `w:fldSimple`, a `w:smartTag`, a run-level `w:sdt` — came back as
    malformed XML that `link` reported as linked and `write_docx` then
    refused, losing every link in the write (review, 2026-11-09). Such a
    span is left alone: reported, as it was before the fallback existed.

    Every run in the link wears the Hyperlink character style, replacing
    any other: `wrap_visible_span` keeps a style a run already has, so a
    split mention in Emphasis runs was linked looking like plain text.
    """
    from ._xml import matching_close
    from .citations import wrap_visible_span

    try:
        out = wrap_visible_span(para_xml, at, end, _PENDING)
    except AnchorError:
        return None
    open_tag = f'<w:hyperlink w:anchor="{_PENDING}">'
    lo = out.index(open_tag)
    hi = matching_close(out, lo + len(open_tag), "hyperlink")
    outside = _open_elements(out, lo)
    inside = _open_elements(out[lo:hi], hi - lo)
    if outside is None or len(outside) != 1 or inside != []:
        return None
    link = RUN_RE.sub(lambda r: _as_link_run(r.group(0)), out[lo:hi])
    link = link.replace(open_tag, f'<w:hyperlink w:anchor="{anchor}">', 1)
    out = out[:lo] + link + out[hi:]
    return out, lo, lo + len(link)


def _link_split_mention(para_xml: str, pattern: re.Pattern[str],
                        anchor: str, name: str, bid: int, *,
                        mark: bool) -> tuple[str, str]:
    """A mention Word stored across runs — ``T`` | ``able `` | ``3``, cut at
    rsid boundaries — linked through the visible-text span, as
    :func:`link_more` already does, and bookmarked around the result.

    ep3_sc_accepted, 2026-11-05: Table 3's only mention was that shape,
    and `link` reported it as no mention while `link_more` beside it
    could link it. Already-linked characters are masked, so a label that
    is already a link is never wrapped a second time.
    """
    from .citations import masked_visible_text

    m = pattern.search(masked_visible_text(para_xml))
    if m is None:
        return para_xml, "NOT-FOUND"
    wrapped = _safe_wrap(para_xml, m.start(), m.end(), anchor)
    if wrapped is None:
        return para_xml, "NOT-FOUND"
    out, at, end = wrapped
    link = out[at:end]
    if mark:
        link = (f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>' + link
                + f'<w:bookmarkEnd w:id="{bid}"/>')
    # "linked", not a caveat: a split mention linked is a mention linked,
    # and a paper that refuses any note (ep3_sc does) must not fail on it
    return out[:at] + link + out[end:], "linked"


def _find_mention(xml: str, cap: Caption,
                  captions: list[Caption]) -> re.Match[str] | None:
    """The first body paragraph mentioning this object, captions excluded.

    Without the exclusion an object links to its own caption, since the
    caption contains the label too.
    """
    pattern = mention_re(cap.label, cap.number)
    caption_spans = {(c.start, c.end) for c in captions}
    for p in PARA_RE.finditer(xml):
        if (p.start(), p.end()) in caption_spans:
            continue
        if pattern.search(visible_text(p.group(0))):
            return p
    return None


def _caption_bookmarks(xml: str, cap: Caption) -> frozenset[str]:
    """Names of bookmarks that already sit on this caption's paragraph.

    A link aimed at one of these reaches this object under an older
    name, so it can be retargeted safely. Resolving it by POSITION
    rather than by guessing at legacy naming schemes means this works
    for whatever convention the paper used before.

    The gap before the paragraph counts too: a zero-length bookmark
    often sits BETWEEN paragraphs, as a sibling of the caption rather
    than inside it, and navigating to it still lands on the caption.
    AFI's `fig4_caption` is placed exactly there.
    """
    prev_close = xml.rfind("</w:p>", 0, cap.start)
    gap_from = prev_close + len("</w:p>") if prev_close != -1 else 0
    scope = xml[gap_from:cap.end]
    return frozenset(
        re.findall(r'<w:bookmarkStart[^>]*w:name="([^"]+)"', scope))


def caption_bookmarks(xml: str, cap: Caption) -> frozenset[str]:
    """The bookmarks ON a caption, in either place Word writes one.

    A caption's bookmark has two spellings and one meaning: inside the
    paragraph, after its properties, or at body level in the gap just
    before it. Both put the reader at the head of the caption. **Which
    one a file holds is Word's choice, made again on every save**, by
    what the caption STARTS with — measured on a fresh pair, 2026-11-25:

    ==================  ==========================  ======================
    label               written inside              written at body level
    ==================  ==========================  ======================
    HYPERLINK field     saved at body level         saved at body level
    plain text          saved inside                saved inside
    ==================  ==========================  ======================

    So neither can be made canonical: a writer that puts it in one place
    is overruled the next time the author saves, and a checker that
    demands one place fails on the other after an ordinary round. That
    is what Month_of_birth met when the author's save of R24 moved three
    plain-label captions' bookmarks inside while the field-label ones
    stayed out, and why two of its checkers each learned both places
    (backlog S4, 2026-11-20). Ask here instead: ``cap.name in
    caption_bookmarks(xml, cap)``.

    `cap` from :func:`find_captions` on the same `xml`.
    """
    return _caption_bookmarks(xml, cap)


def _backlink_caption(para_xml: str, cap: Caption, bid: int, *,
                      marked: bool = False) -> str:
    """Bookmark the caption and make its label link back to the mention.

    The bookmark wraps the caption's content — it marks the title, so a
    forward link lands on the caption itself rather than on whatever
    blank line precedes it.

    `marked` says the caption already HAS its bookmark at body level, in
    the gap before the paragraph — where Word saves it when the label is
    a field (see :func:`caption_bookmarks`). The paragraph alone cannot
    see that, and wrapping it anyway wrote a second bookmark of the same
    name, of which Word keeps one.
    """
    anchor = cap.mention_name
    if f'w:anchor="{anchor}"' not in para_xml:
        # Split a break off the label's run FIRST: wrapping the label takes
        # its whole run into the link, break and all, and the bookmark then
        # has nowhere to start but ahead of it.
        para_xml, _ = _past_leading_breaks(
            para_xml, _content_start(para_xml, cap.name))
        para_xml = _wrap_label(para_xml, cap, anchor)
    if marked:
        return para_xml
    return _wrap_paragraph_in_bookmark(para_xml, cap.name, bid)


def _wrap_label(para_xml: str, cap: Caption, anchor: str) -> str:
    """Turn the caption's leading "Table 1" into a link to `anchor`."""
    # A caption often separates label from number with a non-breaking
    # space, which visible_text preserves, so match both forms.
    candidates = (cap.prefix, cap.prefix.replace(" ", "\u00a0"))
    for tm in WT_RE.finditer(para_xml):
        content = tm.group(1)
        label = next((cand for cand in candidates
                      if content.lstrip().startswith(cand)), None)
        if label is None:
            continue
        # same rule as _split_run_at: these are raw, already-escaped
        # slices of the source, so they are re-emitted verbatim
        lead = content[:len(content) - len(content.lstrip())]
        raw_label = content.lstrip()[:len(label)]
        rest = content.lstrip()[len(label):]

        r_open = run_open_before(para_xml, tm.start())   # see _link_mention
        if r_open < 0:
            continue
        r_close = para_xml.find("</w:r>", tm.end()) + len("</w:r>")
        run = para_xml[r_open:r_close]
        # everything in the run that is not the matched w:t — a rendered
        # page break, a second text node, a footnote reference — has to
        # survive the rewrite, in its own order
        cut = _run_parts(run, tm.start() - r_open, tm.end() - r_open)
        link_rpr = _with_hyperlink_style(cut.rpr)

        new = ""
        head = cut.pre                  # attaches to whatever comes first
        if lead:
            new += (f'{cut.open_tag}{cut.rpr}{head}'
                    f'<w:t xml:space="preserve">{lead}</w:t></w:r>')
            head = ""
        new += (f'<w:hyperlink w:anchor="{anchor}">'
                f'{cut.open_tag}{link_rpr}{head}'
                f'<w:t xml:space="preserve">{raw_label}</w:t></w:r>'
                "</w:hyperlink>")
        tail = f'<w:t xml:space="preserve">{rest}</w:t>' if rest else ""
        if tail or cut.post:
            new += f"{cut.open_tag}{cut.rpr}{tail}{cut.post}</w:r>"
        return para_xml[:r_open] + new + para_xml[r_close:]
    numbered = _wrap_numbered_label(para_xml, cap, anchor)
    if numbered is not None:
        return numbered
    split = _wrap_split_label(para_xml, cap, anchor)
    if split is not None:
        return split
    raise AnchorError(
        f"{cap.prefix}: caption label is split across runs and could not be "
        f"wrapped in a back-link ({visible_text(para_xml)[:60]!r})")


def _backlink_refusal(para_xml: str, cap: Caption) -> str | None:
    """Why the caption could not take its back-link, or None: the label
    is already a link home, or one of the wraps can make it one."""
    if f'w:anchor="{cap.mention_name}"' in para_xml:
        return None
    try:
        _wrap_label(para_xml, cap, cap.mention_name)
    except AnchorError as exc:
        return str(exc)
    return None


def _wrap_split_label(para_xml: str, cap: Caption,
                      anchor: str) -> str | None:
    """A caption label Word cut across runs (``Table`` | `` 3. Costs``),
    linked through its visible-text span when that is safe."""
    from .citations import masked_visible_text

    text = masked_visible_text(para_xml)
    lead = len(text) - len(text.lstrip())
    for label in (cap.prefix, cap.prefix.replace(" ", " ")):
        if text[lead:].startswith(label):
            wrapped = _safe_wrap(para_xml, lead, lead + len(label), anchor)
            return wrapped[0] if wrapped is not None else None
    return None


#: what may stand between a caption's label run and its number field
_BETWEEN_RE = re.compile(
    r"(?:\s|<w:(?:bookmarkStart|bookmarkEnd|proofErr)\b[^>]*/>)*")
_FLDSIMPLE_OPEN_RE = re.compile(r"<w:fldSimple\b[^>]*?(/?)>")


def _as_link_run(run_xml: str) -> str:
    """`run_xml` wearing the Hyperlink character style."""
    own = own_properties(run_xml, "rPr")
    if own is None:
        at = run_xml.index(">") + 1
        return run_xml[:at] + _with_hyperlink_style("") + run_xml[at:]
    return (run_xml[:own[0]] + _with_hyperlink_style(run_xml[own[0]:own[1]])
            + run_xml[own[1]:])


def _number_field_end(para_xml: str, at: int, number: str) -> int | None:
    """Where the caption-number field that starts at `at` ends, if one
    does and it SHOWS `number`: a `w:fldSimple`, or a fldChar field from
    the run holding its `begin` to the run holding its `end`."""
    from ._xml import fields, matching_close
    m = _FLDSIMPLE_OPEN_RE.match(para_xml, at)
    if m is not None:
        if m.group(1):
            return None
        end = matching_close(para_xml, m.end(), "fldSimple")
        shown = visible_text(para_xml[m.end():end - len("</w:fldSimple>")])
        return end if shown.strip() == number else None
    f = next((f for f in fields(para_xml)
              if f.result is not None and f.end > 0
              and run_open_before(para_xml, f.start) == at), None)
    if f is None or f.result is None:
        return None
    if visible_text(f.result).strip() != number:
        return None
    close = para_xml.find("</w:r>", f.end)
    return close + len("</w:r>") if close != -1 else None


def _wrap_numbered_label(para_xml: str, cap: Caption,
                         anchor: str) -> str | None:
    r"""Link a caption whose NUMBER is a field: Insert Caption's own form,
    ``Table `` in one run and ``SEQ Table \* ARABIC`` showing ``1`` after
    it. The label run and the whole field go inside the `w:hyperlink` —
    CT_Hyperlink admits a `w:fldSimple`, and Word renders and follows
    both — and every run in it wears the Hyperlink style.

    ep3_sc, 2026-11-05: all four captions were this form, `find_captions`
    read them (it reads visible text) and `link` raised on the first.
    None when the caption is not this shape either.
    """
    word = cap.label
    for tm in WT_RE.finditer(para_xml):
        if html.unescape(tm.group(1)).replace(" ", " ").strip() != word:
            continue
        r_open = run_open_before(para_xml, tm.start())
        if r_open < 0 or visible_text(para_xml[:r_open]).strip():
            return None                 # not where the caption opens
        r_close = para_xml.find("</w:r>", tm.end()) + len("</w:r>")
        gap = _BETWEEN_RE.match(para_xml, r_close)
        assert gap is not None          # the pattern matches empty
        stop = _number_field_end(para_xml, gap.end(), cap.number)
        if stop is None:
            return None
        inner = RUN_RE.sub(lambda r: _as_link_run(r.group(0)),
                           para_xml[r_open:stop])
        return (para_xml[:r_open] + f'<w:hyperlink w:anchor="{anchor}">'
                + inner + "</w:hyperlink>" + para_xml[stop:])
    return None


def _wrap_paragraph_in_bookmark(para_xml: str, name: str, bid: int) -> str:
    """Put a bookmark around a paragraph's content, after any ``w:pPr``."""
    # The bookmark ELEMENT, not the string: `w:name="Table1"` occurring
    # anywhere — in a w:t, in some other element's attribute — read as
    # "already bookmarked" and the caption silently got none.
    if _named_bookmark(name).search(para_xml):
        return para_xml
    para_xml, at = _past_leading_breaks(para_xml,
                                        _content_start(para_xml, name))
    close = para_xml.rfind("</w:p>")
    return (para_xml[:at]
            + f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            + para_xml[at:close]
            + f'<w:bookmarkEnd w:id="{bid}"/>'
            + para_xml[close:])


def _content_start(para_xml: str, name: str) -> int:
    """Offset of a paragraph's content: after its ``w:pPr``, if any."""
    if (mpp := own_properties(para_xml, "pPr")) is not None:
        return mpp[1]
    if (popen := _P_OPEN_RE.match(para_xml)) is not None:
        return popen.end()
    raise AnchorError(f"{name}: caption block is not a <w:p>")


#: a page break, or Word's cached marker of one — what a caption that opens
#: a fresh page with a break RUN (rather than `w:pageBreakBefore`) starts on
#: Only the HARD break moves a bookmark to the previous page. The cached
#: marker says where Word last laid a SOFT break, which falls at the
#: paragraph's start on the new page whichever side of it the bookmark
#: sits — counting it gave 32 findings on 170 corpus documents, none of
#: them a link landing early (2026-11-14). It is stepped over only on the
#: way to a hard break.
_PAGE_BREAK = r'<w:br\b[^>]*w:type="page"[^>]*/>'
_LEADING_BREAKS_RE = re.compile(
    rf"(?:\s*(?:{_PAGE_BREAK}|<w:lastRenderedPageBreak\s*/>))+")
_RUN_AT_RE = re.compile(r"\s*(<w:r\b[^>]*(?<!/)>)(.*?)</w:r>", re.DOTALL)


def _past_leading_breaks(para_xml: str, at: int) -> tuple[str, int]:
    """Step `at` past the page breaks that open a paragraph's content.

    Word resolves a bookmark that starts BEFORE a page break to the foot of
    the previous page, so a link to a caption that opens on
    ``<w:r><w:br w:type="page"/></w:r>`` landed one page early — 5 of 6
    links in an LFP_Inflows_ECA country note, with ``audit`` clean
    (2026-11-12). A run holding only breaks is stepped over whole; a run
    that opens on breaks and goes on to its text is split in two at the
    last break, both halves keeping its properties, so the bookmark can
    sit between them.
    """
    probe = at                  # how far the breaks reach; `at` = committed
    while (m := _RUN_AT_RE.match(para_xml, probe)) is not None:
        open_tag, body = m.group(1), m.group(2)
        rpr = own_properties(m.group(0).lstrip(), "rPr")
        props = body[:rpr[1] - len(open_tag)] if rpr is not None else ""
        rest = body[len(props):]
        breaks = _LEADING_BREAKS_RE.match(rest)
        if breaks is None:
            break
        hard = re.search(_PAGE_BREAK, breaks.group(0)) is not None
        if not rest[breaks.end():].strip():
            probe = m.end()                 # a run of breaks only
            at = probe if hard else at
            continue
        if not hard:
            break
        split = (open_tag + props + rest[:breaks.end()] + "</w:r>")
        para_xml = (para_xml[:m.start(1)] + split
                    + open_tag + props + rest[breaks.end():] + "</w:r>"
                    + para_xml[m.end():])
        at = m.start(1) + len(split)
        break
    return para_xml, at


def _bookmark_before_break(para_xml: str, name: str) -> bool:
    """Does `name`'s bookmark open ahead of a page break, before any text?

    The ``audit`` half of :func:`_past_leading_breaks`: such a bookmark
    resolves to the previous page, and every link to it with it.
    """
    if (m := _named_bookmark(name).search(para_xml)) is None:
        return False
    tail = para_xml[m.end():]
    first_text = next((t.start() for t in WT_RE.finditer(tail)
                       if t.group(1).strip()), len(tail))
    return re.search(_PAGE_BREAK, tail[:first_text]) is not None


def _repair_marker(xml: str, cap: Caption, other_parts: Sequence[str],
                   report: LinkReport) -> tuple[str, bool]:
    """Rebuild the `<key>txt` bookmark around the forward link that
    survived it; return the document and whether the marker is back."""
    bid = _next_bookmark_id(xml, other_parts)
    try:
        xml = wrap_link_in_bookmark(xml, cap.name, cap.mention_name, bid,
                                    which="first")
    except AnchorError as exc:
        # A link the helper cannot wrap — one living in a note while the
        # marker is rebuilt here, or a REF field, which names its
        # bookmark unquoted — RAISES rather than declining. This module
        # reports rather than raises: a paper legitimately holds one, and
        # failing the whole linking run over it would be worse than
        # saying so.
        report.notes[cap.name] = f"half-linked, not repaired: {exc}"
        return xml, False
    report.repaired.append(cap.name)
    return xml, True


def link(xml: str, *, labels: tuple[str, ...] = DEFAULT_LABELS,
         only: list[str] | None = None,
         other_parts: Sequence[str] = ()) -> tuple[str, LinkReport]:
    """Cross-link every figure and table with its first in-text mention.

    Idempotent: an object already carrying both bookmarks is left
    untouched, so this can run on every build. `only` restricts the work
    to named objects (``["Table1", "Figure3"]``).

    Returns the rewritten part and a :class:`LinkReport`. Objects whose
    caption or mention is missing are REPORTED, not raised — a paper
    legitimately has tables it never names in prose, and failing the
    build over one would be worse than saying so.

    Pass `other_parts` (footnotes.xml, endnotes.xml — every part the
    document also bookmarks) so the new ids cannot collide with one
    already in use there; ids are unique document-wide, not part-wide.
    """
    report = LinkReport()
    before = xml
    captions = find_captions(xml, labels=labels)
    seen: set[str] = set()
    fielded = field_targets(xml)

    for cap in captions:
        if only is not None and cap.name not in only:
            continue
        if cap.name in seen:
            report.notes[cap.name] = "duplicate caption; only the first linked"
            continue
        seen.add(cap.name)

        # BOTH questions: are the bookmarks there, and does anything
        # reach them? Asking only the first is how a mention whose link
        # Word ate reported as `already_linked` and was refused a repair
        # — the state an ordinary author round produces, since Word
        # strips run-level hyperlinks from any paragraph it rewrites.
        have_cap = bool(_named_bookmark(cap.name).search(xml))
        have_txt = bool(_named_bookmark(cap.mention_name).search(xml))
        reaches = reaching(xml, *other_parts)
        if (have_cap and have_txt
                and cap.name in reaches and cap.mention_name in reaches):
            report.already_linked.append(cap.name)
            continue

        # HALF-LINKED, and it is not the same thing as already
        # linked. The forward link survives — element form or field —
        # and the `<key>txt` bookmark under it is gone, which is what an
        # author round produces: Word rewrites the paragraph and takes
        # the bookmark with it while leaving the link alone.
        #
        # Rebuilding that bookmark where the surviving link sits adds no
        # second scheme, so the field refusal below must not reach it.
        # It did, and the result was `crossrefs --audit` reporting
        # `caption_only: Figure2, dangling: Figure2txt` while
        # `crossrefs --write` answered "ALREADY LINKED BY A WORD FIELD",
        # exited 0, wrote a file and repaired nothing (Aging_Well R11,
        # 2026-08-24). The paper carried a script whose whole job was to
        # call `wrap_link_in_bookmark` by hand.
        #
        # A BODY link, not one from `other_parts`: the marker is rebuilt
        # around a link in `xml`, and a footnote's link — `link_notes`
        # writes one to every exhibit a note names — is not the body's
        # surviving forward link. Read from every part, it sent an
        # exhibit the body names in plain text here, where the wrap
        # found nothing to wrap and the exhibit stayed unlinked, "half-
        # linked, not repaired" (review, 2026-12-15).
        if have_cap and not have_txt and cap.name in reaching(xml):
            xml, have_txt = _repair_marker(xml, cap, other_parts, report)
            if have_txt and cap.mention_name in reaches:
                continue
            # The marker is back and the caption still links to nothing:
            # finish the exhibit HERE, as the path below finishes one that
            # came in with both markers. Stopping at the marker left the
            # back-link for the next run, so `link(link(x))` differed
            # from `link(x)` and an author-round re-run wrote what the
            # run before had called done (Month_of_birth R45,
            # 2026-12-07). Whether the back-link was eaten by Word or
            # taken out by the author, nothing here can tell; a paper
            # that keeps a caption without one says so with `only=`.

        # Re-find the caption: earlier edits have shifted every offset.
        current = next((c for c in find_captions(xml, labels=labels)
                        if c.name == cap.name), None)
        if current is None:                     # pragma: no cover - defensive
            continue

        # A field already points here and the marker it needs is NOT
        # there, so linking would stack a second scheme on the same
        # caption. Say so; do not silently double it. An exhibit whose
        # markers are both present is past this: `reaches` holds every
        # field target, so a direction still reached by a field is not
        # one of the directions below.
        #
        # Except when the one field is the caption's OWN back-link and
        # the caption is bookmarked: the back step is then done (it runs
        # only when `mention_name` is unreached or the caption bookmark
        # is missing), and the forward link and its marker are the whole
        # repair, with no field in that direction to double. That is the
        # ordinary author round: Word drops the link of a reworded
        # paragraph and rewrites every surviving back-link as a field on
        # save (LI7 H4, 2026-12-12).
        back_only = (have_cap and cap.name not in reaches
                     and cap.mention_name
                     in field_targets(xml[current.start:current.end]))
        if fielded & {cap.name, cap.mention_name} and not (
                have_cap and have_txt) and not back_only:
            report.field_form.append(cap.name)
            continue

        # Can the caption take its back-link? Asked BEFORE the forward
        # step: a mention linked to a caption that then refuses its
        # bookmark is a dangling link, and the refusal used to escape
        # `link` whole, aborting every exhibit after it (review,
        # 2026-11-09). Report it and leave this exhibit as it is.
        if cap.mention_name not in reaches or not have_cap:
            refused = _backlink_refusal(xml[current.start:current.end],
                                        current)
            if refused is not None:
                # after a marker repair the marker IS back, and the note
                # must not read as if nothing had been done
                done = ("marker repaired, caption back-link not added"
                        if cap.name in report.repaired else "not linked")
                report.notes[cap.name] = f"{done}: {refused}"
                continue

        # The forward step has two jobs — make the mention a link, and
        # MARK it — and either can be the one missing.
        if cap.name not in reaches or not have_txt:
            mention = _find_mention(xml, current,
                                    find_captions(xml, labels=labels))
            if mention is None:
                report.no_mention.append(cap.name)
                continue

            bid = _next_bookmark_id(xml, other_parts)
            new_para, mode = _link_mention(
                mention.group(0), current, bid,
                _caption_bookmarks(xml, current), mark=not have_txt)
            if mode == "NOT-FOUND":
                # visible_text found the label but it is split across runs
                report.notes[cap.name] = (
                    "mention found but its label is split across runs")
                report.no_mention.append(cap.name)
                continue
            if mode != "linked":
                report.notes[cap.name] = mode
            xml = xml[:mention.start()] + new_para + xml[mention.end():]

            # offsets moved again; re-find the caption before touching it
            current = next((c for c in find_captions(xml, labels=labels)
                            if c.name == cap.name), None)
            if current is None:                 # pragma: no cover - defensive
                continue

        # …and so does the back step: the caption's own bookmark, and the
        # link home. `_backlink_caption` writes each only if it is absent.
        if cap.mention_name not in reaches or not have_cap:
            bid = _next_bookmark_id(xml, other_parts)
            para = xml[current.start:current.end]
            marked = cap.name in _caption_bookmarks(xml, current)
            xml = (xml[:current.start]
                   + _backlink_caption(para, current, bid, marked=marked)
                   + xml[current.end:])
        report.linked.append(cap.name)

    # Mentions with no caption to point at — a figure that was deleted
    # without its references being cleaned up.
    #
    # Restricted to names that start with a caption label. The same
    # `<name>txt` convention is used for CITATIONS in these papers
    # (`Halliday2020txt`), and matching every bookmark ending in "txt"
    # reported 48 of them as missing figures.
    alt = "|".join(re.escape(w) for w in labels)
    mention_re = re.compile(rf'w:name="((?:{alt})[0-9A-Za-z_]*)txt"')
    named = {c.name for c in captions}
    for name in sorted(set(mention_re.findall(xml))):
        if name not in named:
            report.no_caption.append(name)
    # a mention in tracked text was linked where it stood, inside the
    # `w:ins`; turn each such link inside out (backlog S2, 2026-11-15)
    xml, _hoisted = hoist_links_out_of_tracked(xml, other_parts)
    return _dress_new_links(before, xml, named), report


#: A caption numbers ITSELF with `SEQ Table \* ARABIC` in a field
#: instruction, and `_xml.INSTR_RE` is where this package reads those.
#: Read from the INSTRUCTION and never from the visible text: what a
#: field shows is the cached result Word wrote at the last render, which
#: is exactly why every text-reading check missed this.


def _numbers_itself(para_xml: str, label: str) -> bool:
    wanted = rf"\bSEQ\s+{re.escape(label)}\b"
    return any(re.search(wanted, instr, re.IGNORECASE)
               for instr in INSTR_RE.findall(para_xml))


def fieldless(xml: str, *,
              labels: tuple[str, ...] = DEFAULT_LABELS) -> list[str]:
    r"""Captions that type their number in a series whose others compute it.

    The defect this catches printed **two "Table 3"s and no "Table 8"**
    and passed every check in the package (HCW, 2026-08-24). One
    caption carried a plain-text "3" where its neighbours carried `SEQ
    Table \* ARABIC`; the counter never advanced there, so every caption
    after it evaluated one low. The paper's own numbering check said
    "1..8 contiguous, MISMATCHES: 0", `audit` said 18 linked and 0
    misnamed, and `renumber` agreed — because all of them read the
    caption's visible TEXT, and for a field that text is the cached
    result of the last render rather than what Word will compute at the
    next one.

    **Per SERIES, not globally.** An annex numbers its exhibits
    literally on purpose — HCW's `Table A1`…`A6` carry no field and are
    not defects — so the comparison is against the other captions with
    the same label and the same KIND of number. A series where none of
    them computes is a house style; a series where all but one does is
    this bug, and the odd one out is the culprit.
    """
    groups: dict[tuple[str, bool], list[tuple[Caption, bool]]] = {}
    for cap in find_captions(xml, labels=labels):
        lettered = bool(cap.number[:1].isalpha())
        groups.setdefault((cap.label, lettered), []).append(
            (cap, _numbers_itself(xml[cap.start:cap.end], cap.label)))
    out: list[str] = []
    for (label, lettered), members in sorted(groups.items()):
        if len(members) < 2 or not any(has for _, has in members):
            continue                       # a literal series is a style
        kind = "annex" if lettered else "body"
        out += [f"{label} {cap.number} ({kind}) types its number; the "
                f"other {len(members) - 1} in the series compute it"
                for cap, has in members if not has]
    return out


def audit(xml: str, *,
          labels: tuple[str, ...] = DEFAULT_LABELS,
          also: str | Iterable[str] = ()) -> dict[str, list[str]]:
    """Report the cross-reference state without changing anything.

    Keys: ``linked`` (both bookmarks present), ``unlinked`` (NEITHER —
    the state of a manuscript nobody has run this over, and the one the
    three original buckets counted nowhere: five exhibits, none of them
    linked, printed the same all-zero line as a paper with no exhibits
    at all, so the gate passed on the case it exists to report
    (Aging_Well, 2026-08-21)), ``caption_only``,
    ``mention_only``, ``dangling`` — hyperlinks pointing at a bookmark
    no longer in the document, which is what a deleted figure leaves
    behind — ``misnamed``: a caption carrying an exhibit bookmark whose
    NUMBER is not the caption's, which is what a renumbering leaves
    behind (LI7's "Figure 5" caption carries bookmark Figure6; every
    link still works, one renumbering behind) — and
    ``misplaced_anchor``, below.

    **A resolving anchor is not a well-placed anchor.** ``linked`` proves
    the ``<key>txt`` bookmark EXISTS; the house convention is that it
    sits on the FIRST in-text mention, because later mentions are
    forward-only and the caption's back-link is meant to land the reader
    where the exhibit is first discussed. An inserted paragraph that
    mentions an existing exhibit puts a link AHEAD of the marker and
    nothing else in the document shows it: Parental Style carried
    ``Table5txt`` on the third mention and ``Table4txt`` on the second
    for a day, and every audit in between reported ``linked 12, dangling
    0`` (2026-08-12). Both link forms are counted together, as
    :func:`docxkit.citations.wrap_link_in_bookmark` with
    ``which="first"`` already does — a work linked once each way is two
    mentions, and Word rewrites a field into an element on every save.

    Pass the other bookmarked parts (footnotes.xml, endnotes.xml) as
    `also`. **A link and its bookmark need not live in the same part**:
    a work cited only in a footnote carries its in-text bookmark in
    footnotes.xml while the reference entry links to it from the body.
    Reading the body alone reported four such pairs as ``dangling`` on
    Parental Style, and the false flag was written down as a known
    quirk twice before it was read as the bug it is. Captions are still
    sought in `xml` only — those live in the body.

    ``note_only``: the caption is bookmarked, has no in-text marker, a
    link in one of the `also` parts reaches it, and the BODY never names
    it — an exhibit cited only from a footnote or endnote, linked there
    by :func:`link_notes`. It has no ``<key>txt`` to come back to by
    construction, and counting it as ``caption_only`` made that bucket
    mean "uncited OR cited from a note", so a paper's gate had to exempt
    it wholesale and a note mention that LOST its link went unseen
    (Month_of_birth R26). An exhibit the body names is never one: its
    missing marker is the body's, and it stays in ``caption_only``
    whatever a note links (review, 2026-12-15).
    """
    others = [also] if isinstance(also, str) else list(also)
    every = [xml, *others]
    names = _bookmark_names(*every)
    # What actually REACHES a bookmark: both link forms, and the REF
    # cross-reference too. Reading elements alone made `dangling` blind
    # to a field pointing at a bookmark that is gone, which is the same
    # half-answer `linked` gave.
    reached = reaching(*every)
    from_notes = reaching(*others)

    exhibit_re = re.compile(
        rf"^({'|'.join(re.escape(w) for w in labels)})(\d+)$")
    marks = _bookmark_offsets(xml)
    mentions = _mention_offsets(xml)
    paras = [m.start() for m in PARA_RE.finditer(xml)]
    linked, caption_only, mention_only, misnamed = [], [], [], []
    misplaced, unlinked, unreached, note_only = [], [], [], []
    captions = find_captions(xml, labels=labels)
    for cap in captions:
        has_cap = cap.name in names
        has_txt = cap.mention_name in names
        if has_cap and has_txt:
            gone = [what for what, name in
                    (("nothing links to the caption", cap.name),
                     ("the caption links back to nothing",
                      cap.mention_name))
                    if name not in reached]
            if gone:
                unreached.append(f"{cap.name}: " + " and ".join(gone))
            else:
                linked.append(cap.name)
        elif (has_cap and cap.name in from_notes
              and _find_mention(xml, cap, captions) is None):
            note_only.append(cap.name)
        elif has_cap:
            caption_only.append(cap.name)
        elif has_txt:
            mention_only.append(cap.name)
        else:
            unlinked.append(cap.name)
        for nm in re.findall(r'<w:bookmarkStart[^>]*w:name="([^"]+)"',
                             xml[cap.start:cap.end]):
            em = exhibit_re.match(nm)
            if em and (em.group(1) != cap.label
                       or em.group(2) != cap.number):
                misnamed.append(f"{nm} on the '{cap.prefix}' caption")
        if _bookmark_before_break(xml[cap.start:cap.end], cap.name):
            misplaced.append(
                f"{cap.name} opens before the page break that starts "
                f"'{cap.prefix}', so every link to it lands a page early")
        if (at := marks.get(cap.mention_name)) is not None:
            # PARAGRAPHS, not offsets. Whether the marker wraps its own
            # link or sits inside it is a linker's choice and means
            # nothing to a reader — comparing raw offsets called 100 of
            # those a finding, every one of them "the first mention is
            # in this same paragraph". What the convention is about is
            # which PARAGRAPH the reader lands in.
            home = _where(paras, at)
            ahead = [pos for pos in mentions.get(cap.name, ())
                     if pos < at and _where(paras, pos) != home]
            if ahead:
                misplaced.append(
                    f"{cap.mention_name} sits at {home} with {len(ahead)} "
                    f"earlier mention(s) of '{cap.prefix}' linking past it, "
                    f"the first at {_where(paras, ahead[0])}")
    return {
        "linked": sorted(linked),
        "unlinked": sorted(unlinked),
        "unreached": sorted(unreached),
        "caption_only": sorted(caption_only),
        "note_only": sorted(note_only),
        "mention_only": sorted(mention_only),
        "dangling": sorted(a for a in reached if a not in names),
        "misnamed": sorted(misnamed),
        "misplaced_anchor": sorted(misplaced),
        "fieldless": fieldless(xml, labels=labels),
    }


def _where(para_starts: list[int], at: int) -> str:
    """``¶N`` for an offset, or ``body`` between paragraphs."""
    n = bisect_right(para_starts, at)
    return f"¶{n}" if n else "body"


def _bookmark_names(*parts: str) -> set[str]:
    """Every bookmark name defined anywhere in `parts`."""
    return {n for part in parts
            for n in re.findall(r'<w:bookmarkStart[^>]*w:name="([^"]+)"',
                                part)}


def _bookmark_offsets(xml: str) -> dict[str, int]:
    """Offset of each bookmark's FIRST definition."""
    out: dict[str, int] = {}
    for m in re.finditer(r'<w:bookmarkStart[^>]*w:name="([^"]+)"', xml):
        out.setdefault(m.group(1), m.start())
    return out


def _mention_offsets(xml: str) -> dict[str, list[int]]:
    """Offsets of every link to each anchor, both forms, in document order.

    A field's offset is taken at its instruction rather than at its
    ``begin`` — a few runs late, and always still inside the field, so a
    bookmark that legitimately wraps the whole field cannot be read as
    sitting after it.
    """
    out: dict[str, list[int]] = defaultdict(list)
    for m in _LINK_OPEN_RE.finditer(xml):
        out[m.group(1)].append(m.start())
    for name, at in field_anchors(xml, clickable=False):
        out[name].append(at)
    return {k: sorted(v) for k, v in out.items()}


def link_more(xml: str, *, labels: tuple[str, ...] = DEFAULT_LABELS,
              other_parts: Sequence[str] = (), rehome: bool = True,
              ) -> tuple[str, dict[str, int]]:
    """Forward-link every exhibit mention :func:`link` left plain.

    :func:`link` bookmarks and back-links only the FIRST mention; house
    style for the rest is a forward hyperlink to the caption and nothing
    pointing back, so this pass wraps each remaining plain mention —
    range and list continuations included ("Tables 3 to 5" links the 3
    under Table3 and the 5 under Table5). Caption paragraphs are
    skipped, already-linked spans are masked out, and a second run is a
    no-op. Run it AFTER :func:`link`.

    **And it keeps the marker on the first mention.** The docstring
    above assumed `<key>txt` already sat there, and it need not: when a
    hand pass rewrites the paragraph holding the first mention, Word
    strips its link and bookmark, `citations.link_all` re-mints the
    marker on the first mention that still carries a LINK — the later
    one — and `link` then sees both bookmarks and skips. This pass used
    to link the earlier, now-plain mention forward-only and leave the
    marker where it was, so `audit` reported `misplaced_anchor` and a
    paper re-homed it by hand every time it happened (Aging_Well R87 on
    3 Sep and R125 on 11 Sep 2026; backlog S4). Now, after the linking,
    a marker with any mention linking past it from an earlier PARAGRAPH
    is deleted and rebuilt around the first link to the caption, the
    way :func:`docxkit.citations.wrap_link_in_bookmark` with
    ``which="first"`` defines it. A move that would land where it began
    — the earlier mention is a REF the helper cannot wrap — is not made.
    Pass `other_parts` (footnotes, endnotes) so the rebuilt bookmark's
    id is free document-wide.

    ``rehome=False`` is for a paper that PLACED its markers: the move is
    reported, as ``"<key>txt not moved: placed"``, and not made. On
    LFP_Inflows the author chose Table 3's back-link on a later mention,
    and the re-homing took it to a paragraph added afterwards; the paper
    wrote its own forward-link pass to keep it (backlog S3, 2026-11-15).

    **Only to a caption that carries its bookmark.** A caption left
    without one — an exhibit a paper keeps unlinked on purpose — has
    nothing to land on, and a link to it is dangling the moment it is
    written. Month_of_birth's "(Tables 20–24)" linked its range end to
    `Table24`, whose caption had no bookmark, and only `audit` noticed
    (backlog S2, 2026-11-18). Such a mention stays plain and is counted
    as ``"<name> not linked: no caption bookmark"``. The bookmark is
    sought in `xml` and in `other_parts`.

    Returns ``(xml, {caption name: mentions linked})``, with a
    ``"<key>txt moved"`` entry for each marker re-homed.
    """
    from .citations import masked_visible_text, wrap_visible_span

    before = xml
    captions = find_captions(xml, labels=labels)
    counts: dict[str, int] = {}
    caption_spans = {(c.start, c.end) for c in captions}
    names = _bookmark_names(xml, *other_parts)
    patterns = [(cap, mention_re(cap.label, cap.number),
                 continuation_re(cap.label, cap.number))
                for cap in captions]

    paras = list(PARA_RE.finditer(xml))
    for pm in reversed(paras):
        if (pm.start(), pm.end()) in caption_spans:
            continue
        para = pm.group(0)
        todo = _plain_mentions(masked_visible_text(para), patterns)
        if not todo:
            continue
        for at, end, anchor in sorted(todo, reverse=True):
            if anchor not in names:
                bare = f"{anchor} not linked: no caption bookmark"
                counts[bare] = counts.get(bare, 0) + 1
                continue
            # a mention the link cannot wrap — one crossing the edge of a
            # tracked change, or starting inside an equation — is counted
            # and left plain, never written half inside an element
            try:
                para = wrap_visible_span(para, at, end, anchor)
            except AnchorError:
                refused = f"{anchor} not linked"
                counts[refused] = counts.get(refused, 0) + 1
                continue
            counts[anchor] = counts.get(anchor, 0) + 1
        xml = xml[:pm.start()] + para + xml[pm.end():]
    # before the re-homing: a marker is rebuilt around the first link,
    # and around a link still inside a `w:ins` it would be inside it too
    xml, _hoisted = hoist_links_out_of_tracked(xml, other_parts)
    xml = _dress_new_links(before, xml, {c.name for c in captions})
    return (_rehome_markers(xml, captions, other_parts, counts,
                            move=rehome), counts)


_Patterns = Sequence[tuple[Caption, re.Pattern[str], re.Pattern[str]]]


def _plain_mentions(masked: str,
                    patterns: _Patterns) -> list[tuple[int, int, str]]:
    """``(start, end, caption name)`` for each plain mention in `masked`.

    `masked` is a paragraph's :func:`~docxkit.citations.masked_visible_text`.
    What keeps an already-linked mention from being linked twice is the
    MASK, not a test here: its characters come back as NUL, and neither
    pattern can match one. Both spans are built from an escaped label,
    `\\s+`, and the caption's own digits — there is no character class in
    either that admits NUL, and a match therefore cannot contain one. The
    loop used to test for it anyway; the test could not fire, and it left
    five permanent survivors on a line no input reaches (checked
    structurally, by brute force over 400k NUL-bearing strings, and by
    asserting it under the whole suite, 2026-08-19).
    """
    if not masked.strip("\x00 \t"):
        return []
    todo: list[tuple[int, int, str]] = []
    claimed: set[tuple[int, int]] = set()
    for cap, main, cont in patterns:
        for m in main.finditer(masked):
            span = (m.start(), m.end())
            if span in claimed:
                continue
            claimed.add(span)
            todo.append((span[0], span[1], cap.name))
        for m in cont.finditer(masked):
            span = (m.start(1), m.end(1))
            if span in claimed:
                continue
            claimed.add(span)
            todo.append((span[0], span[1], cap.name))
    return todo


def link_notes(xml: str, notes: str, *,
               labels: tuple[str, ...] = DEFAULT_LABELS,
               other_parts: Sequence[str] = (),
               ) -> tuple[str, str, dict[str, int]]:
    """Forward-link every exhibit mention in a NOTES part to its caption.

    `xml` is the body, which holds the captions; `notes` is
    ``footnotes.xml`` or ``endnotes.xml``. Each plain "Table 3" in a note
    becomes a ``w:hyperlink w:anchor="Table3"`` — the anchor is a
    bookmark in the body, and Word follows an anchor across parts — with
    range and list continuations linked as :func:`link_more` links them.
    No ``<key>txt`` marker is written: the caption's back-link is to the
    first IN-TEXT mention, which a note is not.

    Why it exists: :func:`link` and :func:`link_more` read the notes only
    to keep bookmark ids unique, so once a round moved the appendix
    pointers into footnotes (Month_of_birth R23–R25), all seven appendix
    exhibits were named only in `footnotes.xml` and every one of those
    mentions stayed plain text while every body mention was a link. The
    paper linked them by hand and carried an exemption list in its gate.

    **A caption with no bookmark gets one**, placed as :func:`link`
    places it — after the paragraph properties, past any leading page
    break — since a note mention is the only mention such an exhibit
    has, and a link written without it would dangle. Its id is free
    across `xml`, `notes` and `other_parts` (the package's remaining
    bookmarked parts), because ids are unique document-wide.

    Measured before it shipped (2026-11-25, 400 strided manuscripts):
    86 changed, 245 note mentions linked, 25 caption bookmarks planted,
    2 refused, no new lint finding and no new dangling anchor. The risk a
    note carries that prose mostly does not — "Table 2 in Smith (2019)"
    is somebody else's table — did not appear in 60 sampled mentions,
    every one the paper's own exhibit; `link_more` takes the same risk
    in the body. Not run by ``docxkit crossrefs --write``: a paper calls
    it.

    Returns ``(body, notes, counts)``: counts by caption name, plus
    ``"<name> bookmarked"`` for each caption bookmark planted and
    ``"<name> not linked"`` for a mention the wrap refused (one crossing
    a tracked change's edge, or starting inside an equation).
    """
    from .citations import masked_visible_text, wrap_visible_span

    captions = find_captions(xml, labels=labels)
    counts: dict[str, int] = {}
    names = _bookmark_names(xml, notes, *other_parts)
    patterns = [(cap, mention_re(cap.label, cap.number),
                 continuation_re(cap.label, cap.number))
                for cap in captions]

    for pm in reversed(list(PARA_RE.finditer(notes))):
        para = pm.group(0)
        todo = _plain_mentions(masked_visible_text(para), patterns)
        if not todo:
            continue
        for at, end, anchor in sorted(todo, reverse=True):
            if anchor not in names:
                current = next(c for c in find_captions(xml, labels=labels)
                               if c.name == anchor)
                bid = _next_bookmark_id(xml, [notes, *other_parts])
                xml = (xml[:current.start]
                       + _wrap_paragraph_in_bookmark(
                           xml[current.start:current.end], anchor, bid)
                       + xml[current.end:])
                names.add(anchor)
                counts[f"{anchor} bookmarked"] = 1
            try:
                para = wrap_visible_span(para, at, end, anchor)
            except AnchorError:
                refused = f"{anchor} not linked"
                counts[refused] = counts.get(refused, 0) + 1
                continue
            counts[anchor] = counts.get(anchor, 0) + 1
        notes = notes[:pm.start()] + para + notes[pm.end():]
    notes, _hoisted = hoist_links_out_of_tracked(notes, [xml, *other_parts])
    return xml, notes, counts


def _rehome_markers(xml: str, captions: Sequence[Caption],
                    other_parts: Sequence[str],
                    counts: dict[str, int], *, move: bool = True) -> str:
    """Each `<key>txt` marker that sits past an earlier mention, rebuilt
    around the first link to its caption. See :func:`link_more`."""
    for cap in captions:
        at = _bookmark_offsets(xml).get(cap.mention_name)
        if at is None:
            continue
        paras = [m.start() for m in PARA_RE.finditer(xml)]
        home = _where(paras, at)
        if not any(pos < at and _where(paras, pos) != home
                   for pos in _mention_offsets(xml).get(cap.name, ())):
            continue
        try:
            trial = delete_bookmark(xml, cap.mention_name)
            trial = wrap_link_in_bookmark(
                trial, cap.name, cap.mention_name,
                _next_bookmark_id(trial, other_parts), which="first")
        except AnchorError:
            counts[f"{cap.mention_name} not moved"] = 1
            continue
        landed = _where([m.start() for m in PARA_RE.finditer(trial)],
                        _bookmark_offsets(trial)[cap.mention_name])
        if landed == home:
            continue
        if not move:
            counts[f"{cap.mention_name} not moved: placed"] = 1
            continue
        xml = trial
        key = f"{cap.mention_name} moved"
        counts[key] = counts.get(key, 0) + 1
    return xml


def reaching(*parts: str) -> set[str]:
    """Every anchor something in `parts` actually links to, both forms.

    The question a bookmark's existence does not answer. ``audit``'s
    ``linked`` bucket used to mean "both bookmarks are present", so an
    exhibit whose link Word had eaten — which is what Word does to every
    run-level hyperlink in a paragraph an author rewrites — reported as
    linked, and :func:`link` then refused to repair it because it
    believed the work was done. Both forms, because the same link can be
    an element or a field and a manuscript holds both at once.
    """
    return ({a for part in parts for a in _LINK_OPEN_RE.findall(part)}
            | {a for part in parts for a in field_targets(part)})


def field_targets(xml: str) -> set[str]:
    r"""Anchors reached by a Word FIELD rather than an element.

    ``link`` and ``unlink`` only understand element-form
    ``<w:hyperlink w:anchor="...">``. The same link can equally be a
    field — ``HYPERLINK \l "X"`` between fldChars, or Word's own
    cross-reference ``REF X \h`` — and a manuscript can hold every form
    at once. Parental_style holds 53 element and 160 field, and there is
    nothing in the rendered page to tell them apart.

    Both field forms, from the one reader in `_xml`. Knowing only
    HYPERLINK is how the guard below acquired a hole: on a document
    whose mentions are Word cross-references, `unlink` reported a
    healthy count, removed the bookmarks and left every REF field live
    and dangling.

    ``clickable=False``: a ``REF`` with no ``\h`` switch is not a link a
    reader can follow, but it still DEPENDS on the bookmark, and this
    set exists to answer what would break if the bookmark went.
    """
    return {name for name, _ in field_anchors(xml, clickable=False)}


def unlink(xml: str, *,
           labels: tuple[str, ...] = DEFAULT_LABELS) -> tuple[str, int]:
    """Remove the cross-reference bookmarks and unwrap their hyperlinks.

    For rebuilding from scratch when numbering has changed. Hyperlinks
    pointing anywhere else — a citation, a URL — are left alone.

    Raises :class:`ConversionGap` if any exhibit link is FIELD form.
    Removing the bookmarks while leaving those fields standing is not a
    partial success, it is a wrong answer that reports a healthy count:
    on Parental_style it said "24 removed" and left every caption link
    live, which was found only much later and by hand.
    """
    ours: set[str] = set()
    for cap in find_captions(xml, labels=labels):
        ours.update((cap.name, cap.mention_name))
    if not ours:
        return xml, 0

    fielded = sorted(ours & field_targets(xml))
    if fielded:
        raise ConversionGap(
            f"{len(fielded)} exhibit link(s) are Word FIELD form, which "
            f"unlink cannot see or remove: {', '.join(fielded[:6])}"
            + (" ..." if len(fielded) > 6 else "")
            + ". Removing the bookmarks alone would leave the links live "
              "and report success. Retarget the fields in place instead "
              "(swap the anchor names), or convert them to element form "
              "first.")

    removed = 0
    for name in sorted(ours):
        # EVERY bookmark of that name, not the first. Word's Compare
        # DUPLICATES a table when a block containing it is moved (S1 in
        # the backlog), and the copy carries the same `w:name` and the
        # same `w:id` — so a paper that has been through one round of
        # move-tracking holds the pair. Taking one of each left a
        # bookmarkStart and its End standing, and reported "1 removed".
        #
        # Each tag in any spelling: `w:name` read LAST missed a start
        # written name-first, `w:id` read alone missed an end carrying
        # `w:displacedByCustomXml`, and the Hyperlink style below was
        # read `…"/>` only — each left behind what this exists to remove
        # (2026-09-17).
        pattern = re.compile(rf'<w:bookmarkStart\b[^>]*'
                             rf'\bw:name="{re.escape(name)}"[^>]*/>')
        ids: list[str] = []
        while (m := pattern.search(xml)) is not None:
            bid = re.search(r'w:id="(\d+)"', m.group(0))
            if bid is not None:
                ids.append(bid.group(1))
            xml = xml[:m.start()] + xml[m.end():]
            removed += 1
        # One END per START removed, never more: an id shared with a
        # bookmark this pass does not own is a document defect of its
        # own, and cutting its close would turn it into two.
        for bid_val in ids:
            xml = re.sub(rf'<w:bookmarkEnd\b[^>]*\bw:id="{bid_val}"[^>]*/>',
                         "", xml, count=1)

    def _unwrap(m: re.Match[str]) -> str:
        anchor = re.search(r'w:anchor="([^"]+)"', m.group(0))
        if anchor is None or anchor.group(1) not in ours:
            return m.group(0)
        inner = re.sub(r"</?w:hyperlink[^>]*>", "", m.group(0))
        return re.sub(r'<w:rStyle w:val="Hyperlink"\s*/>', "", inner)

    return _HYPERLINK_RE.sub(_unwrap, xml), removed
