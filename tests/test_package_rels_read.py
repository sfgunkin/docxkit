"""`package.relationships`: the package's one reading of a rels part.

The other half of `test_package_relationships.py`, which holds the
writing: the relationship and the content type a NEW part needs.

Ten readers of the same element had grown apart (2026-12-16): eight
loops in `hygiene` that matched only the self-closing form,
`figures._relationship_target`, which put "word/" in front of the
Target instead of resolving it, and `_compare_read._rel_targets`, which
read both forms and resolved against a folder its caller named. Each
test below holds one of the ways they disagreed.
"""
from __future__ import annotations

import struct
import zlib

import pytest
from conftest import document, make_parts, para, run

from docxkit.figures import _relationship_target, replace_image
from docxkit.hygiene import _references, prune_media, strip_parts
from docxkit.package import (
    Relationship,
    read_relationship,
    relationships,
    resolve_target,
    rid_for,
    target_of,
)

DOC_RELS = "word/_rels/document.xml.rels"


def _rels(*entries: str) -> str:
    return ('<Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships">' + "".join(entries)
            + "</Relationships>")


# --------------------------------------------------------------- reading --

def test_each_relationship_comes_back_with_its_id_target_and_PART():
    xml = _rels('<Relationship Id="rId1" Type="t" Target="footer1.xml"/>',
                '<Relationship Id="rId2" Type="t" '
                'Target="../customXml/item1.xml"/>')

    got = relationships(xml, DOC_RELS)

    assert [(r.id, r.target, r.part) for r in got] == [
        ("rId1", "footer1.xml", "word/footer1.xml"),
        ("rId2", "../customXml/item1.xml", "customXml/item1.xml")]


def test_the_span_is_the_ELEMENT_so_a_writer_can_cut_it_out():
    entry = '<Relationship Id="rId1" Type="t" Target="footer1.xml"/>'
    xml = _rels(entry)

    (rel,) = relationships(xml, DOC_RELS)

    assert xml[rel.start:rel.end] == entry


def test_an_element_with_a_CLOSE_TAG_is_read_and_spans_through_it():
    """The format allows `<Relationship …></Relationship>`. Every loop in
    `hygiene` matched `<Relationship\\b[^>]*/>` and so did not see one."""
    entry = ('<Relationship Id="rId4" Type="t" Target="footer2.xml">'
             "</Relationship>")
    xml = _rels(entry, '<Relationship Id="rId5" Type="t" Target="a.xml"/>')

    first, second = relationships(xml, DOC_RELS)

    assert (first.id, first.part) == ("rId4", "word/footer2.xml")
    assert xml[first.start:first.end] == entry
    assert second.id == "rId5"


def test_either_attribute_ORDER():
    """247 relationships in 23 of 2,954 corpus packages put Target before
    Id (2026-09-17)."""
    xml = _rels('<Relationship Target="media/image1.png" Type="t" '
                'Id="rId9"/>')

    assert target_of(xml, DOC_RELS, "rId9") == "word/media/image1.png"


def test_an_EXTERNAL_relationship_names_no_part():
    xml = _rels('<Relationship Id="rId3" Type="t" '
                'Target="https://example.org/x" TargetMode="External"/>')

    (rel,) = relationships(xml, DOC_RELS)

    assert rel.part is None
    assert rel.target == "https://example.org/x"
    assert target_of(xml, DOC_RELS, "rId3") is None


def test_an_element_with_NO_TARGET_is_stepped_over():
    xml = _rels('<Relationship Id="rId1" Type="t"/>',
                '<Relationship Id="rId2" Type="t" Target="a.xml"/>')

    assert [r.id for r in relationships(xml, DOC_RELS)] == ["rId2"]
    assert read_relationship('<Relationship Id="rId1"/>', DOC_RELS) is None


@pytest.mark.parametrize("element", [
    '<Relationship Id="rId3" Type="t" Target="footer3.xml"/>',
    '<Relationship Target="media/image5.png" Type="t" Id="rId5">',
    '<Relationship Id="rId7" Target="https://example.org/x" '
    'TargetMode="External"/>'])
def test_an_element_read_ON_ITS_OWN_is_spanned_from_its_first_character(
        element):
    """`read_relationship` is public through `package`, and a caller
    holding one element — not a rels part — says nothing about where it
    came from. The span it gets back then covers the element it handed
    over, so slicing by it returns that element whole; `relationships`
    passes the real offset and its spans cut the part instead.
    """
    rel = read_relationship(element, DOC_RELS)

    assert rel is not None
    assert element[rel.start:rel.end] == element

    part = _rels('<Relationship Id="rId1" Type="t" Target="a.xml"/>', element)
    found = read_relationship(element, DOC_RELS, part.index(element))
    assert found is not None
    assert part[found.start:found.end] == element


