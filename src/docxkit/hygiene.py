r"""Document hygiene: parts a manuscript should not carry, glyphs it
should not mix.

Word accumulates parts nobody asked for. The recurring one is the
``customXml/`` bibliography data store, which it injects when a document
has ever seen its citation manager: it is vestigial, it travels into
submissions, and on the DSI paper it needed its own commit to remove.

Dropping the parts is the easy half. The half that goes wrong is the
references: an ``[Content_Types].xml`` Override or a relationship still
pointing at a part that no longer exists is exactly what Word reports as
"unreadable content".

:func:`smarten` is the other hygiene chore: a manuscript mixes straight
and curly quotes because autocorrect ran on some paragraphs and not
others. The matching side of that is already handled everywhere via
``normalize=True``; this is the REPAIR side, run once so the phantom
class of diffs stops existing.
"""
from __future__ import annotations

import bisect
import html
import posixpath
import re
from collections import Counter
from dataclasses import dataclass, field

from ._xml import (
    COMMENT_RANGE_START_RE,
    COMMENT_REFERENCE_RE,
    COMMENTS,
    DOCUMENT,
    P_TAG_RE,
    PARA_RE,
    T_PARTS_RE,
    Parts,
    _own_children,
    element_spans,
    escape,
    live_properties,
    live_section,
    mask_volatile_fields,
    own_properties,
    set_para_property,
    text_parts,
    visible_text,
)
from ._xml import (
    HDR_FTR_PART_RE as _HDR_FTR_RE,
)
from ._xml import (
    append_before_close as _append_before_close,
)
from ._xml import (
    section_spans as _section_spans,
)
from .errors import PackageError
from .package import CORE_PART, core_property, rels_name, set_core_property

__all__ = [
    "CARRIED_PROPERTIES",
    "CUSTOM_XML",
    "MATH_DOWNGRADES",
    "NOTE_LEADS",
    "Furniture",
    "PackageError",
    "SmartenReport",
    "SpacingReport",
    "carry_properties",
    "dedupe_comments",
    "furniture",
    "furniture_changes",
    "furniture_pages",
    "furniture_slots",
    "hidden_markup",
    "keep_tracking",
    "prune_media",
    "renumbered_furniture",
    "restore_math_glyphs",
    "restore_parts",
    "section_properties",
    "show_markup",
    "smarten",
    "smarten_parts",
    "strip_parts",
    "table_spacing",
    "unrenumber_furniture",
]

CUSTOM_XML = "customXml/"
_CONTENT_TYPES = "[Content_Types].xml"
_DOC_RELS = "word/_rels/document.xml.rels"
_PKG_RELS = "_rels/.rels"
_ID_RE = re.compile(r'\bId="rId(\d+)"')
_TARGET_RE = re.compile(r'\bTarget="([^"]+)"')
# `_HDR_FTR_RE` (`_xml.HDR_FTR_PART_RE`): the two part kinds a section
# references BY NAME as well as by relationship, so restoring the part
# is only half of putting one back.
_SECT_REF_RE = re.compile(r"<w:(?:header|footer)Reference\b[^>]*/>")

#: What ``docProps/core.xml`` says about the DOCUMENT, as against what it
#: says about the last save. ``cp:lastModifiedBy``, ``cp:revision``,
#: ``dcterms:created`` and ``dcterms:modified`` are deliberately not here:
#: they belong to whichever file is being written, and carrying them over
#: would backdate a deliverable to its source.
CARRIED_PROPERTIES = ("dc:title", "dc:subject", "dc:creator",
                      "cp:keywords", "dc:description", "cp:category")

_CORE_CT = ('<Override PartName="/docProps/core.xml" ContentType='
            '"application/vnd.openxmlformats-package.core-properties+xml"/>')
_CORE_REL_TYPE = ("http://schemas.openxmlformats.org/package/2006/"
                  "relationships/metadata/core-properties")
_EMPTY_CORE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package'
    '/2006/metadata/core-properties"'
    ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
    ' xmlns:dcterms="http://purl.org/dc/terms/"'
    ' xmlns:dcmitype="http://purl.org/dc/dcmitype/"'
    ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    "</cp:coreProperties>")

#: What opens a table's note. A note belongs to the table above it — it is
#: set tight against the bottom rule, at 0 before — so it is never the
#: paragraph the spacing rule is about. The asterisk form is a note's second
#: line, which the rule must skip for the same reason.
NOTE_LEADS = ("Примечание", "Note", "Notes", "Источник", "Source", "*")


def strip_parts(parts: Parts,
                prefixes: tuple[str, ...] = (CUSTOM_XML,)) -> list[str]:
    """Drop whole part-trees by name prefix, patching what referenced them.

    Mutates `parts` and returns the names removed. ``word/document.xml``
    is never touched, so the manuscript content is provably unchanged —
    which is the point of doing this on the package rather than by
    re-saving through Word.
    """
    dropped = sorted(n for n in parts
                     if any(n.startswith(p) for p in prefixes))
    if not dropped:
        return []

    for name in dropped:
        del parts[name]

    # An Override in either attribute order: 517 in 50 of 2,954 corpus
    # packages put `ContentType` before `PartName`, and `<Override
    # PartName=` left theirs behind — a content type for a part that is
    # gone (2026-09-17). `restore_parts` reads them the same way.
    for prefix in prefixes:
        if _CONTENT_TYPES in parts:
            quoted = re.escape(prefix)
            xml = parts[_CONTENT_TYPES].decode("utf-8")
            xml = re.sub(rf'<Override\b[^>]*\bPartName="/{quoted}[^"]*"'
                         r"[^>]*/>", "", xml)
            parts[_CONTENT_TYPES] = xml.encode("utf-8")

    # EVERY rels part, and the Target RESOLVED rather than pattern
    # matched — the same rule `restore_parts` states, since this is its
    # mirror. A footer's relationship is in
    # `word/_rels/document.xml.rels`, but `docProps/custom.xml`'s is in
    # the PACKAGE rels and a data store's is in its own. Patching the
    # document's alone left `<Relationship Target="docProps/custom.xml"/>`
    # in `_rels/.rels` pointing at a part that is no longer in the
    # package, which is what Word reports as unreadable content — and
    # `docProps/custom.xml` is half of `tracked.CARRIED_PARTS`, so it is
    # the ordinary case rather than a contrived one.
    #
    # Resolving beats matching the text: a Target is relative to the
    # folder of the part its rels file describes, so one part is written
    # `docProps/custom.xml` from the package rels and
    # `../docProps/custom.xml` from `word/`, and a prefix test on the
    # raw string has to guess which spelling to expect.
    stripped = set(dropped)

    def _unwire(m: re.Match[str]) -> str:
        entry = m.group(0)
        target = _TARGET_RE.search(entry)
        if _external(entry) or target is None:
            return entry
        return "" if _resolve(name, target.group(1)) in stripped else entry

    for name in [n for n in parts if _is_rels(n)]:
        xml = parts[name].decode("utf-8")
        fixed = re.sub(r"<Relationship\b[^>]*/>", _unwire, xml)
        _put_back(parts, name, xml, fixed)
    return dropped


#: The folders of what a drawing brings into the package: pictures,
#: embedded objects and workbooks, and charts with their style and
#: colour parts. A part in one is kept by being REACHED (:func:`_reached`).
_OBJECTS = ("word/media/", "word/embeddings/", "word/charts/")
_REL_ID_RE = re.compile(r'\bId="([^"]+)"')
_RELATIONSHIP_RE = re.compile(r"<Relationship\b[^>]*/>")


def _reached(parts: Parts) -> set[str]:
    """Every part under :data:`_OBJECTS` that a PRESENT document part
    still draws, directly or through what it draws.

    From a document part — the body, a header, the notes — used means
    named twice: a relationship of the part points at the object, and
    the part's own XML carries that relationship's id (``r:embed`` for
    DrawingML, ``r:link``, ``r:id`` for a chart or a VML
    ``v:imagedata``). An accept deletes the drawing and leaves the
    relationship, so the relationship alone proves nothing.

    From an object, every relationship counts: Word relates a chart's
    style and colour parts with no id in the chart at all, and they are
    the chart's as long as the chart is drawn.

    Reached, not merely referenced: the pictures of `word/media` alone
    were asked about once, so a chart deleted by an accept kept its
    workbook, its style parts and its fill — the fill counted as drawn,
    since the chart that drew it was still in the package (review,
    2026-12-15).
    """
    reached: set[str] = set()
    todo = [n for n in parts
            if not _is_rels(n) and not n.startswith(_OBJECTS)]
    while todo:
        source = todo.pop()
        rels = rels_name(source)
        if rels not in parts:
            continue
        object_ = source.startswith(_OBJECTS)
        text = "" if object_ else parts[source].decode("utf-8", "replace")
        for entry in _RELATIONSHIP_RE.findall(parts[rels].decode("utf-8")):
            target, rid = _TARGET_RE.search(entry), _REL_ID_RE.search(entry)
            if _external(entry) or target is None or rid is None:
                continue
            name = _resolve(rels, target.group(1))
            if (name.startswith(_OBJECTS) and name not in reached
                    and (object_ or f'"{rid.group(1)}"' in text)):
                reached.add(name)
                todo.append(name)
    return reached


def prune_media(parts: Parts, *, was: Parts) -> list[str]:
    """Drop the pictures, charts and embedded objects `was` drew and
    `parts` no longer does (:func:`_reached`).

    Mutates `parts` and returns the names removed — each object's own
    rels among them — each with its relationship and any content-type
    Override (:func:`strip_parts`). Word drops an unreferenced media
    part on its next save, and an XML accept does not: AFI r7's redline
    replaced three figures, each a deleted drawing beside an inserted
    one, and the accepted package held 19 media relationships where the
    clean build it reproduces held 16 (2026-12-11). The author's first
    save would then have shown in `ingest` as a change nobody made.

    Only what the change from `was` made unused: an object nothing drew
    in `was` either is not this function's to judge.
    """
    if not any(n.startswith(_OBJECTS) for n in parts):
        return []
    gone = {n for n in _reached(was) - _reached(parts) if n in parts}
    gone |= {rels_name(n) for n in gone if rels_name(n) in parts}
    return strip_parts(parts, tuple(sorted(gone))) if gone else []


def _free_rid(rels_xml: str, wanted: str) -> str:
    """`wanted` if no relationship uses it, otherwise the next free rId."""
    taken = {f"rId{n}" for n in _ID_RE.findall(rels_xml)}
    if wanted and wanted not in taken:
        return wanted
    n = max((int(x) for x in _ID_RE.findall(rels_xml)), default=0)
    return f"rId{n + 1}"


