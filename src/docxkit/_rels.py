"""Relationship parts (``*.rels``), read and written in one place.

Private: import from :mod:`docxkit.package`, which re-exports every
public name here and is where the papers read them. Collected on
2026-12-20 (REVIEW_2026-12-15, hygiene-8) from ``package``, the
``hygiene`` halves and ``_compare_read``, each helper as it stood.

What is here knows the ``.rels`` format and nothing else: the name of a
part's rels part, one reading of ``<Relationship>``, a Target as a part
name, the lookups both ways, a free id, and the one writer. What a
relationship is FOR stays with its area: which section a footer serves
is ``hygiene``'s, a picture's is ``figures``', a footer's page number is
``pages``'.
"""
from __future__ import annotations

import posixpath
import re
from typing import NamedTuple

from ._xml import Parts, escape_attr
from .errors import PackageError

__all__ = [
    "Relationship",
    "add_relationship",
    "next_rid",
    "read_relationship",
    "relationships",
    "rels_name",
    "resolve_target",
    "rid_for",
    "target_of",
]

# ------------------------------------------------------------ part names --
# From `_hygiene_furniture`, `_hygiene_settings` and `_hygiene_parts`.

_DOC_RELS = "word/_rels/document.xml.rels"
_PKG_RELS = "_rels/.rels"


def _is_rels(name: str) -> bool:
    return name.startswith("_rels/") or "/_rels/" in name


# ------------------------------------------------- from `package` --

_RELS_EMPTY_RE = re.compile(r"<Relationships\b[^>]*/>")
_RELS_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Relationships xmlns="http://schemas.openxmlformats.org/'
             'package/2006/relationships"></Relationships>')


def rels_name(part: str) -> str:
    """``word/document.xml`` -> ``word/_rels/document.xml.rels``."""
    folder, name = posixpath.split(part)
    return posixpath.join(folder, "_rels", name + ".rels")


def next_rid(rels_xml: str) -> str:
    """The next ``rIdN`` free in `rels_xml`."""
    used = {int(n) for n in re.findall(r'Id="rId(\d+)"', rels_xml)}
    return f"rId{max(used, default=0) + 1}"


# ---------------------------------------------------- reading relationships --
# One reading of a rels part (2026-12-16). It had been written ten times:
# eight loops in `hygiene`, `figures._relationship_target` and
# `_compare_read._rel_targets`, with three spellings of the element,
# two of the attributes and two ways of turning a Target into a part
# name. `figures` prefixed "word/" to the Target: an absolute Target
# (`/media/image.png`, one corpus package) named a part that is not in
# the package, and `replace_image` wrote the new picture there.


class Relationship(NamedTuple):
    """One ``<Relationship>`` of a rels part."""

    #: ``Id``, empty when the element states none
    id: str
    #: ``Target`` as written
    target: str
    #: the PART the target names (:func:`resolve_target`); None for an
    #: external one (``TargetMode="External"``), which names a URL
    part: str | None
    #: the element's span in the rels part, for a writer
    start: int
    end: int


_RELATIONSHIP_OPEN_RE = re.compile(r"<Relationship\b[^>]*?(/?)>")
_REL_ID_RE = re.compile(r'\bId="([^"]*)"')
_REL_TARGET_RE = re.compile(r'\bTarget="([^"]+)"')


def resolve_target(rels_part: str, target: str) -> str:
    """A relationship Target read as a PART NAME.

    A Target is relative to the folder of the part its rels file
    describes, which is the parent of the ``_rels`` folder it sits in:
    ``word/_rels/document.xml.rels`` resolves ``footer3.xml`` to
    ``word/footer3.xml`` and ``../customXml/item1.xml`` to
    ``customXml/item1.xml``. An absolute Target (``/media/image.png``)
    is from the package root.

    Reading the Target as a part name with ``../`` stripped answered the
    second form and only the second form, so every part under ``word/``
    — footers, headers, a lost ``footnotes.xml`` — sat in a hole where
    ``hygiene.restore_parts`` copied the file back and matched no
    relationship at all (Aging_Well R1, 2026-08-21).

    The SEPARATOR first: a Target may legally be written with
    backslashes. ``_compare_read`` normalised them while ``hygiene`` did
    not, so one package was read two ways — ``compare`` matched the
    relationship, and every ``hygiene`` operation that restores or strips
    a part did not. Nothing in the corpus writes that spelling; what
    earned the change is that two readers of one format had drifted apart.
    """
    base = posixpath.dirname(posixpath.dirname(rels_part))
    flat = target.replace(chr(92), "/")
    return posixpath.normpath(posixpath.join(base, flat)).lstrip("/")


