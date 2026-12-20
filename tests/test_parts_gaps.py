"""Comment removal, footnotes and package hygiene.

All three were already solved inside DSI; these are the behaviours that
matter, tested where the papers can share them.
"""
from __future__ import annotations

import re

import pytest
from conftest import NS, PAST_THE_INT_CACHE, comment, make_parts, para, run

from docxkit.comments import read_all, remove
from docxkit.errors import AnchorError, PackageError
from docxkit.footnotes import append, find, find_all, remap, renumber_map
from docxkit.hygiene import (
    MATH_DOWNGRADES,
    carry_properties,
    restore_math_glyphs,
    restore_parts,
    strip_parts,
)
from docxkit.package import core_property

# --------------------------------------------------------------- comments ---


def _commented(*ids: int) -> dict[str, bytes]:
    body = "".join(
        f'<w:p><w:commentRangeStart w:id="{i}"/>{run(f"text {i}")}'
        f'<w:commentRangeEnd w:id="{i}"/><w:r><w:rPr>'
        f'<w:rStyle w:val="CommentReference"/></w:rPr>'
        f'<w:commentReference w:id="{i}"/></w:r></w:p>' for i in ids)
    parts = make_parts(body, comment_items=tuple(
        comment(i, f"note {i}", para_id=f"AAAA{i:04d}") for i in ids))
    parts["word/commentsExtended.xml"] = (
        f"<w15:commentsEx {NS}>" + "".join(
            f'<w15:commentEx w15:paraId="AAAA{i:04d}" w15:done="0"/>'
            for i in ids) + "</w15:commentsEx>").encode("utf-8")
    parts["word/commentsIds.xml"] = (
        f"<w16cid:commentsIds {NS}>" + "".join(
            f'<w16cid:commentId w16cid:paraId="AAAA{i:04d}" '
            f'w16cid:durableId="000000{i:02d}"/>' for i in ids)
        + "</w16cid:commentsIds>").encode("utf-8")
    parts["word/commentsExtensible.xml"] = (
        f"<w16cex:commentsExtensible {NS}>" + "".join(
            f'<w16cex:commentExtensible w16cex:durableId="000000{i:02d}" '
            f'w16cex:dateUtc="2026-07-29T00:00:00Z"/>' for i in ids)
        + "</w16cex:commentsExtensible>").encode("utf-8")
    return parts


def test_read_all_lists_id_author_and_text():
    got = read_all(_commented(1, 2))
    assert [(c[0], c[2]) for c in got] == [("1", "note 1"), ("2", "note 2")]
    assert all(author == "Tester" for _, author, _ in got)


def test_remove_clears_all_six_places():
    """Deleting only the definition leaves dangling anchors, which Word
    reports as unreadable content."""
    parts = _commented(1, 2)
    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert 'w:id="1"' not in doc, "an anchor survived in document.xml"
    assert "commentReference" in doc, "comment 2's reference was destroyed"
    for name, needle in (
            ("word/comments.xml", "note 1"),
            ("word/commentsExtended.xml", "AAAA0001"),
            ("word/commentsIds.xml", "AAAA0001"),
            ("word/commentsExtensible.xml", "00000001")):
        assert needle not in parts[name].decode("utf-8"), f"{name} kept it"


def test_remove_leaves_the_other_comments_intact():
    parts = _commented(1, 2, 3)
    remove(parts, ["2"])
    assert [c[0] for c in read_all(parts)] == ["1", "3"]
    for name, needle in (("word/commentsExtended.xml", "AAAA0001"),
                         ("word/commentsIds.xml", "AAAA0003")):
        assert needle in parts[name].decode("utf-8")


def test_remove_several_at_once_and_report_the_count():
    parts = _commented(1, 2, 3)
    assert remove(parts, ["1", "3"]) == 2
    assert [c[0] for c in read_all(parts)] == ["2"]


def test_remove_nothing_is_a_noop():
    parts = _commented(1)
    before = dict(parts)
    assert remove(parts, []) == 0
    assert parts == before


def _emptied(parts: dict[str, bytes], cid: int) -> dict[str, bytes]:
    """`parts` with comment `cid` written EMPTY, as CT_Comment allows."""
    com = parts["word/comments.xml"].decode("utf-8")
    full = comment(cid, f"note {cid}", para_id=f"AAAA{cid:04d}")
    assert full in com
    parts["word/comments.xml"] = com.replace(
        full, f'<w:comment w:id="{cid}" w:author="Tester" '
              f'w:date="2026-07-29T00:00:00Z" w:initials="T"/>').encode()
    return parts


def test_read_all_lists_an_EMPTY_comment_and_the_one_after_it():
    """`<w:comment .../>` opens nothing. Read as an open tag it ran on to
    comment 2's close, and the list said comment 1 held comment 2's
    words while comment 2 was not in it at all."""
    parts = _emptied(_commented(1, 2), 1)

    assert read_all(parts) == [("1", "Tester", ""), ("2", "Tester", "note 2")]


#: One comment's three extension entries, each in the attribute order
#: Word does NOT write. The schema fixes no order, and a reader that
#: insists on Word's finds nothing to remove.
_REORDERED = {
    "word/commentsExtended.xml": (
        '<w15:commentEx w15:paraId="AAAA0001" w15:done="0"/>',
        '<w15:commentEx w15:done="0" w15:paraId="AAAA0001"/>'),
    "word/commentsIds.xml": (
        '<w16cid:commentId w16cid:paraId="AAAA0001" '
        'w16cid:durableId="00000001"/>',
        '<w16cid:commentId w16cid:durableId="00000001" '
        'w16cid:paraId="AAAA0001"/>'),
    "word/commentsExtensible.xml": (
        '<w16cex:commentExtensible w16cex:durableId="00000001" '
        'w16cex:dateUtc="2026-07-29T00:00:00Z"/>',
        '<w16cex:commentExtensible w16cex:dateUtc="2026-07-29T00:00:00Z" '
        'w16cex:durableId="00000001"/>'),
}


@pytest.mark.parametrize("part", sorted(_REORDERED))
def test_remove_clears_extension_entries_written_in_ANOTHER_attribute_order(
        part):
    """`<w15:commentEx w15:paraId=…`, `<w16cid:commentId w16cid:paraId=…
    w16cid:durableId=…` and `<w16cex:commentExtensible w16cex:durableId=…`
    each insisted on Word's order. An entry written otherwise was not
    removed — and a commentsIds entry written durableId-first gave no
    durableId, so the commentsExtensible entry stayed too: extension
    records for a comment that no longer exists."""
    parts = _commented(1, 2)
    word, other = _REORDERED[part]
    xml = parts[part].decode("utf-8")
    assert word in xml
    parts[part] = xml.replace(word, other).encode("utf-8")

    assert remove(parts, ["1"]) == 1

    for name, needle in (("word/commentsExtended.xml", "AAAA0001"),
                         ("word/commentsIds.xml", "AAAA0001"),
                         ("word/commentsExtensible.xml", "00000001")):
        assert needle not in parts[name].decode("utf-8"), f"{name} kept it"
    for name, needle in (("word/commentsExtended.xml", "AAAA0002"),
                         ("word/commentsIds.xml", "AAAA0002"),
                         ("word/commentsExtensible.xml", "00000002")):
        assert needle in parts[name].decode("utf-8"), f"{name} lost comment 2"


def test_remove_reads_a_comment_paragraph_whose_paraId_is_not_FIRST():
    """The thread key is the comment body paragraph's `w14:paraId`, and
    the reader wants `<w:p …>` with anything before it. Word writes the
    paraId first in 441,435 of 441,500 paragraphs in 600 corpus packages
    on this machine — and in 65 it does not, after an `w:rsidR`. Wanting
    it first, the comment loses its key: its three extension entries
    stay behind for a comment that no longer exists."""
    parts = _commented(1, 2)
    com = parts["word/comments.xml"].decode("utf-8")
    word = '<w:p w14:paraId="AAAA0001"'
    assert word in com
    parts["word/comments.xml"] = com.replace(
        word, '<w:p w:rsidR="00713F42" w14:paraId="AAAA0001"').encode("utf-8")

    assert remove(parts, ["1"]) == 1

    for name, needle in (("word/commentsExtended.xml", "AAAA0001"),
                         ("word/commentsIds.xml", "AAAA0001"),
                         ("word/commentsExtensible.xml", "00000001")):
        assert needle not in parts[name].decode("utf-8"), f"{name} kept it"


def test_remove_reads_a_durableId_with_HEX_LETTERS_in_it():
    """A durableId is eight hex digits, and letters are the ordinary
    case: this module mints them from `0x6B000000`, and 1,013 of the
    1,050 in 600 corpus packages here carry one. Read as decimal the id
    is not found, so the comment's `commentsExtensible` entry survives
    it — the one part keyed by durableId rather than by paraId, and the
    only extension entry every fixture in this file could spell with
    digits alone."""
    parts = _commented(1, 2)
    for name in ("word/commentsIds.xml", "word/commentsExtensible.xml"):
        xml = parts[name].decode("utf-8")
        assert "00000001" in xml
        parts[name] = xml.replace("00000001", "6B000001").encode("utf-8")

    assert remove(parts, ["1"]) == 1

    ext = parts["word/commentsExtensible.xml"].decode("utf-8")
    assert "6B000001" not in ext, "the extensible entry outlived its comment"
    assert "00000002" in ext, "comment 2 lost its entry"


def _id_second(xml: str, cid: int) -> str:
    """Comment `cid`'s three anchors with `w:displacedByCustomXml` in
    front of the id — the attribute `_anchor_re`'s docstring names, on
    the side of the id nothing had a fixture for."""
    out = xml
    for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
        out = out.replace(
            f'<w:{tag} w:id="{cid}"/>',
            f'<w:{tag} w:displacedByCustomXml="next" w:id="{cid}"/>')
    assert out.count("displacedByCustomXml") == 3, out
    return out


def test_remove_drops_anchors_whose_id_is_not_their_FIRST_attribute():
    """`<w:… w:id="1" w:displacedByCustomXml="next"/>` is already
    covered by the tail of the pattern; the same two attributes in the
    other order were not, and XML fixes neither. Not found, the range
    and the reference stay in the body pointing at a comment that is
    gone, which is what Word calls unreadable content.

    No corpus package here writes one that way — all 3,156 anchors in
    600 of them put the id first — so this pins what the `[^>]*` in
    front of `w:id` is for rather than a habit anyone has met.
    """
    parts = _commented(1, 2)
    parts["word/document.xml"] = _id_second(
        parts["word/document.xml"].decode("utf-8"), 1).encode("utf-8")

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert 'w:id="1"' not in doc, "an anchor survived in document.xml"
    assert 'w:id="2"' in doc, "comment 2's anchors were destroyed"


def _spaced(xml: str, cid: int) -> str:
    """Comment `cid`'s three anchors closed ` />`, as another producer
    writes them (30 of each in 4 of 2,954 corpus packages)."""
    out = xml
    for tag in ("commentRangeStart", "commentRangeEnd", "commentReference"):
        out = out.replace(f'<w:{tag} w:id="{cid}"/>',
                          f'<w:{tag} w:id="{cid}" />')
    assert out.count(" />") == 3, out
    return out


def test_remove_drops_anchors_closed_WITH_A_SPACE():
    """Each anchor was matched as the exact string `<w:… w:id="1"/>`, so
    a ` />` spelling survived the removal: a range and a reference to a
    comment that is gone."""
    parts = _commented(1, 2)
    parts["word/document.xml"] = _spaced(
        parts["word/document.xml"].decode("utf-8"), 1).encode("utf-8")

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert 'w:id="1"' not in doc, doc
    assert "text 1" in doc and "text 2" in doc, "the author's prose"
    assert '<w:commentReference w:id="2"/>' in doc


@pytest.mark.parametrize("gone,left", [("1", "2"), ("2", "1")])
def test_removing_one_comment_beside_an_EMPTY_one_removes_only_it(gone, left):
    """Removing the empty comment cut comment 2's definition with it,
    leaving comment 2's anchors in the body pointing at nothing — what
    Word calls unreadable content. Removing comment 2 found no comment 2
    to cut, and reported 0."""
    parts = _emptied(_commented(1, 2), 1)

    assert remove(parts, [gone]) == 1

    assert [c[0] for c in read_all(parts)] == [left]
    doc = parts["word/document.xml"].decode("utf-8")
    assert f'<w:commentReference w:id="{left}"/>' in doc
    assert f'<w:commentReference w:id="{gone}"/>' not in doc


# -------------------------------------------------------------- footnotes ---

FOOTNOTES = (
    f"<w:footnotes {NS}>"
    f'<w:footnote w:id="-1"><w:p>{run("separator")}</w:p></w:footnote>'
    f'<w:footnote w:id="0"><w:p>{run("continuation")}</w:p></w:footnote>'
    f'<w:footnote w:id="6"><w:p>{run("EU-11 member states in our sample.")}'
    "</w:p></w:footnote>"
    f'<w:footnote w:id="7"><w:p>{run("Data are from the LFS.")}'
    "</w:p></w:footnote></w:footnotes>")


def test_find_all_skips_words_separator_notes():
    assert [f.id for f in find_all(FOOTNOTES)] == ["6", "7"]
    assert len(find_all(FOOTNOTES, include_reserved=True)) == 4


def test_find_locates_by_text():
    assert find(FOOTNOTES, "EU-11").id == "6"


def test_find_rejects_an_ambiguous_or_missing_anchor():
    with pytest.raises(AnchorError, match="0 hits"):
        find(FOOTNOTES, "nowhere")
    with pytest.raises(AnchorError, match="2 hits"):
        find(FOOTNOTES, "e")            # matches both notes


def test_append_adds_inside_the_paragraph():
    """A run placed directly in w:footnote makes Word reject the part."""
    out = append(FOOTNOTES, "EU-11", " See also Kim (2025).")
    note = find(out, "EU-11")
    assert note.text.endswith("See also Kim (2025).")
    assert "</w:p></w:footnote>" in note.xml
    assert note.xml.index("<w:r>") > note.xml.index("<w:p>")


def test_renumber_map_matches_on_text_not_id():
    """Word renumbers ids on save, so the same note has a different id in
    the author's copy."""
    authors = FOOTNOTES.replace('w:id="6"', 'w:id="4"').replace(
        'w:id="7"', 'w:id="5"')
    assert renumber_map(authors, FOOTNOTES) == {"4": "6", "5": "7"}


def test_remap_rewrites_the_references():
    para_xml = ('<w:p><w:r><w:footnoteReference w:id="4"/></w:r>'
                '<w:r><w:footnoteReference w:id="5"/></w:r></w:p>')
    out = remap(para_xml, {"4": "6", "5": "7"})
    assert 'w:id="6"' in out and 'w:id="7"' in out
    assert 'w:id="4"' not in out


def test_remap_leaves_unmapped_ids_alone():
    para_xml = '<w:p><w:r><w:footnoteReference w:id="9"/></w:r></w:p>'
    assert remap(para_xml, {"4": "6"}) == para_xml


# ---------------------------------------------------------------- hygiene ---


# `hygiene.py` was one file of 2,331 lines until 2026-12-20 and is a
# facade over six halves since. The import path is the API the papers
# build against, and `tracked`, `cli`, the oracles and this suite reach
# its private helpers through it too.

#: Everything the module's namespace held the day before the split, bar
#: the standard library: what it defined and what it had imported from
#: `_xml`, `package` and `errors`.
_HYGIENE_NAMES = """
    CARRIED_PROPERTIES COMMENTS COMMENT_RANGE_START_RE
    COMMENT_REFERENCE_RE CORE_PART CUSTOM_XML DOCUMENT Furniture
    MATH_DOWNGRADES NOTE_LEADS PARA_RE P_TAG_RE PackageError Parts
    SmartenReport SpacingReport T_PARTS_RE _AFTER_TRACK _BEFORE_TRACK
    _CLOSING_SINGLE_RE _COMMENT_RE _CONTENT_TYPES _CORE_CT _CORE_REL_TYPE
    _DOC_RELS _ELISION_RE _EMPTY_CORE _FALLBACK_CLOSE _FALLBACK_OPEN_RE
    _HDR_FTR_RE _ID_RE _MARK_RPR_RE _MATH_T_RE _OBJECTS _OMATH_RE
    _ON_OFF_FALSE _OPENS_AFTER _PKG_RELS _REVISION_VIEW_RE
    _SECTION_DEFAULTS _SECTION_PROPS _SECT_REF_RE _SETTINGS
    _SPACING_OPEN_RE _TRACK
    _TRACK_ANY_RE _TRACK_ON_RE _VIEW_RE _WT_RE _append_before_close
    _as_utf8 _balanced_end _comment_counts _comment_key _comment_note
    _comment_paragraphs _declared_before _declined _dedupe_comment_keys
    _downgraded _drop_comment_anchors _drop_fallbacks _first_opens
    _free_rid _furniture_map _furniture_print _inherited
    _is_equation_carrier _is_heading _is_note _is_rels _joined _live_ppr
    _opens_a_quote _own_children _own_elements _own_spacing _page_switches
    _part_of_rid _prints_of _put_back _reached _references
    _restore_by_equation _restore_section_references _rid_for
    _section_bound _section_refs _section_spans _set_before _smarten_para
    _source_type _switched_on _typed_ref _unambiguous _unrename_furniture
    carry_properties core_property dedupe_comments element_spans escape
    furniture furniture_changes furniture_pages furniture_slots
    hidden_markup keep_tracking live_properties live_section
    mask_volatile_fields next_rid own_properties prune_media relationships
    rels_name renumbered_furniture restore_math_glyphs restore_parts
    section_properties set_core_property set_para_property show_markup
    smarten smarten_parts strip_parts table_spacing target_of text_parts
    unrenumber_furniture visible_text
""".split()  # noqa: SIM905  a list of 130 literals reads worse

_HYGIENE_HALVES = ("_hygiene_parts", "_hygiene_furniture",
                   "_hygiene_settings", "_hygiene_comments",
                   "_hygiene_typography", "_hygiene_maths")


def test_the_hygiene_facade_still_offers_every_name():
    import docxkit.hygiene as H
    assert len(_HYGIENE_NAMES) == 130
    gone = [n for n in (*_HYGIENE_NAMES, *H.__all__) if not hasattr(H, n)]
    assert not gone, f"{gone} vanished from the facade"


def test_a_name_REBOUND_on_the_hygiene_facade_has_no_caller_in_a_half():
    """The suite rebinds three functions on `docxkit.hygiene` to fake a
    stage of `tracked.build`, which reads each as `_hygiene.<name>` and
    so sees the fake. A half that called one of them by its own name
    would go on calling the real one — and nothing would say so. None
    does; this holds that, and it is the condition for moving any of
    the three out of the half its callers are in."""
    import ast
    from pathlib import Path

    import docxkit
    rebound = {"restore_parts", "furniture_changes", "restore_math_glyphs"}
    src = Path(docxkit.__file__).parent
    read = 0
    for half in _HYGIENE_HALVES:
        tree = ast.parse((src / f"{half}.py").read_text(encoding="utf-8"))
        names = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name)]
        read += len(names)
        assert not rebound & set(names), (
            f"{half} calls {sorted(rebound & set(names))} by name")
    assert read > 2000, f"only {read} names — is the walk reading?"


def _with_custom_xml() -> dict[str, bytes]:
    parts = make_parts(para(run("body")))
    parts["customXml/item1.xml"] = b"<b:Sources/>"
    parts["customXml/itemProps1.xml"] = b"<ds:datastoreItem/>"
    parts["[Content_Types].xml"] = (
        b'<Types><Override PartName="/customXml/itemProps1.xml" '
        b'ContentType="application/xml"/>'
        b'<Override PartName="/word/document.xml" ContentType="doc"/>'
        b"</Types>")
    parts["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="../customXml/item1.xml"/>'
        b'<Relationship Id="rId2" Target="styles.xml"/></Relationships>')
    return parts


def test_strip_parts_removes_the_tree_and_its_references():
    """A dangling Override or relationship is what Word calls unreadable
    content."""
    parts = _with_custom_xml()
    dropped = strip_parts(parts)
    assert dropped == ["customXml/item1.xml", "customXml/itemProps1.xml"]
    assert not any(n.startswith("customXml/") for n in parts)
    ct = parts["[Content_Types].xml"].decode("utf-8")
    rels = parts["word/_rels/document.xml.rels"].decode("utf-8")
    assert "customXml" not in ct and "customXml" not in rels
    assert "/word/document.xml" in ct, "unrelated overrides must survive"
    assert 'Id="rId2"' in rels, "unrelated relationships must survive"


def test_strip_parts_never_touches_the_manuscript():
    parts = _with_custom_xml()
    before = parts["word/document.xml"]
    strip_parts(parts)
    assert parts["word/document.xml"] == before


def test_strip_parts_on_a_clean_package_is_a_noop():
    parts = make_parts(para(run("body")))
    before = dict(parts)
    assert strip_parts(parts) == []
    assert parts == before


# Word's Compare drops the customXml data store on EVERY rebuild, and
# `promote` then copies the batch over working.docx — so the loss reaches
# the live manuscript in one step, with lint clean and validate PASSing
# (Parental Style 2026-08-12).

def test_restore_parts_puts_the_tree_back_with_its_references():
    source = _with_custom_xml()
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)                    # exactly what Compare leaves

    back = restore_parts(rebuilt, source)
    assert back == ["customXml/item1.xml", "customXml/itemProps1.xml"]
    assert rebuilt["customXml/item1.xml"] == source["customXml/item1.xml"]
    ct = rebuilt["[Content_Types].xml"].decode("utf-8")
    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert 'PartName="/customXml/itemProps1.xml"' in ct
    assert 'Target="../customXml/item1.xml"' in rels
    assert ct.count("</Types>") == 1 and rels.count("</Relationships>") == 1


def _content_type_first(parts: dict[str, bytes]) -> dict[str, bytes]:
    """The same `[Content_Types].xml`, each Override written ContentType
    first — as 517 Overrides in 50 of 2,954 corpus packages are."""
    ct = parts["[Content_Types].xml"].decode("utf-8")
    parts["[Content_Types].xml"] = re.sub(
        r'<Override (PartName="[^"]*") (ContentType="[^"]*")/>',
        r"<Override \2 \1/>", ct).encode("utf-8")
    assert parts["[Content_Types].xml"] != ct.encode("utf-8")
    return parts


def test_strip_parts_removes_an_Override_written_CONTENT_TYPE_FIRST():
    """`<Override PartName=` demanded the PartName first. The Override of
    a part that is gone stayed — a content type for nothing, which Word
    calls unreadable content."""
    parts = _content_type_first(_with_custom_xml())

    strip_parts(parts)

    ct = parts["[Content_Types].xml"].decode("utf-8")
    assert "customXml" not in ct
    assert "/word/document.xml" in ct, "unrelated overrides must survive"


def test_restore_parts_carries_an_Override_written_CONTENT_TYPE_FIRST():
    """...and on the way back the source's Override was not found, so the
    restored part came back with no content type at all."""
    source = _content_type_first(_with_custom_xml())
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)

    restore_parts(rebuilt, source)

    ct = rebuilt["[Content_Types].xml"].decode("utf-8")
    assert 'PartName="/customXml/itemProps1.xml"' in ct


def test_a_relationship_ALREADY_pointing_at_the_tree_is_not_doubled():
    """Word drops the PART and can leave the reference behind. Adding a
    second relationship to the same target — on a fresh id, so nothing
    downstream sees a duplicate — is what makes Word open the file with
    a repair warning, which is the failure this whole function exists to
    avoid."""
    source = _with_custom_xml()
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)
    # the rels entry survived the rebuild; the part did not
    rebuilt["word/_rels/document.xml.rels"] = (
        source["word/_rels/document.xml.rels"])

    restore_parts(rebuilt, source)

    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert rels.count('Target="../customXml/item1.xml"') == 1


def test_a_restored_relationship_takes_a_FREE_id():
    """The source's rId is somebody else's relationship in the rebuild,
    and Word opens a duplicated id with a repair warning."""
    source = _with_custom_xml()
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)
    # the rebuild has since minted rId1 for something of its own
    rebuilt["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" Target="fontTable.xml"/>'
        b'<Relationship Id="rId2" Target="styles.xml"/></Relationships>')

    restore_parts(rebuilt, source)
    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    ids = re.findall(r'Id="(rId\d+)"', rels)
    assert len(ids) == len(set(ids)), rels
    assert 'Target="fontTable.xml"' in rels, "the id's owner was overwritten"
    assert "customXml" in rels


def test_restore_parts_leaves_a_part_that_is_already_there():
    """A rescue, not a sync: the target's own copy is the newer one."""
    source = _with_custom_xml()
    live = _with_custom_xml()
    live["customXml/item1.xml"] = b"<b:Sources>newer</b:Sources>"
    assert restore_parts(live, source) == []
    assert live["customXml/item1.xml"] == b"<b:Sources>newer</b:Sources>"


# The same loss one level down, on the FIELDS of docProps/core.xml. Word
# rebuilds that part with only lastModifiedBy/revision/created/modified,
# so the part-level check above is SATISFIED while the title, author and
# keywords are gone — LI7's dc:title was missing for four days, twice,
# with nothing anywhere reporting it (2026-08-15).

_CORE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
    'package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:dcterms="http://purl.org/dc/terms/">'
    "<dc:title>Loneliness Risk Index</dc:title>"
    "<dc:creator>Michael Lokshin</dc:creator>"
    "<cp:keywords>loneliness; index</cp:keywords>"
    "<cp:revision>7</cp:revision>"
    '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-08-08T10:00:00Z'
    "</dcterms:modified></cp:coreProperties>")

#: What Word's Compare hands back: the part, holding its own save fields
#: and nothing the document said about itself.
_REGENERATED_CORE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
    'package/2006/metadata/core-properties" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'xmlns:dcterms="http://purl.org/dc/terms/">'
    "<cp:lastModifiedBy>Word</cp:lastModifiedBy>"
    "<cp:revision>1</cp:revision>"
    '<dcterms:modified xsi:type="dcterms:W3CDTF">2026-08-15T09:00:00Z'
    "</dcterms:modified></cp:coreProperties>")