def test_relationships_is_not_misled_by_the_RELATIONSHIPS_element():
    """`<Relationships` begins with `<Relationship`."""
    assert relationships("<Relationships/>", DOC_RELS) == []
    assert relationships(_rels(), DOC_RELS) == []


def test_a_relationship_is_a_named_tuple_a_reader_can_unpack():
    rel = Relationship("rId1", "a.xml", "word/a.xml", 0, 10)
    rid, target, part, start, end = rel
    assert (rid, target, part, start, end) == rel


# --------------------------------------------------------------- resolving --

@pytest.mark.parametrize(("rels_part", "target", "part"), [
    (DOC_RELS, "footer3.xml", "word/footer3.xml"),
    (DOC_RELS, "../customXml/item1.xml", "customXml/item1.xml"),
    (DOC_RELS, "/media/image.png", "media/image.png"),
    (DOC_RELS, "/word/media/image1.png", "word/media/image1.png"),
    ("_rels/.rels", "docProps/core.xml", "docProps/core.xml"),
    ("_rels/.rels", "/docProps/core.xml", "docProps/core.xml"),
    ("word/_rels/header1.xml.rels", "media/image2.png",
     "word/media/image2.png"),
    ("customXml/_rels/item1.xml.rels", "itemProps1.xml",
     "customXml/itemProps1.xml"),
])
def test_a_target_resolves_against_its_rels_part_s_FOLDER(rels_part, target,
                                                          part):
    assert resolve_target(rels_part, target) == part


def test_target_of_matches_the_id_EXACTLY():
    """`rId2` is not `rId20`, nor the first id that sorts after it."""
    xml = _rels('<Relationship Id="rId20" Type="t" Target="footer9.xml"/>',
                '<Relationship Id="rId2" Type="t" Target="footer2.xml"/>')

    assert target_of(xml, DOC_RELS, "rId2") == "word/footer2.xml"
    assert target_of(xml, DOC_RELS, "rId3") is None


def test_rid_for_finds_the_relationship_by_the_PART_it_names():
    """Two spellings of one part, relative and absolute, are one part."""
    xml = _rels('<Relationship Id="rId1" Type="t" Target="other.xml"/>',
                '<Relationship Id="rId6" Type="t" '
                'Target="/word/footer1.xml"/>')

    assert rid_for(xml, DOC_RELS, "word/footer1.xml") == "rId6"
    assert rid_for(xml, DOC_RELS, "word/footer2.xml") is None


def test_rid_for_does_not_answer_an_EMPTY_id():
    """An id of "" is no id: a caller searching the body for
    `r:id=""` would match every empty attribute."""
    xml = _rels('<Relationship Type="t" Target="footer1.xml"/>',
                '<Relationship Id="" Type="t" Target="footer1.xml"/>',
                '<Relationship Id="rId8" Type="t" Target="footer1.xml"/>')

    assert rid_for(xml, DOC_RELS, "word/footer1.xml") == "rId8"


# ----------------------------------------------------------- the callers --

def _png(width: int, height: int) -> bytes:
    ihdr = struct.pack(">II", width, height) + b"\x08\x06\x00\x00\x00"
    chunk = b"IHDR" + ihdr
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(ihdr)) + chunk
            + struct.pack(">I", zlib.crc32(chunk)))


def _drawing(rid: str) -> str:
    return ('<w:p><w:r><w:drawing><wp:inline><wp:extent cx="5486400" '
            'cy="3200400"/><a:graphic><a:graphicData><pic:pic>'
            f'<pic:blipFill><a:blip r:embed="{rid}"/></pic:blipFill>'
            '<a:spPr><a:xfrm><a:ext cx="5486400" cy="3200400"/></a:xfrm>'
            "</a:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>"
            "</w:drawing></w:r></w:p>")


def test_replace_image_writes_the_part_an_ABSOLUTE_target_names(tmp_path):
    """`/media/image.png` is the package's `media/image.png`: one corpus
    package (Lifetime Inequalities, "Gradients in VSLY") is written so.
    `_relationship_target` returned "word/" + the Target, so the new
    picture went into a `word/media/image.png` nothing drew, and the
    figure on the page did not change."""
    parts = make_parts("")
    parts["word/document.xml"] = document(
        para(run("Figure 1. Gradients")) + _drawing("rId5")).encode("utf-8")
    parts[DOC_RELS] = _rels(
        '<Relationship Id="rId5" Type="t" Target="/media/image.png"/>'
    ).encode("utf-8")
    parts["media/image.png"] = _png(400, 300)
    new = tmp_path / "new.png"
    new.write_bytes(_png(800, 600))

    written = replace_image(parts, "Figure 1.", new)

    assert written == "media/image.png"
    assert parts["media/image.png"] == _png(800, 600)
    assert "word/media/image.png" not in parts