def restore_parts(parts: Parts, source: Parts,
                  prefixes: tuple[str, ...] = (CUSTOM_XML,)) -> list[str]:
    """Copy whole part-trees back from `source`, with their references.

    The mirror of :func:`strip_parts`, and the reason it exists is that
    Word's Compare REBUILDS a document rather than annotating it, and
    what it declines to carry over it drops in silence: the three
    ``customXml/`` parts, the ``[Content_Types].xml`` Override and the
    relationship, all gone from a redline whose text is perfect. Nothing
    downstream notices — `lint` is clean, `validate` passes, Word opens
    the file happily — and `promote` then copies the batch over
    ``working.docx``, so the data store is gone from the live manuscript
    (Parental Style 2026-08-12, where the author's Word had just created
    an empty ``b:Sources`` bibliography store).

    Mutates `parts` and returns the names restored. Four coordinated
    edits are what makes it a function rather than a note in a paper's
    log: the parts, the content-type Override, a Relationship on an id
    that is FREE in the target — `rId7` in the source is somebody else's
    relationship here, and Word opens a duplicated id with a repair
    warning — and, for a header or a footer, the reference in the
    SECTION properties that actually puts it on the page.

    It works on any part, not the data store alone. A footer's Target is
    ``footer3.xml`` — relative to the folder of the part its rels file
    describes — while the part is ``word/footer3.xml``, so reading the
    Target as a part name matched ``customXml/`` (written ``../``) and
    nothing under ``word/``: the file came back referenced by nothing,
    which Word ignores, and the parts gate went green because the file
    was present (Aging_Well R1, 2026-08-21). Raises
    :class:`docxkit.errors.PackageError` rather than reporting a part
    restored when it could not be wired back up.

    A part already present is left exactly as it is: the target's copy
    is the newer one, and this is a rescue, not a sync.

    This does not fight :func:`strip_parts` above it. Stripping the data
    store is a DECISION a paper makes before it submits; carrying it
    across a rebuild is the build declining to make that decision on the
    paper's behalf, in a step nobody asked for and nothing reports.
    """
    missing = sorted(n for n in source
                     if any(n.startswith(p) for p in prefixes)
                     and n not in parts)
    if not missing:
        return []
    shown = {n for n in parts
             if _HDR_FTR_RE.match(n) and _section_bound(parts, n)}
    for name in missing:
        parts[name] = source[name]
    # Compare's surviving header or footer can sit under a name the
    # source gives to ANOTHER part. It is given back that part's bytes
    # here, and wired below like any other part restored.
    missing = sorted(missing + _unrename_furniture(parts, source, missing))

    if _CONTENT_TYPES in parts and _CONTENT_TYPES in source:
        types = parts[_CONTENT_TYPES].decode("utf-8")
        src = source[_CONTENT_TYPES].decode("utf-8")
        add = [m.group(0) for name in missing
               if f'PartName="/{name}"' not in types
               and (m := re.search(
                   rf'<Override\b[^>]*\bPartName="/{re.escape(name)}"'
                   r"[^>]*/>", src))]
        if add:
            parts[_CONTENT_TYPES] = _append_before_close(
                types, "</Types>", "".join(add)).encode("utf-8")

    # EVERY rels part, not the document's alone: a footer's relationship
    # is in `word/_rels/document.xml.rels`, but `docProps/custom.xml`'s
    # is in the PACKAGE rels and `customXml/itemProps1.xml`'s is in the
    # data store's own. A rels part that came across in `missing` is
    # already the source's, byte for byte, and must not be added to.
    rid_for: dict[str, str] = {}
    for rels_part in sorted(n for n in source if _is_rels(n)):
        if rels_part in missing or rels_part not in parts:
            continue
        rels = parts[rels_part].decode("utf-8")
        for m in re.finditer(r"<Relationship\b[^>]*/>",
                             source[rels_part].decode("utf-8")):
            target = _TARGET_RE.search(m.group(0))
            if target is None or _external(m.group(0)):
                continue
            name = _resolve(rels_part, target.group(1))
            if name not in missing:
                continue
            if (held := _rid_for(rels, rels_part, name)) is not None:
                rid_for[name] = held           # already pointing at it
                continue
            was = _ID_RE.search(m.group(0))
            rid = _free_rid(rels, f"rId{was.group(1)}" if was else "")
            entry = re.sub(r'\bId="[^"]*"', f'Id="{rid}"', m.group(0))
            rels = _append_before_close(
                rels, "</Relationships>", entry)
            rid_for[name] = rid
        parts[rels_part] = rels.encode("utf-8")

    _restore_section_references(parts, source, missing, rid_for)

    # The part a restored one DISPLACED leaves with its reference. The
    # repair above takes a section's slot back for the source's part and
    # drops the stale reference; the part it pointed at kept its
    # relationship and its content type and went on no page. LI7 SIR-2
    # (2026-12-11): Compare's copy of section 2's PAGE footer stayed as
    # footer3, `compare` reported it as a part ADDED, and removing it by
    # hand failed the name-keyed parts gate (`validate`'s
    # `renumbered_furniture` now pairs those by slot). A part with
    # relationships of its own is left: its media would need carrying
    # out too, as `_unrename_furniture` declines the same case.
    displaced = sorted(n for n in shown if n not in missing
                       and not _section_bound(parts, n)
                       and rels_name(n) not in parts)
    if displaced:
        strip_parts(parts, tuple(displaced))

    # A restored part nothing REFERENCES is a part Word ignores — the
    # same outcome as the loss, now invisible to every parts gate
    # because the file is present. So it is refused rather than counted
    # as restored: this used to return the footer it had left
    # unreferenced, and `validate` went green on a manuscript whose
    # first-page footer was gone from the page (Aging_Well R1).
    #
    # Measured against the SOURCE, not against nothing: a part the
    # source does not reference either is being put back exactly as it
    # was, which is this function's whole contract. Requiring a
    # reference outright refuses a package that carries an unreferenced
    # part of its own — and every fixture that models a data store
    # without its `customXml/_rels/item1.xml.rels`. Nor is a target that
    # HAS no such rels part a dropped reference: a fragment assembled in
    # memory carries no relationship machinery at all, and this rescue
    # has to stay safe to attempt on one.
    held_by, now = _references(source), _references(parts)
    orphans = {n for n in missing
               if not _is_rels(n) and held_by.get(n) in parts
               and n not in now}
    orphans |= {n for n in missing if _HDR_FTR_RE.match(n)
                and _section_bound(source, n) and not _section_bound(parts, n)}
    if orphans:
        raise PackageError(
            "restored but referenced by nothing: " + ", ".join(sorted(orphans))
            + " — the part is in the package and Word will ignore it, which "
              "is the loss again with the parts gate now green. A header or "
              "footer also needs its reference in the section properties, "
              "and its section has to still be there to take it.")
    return missing


def _section_refs(xml: str) -> list[dict[tuple[str, str],
                                          tuple[str, int, int]]]:
    """Each section's header/footer references: ``(kind, type)`` -> the
    reference's ``r:id`` and its span in `xml`. An untyped reference is
    the schema's ``default``, as in :func:`_typed_ref`."""
    out: list[dict[tuple[str, str], tuple[str, int, int]]] = []
    for lo, hi in _section_spans(xml):
        refs: dict[tuple[str, str], tuple[str, int, int]] = {}
        for m in re.finditer(r"<w:(header|footer)Reference\b[^>]*/>",
                             xml[lo:hi]):
            rid = re.search(r'r:id="([^"]+)"', m.group(0))
            kind = re.search(r'w:type="([^"]*)"', m.group(0))
            if rid is not None:
                refs.setdefault(
                    (m.group(1), kind.group(1) if kind else "default"),
                    (rid.group(1), lo + m.start(), lo + m.end()))
        out.append(refs)
    return out


def _furniture_map(parts: Parts) -> list[dict[tuple[str, str], str]]:
    """Each section's header and footer PARTS by ``(kind, type)``."""
    doc = parts.get(DOCUMENT, b"").decode("utf-8", "replace")
    rels = parts.get(_DOC_RELS, b"").decode("utf-8", "replace")
    target: dict[str, str] = {}
    for m in re.finditer(r"<Relationship\b[^>]*/>", rels):
        rid, to = _ID_ANY_RE.search(m.group(0)), _TARGET_RE.search(m.group(0))
        if rid and to and not _external(m.group(0)):
            target[rid.group(1)] = _resolve(_DOC_RELS, to.group(1))
    return [{key: target[rid] for key, (rid, _lo, _hi) in refs.items()
             if rid in target}
            for refs in _section_refs(doc)]


_ID_ANY_RE = re.compile(r'\bId="([^"]*)"')
# the slash captured: `<mc:Fallback/>` is EMPTY, and a lazy run to the
# next `</mc:Fallback>` from it swallows the text between (review of
# ec8534e, 2026-11-28)
_FALLBACK_OPEN_RE = re.compile(r"<mc:Fallback\b[^>]*?(/?)>")
_FALLBACK_CLOSE = "</mc:Fallback>"


def _balanced_end(xml: str, open_re: re.Pattern[str], close: str,
                  start: int) -> int | None:
    """Where the element opened just before `start` ends (past its close
    tag), counting nested opens of the same element; None if it never
    does. `open_re`'s group 1 is the empty-element slash."""
    depth, pos = 1, start
    while depth:
        shut = xml.find(close, pos)
        if shut == -1:
            return None
        nested = open_re.search(xml, pos, shut)
        if nested is not None:
            depth += 0 if nested.group(1) else 1
            pos = nested.end()
            continue
        depth -= 1
        pos = shut + len(close)
    return pos


def _drop_fallbacks(xml: str) -> str:
    """`xml` without its ``mc:Fallback`` elements, empty and nested ones
    included."""
    out, pos = [], 0
    while (m := _FALLBACK_OPEN_RE.search(xml, pos)) is not None:
        out.append(xml[pos:m.start()])
        end = (m.end() if m.group(1)
               else _balanced_end(xml, _FALLBACK_OPEN_RE, _FALLBACK_CLOSE,
                                  m.end()))
        if end is None:                     # malformed; keep the rest
            out.append(xml[m.start():])
            return "".join(out)
        pos = end
    out.append(xml[pos:])
    return "".join(out)


def _furniture_print(blob: bytes) -> str:
    """What a header or footer PRINTS, as far as a comparison can say:
    its text, its field codes and how many pictures it holds.

    Not the bytes. Compare re-serialises every part it keeps (rsids,
    namespaces, run splits), so a byte test calls the same footer two
    footers. Nor a cached PAGE or DATE result
    (:func:`_xml.mask_volatile_fields`, the masking `compare` reads every
    part through): Compare carries the cached page number across
    (Month_of_birth R33, 2026-11-27), but a Word save does not, and with
    the cache kept every gate here went red over a page the field had
    last rendered on — or blind to a renamed footer whose cache had
    moved — where `compare` saw the same footer (review, 2026-12-15).
    """
    # A text box is written twice, the DrawingML shape and its VML
    # fallback; read once, "Official Use Only" printed as itself twice
    # (API7/8, VLI 6/7, measured 2026-11-28).
    xml = _drop_fallbacks(mask_volatile_fields(
        blob.decode("utf-8", "replace")))
    text = "".join(re.findall(r"<w:t\b[^>/]*>([^<]*)</w:t>", xml))
    codes = re.findall(r"<w:instrText\b[^>]*>([^<]*)</w:instrText>", xml)
    codes += re.findall(r'\bw:instr="([^"]*)"', xml)
    pictures = len(re.findall(r"<w:drawing\b|<w:pict\b", xml))
    return " ".join(f"{html.unescape(text)} | {' '.join(codes)} | "
                    f"{pictures}".split())


def _unrename_furniture(parts: Parts, source: Parts,
                        missing: list[str]) -> list[str]:
    """Undo Compare's RENAME of the header or footer it kept.

    Compare does not re-type the part it keeps; it renumbers it. Measured
    2026-11-27 on Month_of_birth R33 with a raw Compare of the clean copy
    against itself:

        source   even=footer1 (empty)  default=footer2 (PAGE)  first=footer3
        Compare  default=footer1 (PAGE)

    The part keeps its type and its content and takes the first free
    number, which here is a name the source gives the EVEN footer. Every
    rule that pairs parts by name then reads Compare's footer1 as the
    source's footer1: `restore_parts` could not carry the empty even
    footer back (the name was taken), and the reference repair moved
    Compare's default reference to `even`. So the batch printed the PAGE
    footer as its even footer, with every gate green.

    A part is taken to be a rename when Compare places it at a type the
    source gives to a part being restored, and it PRINTS what that part
    prints (:func:`_furniture_print`). Its reference is removed, because
    the restored part takes that type; and when the source has a part of
    its own under that name, the source's bytes replace Compare's — the
    content survives in the restored part — and the name is returned so
    the caller wires it like any other.

    Not done when either side gives the name a relationship part of its
    own (a header with a picture): those would need their media carried
    too, and `furniture_changes` then reports what is left instead of
    this guessing.

    Every section of Compare's that prints the part is judged, against
    what the source's section PRINTS (:func:`_inherited`) and against
    the bytes Compare wrote. Compare writes inherited references out, so
    a later section names the renamed part where the source states
    nothing; asked of the stated map, or of the source bytes the first
    section's turn had already put under that name, those references
    were no rename and stayed — pointing at the source's empty even
    footer, so every later section lost its page number (review,
    2026-12-15).
    """
    if DOCUMENT not in parts or DOCUMENT not in source:
        return []
    want = {n for n in missing if _HDR_FTR_RE.match(n)}
    if not want:
        return []
    src_map = _inherited(_furniture_map(source))
    compared = dict(parts)              # what Compare wrote, before any swap
    doc = parts[DOCUMENT].decode("utf-8")
    rels = parts.get(_DOC_RELS, b"").decode("utf-8", "replace")
    cuts: list[tuple[int, int]] = []
    freed: list[str] = []
    for at, refs in enumerate(_section_refs(doc)):
        if at >= len(src_map):
            break
        for key, (rid, lo, hi) in refs.items():
            held = next((_resolve(_DOC_RELS, t.group(1))
                         for m in re.finditer(r"<Relationship\b[^>]*/>", rels)
                         if (i := _ID_ANY_RE.search(m.group(0)))
                         and i.group(1) == rid
                         and (t := _TARGET_RE.search(m.group(0)))), None)
            owner = src_map[at].get(key)
            if (held is None or owner is None or owner == held
                    or owner not in want or held not in compared
                    or _furniture_print(compared[held])
                    != _furniture_print(source[owner])):
                continue
            own_rels = rels_name(held)
            if own_rels in parts or own_rels in source:
                continue
            cuts.append((lo, hi))
            if held in source and held not in want and held not in freed:
                parts[held] = source[held]
                freed.append(held)
    for lo, hi in sorted(cuts, reverse=True):
        doc = doc[:lo] + doc[hi:]
    if cuts:
        parts[DOCUMENT] = doc.encode("utf-8")
    return freed