def _titled() -> dict[str, bytes]:
    parts = make_parts(para(run("body")))
    parts["docProps/core.xml"] = _CORE.encode("utf-8")
    parts["_rels/.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="word/document.xml"/></Relationships>')
    return parts


def test_carry_properties_puts_back_what_a_regenerated_core_xml_lost():
    source = _titled()
    rebuilt = _titled()
    rebuilt["docProps/core.xml"] = _REGENERATED_CORE.encode("utf-8")

    carried = carry_properties(rebuilt, source)

    assert carried == ["dc:title", "dc:creator", "cp:keywords"]
    core = rebuilt["docProps/core.xml"].decode("utf-8")
    assert "<dc:title>Loneliness Risk Index</dc:title>" in core
    assert "<dc:creator>Michael Lokshin</dc:creator>" in core


def test_carry_properties_leaves_the_TIMESTAMPS_to_the_new_file():
    """core.xml's `modified` and `revision` belong to the file being
    written; carrying the part wholesale would backdate a deliverable to
    its source, which is why this is field by field."""
    source = _titled()
    rebuilt = _titled()
    rebuilt["docProps/core.xml"] = _REGENERATED_CORE.encode("utf-8")

    carry_properties(rebuilt, source)

    core = rebuilt["docProps/core.xml"].decode("utf-8")
    assert "2026-08-15T09:00:00Z" in core, "the redline's own save time"
    assert "2026-08-08" not in core
    assert "<cp:revision>1</cp:revision>" in core


def test_carry_properties_rebuilds_the_part_word_dropped_entirely():
    """Flat OPC carries no docProps at all, so the deliverable a journal
    opens is untitled unless the part, its content type and its package
    relationship are all put back."""
    source = _titled()
    rebuilt = make_parts(para(run("body")))
    rebuilt["_rels/.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="word/document.xml"/></Relationships>')
    rebuilt["[Content_Types].xml"] = b"<Types></Types>"

    assert "dc:title" in carry_properties(rebuilt, source)

    assert "docProps/core.xml" in rebuilt
    ct = rebuilt["[Content_Types].xml"].decode("utf-8")
    rels = rebuilt["_rels/.rels"].decode("utf-8")
    assert 'PartName="/docProps/core.xml"' in ct
    assert 'Target="docProps/core.xml"' in rels
    ids = re.findall(r'Id="(rId\d+)"', rels)
    assert len(ids) == len(set(ids)), rels
    assert core_property(rebuilt, "dc:title") == "Loneliness Risk Index"


def test_carry_properties_never_overwrites_a_value_that_is_there():
    """A rescue, not a sync — the same contract as restore_parts."""
    source = _titled()
    live = _titled()
    live["docProps/core.xml"] = _CORE.replace(
        "Loneliness Risk Index", "Loneliness Risk Index, revised").encode()

    assert carry_properties(live, source) == []
    assert core_property(live, "dc:title") == "Loneliness Risk Index, revised"


def test_carry_properties_on_a_source_with_nothing_to_say_is_a_noop():
    """No part is invented for a document that never had one."""
    source = make_parts(para(run("body")))
    rebuilt = make_parts(para(run("body")))
    assert carry_properties(rebuilt, source) == []
    assert "docProps/core.xml" not in rebuilt


def test_compare_collateral_reports_a_property_the_part_no_longer_carries():
    """The minimum the build owes a reader when the carry cannot reach
    it: the part is present, the same size class, and the value is gone."""
    from docxkit.tracked import compare_collateral

    source = _titled()
    rebuilt = _titled()
    rebuilt["docProps/core.xml"] = _REGENERATED_CORE.encode("utf-8")

    notes = compare_collateral(source, rebuilt)

    assert any("property LOST: dc:title" in n for n in notes), notes
    assert not any("cp:revision" in n for n in notes), \
        "a save field is not a document property"


def test_missing_parts_ignores_what_word_regenerates():
    """docProps/* is Word's own bookkeeping; every other absence is a
    loss. Both used to be reported with the same line."""
    from docxkit.package import missing_parts

    baseline = _with_custom_xml()
    baseline["docProps/app.xml"] = b"<Properties/>"
    batch = dict(baseline)
    del batch["docProps/app.xml"]
    assert missing_parts(batch, baseline) == []
    del batch["customXml/item1.xml"]
    assert missing_parts(batch, baseline) == ["customXml/item1.xml"]


_ZIP_DIRS = ("_rels/", "word/", "word/_rels/", "word/media/", "word/theme/")


def _with_directory_entries(path):
    """Append the five directory entries Life_Expectancy's Russian
    translation carried (2026-10-04): names ending in "/", no bytes."""
    import zipfile
    with zipfile.ZipFile(path, "a") as z:
        for name in _ZIP_DIRS:
            z.writestr(zipfile.ZipInfo(name), b"")


def test_read_parts_skips_zip_directory_entries(tmp_path):
    from docxkit.package import read_parts, write_docx

    path = tmp_path / "dirs.docx"
    write_docx(path, make_parts(para(run("body"))))
    _with_directory_entries(path)
    parts = read_parts(path)
    assert not [n for n in parts if n.endswith("/")], sorted(parts)
    assert "word/document.xml" in parts


def test_missing_parts_quiet_on_directory_entries_loud_on_a_real_loss(
        tmp_path):
    """Healthy AND broken on the same fixture: a baseline whose zip stores
    directory entries against a batch that does not reads clean, and the
    gate still fires when a REAL part is gone."""
    import zipfile

    from docxkit.package import missing_parts, read_parts

    base_path = tmp_path / "baseline.docx"
    # zipfile, not write_docx: the fixture's customXml stub is not
    # well-formed, and write_docx rightly refuses malformed XML.
    with zipfile.ZipFile(base_path, "w") as z:
        for name, blob in _with_custom_xml().items():
            z.writestr(name, blob)
    _with_directory_entries(base_path)
    baseline = read_parts(base_path)
    batch = dict(_with_custom_xml())
    assert missing_parts(batch, baseline) == []
    del batch["customXml/item1.xml"]
    assert missing_parts(batch, baseline) == ["customXml/item1.xml"]


def test_compare_does_not_report_a_directory_entry_as_removed_media(
        tmp_path):
    from docxkit._compare_read import load
    from docxkit.package import write_docx

    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    write_docx(a, make_parts(para(run("body"))))
    write_docx(b, make_parts(para(run("body"))))
    _with_directory_entries(a)
    assert "word/media/" not in load(str(a)).media
    assert load(str(a)).media == load(str(b)).media


def test_docProps_custom_is_NOT_what_word_regenerates():
    """Those are USER-DEFINED properties — Word does not synthesise them
    and neither does Compare. On a World Bank manuscript the part holds
    the sensitivity label and the "Official Use Only" content marking,
    and the prefix rule exempted it as bookkeeping: `promote` would have
    copied a redline without it over the manuscript with every gate
    green (Aging_Well R1, 2026-08-21). The thumbnail beside it stays
    exempt — 39 of 475 real manuscripts carry one."""
    from docxkit.package import missing_parts, regenerated_by_word

    assert regenerated_by_word("docProps/app.xml")
    assert regenerated_by_word("docProps/thumbnail.jpeg")
    assert not regenerated_by_word("docProps/custom.xml")

    baseline = make_parts(para(run("body")))
    baseline["docProps/custom.xml"] = b"<Properties/>"
    assert missing_parts(make_parts(para(run("body"))), baseline) == [
        "docProps/custom.xml"]


def test_remove_keeps_the_text_the_comment_was_anchored_on():
    """`_drop_reference_run` walks back to the LAST run boundary before
    the mark. Cutting at the FIRST one instead takes every earlier run
    in the paragraph with it — the prose the comment was about — and the
    existing tests only asked whether the comment's own machinery was
    gone. Seventy-two survivors sat in that walk."""
    parts = _commented(1, 2)
    remove(parts, ["1"])
    doc = parts["word/document.xml"].decode("utf-8")
    assert "text 1" in doc, "the commented prose went with the reference run"
    assert "text 2" in doc
    assert 'w:id="1"' not in doc


# ------------------------------------- math glyphs a round-trip flattens ---
#
# Word rewrites the OMML while deriving a redline and turns U+2212 into
# an ASCII hyphen doing it. Measured on AFI (2026-08-17): 2 minus signs
# in the baseline, 0 in the built batch, and the 57 in the PROSE of both
# untouched. Nothing else in the toolkit sees it — the text layer reads
# the same words and the equation still renders.

def _parts_with(math: str, *, prose: str = "unchanged prose"
                ) -> dict[str, bytes]:
    doc = (f"<w:document><w:body><w:p><w:r><w:t>{prose}</w:t></w:r>"
           f"<m:oMath><m:r><m:t>{math}</m:t></m:r></m:oMath>"
           "</w:p></w:body></w:document>")
    return {"word/document.xml": doc.encode("utf-8")}


def test_a_flattened_MINUS_is_put_back():
    built = _parts_with("a - b")
    source = _parts_with("a − b")

    restored = restore_math_glyphs(built, source)

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]
    assert "a − b" in built["word/document.xml"].decode("utf-8")


@pytest.mark.parametrize(("flat", "glyph", "what"), [
    ("ϱ=0.03", "𝜚=0.03", "a varrho discount rate"),
    ("∂Ψ/∂al", "∂Ψ/∂aℓ", "an ell instrument index"),
])
def test_the_other_glyphs_the_accept_path_flattens(flat, glyph, what):
    """U+1D71A and U+2113, measured on Aging_Well 2026-08-26.

    Word's Compare returned `𝜚` as `ϱ` in ten equations and `ℓ` as a
    plain `l` in five, and `tracked.build` refused the batch because
    accepting every revision no longer reproduced the equations. Same
    class as the minus and the prime, and invisible to every text layer:
    both flattenings are legal characters that read almost the same.
    """
    built = _parts_with(flat)
    source = _parts_with(glyph)

    restored = restore_math_glyphs(built, source)

    assert restored == [f"word/document.xml: {flat!r} -> {glyph!r}"], what
    assert glyph in built["word/document.xml"].decode("utf-8")


def test_PROSE_is_never_touched():
    """Only `m:t`. A hyphen in a sentence is a hyphen, and the
    round-trip does not rewrite prose in the first place."""
    built = _parts_with("a - b", prose="a well-known result")
    source = _parts_with("a − b", prose="a well−known result")

    restore_math_glyphs(built, source)

    assert "well-known" in built["word/document.xml"].decode("utf-8")


def test_a_run_the_source_spells_with_a_HYPHEN_is_left_alone():
    """A hyphen inside maths is a legitimate character — a range, a
    variable name — and the repair only puts back what a source really
    spells with the glyph."""
    built = _parts_with("x-y")
    source = _parts_with("x-y")

    assert restore_math_glyphs(built, source) == []
    assert "x-y" in built["word/document.xml"].decode("utf-8")


def test_an_AMBIGUOUS_form_is_dropped_rather_than_guessed():
    """Two source runs that flatten to the same text and disagree about
    WHICH character is the minus: one equation subtracts and hyphenates,
    the other hyphenates and subtracts. Nothing here can tell which this
    run was, and repairing on a coin flip rewrites the author's own
    character in whichever it guessed wrong."""
    built = _parts_with("a - b - c")
    a = {"word/document.xml": "<m:t>a − b - c</m:t>".encode()}
    b = {"word/document.xml": "<m:t>a - b − c</m:t>".encode()}

    assert restore_math_glyphs(built, a, b) == []
    assert "a - b - c" in built["word/document.xml"].decode("utf-8")


def test_a_source_that_spells_it_PLAINLY_vetoes_the_repair():
    """One source has the glyph and another does not: the same coin
    flip, and the same answer — leave it."""
    built = _parts_with("a - b")
    with_glyph = {"word/document.xml": "<m:t>a − b</m:t>".encode()}
    without = {"word/document.xml": b"<m:t>a - b</m:t>"}

    assert restore_math_glyphs(built, with_glyph, without) == []


def test_a_run_that_already_has_the_glyph_is_not_reported():
    built = _parts_with("a − b")
    source = _parts_with("a − b")

    assert restore_math_glyphs(built, source) == []


def test_footnotes_and_headers_are_repaired_too():
    """The equation the author is watching is as likely to be in a note
    as in the body, and Compare rewrites every part it touches."""
    built = {"word/footnotes.xml": b"<m:t>c - d</m:t>"}
    source = {"word/footnotes.xml": "<m:t>c − d</m:t>".encode()}

    restored = restore_math_glyphs(built, source)

    assert restored == ["word/footnotes.xml: 'c - d' -> 'c − d'"]


def test_a_document_with_no_math_glyphs_anywhere_is_a_no_op():
    built = _parts_with("a - b")
    before = dict(built)

    assert restore_math_glyphs(built, _parts_with("p + q")) == []
    assert built == before


# --------------------------------- ...and the runs Word FUSED (2026-08-27) ---
#
# Compare flattens the glyph AND redraws the run boundaries in the same
# pass, so keying on a run's whole text misses every character that
# landed in a run it did not come from. Aging_Well (A7): the source held
# '+' and '𝜚' separately, the batch held '+ϱ' as one run, and
# `tracked.build` refused the whole batch over that character after
# restoring fourteen others in the same document.

def _runs(*texts: str, prose: str = "unchanged prose") -> dict[str, bytes]:
    """One equation, its `m:t` runs split exactly where asked."""
    runs = "".join(f"<m:r><m:t>{t}</m:t></m:r>" for t in texts)
    doc = (f"<w:document><w:body><w:p><w:r><w:t>{prose}</w:t></w:r>"
           f"<m:oMath>{runs}</m:oMath></w:p></w:body></w:document>")
    return {"word/document.xml": doc.encode("utf-8")}


def test_a_glyph_in_a_run_Word_FUSED_is_put_back():
    """(A7) itself: no source run holds '+ϱ', so the run map has no
    answer and the equation has to give one."""
    built = _runs("=", "λ", "1", "+ϱ")
    source = _runs("=", "λ", "1", "+", "𝜚")

    restored = restore_math_glyphs(built, source)

    doc = built["word/document.xml"].decode("utf-8")
    assert "+𝜚" in doc
    assert restored == ["word/document.xml: equation '=λ1+ϱ' -> '=λ1+𝜚'"]


def test_the_fused_run_keeps_its_own_BOUNDARIES():
    """The characters are laid back along the boundaries the built copy
    now has — not the source's. Rewriting the fragmentation as well
    would make the repair a second edit to the equation, and a redline
    is watching."""
    built = _runs("=", "λ", "1", "+ϱ")

    restore_math_glyphs(built, _runs("=", "λ", "1", "+", "𝜚"))

    doc = built["word/document.xml"].decode("utf-8")
    assert doc.count("<m:t>") == 4, "the run count moved"
    assert "<m:t>+𝜚</m:t>" in doc


def test_a_fused_SUBSCRIPT_comma_and_minus_come_back_together():
    """The second shape from the same document: `c_{i,−j}` came back
    with ',' and '−' fused into ',-'. Two flattened characters in one
    run, and the walk has to place both."""
    built = _runs("c", "i", ",-", "j")
    source = _runs("c", "i", ",", "−", "j")

    restore_math_glyphs(built, source)

    assert "<m:t>,−</m:t>" in built["word/document.xml"].decode("utf-8")


def test_the_RUN_map_still_answers_first_where_it_can():
    """The equation pass is a fallback, not a replacement: a run the map
    can explain is reported as that run, so the log keeps naming the
    smallest thing that changed."""
    built = _parts_with("a - b")

    restored = restore_math_glyphs(built, _parts_with("a − b"))

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]


def test_an_AMBIGUOUS_equation_is_dropped_rather_than_guessed():
    """The run guard, one key longer. Two source equations flatten to
    the same thing and disagree about which character is the minus;
    neither can explain this one, so it is left as Word left it."""
    built = _runs("a", "- b", "- c")
    a = _runs("a", "− b", "- c")
    b = _runs("a", "- b", "− c")

    assert restore_math_glyphs(built, a, b) == []
    assert "<m:t>- b</m:t>" in built["word/document.xml"].decode("utf-8")


def test_an_AMBIGUOUS_equation_left_as_written_is_REPORTED():
    """Weddings, 2026-12-03: the call returned one repair and left eight
    glyphs flattened, and nothing in its answer said so. The guard is
    right; the silence was the defect."""
    built = _runs("a", "- b", "- c")
    a = _runs("a", "− b", "- c")
    b = _runs("a", "- b", "− c")
    declined: list[str] = []

    assert restore_math_glyphs(built, a, b, declined=declined) == []

    assert declined == [
        "word/document.xml: equation 'a- b- c' left as written — the "
        "sources spell it 2 ways: 'a- b− c', 'a− b- c'"]


def test_an_equation_the_RUN_pass_repaired_is_not_declined():
    """Review, 2026-12-03: the sources spell `x-1` two ways, the run map
    repairs the first equation, and the second already holds a source's
    spelling. Neither was left behind, and reporting them both printed
    "restored" and "NOT restored" for the same equation."""
    built = _runs("x", "-", "1")
    built["word/footnotes.xml"] = _runs("x-1")["word/document.xml"]
    source = _runs("x", "−", "1")
    source["word/footnotes.xml"] = _runs("x-1")["word/document.xml"]
    declined: list[str] = []

    restored = restore_math_glyphs(built, source, declined=declined)

    assert restored == ["word/document.xml: '-' -> '−'"]
    assert declined == []


def test_NOTHING_declined_is_reported_as_nothing():
    """A repaired equation, an equation no source knows, and one the
    sources agree on: none of them is a decline."""
    built = _runs("a", "- b")
    built["word/footnotes.xml"] = (
        b"<m:oMath><m:r><m:t>new</m:t></m:r></m:oMath>")
    declined: list[str] = []

    restore_math_glyphs(built, _runs("a", "− b"), declined=declined)

    assert declined == []


def test_the_ASTERISK_OPERATOR_comes_back_and_takes_its_minus_with_it():
    """Weddings, 2026-12-03: Word's save turns U+2217 into `*`. Not in the
    map, it made the whole equation unmatchable, so its minus stayed
    flattened too — beside an ASCII `*` the author typed elsewhere,
    which makes the run key `*` ambiguous and leaves it to the
    equation."""
    built = _runs("Y", "=", "β", "D", "*", "P", "-", "γ")
    built["word/footnotes.xml"] = _runs("T", "*", "P")["word/document.xml"]
    source = _runs("Y", "=", "β", "D", "∗", "P", "−", "γ")
    source["word/footnotes.xml"] = _runs("T", "*", "P")["word/document.xml"]

    restored = restore_math_glyphs(built, source)

    doc = built["word/document.xml"].decode("utf-8")
    assert "<m:t>∗</m:t>" in doc and "<m:t>−</m:t>" in doc
    assert "<m:t>*</m:t>" in built["word/footnotes.xml"].decode("utf-8")
    assert restored == [
        "word/document.xml: '-' -> '−'",
        "word/document.xml: equation 'Y=βD*P−γ' -> 'Y=βD∗P−γ'"]


def test_an_equation_that_ALREADY_agrees_is_not_reported():
    """The fallback runs over every equation, including the ones the run
    map just finished repairing. It has to be a no-op on those or an
    idempotent pass reports work on a file it did not change."""
    built = _runs("=", "λ", "1", "+𝜚")

    assert restore_math_glyphs(built, _runs("=", "λ", "1", "+", "𝜚")) == []


def test_a_DIFFERENT_equation_is_not_reached_for():
    """Keyed on the flattened text being equal, so an equation the
    source simply does not contain matches nothing. Only the boundaries
    are treated as untrustworthy — never the characters."""
    built = _runs("=", "λ", "2", "+ϱ")

    assert restore_math_glyphs(built, _runs("=", "λ", "1", "+", "𝜚")) == []
    assert "ϱ" in built["word/document.xml"].decode("utf-8")


def test_every_DOWNGRADE_is_one_character_for_one():
    """The equation walk is positional: it lays the source's characters
    back along the built copy's run widths. That is only sound while
    downgrading preserves length, and the day a mapping is added whose
    two sides differ, this test is what says so — the walk itself would
    truncate a run in silence."""
    for glyph, plain in MATH_DOWNGRADES.items():
        assert len(glyph) == 1 and len(plain) == 1, (glyph, plain)


# ------------------------------------------- the DASHES (2026-11-25) ------
#
# FLOPsExport: `λ ≈ 0.04–0.07` came back from Compare as `0.04-0.07`, in no
# revision, so both views showed a hyphen neither input had. A probe pair
# then measured every dash: en, em, non-breaking hyphen and figure dash all
# come back as a hyphen — and a LEADING en dash as U+2212.

@pytest.mark.parametrize("dash", ["–", "—", "‑", "‒"])
def test_a_flattened_DASH_is_put_back(dash):
    built = _parts_with("0.04-0.07")

    restored = restore_math_glyphs(built, _parts_with(f"0.04{dash}0.07"))

    assert restored == [f"word/document.xml: '0.04-0.07' -> '0.04{dash}0.07'"]
    assert f"0.04{dash}0.07" in built["word/document.xml"].decode("utf-8")


def test_a_dash_Word_wrote_as_a_MINUS_is_put_back():
    """The flattened form is not one character: Word wrote `–1` back as
    `−1`. Keyed on the built run as it stands, no source run is `−1`, so
    the run pass has to compare both sides downgraded. And the repair
    LOWERS a character here (U+2212 to U+2013) — every earlier entry
    raised one, which three equivalence claims had come to rely on."""
    built = _parts_with("−1")

    restored = restore_math_glyphs(built, _parts_with("–1"))

    assert restored == ["word/document.xml: '−1' -> '–1'"]
    assert "<m:t>–1</m:t>" in built["word/document.xml"].decode("utf-8")


def test_a_FUSED_equation_whose_dash_came_back_as_a_minus_is_put_back():
    """The equation pass, on the same shape: no source run holds `=−1`,
    and the equation's flattened text answers. `back` sorts BELOW `built`
    here, so a `<=` in place of the `==` guard would leave it."""
    built = _runs("x", "=−1")

    restored = restore_math_glyphs(built, _runs("x", "=", "–", "1"))

    assert restored == ["word/document.xml: equation 'x=−1' -> 'x=–1'"]
    assert "<m:t>=–1</m:t>" in built["word/document.xml"].decode("utf-8")


def test_a_hyphen_range_the_source_SPELLS_with_a_hyphen_stays():
    """The dashes widened the table, not the guard: a hyphen the source
    has is a hyphen."""
    built = _parts_with("0.04-0.07")

    assert restore_math_glyphs(built, _parts_with("0.04-0.07")) == []


# --------------------------------------- the redline's VIEW (2026-11-25) ---
#
# Word persists the Compare window's Draft view with markup hidden into
# the extracted settings.xml. FLOPsExport L3 opened 3,670 insertions as a
# clean manuscript.

_VIEW_SET = ('<w:settings xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main">{}</w:settings>')


def _view_settings(inner: str) -> dict[str, bytes]:
    return {"word/settings.xml": _VIEW_SET.format(inner).encode()}


def test_show_markup_removes_the_hidden_markup_and_the_draft_view():
    from docxkit.hygiene import show_markup

    built = _view_settings('<w:view w:val="normal"/><w:zoom w:percent="100"/>'
                      '<w:revisionView w:markup="0"/><w:trackRevisions/>')

    notes = show_markup(built, _view_settings('<w:zoom w:percent="100"/>'))

    assert built["word/settings.xml"].decode() == _VIEW_SET.format(
        '<w:zoom w:percent="100"/><w:trackRevisions/>'), \
        "only the two elements may change"
    assert len(notes) == 2 and "revisionView" in notes[0]


def test_show_markup_takes_the_VIEW_the_clean_copy_has():
    """An author who keeps the manuscript in Web Layout gets it back;
    Draft was the Compare window's, not theirs."""
    from docxkit.hygiene import show_markup

    built = _view_settings('<w:view w:val="normal"/>')

    show_markup(built, _view_settings('<w:view w:val="web"/>'))

    assert built["word/settings.xml"].decode() == _VIEW_SET.format(
        '<w:view w:val="web"/>')


def test_show_markup_leaves_a_redline_that_already_shows_alone():
    from docxkit.hygiene import show_markup

    built = _view_settings('<w:view w:val="web"/><w:zoom w:percent="90"/>')
    before = dict(built)

    assert show_markup(built, _view_settings('<w:view w:val="web"/>')) == []
    assert built == before
    assert show_markup({}, _view_settings("")) == []


@pytest.mark.parametrize(("element", "hides"), [
    ('<w:revisionView w:markup="0"/>', True),
    ('<w:revisionView w:insDel="false"/>', True),
    ('<w:revisionView w:comments="off"/>', True),
    ('<w:revisionView w:formatting="0"></w:revisionView>', True),
    ('<w:revisionView w:markup="1"/>', False),
    ('<w:revisionView/>', False),
    ("", False),
])
def test_hidden_markup_names_the_setting_that_hides_a_layer(element, hides):
    from docxkit.hygiene import hidden_markup

    found = hidden_markup(_view_settings(element))

    assert found == (element if hides else "")


# ---------------------------------------------- the relationship ids ------
#
# `_free_rid` decides which id a restored part is referenced by, and it
# had 8 survivors: the fixtures never made the WANTED id collide, which
# is the whole case it exists for — Compare renumbers the relationships
# it keeps, so the id a part had is routinely somebody else's now.

def test_the_id_a_part_HAD_is_reused_when_it_is_free():
    from docxkit.hygiene import _free_rid

    rels = '<Relationships><Relationship Id="rId1"/></Relationships>'

    assert _free_rid(rels, "rId7") == "rId7"


def test_a_TAKEN_id_moves_to_one_past_the_highest():
    """Not the next free NUMBER — one past the highest. Filling a gap
    would be legal and is not what Word does, and matching Word keeps a
    rebuilt package diffable against one it wrote."""
    from docxkit.hygiene import _free_rid

    rels = ('<Relationships><Relationship Id="rId7"/>'
            '<Relationship Id="rId3"/></Relationships>')

    assert _free_rid(rels, "rId7") == "rId8"


def test_with_no_id_wanted_the_next_one_is_taken():
    from docxkit.hygiene import _free_rid

    rels = '<Relationships><Relationship Id="rId4"/></Relationships>'

    assert _free_rid(rels, "") == "rId5"


def test_an_EMPTY_rels_file_starts_at_rId1():
    """rId0 is not a name Word writes."""
    from docxkit.hygiene import _free_rid

    assert _free_rid("<Relationships/>", "") == "rId1"


def _bare_mark(*ids: int) -> dict[str, bytes]:
    """Comment 1's reference mark sits BARE in the paragraph, with a
    text run before it — the shape a foreign or repaired document can
    carry, and the one the walk had never seen."""
    body = ""
    for i in ids:
        mark = (f'<w:commentReference w:id="{i}"/>' if i == 1 else
                f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
                f'<w:commentReference w:id="{i}"/></w:r>')
        body += (f'<w:p><w:commentRangeStart w:id="{i}"/>{run(f"text {i}")}'
                 f'<w:commentRangeEnd w:id="{i}"/>{mark}</w:p>')
    return make_parts(body, comment_items=tuple(
        comment(i, f"note {i}", para_id=f"AAAA{i:04d}") for i in ids))


def test_removing_a_comment_whose_mark_is_NOT_in_a_run_keeps_the_prose():
    """S1, found 2026-08-18 by mutation testing `_drop_reference_run`.

    The walk took the last run to START before the mark as the run
    around it. A run that CLOSED before the mark is a neighbour, so the
    deletion ran from that neighbour's start to the next `</w:r>` after
    the mark — across the paragraph and into the next one. `remove`
    returned 2 and the body came back as `<w:p></w:p>`: every word of
    both paragraphs gone, reported as success.

    The mark itself goes, because a reference to a deleted comment is
    what Word calls unreadable content."""
    parts = _bare_mark(1, 2)

    assert remove(parts, ["1", "2"]) == 2

    doc = parts["word/document.xml"].decode("utf-8")
    assert "text 1" in doc and "text 2" in doc, "the author's prose"
    assert "commentReference" not in doc, "and nothing left pointing at it"
    assert 'w:id="1"' not in doc and 'w:id="2"' not in doc