def test_relationship_target_still_refuses_an_id_it_does_not_hold():
    from docxkit.errors import PackageError

    with pytest.raises(PackageError, match="rId4 not found"):
        _relationship_target(_rels(), "rId4")


def test_strip_parts_unwires_a_relationship_written_with_a_CLOSE_TAG():
    """The relationship stayed, pointing at a part no longer in the
    package: what Word reports as unreadable content."""
    parts = make_parts("")
    parts["customXml/item1.xml"] = b"<b:Sources/>"
    parts[DOC_RELS] = _rels(
        '<Relationship Id="rId3" Type="t" Target="../customXml/item1.xml">'
        "</Relationship>",
        '<Relationship Id="rId4" Type="t" Target="styles.xml"/>'
    ).encode("utf-8")

    strip_parts(parts, ("customXml/",))

    rels = parts[DOC_RELS].decode("utf-8")
    assert "item1.xml" not in rels
    assert 'Target="styles.xml"' in rels


def test_a_relationship_with_a_CLOSE_TAG_is_a_reference():
    parts = {"_rels/.rels": _rels(
        '<Relationship Id="rId1" Type="t" Target="docProps/custom.xml">'
        "</Relationship>").encode("utf-8")}

    assert _references(parts) == {"docProps/custom.xml": "_rels/.rels"}


def test_a_picture_drawn_through_a_CLOSE_TAG_relationship_is_REACHED():
    """`prune_media` drops what `was` drew and `parts` does not. A
    relationship it could not read made a picture the page still shows
    look undrawn on both sides, which is safe; reading it on one side
    only would not be. Both sides read alike now, and the picture the
    accept deleted goes."""
    rels = _rels(
        '<Relationship Id="rId5" Type="t" Target="media/image1.png">'
        "</Relationship>",
        '<Relationship Id="rId6" Type="t" Target="media/image2.png">'
        "</Relationship>").encode("utf-8")
    was = make_parts("")
    was["word/document.xml"] = document(
        _drawing("rId5") + _drawing("rId6")).encode("utf-8")
    was[DOC_RELS] = rels
    was["word/media/image1.png"] = _png(4, 3)
    was["word/media/image2.png"] = _png(4, 3)
    parts = dict(was)
    parts["word/document.xml"] = document(_drawing("rId5")).encode("utf-8")

    assert prune_media(parts, was=was) == ["word/media/image2.png"]
    assert "word/media/image1.png" in parts


# ------------------------------------------------- one `_rels`, 2026-12-20 --
# The helpers above live in `docxkit._rels` since 2026-12-20, moved there
# as they stood from `package`, three `hygiene` halves and
# `_compare_read`. The import path did not move: the papers and the rest
# of the package read them where they always did.

#: module -> every name that left it for `_rels`, and must still be there.
_MOVED = {
    "package": """
        Relationship add_relationship next_rid read_relationship
        relationships rels_name resolve_target rid_for target_of
        _RELATIONSHIP_OPEN_RE _RELS_EMPTY_RE _RELS_XML _REL_ID_RE
        _REL_TARGET_RE""",
    "_hygiene_parts": "_is_rels",
    "_hygiene_furniture": "_DOC_RELS _ID_RE _free_rid _references",
    "_hygiene_settings": "_PKG_RELS",
    "_compare_read": "_rel_targets",
    # the facade offered each of them too, and one from `package`
    "hygiene": """
        _DOC_RELS _ID_RE _PKG_RELS _free_rid _is_rels _references
        next_rid relationships rels_name target_of""",
}


@pytest.mark.parametrize("module", sorted(_MOVED))
def test_a_name_that_moved_to_rels_is_still_where_it_WAS(module):
    """Not a copy left behind: the same object, so there is one reading
    of a rels part and a fix to it reaches every caller."""
    import importlib

    rels = importlib.import_module("docxkit._rels")
    was = importlib.import_module(f"docxkit.{module}")
    names = _MOVED[module].split()

    assert names, module
    for name in names:
        assert getattr(was, name) is getattr(rels, name), (
            f"docxkit.{module}.{name} is not docxkit._rels.{name}")


def test_everything_rels_DECLARES_is_declared_by_package():
    """`_rels` is private; `package` is the surface a paper imports."""
    from docxkit import _rels, package

    assert len(_rels.__all__) == 9
    assert set(_rels.__all__) <= set(package.__all__)