def unrenumber_furniture(parts: Parts, source: Parts) -> list[str]:
    """Give the headers and footers Compare KEPT the source's names back.

    Compare renumbers every header and footer it keeps from 1, so a part
    sits under a name the source gives to another one. LI7 SIR-3
    (2026-12-13): the source's section 1 had even = footer1 (empty),
    default = footer2 (PAGE), first = footer3 (empty), and Compare
    dropped the empty even footer and kept the rest as footer1-4. Every
    rule that pairs parts by NAME then read wrong: the parts gate called
    footer3 LOST, and `[batch] carry` naming it restored nothing, because
    Compare had a footer3 — section 2's PAGE footer.

    A part is renamed to the source's part at the same section and type
    when the two print the same (:func:`_furniture_print`). The renames
    are applied together, as one permutation, and only where the new
    name is free or is itself being renamed away; the relationship
    Target and the content-type Override move with the part, and the
    section reference, which names the relationship, stays. Not done
    for a part with relationships of its own, nor when the two packages
    count different sections — the same two limits `_unrename_furniture`
    keeps. Mutates `parts`; returns ``"old -> new"`` per rename.

    Run it before :func:`restore_parts`, against the copy whose names
    the gates compare with: a name still missing afterwards is a part
    Compare dropped, and that is what the carry restores.
    """
    if DOCUMENT not in parts or DOCUMENT not in source:
        return []
    ours, theirs = _furniture_map(parts), _furniture_map(source)
    if len(ours) != len(theirs):
        return []
    wanted: dict[str, set[str]] = {}
    for mine, src in zip(ours, theirs, strict=True):
        for key, held in mine.items():
            owner = src.get(key)
            if owner is not None and owner != held:
                wanted.setdefault(held, set()).add(owner)
    rename = {held: next(iter(owners)) for held, owners in wanted.items()
              if len(owners) == 1 and held in parts
              and next(iter(owners)) in source
              and rels_name(held) not in parts
              and rels_name(next(iter(owners))) not in source
              and _furniture_print(parts[held])
              == _furniture_print(source[next(iter(owners))])}
    targets = Counter(rename.values())
    rename = {h: o for h, o in rename.items() if targets[o] == 1}
    while blocked := {h for h, o in rename.items()
                      if o in parts and o not in rename}:
        rename = {h: o for h, o in rename.items() if h not in blocked}
    if not rename:
        return []

    blobs = {held: parts.pop(held) for held in rename}
    for held, owner in rename.items():
        parts[owner] = blobs[held]
    rels = parts[_DOC_RELS].decode("utf-8")

    def _retarget(m: re.Match[str]) -> str:
        rel = m.group(0)
        to = _TARGET_RE.search(rel)
        if to is None or _external(rel):
            return rel
        owner = rename.get(_resolve(_DOC_RELS, to.group(1)))
        if owner is None:
            return rel
        leaf = posixpath.basename(to.group(1))
        new = to.group(1)[:len(to.group(1)) - len(leaf)] + (
            posixpath.basename(owner))
        return rel[:to.start(1)] + new + rel[to.end(1):]

    parts[_DOC_RELS] = re.sub(r"<Relationship\b[^>]*/>", _retarget,
                              rels).encode("utf-8")
    if _CONTENT_TYPES in parts:
        types = parts[_CONTENT_TYPES].decode("utf-8")
        override = {held: m.group(0) for held in rename
                    if (m := re.search(
                        rf'<Override\b[^>]*\bPartName="/{re.escape(held)}"'
                        r"[^>]*/>", types))}
        for entry in override.values():
            types = types.replace(entry, "", 1)
        types = _append_before_close(types, "</Types>", "".join(
            entry.replace(f'"/{held}"', f'"/{rename[held]}"')
            for held, entry in sorted(override.items())))
        parts[_CONTENT_TYPES] = types.encode("utf-8")
    return [f"{held} -> {owner}" for held, owner in sorted(rename.items())]


def furniture_changes(parts: Parts, source: Parts) -> list[str]:
    """Headers and footers `parts` prints differently from `source`.

    Section by section and type by type (default / even / first), what
    each referenced part PRINTS (:func:`_furniture_print`). Only a type
    `parts` references is judged: a header or footer it no longer has at
    all is a LOST part, and :func:`docxkit.package.missing_parts` already
    says so by name.

    The gate the name-based carry never had. Month_of_birth R33
    (2026-11-27) shipped a batch whose even footer was the PAGE footer,
    and the parts gate (every name present), reject-all (no header text
    in it) and `compare` (no header layer) were all green.
    """
    ours, theirs = _inherited(_furniture_map(parts)), _inherited(
        _furniture_map(source))
    if len(ours) != len(theirs):
        # Sections pair by position and nothing else (a sectPr has no
        # name), so with a section gained or lost every pairing after it
        # is a guess. That is the structure gate's finding, not this one.
        return []
    blank = _furniture_print(b"")
    out = []
    for at, refs in enumerate(ours):
        was = theirs[at] if at < len(theirs) else {}
        for (kind, kind_type), name in sorted(refs.items()):
            now = _furniture_print(parts.get(name, b""))
            held = was.get((kind, kind_type))
            then = (_furniture_print(source.get(held, b""))
                    if held is not None else blank)
            if now != then:
                out.append(f"section {at + 1}: {kind_type} {kind} prints "
                           f"{now!r} ({name}), the source's prints "
                           f"{then!r} ({held or 'none'})")
    return out


def renumbered_furniture(parts: Parts, baseline: Parts) -> list[str]:
    """Headers and footers missing by NAME whose every slot `parts` prints.

    The parts gate (:func:`docxkit.package.missing_parts`) pairs parts by
    file name, and Compare renumbers the headers and footers it keeps
    (:func:`_unrename_furniture`). So a baseline part can be served in
    the batch, slot for slot, by a part under another name, and the gate
    calls it LOST. LI7 SIR-2 (2026-12-11): the baseline's footer3 (the
    empty first footer of section 1) was served by Compare's footer2,
    and the gate stayed green only while an orphan on no page held the
    name. A paper could have a clean package or a green gate, not both.

    A name is returned when the baseline places it somewhere and every
    such slot (section by position, kind, type; inherited slots
    included, :func:`_inherited`) prints the same in `parts`
    (:func:`_furniture_print`). A slot `parts` lacks prints nothing, as
    :func:`furniture_changes` reads a slot the source lacks: AFI r10
    (2026-12-12) stated three EMPTY headers in section 1, Compare kept
    none, and the gate called all three LOST over pages that printed the
    same. A slot that prints otherwise keeps the part LOST, and so does
    a part the baseline places nowhere. With a section gained or lost no
    slot pairs, so nothing is returned.

    Not a role check for the names `parts` still has: the build's
    :func:`furniture_changes` asks that against the clean copy, the
    witness for what the batch should print. Against the baseline a
    deliberate footer edit is a real difference, not a defect.
    """
    ours = _inherited(_furniture_map(parts))
    theirs = _inherited(_furniture_map(baseline))
    if len(ours) != len(theirs):
        return []
    out: list[str] = []
    for name in sorted(n for n in baseline
                       if _HDR_FTR_RE.match(n) and n not in parts):
        then = _furniture_print(baseline[name])
        slots = [(at, key) for at, refs in enumerate(theirs)
                 for key, held in refs.items() if held == name]
        if slots and all(
                _furniture_print(parts.get(ours[at].get(key) or "", b""))
                == then for at, key in slots):
            out.append(name)
    return out


def _inherited(sections: list[dict[tuple[str, str], str]]
               ) -> list[dict[tuple[str, str], str]]:
    """What each section PRINTS, not what it states: a section with no
    reference of a type takes the previous section's. Compare writes the
    inherited references out explicitly — 13 of 94 batch pairs measured
    on 2026-11-27 (DSI, Aging_Well, Misconceptions) — so comparing the
    stated references called every one of them a footer from nowhere."""
    out: list[dict[tuple[str, str], str]] = []
    carried: dict[tuple[str, str], str] = {}
    for refs in sections:
        carried = {**carried, **refs}
        out.append(dict(carried))
    return out


@dataclass(frozen=True)
class Furniture:
    """One header or footer slot of one section, as Word lays it out.

    `stated` is False when the section names no part of this type and
    takes the previous section's (:func:`_inherited`). `shows` says
    whether Word prints the slot at all: an ``even`` part only with
    ``w:evenAndOddHeaders`` in the settings, a ``first`` part only with
    ``w:titlePg`` in that section. Month_of_birth's truth carried the
    PAGE footer as its even footer from R33 on (found 2026-11-28), and
    nothing showed on the page because even pages were off, which is
    why the map says so rather than leaving it to the reader.
    """

    section: int          # 1-based, in body order
    kind: str             # "header" | "footer"
    type: str             # "default" | "even" | "first"
    part: str             # "word/footer2.xml"
    stated: bool
    shows: bool
    prints: str           # :func:`_furniture_print`


_ON_OFF_FALSE = ("0", "false", "off")


def _switched_on(xml: str, tag: str) -> bool:
    """An OOXML on/off element: present, and not ``w:val`` 0/false/off."""
    # the slash captured: `<w:titlePg/>` is the usual, EMPTY form, and its
    # attributes are all this reads
    m = re.search(rf"<w:{tag}\b([^>]*?)(/?)>", xml)
    if m is None:
        return False
    val = re.search(r'w:val="([^"]*)"', m.group(1))
    return val is None or val.group(1).lower() not in _ON_OFF_FALSE


def furniture(parts: Parts) -> list[Furniture]:
    """Every section's header and footer slots: which part each prints
    and what that part holds. The map `docxkit inspect --furniture`
    prints. :func:`furniture_changes` (the build's gate) compares the
    same slots but not `shows`: a slot Word does not print is still
    judged there, because a build that moved a part into one has wired
    it wrong whether or not a page shows it. `compare`'s FURNITURE layer
    reads :func:`furniture_pages`, which does go by what prints.

    A reference to a part the package lacks is listed with ``prints``
    ``"(missing)"``: that is the shape a lost part leaves, and a map
    that dropped the row would hide it.
    """
    even, titles = _page_switches(parts)
    stated = _furniture_map(parts)
    out: list[Furniture] = []
    for at, refs in enumerate(_inherited(stated)):
        first = at < len(titles) and titles[at]
        for (kind, kind_type), name in sorted(refs.items()):
            out.append(Furniture(
                section=at + 1, kind=kind, type=kind_type, part=name,
                stated=(kind, kind_type) in stated[at],
                shows={"even": even, "first": first}.get(kind_type, True),
                prints=_prints_of(parts, name)))
    return out


def _prints_of(parts: Parts, name: str) -> str:
    blob = parts.get(name)
    return "(missing)" if blob is None else _furniture_print(blob)


def _page_switches(parts: Parts) -> tuple[bool, list[bool]]:
    """Whether even pages have furniture of their own (a document-wide
    setting), and whether each section gives its first page its own
    (``w:titlePg``, which belongs to its section and is not inherited)."""
    doc = parts.get(DOCUMENT, b"").decode("utf-8", "replace")
    settings = parts.get("word/settings.xml", b"").decode("utf-8", "replace")
    return (_switched_on(settings, "evenAndOddHeaders"),
            [_switched_on(live_section(doc[lo:hi]), "titlePg")
             for lo, hi in _section_spans(doc)])


def furniture_slots(
        parts: Parts) -> dict[str, frozenset[tuple[int, str, str]]]:
    """Each header and footer part by the slots it fills: ``(section,
    kind, type)``, sections counted from 0 and read as Word prints them
    (:func:`_inherited`), so a section that states nothing still names
    the part it takes from the one before.

    The identity a header or footer has. Its NAME is not one: Word
    renames them on save, and LFP_Inflows' short note (2026-12-07) came
    back with the page-number footer moved from ``footer1`` to
    ``footer2`` and an empty even-page footer in ``footer1`` — so a
    pairing by name compared the page number with a blank page and
    reported the untouched footer as deleted and added. A part no section
    references has no slots and is absent here."""
    slots: dict[str, set[tuple[int, str, str]]] = {}
    for at, refs in enumerate(_inherited(_furniture_map(parts))):
        for (kind, kind_type), name in refs.items():
            slots.setdefault(name, set()).add((at, kind, kind_type))
    return {name: frozenset(s) for name, s in slots.items()}


def furniture_pages(parts: Parts) -> list[dict[tuple[str, str], str]]:
    """What each section's pages PRINT, as a reader turning them sees it:
    ``(kind, page)`` -> :func:`_furniture_print`, for the pages
    ``default`` (an odd page), ``even`` and ``first``.

    Not the slots. An even page prints the DEFAULT part unless even pages
    are switched on, and then prints the even part, or nothing when the
    section has none; a first page likewise with ``w:titlePg``. So the
    PAGE footer parked in Month_of_birth's even slot changes nothing
    here until someone switches even pages on, and switching them on
    changes every even page at once: both are what a reader would see.
    """
    even, titles = _page_switches(parts)
    blank = _furniture_print(b"")
    out: list[dict[tuple[str, str], str]] = []
    for at, refs in enumerate(_inherited(_furniture_map(parts))):
        page: dict[tuple[str, str], str] = {}
        for kind in ("header", "footer"):
            default = refs.get((kind, "default"))
            prints = {"default": default,
                      "even": refs.get((kind, "even")) if even else default,
                      "first": (refs.get((kind, "first"))
                                if at < len(titles) and titles[at]
                                else default)}
            for kind_type, name in prints.items():
                page[kind, kind_type] = (blank if name is None
                                         else _prints_of(parts, name))
        out.append(page)
    return out


