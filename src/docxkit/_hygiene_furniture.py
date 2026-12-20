"""Headers and footers: carrying them across a rebuild, and reading them.

Split out of ``hygiene.py`` on 2026-12-20; import from
:mod:`docxkit.hygiene`.

:func:`restore_parts` puts back the parts a rebuild dropped, with their
relationships, their Overrides and, for a header or a footer, the
section reference that names it. Around it are the readers of the same
furniture: which part each section's slot resolves to
(:func:`furniture`, :func:`furniture_slots`, :func:`furniture_pages`),
what moved between two packages (:func:`furniture_changes`,
:func:`renumbered_furniture`, :func:`unrenumber_furniture`) and what a
section states about its pages (:func:`section_properties`).
"""
from __future__ import annotations

import html
import posixpath
import re
from collections import Counter
from dataclasses import dataclass

from ._hygiene_parts import (
    _CONTENT_TYPES,
    CUSTOM_XML,
    _is_rels,
    strip_parts,
)
from ._xml import (
    DOCUMENT,
    Parts,
    live_section,
    mask_volatile_fields,
)
from ._xml import HDR_FTR_PART_RE as _HDR_FTR_RE
from ._xml import append_before_close as _append_before_close
from ._xml import section_spans as _section_spans
from .errors import PackageError
from .package import (
    next_rid,
    relationships,
    rels_name,
    target_of,
)
from .package import (
    rid_for as _rid_for,  # `restore_parts` keeps a `rid_for` map of its own
)

_DOC_RELS = "word/_rels/document.xml.rels"
_ID_RE = re.compile(r'\bId="rId(\d+)"')
# `_HDR_FTR_RE` (`_xml.HDR_FTR_PART_RE`): the two part kinds a section
# references BY NAME as well as by relationship, so restoring the part
# is only half of putting one back.
_SECT_REF_RE = re.compile(r"<w:(?:header|footer)Reference\b[^>]*/>")


def _free_rid(rels_xml: str, wanted: str) -> str:
    """`wanted` if no relationship uses it, otherwise `package.next_rid`."""
    taken = {f"rId{n}" for n in _ID_RE.findall(rels_xml)}
    return wanted if wanted and wanted not in taken else next_rid(rels_xml)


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
        src_rels = source[rels_part].decode("utf-8")
        for rel in relationships(src_rels, rels_part):
            part = rel.part
            if part is None or part not in missing:
                continue
            if (held := _rid_for(rels, rels_part, part)) is not None:
                rid_for[part] = held           # already pointing at it
                continue
            entry = src_rels[rel.start:rel.end]
            was = _ID_RE.search(entry)
            rid = _free_rid(rels, f"rId{was.group(1)}" if was else "")
            entry = re.sub(r'\bId="[^"]*"', f'Id="{rid}"', entry)
            rels = _append_before_close(
                rels, "</Relationships>", entry)
            rid_for[part] = rid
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
    target = {rel.id: rel.part for rel in relationships(rels, _DOC_RELS)
              if rel.part is not None}
    return [{key: target[rid] for key, (rid, _lo, _hi) in refs.items()
             if rid in target}
            for refs in _section_refs(doc)]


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
            held = target_of(rels, _DOC_RELS, rid)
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
    for rel in reversed(relationships(rels, _DOC_RELS)):
        if rel.part is None or (owner := rename.get(rel.part)) is None:
            continue
        leaf = posixpath.basename(rel.target)
        new = rel.target[:len(rel.target) - len(leaf)] + (
            posixpath.basename(owner))
        # `rel.target` is the value of the element's one Target, so the
        # attribute as written is found exactly
        entry = rels[rel.start:rel.end].replace(
            f'Target="{rel.target}"', f'Target="{new}"', 1)
        rels = rels[:rel.start] + entry + rels[rel.end:]
    parts[_DOC_RELS] = rels.encode("utf-8")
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


# `_resolve` and `_rid_for` are `package.resolve_target` and
# `package.rid_for` since 2026-12-16, and `_external` is the
# `part is None` of a `package.Relationship`.


def _references(parts: Parts) -> dict[str, str]:
    """Each part some relationship points at -> the rels part holding it."""
    hit: dict[str, str] = {}
    for name, blob in parts.items():
        if not _is_rels(name):
            continue
        for rel in relationships(blob.decode("utf-8", "replace"), name):
            if rel.part is not None:
                hit.setdefault(rel.part, name)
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
    return target_of(parts.get(_DOC_RELS, b"").decode("utf-8"), _DOC_RELS,
                     rid.group(1))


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
