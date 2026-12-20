"""Recognising the anchors an earlier round wrote, and tearing out old ones.

`_own_bookmark` decides whether a bookmark already on an entry IS that
entry's, `_entry_names_from_document` reads the names back for the
second pass, and `unlink_by_anchor` removes a legacy scheme wholesale.
All three answer the same kind of question — is this marker mine? — and
all three were asserted only where the answer was yes.

The failures behind them are in their docstrings and none was loud. A
name not recognised is minted again, so a second run silently doubles
the scheme; a name recognised too eagerly points every link at another
work; a hoisted bookmark not found makes `link_rest` decline nine
mentions across six works, which the author noticed before any tool
did.
"""
from __future__ import annotations

from conftest import make_parts, para, run

from docxkit._xml import BOOKMARK_NAME_RE, internal_links, visible_text
from docxkit.citations import (
    link_all,
    link_rest,
    repair_plan,
    unlink_by_anchor,
)

ENTRY = "Kanbur, R. (2007). Poverty and distribution. Journal."


def _names(parts: dict[str, bytes]) -> list[str]:
    return BOOKMARK_NAME_RE.findall(
        parts["word/document.xml"].decode("utf-8"))


def _anchors(parts: dict[str, bytes]) -> list[str]:
    return [a for a, _ in internal_links(
        parts["word/document.xml"].decode("utf-8"))]