#: What a section states about its PAGES, read per attribute: the
#: element, and the attributes of it that change what prints. `docGrid`
#: and `printerSettings` are left out — Word rewrites the first on save
#: and the second names a driver, and neither moves a word.
_SECTION_PROPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("type", ("val",)),
    ("pgSz", ("w", "h", "orient")),
    ("pgMar", ("top", "right", "bottom", "left", "header", "footer",
               "gutter")),
    ("pgNumType", ("start", "fmt")),
    ("cols", ("num", "space")),
    ("vAlign", ("val",)),
)

#: Values that print the same as not stating them, folded to absent.
#: Measured before the SECTIONS layer gated (2026-12-14, 240 version
#: pairs): 5 of the 11 pairs it flagged differed only by Word writing
#: these out on a save — `cols space 720` and `pgMar gutter 0` on three
#: sections of one model, `orient portrait` stated in one version and
#: not the next. A section that does not state them gets these.
_SECTION_DEFAULTS = {
    "type val": "nextPage", "pgSz orient": "portrait",
    "pgMar gutter": "0", "pgMar header": "720", "pgMar footer": "720",
    "cols num": "1", "cols space": "720", "vAlign val": "top",
    "pgNumType fmt": "decimal",
}


def section_properties(parts: Parts) -> list[dict[str, str]]:
    """Every section's page geometry and switches, in body order:
    ``{"pgSz w": "11906", "pgSz orient": "landscape", "titlePg": "on",
    ...}``, attribute by attribute, rId-free.

    What `compare`'s SECTIONS layer and the redline gates read. A
    section's size, orientation, margins, start, numbering and first-page
    switch are none of them characters, so until 2026-12-14 no gate saw
    one change: AFI r14 built a redline whose last section's "different
    first page" was wrong in both views, and `tracked.build` and
    `revision validate` passed it (backlog S1). The header and footer
    REFERENCES are left to :func:`furniture_pages`, which says what they
    print; a reference names a part, and Word renames parts on save.

    A value equal to what Word assumes when nothing is stated is folded
    to absent (:data:`_SECTION_DEFAULTS`): Word writes several of them
    out on a save, and reporting ``orient portrait`` against nothing
    reports a page that did not change. The old properties a
    ``w:sectPrChange`` keeps are not read; an accepted or rejected view
    has none left.
    """
    doc = parts.get(DOCUMENT, b"").decode("utf-8", "replace")
    out: list[dict[str, str]] = []
    for lo, hi in _section_spans(doc):
        sect = live_section(doc[lo:hi])
        props: dict[str, str] = {}
        for tag, attrs in _SECTION_PROPS:
            # Its attributes, of either form: the slash captured, since
            # every one of these is written empty and nothing is paired.
            m = re.search(rf"<w:{tag}\b([^>]*?)(/?)>", sect)
            if m is None:
                continue
            for attr in attrs:
                val = re.search(rf'\bw:{attr}="([^"]*)"', m.group(1))
                key = f"{tag} {attr}"
                if (val is not None
                        and _SECTION_DEFAULTS.get(key) != val.group(1)):
                    props[key] = val.group(1)
        if _switched_on(sect, "titlePg"):
            props["titlePg"] = "on"
        out.append(props)
    return out


def _put_back(parts: Parts, name: str, xml: str,
              fixed: str) -> None:
    """Store a part's repaired text; leave an untouched part's bytes alone.

    Three chores in this module wrote those two lines out for themselves.
    """
    if fixed != xml:
        parts[name] = fixed.encode("utf-8")


def _first_opens(xml: str, tags: tuple[str, ...]) -> list[int]:
    """Where each of `tags` that `xml` holds first opens."""
    return [at for tag in tags if (at := xml.find(f"<w:{tag}")) != -1]


def _is_rels(name: str) -> bool:
    return name.startswith("_rels/") or "/_rels/" in name


def _external(entry: str) -> bool:
    """A relationship to a URL, which names no part of this package."""
    return 'TargetMode="External"' in entry


def _resolve(rels_part: str, target: str) -> str:
    """A relationship Target read as a PART NAME.

    A Target is relative to the folder of the part its rels file
    describes, which is the parent of the ``_rels`` folder it sits in:
    ``word/_rels/document.xml.rels`` resolves ``footer3.xml`` to
    ``word/footer3.xml`` and ``../customXml/item1.xml`` to
    ``customXml/item1.xml``.

    Reading the Target as a part name with ``../`` stripped answered the
    second form and only the second form, so every part under ``word/``
    — footers, headers, a lost ``footnotes.xml`` — sat in a hole where
    :func:`restore_parts` copied the file back and matched no
    relationship at all (Aging_Well R1, 2026-08-21).
    """
    # The SEPARATOR first. A Target may legally be written with
    # backslashes — some writers emit them on Windows — and
    # `_compare_read` normalises them while this did not, so one package
    # was read two ways: `compare` matched the relationship and every
    # `hygiene` operation that restores or strips a part did not.
    # Nothing here has been seen to write that spelling; what earns the
    # change is that two readers of one format had drifted apart.
    base = posixpath.dirname(posixpath.dirname(rels_part))
    flat = target.replace(chr(92), "/")
    return posixpath.normpath(posixpath.join(base, flat)).lstrip("/")


def _rid_for(rels_xml: str, rels_part: str, part: str) -> str | None:
    """The id of the relationship pointing at `part`, if there is one."""
    for m in re.finditer(r"<Relationship\b[^>]*/>", rels_xml):
        target = _TARGET_RE.search(m.group(0))
        rid = re.search(r'\bId="([^"]*)"', m.group(0))
        if (target is not None and rid is not None
                and not _external(m.group(0))
                and _resolve(rels_part, target.group(1)) == part):
            return rid.group(1)
    return None


def _references(parts: Parts) -> dict[str, str]:
    """Each part some relationship points at -> the rels part holding it."""
    hit: dict[str, str] = {}
    for name, blob in parts.items():
        if not _is_rels(name):
            continue
        for m in re.finditer(r"<Relationship\b[^>]*/>",
                             blob.decode("utf-8", "replace")):
            target = _TARGET_RE.search(m.group(0))
            if target is not None and not _external(m.group(0)):
                hit.setdefault(_resolve(name, target.group(1)), name)
    return hit


def _section_bound(pkg: Parts, part: str) -> bool:
    """Does the document's ``sectPr`` reach this header or footer?

    The relationship is not the whole reference. A footer with a
    relationship and no ``<w:footerReference>`` in the section
    properties is a part on disk that no page shows.
    """
    rid = _rid_for(pkg.get(_DOC_RELS, b"").decode("utf-8", "replace"),
                   _DOC_RELS, part)
    if rid is None:
        return False
    doc = pkg.get(DOCUMENT, b"").decode("utf-8", "replace")
    return re.search(rf'<w:(?:header|footer)Reference\b[^>]*'
                     rf'r:id="{re.escape(rid)}"', doc) is not None


# `_section_spans` is `_xml.section_spans`, the package's one section
# reader, which this module had to itself until 2026-12-15. Not
# `element_spans`, which deliberately skips a SELF-CLOSING element — an
# empty `<w:p/>` is a paragraph with no content and not the start of
# one — and for `w:sectPr` that skip is silent data loss: a section with
# every property left at its default is written `<w:sectPr/>`, is a
# section, and simply does not appear in the list. Pairing source to
# target BY POSITION across two lists that count differently is how a
# footer ends up wired to the wrong section, with the reference present,
# the orphan check satisfied, and the build reporting the part carried
# across. Nor are the old properties a `w:sectPrChange` keeps a section:
# counted as one, a Compare redline had a section more than its source
# and the furniture readers took the old `w:titlePg` (review of ec8534e,
# 2026-11-28).


def _typed_ref(block: str, kind: str, kind_type: str) -> re.Match[str] | None:
    """The section's existing reference of this KIND and TYPE, if any.

    An untyped reference (`kind_type` empty) is the schema's `default`,
    so the two spellings have to match each other: Word writes
    `w:type="default"` and a hand-built section often writes nothing,
    and a collision between those two is still a collision.
    """
    wanted = re.search(r'w:type="([^"]*)"', kind_type)
    want = wanted.group(1) if wanted else "default"
    for m in re.finditer(rf"<w:{kind}Reference\b[^>]*/>", block):
        found = re.search(r'w:type="([^"]*)"', m.group(0))
        if (found.group(1) if found else "default") == want:
            return m
    return None


def _part_of_rid(parts: Parts, ref: str) -> str | None:
    """Which part a `<w:…Reference r:id="rIdN"/>` reaches, in `parts`."""
    rid = re.search(r'r:id="([^"]+)"', ref)
    if rid is None:
        return None
    rels = parts.get(_DOC_RELS, b"").decode("utf-8")
    for m in re.finditer(r"<Relationship\b[^>]*/>", rels):
        got = re.search(r'\bId="([^"]*)"', m.group(0))
        target = _TARGET_RE.search(m.group(0))
        if got and target and got.group(1) == rid.group(1):
            return _resolve(_DOC_RELS, target.group(1))
    return None


def _source_type(src: str, src_rels: str, spans: list[tuple[int, int]],
                 at: int, *, kind: str, part: str | None) -> str:
    """The `w:type=` the SOURCE section gives this part, as an attribute.

    Empty when the source does not place it in that section at all —
    which is the reference Compare invented, and the caller drops it.
    """
    if part is None or at >= len(spans):
        return ""
    rid = _rid_for(src_rels, _DOC_RELS, part)
    if rid is None:
        return ""
    lo, hi = spans[at]
    m = re.search(rf'<w:{kind}Reference\b[^>]*r:id="{rid}"[^>]*/>',
                  src[lo:hi])
    if m is None:
        return ""
    found = re.search(r'w:type="([^"]*)"', m.group(0))
    return f' w:type="{found.group(1)}"' if found else ' w:type="default"'


def _restore_section_references(parts: Parts,
                                source: Parts,
                                missing: list[str],
                                rid_for: dict[str, str]) -> None:
    """Put a restored header's or footer's ``sectPr`` reference back.

    Restoring the part and its relationship is not enough for these two:
    a footer reaches the page through a ``<w:footerReference>`` in the
    SECTION properties, and Compare drops that alongside the part.
    Nothing else can put it back — a rescue that leaves the file in the
    package and the reference out of the sectPr looks exactly like a
    success and prints exactly like one.

    The type (default / even / first) is recoverable, because the source
    document's own sectPr still says it. Sections are paired by
    POSITION, which is the only pairing available: a sectPr carries no
    name. A target with fewer sections than the source is left alone and
    the part is reported orphaned by the caller.
    """
    doc = DOCUMENT
    if doc not in parts or doc not in source:
        return
    want = [n for n in missing if _HDR_FTR_RE.match(n) and n in rid_for]
    if not want:
        return
    src, out = source[doc].decode("utf-8"), parts[doc].decode("utf-8")
    src_rels = source.get(_DOC_RELS, b"").decode("utf-8")
    src_sects = _section_spans(src)
    # Newest first, so an earlier section's insertion cannot move a later
    # section's offsets out from under the next edit.
    inserts: list[tuple[int, int, str]] = []
    for name in want:
        rid = _rid_for(src_rels, _DOC_RELS, name)
        if rid is None:
            continue
        for m in re.finditer(
                rf'<w:(header|footer)Reference\b[^>]*r:id="{rid}"[^>]*/>',
                src):
            kind = m.group(1)
            at = next((i for i, (lo, hi) in enumerate(src_sects)
                       if lo <= m.start() < hi), None)
            sects = _section_spans(out)
            if at is None or at >= len(sects):
                continue
            type_m = re.search(r'w:type="([^"]*)"', m.group(0))
            kind_type = f' w:type="{type_m.group(1)}"' if type_m else ""
            lo, hi = sects[at]
            block = out[lo:hi]
            entry = (f'<w:{kind}Reference{kind_type} '
                     f'r:id="{rid_for[name]}"/>')
            # Does the target section already carry this KIND and TYPE,
            # pointing somewhere else? Compare does not only drop parts:
            # it RE-TYPES the one it keeps. Measured 2026-08-29 on
            # Life_Expectancy's round 2 —
            #
            #   baseline  even=footer1  default=footer2  first=footer3
            #   batch     default=footer1               first=footer3
            #
            # so restoring footer2 as `default` APPENDED a second
            # default reference beside the re-typed footer1. Two default
            # footers in one section: the promoted proposal printed its
            # page number twice on every page and ran 45 pages where the
            # baseline runs 41, with every gate green — the parts gate
            # asks whether the file is present, and `compare` does not
            # open a footer's fields.
            #
            # The invariant is that a batch's page furniture is the
            # BASELINE's page furniture, so the stale reference is moved
            # to the type the baseline gives its part rather than left
            # to collide. A part the baseline does not place in this
            # section at all loses the reference outright: it is one
            # Compare invented.
            #
            # "Re-types" was the reading of 2026-08-29 and the measurement
            # of 2026-11-27 contradicts it: Compare keeps the type and
            # RENAMES the part (`_unrename_furniture`, which runs first
            # and takes that case away from this one). What is left here
            # is a part whose content matches the source part of its own
            # name, for which moving it to that part's type is right
            # whichever way it got there.
            stale = _typed_ref(block, kind, kind_type)
            if stale is not None:
                held = _part_of_rid(parts, stale.group(0))
                if held == name:
                    continue                # already right; idempotent
                was = _source_type(src, src_rels, src_sects, at,
                                   kind=kind, part=held)
                inserts.append(
                    (lo + stale.start(), lo + stale.end(),
                     re.sub(r'\s*w:type="[^"]*"', "", stale.group(0), count=1)
                     .replace(f"<w:{kind}Reference",
                              f"<w:{kind}Reference{was}", 1)
                     if was else ""))
            if block.endswith("/>"):
                # An EMPTY section, which has no inside to insert into:
                # it is opened up around the reference. `<w:sectPr/>` and
                # `<w:sectPr></w:sectPr>` are the same section, and a
                # reference has to go in one as readily as the other.
                inserts.append((hi - 2, hi, f">{entry}</w:sectPr>"))
                continue
            last = None
            for r in _SECT_REF_RE.finditer(block):
                last = r
            opens = re.match(r"<w:sectPr\b[^>]*>", block)
            assert opens is not None
            at_in = lo + (last.end() if last else opens.end())
            inserts.append((at_in, at_in, entry))
    # Newest first, so an earlier edit cannot move a later one's offsets.
    for lo, hi, entry in sorted(inserts, reverse=True):
        out = out[:lo] + entry + out[hi:]
    parts[doc] = out.encode("utf-8")