def test_a_reference_in_an_UNCLOSED_run_does_not_stop_the_walk():
    """The malformed branch's `continue`. A run that never closes is
    what a truncated or hand-repaired document carries, and the walk
    drops the reference MARK there rather than a run it cannot find the
    end of — because a reference to a comment that no longer exists is
    what Word calls unreadable content.

    `break` in its place stops at the first one, and every reference
    after it stays in the document: `remove` reports the comments gone
    and Word refuses to open the file. Two marks are what it takes to
    see, and both have to be in the same unclosed run."""
    # the SAME id twice, because the walk runs once per comment: a
    # document with one reference per comment gives that loop a single
    # pass, and `break` cannot be told from `continue` in it. Two marks
    # for one comment is what a hand-repaired or merged file carries,
    # and this module's job is to survive those.
    body = ('<w:p><w:r><w:t>the sentence someone queried</w:t>'
            '<w:commentReference w:id="1"/>'
            '<w:commentReference w:id="1"/></w:p>')
    parts = make_parts(body, comment_items=(
        comment(1, "note 1", para_id="AAAA0001"),))

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert "commentReference" not in doc, doc
    assert "the sentence someone queried" in doc, "and the prose stays"


# The `inside` test beside those branches — whether the last run to
# START before the mark is still OPEN at it — is now belt to
# `_carries_more_than`'s braces, and its mutants are equivalent because
# of that (`tools/kill_check.py`, expect_kill=False). Read as
# `>= -1` it calls every neighbour run enclosing, and the run it then
# measures reaches from that neighbour's start to the next `</w:r>`
# AFTER the mark — which always carries the neighbour's own close tag,
# so `_carries_more_than` is true and the mark alone is dropped. The
# same output, by the other guard. Repairing the S1 above turned its
# neighbour into an equivalent.


def test_removing_ONE_of_two_comments_leaves_the_other_mark_alone():
    """The same walk, run to the end: dropping comment 1's bare mark
    must not disturb comment 2's run, which is what the offsets after
    the skipped mark decide."""
    parts = _bare_mark(1, 2)

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert 'w:commentReference w:id="2"' in doc
    assert 'w:id="1"' not in doc
    assert "text 1" in doc and "text 2" in doc


def _mark_run(cid: int, *, closed: bool = True) -> str:
    ref = (f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
           f'<w:commentReference w:id="{cid}"/>')
    return ref + ("</w:r>" if closed else "")


def _prose_then_mark(cid: int, *, closed: bool = True,
                     lead: str = "") -> tuple[dict[str, bytes], str]:
    """Prose in its own run, then the reference in its own — which is
    what Word writes, and the shape that tells the ENCLOSING run from
    the neighbour before it. Returns the parts and the mark's run, so a
    caller can say exactly what removal should leave behind."""
    mark = _mark_run(cid, closed=closed)
    body = (f'<w:p>{run(lead) if lead else ""}'
            f'<w:commentRangeStart w:id="{cid}"/>'
            f'{run("the sentence someone queried")}'
            f'<w:commentRangeEnd w:id="{cid}"/>{mark}'
            f'{run("and the paragraph goes on.")}</w:p>')
    return make_parts(body, comment_items=(
        comment(cid, f"note {cid}", para_id=f"AAAA{cid:04d}"),)), mark


@pytest.mark.parametrize("lead", ["", "A", "ABC", "A longer opening clause, ",
                                  "Prose of some other length entirely so "
                                  "the offsets are nothing like round. "])
def test_removing_a_comment_drops_ITS_run_and_NOTHING_else(lead):
    """Two things at once, and the offsets decide both.

    `starts[-1]`, not `starts[0]`: both runs start before the mark, and
    taking the first deletes the sentence the comment was ABOUT along
    with the mark on it. Then `pos = close + len("</w:r>")` decides
    where the walk resumes — `close | 6` agrees with `close + 6`
    whenever the low bits happen to be clear, which one fixture settles
    by luck, so the lead varies the offset five ways.

    The assertion is the whole document: what removal leaves must be the
    original minus the three pieces that belong to the comment."""
    parts, mark = _prose_then_mark(1, lead=lead)
    before = parts["word/document.xml"].decode("utf-8")

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    want = (before.replace('<w:commentRangeStart w:id="1"/>', "")
            .replace('<w:commentRangeEnd w:id="1"/>', "").replace(mark, ""))
    assert doc == want


def test_a_reference_run_that_is_never_closed_stops_the_walk():
    """`close == -1`. Malformed, and the only question is what it costs:
    the walk stops and everything already gathered plus the rest of the
    document is handed back, rather than a slice taken to an index that
    is not there."""
    parts, _mark = _prose_then_mark(1, closed=False)
    before = parts["word/document.xml"].decode("utf-8")

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert "the sentence someone queried" in doc
    assert doc.count("<w:p>") == before.count("<w:p>")
    assert 'w:commentRangeStart w:id="1"' not in doc, "the anchor still goes"
    assert "commentReference" not in doc, (
        "and so does the mark: a reference to a comment that no longer "
        "exists is what Word calls unreadable, whatever shape the run "
        "around it was left in")


def test_a_mark_sharing_its_run_with_PROSE_costs_only_the_mark():
    """The second half of the same S1, found by review on 2026-08-18 —
    the first fix told a NEIGHBOUR run from an enclosing one, and this
    is an enclosing run that also carries the author's sentence.

    Word writes the reference alone in its own run; another producer
    need not, and dropping the run took the sentence with it and
    reported success."""
    body = ('<w:p><w:commentRangeStart w:id="1"/>'
            '<w:r><w:t>Prose the author wrote.</w:t>'
            '<w:commentReference w:id="1"/></w:r>'
            '<w:commentRangeEnd w:id="1"/>'
            + run("and the paragraph goes on.") + "</w:p>")
    parts = make_parts(body, comment_items=(
        comment(1, "note 1", para_id="AAAA0001"),))

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert "Prose the author wrote." in doc
    assert "and the paragraph goes on." in doc
    assert "commentReference" not in doc, "the mark itself still goes"


def test_a_run_holding_ONLY_the_mark_goes_with_it():
    """The other side of that test, and the shape Word writes: a run
    whose whole content is the reference, carrying nothing but the
    CommentReference style. Leaving it behind is an empty styled run in
    the middle of a sentence."""
    body = (para(run("Prose."), '<w:commentRangeStart w:id="1"/>',
                 run("anchored"), '<w:commentRangeEnd w:id="1"/>',
                 '<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
                 '<w:commentReference w:id="1"/></w:r>'))
    parts = make_parts(body, comment_items=(
        comment(1, "note 1", para_id="AAAA0001"),))

    assert remove(parts, ["1"]) == 1

    doc = parts["word/document.xml"].decode("utf-8")
    assert "CommentReference" not in doc, "the run went with the mark"
    assert "Prose." in doc and "anchored" in doc


# --- the parts a scan must not stop at (2026-08-19) ---------------------
#
# hygiene's remaining survivors, and all of one kind: every `continue`
# in these two functions was free, because each fixture's parts happened
# to be in an order where stopping early and skipping one item come to
# the same thing. A package is a dict of a dozen parts in no particular
# order, and "the media file came first this time" is not a property any
# of them can rely on.


def test_a_BINARY_part_in_the_source_does_not_end_the_glyph_scan():
    """`continue`, not `break`: a real package carries images, fonts and
    a thumbnail, and the one that sorts first is nobody's choice. Under
    `break` a manuscript with a picture in it silently loses the repair
    — and the whole point of the function is that nothing else in the
    toolkit can see the difference."""
    built = _parts_with("a - b")
    source = {"word/media/image1.png": b"\x89PNG\r\n\x1a\n not xml",
              **_parts_with("a − b")}

    restored = restore_math_glyphs(built, source)

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]


def test_a_BINARY_part_in_the_package_does_not_end_the_repair():
    """The same walk over the document being repaired."""
    built = {"word/media/image1.png": b"\x89PNG\r\n\x1a\n not xml",
             **_parts_with("a - b")}

    restored = restore_math_glyphs(built, _parts_with("a − b"))

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]
    assert built["word/media/image1.png"].startswith(b"\x89PNG")


def test_a_math_run_the_sources_say_nothing_about_is_left_exactly_as_it_is():
    """`return m.group(0)` — the whole match, not a piece of it. Every
    fixture until now had one equation and something to say about it, so
    the arm that declines to touch a run had never run. A document with
    two equations and evidence for one is the ordinary case."""
    doc = ("<w:document><w:body><w:p>"
           "<m:oMath><m:r><m:t>a - b</m:t></m:r></m:oMath>"
           "<m:oMath><m:r><m:t>x-y</m:t></m:r></m:oMath>"
           "</w:p></w:body></w:document>")
    built = {"word/document.xml": doc.encode("utf-8")}
    source = {"word/document.xml": "<m:t>a − b</m:t>".encode()}

    restored = restore_math_glyphs(built, source)

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]
    out = built["word/document.xml"].decode("utf-8")
    assert "<m:t>x-y</m:t>" in out, "untouched, tag and text"
    assert out.count("<m:t") == 2 and out.count("</m:t>") == 2


def test_a_relationship_the_rebuild_kept_does_not_end_the_restore():
    """`continue`, not `break`: Word drops some parts of a tree and
    keeps the references to others, so an entry already present is
    routinely followed by one that is missing. Under `break` the second
    tree is never restored and the package is left half repaired —
    which is the dangling-reference state this function exists to
    prevent."""
    source = _with_custom_xml()
    source["customXml/item2.xml"] = b"<b:Sources/>"
    source["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="../customXml/item1.xml"/>'
        b'<Relationship Id="rId3" Target="../customXml/item2.xml"/>'
        b'<Relationship Id="rId2" Target="styles.xml"/></Relationships>')
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)
    rebuilt["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="../customXml/item1.xml"/></Relationships>')

    restore_parts(rebuilt, source)

    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert rels.count('Target="../customXml/item1.xml"') == 1
    assert 'Target="../customXml/item2.xml"' in rels


def test_a_relationship_to_something_ELSE_does_not_end_the_restore():
    """The other `continue`: the relationships that are not ours come
    first as often as not, and every package has more of them than of
    ours."""
    source = _with_custom_xml()
    source["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId2" Target="styles.xml"/>'
        b'<Relationship Id="rId9" Target="fontTable.xml"/>'
        b'<Relationship Id="rId1" '
        b'Target="../customXml/item1.xml"/></Relationships>')
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)

    restore_parts(rebuilt, source)

    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert 'Target="../customXml/item1.xml"' in rels


def test_a_package_with_no_relationships_part_is_left_alone():
    """`_DOC_RELS in parts AND in source` — both, not either. A fragment
    assembled in memory has no rels part at all, and `or` reaches into
    the one that is missing and raises KeyError on a rescue that is
    supposed to be safe to attempt."""
    source = _with_custom_xml()
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)
    del rebuilt["word/_rels/document.xml.rels"]

    back = restore_parts(rebuilt, source)

    assert back == ["customXml/item1.xml", "customXml/itemProps1.xml"]
    assert "word/_rels/document.xml.rels" not in rebuilt


# A footer is the part `restore_parts` could not restore: its Target is
# document-relative ("footer3.xml") while the part is "word/footer3.xml",
# so the prefix test matched nothing and the file came back referenced by
# nothing — which Word ignores, with the parts gate green because the
# file is present (Aging_Well R1, 2026-08-21).

_FOOTER_TYPES = ("default", "even", "first")


def _with_footers(drop: str = "") -> dict[str, bytes]:
    """Three footers: part, Override, relationship and sectPr reference."""
    kept = [(i, t) for i, t in enumerate(_FOOTER_TYPES)
            if f"word/footer{i + 1}.xml" != drop]
    refs = "".join(f'<w:footerReference w:type="{t}" r:id="rId{i + 4}"/>'
                   for i, t in kept)
    parts = make_parts(para(run("body")) + f"<w:sectPr>{refs}</w:sectPr>")
    for i, _t in kept:
        parts[f"word/footer{i + 1}.xml"] = (
            f"<w:ftr>{para(run(f'page {i + 1}'))}</w:ftr>").encode()
    parts["[Content_Types].xml"] = (
        "<Types>" + "".join(
            f'<Override PartName="/word/footer{i + 1}.xml" '
            f'ContentType="footer"/>' for i, _t in kept)
        + "</Types>").encode("utf-8")
    parts["word/_rels/document.xml.rels"] = (
        "<Relationships>"
        '<Relationship Id="rId1" Target="styles.xml"/>' + "".join(
            f'<Relationship Id="rId{i + 4}" Target="footer{i + 1}.xml"/>'
            for i, _t in kept)
        + "</Relationships>").encode("utf-8")
    return parts


def test_a_dropped_FOOTER_is_restored_with_its_rel_AND_its_sectPr_reference():
    source = _with_footers()
    rebuilt = _with_footers(drop="word/footer3.xml")   # what Compare left

    back = restore_parts(rebuilt, source, prefixes=("word/footer3.xml",))

    assert back == ["word/footer3.xml"]
    assert rebuilt["word/footer3.xml"] == source["word/footer3.xml"]
    ct = rebuilt["[Content_Types].xml"].decode("utf-8")
    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    doc = rebuilt["word/document.xml"].decode("utf-8")
    assert 'PartName="/word/footer3.xml"' in ct
    assert '<Relationship Id="rId6" Target="footer3.xml"/>' in rels
    assert '<w:footerReference w:type="first" r:id="rId6"/>' in doc
    # …and the group stays contiguous at the head of the sectPr, which is
    # where the schema puts every header and footer reference.
    assert re.search(r"<w:sectPr>(<w:footerReference[^>]*/>){3}</w:sectPr>",
                     doc)


def test_a_footer_that_cannot_be_WIRED_is_refused_not_reported_restored():
    """The half that made the loss invisible. A part in the package that
    nothing references is the loss again, with every parts gate green
    because the file is there — so it is refused BY NAME rather than
    returned in the restored list."""
    source = _with_footers()
    rebuilt = _with_footers(drop="word/footer3.xml")
    doc = rebuilt["word/document.xml"].decode("utf-8")
    rebuilt["word/document.xml"] = re.sub(
        r"<w:sectPr>.*</w:sectPr>", "", doc).encode("utf-8")

    with pytest.raises(PackageError, match=r"word/footer3\.xml"):
        restore_parts(rebuilt, source, prefixes=("word/footer3.xml",))


def test_a_dropped_docProps_custom_is_restored_through_the_PACKAGE_rels():
    """Its relationship is in `_rels/.rels`, not the document's — the
    only rels part `restore_parts` used to read. On a World Bank
    manuscript that part carries the sensitivity label."""
    source = make_parts(para(run("body")))
    source["docProps/custom.xml"] = (
        b'<Properties><property name="ClassificationContentMarking'
        b'FooterText"><vt:lpwstr>Official Use Only</vt:lpwstr>'
        b"</property></Properties>")
    source["_rels/.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="word/document.xml"/><Relationship Id="rId3" '
        b'Target="docProps/custom.xml"/></Relationships>')
    rebuilt = make_parts(para(run("body")))
    rebuilt["_rels/.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="word/document.xml"/></Relationships>')

    back = restore_parts(rebuilt, source, prefixes=("docProps/custom.xml",))

    assert back == ["docProps/custom.xml"]
    assert (b'Target="docProps/custom.xml"' in rebuilt["_rels/.rels"])


def test_a_restored_relationship_KEEPS_its_own_id_when_that_id_is_free():
    """`f"rId{was.group(1)}" if was else ""` — the id the source used is
    the one to ask for, so a package rebuilt from a source whose ids are
    still free comes back byte-comparable to it. Only a collision moves
    it."""
    source = _with_custom_xml()
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)
    rebuilt["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId5" '
        b'Target="styles.xml"/></Relationships>')

    restore_parts(rebuilt, source)

    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert ('<Relationship Id="rId1" Target="../customXml/item1.xml"/>'
            in rels)


# --- the reference walk, read as a string (2026-08-19) ------------------
#
# `_drop_reference_run` is the function the 2026-08-18 S1 lived in, and
# it came back from the next measurement with 16 survivors — the most of
# any function in the module. The tests above go through `remove` and
# ask what SURVIVES, which is the right question for a data-loss defect
# and cannot see where the cursor lands: `pos = at + len(needle)` is
# `at | len(needle)` and `at & len(needle)` too, as long as the document
# holds ONE mark and everything after it is appended in one go.
#
# So these call the walk directly and compare the whole string. Two
# marks under one id is the shape that makes the cursor observable —
# damaged, but so is every document this function is reached for.

def _drop(doc: str, cid: str = "1") -> str:
    from docxkit.comments import _drop_reference_run
    return _drop_reference_run(doc, cid)


MARK = '<w:commentReference w:id="1"/>'


def test_TWO_marks_under_one_id_both_go_and_nothing_between_them_moves():
    """`continue`, and the cursor it continues from. A mark left behind
    is a reference to a comment that no longer exists, which is what
    Word calls unreadable content — and a cursor that lands one
    character out eats a character of the author's prose on its way to
    the second one."""
    doc = ("<w:p><w:r><w:t>Alpha.</w:t></w:r>"
           f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>{MARK}'
           "</w:r><w:r><w:t>Beta, between the two.</w:t></w:r>"
           f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>{MARK}'
           "</w:r><w:r><w:t>Gamma.</w:t></w:r></w:p>")

    assert _drop(doc, "1") == (
        "<w:p><w:r><w:t>Alpha.</w:t></w:r>"
        "<w:r><w:t>Beta, between the two.</w:t></w:r>"
        "<w:r><w:t>Gamma.</w:t></w:r></w:p>")


def test_TWO_BARE_marks_under_one_id_both_go():
    """The same, on the branch that drops only the mark. Both `continue`
    statements have to keep the walk going; under `break` the second
    mark stays in a document whose comment is gone."""
    doc = (f"<w:p>{MARK}<w:r><w:t>Between.</w:t></w:r>{MARK}</w:p>")

    assert _drop(doc, "1") == "<w:p><w:r><w:t>Between.</w:t></w:r></w:p>"


def test_a_mark_BEFORE_any_run_in_the_document_is_dropped_alone():
    """`bool(starts) and ...` — the guard, not an optimisation. With no
    run open before the mark there is no `starts[-1]` to search from,
    and under `or` the walk indexes an empty list. A mark ahead of every
    run is what a paragraph whose comment anchors its opening looks like
    after a merge."""
    doc = f"<w:p>{MARK}<w:r><w:t>The opening sentence.</w:t></w:r></w:p>"

    assert _drop(doc, "1") == (
        "<w:p><w:r><w:t>The opening sentence.</w:t></w:r></w:p>")


def test_a_run_with_NO_properties_holding_only_the_mark_goes_whole():
    """`run_xml.index(">") + 1` — the body starts after the run's own
    opening tag, and one character either side of that is either the
    `>` itself (which reads as content, so the run is kept, empty, in
    the middle of a sentence) or the first character of the mark (which
    reads as nothing left, on a run that is holding prose)."""
    doc = ("<w:p><w:r><w:t>Prose.</w:t></w:r>"
           f"<w:r>{MARK}</w:r>"
           "<w:r><w:t>More prose.</w:t></w:r></w:p>")

    assert _drop(doc, "1") == (
        "<w:p><w:r><w:t>Prose.</w:t></w:r>"
        "<w:r><w:t>More prose.</w:t></w:r></w:p>")


def test_a_run_with_ATTRIBUTES_and_no_properties_goes_whole_too():
    """`<w:r w:rsidR="00A1">` — the opening tag is longer than five
    characters, which is what makes the `index(">")` a search rather
    than a constant."""
    # twenty characters, so `index(">")` is 19 -- ODD, and `19 | 1` is
    # 19 while `19 + 1` is 20. On an even index the two agree, which is
    # every run tag whose length is odd, `<w:r>` among them
    doc = ("<w:p><w:r><w:t>Prose.</w:t></w:r>"
           f'<w:r w:rsidR="00A1">{MARK}</w:r>'
           "</w:p>")

    assert _drop(doc, "1") == "<w:p><w:r><w:t>Prose.</w:t></w:r></w:p>"


def test_another_comments_mark_is_not_touched_by_the_walk():
    """The needle carries the id, so a second comment's mark is prose as
    far as this walk is concerned — and it must come back byte for byte,
    the run around it included."""
    other = '<w:commentReference w:id="2"/>'
    doc = ("<w:p><w:r><w:t>Prose.</w:t></w:r>"
           f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>{MARK}'
           "</w:r>"
           f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>{other}'
           "</w:r></w:p>")

    assert _drop(doc, "1") == (
        "<w:p><w:r><w:t>Prose.</w:t></w:r>"
        '<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
        f"{other}</w:r></w:p>")


def test_a_document_with_no_mark_at_all_comes_back_unchanged():
    doc = "<w:p><w:r><w:t>Nothing to do here.</w:t></w:r></w:p>"

    assert _drop(doc, "1") is not None
    assert _drop(doc, "1") == doc


def test_a_run_that_is_never_CLOSED_costs_the_mark_and_nothing_else():
    """`close == -1`. The document is malformed and the walk cannot
    know where the run ends, so it takes the mark alone and leaves the
    rest exactly as it found it. Reached directly here because the
    slice a wrong branch would take (`doc[starts[-1]:5]`) is an empty
    string, and what happens to it next is an exception rather than a
    finding."""
    doc = f"<w:p><w:r><w:t>Prose.</w:t></w:r><w:r>{MARK}</w:p>"

    assert _drop(doc, "1") == "<w:p><w:r><w:t>Prose.</w:t></w:r><w:r></w:p>"


def test_a_SHARED_run_does_not_end_the_walk_either():
    """The third `continue`, and its cursor. A mark sharing its run
    with the author's prose costs only the mark -- and the walk has to
    carry on to the second mark, landing exactly past the first."""
    doc = ("<w:p>"
           f"<w:r><w:t>Prose the author wrote.</w:t>{MARK}</w:r>"
           "<w:r><w:t>Between.</w:t></w:r>"
           f"<w:r><w:t>And more prose.</w:t>{MARK}</w:r></w:p>")

    assert _drop(doc, "1") == (
        "<w:p><w:r><w:t>Prose the author wrote.</w:t></w:r>"
        "<w:r><w:t>Between.</w:t></w:r>"
        "<w:r><w:t>And more prose.</w:t></w:r></w:p>")


def test_a_relationship_with_NO_TARGET_does_not_end_the_restore():
    """The third `continue` in that walk, and the last one without a
    test — its two neighbours have had one since the round that wrote
    them. A `<Relationship>` with no `Target` is malformed and a
    rebuild can leave one; under `break` it ends the walk, and every
    tree below it is restored as a part with nothing pointing at it,
    which is the dangling half of the defect this function exists to
    avoid."""
    source = _with_custom_xml()
    source["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId7"/>'
        b'<Relationship Id="rId1" '
        b'Target="../customXml/item1.xml"/></Relationships>')
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)

    restore_parts(rebuilt, source)

    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert 'Target="../customXml/item1.xml"' in rels


def test_a_paragraph_nothing_SMARTENS_keeps_its_entities():
    """`changed = False`. The rewrite below it re-escapes every `w:t` it
    touches, so a paragraph that needed no smartening but ran the loop
    anyway comes back with its character entities resolved —
    `&#8212;` as a literal em dash. Nothing is wrong with the document
    that produces, and everything is wrong with the DIFF: a compare
    against the previous round then reports a paragraph the author
    never touched.

    The fixture has a quote in it (or the guard above returns early)
    and nothing to do with it: an apostrophe that opens a word is not
    the possessive this pass converts."""
    from docxkit.hygiene import smarten

    xml = ("<w:document><w:body><w:p><w:r>"
           "<w:t>&#8212;'tis a quote nobody pairs</w:t>"
           "</w:r></w:p></w:body></w:document>")

    out, report = smarten(xml)

    assert out == xml, out
    assert (report.apostrophes, report.quotes) == (0, 0)


# --- what the run of 2026-08-20 left in `hygiene`: 3.6 % (16/449) -----
#
# Two of the sixteen are the tests above. The rest are equivalent, each
# through kill_check:
#
# * `_is_equation_carrier`'s `rows[0]` as `rows[-1]` and `cells[-1]` as
#   `cells[1]`: the lines above raise the count to exactly one row and
#   exactly two cells.
# * `_set_before`'s `.replace("<w:spacing", ..., 1)` as `2`. The string
#   being replaced IS one matched `<w:spacing .../>` tag, so it holds
#   the needle once and a larger count finds nothing more.
# * `_set_before`'s `out != para_xml` as `is not`: `set_para_property`
#   hands back the string it was given when it changes nothing.
# * `_smarten_para`'s `stream.count('"') % 2 == 0` as `<= 0` (a
#   remainder of 2 is 0 or 1), its `ch == "'"` as `is` (a
#   one-character string is interned), its `strict=True` as `False`
#   (the two lists are built together, one entry per `w:t`), and its
#   sort key `-start()` as `~start()`, which orders identically.
# * `restore_math_glyphs`' `len(texts) == 1` as `<= 1`: `texts` is a
#   set that had something added to it, so it is never empty.
# * its `if out != text` as `>`, `>=` and `is not`. `re.sub` hands back
#   the same object when nothing matched, and every substitution this
#   makes replaces a downgraded character with the glyph it stands for
#   — MATH_DOWNGRADES maps U+2212 to a hyphen, and U+2212 sorts above
#   it — so a changed string always sorts higher. That last one is an
#   argument about the TABLE, and it is worth re-reading if a downgrade
#   is ever added whose glyph sorts BELOW its plain form.
#
# Recorded rather than argued: `table_spacing`'s `pos = m.start() +
# len(para)` read as `|`. OR never answers below `m.start()`, so the
# walk still moves forward, but it can land INSIDE the paragraph it
# just handled — and then the next search finds the same one, computes
# the same offset, and does not stop. Every fixture here agrees with
# `+` because the two numbers share no bits; what a test for the other
# case would assert is that the loop terminates, which is a test that
# hangs when it fails.


def _ref_link(anchor: str, shown: str) -> str:
    r"""A Word cross-reference field: `REF <anchor> \h`."""
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> REF {anchor} '
            r"\h </w:instrText></w:r>"
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f"<w:r><w:t>{shown}</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _doc_with_crossref(anchor: str) -> dict[str, bytes]:
    body = (f'<w:p>{_ref_link(anchor, "Table 6")}</w:p>'
            f'<w:p><w:bookmarkStart w:id="1" w:name="{anchor}"/>'
            '<w:bookmarkEnd w:id="1"/>'
            "<w:r><w:t>Table 6: Results</w:t></w:r></w:p>")
    return make_parts(body)


def test_word_re_minting_its_own_anchor_is_not_a_loss():
    from docxkit.tracked import accepted_losses, compare_collateral

    """Compare re-mints `_Ref211944524` on every build. Comparing that
    name reports a bookmark dropped and a link dropped every time, and
    `accepted_losses` is a gate `build` REFUSES on — so every paper
    using Insert > Cross-reference would fail its build for doing
    nothing."""
    before = _doc_with_crossref("_Ref211944524")
    after = _doc_with_crossref("_Ref300000001")

    assert compare_collateral(before, after) == []
    assert accepted_losses(before, after) == []


def test_an_AUTHORED_bookmark_that_goes_is_still_a_loss():
    from docxkit.tracked import compare_collateral

    """The filter names Word's reserved prefix, not 'a bookmark'."""
    before = _doc_with_crossref("Table6")
    after = make_parts("<w:p><w:r><w:t>Table 6: Results</w:t></w:r></w:p>")

    notes = compare_collateral(before, after)
    assert any("bookmark dropped: Table6" in n for n in notes), notes
    assert any("link dropped: -> Table6" in n for n in notes), notes