def _marked(name: str, text: str, bid: int = 9) -> str:
    """An entry paragraph already carrying a bookmark."""
    return (f'<w:p><w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            + run(text) + f'<w:bookmarkEnd w:id="{bid}"/></w:p>')


# ------------------------------------------- is this bookmark mine? ------

def test_running_link_all_TWICE_changes_nothing():
    """Idempotence is the property `_own_bookmark` exists for. Fail to
    recognise the name written last round and the pass mints a second
    one — `Kanbur2007_2` beside `Kanbur2007`, both marking the same
    entry, and every link written afterwards pointing at whichever Word
    finds first.
    """
    parts = make_parts(
        para(run("A point (Kanbur 2007)."))
        + para(run("References")) + para(run(ENTRY)))
    link_all(parts)
    once = parts["word/document.xml"]

    report = link_all(parts)

    assert parts["word/document.xml"] == once, report.format()
    assert not report.backlinked, report.format()
    assert sorted(_names(parts)) == ["Kanbur2007", "Kanbur2007txt"]


def test_a_bookmark_from_ANOTHER_YEAR_is_not_taken_as_this_entry_s():
    """Both the surname and the year have to match. A stray `Kanbur2005`
    left on the paragraph by an earlier scheme is a different work, and
    reusing it points every "(Kanbur 2007)" at that one instead —
    reported as a success while it happens.
    """
    parts = make_parts(
        para(run("A point (Kanbur 2007)."))
        + para(run("References")) + _marked("Kanbur2005", ENTRY))

    link_all(parts)

    assert "Kanbur2007" in _anchors(parts), _anchors(parts)
    assert "Kanbur2005" not in _anchors(parts), "the stray anchor was reused"


def test_a_TXT_bookmark_on_the_entry_is_not_taken_as_the_entry_s_own():
    """`Kanbur2007txt` is the IN-TEXT end of the pair. Reusing it as the
    entry's own name collapses the two ends into one, and the back-link
    then points at itself."""
    parts = make_parts(
        para(run("A point (Kanbur 2007)."))
        + para(run("References")) + _marked("Kanbur2007txt", ENTRY))

    link_all(parts)

    entry_anchors = [a for a in _anchors(parts) if not a.endswith("txt")]
    assert entry_anchors and all(a != "Kanbur2007txt" for a in entry_anchors)


def test_a_NON_matching_bookmark_first_does_not_stop_the_scan():
    """Word leaves several markers on a paragraph — a heading anchor, a
    comment range, the entry's own. The scan reads them all, so the
    entry's own is found wherever in the list it sits.
    """
    marked = ('<w:p><w:bookmarkStart w:id="8" w:name="_Toc12345"/>'
              '<w:bookmarkStart w:id="9" w:name="Kanbur2007"/>'
              + run(ENTRY)
              + '<w:bookmarkEnd w:id="9"/><w:bookmarkEnd w:id="8"/></w:p>')
    parts = make_parts(
        para(run("A point (Kanbur 2007)."))
        + para(run("References")) + marked)

    link_all(parts)

    assert "Kanbur2007" in _anchors(parts), _anchors(parts)
    assert "Kanbur2007_2" not in _names(parts), "the entry was renamed"


# ------------------------------ the bookmark Word HOISTED out of the entry --

def test_a_bookmark_hoisted_ABOVE_the_entry_is_still_the_entry_s_name():
    """Parental Style, 2026-08-11. Word moves a collapsed bookmark out
    of the paragraph it marks on save, so a settled manuscript keeps
    `…</w:p><w:bookmarkStart/><w:bookmarkEnd/><w:p …>`. Reading the
    paragraph alone found nothing, and `link_rest` then declined every
    later mention of those works with "entry has no bookmark" — nine
    mentions across six works, quietly.
    """
    hoisted = ('<w:bookmarkStart w:id="9" w:name="Kanbur2007"/>'
               '<w:bookmarkEnd w:id="9"/>' + para(run(ENTRY)))
    parts = make_parts(
        para(run("First (Kanbur 2007) here."))
        + para(run("A sentence between."))
        + para(run("Again (Kanbur 2007) there."))
        + para(run("References")) + hoisted)

    report = link_rest(parts)

    assert not any("no bookmark" in note for note in report.skipped), \
        report.format()
    assert report.linked, report.format()


def test_the_gap_read_for_an_entry_is_ITS_OWN_and_not_the_one_before():
    """The window is the gap between the previous paragraph and this
    one. Widening it by a paragraph reaches into the previous entry's
    gap, and a stale marker left there by an earlier scheme is then
    read as this entry's name — which points every later mention at a
    bookmark that is not on the entry at all.
    """
    from docxkit._cite_build import _entry_names_from_document
    from docxkit._xml import PARA_RE, visible_text
    from docxkit.citations import references

    stale = ('<w:bookmarkStart w:id="7" w:name="Kanbur2007"/>'
             '<w:bookmarkEnd w:id="7"/>')
    own = ('<w:bookmarkStart w:id="9" w:name="Kanbur2007_2"/>'
           '<w:bookmarkEnd w:id="9"/>')
    parts = make_parts(
        para(run("First (Kanbur 2007) here."))
        + para(run("A sentence between."))
        + para(run("Another sentence."))
        + stale
        + para(run("References"))
        + own + para(run(ENTRY)))
    doc = parts["word/document.xml"].decode("utf-8")
    paras = list(PARA_RE.finditer(doc))
    entries = references([visible_text(m.group(0)) for m in paras],
                         heading=("References",))

    names = _entry_names_from_document(doc, entries, paras)

    assert names == {"kanbur_2007": "Kanbur2007_2"}, names


# ------------------------------------------- tearing out a legacy scheme --

def _field_link(anchor: str, label: str) -> str:
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l '
            f'"{anchor}" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            '<w:r><w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
            f"<w:t>{label}</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def test_only_the_MATCHING_field_link_is_unwrapped():
    """The non-matching one comes FIRST, so a scan that stopped at it
    would leave the legacy link in place — and a legacy link on an entry
    silently vetoes `link_all`'s back-link."""
    xml = ("<w:p>" + _field_link("Table3txt", "Table 3")
           + run(" and ") + _field_link("id.abc123", "Kanbur (2007)")
           + "</w:p>")

    out, links, marks = unlink_by_anchor(xml, r"^id\.")

    assert (links, marks) == (1, 0)
    assert "Table3txt" in out, "the clean scheme's link was unwrapped too"
    assert "id.abc123" not in out
    assert "<w:t>Kanbur (2007)</w:t>" in out, "the words went with it"


def test_TWO_matching_field_links_are_both_unwrapped():
    xml = ("<w:p>" + _field_link("id.aaa", "First")
           + run(" and ") + _field_link("id.bbb", "Second") + "</w:p>")

    out, links, _ = unlink_by_anchor(xml, r"^id\.")

    assert links == 2
    assert "fldChar" not in out and "instrText" not in out


def test_a_NON_matching_ghost_link_is_left_exactly_as_it_was():
    """A self-closing `<w:hyperlink/>` is pure junk and gets dropped
    when its anchor matches — but one that does not match has to come
    back UNTOUCHED, element and all. Returning the anchor instead of the
    element replaces markup with a bare word, which reads as prose and
    is invisible to a text diff of the paragraph's visible text.
    """
    xml = ('<w:p><w:hyperlink w:anchor="Table3txt"/>'
           + run("Table 3 sets it out.") + "</w:p>")

    out, links, marks = unlink_by_anchor(xml, r"^id\.")

    assert (links, marks) == (0, 0)
    assert out == xml


def test_a_MATCHING_ghost_link_is_dropped():
    xml = ('<w:p><w:hyperlink w:anchor="id.abc123"/>'
           + run("Table 3 sets it out.") + "</w:p>")

    out, links, _ = unlink_by_anchor(xml, r"^id\.")

    assert links == 1
    assert "<w:hyperlink" not in out
    assert "<w:t>Table 3 sets it out.</w:t>" in out


def test_only_the_MATCHING_bookmarks_are_dropped_and_BOTH_their_ends():
    """A bookmark is a pair, and leaving the end behind is what makes a
    document unopenable. The non-matching pair comes first, so a scan
    that stopped at it would drop nothing at all.
    """
    xml = ('<w:p><w:bookmarkStart w:id="1" w:name="_Toc999"/>'
           '<w:bookmarkStart w:id="2" w:name="id.abc123"/>'
           + run("Kanbur, R. (2007).")
           + '<w:bookmarkEnd w:id="2"/><w:bookmarkEnd w:id="1"/></w:p>')

    out, _, marks = unlink_by_anchor(xml, r"^id\.")

    assert marks == 1
    assert 'w:name="id.abc123"' not in out
    assert 'w:id="2"' not in out, "the bookmarkEnd was left behind"
    assert 'w:name="_Toc999"' in out and 'w:bookmarkEnd w:id="1"' in out


def _marker(kind: str) -> str:
    return f'<w:r><w:fldChar w:fldCharType="{kind}"/></w:r>'


def _instr(text: str) -> str:
    return (f'<w:r><w:instrText xml:space="preserve"> {text} '
            "</w:instrText></w:r>")


def _markers(xml: str) -> dict[str, int]:
    return {kind: xml.count(f'w:fldCharType="{kind}"')
            for kind in ("begin", "separate", "end")}


def test_a_field_NESTED_in_the_links_label_survives_the_unlink():
    """A linked caption number is a SEQ field inside the HYPERLINK
    field's result. The walk paired each `begin` with the FIRST `end`
    after it — the SEQ's — so the link was cut short there: the SEQ lost
    its instruction and its markers, the number became static text, and
    the HYPERLINK's own `end` was left behind with no `begin`."""
    seq = (_marker("begin") + _instr("SEQ Table \\* ARABIC")
           + _marker("separate") + run("1") + _marker("end"))
    xml = ("<w:p>" + _marker("begin") + _instr('HYPERLINK \\l "id.abc"')
           + _marker("separate") + run("Table ") + seq + _marker("end")
           + run(": Caption") + "</w:p>")

    out, links, _ = unlink_by_anchor(xml, r"^id\.")

    assert links == 1
    assert out == "<w:p>" + run("Table ") + seq + run(": Caption") + "</w:p>"
    assert _markers(out) == {"begin": 1, "separate": 1, "end": 1}


def test_a_matching_link_INSIDE_another_fields_result_is_unwrapped_alone():
    """…and the other way round: the legacy link is the INNER field. Its
    own four scaffolding runs go and the field around it keeps all of
    its own."""
    xml = ("<w:p>" + _marker("begin") + _instr("REF Table1 \\h")
           + _marker("separate") + run("see ")
           + _field_link("id.abc", "Kanbur (2007)") + _marker("end")
           + "</w:p>")

    out, links, _ = unlink_by_anchor(xml, r"^id\.")

    assert links == 1
    assert _markers(out) == {"begin": 1, "separate": 1, "end": 1}
    assert "REF Table1" in out and "id.abc" not in out
    assert "<w:t>Kanbur (2007)</w:t>" in out


def test_a_matching_link_NESTED_in_a_matching_link_goes_too():
    """Both are the legacy scheme's, one inside the other's label: one
    pass cannot rewrite overlapping spans, so the inner is taken on the
    next, and nothing of either is left."""
    xml = ("<w:p>" + _marker("begin") + _instr('HYPERLINK \\l "id.outer"')
           + _marker("separate") + run("As ")
           + _field_link("id.inner", "Kanbur (2007)") + _marker("end")
           + run(" shows.") + "</w:p>")

    out, links, _ = unlink_by_anchor(xml, r"^id\.")

    assert links == 2
    assert "fldChar" not in out and "instrText" not in out
    assert visible_text(out) == "As Kanbur (2007) shows."


# One mutant in the bookmark sweep is EQUIVALENT and left alive:
# `xml.replace(bm.group(0), "", 1)` -> `..., 2)`. The text being replaced
# carries the bookmark's own `w:id`, so it occurs once and a larger count
# has nothing to find.


def test_a_TRUNCATED_bookmark_is_still_the_entry_s_own():
    """`km.group(1)`, the ALPHA part of a key-shaped name, against the
    whole name. An institution's entry mints a truncated marker —
    `_NAME_BUDGET` is 37 characters and "Agency on Statistics under the
    President of the Republic" is not — so the name a later run finds on
    such an entry is a PREFIX of its surname rather than the whole of
    it, which is what the prefix-either-way test above it is for.

    Compared whole, "kanb2007" neither starts with "kanbur" nor is
    started by it: the entry reads as unmarked and the run mints a
    second bookmark beside the first. Two markers on one entry, and
    every link written in an earlier round points at whichever one Word
    finds first."""
    parts = make_parts(para(run("Poverty fell (Kanbur 2007)."))
                       + para(run("References"))
                       + _marked("Kanb2007", ENTRY))

    report = link_all(parts)

    assert set(_names(parts)) == {"Kanb2007", "Kanb2007txt"}, _names(parts)
    assert report.linked == ["Kanb2007 @ ¶1"], report.linked


# --- the repair plan reads both note stores too (2026-08-20) -------------


def _with_endnote(body: str, note_body: str) -> dict[str, bytes]:
    from conftest import notes

    parts = make_parts(body)
    parts["word/endnotes.xml"] = notes(
        "endnotes", f'<w:endnote w:id="2">{note_body}</w:endnote>'
    ).encode("utf-8")
    return parts


def test_a_work_cited_in_an_ENDNOTE_is_not_debris():
    """`repair_plan` proposes DELETING a bookmark when three things
    hold: the key is not in the document's citations, no `<name>txt`
    partner exists, and the entry is not live. It read the body and
    footnotes for the first two, so for a paper whose journal takes
    endnotes the first was true by construction — every marker for a
    work cited only there read as debris.

    A proposal to delete an anchor the apparatus is using is the worst
    line this report can print: it is mechanical, it looks specific,
    and the repair is a one-liner a person will run."""
    parts = _with_endnote(
        para(run("The trend is clear."))
        + para('<w:bookmarkStart w:id="5" w:name="Smith2020"/>'
               + run("A paragraph the marker was hoisted into.")
               + '<w:bookmarkEnd w:id="5"/>')
        + para(run("References"))
        + para(run("Jones, A. (2020). Another work. Journal.")),
        para(run("As Smith (2020) says, the gradient is steeper.")))

    plan = repair_plan(parts)

    assert "delete_bookmark" not in plan, plan
    # ORPHAN REF and REF WITHOUT CITE became one finding (2026-08-21);
    # what this test is about is that the marker is not called debris.
    assert "REF WITHOUT CITE: 'Smith2020'" in plan


def test_the_plan_says_WHICH_note_store_a_finding_is_in():
    """"(en)" and "(fn)" are what a person does the repair from: an
    anchor reported as "fn" that lives in endnotes.xml sends them into
    a part that does not hold it. The label comes from the audit, which
    reads both stores as of the same day this did.

    `repair_plan` folds the notes' bookmarks and anchors into its own
    sets as well. Those two lines cannot be witnessed through the
    output — the audit's note reading gets there first, so a broken
    link or an orphan that they would rescue is never reported as one —
    and they are kept so this function's sets say the same thing the
    audit's do. A survivor list will show them; they are equivalent
    while the audit reads what it reads."""
    parts = _with_endnote(
        para(run("The trend is clear.")) + para(run("References"))
        + para(run("Kanbur, R. (2007). Poverty. Journal.")),
        para('<w:bookmarkStart w:id="1" w:name="Smith2020txt"/>'
             + run("Smith (2020) says so.")
             + '<w:bookmarkEnd w:id="1"/>'))

    plan = repair_plan(parts)

    assert "'Smith2020txt' (en)" in plan, plan


# `_cite_repair.py` measured 2.0 % (4/198) on 2026-08-20, and all four
# are equivalent:
#
# * `len(spans) > 1` in `wrap_link_in_bookmark`, written `!= 1`. The
#   `if not spans: raise` above it means one is the floor.
# * `which == "only"` there, as `>=` and as `is`. The two values are
#   "only" and "first" — "first" sorts before "only" — and the default
#   in the signature is the same literal object the comparison names.
# * `s, e, body = spans[0]` in `remove_outer_field`, written `spans[-1]`,
#   under a guard that has already raised for anything but one span.


# --- the whole sweep of 2026-09-15 ------------------------------------


def test_a_bookmark_from_a_LATER_year_is_not_taken_as_this_entry_s_either():
    """The year has to MATCH, and the test above only ever offered an
    earlier one. `Kanbur2005` sorts before 2007, so a comparison that
    refused only the years below this one refused it as well;
    `Kanbur2009` sorts after, and that comparison adopts it — every
    "(Kanbur 2007)" then points at a marker for a different work, and
    the report calls it linked.
    """
    parts = make_parts(
        para(run("A point (Kanbur 2007)."))
        + para(run("References")) + _marked("Kanbur2009", ENTRY))

    link_all(parts)

    assert "Kanbur2007" in _anchors(parts), _anchors(parts)
    assert "Kanbur2009" not in _anchors(parts), "the stray anchor was reused"


def test_a_TRUNCATED_own_bookmark_is_found_BEHIND_one_that_is_not_key_shaped():
    """The two readers of an entry's markers do not agree, which is why
    the first must read to the end before handing over. The key-shaped
    one takes a PREFIX of the surname — `Kanb2007`, what a long name is
    cut to — and the foreign-scheme one wants a whole WORD of it. Stop
    the first at the `_Toc` anchor Word left on the paragraph and every
    name goes to the second, which refuses `Kanb2007`: the entry reads
    as unmarked and gets `Kanbur2007` beside its own marker.

    Truncated on purpose. Under `Kanbur2007` the two readers agree, and
    stopping early cannot be seen.
    """
    marked = ('<w:p><w:bookmarkStart w:id="8" w:name="_Toc12345"/>'
              '<w:bookmarkEnd w:id="8"/>'
              '<w:bookmarkStart w:id="9" w:name="Kanb2007"/>'
              '<w:bookmarkEnd w:id="9"/>' + run(ENTRY) + "</w:p>")
    parts = make_parts(para(run("Poverty fell (Kanbur 2007)."))
                       + para(run("References")) + marked)

    report = link_all(parts)

    assert sorted(_names(parts)) == ["Kanb2007", "Kanb2007txt", "_Toc12345"]
    assert report.linked == ["Kanb2007 @ ¶1"], report.linked


# --- a bookmark a LINK already targets is the entry's own (BACKLOG S2,
# 2026-09-26). Misconceptions keys the World Nuclear Association as
# `WNA2023`, and kept `WorldBank2024` after correcting the entry's year to
# 2026; neither NAME spells its work, so `link_all(only=...)` minted
# `WorldNuclearAssociation2023` and `WorldBank2026` beside them, and the
# audit reported both as REF WITHOUT CITE.

WNA = "World Nuclear Association (2023). Fukushima Daiichi accident. WNA."
WB = "World Bank (2026). World Development Indicators. World Bank."
WHO = "World Health Organization (2025). Radiation and health. WHO."


def _cited(anchor: str, label: str) -> str:
    return (f'<w:hyperlink w:anchor="{anchor}">' + run(label)
            + "</w:hyperlink>")


def _keyed_paper() -> dict[str, bytes]:
    return make_parts(
        para(run("As reported ("), _cited("WNA2023", "WNA 2023"),
             run("; "), _cited("WorldBank2024", "World Bank 2026"),
             run("; World Health Organization 2025)."))
        + para(run("References"))
        + _marked("WorldBank2024", WB, 11)
        + _marked("WNA2023", WNA, 12)
        + para(run(WHO)))


def test_a_TARGETED_head_bookmark_is_reused_whatever_its_name():
    parts = _keyed_paper()

    report = link_all(parts, only={"World Bank", "World Nuclear Association",
                                   "World Health Organization"})

    names = _names(parts)
    assert "WorldNuclearAssociation2023" not in names, report.format()
    assert "WorldBank2026" not in names, report.format()
    assert names.count("WNA2023") == names.count("WorldBank2024") == 1
    assert report.marked == ["WorldHealthOrganization2025"], report.format()


def test_what_link_all_WROTE_is_in_its_report():
    parts = _keyed_paper()

    report = link_all(parts)

    written = "entry bookmarks written: WorldHealthOrganization2025"
    assert written in report.format()


def test_a_bookmark_spanning_the_WHOLE_list_is_no_entry_s_own():
    """Targeted, but it opens before the first entry and closes after the
    last: it marks the list, and adopting it would send every citation of
    the first work to the list as a whole."""
    parts = make_parts(
        para(run("See the list ("), _cited("RefList", "references"),
             run(") and (World Health Organization 2025)."))
        + para(run("References"))
        + '<w:bookmarkStart w:id="20" w:name="RefList"/>'
        + para(run(WHO)) + para(run(WB))
        + '<w:bookmarkEnd w:id="20"/>')

    link_all(parts)

    assert "WorldHealthOrganization2025" in _names(parts)


def test_an_UNTARGETED_stray_is_still_not_adopted():
    """The name rules stand where no link speaks: `Kanbur2005` on a 2007
    entry, targeted by nothing, is still some other work's."""
    parts = make_parts(
        para(run("A point (Kanbur 2007)."))
        + para(run("References")) + _marked("Kanbur2005", ENTRY))

    report = link_all(parts)

    assert "Kanbur2007" in _names(parts)
    assert report.marked == ["Kanbur2007"]