#: The element Word actually READS for Track Changes. Not the schema's
#: `w:trackChanges`: writing that leaves Word reporting Track Changes
#: OFF, with no error and no complaint about an unknown element —
#: measured twice, in two sessions. In `CT_Settings` order it sits after
#: `w:revisionView` and before `w:defaultTabStop`.
_TRACK = "<w:trackRevisions/>"
#: The element in ANY spelling, and ON: CT_OnOff reads `w:val="true"` and
#: `<w:trackRevisions />` as on, and 0/false/off as off. Asked for the
#: exact string `_TRACK`, a baseline that spelled it otherwise (3 of
#: 2,954 corpus settings parts) lost it across the rebuild, and a part
#: already stating it — on in another spelling, or OFF (12 of them) — got
#: a second element beside the first (2026-09-17).
_TRACK_ANY_RE = re.compile(r"<w:trackRevisions\b[^>]*/>")
_TRACK_ON_RE = re.compile(
    r'<w:trackRevisions\b(?![^>]*\bw:val="(?:0|false|off)")[^>]*/>')
_SETTINGS = "word/settings.xml"
#: `CT_Settings` is a SEQUENCE, and Word refuses a settings part whose
#: children are out of order — so the position is decided by both
#: neighbours, not by a handful of elements to sit after.
#:
#: The old list had four entries and one of them was on the wrong side:
#: `w:documentProtection` FOLLOWS `w:trackChanges` in the sequence, so
#: "insert after it" put the element out of order in the commonest
#: shape there is. It also named none of `proofState`,
#: `attachedTemplate` or `mailMerge`, so a settings part carrying those
#: and nothing from the list got `w:trackRevisions` inserted FIRST,
#: ahead of them. Measured on all four shapes: only a lone
#: `w:revisionView` — the case the test pinned — came out right.
_BEFORE_TRACK = (
    "writeProtection", "view", "zoom", "removePersonalInformation",
    "removeDateAndTime", "doNotDisplayPageBoundaries",
    "displayBackgroundShape", "printPostScriptOverText",
    "printFractionalCharacterWidth", "printFormsData",
    "embedTrueTypeFonts", "embedSystemFonts", "saveSubsetFonts",
    "saveFormsData", "mirrorMargins", "alignBordersAndEdges",
    "bordersDoNotSurroundHeader", "bordersDoNotSurroundFooter",
    "gutterAtTop", "hideSpellingErrors", "hideGrammaticalErrors",
    "activeWritingStyle", "proofState", "formsDesign", "attachedTemplate",
    "linkStyles", "stylePaneFormatFilter", "stylePaneSortMethod",
    "documentType", "mailMerge", "revisionView",
)
_AFTER_TRACK = (
    "doNotTrackMoves", "doNotTrackFormatting", "documentProtection",
    "autoFormatOverride", "styleLockTheme", "styleLockQFSet",
    "defaultTabStop", "autoHyphenation", "consecutiveHyphenLimit",
    "hyphenationZone", "doNotHyphenateCaps", "showEnvelope",
    "summaryLength", "clickAndTypeStyle", "defaultTableStyle",
    "evenAndOddHeaders", "bookFoldRevPrinting", "bookFoldPrinting",
    "bookFoldPrintingSheets", "drawingGridHorizontalSpacing",
    "drawingGridVerticalSpacing", "displayHorizontalDrawingGridEvery",
    "displayVerticalDrawingGridEvery", "characterSpacingControl",
    "noPunctuationKerning", "printTwoOnOne", "strictFirstAndLastChars",
    "savePreviewPicture", "doNotValidateAgainstSchema",
    "saveInvalidXml", "ignoreMixedContent", "alwaysShowPlaceholderText",
    "doNotDemarcateInvalidXml", "saveXmlDataOnly", "useXSLTWhenSaving",
    "showXMLTags", "alwaysMergeEmptyNamespace", "updateFields",
    "footnotePr", "endnotePr", "compat", "docVars", "rsids",
    "attachedSchema", "themeFontLang", "clrSchemeMapping",
    "doNotIncludeSubdocsInStats", "doNotAutoCompressPictures",
    "forceUpgrade", "captions", "readModeInkLockDown", "smartTagType",
    "shapeDefaults", "doNotEmbedSmartTags", "decimalSymbol",
    "listSeparator",
)


def keep_tracking(parts: Parts, source: Parts) -> bool:
    """Carry `<w:trackRevisions/>` across a Compare that dropped it.

    Word's Compare writes a fresh `settings.xml`, so a batch that turned
    Track Changes ON — because the paper had never set it and the
    author's own typing was therefore not being recorded — hands back a
    manuscript with it OFF again. The author then edits a "tracked"
    document and nothing is tracked, which is the quietest way to lose
    an author round: their edits arrive as ordinary text and the next
    reject-all cannot separate them.

    True when it had to put the element back. `source` is the document
    whose setting is being preserved — the baseline the redline was
    built from.
    """
    if _TRACK_ON_RE.search(parts.get(_SETTINGS, b"").decode("utf-8",
                                                            "replace")):
        return False
    if not _TRACK_ON_RE.search(source.get(_SETTINGS, b"").decode("utf-8",
                                                                 "replace")):
        return False
    # An element stating it OFF goes first: carried back means ON, once.
    xml = _TRACK_ANY_RE.sub("", parts.get(_SETTINGS, b"").decode("utf-8",
                                                                  "replace"))
    if not xml:
        return False
    # After the elements that precede it in CT_Settings, or first in the
    # body if none of them is there. Order is not decoration: Word
    # refuses a settings part whose children are out of sequence.
    opened = re.search(r"<w:settings\b[^>]*>", xml)
    if opened is None:
        return False
    shut = xml.rfind("</w:settings>")
    body = (opened.end(), shut if shut != -1 else len(xml))

    # After everything that PRECEDES it and before anything that
    # FOLLOWS. Either bound alone gets it wrong: a part with only
    # followers takes the element first, and a part with only
    # predecessors takes it last, and both are what real settings look
    # like.
    after = max([body[0]] + [xml.index(">", at) + 1
                             for at in _first_opens(xml, _BEFORE_TRACK)])
    before = min([body[1], *_first_opens(xml, _AFTER_TRACK)])
    # A document whose own children are already out of sequence is not
    # this function's to repair; the follower wins, because inserting
    # after one is the arrangement Word refuses.
    at = min(after, before)
    parts[_SETTINGS] = (xml[:at] + _TRACK + xml[at:]).encode("utf-8")
    return True


#: `w:revisionView` in either spelling Word writes: empty, or opened and
#: closed with nothing inside.
_REVISION_VIEW_RE = re.compile(
    r"<w:revisionView\b[^>]*?(?:/>|>\s*</w:revisionView>)")
_VIEW_RE = re.compile(r"<w:view\b[^>]*?(?:/>|>\s*</w:view>)")


def hidden_markup(parts: Parts) -> str:
    """The `w:revisionView` that hides something on open, or "".

    A redline exists to SHOW its revisions. `w:revisionView` with any of
    `w:markup`, `w:insDel`, `w:formatting`, `w:comments` or `w:inkAnnotations`
    off opens the file with that layer hidden, and a reader sees a
    manuscript that looks clean while the package holds thousands of
    marks (FLOPsExport L3, 2026-11-25: 3,670 `w:ins`, opened as nothing).
    No text gate can see it, and neither can a PDF export of the default
    view — it is a setting, not content.
    """
    xml = parts.get(_SETTINGS, b"").decode("utf-8", "replace")
    m = _REVISION_VIEW_RE.search(xml)
    if m is None:
        return ""
    off = re.search(r'\bw:(?:markup|insDel|formatting|comments|'
                    r'inkAnnotations)="(?:0|false|off)"', m.group(0))
    return m.group(0) if off else ""


def show_markup(parts: Parts, source: Parts) -> list[str]:
    """Open a redline the way a redline is read: markup shown.

    Word's Compare result is put in Draft view with markup hidden while
    `tracked.build` works on it — balloon layout is pure cost — and Word
    serialises that WINDOW state into the extracted `settings.xml`:
    ``<w:revisionView w:markup="0"/>`` and ``<w:view w:val="normal"/>``,
    in neither input. Measured on a two-paragraph probe pair, 2026-11-25:
    both elements, every build. Why a FLOPsExport build of 2026-11-15
    carried neither was not found, which is the reason this repairs the
    package rather than the COM window — it holds whatever Word decided
    to persist.

    `w:revisionView` goes whatever it says, since a redline that hides a
    layer is never what is meant; `w:view` is taken from `source`, the
    clean document, or dropped if that has none (Print Layout, Word's
    default). Mutates `parts`; returns one line per element changed.
    """
    xml = parts.get(_SETTINGS, b"").decode("utf-8", "replace")
    if not xml:
        return []
    done: list[str] = []
    if (m := _REVISION_VIEW_RE.search(xml)) is not None:
        xml = xml[:m.start()] + xml[m.end():]
        done.append(f"settings.xml: {m.group(0)} removed (the redline "
                    f"opened with its markup hidden)")
    want = _VIEW_RE.search(source.get(_SETTINGS, b"").decode("utf-8",
                                                              "replace"))
    have = _VIEW_RE.search(xml)
    if have is not None and (want is None or want.group(0) != have.group(0)):
        new = want.group(0) if want is not None else ""
        xml = xml[:have.start()] + new + xml[have.end():]
        done.append(f"settings.xml: {have.group(0)} -> "
                    f"{new or 'none (Print Layout)'}")
    if done:
        parts[_SETTINGS] = xml.encode("utf-8")
    return done


def dedupe_comments(parts: Parts) -> list[str]:
    """Drop a comment that says the same thing twice, and say which.

    Compare does not MERGE a comment present in both inputs: the
    baseline has the author's note because they wrote it, the clean
    master has it because an earlier round restored one Compare had
    dropped, and the redline hands the author their own note duplicated
    on the same table with no way to tell which copy to resolve (Word
    confirms `Comments.Count = 2`). Neither input is wrong, which is why
    this belongs to the build.

    Matched on **author plus whitespace-collapsed text, in one
    paragraph**. Never on id, which Compare renumbers; never on the
    exact anchor, since the two copies land on different runs of one
    paragraph — but on the PARAGRAPH, since a classified build gives
    many paragraphs the same reason under one author, and kept through a
    baseline those were cut to one per reason, anchors and all, by the
    next round (review of 2026-10-24). A copy with no anchor is the same
    note as any other.

    **The dropped copy's ANCHORS go with it**, from every text-bearing
    part: `commentRangeStart`, `commentRangeEnd`, and the whole run
    holding `commentReference` — the run, because a bare `<w:r>` left
    with only its `rPr` renders as nothing and is a second kind of
    litter. A reference pointing at a comment that no longer exists is
    what Word calls "the file appears to be corrupted", and it refuses
    the WHOLE document (found on Health Capacity to Work, 2026-08-24,
    bisected to the commit that wired this into `tracked.build`).

    That half was missing from the port. The paper script this
    generalises has a `strip()` beside its `duplicates()`, and only
    `duplicates()` came across — so the function was correct about the
    part it edited and silent about the one that breaks.

    The `commentsExtended` / `commentsIds` / `commentsExtensible`
    entries for the dropped copy are left orphaned, and that is safe:
    they key off paragraph ids, and Word opens, counts and threads the
    survivor correctly. Verified in Word rather than assumed — and worth
    saying plainly that the verification covered those three satellite
    parts and never looked at `document.xml`. A claim of Word
    verification sitting above a defect is worse than no claim.
    """
    return [_comment_note(key) for key in _dedupe_comment_keys(parts)]