def test_a_picture_Compare_only_RENUMBERED_is_not_a_lost_part():
    """AFI r8, 2026-12-11: the clean copy's media ran image1 … image22
    with gaps, Compare renumbered them from 1, and the build printed
    `part LOST: word/media/image22.png` while Figure A7 drew from those
    very bytes as image21.png. A picture is its bytes, not its name."""
    from docxkit.tracked import compare_collateral

    body = make_parts("<w:p><w:r><w:t>x</w:t></w:r></w:p>")
    before = {**body, "word/media/image3.png": b"PNG-a",
              "word/media/image5.png": b"PNG-b",
              "word/media/image22.png": b"PNG-c"}
    after = {**body, "word/media/image1.png": b"PNG-a",
             "word/media/image2.png": b"PNG-b",
             "word/media/image3.png": b"PNG-c"}

    assert compare_collateral(before, after) == []


def test_a_picture_whose_BYTES_are_gone_is_still_lost():
    """Renamed is not lost; gone is. Same names, one image's bytes
    nowhere in the redline."""
    from docxkit.tracked import compare_collateral

    body = make_parts("<w:p><w:r><w:t>x</w:t></w:r></w:p>")
    before = {**body, "word/media/image3.png": b"PNG-a",
              "word/media/image5.png": b"PNG-b",
              "word/media/image7.png": b"PNG-c"}
    after = {**body, "word/media/image1.png": b"PNG-a",
             "word/media/image2.png": b"PNG-b"}

    notes = compare_collateral(before, after)

    assert notes == ["part LOST: word/media/image7.png — nothing "
                     "regenerates this; it is gone from the redline "
                     "unless you put it back"], notes


def _drawing(rid: str) -> str:
    return ('<w:r><w:drawing><a:blip xmlns:a="http://schemas.openxmlformats'
            '.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats'
            f'.org/officeDocument/2006/relationships" r:embed="{rid}"/>'
            "</w:drawing></w:r>")


def _swapped_figure(*, also: str = "", header: bool = False
                    ) -> dict[str, bytes]:
    """A redline that REPLACES one figure: the old drawing (rId5,
    image1.png) deleted, the new one (rId6, image2.png) inserted."""
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships">'
            '<Relationship Id="rId5" Type="image" Target="media/image1.png"/>'
            '<Relationship Id="rId6" Type="image" Target="media/image2.png"/>'
            '<Relationship Id="rId7" Type="image" Target="media/image3.png"/>'
            "</Relationships>")
    body = ('<w:p><w:del w:id="1" w:author="A">' + _drawing("rId5")
            + '</w:del><w:ins w:id="2" w:author="A">' + _drawing("rId6")
            + "</w:ins></w:p>" + also)
    extra = {"word/_rels/document.xml.rels": rels}
    if header:
        extra["word/header1.xml"] = (f"<w:hdr {NS}><w:p>{_drawing('rId1')}"
                                     "</w:p></w:hdr>")
        extra["word/_rels/header1.xml.rels"] = rels.replace(
            '"rId5"', '"rId1"')
    parts = make_parts(body, extra=extra)
    parts.update({"word/media/image1.png": b"OLD",
                  "word/media/image2.png": b"NEW",
                  "word/media/image3.png": b"UNUSED"})
    return parts


def test_the_ACCEPT_drops_the_picture_of_the_drawing_it_deleted():
    """AFI r8 S0.1, 2026-12-11: r7's redline replaced three figures, the
    XML accept kept 19 media relationships where the clean build held
    16, and Word would have dropped the three on the author's first
    save — a change `ingest` reports and nobody made."""
    from docxkit.tracked import accepted_view

    accepted = accepted_view(_swapped_figure())

    media = sorted(n for n in accepted if n.startswith("word/media/"))
    rels = accepted["word/_rels/document.xml.rels"].decode()
    assert media == ["word/media/image2.png", "word/media/image3.png"]
    assert '"rId5"' not in rels and '"rId6"' in rels and '"rId7"' in rels


def test_the_REJECT_drops_the_picture_of_the_drawing_it_takes_out():
    from docxkit.tracked import rejected_view

    rejected = rejected_view(_swapped_figure())

    assert sorted(n for n in rejected if n.startswith("word/media/")) == [
        "word/media/image1.png", "word/media/image3.png"]


@pytest.mark.parametrize("still", ["body", "header"])
def test_a_picture_ANOTHER_drawing_still_shows_is_kept(still):
    """The picture goes with its LAST drawing: the same image live
    elsewhere in the body, or in a header, keeps it."""
    from docxkit.tracked import accepted_view

    redline = (_swapped_figure(also=f"<w:p>{_drawing('rId5')}</w:p>")
               if still == "body" else _swapped_figure(header=True))

    assert "word/media/image1.png" in accepted_view(redline)


_C_NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
#: What a chart brings: the chart, its own rels, the workbook its data
#: lives in, a picture its plot area is filled with, and the style and
#: colour parts Word relates to it IMPLICITLY — no id in the chart's XML.
_CHART_PARTS = ["word/charts/_rels/chart1.xml.rels",
                "word/charts/chart1.xml", "word/charts/colors1.xml",
                "word/charts/style1.xml",
                "word/embeddings/Microsoft_Excel_Worksheet.xlsx",
                "word/media/image1.png"]


def _charted(*, drawn: bool, picture_too: bool = False) -> dict[str, bytes]:
    """A document whose body draws chart1 (`drawn`) — and image1 on its
    own as well (`picture_too`)."""
    chart = (f'<w:r><w:drawing><c:chart xmlns:c="{_C_NS}" '
             f'xmlns:r="{_R_NS}" r:id="rId9"/></w:drawing></w:r>')
    body = ("<w:p>" + (chart if drawn else "")
            + (_drawing("rId5") if picture_too else "") + "</w:p>"
            + para(run("text")))
    rels = ('<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
            '<Relationship Id="rId5" Type="image" Target="media/image1.png"/>'
            '<Relationship Id="rId9" Type="chart" Target="charts/chart1.xml"/>'
            "</Relationships>")
    parts = make_parts(body, extra={"word/_rels/document.xml.rels": rels})
    parts["[Content_Types].xml"] = (
        "<Types>" + "".join(
            f'<Override PartName="/word/charts/{n}" ContentType="{n}"/>'
            for n in ("chart1.xml", "style1.xml", "colors1.xml"))
        + "</Types>").encode()
    parts.update({
        "word/charts/chart1.xml": (
            f'<c:chartSpace xmlns:c="{_C_NS}" xmlns:r="{_R_NS}"><c:spPr>'
            '<a:blipFill><a:blip r:embed="rId2"/></a:blipFill></c:spPr>'
            '<c:externalData r:id="rId3"/></c:chartSpace>').encode(),
        "word/charts/_rels/chart1.xml.rels": (
            b'<Relationships>'
            b'<Relationship Id="rId1" Type="chartStyle" Target="style1.xml"/>'
            b'<Relationship Id="rId2" Type="image" '
            b'Target="../media/image1.png"/>'
            b'<Relationship Id="rId3" Type="package" '
            b'Target="../embeddings/Microsoft_Excel_Worksheet.xlsx"/>'
            b'<Relationship Id="rId4" Type="chartColorStyle" '
            b'Target="colors1.xml"/></Relationships>'),
        "word/charts/style1.xml": b"<cs:chartStyle/>",
        "word/charts/colors1.xml": b"<cs:colorStyle/>",
        "word/embeddings/Microsoft_Excel_Worksheet.xlsx": b"PK-workbook",
        "word/media/image1.png": b"FILL"})
    return parts


def test_a_deleted_CHART_takes_its_workbook_styles_and_fill_with_it():
    """`prune_media` read `word/media` alone, and counted a picture as
    drawn while the chart drawing it was still in the package: a chart
    deleted by an accept left the chart, its rels, its workbook, its
    style and colour parts and its fill — and a relationship to it
    (review, 2026-12-15). What the chart reached goes with it."""
    from docxkit.hygiene import prune_media

    was = _charted(drawn=True)
    parts = _charted(drawn=False)

    gone = prune_media(parts, was=was)

    assert gone == _CHART_PARTS
    assert not set(_CHART_PARTS) & set(parts)
    assert '"rId9"' not in parts["word/_rels/document.xml.rels"].decode()
    assert "/word/charts/" not in parts["[Content_Types].xml"].decode()


def test_a_chart_still_drawn_keeps_even_what_it_names_IMPLICITLY():
    """A part's rels are its references only where the part says the id:
    an accept deletes a drawing and leaves its relationship. A chart's
    style and colour parts are related with no id in the chart at all,
    and are its all the same."""
    from docxkit.hygiene import prune_media

    parts = _charted(drawn=True)
    before = dict(parts)

    assert prune_media(parts, was=_charted(drawn=True)) == []
    assert parts == before


def test_a_chart_s_picture_ANOTHER_drawing_still_shows_is_kept():
    from docxkit.hygiene import prune_media

    parts = _charted(drawn=False, picture_too=True)

    gone = prune_media(parts, was=_charted(drawn=True, picture_too=True))

    assert gone == [n for n in _CHART_PARTS if n != "word/media/image1.png"]
    assert parts["word/media/image1.png"] == b"FILL"
    assert '"rId5"' in parts["word/_rels/document.xml.rels"].decode()


def test_a_redline_with_no_drawing_revision_keeps_every_part():
    """Only what the change made unused: image3 drew nothing before the
    accept either, and judging it is not the accept's business."""
    from docxkit.tracked import accepted_view

    plain = _swapped_figure()
    plain["word/document.xml"] = make_parts(
        f"<w:p>{_drawing('rId5')}{_drawing('rId6')}</w:p>")[
            "word/document.xml"]

    assert accepted_view(plain) == plain


# --- what Compare REWRITES, which `compare_collateral` cannot see -----
#
# It answers "what is missing", and neither of these is missing:
# settings.xml is present and rebuilt with Track Changes off, and the
# comments part is present and carrying one note twice. Both reach the
# author (HCW, 2026-08-24).

SETTINGS = "word/settings.xml"


def _settings(*children: str) -> bytes:
    return ('<?xml version="1.0"?><w:settings xmlns:w="http://schemas.'
            'openxmlformats.org/wordprocessingml/2006/main">'
            + "".join(children) + "</w:settings>").encode("utf-8")


def test_track_changes_is_carried_back_when_compare_turned_it_off():
    """A batch turned it ON because the paper had never set it, so the
    author's own typing was not being recorded. Compare writes a fresh
    settings.xml and the accepted truth had it off again — the author
    then edits a "tracked" manuscript and nothing is tracked."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings("<w:defaultTabStop w:val=\"720\"/>")}
    source = {SETTINGS: _settings("<w:trackRevisions/>")}

    assert keep_tracking(parts, source) is True
    assert b"<w:trackRevisions/>" in parts[SETTINGS]


@pytest.mark.parametrize("on", ["<w:trackRevisions />",
                                '<w:trackRevisions w:val="true"/>'])
def test_track_changes_ON_in_ANOTHER_spelling_is_carried_back(on):
    """Tracking is ON in any spelling of CT_OnOff; the source was asked
    for the exact string `<w:trackRevisions/>`, and a baseline that
    spelled it otherwise lost it across the rebuild."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings('<w:defaultTabStop w:val="720"/>')}

    assert keep_tracking(parts, {SETTINGS: _settings(on)}) is True
    assert parts[SETTINGS].count(b"<w:trackRevisions") == 1


@pytest.mark.parametrize("stated", ["<w:trackRevisions />",
                                    '<w:trackRevisions w:val="1"/>',
                                    '<w:trackRevisions w:val="false" />'])
def test_track_changes_already_STATED_gets_no_second_element(stated):
    """Already ON in another spelling, it was put in again; stated OFF
    (15 settings parts of 2,954 write `<w:trackRevisions w:val="false"
    />`), the ON element went in BESIDE the off one. Either way two
    `w:trackRevisions`, which CT_Settings does not allow."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings(stated)}

    keep_tracking(parts, {SETTINGS: _settings("<w:trackRevisions/>")})

    xml = parts[SETTINGS].decode("utf-8")
    assert xml.count("<w:trackRevisions") == 1, xml
    assert 'w:val="false"' not in xml, "carried back means ON"


def test_the_element_is_trackREVISIONS_not_trackChanges():
    """Word reads `w:trackRevisions`. `w:trackChanges` leaves Track
    Changes OFF with no error and no complaint about an unknown
    element — measured twice, in two sessions."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings()}
    keep_tracking(parts, {SETTINGS: _settings("<w:trackRevisions/>")})

    assert b"trackChanges" not in parts[SETTINGS]


def test_it_lands_where_CT_Settings_says_it_may():
    """Order is not decoration: Word refuses a settings part whose
    children are out of sequence. `w:trackRevisions` sits after
    `w:revisionView`."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings('<w:revisionView w:markup="0"/>',
                                 '<w:defaultTabStop w:val="720"/>')}
    keep_tracking(parts, {SETTINGS: _settings("<w:trackRevisions/>")})

    xml = parts[SETTINGS].decode("utf-8")
    assert xml.index("revisionView") < xml.index("trackRevisions")
    assert xml.index("trackRevisions") < xml.index("defaultTabStop")


def test_a_paper_that_never_tracked_is_left_alone():
    """Only carried when the source HAD it. Turning it on for a paper
    that chose otherwise would be this tool making an editorial
    decision."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings()}

    assert keep_tracking(parts, {SETTINGS: _settings()}) is False
    assert b"trackRevisions" not in parts[SETTINGS]


def _comment(cid: int, author: str, text: str) -> str:
    return (f'<w:comment w:id="{cid}" w:author="{author}" '
            f'w:date="2026-08-24T00:00:00Z"><w:p><w:r><w:t>{text}</w:t>'
            f"</w:r></w:p></w:comment>")


def _comments_part(*items: str) -> bytes:
    return ('<?xml version="1.0"?><w:comments xmlns:w="http://schemas.'
            'openxmlformats.org/wordprocessingml/2006/main">'
            + "".join(items) + "</w:comments>").encode("utf-8")


def test_a_comment_present_in_BOTH_inputs_is_kept_once():
    """The baseline has the author's note because they wrote it; the
    clean master has it because an earlier round restored one Compare
    had dropped. Compare does not merge them, and the author gets their
    own note twice on the same table with no way to tell which copy to
    resolve."""
    from docxkit.hygiene import dedupe_comments

    parts = {"word/comments.xml": _comments_part(
        _comment(1, "M. Lokshin", "Check this number against Table 3."),
        _comment(2, "M. Lokshin", "Check this number against  Table 3."))}

    (dropped,) = dedupe_comments(parts)

    assert "Check this number" in dropped
    assert parts["word/comments.xml"].count(b"<w:comment ") == 1


def test_two_authors_saying_the_same_thing_are_two_comments():
    """Matched on author AND text. Two readers agreeing is not a
    duplicate."""
    from docxkit.hygiene import dedupe_comments

    parts = {"word/comments.xml": _comments_part(
        _comment(1, "M. Lokshin", "Needs a citation."),
        _comment(2, "Referee 2", "Needs a citation."))}

    assert dedupe_comments(parts) == []
    assert parts["word/comments.xml"].count(b"<w:comment ") == 2


def test_the_id_is_NOT_what_makes_two_comments_the_same():
    """Never on id, which Compare renumbers; never on anchor, since the
    two copies land on different runs of one paragraph."""
    from docxkit.hygiene import dedupe_comments

    parts = {"word/comments.xml": _comments_part(
        _comment(7, "M. Lokshin", "One note."),
        _comment(9014, "M. Lokshin", "One note."))}

    assert len(dedupe_comments(parts)) == 1


def test_a_document_with_no_comments_is_not_an_error():
    from docxkit.hygiene import dedupe_comments

    assert dedupe_comments({}) == []



def _anchored(cid: int, text: str) -> str:
    """A comment's three anchors in the body, as Word writes them."""
    return (f'<w:commentRangeStart w:id="{cid}"/>'
            f"<w:r><w:t>{text}</w:t></w:r>"
            f'<w:commentRangeEnd w:id="{cid}"/>'
            f'<w:r><w:rPr><w:rStyle w:val="CommentReference"/></w:rPr>'
            f'<w:commentReference w:id="{cid}"/></w:r>')


def _body(inner: str) -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/'
            f'wordprocessingml/2006/main"><w:body><w:p>{inner}</w:p>'
            f"</w:body></w:document>").encode()


def test_the_dropped_comment_takes_its_ANCHORS_with_it():
    """A reference to a comment that no longer exists is what Word calls
    "the file appears to be corrupted", and it refuses the WHOLE
    document — on inputs that each open perfectly. Found on Health
    Capacity to Work, 2026-08-24, from `tracked.build`'s own
    verify-in-Word step.

    Every fixture before this one passed comments.xml alone, so no
    anchor could dangle and the function was correct about the only part
    it was given."""
    from docxkit.hygiene import dedupe_comments

    parts = {
        "word/comments.xml": _comments_part(
            _comment(212, "M. Lokshin", "Check this against Table 3."),
            _comment(213, "M. Lokshin", "Check this against Table 3.")),
        "word/document.xml": _body(_anchored(212, "first")
                                   + _anchored(213, "second")),
    }

    (dropped,) = dedupe_comments(parts)

    doc = parts["word/document.xml"].decode("utf-8")
    assert "Check this against" in dropped
    kept = {m for m in ("212", "213")
            if f'w:commentReference w:id="{m}"' in doc}
    assert len(kept) == 1, "one reference, and it is the one that survived"
    gone = ({"212", "213"} - kept).pop()
    assert f'w:commentRangeStart w:id="{gone}"' not in doc
    assert f'w:commentRangeEnd w:id="{gone}"' not in doc
    # and the surviving comment still HAS its anchors
    assert f'w:commentRangeStart w:id="{kept.pop()}"' in doc


def test_the_reference_RUN_goes_and_not_just_the_reference():
    """The reference sits in a run of its own. Dropping the element
    alone leaves `<w:r><w:rPr>…</w:rPr></w:r>` — a run with no content,
    which renders as nothing and is litter of a second kind."""
    from docxkit.hygiene import dedupe_comments

    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "R", "One note."), _comment(2, "R", "One note.")),
        "word/document.xml": _body(_anchored(1, "a") + _anchored(2, "b")),
    }

    dedupe_comments(parts)

    doc = parts["word/document.xml"].decode("utf-8")
    assert "CommentReference" in doc, "the survivor keeps its run"
    assert doc.count("<w:rStyle") == 1, doc


def test_a_duplicate_s_anchors_closed_WITH_A_SPACE_go_too():
    """The anchor patterns read `w:id="…"/>` only, so a duplicate whose
    anchors another producer closed ` />` left its range and its
    reference behind, pointing at a comment that is gone."""
    from docxkit.hygiene import dedupe_comments

    body = _body(_anchored(1, "a") + _anchored(2, "b")).decode("utf-8")
    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "R", "One note."), _comment(2, "R", "One note.")),
        "word/document.xml": _spaced(body, 2).encode("utf-8"),
    }

    dedupe_comments(parts)

    doc = parts["word/document.xml"].decode("utf-8")
    assert 'w:id="2"' not in doc, doc
    assert '<w:commentReference w:id="1"/>' in doc


def test_an_EMPTY_run_before_the_reference_run_is_not_its_start():
    """`<w:r w:rsidR="…"/>` is an empty run (266 with attributes in 18
    corpus packages). Read as the reference run's open tag, the cut ran
    from it across everything up to the reference — here a paragraph
    boundary, and two paragraphs became one.

    The first copy has no anchor, so the second is the same note
    wherever it sits: copies in two DIFFERENT paragraphs are two notes
    since 2026-10-24 (`_comment_paragraphs`)."""
    from docxkit.hygiene import dedupe_comments

    body = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body>'
            "<w:p><w:r><w:t>a</w:t></w:r></w:p>"
            '<w:p><w:r><w:t>First paragraph.</w:t></w:r>'
            '<w:r w:rsidR="00A1B2C3"/></w:p>'
            '<w:p><w:r><w:commentReference w:id="2"/></w:r>'
            "<w:r><w:t>Second paragraph.</w:t></w:r></w:p>"
            "</w:body></w:document>")
    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "R", "One note."), _comment(2, "R", "One note.")),
        "word/document.xml": body.encode("utf-8"),
    }

    dedupe_comments(parts)

    doc = parts["word/document.xml"].decode("utf-8")
    assert doc.count("<w:p>") == 3, doc
    assert 'w:id="2"' not in doc


def test_an_anchor_in_a_FOOTNOTE_is_dropped_too():
    """A comment can be anchored in a note, and an endnote is where
    several journals put the whole apparatus."""
    from docxkit.hygiene import dedupe_comments

    notes_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:footnote w:id="2"><w:p>'
        + _anchored(9, "in a note") +
        "</w:p></w:footnote></w:footnotes>").encode("utf-8")
    parts = {
        "word/comments.xml": _comments_part(
            _comment(8, "R", "Same note."), _comment(9, "R", "Same note.")),
        "word/document.xml": _body(_anchored(8, "in the body")),
        "word/footnotes.xml": notes_xml,
    }

    dedupe_comments(parts)

    assert b'w:id="9"' not in parts["word/footnotes.xml"]
    assert b'w:id="8"' in parts["word/document.xml"], "the survivor stays"


def test_an_EMPTY_comment_does_not_swallow_the_one_after_it():
    """CT_Comment's block content is optional, so an empty comment is
    written `<w:comment w:id="2" w:author="A"/>` — and without the
    `(?<!/)>` guard PARA_RE and RUN_RE both carry, one match opens on it
    and closes on the NEXT comment's `</w:comment>`.

    That match then holds two comments' text and one of their ids. The
    pair reads as a duplicate, both definitions are cut, and the id
    collected is the empty one — so the OTHER comment's anchors stay in
    the body pointing at a definition that is gone. A dangling
    `commentReference` is the corruption this function's anchor sweep
    was added to prevent, arriving through a different door."""
    from docxkit.hygiene import dedupe_comments

    empty = '<w:comment w:id="2" w:author="M. Lokshin"/>'
    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "M. Lokshin", "Check this against Table 3."),
            empty,
            _comment(3, "M. Lokshin", "Check this against Table 3.")),
        "word/document.xml": _body(_anchored(1, "first")
                                   + _anchored(2, "second")
                                   + _anchored(3, "third")),
    }

    dedupe_comments(parts)

    doc = parts["word/document.xml"].decode("utf-8")
    kept = {c for c in ("1", "2", "3")
            if f'<w:comment w:id="{c}"' in parts["word/comments.xml"].decode()}
    refs = {c for c in ("1", "2", "3")
            if f'w:commentReference w:id="{c}"' in doc}
    assert "2" in kept, "the empty comment is not a duplicate of anything"
    assert refs <= kept, f"anchors with no comment: {refs - kept}"
    assert len(kept) == 2, kept


def test_two_SPELLINGS_of_one_note_are_still_one_note():
    """The duplicate this exists to find is one copy written by the
    author's Word and one restored by an earlier round from a different
    writer — and those differ in ESCAPING, not in what they say.
    `&quot;` against a literal `"` is two legal spellings of the same
    sentence, and a raw `w:t` scrape calls them two notes.

    The author then gets their own comment twice on the same table with
    no way to tell which to resolve, which is the whole defect the
    function removes. `visible_text` unescapes, and is what the rest of
    this module already reads with."""
    from docxkit.hygiene import dedupe_comments

    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "M. Lokshin", "Say &quot;within 4 points&quot;."),
            _comment(2, "M. Lokshin", 'Say "within 4 points".')),
        "word/document.xml": _body(_anchored(1, "first")
                                   + _anchored(2, "second")),
    }

    (dropped,) = dedupe_comments(parts)

    assert "within 4 points" in dropped
    kept = [c for c in ("1", "2")
            if f'<w:comment w:id="{c}"' in parts["word/comments.xml"].decode()]
    assert kept == ["1"], kept


def _sections(first: str, *, with_ref: bool) -> dict[str, bytes]:
    """Three sections; the footer belongs to the MIDDLE one."""
    ref = ('<w:footerReference w:type="default" r:id="rId4"/>'
           if with_ref else "")
    body = (para(run("front")) + first
            + para(run("mid"))
            + f'<w:sectPr><w:pgSz w:w="2"/>{ref}</w:sectPr>'
            + para(run("end"))
            + '<w:sectPr><w:pgSz w:w="3"/></w:sectPr>')
    parts = make_parts(body)
    if with_ref:
        parts["word/footer1.xml"] = b"<w:ftr>page</w:ftr>"
    parts["[Content_Types].xml"] = ("<Types>" + (
        '<Override PartName="/word/footer1.xml" ContentType="footer"/>'
        if with_ref else "") + "</Types>").encode("utf-8")
    parts["word/_rels/document.xml.rels"] = (
        '<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        + ('<Relationship Id="rId4" Target="footer1.xml"/>'
           if with_ref else "")
        + "</Relationships>").encode("utf-8")
    return parts


def test_an_EMPTY_section_does_not_shift_a_footer_onto_a_LATER_one():
    """A section with every property at its default is written
    `<w:sectPr/>`, and `element_spans` skips a self-closing element on
    purpose — an empty `<w:p/>` is a paragraph with no content, not the
    start of one. For `w:sectPr` that skip drops a whole section from
    the count.

    Source and target are then paired BY POSITION across two lists that
    counted differently. Three sections against two: the footer belongs
    to the middle one and is wired into the LAST, measured. The
    `at >= len(sects)` guard cannot see it — the index is still inside
    the shorter list, so the reference is inserted rather than skipped,
    the orphan check is satisfied, and the build reports the part
    carried across while the footer prints on the wrong pages.

    Both symmetric cases pass either way, which is why this one is
    written asymmetrically: when source and target agree about which
    sections are empty they lose the same one and the positions still
    line up."""
    from docxkit.hygiene import _section_spans

    source = _sections('<w:sectPr><w:pgSz w:w="1"/></w:sectPr>',
                       with_ref=True)
    rebuilt = _sections("<w:sectPr/>", with_ref=False)

    restore_parts(rebuilt, source, prefixes=("word/footer1.xml",))

    doc = rebuilt["word/document.xml"].decode("utf-8")
    spans = _section_spans(doc)
    assert len(spans) == 3, spans
    holder = next(doc[a:b] for a, b in spans if "footerReference" in doc[a:b])
    assert 'w:w="2"' in holder, f"wired to the wrong section: {holder}"