def read_relationship(element: str, rels_part: str, at: int = 0,
                      ) -> Relationship | None:
    """The relationship `element` (one ``<Relationship …>`` tag) states,
    or None when it has no Target. `at` is its offset in the rels part;
    the span returned covers the tag."""
    target = _REL_TARGET_RE.search(element)
    if target is None:
        return None
    rid = _REL_ID_RE.search(element)
    external = 'TargetMode="External"' in element
    return Relationship(
        rid.group(1) if rid else "", target.group(1),
        None if external else resolve_target(rels_part, target.group(1)),
        at, at + len(element))


def relationships(rels_xml: str, rels_part: str) -> list[Relationship]:
    """Every relationship of the rels part `rels_part`, in order.

    Either form of the element, ``<Relationship …/>`` or
    ``<Relationship …></Relationship>``; the span of the second runs
    through its close. Attributes in any order.
    """
    out = []
    for m in _RELATIONSHIP_OPEN_RE.finditer(rels_xml):
        rel = read_relationship(m.group(0), rels_part, m.start())
        if rel is None:
            continue
        if not m.group(1):
            close = rels_xml.find("</Relationship>", m.end())
            if close != -1:
                rel = rel._replace(end=close + len("</Relationship>"))
        out.append(rel)
    return out


def target_of(rels_xml: str, rels_part: str, rid: str) -> str | None:
    """The part relationship `rid` names; None when there is no such
    relationship, or it is external."""
    return next((r.part for r in relationships(rels_xml, rels_part)
                 if r.id == rid), None)


def rid_for(rels_xml: str, rels_part: str, part: str) -> str | None:
    """The id of the first relationship that names `part`, if any.

    One with no id, or ``Id=""``, is passed over: its callers go on to
    look for ``r:id="…"`` in a body, and the empty id is found in every
    empty attribute there.
    """
    return next((r.id for r in relationships(rels_xml, rels_part)
                 if r.part == part and r.id), None)


def add_relationship(parts: Parts, source: str, rel_type: str,
                     target: str) -> str:
    """Relate `source` to `target` with a fresh id; returns the id.

    `target` is written as given — relative to `source`'s folder, as the
    format wants (``media/image1.png`` from ``word/document.xml``). The
    rels part is created if `source` has none, and one with nothing in it
    — written ``<Relationships …/>`` — is expanded: a
    ``.replace("</Relationships>", …)`` finds no close tag there, returns
    the part unchanged, and whatever used the id points at nothing.
    """
    name = rels_name(source)
    xml = parts[name].decode("utf-8") if name in parts else _RELS_XML
    rid = next_rid(xml)
    rel = (f'<Relationship Id="{rid}" Type="{escape_attr(rel_type)}" '
           f'Target="{escape_attr(target)}"/>')
    if (m := _RELS_EMPTY_RE.search(xml)) is not None:
        xml = (xml[:m.start()] + m.group(0)[:-2] + ">" + rel
               + "</Relationships>" + xml[m.end():])
    elif "</Relationships>" in xml:
        xml = xml.replace("</Relationships>", rel + "</Relationships>", 1)
    else:
        raise PackageError(f"{name} has no <Relationships> element")
    parts[name] = xml.encode("utf-8")
    return rid


# ------------------------------------------- lookups over a reading --
# `_rel_targets` from `_compare_read`; `_references`, `_ID_RE` and
# `_free_rid` from `_hygiene_furniture`.


def _rel_targets(rels: str, rels_part: str) -> dict[str, str]:
    """rId -> the part it names, for every internal relationship of the
    rels part `rels_part` (`package.relationships`, the one reading)."""
    return {r.id: r.part for r in relationships(rels, rels_part)
            if r.part is not None}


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


_ID_RE = re.compile(r'\bId="rId(\d+)"')


def _free_rid(rels_xml: str, wanted: str) -> str:
    """`wanted` if no relationship uses it, otherwise `package.next_rid`."""
    taken = {f"rId{n}" for n in _ID_RE.findall(rels_xml)}
    return wanted if wanted and wanted not in taken else next_rid(rels_xml)