def _dedupe_comment_keys(parts: Parts) -> list[tuple[str, str]]:
    """:func:`dedupe_comments`, answering with the FULL key of each
    dropped copy rather than its 60-character name — what a caller needs
    to ask where the copy came from without two notes that share a
    prefix reading as one."""
    xml = parts.get(COMMENTS, b"").decode("utf-8", "replace")
    if not xml:
        return []
    dropped: list[tuple[str, str]] = []
    gone: list[str] = []
    seen: dict[tuple[str, str], set[int | None]] = {}
    where = _comment_paragraphs(parts.get(DOCUMENT, b"").decode(
        "utf-8", "replace"))
    out, at = [], 0
    # `(?<!/)>` — the guard PARA_RE and RUN_RE both carry, for the same
    # reason. CT_Comment's block content is optional, so an EMPTY
    # comment is written `<w:comment w:id="2" w:author="A"/>` and
    # without the guard one match opens on it and closes on the NEXT
    # comment's `</w:comment>`. That match then carries two comments'
    # text and one of their ids: the pair reads as a duplicate, both
    # definitions are cut, and `gone` collects only the id it found —
    # so the OTHER comment's anchors stay in the body pointing at a
    # definition that no longer exists. A dangling `commentReference`
    # is what Word calls "unreadable content", which is the failure
    # this function's anchor sweep was added to prevent, arriving
    # through a different door.
    for m in _COMMENT_RE.finditer(xml):
        key = _comment_key(m.group(0))
        cid = re.search(r'w:id="(\d+)"', m.group(0))
        here = where.get(cid.group(1)) if cid else None
        places = seen.get(key)
        if places is not None and key[1] and (
                here is None or None in places or here in places):
            dropped.append(key)
            if cid:
                gone.append(cid.group(1))
            out.append(xml[at:m.start()])
            at = m.end()
            continue
        seen.setdefault(key, set()).add(here)
    if not dropped:
        return []
    out.append(xml[at:])
    parts[COMMENTS] = "".join(out).encode("utf-8")
    _drop_comment_anchors(parts, gone)
    return dropped


def _comment_paragraphs(doc: str) -> dict[str, int]:
    """Comment id -> the offset of the paragraph its anchor opens in:
    the last ``w:p`` to open before its range start, else its reference
    mark."""
    opens = [m.start() for m in P_TAG_RE.finditer(doc)
             if m.group(0) != "</w:p>" and not m.group(1)]
    marks = sorted([*COMMENT_RANGE_START_RE.finditer(doc),
                    *COMMENT_REFERENCE_RE.finditer(doc)],
                   key=lambda m: (m.re is COMMENT_REFERENCE_RE, m.start()))
    out: dict[str, int] = {}
    for m in marks:
        if m.group(1) not in out:
            i = bisect.bisect_right(opens, m.start()) - 1
            out[m.group(1)] = opens[i] if i >= 0 else -1
    return out


# `(?<!/)>` — the guard PARA_RE and RUN_RE both carry; see the note in
# `dedupe_comments` for what an EMPTY comment does without it.
_COMMENT_RE = re.compile(r"<w:comment\b[^>]*(?<!/)>.*?</w:comment>",
                         re.DOTALL)


def _comment_key(comment_xml: str) -> tuple[str, str]:
    """What makes two comments the SAME note: author and collapsed text.

    Through `visible_text`, not a bare `w:t` scrape: one copy written by
    the author's Word and one restored by an earlier round from another
    writer differ in ESCAPING — `&quot;` against a literal `"` — and two
    spellings of one note are the duplicate `dedupe_comments` exists to
    find, not two notes.
    """
    author = re.search(r'w:author="([^"]*)"', comment_xml)
    return (author.group(1) if author else "",
            " ".join(visible_text(comment_xml).split()))


def _comment_note(key: tuple[str, str]) -> str:
    """How a de-duplicated comment is NAMED in a report."""
    return f"{key[0]}: {key[1][:60]}"


def _comment_counts(parts: Parts) -> Counter[tuple[str, str]]:
    """How many times a package holds each comment, by the key
    `dedupe_comments` reads — so a caller can ask where a dropped copy
    CAME from with the same reading of what makes two comments one."""
    xml = parts.get(COMMENTS, b"").decode("utf-8", "replace")
    return Counter(key for key in map(
        _comment_key, (m.group(0) for m in _COMMENT_RE.finditer(xml)))
        if key[1])


def _drop_comment_anchors(parts: Parts, ids: list[str]) -> None:
    """Remove every anchor for `ids` from the text-bearing parts.

    Three things per id, and the third is a RUN rather than an element:
    the reference sits inside a run of its own, and deleting only the
    `<w:commentReference/>` leaves a `<w:r>` carrying nothing but its
    `rPr`, which renders as nothing and is litter of a second kind.

    Every text part, not `document.xml`: a comment can be anchored in a
    footnote, and an endnote is where several journals put the whole
    apparatus.
    """
    if not ids:
        return
    # ONE pass over each part for ALL the ids. The loops used to nest
    # the other way round, so N duplicate comments meant N decodes of
    # every text part and 2N runs of the tempered-lookahead pattern
    # below, which is the costliest regex in this module. Measured at
    # 71 ms for forty ids on a small body — nobody was waiting on it.
    # What earns the change is that the shape invites being copied.
    #
    # Any spelling of an anchor: another producer closes it ` />` or
    # gives a range `w:displacedByCustomXml` after the id, and an exact
    # `w:id="…"/>` left those behind pointing at a dropped comment. And
    # `(?<!/)>` on the run: `<w:r w:rsidR="…"/>` is an EMPTY run, and taken
    # as the reference run's open tag the cut ran from it across whatever
    # lay between — a paragraph boundary, merging two paragraphs
    # (2026-09-17).
    which = "|".join(re.escape(cid) for cid in ids)
    anchor = re.compile(rf'<w:commentRange(?:Start|End)\b[^>]*'
                        rf'\bw:id="(?:{which})"[^>]*/>')
    reference = re.compile(
        rf"<w:r(?: [^>]*)?(?<!/)>(?:(?!</w:r>).)*?"
        rf'<w:commentReference\b[^>]*\bw:id="(?:{which})"[^>]*/>'
        rf"(?:(?!</w:r>).)*?</w:r>", re.DOTALL)
    for name, xml in text_parts(parts):
        _put_back(parts, name, xml, reference.sub("", anchor.sub("", xml)))


def carry_properties(parts: Parts, source: Parts,
                     tags: tuple[str, ...] = CARRIED_PROPERTIES) -> list[str]:
    """Copy what a document says about ITSELF across a rebuild.

    :func:`restore_parts` one level down. Word's Compare regenerates
    ``docProps/core.xml`` holding only ``lastModifiedBy``, ``revision``,
    ``created`` and ``modified`` — so the part is present, the part-level
    check is satisfied, and ``dc:title``, ``dc:creator``, ``dc:subject``
    and ``cp:keywords`` are gone. LI7's title was set on 2026-08-08 in a
    batch of its own, because Word, Explorer and PDF export were all
    falling back on the filename; it was missing again by 2026-08-11 and
    nobody saw it for four days. Metadata is not tracked-changeable, so
    there is no revision to reject and no text, link or format layer that
    looks at ``docProps`` — only a carry or a warning can catch it.

    Copying the PART wholesale is what this deliberately does not do:
    ``core.xml``'s ``modified`` and ``revision`` belong to the file being
    written, and a redline stamped with its source's save time is a
    worse defect than an untitled one. Hence field by field, and only
    the fields in :data:`CARRIED_PROPERTIES`.

    A value already present is left alone — the target's is the newer
    one, and this is a rescue, not a sync. The part is REBUILT if it is
    missing entirely (Flat OPC carries no ``docProps`` at all), with its
    content-type override and a package relationship on a free id.

    Mutates `parts`; returns the tags carried.
    """
    wanted = {tag: value for tag in tags
              if (value := core_property(source, tag))
              and not core_property(parts, tag)}
    if not wanted:
        return []

    if CORE_PART not in parts:
        parts[CORE_PART] = _EMPTY_CORE.encode("utf-8")
        if _CONTENT_TYPES in parts:
            types = parts[_CONTENT_TYPES].decode("utf-8")
            if f'PartName="/{CORE_PART}"' not in types:
                parts[_CONTENT_TYPES] = _append_before_close(
                    types, "</Types>", _CORE_CT).encode("utf-8")
        if _PKG_RELS in parts:
            rels = parts[_PKG_RELS].decode("utf-8")
            if f'Target="{CORE_PART}"' not in rels:
                entry = (f'<Relationship Id="{_free_rid(rels, "")}" '
                         f'Type="{_CORE_REL_TYPE}" Target="{CORE_PART}"/>')
                parts[_PKG_RELS] = _append_before_close(
                    rels, "</Relationships>", entry).encode("utf-8")

    return [tag for tag, value in wanted.items()
            if set_core_property(parts, tag, value)]


# ------------------------------------------------------------- smarten ------

# w:t ONLY: m:t is mathematics, where a straight quote is a prime and
# "fixing" it corrupts the formula; w:delText is someone's tracked
# deletion, not ours to retypeset; w:instrText is field code.
_WT_RE = T_PARTS_RE                    # the shared definition


@dataclass
class SpacingReport:
    """What :func:`table_spacing` set, and what it deliberately did not."""

    spaced: list[str] = field(default_factory=list)     # got `before`
    notes: list[str] = field(default_factory=list)      # corrected to 0
    skipped: list[str] = field(default_factory=list)    # and why

    def format(self) -> str:
        lines = [(f"paragraphs spaced {len(self.spaced)}, "
                  f"notes pinned {len(self.notes)}, "
                  f"skipped {len(self.skipped)}")]
        lines += [f"  skipped: {s}" for s in self.skipped]
        return "\n".join(lines)


def _is_note(text: str) -> bool:
    return text.lstrip().startswith(NOTE_LEADS)


def _is_heading(para_xml: str) -> bool:
    """Is this paragraph styled as a heading — NOW.

    Through `_live_ppr`, for the reason `_declared_before` states twenty
    lines below: a `w:pPrChange` snapshot records the properties a
    tracked change REPLACED, and reading it answers for the past. This
    one searched the whole paragraph, so a change that turned a Heading2
    into body text left its only `w:pStyle` inside the snapshot and the
    paragraph still read as a heading.

    It is not a cosmetic misreading. `table_spacing` treats a heading as
    "has its own spacing" and BREAKS — so the paragraph that really does
    resume after the table gets no space, and the whole table is
    abandoned with a skip line about a heading nobody can see.
    """
    m = re.search(r'<w:pStyle w:val="([^"]+)"', _live_ppr(para_xml))
    # `m is not None`, not `bool(m)`: only the former narrows the Optional
    # away for a type checker, and the gate went red on the difference.
    return m is not None and m.group(1).lower().startswith("heading")


def _own_elements(element: str, tag: str) -> list[str]:
    """The DIRECT children named `tag` of one whole element, empties too.

    Depth-counted through `_own_children`, not a lazy `<w:tr…>.*?</w:tr>`:
    that closed a row on the first `</w:tr>` after it, which in a table
    holding another is the NESTED table's, and it counted the nested
    table's rows and cells as this one's (REVIEW_2026-09-28 §1, the
    element-pairing rule).
    """
    inner = element[element.index(">") + 1:element.rindex("</")]
    return [inner[start:end] for name, start, end in _own_children(inner)
            if name == tag]


def _is_equation_carrier(tbl_xml: str) -> bool:
    """A numbered display equation is a 1×2 table whose second cell is «(N)».

    It is a table to the schema and an equation to the reader, and the
    paragraph after it continues the sentence the equation sits in — so the
    rule that separates a table from the text below does not apply to it.

    An EMPTY `<w:tr/>` or `<w:tc/>` is a row or a cell and is counted
    as one, its slash captured: read as an open tag it ran on to the next
    close, and a 2-row or 3-cell table passed for the 1×2 shape.
    """
    rows = _own_elements(tbl_xml, "tr")
    if len(rows) != 1:
        return False
    cells = _own_elements(rows[0], "tc")
    return (len(cells) == 2
            and bool(re.fullmatch(r"\([\w.]+\)",
                                  visible_text(cells[-1]).strip())))