def test_a_reference_can_be_put_into_an_EMPTY_section():
    """The other half: when the section that WANTS the footer is the
    empty one, there is no inside to insert into. `<w:sectPr/>` and
    `<w:sectPr></w:sectPr>` are the same section, so it is opened up
    around the reference rather than skipped."""
    source = make_parts(
        para(run("a"))
        + '<w:sectPr><w:footerReference w:type="default" r:id="rId4"/>'
          "</w:sectPr>")
    source["word/footer1.xml"] = b"<w:ftr>page</w:ftr>"
    source["[Content_Types].xml"] = (
        b'<Types><Override PartName="/word/footer1.xml" '
        b'ContentType="footer"/></Types>')
    source["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        b'<Relationship Id="rId4" Target="footer1.xml"/>'
        b"</Relationships>")

    rebuilt = make_parts(para(run("a")) + "<w:sectPr/>")
    rebuilt["[Content_Types].xml"] = b"<Types></Types>"
    rebuilt["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        b"</Relationships>")

    restore_parts(rebuilt, source, prefixes=("word/footer1.xml",))

    doc = rebuilt["word/document.xml"].decode("utf-8")
    assert "<w:sectPr/>" not in doc, "the empty section was left empty"
    assert re.search(r"<w:sectPr><w:footerReference[^>]*/></w:sectPr>", doc), \
        doc


@pytest.mark.parametrize("name", ["footer.xml", "footer3.xml",
                                  "header.xml", "header5.xml"])
def test_an_UNNUMBERED_part_is_wired_back_as_a_numbered_one_is(name):
    """`word/footer.xml` is a footer: `compare` read it as one and
    `restore_parts` restored the part and left it out of its section,
    because the two spelt the part name apart — `\\d*` and `\\d+`
    (review, 2026-12-15). Restored, it is wired to the section that
    named it, as `footer3.xml` is; the build's furniture gate agrees."""
    from docxkit.hygiene import _section_spans, furniture_changes

    kind = "header" if name.startswith("header") else "footer"
    rels = ('<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
            '{}</Relationships>')

    def package(with_part: bool) -> dict[str, bytes]:
        ref = (f'<w:{kind}Reference w:type="default" r:id="rId7"/>'
               if with_part else "")
        parts = make_parts(para(run("a")) + "<w:p><w:pPr><w:sectPr>"
                           '<w:pgSz w:w="1"/></w:sectPr></w:pPr></w:p>'
                           + para(run("b"))
                           + f'<w:sectPr>{ref}<w:pgSz w:w="2"/></w:sectPr>')
        parts["[Content_Types].xml"] = ("<Types>" + (
            f'<Override PartName="/word/{name}" ContentType="{kind}"/>'
            if with_part else "") + "</Types>").encode()
        parts["word/_rels/document.xml.rels"] = rels.format(
            f'<Relationship Id="rId7" Target="{name}"/>'
            if with_part else "").encode()
        if with_part:
            tag = "hdr" if kind == "header" else "ftr"
            parts[f"word/{name}"] = (f"<w:{tag}>{para(run('Running'))}"
                                     f"</w:{tag}>").encode()
        return parts

    source, rebuilt = package(True), package(False)

    restore_parts(rebuilt, source, prefixes=(f"word/{name}",))

    doc = rebuilt["word/document.xml"].decode()
    first, last = (doc[a:b] for a, b in _section_spans(doc))
    assert f"w:{kind}Reference" not in first
    assert f"w:{kind}Reference" in last
    assert furniture_changes(rebuilt, source) == []


def _with_doc_props() -> dict[str, bytes]:
    """A package whose `docProps/custom.xml` is wired from the PACKAGE
    rels, which is where docProps are actually referenced from."""
    parts = make_parts(para(run("body")))
    parts["docProps/custom.xml"] = b"<Properties/>"
    parts["[Content_Types].xml"] = (
        b'<Types><Override PartName="/docProps/custom.xml" '
        b'ContentType="custom"/>'
        b'<Override PartName="/word/document.xml" ContentType="doc"/>'
        b"</Types>")
    parts["_rels/.rels"] = (
        b'<Relationships>'
        b'<Relationship Id="rId1" Type="T" Target="word/document.xml"/>'
        b'<Relationship Id="rId3" Type="T" Target="docProps/custom.xml"/>'
        b"</Relationships>")
    parts["word/_rels/document.xml.rels"] = (
        b'<Relationships>'
        b'<Relationship Id="rId9" Type="T" Target="../docProps/custom.xml"/>'
        b'<Relationship Id="rId2" Type="T" Target="styles.xml"/>'
        # RELATIVE and external. A URL would have been no test at all:
        # it resolves to `word/https:/example.org/...`, which is not in
        # the stripped set however the guard reads, so the guard is
        # never what saves it. This one resolves squarely onto the
        # part being stripped, so only `TargetMode` can tell them apart.
        b'<Relationship Id="rId8" Type="T" TargetMode="External" '
        b'Target="../docProps/custom.xml"/>'
        b"</Relationships>")
    return parts


def test_strip_parts_unwires_a_part_from_the_PACKAGE_rels_too():
    """`strip_parts` patched `word/_rels/document.xml.rels` and nothing
    else, while its mirror `restore_parts` walks EVERY rels part and
    says why in a comment: a footer's relationship lives in the
    document's rels, but `docProps/custom.xml`'s lives in the package
    rels and a data store's in its own.

    So stripping docProps left `<Relationship Target="docProps/custom.xml"/>`
    in `_rels/.rels` pointing at a part no longer in the package — which
    is what Word reports as unreadable content, and what this function
    exists to prevent. `docProps/custom.xml` is half of
    `tracked.CARRIED_PARTS`, so it is the ordinary case."""
    parts = _with_doc_props()

    dropped = strip_parts(parts, prefixes=("docProps/",))

    assert dropped == ["docProps/custom.xml"]
    pkg = parts["_rels/.rels"].decode("utf-8")
    assert "docProps/custom.xml" not in pkg, pkg
    assert 'Id="rId1"' in pkg, "unrelated relationships must survive"


def test_strip_parts_resolves_a_target_rather_than_matching_its_text():
    """A Target is relative to the folder of the part its rels file
    describes, so one part is written `docProps/custom.xml` from the
    package rels and `../docProps/custom.xml` from `word/`. Both name
    the same part and both have to go."""
    parts = _with_doc_props()

    strip_parts(parts, prefixes=("docProps/",))

    doc = parts["word/_rels/document.xml.rels"].decode("utf-8")
    # By ID, not by the Target text: the EXTERNAL relationship in this
    # fixture names the same path on purpose, and asserting on the
    # string would be asserting that the external one went too.
    assert 'Id="rId9"' not in doc, doc
    assert 'Id="rId2"' in doc, "unrelated relationships must survive"


def test_strip_parts_keeps_an_EXTERNAL_relationship_that_merely_looks_alike():
    """A URL is not a part name. `TargetMode="External"` names something
    outside the package, and its path can spell anything at all —
    deleting it because the string matched would break a live link over
    a part that was never in the file."""
    parts = _with_doc_props()

    strip_parts(parts, prefixes=("docProps/",))

    doc = parts["word/_rels/document.xml.rels"].decode("utf-8")
    assert 'Id="rId8"' in doc, doc
    assert 'TargetMode="External"' in doc, doc


# `test_it_lands_where_CT_Settings_says_it_may` pins ONE shape — a lone
# `w:revisionView` — and that was the only shape the old placement got
# right. The list it worked from named four elements to sit after, and
# one of them, `w:documentProtection`, FOLLOWS `w:trackChanges` in the
# sequence rather than preceding it.

@pytest.mark.parametrize("children, expect", [
    # documentProtection follows trackChanges; sitting after it is the
    # arrangement Word refuses, and it is the commonest shape there is.
    (("<w:documentProtection/>",),
     ["trackRevisions", "documentProtection"]),
    # None of the old four is here, so the element went in FIRST —
    # ahead of proofState, which precedes it.
    (("<w:proofState/>", '<w:defaultTabStop w:val="720"/>'),
     ["proofState", "trackRevisions", "defaultTabStop"]),
    # `w:zoom` WAS in the list, so the element landed after it and
    # still ahead of proofState.
    (("<w:zoom/>", "<w:proofState/>"),
     ["zoom", "proofState", "trackRevisions"]),
    (("<w:attachedTemplate/>", '<w:defaultTabStop w:val="720"/>'),
     ["attachedTemplate", "trackRevisions", "defaultTabStop"]),
    # what a real settings.xml looks like
    (("<w:zoom/>", "<w:proofState/>", '<w:defaultTabStop w:val="720"/>',
      "<w:compat/>", "<w:rsids/>"),
     ["zoom", "proofState", "trackRevisions", "defaultTabStop",
      "compat", "rsids"]),
    ((), ["trackRevisions"]),
])
def test_trackRevisions_lands_in_CT_Settings_order_whatever_is_there(
        children, expect):
    """The position is decided by BOTH neighbours. Either bound alone
    gets it wrong: a part carrying only followers takes the element
    first, a part carrying only predecessors takes it last, and both of
    those are what real settings parts look like."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings(*children)}
    keep_tracking(parts, {SETTINGS: _settings("<w:trackRevisions/>")})

    xml = parts[SETTINGS].decode("utf-8")
    got = re.findall(r"<w:(\w+)", xml)[1:]

    assert got == expect, xml


def test_a_part_in_ANOTHER_ENCODING_does_not_stop_the_glyph_repair():
    """Every `.xml` part is scanned, and they were decoded bare. A
    `customXml/` data store written by another tool in UTF-16 is legal,
    and `restore_parts` carries it — `tracked.build` calls that BEFORE
    this — so one third-party store raised UnicodeDecodeError and took
    the whole build with it, after Word's Compare had already run.

    Skipped rather than decoded with `errors="replace"`, which is what
    the read-only scanners in this module use. This one WRITES BACK, and
    a lossy decode re-encoded is silent corruption: every undecodable
    byte would return as U+FFFD."""
    store = '<?xml version="1.0" encoding="UTF-16"?><x/>'.encode("utf-16")
    built = _parts_with("a - b")
    built["customXml/item1.xml"] = store
    source = _parts_with("a − b")
    source["customXml/item1.xml"] = store

    restored = restore_math_glyphs(built, source)

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]
    assert built["customXml/item1.xml"] == store, "the store was rewritten"


# --- the carry has TWO sources -----------------------------------------
#
# `restore_parts` puts a dropped part back from the revised input. When
# Word ate the part THERE too, that restores nothing and every gate
# agrees — because every gate compares the redline against that same
# clean copy, and they agree about the absence. The baseline still has
# it (HCW, 2026-08-24).

def _zotero_package(with_store: bool) -> dict[str, bytes]:
    """A manuscript with Word's bibliography store and Zotero's prefs —
    which is what these parts really hold: measured across 197 papers,
    `<b:Sources>` in 146 and `ZOTERO_PREF` in 68."""
    parts = make_parts(para(run("body")))
    parts["[Content_Types].xml"] = (
        b'<Types><Override PartName="/word/document.xml" '
        b'ContentType="doc"/></Types>')
    parts["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="styles.xml"/></Relationships>')
    parts["_rels/.rels"] = (
        b'<Relationships><Relationship Id="rId1" Type="T" '
        b'Target="word/document.xml"/></Relationships>')
    if with_store:
        parts["customXml/item1.xml"] = b"<b:Sources><b:Source/></b:Sources>"
        parts["customXml/itemProps1.xml"] = b"<ds:datastoreItem/>"
        parts["[Content_Types].xml"] = (
            b'<Types><Override PartName="/word/document.xml" '
            b'ContentType="doc"/>'
            b'<Override PartName="/customXml/itemProps1.xml" '
            b'ContentType="application/xml"/></Types>')
        parts["word/_rels/document.xml.rels"] = (
            b'<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
            b'<Relationship Id="rId5" Target="../customXml/item1.xml"/>'
            b"</Relationships>")
    return parts


def test_a_carried_part_the_CLEAN_COPY_lost_comes_from_the_baseline():
    """The state the entry describes: the redline has no data store and
    neither has the file the author sent back, so restoring from the
    revised input restores nothing at all and says so by returning an
    empty list. Asking the baseline second is what puts it back."""
    from docxkit.hygiene import restore_parts

    redline = _zotero_package(with_store=False)
    revised = _zotero_package(with_store=False)   # Word ate it here too
    baseline = _zotero_package(with_store=True)

    from_clean = restore_parts(redline, revised, prefixes=("customXml/",))
    assert from_clean == [], "the clean copy has nothing to give"

    from_base = restore_parts(redline, baseline, prefixes=("customXml/",))

    assert from_base == ["customXml/item1.xml", "customXml/itemProps1.xml"]
    assert b"<b:Sources>" in redline["customXml/item1.xml"]


def test_the_baseline_is_asked_SECOND_so_the_clean_copy_still_wins():
    """A rescue, not a sync: the revised copy is the newer document, so
    a part it still HAS must not be overwritten by the baseline's older
    one. Asking the baseline afterwards relies on `restore_parts`
    leaving a part that is already present exactly as it is."""
    from docxkit.hygiene import restore_parts

    redline = _zotero_package(with_store=False)
    revised = _zotero_package(with_store=True)
    revised["customXml/item1.xml"] = b"<b:Sources>NEWER</b:Sources>"
    baseline = _zotero_package(with_store=True)
    baseline["customXml/item1.xml"] = b"<b:Sources>OLDER</b:Sources>"

    restore_parts(redline, revised, prefixes=("customXml/",))
    second = restore_parts(redline, baseline, prefixes=("customXml/",))

    assert second == [], "nothing was still missing"
    assert b"NEWER" in redline["customXml/item1.xml"]


def test_a_relationship_TARGET_written_with_backslashes_still_resolves():
    """A Target may legally carry backslashes — some writers emit them
    on Windows — and `_compare_read` normalised them while `_resolve`
    did not. One package read two ways: `compare` matched the
    relationship and every `hygiene` operation that restores or strips a
    part did not, so a restore would report the part orphaned and a
    strip would leave it dangling.

    Nothing here has been seen to write that spelling. What earns the
    change is that two readers of one format had drifted apart."""
    from docxkit.package import resolve_target as _resolve

    flat = "word" + chr(92) + "footer3.xml"

    assert _resolve("_rels/.rels", flat) == "word/footer3.xml"
    assert _resolve("word/_rels/document.xml.rels", "footer3.xml") == (
        "word/footer3.xml")
    assert _resolve("word/_rels/document.xml.rels",
                    ".." + chr(92) + "customXml/item1.xml") == (
        "customXml/item1.xml")


def test_dropping_SEVERAL_comments_takes_every_anchor_in_one_pass():
    """The loops used to nest the other way round — one pass over every
    text part per ID — so N duplicates meant N decodes and 2N runs of
    the tempered-lookahead run pattern. Correct, and the shape invites
    being copied.

    What matters is that folding them into one alternation did not
    change the answer: every id's three anchors go, and an id NOT in the
    list keeps all of its own."""
    from docxkit.hygiene import _drop_comment_anchors

    parts = {"word/document.xml": _body(
        _anchored(11, "first") + _anchored(22, "second")
        + _anchored(33, "third"))}

    _drop_comment_anchors(parts, ["11", "33"])

    doc = parts["word/document.xml"].decode("utf-8")
    for gone in ("11", "33"):
        assert f'w:commentRangeStart w:id="{gone}"' not in doc
        assert f'w:commentRangeEnd w:id="{gone}"' not in doc
        assert f'w:commentReference w:id="{gone}"' not in doc
    assert 'w:commentRangeStart w:id="22"' in doc
    assert 'w:commentReference w:id="22"' in doc


def test_dropping_NO_comments_touches_nothing():
    """An empty alternation would match the empty string between every
    pair of characters, so the id list being empty has to return before
    the pattern is built rather than after."""
    from docxkit.hygiene import _drop_comment_anchors

    parts = {"word/document.xml": _body(_anchored(11, "first"))}
    before = parts["word/document.xml"]

    _drop_comment_anchors(parts, [])

    assert parts["word/document.xml"] == before


# The placement lists carry 87 element names between them and a fixture
# per name would be 87 fixtures proving nothing. What the position has
# to be right about is the settings parts that exist: measured over 199
# of them in these projects, every one carries `w:compat` and 194 carry
# `w:zoom`, `w:defaultTabStop`, `w:characterSpacingControl`, `w:rsids`,
# `w:themeFontLang`, `w:clrSchemeMapping`, `w:shapeDefaults`,
# `w:decimalSymbol` and `w:listSeparator`; 84 carry `w:proofState`.

REAL_SETTINGS = (
    '<w:zoom w:percent="100"/>', "<w:proofState/>",
    '<w:defaultTabStop w:val="720"/>', "<w:characterSpacingControl/>",
    "<w:footnotePr/>", "<w:endnotePr/>", "<w:compat/>", "<w:rsids/>",
    "<w:themeFontLang/>", "<w:clrSchemeMapping/>", "<w:shapeDefaults/>",
    "<w:decimalSymbol/>", "<w:listSeparator/>",
)


def test_trackRevisions_lands_right_in_a_REAL_settings_part():
    """The one fixture that is not invented. `w:trackChanges` sits after
    `w:proofState` and before `w:defaultTabStop` in the sequence, and
    both are present here — so this pins the position from BOTH sides at
    once, which is what the two lists exist to do."""
    from docxkit.hygiene import keep_tracking

    parts = {SETTINGS: _settings(*REAL_SETTINGS)}
    keep_tracking(parts, {SETTINGS: _settings("<w:trackRevisions/>")})

    got = re.findall(r"<w:(\w+)", parts[SETTINGS].decode("utf-8"))[1:]
    assert got.index("trackRevisions") == got.index("proofState") + 1
    assert got.index("trackRevisions") == got.index("defaultTabStop") - 1


def test_the_two_placement_lists_do_not_CONTRADICT_each_other():
    """A name in both says the element precedes `w:trackChanges` and
    follows it, and the position would then depend on which bound
    happened to be tighter — which is not a rule, it is an accident.
    `w:documentProtection` was on the wrong list, and that is the whole
    reason this placement was rewritten."""
    from docxkit.hygiene import _AFTER_TRACK, _BEFORE_TRACK

    assert set(_BEFORE_TRACK) & set(_AFTER_TRACK) == set()
    assert len(set(_BEFORE_TRACK)) == len(_BEFORE_TRACK), "a repeat"
    assert len(set(_AFTER_TRACK)) == len(_AFTER_TRACK), "a repeat"


def test_an_element_in_NEITHER_list_does_not_move_the_position():
    """`w:useFELayout` is in 37 of these manuscripts and in neither
    list. An unknown name has to leave both bounds alone: the parts that
    carry it also carry `w:compat` and `w:defaultTabStop`, which bound
    the position properly, and a name that shifted a bound by being
    unrecognised would break those."""
    from docxkit.hygiene import keep_tracking

    with_fe = (*REAL_SETTINGS[:2], "<w:useFELayout/>", *REAL_SETTINGS[2:])
    parts = {SETTINGS: _settings(*with_fe)}
    keep_tracking(parts, {SETTINGS: _settings("<w:trackRevisions/>")})

    got = re.findall(r"<w:(\w+)", parts[SETTINGS].decode("utf-8"))[1:]
    assert got.index("proofState") < got.index("trackRevisions")
    assert got.index("trackRevisions") < got.index("defaultTabStop")


def test_a_section_span_is_EXACTLY_the_element_in_both_spellings():
    """The spans are used to slice, so their ends are load-bearing and
    nothing had asserted one. Both forms in one document, because the
    open tag is matched first and the two are told apart afterwards —
    an alternation cannot do it, and the version that tried ran one span
    from an empty section to the end of the next."""
    from docxkit.hygiene import _section_spans

    empty = '<w:sectPr w:rsidR="00A"/>'
    full = '<w:sectPr><w:pgSz w:w="11906"/></w:sectPr>'
    doc = f"<w:body><w:p/>{empty}<w:p/>{full}</w:body>"

    spans = _section_spans(doc)

    assert [doc[a:b] for a, b in spans] == [empty, full]


def test_an_UNCLOSED_sectPr_is_SKIPPED_rather_than_guessed_at():
    """A `<w:sectPr>` with no closing tag is a malformed document and
    not this function's to repair. Taking the rest of the file as its
    contents would hand `_restore_section_references` a span running to
    the end of the body, and it would then wire a footer into it.

    The well-formed sections around it are still found: one bad element
    is not a reason to stop reading the document."""
    from docxkit.hygiene import _section_spans

    full = '<w:sectPr><w:pgSz w:w="11906"/></w:sectPr>'
    doc = f"<w:body>{full}<w:p/><w:sectPr><w:pgSz w:w=\"2\"/></w:body>"

    spans = _section_spans(doc)

    assert [doc[a:b] for a, b in spans] == [full]


def test_a_target_with_FAR_fewer_sections_is_left_alone():
    """The guard is `at >= len(sects)`, not `==`: a source section index
    can be several past the end of a shorter target, and read as an
    equality only the off-by-one case is caught — the rest walk off the
    list. Three sections in the source and one in the target puts the
    index two past it."""
    from docxkit.hygiene import _restore_section_references

    src = ("<w:body><w:p/>"
           '<w:sectPr><w:pgSz w:w="1"/></w:sectPr><w:p/>'
           '<w:sectPr><w:pgSz w:w="2"/></w:sectPr><w:p/>'
           '<w:sectPr><w:footerReference w:type="default" r:id="rId4"/>'
           '<w:pgSz w:w="3"/></w:sectPr></w:body>')
    parts = {"word/document.xml": b"<w:body><w:p/><w:sectPr/></w:body>"}
    source = {
        "word/document.xml": src.encode("utf-8"),
        "word/_rels/document.xml.rels": (
            b'<Relationships><Relationship Id="rId4" '
            b'Target="footer1.xml"/></Relationships>'),
    }

    _restore_section_references(parts, source, ["word/footer1.xml"],
                                {"word/footer1.xml": "rId9"})

    doc = parts["word/document.xml"].decode("utf-8")
    assert "footerReference" not in doc, doc


def test_TWO_EMPTY_comments_by_one_author_are_not_duplicates():
    """The guard is `key in seen and key[1]` — the TEXT — because two
    comments that say nothing are not two copies of one note. Read as
    `key[0]`, the AUTHOR, the second empty comment by a named author is
    deleted and its anchors go with it: a note the author left as a
    placeholder, gone, with the build reporting it as a duplicate
    removed."""
    from docxkit.hygiene import dedupe_comments

    # The LONG form. Self-closing is not scanned at all — the guard
    # that stops one comment swallowing the next — so a self-closing
    # pair would pass this test without the rule ever being consulted.
    empty = ('<w:comment w:id="{}" w:author="M. Lokshin">'
             "<w:p/></w:comment>")
    parts = {
        "word/comments.xml": _comments_part(empty.format(1),
                                            empty.format(2)),
        "word/document.xml": _body(_anchored(1, "a") + _anchored(2, "b")),
    }

    dropped = dedupe_comments(parts)

    assert dropped == [], dropped
    kept = parts["word/comments.xml"].decode("utf-8")
    assert 'w:id="1"' in kept and 'w:id="2"' in kept


def test_the_dropped_line_names_the_AUTHOR_and_then_the_NOTE():
    """What a reader is handed when a comment disappears. The author
    comes from the attribute's VALUE, not from the whole
    `w:author="..."` match, and the note is the note — swap either and
    the line still looks like a line while naming the wrong thing."""
    from docxkit.hygiene import dedupe_comments

    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "M. Lokshin", "Check this against Table 3."),
            _comment(2, "M. Lokshin", "Check this against Table 3.")),
        "word/document.xml": _body(_anchored(1, "a") + _anchored(2, "b")),
    }

    (dropped,) = dedupe_comments(parts)

    assert dropped == "M. Lokshin: Check this against Table 3."


def test_a_SECOND_pair_of_duplicates_is_dropped_as_well():
    """`continue`, not `break`. A manuscript that has been round the
    houses carries more than one doubled note, and stopping at the first
    leaves the rest — with the report saying only that ONE was
    removed, which reads as a document that had one."""
    from docxkit.hygiene import dedupe_comments

    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "M. Lokshin", "First note."),
            _comment(2, "M. Lokshin", "First note."),
            _comment(3, "A. Smith", "Second note."),
            _comment(4, "A. Smith", "Second note.")),
        "word/document.xml": _body("".join(
            _anchored(i, f"p{i}") for i in (1, 2, 3, 4))),
    }

    dropped = dedupe_comments(parts)

    assert len(dropped) == 2, dropped
    kept = parts["word/comments.xml"].decode("utf-8")
    assert [c for c in "1234" if f'w:id="{c}"' in kept] == ["1", "3"]


def test_the_comments_part_survives_as_a_whole_DOCUMENT():
    """The part is rebuilt by slicing around what is dropped, and the
    running position starts at 0 because the first character of the file
    is part of the file. Starting anywhere else eats the XML
    declaration, and a comments part that does not parse is a document
    Word refuses — for a repair whose whole purpose is the opposite."""
    from docxkit.hygiene import dedupe_comments

    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "M. Lokshin", "Same note."),
            _comment(2, "M. Lokshin", "Same note.")),
        "word/document.xml": _body(_anchored(1, "a") + _anchored(2, "b")),
    }

    dedupe_comments(parts)

    out = parts["word/comments.xml"].decode("utf-8")
    assert out.startswith("<?xml"), out[:60]
    assert out.rstrip().endswith("</w:comments>"), out[-60:]


def _two_footered(wired: bool) -> dict[str, bytes]:
    """A document in two sections, each with a footer of its own."""
    def ref(rid: str) -> str:
        return (f'<w:footerReference w:type="default" r:id="{rid}"/>'
                if wired else "")

    body = (para(run("front"))
            + f'<w:sectPr><w:pgSz w:w="1"/>{ref("rId4")}</w:sectPr>'
            + para(run("back"))
            + f'<w:sectPr><w:pgSz w:w="2"/>{ref("rId5")}</w:sectPr>')
    parts = make_parts(body)
    ct = ["<Types>"]
    rels = ['<Relationships><Relationship Id="rId1" Target="styles.xml"/>']
    if wired:
        for i in (1, 2):
            parts[f"word/footer{i}.xml"] = f"<w:ftr>page {i}</w:ftr>".encode()
            ct.append(f'<Override PartName="/word/footer{i}.xml" '
                      f'ContentType="f"/>')
            rels.append(f'<Relationship Id="rId{i + 3}" '
                        f'Target="footer{i}.xml"/>')
    parts["[Content_Types].xml"] = ("".join(ct) + "</Types>").encode("utf-8")
    parts["word/_rels/document.xml.rels"] = (
        "".join(rels) + "</Relationships>").encode("utf-8")
    return parts


def test_TWO_restored_footers_each_reach_their_OWN_section():
    """Every reference is spliced by offsets taken from the document as
    it was, so they go back last-first: an earlier splice moves
    everything after it, and the next one then cuts in the wrong place.

    Applied left-to-right this does not corrupt anything — which is why
    nothing noticed. The second reference is simply LOST: the document
    is well-formed, the footer is still in the package, and it is
    referenced by nothing, which Word ignores. That is the exact failure
    `restore_parts` exists to prevent, one level down from the part it
    already puts back.

    Every fixture before this restored ONE footer, and one splice lands
    in the same place whichever way the list is sorted."""
    source = _two_footered(wired=True)
    rebuilt = _two_footered(wired=False)

    restore_parts(rebuilt, source,
                  prefixes=("word/footer1.xml", "word/footer2.xml"))

    doc = rebuilt["word/document.xml"].decode("utf-8")
    from docxkit.hygiene import _section_spans

    spans = _section_spans(doc)
    assert len(spans) == 2, spans
    first, second = (doc[a:b] for a, b in spans)
    assert 'r:id="rId4"' in first, first
    assert 'r:id="rId5"' in second, second


def test_a_SECOND_missing_footer_is_wired_as_well_as_the_first():
    """`continue`, not `break`, three times over in that loop. A rebuild
    that dropped two footers is the ordinary case — Compare drops the
    lot — and stopping at the first leaves the second in the package
    with nothing pointing at it, while the report says both came
    across."""
    source = _two_footered(wired=True)
    rebuilt = _two_footered(wired=False)

    back = restore_parts(rebuilt, source,
                         prefixes=("word/footer1.xml", "word/footer2.xml"))

    assert back == ["word/footer1.xml", "word/footer2.xml"], back
    doc = rebuilt["word/document.xml"].decode("utf-8")
    assert doc.count("<w:footerReference") == 2, doc


def test_a_restored_reference_goes_AFTER_the_ones_already_there():
    """The schema puts every header and footer reference at the head of
    the `sectPr`, and the ORDER among them is the document's: default,
    then even, then first. The restore finds the LAST reference present
    and inserts after it.

    Dropped, the new one goes in at the opening tag instead — still
    contiguous, still schema-valid, and in front of references it should
    follow. Every test before this asserted the GROUP was contiguous,
    which both readings satisfy."""
    source = _with_footers()
    rebuilt = _with_footers(drop="word/footer3.xml")

    restore_parts(rebuilt, source, prefixes=("word/footer3.xml",))

    doc = rebuilt["word/document.xml"].decode("utf-8")
    order = re.findall(r'<w:footerReference w:type="(\w+)"', doc)
    assert order == list(_FOOTER_TYPES), order


def test_an_EMPTY_section_is_opened_up_EXACTLY_around_the_reference():
    """`<w:sectPr/>` has no inside, so the two closing characters are
    replaced by `>`, the reference and a closing tag. The span is
    `hi - 2`: anything else splices at the wrong offset and duplicates
    or eats the characters around it, which the earlier test could not
    see because it asked whether a pattern was PRESENT rather than what
    the document had become.

    The paragraph is three characters and not one, and that is the test.
    `hi ^ 2` is `hi - 2` whenever bit 1 of `hi` is set, so at the offset
    a one-character body produces the two are the same splice and this
    proves nothing. Three moves the section two bytes along and they
    part company — the same parity accident that hid a stray scan, a
    page-break message and a header-row span earlier in this file."""
    source = make_parts(
        para(run("abc"))
        + '<w:sectPr><w:footerReference w:type="default" r:id="rId4"/>'
          "</w:sectPr>")
    source["word/footer1.xml"] = b"<w:ftr>page</w:ftr>"
    source["[Content_Types].xml"] = (
        b'<Types><Override PartName="/word/footer1.xml" '
        b'ContentType="footer"/></Types>')
    source["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        b'<Relationship Id="rId4" Target="footer1.xml"/>'
        b"</Relationships>")

    rebuilt = make_parts(para(run("abc")) + "<w:sectPr/>")
    rebuilt["[Content_Types].xml"] = b"<Types></Types>"
    rebuilt["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        b"</Relationships>")
    before = rebuilt["word/document.xml"].decode("utf-8")

    restore_parts(rebuilt, source, prefixes=("word/footer1.xml",))

    doc = rebuilt["word/document.xml"].decode("utf-8")
    # the ONLY change is the empty element opening up around the entry
    # rId4 in the source; the restore mints a FREE id in the target,
    # which here is rId4 as well — read from the document rather than
    # assumed, since the point of the test is the offsets.
    rid = re.search(r'Target="footer1.xml"[^>]*',
                    rebuilt["word/_rels/document.xml.rels"].decode("utf-8"))
    assert rid is not None
    got = re.search(r'<w:footerReference[^>]*/>', doc)
    assert got is not None, doc
    entry = got.group(0)
    assert doc == before.replace(
        "<w:sectPr/>", f"<w:sectPr>{entry}</w:sectPr>"), doc


def test_wiring_a_section_reference_needs_BOTH_documents():
    """`or`, not `and`. The source is read for the reference type and
    the target is written to, so either one missing `document.xml` means
    there is nothing to do — and read as `and` a source without it gets
    past the guard and raises `KeyError` two lines later, from a
    function whose whole contract is to report rather than raise."""
    from docxkit.hygiene import _restore_section_references

    parts = {"word/document.xml": b"<w:body><w:sectPr/></w:body>"}

    _restore_section_references(parts, {}, ["word/footer1.xml"],
                                {"word/footer1.xml": "rId9"})
    _restore_section_references({}, parts, ["word/footer1.xml"],
                                {"word/footer1.xml": "rId9"})

    assert parts["word/document.xml"] == b"<w:body><w:sectPr/></w:body>"


# --- Compare does not only DROP a part; it RE-TYPES the one it keeps ----
#
# Measured 2026-08-29 on Life_Expectancy's round-2 batch:
#
#   baseline   even=footer1  default=footer2  first=footer3
#   batch      default=footer1               first=footer3
#
# `footer1` is the paper's EVEN footer and inert — `evenAndOddHeaders` is
# not set, so nothing rendered it. Compare kept it and called it
# `default`. Restoring footer2 (the real default, the one holding the
# PAGE field) then APPENDED a second default reference beside it: two
# default footers in one section, the page number printed twice on every
# page, and 45 pages where the baseline runs 41.
#
# Every gate was green. The parts gate asks whether the file is in the
# package; `compare` reads runs, paragraphs and links, and a page number
# is a field inside a part neither of them opens. It was found by
# rendering the promoted file and looking at it.


def _typed_footers(mapping: dict[str, str]) -> dict[str, bytes]:
    """A package whose section gives each footer the named type.

    `mapping` is part-number -> type, so the baseline and the mangled
    batch are written the same way and differ only where they differ.
    """
    refs = "".join(f'<w:footerReference w:type="{t}" r:id="rId{int(n) + 3}"/>'
                   for n, t in mapping.items())
    parts = make_parts(para(run("body")) + f"<w:sectPr>{refs}</w:sectPr>")
    for n in mapping:
        parts[f"word/footer{n}.xml"] = (
            f"<w:ftr>{para(run(f'page {n}'))}</w:ftr>").encode()
    parts["[Content_Types].xml"] = (
        "<Types>" + "".join(
            f'<Override PartName="/word/footer{n}.xml" '
            f'ContentType="footer"/>' for n in mapping)
        + "</Types>").encode("utf-8")
    parts["word/_rels/document.xml.rels"] = (
        "<Relationships>"
        '<Relationship Id="rId1" Target="styles.xml"/>' + "".join(
            f'<Relationship Id="rId{int(n) + 3}" Target="footer{n}.xml"/>'
            for n in mapping)
        + "</Relationships>").encode("utf-8")
    return parts


def _two_sections(first: dict[str, str], second: dict[str, str],
                  says: dict[str, str]) -> dict[str, bytes]:
    """Two sections, each giving footer N the named type; `says` is what
    footer N prints ("" for an empty one)."""
    def refs(mapping: dict[str, str]) -> str:
        return "".join(f'<w:footerReference w:type="{t}" '
                       f'r:id="rId{int(n) + 3}"/>' for n, t in mapping.items())
    sect = ('<w:sectPr xmlns:r="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships">')
    parts = make_parts(f"<w:p><w:pPr>{sect}{refs(first)}</w:sectPr>"
                       f"</w:pPr>{run('one')}</w:p>{para(run('two'))}"
                       f"{sect}{refs(second)}</w:sectPr>")
    for n, said in says.items():
        parts[f"word/footer{n}.xml"] = (
            f"<w:ftr>{para(run(said)) if said else '<w:p/>'}</w:ftr>"
            ).encode()
    parts["[Content_Types].xml"] = (
        "<Types>" + "".join(f'<Override PartName="/word/footer{n}.xml" '
                            'ContentType="footer"/>' for n in says)
        + "</Types>").encode()
    parts["word/_rels/document.xml.rels"] = (
        '<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        + "".join(f'<Relationship Id="rId{int(n) + 3}" '
                  f'Target="footer{n}.xml"/>' for n in says)
        + "</Relationships>").encode()
    return parts


def _li7_sir2() -> tuple[dict[str, bytes], dict[str, bytes]]:
    """LI7 SIR-2 (2026-12-11), footers only. The baseline's section 1
    has an inert even footer, the PAGE default and an empty first one;
    section 2 its own PAGE default and empty first. Compare's raw output
    renumbers what it keeps and drops footer5."""
    source = _two_sections({"1": "even", "2": "default", "3": "first"},
                           {"4": "default", "5": "first"},
                           {"1": "", "2": "page", "3": "", "4": "page",
                            "5": ""})
    batch = _two_sections({"1": "default", "2": "first"},
                          {"3": "default", "4": "first"},
                          {"1": "page", "2": "", "3": "page", "4": ""})
    return source, batch


def _unreferenced_footers(parts: dict[str, bytes]) -> list[str]:
    from docxkit.hygiene import furniture
    shown = {s.part for s in furniture(parts)}
    return sorted(n for n in parts if re.fullmatch(r"word/footer\d+\.xml", n)
                  and n not in shown)


def test_the_footer_a_restored_one_DISPLACES_leaves_with_its_reference():
    """After the carry, section 2's default is footer4 with the source's
    bytes and its first is footer5, both right. Compare's own copy of
    the section-2 PAGE footer, footer3, kept its relationship and its
    content type with no section referencing it: on no page, and a
    `[PART ADDED] (footer3) «F:PAGE»` in every compare after."""
    from docxkit.hygiene import furniture_changes

    source, batch = _li7_sir2()

    restore_parts(batch, source, prefixes=("word/footer5.xml",))

    assert _unreferenced_footers(batch) == []
    assert "word/footer3.xml" not in batch
    assert b"footer3.xml" not in batch["word/_rels/document.xml.rels"]
    assert b"/word/footer3.xml" not in batch["[Content_Types].xml"]
    assert furniture_changes(batch, source) == []


def _carried() -> tuple[dict[str, bytes], dict[str, bytes]]:
    source, batch = _li7_sir2()
    restore_parts(batch, source, prefixes=("word/footer5.xml",))
    return source, batch


# --- LI7 SIR-3 (2026-12-13): the names back BEFORE the carry -----------
#
# The same shape one round on. `[batch] carry` named footer3, which the
# parts gate called LOST, and restored nothing: Compare HAD a footer3,
# section 2's PAGE footer, so by name nothing was missing. The footer it
# really dropped was the empty even one, footer1, under a name Compare
# had given section 1's PAGE footer.

def test_the_footers_Compare_RENUMBERED_get_the_source_s_names_back():
    from docxkit.hygiene import _furniture_map, unrenumber_furniture
    source, batch = _li7_sir2()

    moves = unrenumber_furniture(batch, source)

    assert moves == [f"word/footer{n}.xml -> word/footer{n + 1}.xml"
                     for n in (1, 2, 3, 4)]
    theirs = _furniture_map(source)
    theirs[0].pop(("footer", "even"))          # the one Compare dropped
    assert _furniture_map(batch) == theirs
    assert "word/footer1.xml" not in batch
    types = batch["[Content_Types].xml"].decode()
    assert [n for n in range(1, 6) if f"/word/footer{n}.xml" in types] == [
        2, 3, 4, 5]
    assert _unreferenced_footers(batch) == []


def test_after_the_names_the_carry_restores_the_footer_Compare_DROPPED():
    """Carrying footer1 now restores footer1: the source's empty even
    footer, wired to section 1's even slot, every part printing what the
    source's part of its name prints."""
    from docxkit.hygiene import (
        _furniture_map,
        _furniture_print,
        unrenumber_furniture,
    )
    source, batch = _li7_sir2()
    unrenumber_furniture(batch, source)

    assert restore_parts(batch, source, prefixes=("word/footer1.xml",)) \
        == ["word/footer1.xml"]
    assert _furniture_map(batch) == _furniture_map(source)
    assert {n: _furniture_print(batch[n]) for n in batch
            if n.startswith("word/footer")} == {
        n: _furniture_print(source[n]) for n in source
        if n.startswith("word/footer")}


def test_a_footer_printing_DIFFERENTLY_keeps_its_name_and_so_does_its_chain():
    """Compare's footer3 prints something section 2's default does not:
    not a rename. Its name stays taken, so footer2 cannot become footer3,
    nor footer1 footer2; only footer4 -> footer5 is free to go."""
    from docxkit.hygiene import unrenumber_furniture
    source, batch = _li7_sir2()
    batch["word/footer3.xml"] = f"<w:ftr>{para(run('page two'))}</w:ftr>" \
        .encode()

    assert unrenumber_furniture(batch, source) == [
        "word/footer4.xml -> word/footer5.xml"]


def test_the_build_s_carry_renames_against_the_CLEAN_copy_only():
    """`_carry_parts` asks the clean copy first and the baseline second;
    the names must be the clean copy's, which the gates compare with."""
    from docxkit import tracked
    revised, batch = _li7_sir2()
    original = {n: b for n, b in revised.items()
                if n != "word/footer1.xml"}
    said: list[str] = []

    tracked._carry_parts(batch, revised, original,
                         carry=("word/footer1.xml",),
                         report=tracked.BuildReport(), say=said.append)

    assert sum("renamed back:" in s for s in said) == 4
    assert sorted(n for n in batch if n.startswith("word/footer")) == [
        f"word/footer{n}.xml" for n in range(1, 6)]


def test_a_footer_served_slot_for_slot_under_ANOTHER_name_is_not_lost():
    """The baseline's footer3 (section 1's empty first footer) is now
    Compare's footer2, in the same slot and printing the same."""
    from docxkit.hygiene import renumbered_furniture

    source, batch = _carried()

    assert renumbered_furniture(batch, source) == ["word/footer3.xml"]


def test_a_slot_that_prints_OTHERWISE_keeps_the_footer_lost():
    from docxkit.hygiene import renumbered_furniture

    source, batch = _carried()
    batch["word/footer2.xml"] = f"<w:ftr>{para(run('draft'))}</w:ftr>".encode()

    assert renumbered_furniture(batch, source) == []


def _first_slot_dropped(batch: dict[str, bytes]) -> None:
    doc = batch["word/document.xml"].decode()
    batch["word/document.xml"] = re.sub(
        r'<w:footerReference w:type="first" r:id="rId5"/>', "", doc,
        count=1).encode()


def test_a_slot_the_batch_LACKS_keeps_a_footer_that_PRINTS_lost():
    from docxkit.hygiene import renumbered_furniture

    source, batch = _carried()
    source["word/footer3.xml"] = (
        f"<w:ftr>{para(run('first page'))}</w:ftr>").encode()
    _first_slot_dropped(batch)

    assert renumbered_furniture(batch, source) == []


def test_an_EMPTY_footer_whose_slot_the_batch_LACKS_is_not_lost():
    """A slot with no part prints nothing, which is what an empty part
    prints. AFI r10 (2026-12-12): three empty headers stated in section
    1, none kept by Compare, and the gate called all three LOST."""
    from docxkit.hygiene import renumbered_furniture

    source, batch = _carried()
    _first_slot_dropped(batch)

    assert renumbered_furniture(batch, source) == ["word/footer3.xml"]


def test_a_footer_the_baseline_places_NOWHERE_stays_lost():
    """Nothing to pair it by: the name is all the gate has."""
    from docxkit.hygiene import renumbered_furniture

    source, batch = _carried()
    source["word/footer9.xml"] = b"<w:ftr><w:p/></w:ftr>"

    assert "word/footer9.xml" not in renumbered_furniture(batch, source)


def test_with_a_section_GAINED_no_footer_pairs():
    from docxkit.hygiene import renumbered_furniture

    source, batch = _carried()
    doc = batch["word/document.xml"].decode()
    batch["word/document.xml"] = doc.replace(
        para(run("two")), f"<w:p><w:pPr><w:sectPr/></w:pPr>{run('two')}"
        "</w:p>", 1).encode()

    assert renumbered_furniture(batch, source) == []


def _footer_types(parts: dict[str, bytes]) -> dict[str, str]:
    """part name -> the section type it is referenced under."""
    doc = parts["word/document.xml"].decode("utf-8")
    rels = parts["word/_rels/document.xml.rels"].decode("utf-8")
    where = {m.group(1): m.group(2) for m in re.finditer(
        r'<Relationship Id="([^"]+)" Target="([^"]+)"/>', rels)}
    out = {}
    for m in re.finditer(r"<w:footerReference\b[^>]*/>", doc):
        rid = re.search(r'r:id="([^"]+)"', m.group(0))
        kind = re.search(r'w:type="([^"]*)"', m.group(0))
        assert rid is not None, m.group(0)
        out[where.get(rid.group(1), "?")] = (
            kind.group(1) if kind else "default")
    return out


def test_a_RE_TYPED_footer_does_not_leave_the_section_with_two_defaults():
    """The page number printed twice, and no gate could see it."""
    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch = _typed_footers({"1": "default", "3": "first"})   # footer2 gone

    back = restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert back == ["word/footer2.xml"]
    doc = batch["word/document.xml"].decode("utf-8")
    defaults = [m for m in re.finditer(r"<w:footerReference[^>]*/>", doc)
                if 'w:type="default"' in m.group(0)]
    assert len(defaults) == 1, f"two default footers: {doc}"


def test_the_re_typed_footer_goes_back_to_the_type_the_BASELINE_gives_it():
    """Not merely de-collided. The invariant worth encoding is that a
    batch's page furniture IS the baseline's page furniture — so
    footer1 returns to `even`, which is what it was before Compare
    renamed it, rather than being dropped to make room."""
    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch = _typed_footers({"1": "default", "3": "first"})

    restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert _footer_types(batch) == _footer_types(source)


def test_a_reference_the_BASELINE_does_not_place_here_is_dropped():
    """The other shape: Compare invents a reference to a part the source
    does not put in this section at all. There is no type to move it to,
    and leaving it is the collision again."""
    source = _typed_footers({"2": "default", "3": "first"})
    batch = _typed_footers({"1": "default", "3": "first"})
    batch["word/footer1.xml"] = b"<w:ftr/>"          # a part source lacks

    restore_parts(batch, source, prefixes=("word/footer2.xml",))

    doc = batch["word/document.xml"].decode("utf-8")
    assert _footer_types(batch).get("footer1.xml") is None, doc
    assert 'w:type="default"' in doc and doc.count('w:type="default"') == 1


# --- ...and the measurement says Compare RENAMES rather than re-types ----
#
# Month_of_birth R33, 2026-11-27, a raw Compare of the clean copy against
# itself: the source's default footer (footer2, the PAGE field) survives
# as `footer1.xml`, typed default; footers 1 and 3 are gone. Carrying the
# five lost parts back put the source's footer2 at `default` and moved
# Compare's footer1 — the PAGE footer — to `even`, because the source's
# footer1 is the even one. The truth's empty even footer was replaced by
# a page number and every gate was green.


def _renamed_by_compare() -> tuple[dict[str, bytes], dict[str, bytes]]:
    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch = _typed_footers({"1": "default"})
    batch["word/footer1.xml"] = source["word/footer2.xml"]   # PAGE, renamed
    return source, batch


def test_a_footer_Compare_RENAMED_is_carried_back_to_the_source_names():
    source, batch = _renamed_by_compare()

    back = restore_parts(batch, source,
                         prefixes=("word/footer2.xml", "word/footer3.xml"))

    assert back == ["word/footer1.xml", "word/footer2.xml",
                    "word/footer3.xml"]
    assert _footer_types(batch) == _footer_types(source)
    for n in "123":
        name = f"word/footer{n}.xml"
        assert batch[name] == source[name], name


def test_the_RENAMED_footer_is_not_left_printing_as_the_even_one():
    """The page an author would see, said as the gate says it."""
    from docxkit.hygiene import furniture_changes

    source, batch = _renamed_by_compare()
    restore_parts(batch, source,
                  prefixes=("word/footer2.xml", "word/footer3.xml"))

    assert furniture_changes(batch, source) == []


def _sections_footed(maps: list[dict[str, str]],
                     says: dict[str, str]) -> dict[str, bytes]:
    """`_two_sections` for any number of sections: section k gives footer
    N the type `maps[k][N]`, and footer N prints `says[N]`."""
    sect = ('<w:sectPr xmlns:r="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships">')

    def refs(mapping: dict[str, str]) -> str:
        return "".join(f'<w:footerReference w:type="{t}" '
                       f'r:id="rId{int(n) + 3}"/>' for n, t in mapping.items())
    body = "".join(f"<w:p><w:pPr>{sect}{refs(m)}</w:sectPr></w:pPr>"
                   f"{run(f'section {k + 1}')}</w:p>"
                   for k, m in enumerate(maps[:-1]))
    parts = _two_sections({}, {}, says)
    parts["word/document.xml"] = make_parts(
        f"{body}{para(run('last'))}{sect}{refs(maps[-1])}</w:sectPr>"
    )["word/document.xml"]
    return parts


def test_a_rename_is_undone_in_EVERY_section_that_prints_the_part():
    """Compare renamed section 1's PAGE footer to footer1 — the source's
    EMPTY even footer — and wrote the inherited reference out in sections
    2 and 3. The source states nothing there. Looked up in the STATED
    map, those references were no rename; and once section 1's turn had
    put the source's empty bytes under footer1, they no longer printed
    the page either. Sections 2 and 3 lost their page number (review,
    2026-12-15)."""
    from docxkit.hygiene import furniture_changes, furniture_pages

    source = _sections_footed(
        [{"1": "even", "2": "default", "3": "first"}, {}, {}],
        {"1": "", "2": "page", "3": ""})
    batch = _sections_footed([{"1": "default"}] * 3, {"1": "page"})

    restore_parts(batch, source, prefixes=("word/footer",))

    assert furniture_changes(batch, source) == []
    assert furniture_pages(batch) == furniture_pages(source)
    assert _unreferenced_footers(batch) == []


def test_furniture_changes_names_the_footer_that_prints_the_wrong_thing():
    """The shape R33 shipped: even -> Compare's PAGE footer."""
    from docxkit.hygiene import furniture_changes

    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch["word/footer1.xml"] = source["word/footer2.xml"]

    found = furniture_changes(batch, source)

    assert len(found) == 1, found
    assert found[0].startswith("section 1: even footer prints 'page 2"), found


def test_furniture_changes_reads_what_PRINTS_not_the_bytes():
    """Compare re-serialises every part it keeps; a byte test would
    call the same footer two footers."""
    from docxkit.hygiene import furniture_changes

    source = _typed_footers({"2": "default"})
    batch = _typed_footers({"2": "default"})
    batch["word/footer2.xml"] = (
        b'<w:ftr xmlns:w="x"><w:p w:rsidR="00AB12CD"><w:r><w:t>pa</w:t>'
        b'</w:r><w:r w:rsidR="0011"><w:t xml:space="preserve">ge 2</w:t>'
        b"</w:r></w:p></w:ftr>")

    assert furniture_changes(batch, source) == []


def test_furniture_changes_leaves_a_LOST_type_to_the_parts_gate():
    from docxkit.hygiene import furniture_changes

    source = _typed_footers({"1": "even", "2": "default"})
    batch = _typed_footers({"2": "default"})

    assert furniture_changes(batch, source) == []


# --- the map `inspect --furniture` prints ------------------------------


def _three_sections(settings: str = "", title_page: bool = True
                    ) -> dict[str, bytes]:
    """Three sections: the first states a default and a first footer (and
    titlePg), the second states nothing and inherits, the third states
    an even footer of its own and drops titlePg."""
    first = '<w:titlePg/>' if title_page else ""
    one = ('<w:pPr><w:sectPr><w:footerReference w:type="default" '
           'r:id="rId4"/><w:footerReference w:type="first" r:id="rId5"/>'
           f"{first}</w:sectPr></w:pPr>")
    two = "<w:pPr><w:sectPr/></w:pPr>"
    three = ('<w:sectPr><w:footerReference w:type="even" r:id="rId6"/>'
             "</w:sectPr>")
    parts = make_parts(f"<w:p>{one}{run('one')}</w:p>"
                       f"<w:p>{two}{run('two')}</w:p>"
                       f"{para(run('three'))}{three}")
    for n, said in (("1", "page 1"), ("2", ""), ("3", "even 3")):
        parts[f"word/footer{n}.xml"] = (
            f"<w:ftr>{para(run(said)) if said else '<w:p/>'}</w:ftr>"
            ).encode()
    parts["word/_rels/document.xml.rels"] = (
        "<Relationships>" + "".join(
            f'<Relationship Id="rId{int(n) + 3}" Target="footer{n}.xml"/>'
            for n in "123") + "</Relationships>").encode()
    if settings:
        parts["word/settings.xml"] = (
            f"<w:settings {NS}>{settings}</w:settings>").encode()
    return parts


def _slots(parts: dict[str, bytes]) -> list[tuple[int, str, str, bool, bool]]:
    from docxkit.hygiene import furniture
    return [(s.section, s.type, s.part, s.stated, s.shows)
            for s in furniture(parts)]


def test_furniture_maps_every_section_with_what_it_INHERITS():
    """Section 2 states nothing and prints section 1's footers; the map
    says which part, and that it was inherited rather than stated."""
    got = _slots(_three_sections("<w:evenAndOddHeaders/>"))

    assert got == [
        (1, "default", "word/footer1.xml", True, True),
        (1, "first", "word/footer2.xml", True, True),
        (2, "default", "word/footer1.xml", False, True),
        (2, "first", "word/footer2.xml", False, False),
        (3, "default", "word/footer1.xml", False, True),
        (3, "even", "word/footer3.xml", True, True),
        (3, "first", "word/footer2.xml", False, False),
    ]


@pytest.mark.parametrize(("settings", "shows"), [
    ("", False),
    ('<w:evenAndOddHeaders w:val="0"/>', False),
    ('<w:evenAndOddHeaders w:val="false"/>', False),
    ('<w:evenAndOddHeaders w:val="off"/>', False),
    ('<w:evenAndOddHeaders w:val="1"/>', True),
    ("<w:evenAndOddHeaders/>", True),
])
def test_an_even_footer_SHOWS_only_with_even_pages_on(settings, shows):
    """Month_of_birth's truth carried the PAGE footer as its even footer
    from R33 on, and nothing on the page showed it: even pages were off."""
    even = [s for s in _slots(_three_sections(settings)) if s[1] == "even"]

    assert [s[4] for s in even] == [shows]


def test_a_first_footer_SHOWS_only_where_the_section_says_titlePg():
    """titlePg belongs to its section and is not inherited: section 1
    prints its first footer, 2 and 3 do not."""
    on = [s[4] for s in _slots(_three_sections()) if s[1] == "first"]
    off = [s[4] for s in _slots(_three_sections(title_page=False))
           if s[1] == "first"]

    assert on == [True, False, False]
    assert off == [False, False, False]


def test_furniture_says_what_each_part_PRINTS_and_names_a_missing_one():
    from docxkit.hygiene import _furniture_print, furniture
    parts = _three_sections()
    parts.pop("word/footer3.xml")

    prints = {s.part: s.prints for s in furniture(parts)}

    assert prints["word/footer1.xml"] == "page 1 | | 0"
    assert prints["word/footer2.xml"] == _furniture_print(b"")
    assert prints["word/footer3.xml"] == "(missing)"


def test_furniture_of_a_document_with_no_header_or_footer_is_empty():
    from docxkit.hygiene import furniture

    assert furniture(make_parts(para(run("body")))) == []


def _page(parts: dict[str, bytes], section: int, page: str) -> str:
    from docxkit.hygiene import furniture_pages
    return furniture_pages(parts)[section - 1]["footer", page]


def test_an_even_page_prints_the_DEFAULT_footer_while_even_pages_are_off():
    """The slot holds footer3 ('even 3'); the page does not print it."""
    off, on = _three_sections(), _three_sections("<w:evenAndOddHeaders/>")

    assert _page(off, 3, "even") == "page 1 | | 0"
    assert _page(on, 3, "even") == "even 3 | | 0"


def test_an_even_page_with_no_even_footer_prints_NOTHING_once_they_are_on():
    """Sections 1 and 2 state no even footer: with even pages on, their
    even pages are blank — not the default footer."""
    from docxkit.hygiene import _furniture_print
    on = _three_sections("<w:evenAndOddHeaders/>")

    assert _page(on, 1, "even") == _furniture_print(b"")
    assert _page(on, 2, "even") == _furniture_print(b"")
    assert _page(on, 1, "default") == "page 1 | | 0"


def test_a_first_page_prints_its_own_footer_only_where_titlePg_is():
    """Section 1 says titlePg and prints footer2 (blank) on its first
    page; section 2 inherits the REFERENCE but not titlePg, so its first
    page prints the default footer."""
    from docxkit.hygiene import _furniture_print
    parts = _three_sections()

    assert _page(parts, 1, "first") == _furniture_print(b"")
    assert _page(parts, 2, "first") == "page 1 | | 0"
    assert _page(_three_sections(title_page=False), 1, "first") == (
        "page 1 | | 0")


def test_furniture_pages_has_a_row_for_a_section_with_no_furniture():
    """Sections count from the sectPr, not from the references, so two
    documents without headers still pair section for section."""
    from docxkit.hygiene import furniture_pages
    rows = furniture_pages(make_parts(para(run("one")) + "<w:sectPr/>"))

    assert len(rows) == 1
    assert sorted(rows[0]) == [(k, t) for k in ("footer", "header")
                               for t in ("default", "even", "first")]


# --- the compare FURNITURE layer ---------------------------------------


def _furniture_report(a: dict[str, bytes], b: dict[str, bytes]
                      ) -> list[dict[str, object]]:
    from docxkit.compare import compare_docs, load_parts
    return compare_docs(load_parts(a), load_parts(b))["furniture"]


def test_compare_furniture_is_silent_on_the_same_package():
    assert _furniture_report(_three_sections(), _three_sections()) == []


def test_compare_furniture_reports_EVEN_PAGES_switched_on_page_by_page():
    """A settings change no TEXT diff sees: every section's even page."""
    got = _furniture_report(_three_sections(),
                            _three_sections("<w:evenAndOddHeaders/>"))

    assert [(f["kind"], f["at"], f["from"], f["to"]) for f in got] == [
        ("footer", ["1 even", "2 even"], "page 1 | | 0", "| | 0"),
        ("footer", ["3 even"], "page 1 | | 0", "even 3 | | 0"),
    ]


def test_compare_furniture_reports_ONE_edit_once_with_every_page_it_shows_on():
    """The default footer edited: odd pages of all three sections, the
    even pages that print it while even pages are off, and the first
    pages of the sections without titlePg — one change, one entry."""
    a = _three_sections()
    b = dict(a)
    b["word/footer1.xml"] = a["word/footer1.xml"].replace(b"page 1", b"p. 1")

    got = _furniture_report(a, b)

    assert got == [{"kind": "footer", "from": "page 1 | | 0",
                    "to": "p. 1 | | 0",
                    "at": ["1 default", "1 even", "2 default", "2 even",
                           "2 first", "3 default", "3 even", "3 first"]}]


def test_compare_furniture_ignores_a_cached_PAGE_number():
    """Word stores whatever page the field last rendered on; two saves of
    one footer disagree. Every other layer masks it, and so does this."""
    w = NS
    footer = ("<w:ftr {w}><w:p><w:r><w:fldChar w:fldCharType=\"begin\"/>"
              "</w:r><w:r><w:instrText> PAGE </w:instrText></w:r><w:r>"
              "<w:fldChar w:fldCharType=\"separate\"/></w:r><w:r><w:t>{n}"
              "</w:t></w:r><w:r><w:fldChar w:fldCharType=\"end\"/></w:r>"
              "</w:p></w:ftr>")
    a, b = _three_sections(), _three_sections()
    a["word/footer1.xml"] = footer.format(w=w, n=9).encode()
    b["word/footer1.xml"] = footer.format(w=w, n=1).encode()

    assert _furniture_report(a, b) == []
    b["word/footer1.xml"] = footer.format(w=w, n=1).replace(
        " PAGE ", " NUMPAGES ").encode()
    assert _furniture_report(a, b), "a field CHANGED is still a change"


def _page_footer(cached: int, instr: str = "PAGE") -> bytes:
    return (f"<w:ftr {NS}><w:p><w:r><w:fldChar w:fldCharType=\"begin\"/>"
            f"</w:r><w:r><w:instrText> {instr} </w:instrText></w:r><w:r>"
            "<w:fldChar w:fldCharType=\"separate\"/></w:r><w:r>"
            f"<w:t>{cached}</w:t></w:r><w:r><w:fldChar w:fldCharType=\"end\"/>"
            "</w:r></w:p></w:ftr>").encode()


@pytest.mark.parametrize(("then", "now"), [
    (_page_footer(9), _page_footer(1)),           # the cache moved
    (_page_footer(3), _page_footer(5, "NUMPAGES")),  # the field changed
    (_page_footer(7), _page_footer(7, "SECTIONPAGES")),
])
def test_the_build_s_furniture_gate_reads_a_field_as_compare_does(then, now):
    """`compare` masks the page a PAGE field last rendered on, and the
    build's gate did not: a clean copy and a redline differing only in
    that cache — any Word save of either — failed `furniture_changes`
    while `compare` called them the same, and a renamed footer whose cache
    had moved was no rename to `_unrename_furniture` (review,
    2026-12-15). One reading of a footer, so one answer."""
    from docxkit.hygiene import furniture_changes
    source, batch = _three_sections(), _three_sections()
    source["word/footer1.xml"], batch["word/footer1.xml"] = then, now

    assert bool(furniture_changes(batch, source)) == bool(
        _furniture_report(source, batch))
    assert bool(furniture_changes(batch, source)) == (
        b" PAGE " not in now)


def test_a_text_box_footer_prints_its_text_ONCE():
    """DrawingML and its VML fallback hold the same words."""
    from docxkit.hygiene import _furniture_print
    box = (b"<w:ftr><w:p><w:r><mc:AlternateContent><mc:Choice><w:drawing>"
           b"<w:t>Official Use Only</w:t></w:drawing></mc:Choice>"
           b"<mc:Fallback><w:pict><w:t>Official Use Only</w:t></w:pict>"
           b"</mc:Fallback></mc:AlternateContent></w:r></w:p></w:ftr>")

    assert _furniture_print(box) == "Official Use Only | | 1"


@pytest.mark.parametrize("fallback", [
    b"<mc:Fallback/>",
    b'<mc:Fallback xmlns:x="u" />',
    # a Fallback holding a text box of its own: drops whole, nothing of
    # its outer tail left behind
    (b"<mc:Fallback><w:pict><mc:AlternateContent><mc:Choice><w:t>A</w:t>"
     b"</mc:Choice><mc:Fallback><w:t>A</w:t></mc:Fallback>"
     b"</mc:AlternateContent><w:t>A</w:t></w:pict></mc:Fallback>"),
])
def test_an_EMPTY_or_NESTED_fallback_keeps_the_footer_after_it(fallback):
    """Review of ec8534e: a lazy run from `<mc:Fallback/>` to the next
    close swallowed "Page", the second box and its picture."""
    from docxkit.hygiene import _furniture_print
    box = (b"<w:ftr><w:p><w:r><mc:AlternateContent><mc:Choice><w:drawing>"
           b"<w:t>A</w:t></w:drawing></mc:Choice>" + fallback
           + b"</mc:AlternateContent></w:r></w:p>"
           b"<w:p><w:r><w:t>Page</w:t></w:r></w:p>"
           b"<w:p><w:r><mc:AlternateContent><mc:Choice><w:drawing>"
           b"<w:t>B</w:t></w:drawing></mc:Choice><mc:Fallback><w:pict>"
           b"<w:t>B</w:t></w:pict></mc:Fallback></mc:AlternateContent>"
           b"</w:r></w:p></w:ftr>")

    assert _furniture_print(box) == "APageB | | 2"


def _redlined_section(old_title_page: bool) -> dict[str, bytes]:
    """One section with a default and a first footer and NO titlePg,
    whose sectPrChange keeps old properties (with or without one)."""
    old = "<w:titlePg/>" if old_title_page else ""
    sect = ('<w:sectPr><w:footerReference w:type="default" r:id="rId4"/>'
            '<w:footerReference w:type="first" r:id="rId5"/>'
            '<w:pgSz w:w="11906" w:h="16838"/>'
            '<w:sectPrChange w:id="9" w:author="x"><w:sectPr>'
            f'<w:pgSz w:w="12240" w:h="15840"/>{old}</w:sectPr>'
            "</w:sectPrChange></w:sectPr>")
    parts = make_parts(f"{para(run('body'))}{sect}")
    for n, said in (("1", "page 1"), ("2", "first 2")):
        parts[f"word/footer{n}.xml"] = (
            f"<w:ftr>{para(run(said))}</w:ftr>").encode()
    parts["word/_rels/document.xml.rels"] = (
        "<Relationships>" + "".join(
            f'<Relationship Id="rId{int(n) + 3}" Target="footer{n}.xml"/>'
            for n in "12") + "</Relationships>").encode()
    return parts


def test_a_sectPrChange_is_not_a_SECTION_of_its_own():
    """Compare writes the old section properties inside the new ones.
    Read as a section, a redline had one more than its source and the
    FURNITURE layer fell silent on exactly the files it is for."""
    from docxkit.hygiene import _section_spans, furniture
    parts = _redlined_section(old_title_page=True)
    doc = parts["word/document.xml"].decode()

    spans = _section_spans(doc)

    assert len(spans) == 1
    assert doc[slice(*spans[0])].endswith("</w:sectPrChange></w:sectPr>")
    assert {s.section for s in furniture(parts)} == {1}


def test_the_first_page_switch_is_the_section_s_OWN_not_the_old_one():
    """The old properties had titlePg; the section now has none, so Word
    prints the default footer on page 1."""
    from docxkit.hygiene import furniture, furniture_pages
    parts = _redlined_section(old_title_page=True)

    first = next(s for s in furniture(parts) if s.type == "first")

    assert not first.shows
    assert furniture_pages(parts)[0][("footer", "first")] == "page 1 | | 0"
    assert furniture_pages(_redlined_section(old_title_page=False)) == \
        furniture_pages(parts), "the old titlePg changes nothing printed"


def test_compare_furniture_reports_a_reference_moved_to_ANOTHER_PART():
    """The R33 shape with even pages on: the same parts, the same text,
    one reference pointing elsewhere. TEXT pairs parts and is clean."""
    from docxkit.compare import compare_docs, load_parts
    a = _three_sections("<w:evenAndOddHeaders/>")
    b = dict(a)
    b["word/document.xml"] = a["word/document.xml"].replace(
        b'w:type="even" r:id="rId6"', b'w:type="even" r:id="rId4"')

    got = _furniture_report(a, b)

    assert [(f["at"], f["to"]) for f in got] == [
        (["3 even"], "page 1 | | 0")]
    assert compare_docs(load_parts(a), load_parts(b))["text"] == []


def test_compare_furniture_says_nothing_when_a_SECTION_was_gained():
    """Sections pair by position; one more and every pairing after it
    is a guess. STRUCTURE reports the section break."""
    a = _three_sections()
    b = dict(a)
    b["word/document.xml"] = a["word/document.xml"].replace(
        b"<w:p><w:pPr><w:sectPr/>",
        b"<w:p><w:pPr><w:sectPr/></w:pPr></w:p><w:p><w:pPr><w:sectPr/>", 1)
    assert b["word/document.xml"].count(b"<w:sectPr") == 4, "no section added"

    assert _furniture_report(a, b) == []


def test_a_rename_is_not_assumed_when_the_content_says_otherwise():
    """Type alone is not the rule: the part must print what the source
    part for that type prints. Here Compare's footer1 prints the source's
    footer1, so it is the re-typed case, handled as before."""
    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch = _typed_footers({"1": "default", "3": "first"})
    before = batch["word/footer1.xml"]

    restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert batch["word/footer1.xml"] == before
    assert _footer_types(batch) == _footer_types(source)


def test_restoring_a_footer_the_section_ALREADY_holds_changes_nothing():
    """Idempotence, which is what makes `carry` safe to leave on. A
    second run must not move a reference that is already right."""
    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    batch = _typed_footers({"1": "even", "2": "default", "3": "first"})
    before = batch["word/document.xml"]

    restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert batch["word/document.xml"] == before


# --- the survivors of 2026-09-14 ------------------------------------------
#
# The mutation sweep of `hygiene.py` left 127 real survivors, most with
# one cause. Every settings part above holds its children side by side
# and closes; every section shape restores ONE reference into ONE
# section; and the helpers under `_restore_section_references` were only
# ever asked the question their caller happened to need.

_TRACKED = {SETTINGS: _settings("<w:trackRevisions/>")}


@pytest.mark.parametrize("parts", [
    {SETTINGS: _settings("<w:trackRevisions/>")},
    {},
    {SETTINGS: b"<w:document/>"},
], ids=["already tracked", "no settings part", "no settings element"])
def test_keep_tracking_says_FALSE_when_it_put_nothing_back(parts):
    """"True when it had to put the element back." Each of these returns
    before writing, and a caller that logs the answer must not report a
    repair on a document it left alone."""
    from docxkit.hygiene import keep_tracking

    before = dict(parts)

    assert keep_tracking(parts, _TRACKED) is False
    assert parts == before


def test_the_element_follows_its_PREDECESSOR_across_whitespace():
    """Right after the last element that precedes it, not merely somewhere
    between that one and the first that follows. Word writes settings
    with no whitespace, where the two places are one offset; a part
    written by hand or by another tool is indented, and there the text
    says which bound the position came from.

    The zoom tag ends on an odd offset, where `+ 1` and `| 1` differ."""
    from docxkit.hygiene import keep_tracking

    zoom = '<w:zoom w:percent="100"/>'
    tab = '<w:defaultTabStop w:val="720"/>'
    xml = _settings("\n  ", zoom, "\n  ", tab, "\n")
    assert xml.index(b">", xml.index(b"<w:zoom")) % 2 == 1
    parts = {SETTINGS: xml}

    assert keep_tracking(parts, _TRACKED) is True
    assert parts[SETTINGS] == _settings(
        "\n  ", zoom, "<w:trackRevisions/>", "\n  ", tab, "\n")


def test_a_settings_part_with_NO_CLOSING_TAG_still_takes_it_inside():
    """`rfind` answers -1 when `</w:settings>` is missing, and the bound is
    then the end of the text rather than its last character. A part cut
    short is malformed, and the element still goes after its predecessor
    instead of one character before the end."""
    from docxkit.hygiene import keep_tracking

    xml = _settings('<w:zoom w:percent="100"/>').removesuffix(
        b"</w:settings>")
    parts = {SETTINGS: xml}

    assert keep_tracking(parts, _TRACKED) is True
    assert parts[SETTINGS] == xml + b"<w:trackRevisions/>"


def test_a_part_already_OUT_OF_SEQUENCE_takes_it_before_the_follower():
    """Not this function's to repair, and the follower wins, since
    inserting after a follower is the arrangement Word refuses. With the
    follower written first, the element goes in front of it, ahead of the
    predecessor that comes after."""
    from docxkit.hygiene import keep_tracking

    zoom = '<w:zoom w:percent="100"/>'
    tab = '<w:defaultTabStop w:val="720"/>'
    parts = {SETTINGS: _settings(tab, zoom)}

    assert keep_tracking(parts, _TRACKED) is True
    assert parts[SETTINGS] == _settings("<w:trackRevisions/>", tab, zoom)


def test_a_data_store_restored_WITH_ITS_OWN_RELS_still_gets_the_documents():
    """Every rels part in the source is walked in name order, and one that
    came back whole is passed over. `customXml/_rels/...` sorts before
    `word/_rels/...`, so passing it over must not end the walk before the
    document's relationships are wired."""
    source = _with_custom_xml()
    source["customXml/_rels/item1.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" '
        b'Target="itemProps1.xml"/></Relationships>')
    rebuilt = _with_custom_xml()
    strip_parts(rebuilt)

    back = restore_parts(rebuilt, source)

    assert "customXml/_rels/item1.xml.rels" in back
    rels = rebuilt["word/_rels/document.xml.rels"].decode("utf-8")
    assert 'Target="../customXml/item1.xml"' in rels


def test_a_footer_restored_into_a_package_with_NO_RELATIONSHIPS_is_refused():
    """With no document relationships part there is nothing to wire the
    footer through, so the restore refuses it by name, as it refuses any
    footer it cannot put on a page: a PackageError, not a KeyError from
    looking up an id that was never minted, and not a footer returned as
    restored with nothing pointing at it."""
    source = _with_footers()
    rebuilt = _with_footers(drop="word/footer3.xml")
    del rebuilt["word/_rels/document.xml.rels"]

    with pytest.raises(PackageError, match=r"word/footer3\.xml"):
        restore_parts(rebuilt, source, prefixes=("word/footer3.xml",))


_REF = '<w:footerReference w:type="default" r:id="rId5"/>'


def _sect(w: int, ref: bool) -> str:
    return f'<w:sectPr>{_REF if ref else ""}<w:pgSz w:w="{w}"/></w:sectPr>'


def _shared_footer(first: str, second: str) -> dict[str, bytes]:
    """Two sections, `first` and `second`, and footer2 for them to show."""
    parts = make_parts(para(run("front")) + first + para(run("back"))
                       + second)
    parts["word/footer2.xml"] = b"<w:ftr>page</w:ftr>"
    parts["[Content_Types].xml"] = (
        b'<Types><Override PartName="/word/footer2.xml" '
        b'ContentType="footer"/></Types>')
    parts["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId1" Target="styles.xml"/>'
        b'<Relationship Id="rId5" Target="footer2.xml"/></Relationships>')
    return parts


@pytest.mark.parametrize("first, repaired", [
    (_sect(1, True), _sect(1, True)),
    ("<w:sectPr/>", f"<w:sectPr>{_REF}</w:sectPr>"),
], ids=["first section kept it", "first section is empty"])
def test_a_footer_TWO_sections_share_goes_back_into_EACH_of_them(
        first, repaired):
    """One part in two sections, and Compare dropped the part and the
    second section's reference. The first section is dealt with first,
    already right and left alone or empty and opened up around the
    reference, and neither may end the walk before the second, which is
    the one that lost it."""
    source = _shared_footer(_sect(1, True), _sect(2, True))
    batch = _shared_footer(first, _sect(2, False))
    del batch["word/footer2.xml"]

    back = restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert back == ["word/footer2.xml"]
    assert batch["word/document.xml"] == _shared_footer(
        repaired, _sect(2, True))["word/document.xml"]


def test_the_re_typed_footer_is_RE_TYPED_in_place_whichever_name_sorts_first():
    """The re-typed footer is the one Compare KEPT, and it can sort before
    or after the one being restored: here footer2 holds the slot and
    footer1 comes back. Asserted on the whole document, because the stale
    reference is replaced by offsets, and a splice at the wrong offset
    still leaves the right references findable."""
    source = _typed_footers({"1": "default", "2": "even"})
    batch = _typed_footers({"2": "default"})
    before = batch["word/document.xml"].decode("utf-8")
    at = before.index("<w:sectPr")
    assert at & len("<w:sectPr>"), "an offset where `|` and `^` are not `+`"

    restore_parts(batch, source, prefixes=("word/footer1.xml",))

    assert batch["word/document.xml"].decode("utf-8") == before.replace(
        '<w:footerReference w:type="default" r:id="rId5"/>',
        '<w:footerReference w:type="even" r:id="rId5"/>'
        '<w:footerReference w:type="default" r:id="rId4"/>')


def test_a_reference_OUTSIDE_every_section_does_not_stop_the_one_inside():
    """A footer reference the source holds outside any `sectPr`, before a
    section or right after its closing tag, is malformed, and no section
    pairs with it, so it is passed over. The same footer's reference
    inside the section is still put back, and only that one."""
    from docxkit.hygiene import _restore_section_references

    src = ('<w:body><w:p/><w:footerReference w:type="even" r:id="rId4"/>'
           '<w:sectPr><w:footerReference w:type="default" r:id="rId4"/>'
           '<w:pgSz w:w="1"/></w:sectPr>'
           '<w:footerReference w:type="first" r:id="rId4"/></w:body>')
    parts = {"word/document.xml":
             b'<w:body><w:p/><w:sectPr><w:pgSz w:w="1"/></w:sectPr></w:body>'}
    source = {
        "word/document.xml": src.encode("utf-8"),
        "word/_rels/document.xml.rels": (
            b'<Relationships><Relationship Id="rId4" '
            b'Target="footer1.xml"/></Relationships>'),
    }

    _restore_section_references(parts, source, ["word/footer1.xml"],
                                {"word/footer1.xml": "rId9"})

    assert parts["word/document.xml"] == (
        b'<w:body><w:p/><w:sectPr>'
        b'<w:footerReference w:type="default" r:id="rId9"/>'
        b'<w:pgSz w:w="1"/></w:sectPr></w:body>')


def test_a_footer_the_source_does_not_RELATE_is_passed_over_for_the_next():
    """The source's document relationships may say nothing about a footer
    the restore wired. Nothing can be read about that one, and the footer
    after it is still put back."""
    from docxkit.hygiene import _restore_section_references

    src = ('<w:body><w:p/><w:sectPr>'
           '<w:footerReference w:type="default" r:id="rId5"/>'
           '<w:pgSz w:w="1"/></w:sectPr></w:body>')
    parts = {"word/document.xml":
             b'<w:body><w:p/><w:sectPr><w:pgSz w:w="1"/></w:sectPr></w:body>'}
    source = {
        "word/document.xml": src.encode("utf-8"),
        "word/_rels/document.xml.rels": (
            b'<Relationships><Relationship Id="rId5" '
            b'Target="footer2.xml"/></Relationships>'),
    }

    _restore_section_references(
        parts, source, ["word/footer1.xml", "word/footer2.xml"],
        {"word/footer1.xml": "rId8", "word/footer2.xml": "rId9"})

    assert parts["word/document.xml"] == (
        b'<w:body><w:p/><w:sectPr>'
        b'<w:footerReference w:type="default" r:id="rId9"/>'
        b'<w:pgSz w:w="1"/></w:sectPr></w:body>')


def test_references_maps_each_PART_to_the_rels_part_that_points_at_it():
    """What the orphan check asks of both packages: every rels part and
    nothing else, whatever order the package lists them in, a Target read
    relative to its rels part, and an external URL naming no part."""
    from docxkit.hygiene import _references

    parts = {
        "word/document.xml": b"<w:document/>",
        "word/_rels/document.xml.rels": (
            b'<Relationships><Relationship Id="rId1" Target="footer1.xml"/>'
            b'<Relationship Id="rId2" TargetMode="External" '
            b'Target="https://example.org/x.xml"/>'
            b'<Relationship Id="rId3" Target="../customXml/item1.xml"/>'
            b"</Relationships>"),
        "customXml/_rels/item1.xml.rels": (
            b'<Relationships><Relationship Id="rId1" '
            b'Target="itemProps1.xml"/></Relationships>'),
    }

    assert _references(parts) == {
        "word/footer1.xml": "word/_rels/document.xml.rels",
        "customXml/item1.xml": "word/_rels/document.xml.rels",
        "customXml/itemProps1.xml": "customXml/_rels/item1.xml.rels",
    }


@pytest.mark.parametrize("order", [("default", "even", "first"),
                                   ("first", "even", "default")])
def test_typed_ref_finds_the_reference_of_EXACTLY_the_type_asked(order):
    """Types compared for equality, in either order of the references: an
    ordering comparison answers with whichever reference it meets first.
    An untyped request is the schema's `default`."""
    from docxkit.hygiene import _typed_ref

    block = "".join(f'<w:footerReference w:type="{t}" r:id="rId{i}"/>'
                    for i, t in enumerate(order))
    for t in order:
        found = _typed_ref(block, "footer", f' w:type="{t}"')
        assert found is not None and f'w:type="{t}"' in found.group(0), t
    untyped = _typed_ref(block, "footer", "")
    assert untyped is not None and 'w:type="default"' in untyped.group(0)


def test_part_of_rid_matches_the_id_EXACTLY_not_the_first_that_sorts_after():
    """Ids are compared as text, and `rId9` sorts after `rId2`, so an
    ordering comparison that meets `rId9` first names footer9 for a
    reference to rId2."""
    from docxkit.hygiene import _part_of_rid

    parts = {"word/_rels/document.xml.rels": (
        b'<Relationships><Relationship Id="rId9" Target="footer9.xml"/>'
        b'<Relationship Id="rId2" Target="footer2.xml"/></Relationships>')}

    assert _part_of_rid(parts, '<w:footerReference r:id="rId2"/>') == \
        "word/footer2.xml"


@pytest.mark.parametrize("past", [0, 1])
def test_source_type_of_a_section_the_source_does_NOT_HAVE_is_empty(past):
    """Asked about a section index at or past the source's last, the
    answer is that the source does not place the part there, and not an
    IndexError. Its one caller never asks past the end; the function
    answers for itself anyway."""
    from docxkit.hygiene import _section_spans, _source_type

    src = ('<w:body><w:sectPr><w:footerReference w:type="even" '
           'r:id="rId4"/></w:sectPr></w:body>')
    rels = ('<Relationships><Relationship Id="rId4" Target="footer1.xml"/>'
            '</Relationships>')
    spans = _section_spans(src)

    assert _source_type(src, rels, spans, len(spans) + past,
                        kind="footer", part="word/footer1.xml") == ""
    assert _source_type(src, rels, spans, 0, kind="footer",
                        part="word/footer1.xml") == ' w:type="even"'


def test_an_UNCLOSED_sectPr_does_not_hide_the_EMPTY_one_after_it():
    """A `sectPr` with no closing tag anywhere after it is skipped, and an
    empty section after it is still found: one element skipped is not a
    reason to stop reading."""
    from docxkit.hygiene import _section_spans

    empty = '<w:sectPr w:rsidR="00B"/>'
    doc = f'<w:body><w:sectPr><w:pgSz w:w="1"/><w:p/>{empty}</w:body>'

    assert [doc[a:b] for a, b in _section_spans(doc)] == [empty]


def test_anchors_before_a_BOOKMARK_are_dropped_as_well():
    """A text part is written back when dropping the anchors CHANGED it,
    and that is inequality, not order. A comment range that opens right
    before a bookmark leaves text sorting BELOW the original, `<w:b` where
    `<w:c` was, and an ordering test takes that for no change and keeps
    the anchors of a comment that is gone."""
    from docxkit.hygiene import dedupe_comments

    mark = '<w:bookmarkStart w:id="0" w:name="T3"/><w:bookmarkEnd w:id="0"/>'
    second = _anchored(2, "b").replace('<w:commentRangeStart w:id="2"/>',
                                       '<w:commentRangeStart w:id="2"/>'
                                       + mark)
    parts = {
        "word/comments.xml": _comments_part(
            _comment(1, "M. Lokshin", "Same note."),
            _comment(2, "M. Lokshin", "Same note.")),
        "word/document.xml": _body(_anchored(1, "a") + second),
    }

    dedupe_comments(parts)

    doc = parts["word/document.xml"].decode("utf-8")
    assert 'w:id="2"' not in doc, doc
    assert mark in doc


def test_a_part_in_ANOTHER_ENCODING_listed_FIRST_does_not_end_either_walk():
    """The same store, now ahead of the document in both packages. It is
    skipped in the scan of the sources and in the repair of the package,
    and neither walk may stop there: the order of a package's parts is
    nobody's choice."""
    store = '<?xml version="1.0" encoding="UTF-16"?><x/>'.encode("utf-16")
    built = {"customXml/item1.xml": store, **_parts_with("a - b")}
    source = {"customXml/item1.xml": store, **_parts_with("a − b")}

    restored = restore_math_glyphs(built, source)

    assert restored == ["word/document.xml: 'a - b' -> 'a − b'"]
    assert built["customXml/item1.xml"] == store


def test_an_equation_LONGER_than_the_int_cache_is_still_repaired():
    """The lengths are compared as a belt for a mapping that is not one
    character for one, and they are ints: CPython keeps a single object
    only for those up to 256 through 3.14 and up to 1024 on 3.15 — where
    the 300 this held let `is not` pass, hence `PAST_THE_INT_CACHE` — so
    an identity test between two equal lengths of a long display
    equation says they differ, and the repair is declined."""
    tail = "b" * PAST_THE_INT_CACHE
    built = _runs("a", "-" + tail)

    restored = restore_math_glyphs(built, _runs("a", "−", tail))

    assert restored == [
        f"word/document.xml: equation 'a-{tail}' -> 'a−{tail}'"]


def test_EVERY_run_of_a_fused_equation_keeps_its_own_characters():
    """The walk lays the characters back run by run, and the run holding
    the fused glyph is not the only one it writes: each earlier run gets
    its own slice back. A slice taken from the wrong place empties those
    runs while the last still comes out right, which is all the tests
    above look at."""
    built = _runs("=", "λ", "1", "+ϱ")

    restore_math_glyphs(built, _runs("=", "λ", "1", "+", "𝜚"))

    assert built == _runs("=", "λ", "1", "+𝜚")


# --- the furniture half, read by its mutants (2026-12-21) ----------------
#
# Each test below states one thing a paper's build depends on and that no
# test above could tell from a different program: what the carry leaves
# alone, which way a rename may run, what the report line says and for
# which section.


def _related(parts: dict[str, bytes], rid: str, target: str) -> None:
    """One more relationship, written LAST in the document's rels."""
    rels = parts["word/_rels/document.xml.rels"].decode()
    parts["word/_rels/document.xml.rels"] = rels.replace(
        "</Relationships>",
        f'<Relationship Id="{rid}" Target="{target}"/></Relationships>'
        ).encode()


def test_a_footer_on_NO_page_before_the_carry_is_not_the_carry_s_to_remove():
    """The carry takes out the part a restored one DISPLACED, and nothing
    else. A footer the batch already held with a relationship and no
    section reference was on no page before the carry ran: it is the
    batch's own business, and a rescue that deletes it has done something
    nobody asked for."""
    source = _typed_footers({"1": "default", "2": "first"})
    batch = _typed_footers({"1": "default"})
    batch["word/footer7.xml"] = b"<w:ftr><w:p/></w:ftr>"
    _related(batch, "rId10", "footer7.xml")

    back = restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert back == ["word/footer2.xml"]
    assert batch["word/footer7.xml"] == b"<w:ftr><w:p/></w:ftr>"
    assert b'Target="footer7.xml"' in batch["word/_rels/document.xml.rels"]


def test_a_part_NOT_asked_for_gets_no_relationship_either():
    """Three footers in the source, one in the batch, and the carry is
    asked for footer2 alone. footer3 stays lost, which the parts gate
    says by name; a relationship to it copied across anyway would point
    at a part the package does not hold, and Word repairs that file."""
    source = _typed_footers({"1": "default", "2": "even", "3": "first"})
    batch = _typed_footers({"1": "default"})

    back = restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert back == ["word/footer2.xml"]
    rels = batch["word/_rels/document.xml.rels"].decode()
    assert re.findall(r'Target="(footer\d\.xml)"', rels) == [
        "footer1.xml", "footer2.xml"]


@pytest.mark.timeout(10)
def test_a_fallback_that_never_CLOSES_keeps_the_rest_of_the_footer():
    """A part cut off inside a text box's fallback is malformed, and the
    reading of it has to end: everything from the unclosed element on is
    kept as it stands and read like the rest. The element opens at the
    thirteenth character so that a reader which goes back to look for it
    again finds it at once, forever, and the timeout says so cheaply."""
    from docxkit.hygiene import _furniture_print
    cut = (b"<w:ftr><w:p/><mc:Fallback><w:pict><w:t>Draft</w:t></w:pict>"
           b"</w:ftr>")
    assert cut.index(b"<mc:Fallback>") == len("</mc:Fallback>") - 1

    assert _furniture_print(cut) == "Draft | | 1"


_NESTED_FALLBACKS = [
    # an EMPTY fallback inside the one being dropped opens nothing
    "<mc:Fallback><w:pict><mc:Fallback/><w:t>A</w:t></w:pict></mc:Fallback>",
    # and one with a body of its own is closed before the outer one is
    ("<mc:Fallback><w:pict><mc:AlternateContent><mc:Choice><w:t>A</w:t>"
     "</mc:Choice><mc:Fallback><w:t>A</w:t></mc:Fallback>"
     "</mc:AlternateContent><w:t>A</w:t></w:pict></mc:Fallback>"),
]


@pytest.mark.parametrize("pad", range(16))
@pytest.mark.parametrize("fallback", _NESTED_FALLBACKS,
                         ids=["empty inside", "full inside"])
def test_a_NESTED_fallback_drops_whole_wherever_the_part_PUTS_it(fallback,
                                                                 pad):
    """What a footer prints does not depend on how many characters stand
    before its text box. Sixteen offsets in a row, because the end of a
    fallback is an offset plus the length of its closing tag, and sums
    that go wrong go wrong at some offsets and not at others."""
    from docxkit.hygiene import _furniture_print
    box = (f"<w:ftr{' ' * pad}><w:p><w:r><mc:AlternateContent><mc:Choice>"
           "<w:drawing><w:t>A</w:t></w:drawing></mc:Choice>" + fallback
           + "</mc:AlternateContent></w:r></w:p>"
           "<w:p><w:r><w:t>Page</w:t></w:r></w:p>"
           "<w:p><w:r><mc:AlternateContent><mc:Choice><w:drawing>"
           "<w:t>B</w:t></w:drawing></mc:Choice><mc:Fallback><w:pict>"
           "<w:t>B</w:t></w:pict></mc:Fallback></mc:AlternateContent>"
           "</w:r></w:p></w:ftr>")

    assert _furniture_print(box.encode()) == "APageB | | 2"


def test_a_footer_carried_into_a_package_with_NO_DOCUMENT_is_refused():
    """Nothing can put the footer on a page there, so the carry refuses
    in its own words, as it does for any part it could not wire."""
    source = _typed_footers({"1": "default", "2": "first"})
    batch = _typed_footers({"1": "default"})
    del batch["word/document.xml"]

    with pytest.raises(PackageError, match="referenced by nothing"):
        restore_parts(batch, source, prefixes=("word/footer2.xml",))


def test_a_batch_with_a_section_MORE_than_its_source_still_takes_the_carry():
    """Sections pair by position, and the batch's last one pairs with
    nothing. The footer goes back into the section the source names, and
    the section past the source's end is read by nobody."""
    from docxkit.hygiene import furniture_pages

    says = {"1": "page", "2": "title"}
    source = _sections_footed([{"1": "default", "2": "first"}], says)
    batch = _sections_footed([{"1": "default"}, {"1": "default"}],
                             {"1": "page"})

    back = restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert back == ["word/footer2.xml"]
    assert _footer_types(batch) == {"footer1.xml": "default",
                                    "footer2.xml": "first"}
    assert furniture_pages(batch)[0] == furniture_pages(source)[0]


def test_a_rename_to_a_HIGHER_number_is_undone_like_one_to_a_lower():
    """Compare renumbers from 1, so the part it keeps usually sits under
    a LOWER name than the source's. A Word save renames the other way
    (LFP_Inflows, 2026-12-07: the page footer moved from footer1 to
    footer2). Which name sorts first is not what makes a rename one."""
    from docxkit.hygiene import furniture_changes

    source = _typed_footers({"1": "default", "2": "first"})
    batch = _typed_footers({"2": "default"})
    batch["word/footer2.xml"] = source["word/footer1.xml"]   # renamed UP

    back = restore_parts(batch, source, prefixes=("word/footer1.xml",))

    assert back == ["word/footer1.xml", "word/footer2.xml"]
    assert _footer_types(batch) == _footer_types(source)
    assert furniture_changes(batch, source) == []


def test_a_reference_that_SURVIVED_the_loss_of_its_part_is_not_rewritten():
    """The batch lost footer1 and kept its relationship and its section
    reference. The part goes back and the wiring is already right, so the
    document comes out byte for byte as it went in, with the reference
    where it was among the section's others."""
    source = _typed_footers({"1": "default", "2": "first"})
    batch = _typed_footers({"1": "default", "2": "first"})
    del batch["word/footer1.xml"]
    before = batch["word/document.xml"]

    back = restore_parts(batch, source, prefixes=("word/footer1.xml",))

    assert back == ["word/footer1.xml"]
    assert batch["word/document.xml"] == before


@pytest.mark.parametrize("side", ["batch", "source"])
def test_a_renamed_footer_with_RELATIONSHIPS_on_either_side_keeps_its_bytes(
        side):
    """A footer with a picture has a rels part of its own, and swapping
    the part's bytes without it leaves the rels describing another
    footer. So the rename is not undone when EITHER package gives that
    name relationships: one side is enough."""
    source, batch = _renamed_by_compare()
    own = {"batch": batch, "source": source}[side]
    own["word/_rels/footer1.xml.rels"] = b"<Relationships/>"
    kept = batch["word/footer1.xml"]

    restore_parts(batch, source,
                  prefixes=("word/footer2.xml", "word/footer3.xml"))

    assert batch["word/footer1.xml"] == kept


def test_a_footer_left_for_its_RELATIONSHIPS_does_not_end_the_section():
    """Two renamed footers in one section, and the first has a picture.
    It is left as it is; the second is still a rename and is still
    undone, so the name it held gets the source's bytes back."""
    says = {"1": "", "2": "page", "3": "title"}
    source = _typed_footers({"1": "even", "2": "default", "3": "first"})
    for n, said in says.items():
        source[f"word/footer{n}.xml"] = (
            f"<w:ftr>{para(run(said)) if said else '<w:p/>'}</w:ftr>"
            ).encode()
    batch = _typed_footers({"5": "default", "1": "first"})
    batch["word/footer5.xml"] = source["word/footer2.xml"]
    batch["word/footer1.xml"] = source["word/footer3.xml"]
    batch["word/_rels/footer5.xml.rels"] = b"<Relationships/>"

    restore_parts(batch, source,
                  prefixes=("word/footer2.xml", "word/footer3.xml"))

    assert batch["word/footer1.xml"] == source["word/footer1.xml"]
    types = _footer_types(batch)
    assert {n: types[n] for n in ("footer1.xml", "footer2.xml",
                                  "footer3.xml")} == _footer_types(source)


def test_a_renamed_footer_under_a_name_the_source_LACKS_just_loses_its_slot():
    """Compare's footer5 prints the source's footer2 and holds its slot.
    The source has no footer5, so there are no bytes to give the name
    back: the reference goes, the restored footer2 takes the slot."""
    source = _typed_footers({"2": "default", "3": "first"})
    batch = _typed_footers({"5": "default", "3": "first"})
    batch["word/footer5.xml"] = source["word/footer2.xml"]

    back = restore_parts(batch, source, prefixes=("word/footer2.xml",))

    assert back == ["word/footer2.xml"]
    assert _footer_types(batch).get("footer2.xml") == "default"
    assert "footer5.xml" not in _footer_types(batch)


def test_a_name_freed_in_THREE_sections_is_reported_restored_ONCE():
    """The rename is undone in every section that prints the part, and
    the name it frees comes back from the source once. The list a build
    prints is one line per part."""
    source = _sections_footed(
        [{"1": "even", "2": "default", "3": "first"}, {}, {}],
        {"1": "", "2": "page", "3": ""})
    batch = _sections_footed([{"1": "default"}] * 3, {"1": "page"})

    back = restore_parts(batch, source, prefixes=("word/footer",))

    assert back == ["word/footer1.xml", "word/footer2.xml",
                    "word/footer3.xml"]


# --- unrenumber_furniture ------------------------------------------------


@pytest.mark.parametrize("sections", [1, 3], ids=["lost", "gained"])
def test_no_name_is_given_back_when_the_SECTION_counts_differ(sections):
    """Sections pair by position, so with one gained or lost every
    pairing after it is a guess, in either direction: the answer is that
    nothing was renamed, and it is an answer, not an error."""
    from docxkit.hygiene import unrenumber_furniture
    source = _sections_footed([{"2": "default"}, {"2": "default"}],
                              {"2": "page"})
    batch = _sections_footed([{"1": "default"}] * sections, {"1": "page"})
    before = dict(batch)

    assert unrenumber_furniture(batch, source) == []
    assert batch == before


def test_a_batch_whose_names_are_the_source_s_has_NOTHING_to_rename():
    from docxkit.hygiene import unrenumber_furniture
    source, _ = _li7_sir2()
    batch = dict(source)

    assert unrenumber_furniture(batch, source) == []
    assert batch == source


def test_two_footers_that_SWAPPED_names_swap_back_as_one_permutation():
    """A Word save can hand the page footer the even footer's name and
    the even footer the page footer's. Each new name is taken, by the
    other one, and both are renamed together; and one of the two moves
    to a LOWER number, which is as much a rename as the other."""
    from docxkit.hygiene import _furniture_map, unrenumber_furniture
    source = _two_sections({"1": "default", "2": "even"}, {},
                           {"1": "page", "2": ""})
    batch = _two_sections({"2": "default", "1": "even"}, {},
                          {"2": "page", "1": ""})

    moves = unrenumber_furniture(batch, source)

    assert moves == ["word/footer1.xml -> word/footer2.xml",
                     "word/footer2.xml -> word/footer1.xml"]
    assert _furniture_map(batch) == _furniture_map(source)
    assert batch["word/footer1.xml"] == source["word/footer1.xml"]
    assert batch["word/footer2.xml"] == source["word/footer2.xml"]


def test_an_INHERITED_reference_Compare_wrote_out_does_not_stop_the_rename():
    """The source's second section states nothing and takes the first's
    footer; Compare writes that reference out. There the source has no
    part to pair with, which says nothing against the pairing the first
    section makes."""
    from docxkit.hygiene import unrenumber_furniture
    source = _sections_footed([{"2": "default"}, {}], {"2": "page"})
    batch = _sections_footed([{"1": "default"}, {"1": "default"}],
                             {"1": "page"})

    assert unrenumber_furniture(batch, source) == [
        "word/footer1.xml -> word/footer2.xml"]


def test_one_part_serving_slots_of_TWO_source_parts_keeps_its_name():
    """Compare's footer1 is the default footer and the first-page footer
    at once, where the source has footer2 and footer3 printing the same.
    There is no saying which of the two it is, so it is neither."""
    from docxkit.hygiene import unrenumber_furniture
    source = _two_sections({"2": "default", "3": "first"}, {},
                           {"2": "page", "3": "page"})
    batch = _two_sections({"1": "default"}, {}, {"1": "page"})
    doc = batch["word/document.xml"].decode()
    ref = '<w:footerReference w:type="default" r:id="rId4"/>'
    assert doc.count(ref) == 1
    batch["word/document.xml"] = doc.replace(
        ref, ref + ref.replace("default", "first")).encode()

    assert unrenumber_furniture(batch, source) == []
    assert "word/footer1.xml" in batch


def test_two_parts_that_would_take_the_SAME_name_both_keep_their_own():
    """The source prints footer3 in both sections; Compare has footer1 in
    the first and footer2 in the second, each printing the same. Renaming
    both to footer3 would leave one part where there were two."""
    from docxkit.hygiene import unrenumber_furniture
    source = _sections_footed([{"3": "default"}, {"3": "default"}],
                              {"3": "page"})
    batch = _sections_footed([{"1": "default"}, {"2": "default"}],
                             {"1": "page", "2": "page"})
    before = dict(batch)

    assert unrenumber_furniture(batch, source) == []
    assert batch == before


@pytest.mark.parametrize("said", ["draft", "stamp"])
def test_a_footer_that_prints_OTHERWISE_is_no_rename_whichever_SORTS_first(
        said):
    """What two footers print is compared for being the same. One word
    sorts before the source's "page" and one after."""
    from docxkit.hygiene import unrenumber_furniture
    source, batch = _li7_sir2()
    batch["word/footer3.xml"] = f"<w:ftr>{para(run(said))}</w:ftr>".encode()
    assert sorted(["page", "draft", "stamp"])[1] == "page"

    assert unrenumber_furniture(batch, source) == [
        "word/footer4.xml -> word/footer5.xml"]


def test_a_relationship_written_AFTER_the_footers_does_not_end_the_retarget():
    """The relationships are walked last to first, and the last one in a
    real package is as likely the settings as a footer. Every footer
    before it still has its Target moved to its new name."""
    from docxkit.hygiene import _furniture_map, unrenumber_furniture
    source, batch = _li7_sir2()
    _related(batch, "rId99", "settings.xml")

    unrenumber_furniture(batch, source)

    theirs = _furniture_map(source)
    theirs[0].pop(("footer", "even"))
    assert _furniture_map(batch) == theirs


@pytest.mark.parametrize("folder", ["/word/", "../word/../word/"])
def test_a_retargeted_relationship_keeps_the_FOLDER_its_Target_was_written_in(
        folder):
    """A Target may be absolute, or go the long way round, and both name
    the same part. The rename changes the file name at its end and leaves
    what stands before it; the second folder is longer than the file
    name, which a remainder taken for a difference gets wrong."""
    from docxkit.hygiene import _furniture_map, unrenumber_furniture
    source, batch = _li7_sir2()
    rels = batch["word/_rels/document.xml.rels"].decode()
    batch["word/_rels/document.xml.rels"] = rels.replace(
        'Target="footer', f'Target="{folder}footer').encode()
    assert len(folder) != len("footer1.xml")

    unrenumber_furniture(batch, source)

    rels = batch["word/_rels/document.xml.rels"].decode()
    assert re.findall(r'Target="([^"]*)footer(\d)\.xml"', rels) == [
        (folder, n) for n in "2345"]
    theirs = _furniture_map(source)
    theirs[0].pop(("footer", "even"))
    assert _furniture_map(batch) == theirs


# --- furniture_changes and renumbered_furniture --------------------------


@pytest.mark.parametrize("sections", [
    [{"1": "default"}, {"3": "default"}],
    [{"1": "default"}, {"2": "default"}, {"3": "default"}, {}],
], ids=["lost", "gained"])
def test_furniture_changes_is_silent_when_a_SECTION_was_gained_or_LOST(
        sections):
    """With a section more or a section fewer, every pairing after it
    compares two different sections, and each of these would report one:
    the lost section moves "three" under the source's "two", the gained
    one prints "three" where the source has no section at all. The
    structure gate reports the section; this one says nothing."""
    from docxkit.hygiene import furniture_changes
    says = {"1": "one", "2": "two", "3": "three"}
    source = _sections_footed(
        [{"1": "default"}, {"2": "default"}, {"3": "default"}], says)
    batch = _sections_footed(sections, says)

    assert furniture_changes(batch, source) == []


def test_furniture_changes_says_WHICH_section_and_WHICH_part_in_full():
    """The line is all an author has to find the footer by: the section
    counted from 1, the batch's part and what it prints, the source's
    part and what that prints, and "none" where the source has no such
    slot."""
    from docxkit.hygiene import furniture_changes
    maps = [{"1": "default"}, {"2": "default"}, {"3": "default"}]
    source = _sections_footed(maps, {"1": "one", "2": "two", "3": "three"})
    batch = _sections_footed(
        [*maps[:2], {"3": "default", "4": "first"}],
        {"1": "one", "2": "draft", "3": "three", "4": "title"})

    assert furniture_changes(batch, source) == [
        "section 2: default footer prints 'draft | | 0' (word/footer2.xml), "
        "the source's prints 'two | | 0' (word/footer2.xml)",
        "section 3: first footer prints 'title | | 0' (word/footer4.xml), "
        "the source's prints '| | 0' (none)",
    ]


def test_with_a_section_LOST_no_footer_pairs_either():
    """The other direction of the test above: the baseline's second
    section has nothing in the batch to pair with."""
    from docxkit.hygiene import renumbered_furniture

    source, _ = _li7_sir2()
    batch = _sections_footed([{"1": "default"}], {"1": "page"})

    assert renumbered_furniture(batch, source) == []


def test_furniture_slots_names_every_part_by_the_slots_it_FILLS():
    """The identity `compare` pairs headers and footers by: section from
    0, kind, type, with the slots a section inherits counted as its
    own."""
    from docxkit.hygiene import furniture_slots

    assert furniture_slots(_three_sections()) == {
        "word/footer1.xml": frozenset(
            (at, "footer", "default") for at in (0, 1, 2)),
        "word/footer2.xml": frozenset(
            (at, "footer", "first") for at in (0, 1, 2)),
        "word/footer3.xml": frozenset({(2, "footer", "even")}),
    }


def test_a_fragment_is_read_from_its_FIRST_character():
    """The carry has to stay safe on a fragment assembled in memory, and
    a fragment may open with the very element being read: its text, or
    the fallback to drop."""
    from docxkit.hygiene import _furniture_print

    assert _furniture_print(b"<w:t>Page</w:t>") == "Page | | 0"
    assert _furniture_print(
        b"<mc:Fallback><w:t>A</w:t></mc:Fallback><w:t>B</w:t>") == "B | | 0"


def test_comment_counts_leaves_out_the_note_with_NO_TEXT_whoever_wrote_it():
    """The count a build asks where a dropped copy came from. An empty
    comment is no note and is not counted, though it has an author; a
    note is counted though it has none."""
    from collections import Counter

    from docxkit.hygiene import _comment_counts

    parts = {"word/comments.xml": _comments_part(
        *(_comment(i, "M. Lokshin", "Same note.") for i in (1, 2, 3)),
        _comment(4, "M. Lokshin", ""),
        _comment(5, "", "Unsigned."))}

    assert _comment_counts(parts) == Counter(
        {("M. Lokshin", "Same note."): 3, ("", "Unsigned."): 1})


# --- the smaller halves, read by their mutants (2026-12-21) --------------


@pytest.mark.parametrize(("theirs", "said"), [
    ('<w:view w:val="masterPages"/>',
     'settings.xml: <w:view w:val="normal"/> -> '
     '<w:view w:val="masterPages"/>'),
    ("", 'settings.xml: <w:view w:val="normal"/> -> none (Print Layout)'),
], ids=["a view that sorts lower", "no view"])
def test_show_markup_SAYS_which_view_took_the_draft_view_s_place(theirs,
                                                                 said):
    """The clean copy's view replaces Compare's whenever the two differ,
    and `masterPages` sorts below `normal`: differing is not sorting
    higher. The line a build prints names the view that went in, or says
    that none did and what Word then shows."""
    from docxkit.hygiene import show_markup

    built = _view_settings('<w:view w:val="normal"/>')

    assert show_markup(built, _view_settings(theirs)) == [said]
    assert built["word/settings.xml"].decode() == _VIEW_SET.format(theirs)


def test_a_glyph_the_source_does_NOT_have_is_neither_removed_nor_declined():
    """The source spells the equation with an ASCII hyphen and the built
    document holds a true minus. The repair puts glyphs BACK: a source
    spelling with no glyph in it explains nothing and restores nothing,
    so the minus stays, and one plain spelling is not "the sources spell
    it several ways" either."""
    built = _parts_with("a − b")
    declined: list[str] = []

    restored = restore_math_glyphs(built, _parts_with("a - b"),
                                   declined=declined)

    assert restored == []
    assert built == _parts_with("a − b")
    assert declined == []


def test_a_PICTURE_listed_first_does_not_hide_the_equation_left_as_written():
    """The report of what was left walks every part, and a package lists
    its pictures wherever it likes. A part that is not XML is passed
    over, and the ambiguous equation in the document after it is still
    reported."""
    built = {"word/media/image1.png": b"PNG",
             **_runs("a", "- b", "- c")}
    declined: list[str] = []

    restore_math_glyphs(built, _runs("a", "− b", "- c"),
                        _runs("a", "- b", "− c"), declined=declined)

    assert declined == [
        "word/document.xml: equation 'a- b- c' left as written — the "
        "sources spell it 2 ways: 'a- b− c', 'a− b- c'"]


def _figure_package(shown: str) -> dict[str, bytes]:
    """A document whose relationships are a hyperlink and two pictures,
    drawing the picture `shown`; and a styles part, which has no
    relationships of its own, listed last."""
    rels = ('<Relationships xmlns="http://schemas.openxmlformats.org/'
            'package/2006/relationships">'
            '<Relationship Id="rId4" Type="hyperlink" '
            'Target="https://example.org/" TargetMode="External"/>'
            '<Relationship Id="rId5" Type="image" Target="media/image1.png"/>'
            '<Relationship Id="rId6" Type="image" Target="media/image2.png"/>'
            "</Relationships>")
    parts = make_parts(f"<w:p>{_drawing(shown)}</w:p>",
                       extra={"word/_rels/document.xml.rels": rels})
    parts.update({"word/media/image1.png": b"ONE",
                  "word/media/image2.png": b"TWO",
                  "word/styles.xml": b"<w:styles/>"})
    return parts


def test_prune_media_drops_the_picture_UNDRAWN_and_keeps_the_one_DRAWN():
    """One figure replaced by another. The old picture goes; the new one
    is what the change DREW, and "no longer drawn" does not run both
    ways. Nor does the walk that finds what is drawn stop early in a
    package as Word writes one: at a part with no relationships of its
    own (the styles), or at a relationship that names no part (a
    hyperlink, written before the pictures)."""
    from docxkit.hygiene import prune_media

    was, now = _figure_package("rId5"), _figure_package("rId6")

    assert prune_media(now, was=was) == ["word/media/image1.png"]
    assert now["word/media/image2.png"] == b"TWO"
    assert '"rId5"' not in now["word/_rels/document.xml.rels"].decode()


def test_prune_media_keeps_a_picture_STILL_drawn_in_that_package():
    """The same package on both sides: everything drawn before is drawn
    now, hyperlink and styles part or not, and nothing is removed."""
    from docxkit.hygiene import prune_media

    now = _figure_package("rId5")
    before = dict(now)

    assert prune_media(now, was=_figure_package("rId5")) == []
    assert now == before
