"""Parts a manuscript should not carry, and what every hygiene chore shares.

Split out of ``hygiene.py`` on 2026-12-20; import from
:mod:`docxkit.hygiene`. The bottom half of that family: the other five
read this one and none of them reads another.

:func:`strip_parts` drops a part tree with the Override and the
relationships that named it, and :func:`prune_media` drops the media a
rebuild left unreached. Beside them sit the helpers more than one half
uses: the two part names every chore spells (``CUSTOM_XML``,
``_CONTENT_TYPES``), :func:`_put_back` for a repaired part's text, and
:func:`_is_rels`.
"""
from __future__ import annotations

import re

from ._xml import Parts
from .package import (
    relationships,
    rels_name,
)

CUSTOM_XML = "customXml/"
_CONTENT_TYPES = "[Content_Types].xml"

# A rels part is read through `package.relationships`, the package's one
# reading of the element, its attributes and its Target as a part name.
# This module had eight loops of its own (2026-12-16), each matching
# only the self-closing `<Relationship …/>`, so one written with a close
# tag, which the format allows, was neither stripped nor restored nor
# counted as a reference.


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
    for name in [n for n in parts if _is_rels(n)]:
        xml = fixed = parts[name].decode("utf-8")
        for rel in reversed(relationships(xml, name)):
            if rel.part in stripped:
                fixed = fixed[:rel.start] + fixed[rel.end:]
        _put_back(parts, name, xml, fixed)
    return dropped


#: The folders of what a drawing brings into the package: pictures,
#: embedded objects and workbooks, and charts with their style and
#: colour parts. A part in one is kept by being REACHED (:func:`_reached`).
_OBJECTS = ("word/media/", "word/embeddings/", "word/charts/")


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
        for rel in relationships(parts[rels].decode("utf-8"), rels):
            name = rel.part
            if name is None or not rel.id:
                continue
            if (name.startswith(_OBJECTS) and name not in reached
                    and (object_ or f'"{rel.id}"' in text)):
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


def _put_back(parts: Parts, name: str, xml: str,
              fixed: str) -> None:
    """Store a part's repaired text; leave an untouched part's bytes alone.

    Three chores in this module wrote those two lines out for themselves.
    """
    if fixed != xml:
        parts[name] = fixed.encode("utf-8")


def _is_rels(name: str) -> bool:
    return name.startswith("_rels/") or "/_rels/" in name