def _declared_before(para_xml: str) -> int | None:
    """The paragraph's OWN `w:before`, or None when it inherits one.

    LIVE properties only: a `w:pPrChange` snapshot records the spacing a
    tracked change REPLACED, and reading it answers for the past.
    """
    m = re.search(r'<w:spacing\b[^>]*w:before="(\d+)"', _live_ppr(para_xml))
    return int(m.group(1)) if m else None


def _live_ppr(para_xml: str) -> str:
    """The paragraph's own properties, minus the tracked-change snapshot."""
    own = own_properties(para_xml, "pPr")
    return live_properties(own[2]) if own is not None else ""


#: The paragraph MARK's run properties. CT_PPr's own `w:rPr` is a
#: CT_ParaRPr, and CT_ParaRPr has a `w:spacing` of its own — CHARACTER
#: spacing, in a different unit, about the pilcrow. It is not the
#: paragraph's spacing and must not be read as it.
_MARK_RPR_RE = re.compile(r"<w:rPr\b[^>]*(?<!/)>.*?</w:rPr>", re.DOTALL)
_SPACING_OPEN_RE = re.compile(r"<w:spacing\b[^>]*>")


def _own_spacing(para_xml: str) -> str | None:
    """The paragraph's own `w:spacing`, as a self-closing tag.

    Two ways the plain search for `<w:spacing\b[^>]*/>` over the whole
    `pPr` got this wrong, and each one damaged the paragraph.

    TOO BROAD: it reached inside the paragraph mark's `w:rPr` and found
    the character spacing there. `_set_before` then carried that tag's
    attributes up, and wrote `<w:spacing w:before="120" w:val="20"/>` as
    a direct child of `pPr` — `w:val` is not a CT_Spacing attribute, so
    a schema-invalid element, on a paragraph that had declared no
    spacing at all.

    TOO NARROW: `<w:spacing w:after="0" w:line="240"></w:spacing>` is
    legal and did not match, so the branch that KEEPS the paragraph's
    other attributes was skipped and a bare `<w:spacing w:before="120"/>`
    replaced it — `w:after` and `w:line` gone, which is the exact loss
    the element is built here to prevent.

    CT_Spacing has no child elements, so the long form is the short one
    with a closing tag and normalising it loses nothing.
    """
    m = _SPACING_OPEN_RE.search(_MARK_RPR_RE.sub("", _live_ppr(para_xml)))
    if m is None:
        return None
    tag = m.group(0)
    return tag if tag.endswith("/>") else tag[:-1] + "/>"


def _set_before(para_xml: str, twentieths: int) -> tuple[str, bool]:
    """Set `w:spacing/@w:before` on a paragraph, inserting pPr if need be.

    The PLACEMENT is `_xml.set_para_property`'s; what stays here is the
    element itself, because a `w:spacing` tag carries `w:after` and
    `w:line` beside the value being set and those are the paragraph's
    own.
    """
    tag = _own_spacing(para_xml)
    if tag is not None:
        if re.search(rf'w:before="{twentieths}"', tag):
            return para_xml, False
        stripped = re.sub(r'\s*w:before="[^"]*"', "", tag)
        spacing = stripped.replace(
            "<w:spacing", f'<w:spacing w:before="{twentieths}"', 1)
    else:
        spacing = f'<w:spacing w:before="{twentieths}"/>'
    out = set_para_property(para_xml, "spacing", spacing)
    return out, out != para_xml


def table_spacing(xml: str, *, before: int = 120,
                  note_before: int = 0) -> tuple[str, SpacingReport]:
    """House rule: the text that RESUMES after a table gets space above it.

    A table ends in a rule, and the next paragraph starts hard against it
    unless something separates them. `before` is in twentieths of a point,
    so the house 6pt is 120.

    Three things are deliberately not the paragraph that resumes:

    * a NOTE belongs to the table above it and is set tight against it, so
      it is skipped, and pinned to `note_before` (0) only when it declares
      a space of its own that disagrees — a note that INHERITS is left to
      inherit, because Word deletes a declaration equal to the inherited
      value the next time it saves, and a rule that cannot survive a save
      is an audit that can never come back clean;
    * a HEADING carries its own, larger spacing from its style — giving it
      6pt would make the gap SMALLER, not larger;
    * an EQUATION CARRIER is a table only to the schema; the «where …»
      that follows it continues the sentence the equation is part of.

    Idempotent, so a second call reports nothing — which makes it an audit
    as well as a repair: run it on a copy, and an empty report means the
    document already follows the rule.
    """
    report = SpacingReport()
    out = xml
    # Reversed, so that every edit lands AFTER the table still to be
    # looked at and positions taken from `xml` stay good in `out`.
    spans = element_spans(xml, "tbl")
    for i, (start, end) in reversed(list(enumerate(spans))):
        tbl = xml[start:end]
        if _is_equation_carrier(tbl):
            report.skipped.append(
                f"equation {visible_text(tbl)[-8:].strip()}: a carrier, "
                f"not a table")
            continue
        # The walk stops at the NEXT table, because a table is not text
        # that resumes after the one above it. Unbounded, the search
        # steps over an empty spacer — correctly, it is not the text
        # that resumes — and finds the first paragraph of the next
        # table's first CELL, writing 6pt above a header row and
        # reporting it as a paragraph spaced. Two tables with a spacer
        # between them is what a paper that stacks its exhibits at the
        # end looks like, which is this house style.
        #
        # `element_spans` gives the outermost table only, so the next
        # span is always a sibling and its start is the true boundary.
        limit = spans[i + 1][0] if i + 1 < len(spans) else len(xml)
        pos = end
        while True:
            m = PARA_RE.search(out, pos)
            if m is None or m.start() >= limit:
                break
            para, text = m.group(0), visible_text(m.group(0))
            if not text.strip():
                # An empty paragraph is a spacer, or the carrier of a
                # section break — a landscape page is made by putting a
                # sectPr in one right after the table. It is not the text
                # that resumes, and spacing it moves nothing a reader sees.
                pos = m.end()
                continue
            if _is_note(text):
                # Only an explicit, WRONG value is corrected. A note that
                # declares nothing inherits, and writing an explicit 0 on
                # top of an inherited 0 is a change Word deletes on its
                # next save — which it did, on all eleven of DSI's notes,
                # so the audit came back with the same eleven every run.
                declared = _declared_before(para)
                # `_set_before`'s second answer is not read here: this
                # branch ends in `continue`, and a note that was already
                # at `note_before` is skipped by the guard above rather
                # than by the flag. Assigned and never read, it carried a
                # mutant nothing could kill (2026-08-20).
                if declared is not None and declared != note_before:
                    para, _ = _set_before(para, note_before)
                    out = out[:m.start()] + para + out[m.end():]
                    report.notes.append(text[:48])
                pos = m.start() + len(para)
                continue
            if _is_heading(para):
                report.skipped.append(f"heading {text[:40]!r}: has its own")
                break
            fixed, changed = _set_before(para, before)
            if changed:
                out = out[:m.start()] + fixed + out[m.end():]
                report.spaced.append(text[:48])
            break
    return out, report


@dataclass
class SmartenReport:
    """What :func:`smarten` changed, and what it declined to guess."""

    apostrophes: int = 0
    quotes: int = 0
    ambiguous: int = 0            # a straight ' with no word before it —
    #                               an opening quote or an elision ('n'),
    #                               and only the author knows which
    unbalanced: list[str] = field(default_factory=list)
    openings: int = 0             # a straight ' that OPENS a quotation,
    #                               by `_opens_a_quote`'s narrow rule

    def format(self) -> str:
        lines = [(f"apostrophes {self.apostrophes}, "
                  f"double quotes {self.quotes}, "
                  + (f"opening single quotes {self.openings}, "
                     if self.openings else "")
                  + f"left ambiguous {self.ambiguous}")]
        lines += [f"  unbalanced quotes, untouched: {snippet}"
                  for snippet in self.unbalanced]
        return "\n".join(lines)


#: A later ' that CLOSES: after a word character and not before a letter
#: (so not the apostrophe in "don't").
_CLOSING_SINGLE_RE = re.compile(r"\w'(?![^\W\d_])")


def _opens_a_quote(stream: str, at: int, before: str) -> bool:
    """Is the straight ' at ``stream[at]``, with no word before it, an
    OPENING quote?

    Only where nothing else is possible: it follows a space, the start of
    the paragraph or an opening double quote; a letter follows it; and a
    closing ' comes later in the paragraph, more than one character on.
    Weddings' reference titles (2026-12-03) were reported ambiguous at
    "“'A Diamond…" and "from 'Above'", which can only open.

    Measured before it was written, on 500 manuscripts: 13 single quotes
    meet the rule, every one a real quotation ('stickiness', 'returning
    soldier effect', a quoted URL), and no elision does — '90s is a digit
    after the quote, and 'n' closes on the very next character (a one-
    sided 'n is on the elision list below), which is
    why the FIRST closing ' decides and must not be that one. Of the rest
    smarten leaves, 380 follow another ' — primes, D'' and U'' — and 13 a
    bracket or parenthesis; none follows a space.

    The partner is not proof on its own: "'tis the season, workers'
    hours" has one, a plural possessive no rule can tell from a closing
    quote. So the elisions that begin with ' — a short, closed list —
    stay ambiguous whatever follows them.
    """
    if before not in _OPENS_AFTER:
        return False
    if not stream[at + 1:at + 2].isalpha() or _ELISION_RE.match(stream, at):
        return False
    closes = _CLOSING_SINGLE_RE.search(stream, at + 1)
    return closes is not None and closes.start() > at + 1


#: What may stand before an opening ': nothing, a space, an opening quote.
_OPENS_AFTER = ("", " ", "\N{NO-BREAK SPACE}", "\t",
                "\N{LEFT DOUBLE QUOTATION MARK}")
#: The words that BEGIN with an apostrophe in English prose.
_ELISION_RE = re.compile(
    r"'(?:tis|twas|twere|twill|em|cause|cos|til|till|bout|round|neath"
    r"|nuff|fore|gainst|cept|kay|ere|n)\b", re.IGNORECASE)


def _smarten_para(para: str, report: SmartenReport) -> str:
    wts = list(_WT_RE.finditer(para))
    if not wts:
        return para
    decoded = [html.unescape(m.group(2)) for m in wts]
    stream = "".join(decoded)
    if "'" not in stream and '"' not in stream:
        return para

    quotes_pair = stream.count('"') % 2 == 0
    if not quotes_pair and '"' in stream:
        report.unbalanced.append(" ".join(stream.split())[:70])

    opening = True
    prev = ""
    last = ""                     # what was WRITTEN for `prev`: “ for "
    at = 0                        # where `ch` sits in `stream`
    out_texts = []
    changed = False
    for text in decoded:
        buf = []
        for ch in text:
            if ch == "'":
                if prev.isalnum():
                    # after a word character it is an apostrophe or a
                    # closing quote, and both smarten the same way:
                    # don't, workers', it's
                    buf.append("’")
                    report.apostrophes += 1
                    changed = True
                elif _opens_a_quote(stream, at, last):
                    buf.append("‘")
                    report.openings += 1
                    changed = True
                else:
                    buf.append(ch)
                    report.ambiguous += 1
            elif ch == '"' and quotes_pair:
                buf.append("“" if opening else "”")
                opening = not opening
                report.quotes += 1
                changed = True
            else:
                buf.append(ch)
            prev, last = ch, buf[-1]
            at += 1
        out_texts.append("".join(buf))

    if not changed:
        return para
    for m, new in sorted(zip(wts, out_texts, strict=True),
                         key=lambda pair: -pair[0].start()):
        para = (para[:m.start()] + m.group(1) + escape(new) + m.group(3)
                + para[m.end():])
    return para


def smarten_parts(parts: Parts) -> SmartenReport:
    """:func:`smarten`, over every part a reader sees. Mutates `parts`.

    `_xml.TEXT_PARTS` states the rule this exists for: an operation that
    describes the DOCUMENT is wrong if it stops at the body. `smarten`
    takes one part's XML — every other chore in this module takes the
    package — so its only caller smartened `word/document.xml` and left
    the footnotes alone. An economics manuscript keeps a large share of
    its prose in footnotes, so the phantom diffs this exists to end
    survived in exactly the part nobody re-reads.

    One report for the package, with an unbalanced paragraph labelled by
    the part it is in: "the quotes are odd somewhere" is not an
    actionable sentence when the somewhere could be four files.
    """
    total = SmartenReport()
    for name, xml in text_parts(parts):
        fixed, report = smarten(xml)
        total.apostrophes += report.apostrophes
        total.quotes += report.quotes
        total.ambiguous += report.ambiguous
        total.openings += report.openings
        where = name.removeprefix("word/").removesuffix(".xml")
        total.unbalanced += [snippet if where == "document"
                             else f"{where}: {snippet}"
                             for snippet in report.unbalanced]
        _put_back(parts, name, xml, fixed)
    return total


def smarten(xml: str) -> tuple[str, SmartenReport]:
    """Straight quotes to typographic ones, where it cannot go wrong.

    Three safe rules, nothing more:

    * ``'`` immediately after a word character becomes ``’`` — don't,
      it's, workers'. The lookback crosses run boundaries, so a
      fragmented "workers" + "' rights" still qualifies.
    * ``"`` pairs alternate ``“``/``”`` within a paragraph, and ONLY in
      paragraphs whose straight-quote count is even; an odd count means
      the pairing would be a guess, so the paragraph is left as it was
      and reported.

    * ``'`` after a space, the paragraph's start or an opening double
      quote, before a letter, and closed by a later ``'`` more than one
      character on, becomes ``‘`` — "from 'Above'", "“'A Diamond…"
      (:func:`_opens_a_quote`, measured on 500 manuscripts first).

    Any other leading ``'`` (a prime? an elision like '90s or 'n'?) is
    counted as ambiguous and left alone. Math (``m:t``), tracked
    deletions and field instructions are never touched. Quote state does
    not cross paragraphs, matching how Word's own autocorrect decides.

    Matching through the mixture (``normalize=True``) keeps working
    either way; run this once so the mixture stops generating phantom
    diffs against author files.
    """
    report = SmartenReport()
    out = PARA_RE.sub(lambda m: _smarten_para(m.group(0), report), xml)
    return out, report

#: What a Word round-trip downgrades inside OMML, and what it becomes.
#: MINUS SIGN is the one that keeps happening: this toolchain writes
#: U+2212 in generated maths (it is the character a minus IS, and it
#: sets with the right width beside a digit), Word's Compare rewrites
#: the OMML while deriving a redline, and the character comes back as
#: an ASCII hyphen. Measured on AFI 2026-08-17: 2 in the baseline, 0 in
#: the built batch, 57 in the PROSE of both — only maths is rewritten.
#:
#: PRIME is the second, found on Aging_Well 2026-08-23: Word's accept
#: path returns U+2032 as an ASCII apostrophe, so a paper writing
#: `\kappa'(a)` or `f'(x)` could not build at all until someone worked
#: out that the derivative was the problem. Loud rather than silent —
#: the build refuses instead of shipping the wrong glyph, which is the
#: gate working — but a refusal nobody can act on costs the same
#: afternoon as a wrong answer.
#: Glyphs Word's Compare/accept round-trip flattens inside `m:t`, and what
#: it flattens each one TO. Every entry was measured on a manuscript, not
#: guessed: U+2212 and U+2032 on LE and LI, then U+1D71A and U+2113 on
#: Aging_Well 2026-08-26, where a `\varrho` discount rate and an `\ell`
#: instrument index came back as their plain cousins in ten and five
#: equations and `tracked.build` refused the batch on gate 4.
#:
#: The DASHES, measured on FLOPsExport 2026-11-25 (`λ ≈ 0.04` U+2013
#: `0.07` came back as `0.04-0.07`, untracked, in both views) and then on a
#: probe
#: pair of thirteen glyphs: the en dash, the em dash, the non-breaking
#: hyphen and the figure dash all come back as a hyphen between digits or
#: letters — and a LEADING en dash comes back as U+2212 instead. So the
#: flattened form is not one character, which is why every dash maps to
#: the hyphen here and the run pass compares the two sides DOWNGRADED:
#: U+2212 and the hyphen are the same key, and the source says which
#: dash it was. NBSP, the thin and narrow spaces, the double prime, the
#: multiplication sign, curly quotes, the ellipsis and the middle dot all
#: came through unchanged, and are not here for that reason.
#:
#: The ASTERISK OPERATOR U+2217, measured on Weddings 2026-12-03: a build
#: holding four of them (and two ASCII asterisks the author typed) came
#: back from Word's `SaveAs2` with six ASCII asterisks and no U+2217.
#: Missing from this map, the glyph made its equations unmatchable — the
#: source key held U+2217, the saved copy the ASCII one — so every minus
#: in the same equations stayed flattened too, and the call said nothing
#: about any of them.
MATH_DOWNGRADES = {"−": "-", "′": "'", "𝜚": "ϱ", "ℓ": "l",
                   "–": "-", "—": "-", "‑": "-", "‒": "-", "∗": "*"}

_MATH_T_RE = re.compile(r"(<m:t[^>]*>)([^<]*)(</m:t>)")
#: One equation. `[ >]` after the name excludes `m:oMathPara`, which
#: WRAPS an `m:oMath` rather than being one; the non-greedy body then
#: closes on the inner `</m:oMath>`, which is the right end for both.
_OMATH_RE = re.compile(r"<m:oMath[ >].*?</m:oMath>", re.DOTALL)


def _downgraded(text: str) -> str:
    for glyph, plain in MATH_DOWNGRADES.items():
        text = text.replace(glyph, plain)
    return text


def _joined(block: str) -> str:
    """One equation's text, with the run boundaries taken out.

    Which is the point: Word re-fragments the runs on the way through
    Compare, so the boundaries are the one thing about an equation that
    cannot be trusted to survive.
    """
    return "".join(m.group(2) for m in _MATH_T_RE.finditer(block))


def _unambiguous(intent: dict[str, set[str]]) -> dict[str, str]:
    """The downgraded forms exactly one source spelling explains.

    Two source spellings that disagree are dropped rather than guessed,
    and a spelling identical to its downgraded form carries no glyph and
    would be a no-op.
    """
    return {plain: next(iter(texts)) for plain, texts in intent.items()
            if len(texts) == 1 and next(iter(texts)) != plain}


def _as_utf8(blob: bytes) -> str | None:
    """The part as text, or None when it is not UTF-8 at all.

    NOT `errors="replace"`, which is what the read-only scanners in this
    module use. This one WRITES BACK, and a lossy decode re-encoded is
    silent corruption: every undecodable byte returns as U+FFFD. A part
    that cannot be read as UTF-8 is not a part this function can act on,
    so it is left byte for byte alone.

    Bare `.decode("utf-8")` was the third option and the worst of them.
    A `customXml/` data store written by another tool in UTF-16 is legal
    and is carried by `restore_parts` — which `tracked.build` calls
    before this — so one third-party store killed the whole build with a
    UnicodeDecodeError, after Word's Compare had already run.
    """
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError:
        return None


def restore_math_glyphs(parts: Parts, *sources: Parts,
                        declined: list[str] | None = None) -> list[str]:
    """Put back math glyphs a Word round-trip flattened.

    `sources` are the documents this one was DERIVED from — for a
    redline, the original and the clean edit — and they are the
    statement of intent: if the text a run should hold is spelled with
    U+2212 there and with a hyphen here, Word did that, not an author.

    Conservative on purpose, because the two are indistinguishable
    character by character:

    * a run is only repaired when its exact text appears in a source
      with a downgraded glyph put back, so nothing is inferred from
      context;
    * an ambiguous key is dropped — if two source runs share a
      downgraded form and disagree about the glyphs, neither is used,
      since a hyphen inside maths is a legitimate character (a range, a
      variable name) and guessing would rewrite the author's;
    * prose is never touched: only ``m:t``, which is what the
      round-trip rewrites.

    Matched per ``m:t`` first and then per ``m:oMath``, because the same
    round-trip that flattens the glyph also redraws the run boundaries
    around it — see :func:`_restore_by_equation`. The equation pass
    inherits every guard above; it only stops keying on a boundary Word
    is free to move.

    Mutates `parts`; returns one line per run or equation repaired.

    `declined`, when given, gets one line per equation left AS WRITTEN
    because its sources disagree: the guards above are right to refuse,
    but a caller reading "1 repair" could not tell "1 was needed" from
    "8 were declined" (Weddings, 2026-12-03). Each line names the
    equation and the spellings the sources hold for it.
    """
    # EVERY source run, not only the ones carrying a glyph: a source
    # that spells this run with a plain hyphen is exactly the evidence
    # that says "leave it alone", and collecting only the glyph-bearing
    # ones would make that vote invisible.
    intent: dict[str, set[str]] = {}
    equations: dict[str, set[str]] = {}
    for source in sources:
        for name, blob in source.items():
            if not name.endswith(".xml"):
                continue
            if (src_text := _as_utf8(blob)) is None:
                continue
            for m in _MATH_T_RE.finditer(src_text):
                text = m.group(2)
                intent.setdefault(_downgraded(text), set()).add(text)
            for m in _OMATH_RE.finditer(src_text):
                if joined := _joined(m.group(0)):
                    equations.setdefault(
                        _downgraded(joined), set()).add(joined)
    wanted = _unambiguous(intent)
    wanted_equations = _unambiguous(equations)
    if not (wanted or wanted_equations):
        if declined is not None:
            declined.extend(_declined(parts, equations))
        return []

    restored: list[str] = []
    for name, blob in list(parts.items()):
        if not name.endswith(".xml"):
            continue
        if (text := _as_utf8(blob)) is None:
            continue

        def fix(m: re.Match[str], part: str = name) -> str:
            # Keyed on the built run DOWNGRADED, as the source runs are:
            # Word writes a flattened dash as a hyphen in one position and
            # as U+2212 in another (a leading en dash), so the built text
            # is not always the key itself. Which reopens the guard that
            # was retired on 2026-08-19 as unreachable: a run that already
            # says what the source says downgrades to the key too, and is
            # not a repair.
            built = m.group(2)
            back = wanted.get(_downgraded(built))
            if back is None or back == built:
                return m.group(0)
            restored.append(f"{part}: {built!r} -> {back!r}")
            return m.group(1) + back + m.group(3)

        out = _restore_by_equation(_MATH_T_RE.sub(fix, text),
                                   wanted_equations, name, restored)
        if out != text:
            parts[name] = out.encode("utf-8")
    if declined is not None:
        declined.extend(_declined(parts, equations))
    return restored


def _declined(parts: Parts, equations: dict[str, set[str]]) -> list[str]:
    """The equations of `parts` the restore had to leave as written: their
    sources spell them more than one way, and the part holds NONE of
    those spellings. One that holds a source's spelling is not left
    behind — the run pass may just have repaired it, or it was right."""
    out: list[str] = []
    for name, blob in parts.items():
        if not name.endswith(".xml") or (text := _as_utf8(blob)) is None:
            continue
        for m in _OMATH_RE.finditer(text):
            joined = _joined(m.group(0))
            ways = equations.get(_downgraded(joined), set())
            if len(ways) > 1 and joined not in ways:
                out.append(f"{name}: equation {joined!r} left as written — "
                           f"the sources spell it {len(ways)} ways: "
                           + ", ".join(map(repr, sorted(ways))))
    return out


def _restore_by_equation(text: str, wanted: dict[str, str], part: str,
                         restored: list[str]) -> str:
    """The second pass: repair an equation whose RUNS Word refragmented.

    The run map above can only answer for a run whose whole text it has
    seen, and Word's Compare rewrites the glyphs AND redraws the run
    boundaries in the same pass — so a character it could otherwise put
    back is missed whenever the run it lands in is not the run it came
    from. Measured on Aging_Well (A7), 2026-08-27: the source held
    ``'+'`` and ``'𝜚'`` as separate runs, the built batch held ``'+ϱ'``
    as one, no source run holds that key, and `tracked.build` refused
    the whole batch over the one character after restoring fourteen
    others in the same document.

    So when the runs miss, ask the EQUATION. Its joined text has the run
    boundaries taken out of it, which is the only part Word moved; if
    exactly one source equation flattens to the same thing, that is what
    this one is meant to say, and its characters are laid back along
    whatever boundaries the built copy now has.

    Nothing is guessed that the run pass would not have guessed: the
    one-spelling-only guard is the same, applied to a longer key.
    """
    if not wanted:
        return text

    def fix(equation: re.Match[str]) -> str:
        block = equation.group(0)
        built = _joined(block)
        back = wanted.get(_downgraded(built))
        # A length mismatch cannot happen while every downgrade is one
        # character for one — which a test pins, because this walk is
        # positional and would otherwise truncate in silence. It is the
        # belt for the day the table gains a multi-character mapping.
        if back is None or back == built or len(back) != len(built):
            return block
        cursor = 0

        def relay(run: re.Match[str]) -> str:
            nonlocal cursor
            width = len(run.group(2))
            chunk = back[cursor:cursor + width]
            cursor += width
            return run.group(1) + chunk + run.group(3)

        out = _MATH_T_RE.sub(relay, block)
        restored.append(f"{part}: equation {built!r} -> {back!r}")
        return out

    return _OMATH_RE.sub(fix, text)
