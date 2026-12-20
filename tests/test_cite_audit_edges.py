"""`_cite_audit`'s edges: the survivors of the 2026-09-12 fresh sweep.

199 mutants survived a three-file harness. Most sat in rules judged by a
THRESHOLD or a PLACE, the majority a back-link finding waits for or the
paragraph or gap a bookmark is filed under, and no fixture had put a number
on the boundary. The rest were loop exits nobody reached twice, guards
nobody tripped, and message excerpts nobody quoted.
"""
from __future__ import annotations

import pytest

from docxkit._cite_audit import (
    _audit_findings,
    _doubled_links,
    _Finding,
    _foreign_owner,
    _name_runs,
    _no_backlink,
    _off_link,
    _reached,
    _span_findings,
    balanced_span,
    unbalanced_span,
)
from docxkit._cite_grammar import Reference
from docxkit._xml import PARA_RE


def _where(i: int) -> str:
    return {-1: "body", -2: "fn", -3: "en"}.get(i) or f"¶{i + 1}"


# --- _no_backlink: the majority it waits for --------------------------------


def _home(n: int, linked: int) -> tuple[dict[str, int],
                                        dict[str, list[tuple[int, str]]]]:
    """`n` entries at paragraphs 300 and up; the first `linked` link home
    from their own paragraph. The indices are rebuilt through `int(str())`,
    so an identity test cannot pass where equality does."""
    ref_marks = {f"K{j:02d}2001": 300 + j for j in range(n)}
    links = {f"{key}txt": [(int(str(at)), "Back")]
             for j, (key, at) in enumerate(ref_marks.items()) if j < linked}
    return ref_marks, links


@pytest.mark.parametrize(("n", "linked", "report"), [
    (4, 3, True),       # at the floor of three
    (4, 2, False),      # one below it
    (9, 5, True),       # at (9 + 1) // 2
    (9, 4, False),      # one below
    (9, 6, True),       # above it
    (10, 5, True),      # (10 + 1) // 2 is 5, where a true half is 5.5
])
def test_REF_WITHOUT_BACKLINK_waits_for_the_lists_own_majority(
        n, linked, report):
    ref_marks, links = _home(n, linked)

    found = _no_backlink(ref_marks, links, _where, skip=lambda k: False)

    assert [f.subject for f in found] == (
        sorted(ref_marks)[linked:] if report else [])


def test_a_back_link_counts_only_from_the_ENTRYS_OWN_paragraph():
    """Links to `K032001txt` from paragraphs 290 and 310 are somebody's
    prose, not the entry at 303 linking home."""
    ref_marks, links = _home(4, 3)
    links["K032001txt"] = [(290, "x"), (310, "y")]

    found = _no_backlink(ref_marks, links, _where, skip=lambda k: False)

    assert [f.subject for f in found] == ["K032001"]


# --- _reached: the PLACE a bookmark is filed under ---------------------------


def _bm(name: str, bid: int) -> str:
    return (f'<w:bookmarkStart w:id="{bid}" w:name="{name}"/>'
            f'<w:bookmarkEnd w:id="{bid}"/>')


def test_reach_is_shared_within_one_PLACE_and_never_across_places():
    """V before the first paragraph and X in the next gap stand alone. Y
    shares a paragraph, and Z a gap, with a linked `_Ref`, so only those
    are reached, however paragraph and gap keys are spelled. After W's
    paragraph comes a gap whose linked `_Ref4` starts a step past the
    paragraph's end: W is reached only if it is filed under that gap."""
    doc = ("<w:body>" + _bm("V", 1)
           + "<w:p>" + _bm("_Ref1", 2) + "<w:r><w:t>one</w:t></w:r></w:p>"
           + _bm("X", 3)
           + "<w:p>" + _bm("Y", 4) + _bm("_Ref2", 5)
           + "<w:r><w:t>two</w:t></w:r></w:p>"
           + _bm("Z", 6) + _bm("_Ref3", 7)
           + "<w:p>" + _bm("W", 8) + "<w:r><w:t>three</w:t></w:r></w:p>"
           + '<w:bookmarkEnd w:id="99"/>' + _bm("_Ref4", 9)
           + "</w:body>")
    paras = list(PARA_RE.finditer(doc))
    links = {"_Ref1": [(0, "a")], "_Ref2": [(1, "b")], "_Ref3": [(2, "c")],
             "_Ref4": [(2, "d")]}

    assert (_reached(doc, paras, links)
            == {"_Ref1", "Y", "_Ref2", "Z", "_Ref3", "_Ref4"})


# --- the bracket rules -------------------------------------------------------


def test_unbalanced_span_reads_the_WHOLE_label_before_it_answers():
    assert unbalanced_span("((x)") == "("


@pytest.mark.parametrize(("text", "at", "end", "want"), [
    ("see ((x) today", 4, 8, "(x)"),            # an extra "(" at the start
    ("a (a))b ok", 2, 7, None),                 # a ")" it cannot place
    ("(a))b) tail", 0, 5, None),                # ...with a ")" after it too
    ("Modigliani (1986x", 0, 16, None),         # nothing to extend over
    ("xModigliani (1986) says", 1, 17, "Modigliani (1986)"),   # an odd end
])
def test_balanced_span_on_the_shapes_it_can_and_cannot_repair(
        text, at, end, want):
    assert balanced_span(text, at, end) == want


# --- _off_link: a marker meeting its link at an edge -------------------------


@pytest.mark.parametrize(("text", "marker", "label", "how"), [
    ("Adams (2001); Brown (2002) wrote", (12, 26), (0, 12),
     "runs 14 characters past its link, over '; Brown (2002)'"),
    ("As argued by Adams (2001)", (0, 13), (13, 25),
     "starts 13 characters early, over 'As argued by '"),
    ("Earlier words here. Then Adams (2001).", (5, 5), (25, 37),
     "sits 20 characters before its link"),
])
def test_off_link_reads_a_marker_that_meets_its_link_at_an_EDGE(
        text, marker, label, how):
    assert _off_link(text, *marker, *label) == how


def test_off_link_quotes_40_characters_of_what_the_marker_covers():
    before, after = "a" * 50, "b" * 50
    text = before + "Adams (2001)" + after

    assert (_off_link(text, 0, 62, 50, 62)
            == f"starts 50 characters early, over {before[:40]!r}")
    assert (_off_link(text, 50, 112, 50, 62)
            == f"runs 50 characters past its link, over {after[:40]!r}")


# --- small readers -----------------------------------------------------------


def test_doubled_links_tolerates_a_field_or_link_CLOSED_from_elsewhere():
    """A field begun in the paragraph before ends in this one, and a stray
    `</w:hyperlink>` can outlive its opening. Nothing is open to close,
    and a scan past the bottom of the stack raised."""
    assert _doubled_links(
        '<w:p><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>') == []
    assert _doubled_links("<w:p></w:hyperlink></w:p>") == []


@pytest.mark.parametrize("pieces", [
    [' HYPERLINK \\l "Finsel2023" '],
    [" HYPER", 'LINK \\l "Finsel2023" '],        # the keyword cut
    [' HYPERLINK \\l "F', 'insel2023" '],        # the name cut
    [" HYPERLINK ", "\\l ", '"Finsel', '2023"', " \\h "],
])
def test_doubled_links_reads_an_instruction_Word_SPLIT_across_runs(pieces):
    """The outer field's target was read from ONE `w:instrText`. Word
    splits an instruction wherever it likes, and with the keyword cut
    the nesting was not seen at all, while with the name cut the pair
    was reported under a target of `HYPERLINK \\l "F`."""
    xml = ('<w:p><w:r><w:fldChar w:fldCharType="begin"/></w:r>'
           + "".join(f'<w:r><w:instrText xml:space="preserve">{s}'
                     "</w:instrText></w:r>" for s in pieces)
           + '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
           + '<w:r><w:t>Finsel et al. 2023; </w:t></w:r>'
           + '<w:hyperlink w:anchor="Wohrmann2018"><w:r><w:t>W</w:t></w:r>'
           + "</w:hyperlink>"
           + '<w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>')

    assert _doubled_links(xml) == [("Finsel2023", "Wohrmann2018")]


def test_doubled_links_gives_each_NESTED_field_its_own_instruction():
    """Two fields open, and the inner one's pieces are not the outer's."""
    def begin(*pieces: str) -> str:
        return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                + "".join(f"<w:r><w:instrText>{s}</w:instrText></w:r>"
                          for s in pieces)
                + '<w:r><w:fldChar w:fldCharType="separate"/></w:r>')

    end = '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
    xml = ("<w:p>" + begin(" HYPER", 'LINK \\l "Outer2020" ')
           + begin(" HYPERLINK \\l ", '"Inner2019" ') + end + end + "</w:p>")

    assert _doubled_links(xml) == [("Outer2020", "Inner2019")]


def test_name_runs_start_AFRESH_after_the_year():
    assert "worldbank" in _name_runs("ref_2020_world_bank")


def test_foreign_owner_is_NOBODY_when_two_entries_answer():
    entries = [Reference(text="Smith, A. (2020).", surname="Smith",
                         year="2020", index=5),
               Reference(text="Jones, B. (2020).", surname="Jones",
                         year="2020", index=6)]

    assert _foreign_owner("ref_smith_jones_2020", entries) is None


def _ref(surname: str, year: str, index: int) -> Reference:
    return Reference(text=f"{surname}, A. ({year}). T.", surname=surname,
                     year=year, index=index)


@pytest.mark.parametrize(("name", "surname"), [
    ("Muhlbach2020", "Mühlbach"),        # the accent folded, as minted
    ("Aczl1966", "Aczél"),               # …and dropped, as minted before
    ("Ivanov2021", "Иванов"),            # transliterated
    ("Linden2015", "Van der Linden"),    # the usual key habit, no particle
    ("VanderLinden2015", "Van der Linden"),
    ("ref_muhlbach_2020", "Mühlbach"),   # a paper's own scheme
    ("ref_linden_2015", "Van der Linden"),
])
def test_the_audit_reads_a_marker_under_the_names_the_BUILDER_mints(
        name, surname):
    """`link_all` builds a bookmark from the surname's STEMS — accents
    folded, Cyrillic transliterated, leading particles optional — and
    recognises its own marker by them on the next run. The audit read
    the same name against the surname with only its punctuation
    removed, so `Muhlbach2020` on "Mühlbach, N. (2020)" had no owner:
    the work was not known to be linked and MISPLACED MARKER could not
    see the entry at all."""
    from docxkit._cite_audit import _marker_owner

    entries = [_ref(surname, name[-4:], 7), _ref("Smith", name[-4:], 8)]

    owner = _marker_owner(name, entries)

    assert owner is entries[0]


def test_a_LATER_mention_of_an_accented_surname_is_not_UNLINKED():
    """What the missing owner cost: the possessive form of a linked work
    is a later mention when the surname is "Smith" and was an UNLINKED
    finding when it is "Mühlbach" — the Parental Style false positive of
    2026-08-10, back for every surname the builder has to fold."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links, link_all

    lead = para(run("An opening paragraph long enough to be read as the "
                    "paper's prose and not as part of its title block, "
                    "which the audit skips."))
    parts = make_parts(
        lead
        + para(run("First (Mühlbach and Jäckle 2020), (Иванов 2021) and "
                   "(Smith and Jones 2020)."))
        + para(run("Later, Mühlbach and Jäckle's (2020) result, Иванов et "
                   "al. (2021) and Smith and Jones's (2020) result."))
        + para(run("References"))
        + para(run("Mühlbach, N. and A. Jäckle. (2020). T. J."))
        + para(run("Smith, A. and B. Jones. (2020). T. J."))
        + para(run("Иванов, И. (2021). Название. Журнал.")))
    link_all(parts)

    issues, stats = audit_links(parts)

    assert issues == []
    assert (stats["unlinked"], stats["later_unlinked"]) == (0, 3)


_PROSE_LEAD = ("An opening paragraph long enough to be read as the paper's "
               "prose and not as part of its title block, which the audit "
               "skips.")


def test_a_LATER_mention_by_ACRONYM_is_a_later_mention_of_that_work():
    """The builder resolves "(WHO 2015)" to "World Health Organization"
    by its initials and "(HPB 2023)" by the acronym the entry names; the
    audit asked for the citation's literal key, `who_2015`, among the
    entries' own. So under the default convention — the first mention
    linked, later ones plain — the later acronym was UNLINKED and the
    later "Smith (2019)" beside it was not, and `citations` exited
    non-zero on a paper `link_all` had just finished."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links, link_all

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("The World Health Organization (2015) says so, the "
                   "Health Promotion Board (2023) too, and Smith (2019) "
                   "agrees."))
        + para(run("Later (WHO 2015), (HPB 2023) and Smith (2019) again."))
        + para(run("References"))
        + para(run("Health Promotion Board (HPB). (2023). Report. "
                   "Singapore."))
        + para(run("Smith, A. (2019). T. J."))
        + para(run("World Health Organization. (2015). Report. Geneva.")))
    link_all(parts)

    issues, stats = audit_links(parts)

    assert issues == []
    assert (stats["unlinked"], stats["later_unlinked"]) == (0, 3)


def test_an_acronym_of_a_work_NOT_linked_is_still_UNLINKED():
    """The other direction: resolving the acronym must not clear a
    mention of a work nothing links to."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links, link_all

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("Smith (2019) agrees."))
        + para(run("References"))
        + para(run("Smith, A. (2019). T. J."))
        + para(run("World Health Organization. (2015). Report. Geneva.")))
    link_all(parts)
    doc = parts["word/document.xml"].decode("utf-8")
    assert doc.count(" agrees.") == 1
    parts["word/document.xml"] = doc.replace(
        " agrees.", " agrees with (WHO 2015).").encode("utf-8")

    issues, _ = audit_links(parts)

    assert [i for i in issues if i.startswith("UNLINKED")] == [
        'UNLINKED: "WHO 2015" (¶2) — looks like a citation but is not '
        "hyperlinked"], issues


def test_a_citation_in_a_field_that_is_NOT_a_link_is_not_a_linked_one():
    """"Masked" was read as "linked", and the mask covers EVERY field —
    rightly, for the passes that ask where a link may be written. A
    reference manager keeps each citation in a field of its own, so a
    manuscript with live Zotero fields and not one hyperlink was audited
    as "2 of 2 mentions linked, 0 unlinked"."""
    from conftest import field, make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("As "), field("ADDIN ZOTERO_ITEM CSL_CITATION {}",
                                 "Kanbur (2007)"),
               run(" argues, and "), field("ADDIN EN.CITE", "(Lee 2011)"),
               run(" agrees."))
        + para(run("References"))
        + para(run("Kanbur, R. (2007). T. J."))
        + para(run("Lee, A. (2011). T. J.")))

    issues, stats = audit_links(parts)

    assert (stats["mentions"], stats["mentions_linked"],
            stats["unlinked"]) == (2, 0, 2)
    assert [i[:26] for i in issues if i.startswith("UNLINKED")] == [
        'UNLINKED: "Kanbur (2007)" ', 'UNLINKED: "Lee 2011" (¶2) ']


@pytest.mark.parametrize("instr", [
    'TOC \\o "1-3" \\u',                 # a TOC line with no \h
    "REF _Ref123456", "PAGEREF _Toc42", "STYLEREF 1", "QUOTE",
    "ADDIN ZOTERO_BIBL CSL_BIBLIOGRAPHY",    # a manager's LIST, not a cite
    "ADDIN SOMETHING.ELSE",
])
def test_a_citation_in_any_OTHER_field_is_left_to_the_field(instr):
    """Only a reference manager's citation is a mention the author can
    do something about. A citation in the result of a TOC, a REF or a
    PAGEREF is text the field copies from somewhere else: no pass will
    wire it and no edit there survives an update, so reporting it
    UNLINKED was a finding nothing could clear (re-check, 2026-12-20)."""
    from conftest import field, make_parts, para, run

    from docxkit.citations import audit_links, link_all

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("First, Kanbur (2007) argues."))
        + para(field(instr, "2.1 What Kanbur (2007) found\t7"))
        + para(run("References"))
        + para(run("Kanbur, R. (2007). T. J.")))
    link_all(parts)

    issues, stats = audit_links(parts, later_mentions=True)

    assert issues == []
    assert (stats["unlinked"], stats["later_unlinked"]) == (0, 0)


@pytest.mark.parametrize("instr", [
    'ADDIN ZOTERO_ITEM CSL_CITATION {"citationID":"x"}',
    'ADDIN CSL_CITATION {"citationItems":[]}',
    "ADDIN EN.CITE &lt;EndNote&gt;&lt;Cite/&gt;&lt;/EndNote&gt;",
    "ADDIN Mendeley Citation{0a1b}",
    "addin zotero_item",
])
def test_the_finding_for_a_MANAGED_citation_says_what_clears_it(instr):
    """…and for the one kind that IS reported, the line names the cause
    and the remedy: `link_all` leaves the field alone, so "is not
    hyperlinked" on its own sent the author to a pass that will skip the
    mention every time."""
    from conftest import field, make_parts, para, run

    from docxkit.citations import audit_links, link_all

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("As "), field(instr, "Kanbur (2007)"), run(" argues."))
        + para(run("Then Lee (2011) in plain text, and "),
               field(instr, "(Lee 2011)"), run(" again."))
        + para(run("References"))
        + para(run("Kanbur, R. (2007). T. J."))
        + para(run("Lee, A. (2011). T. J.")))
    link_all(parts)

    issues, stats = audit_links(parts, later_mentions=True)

    (unlinked,) = [i for i in issues if i.startswith("UNLINKED")]
    (later,) = [i for i in issues if i.startswith("LATER-MENTION")]
    for said, cite in ((unlinked, "Kanbur (2007)"), (later, "Lee 2011")):
        assert f'"{cite}"' in said
        assert "inside a reference-manager field" in said
        assert "until the field is converted to text" in said
    assert "link_all" in unlinked and "link_rest" in later
    assert (stats["unlinked"], stats["later_unlinked"]) == (1, 1)


def test_a_PLAIN_unlinked_citation_is_reported_as_it_always_was():
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD)) + para(run("As Kanbur (2007) argues."))
        + para(run("References")) + para(run("Kanbur, R. (2007). T. J.")))

    (said,) = audit_links(parts)[0]

    assert said == ('UNLINKED: "Kanbur (2007)" (¶2) — looks like a '
                    "citation but is not hyperlinked")


def test_a_citation_in_a_HYPERLINK_field_is_still_a_linked_one():
    """The other direction, in the three shapes the instruction takes:
    whole, split across runs the way Word splits it, and nested inside
    the reference manager's own field."""
    from conftest import field, make_parts, para, run

    from docxkit.citations import audit_links

    split = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             '<w:r><w:instrText xml:space="preserve"> HYPER</w:instrText>'
             '</w:r><w:r><w:instrText xml:space="preserve">LINK \\l "Lee2011"'
             ' </w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             + run("(Lee 2011)")
             + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    nested = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
              '<w:r><w:instrText> ADDIN ZOTERO_ITEM </w:instrText></w:r>'
              '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
              + field('HYPERLINK \\l "Sen1985"', "Sen (1985)")
              + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("As "), field('HYPERLINK \\l "Kanbur2007"',
                                 "Kanbur (2007)"),
               run(" argues, "), split, run(" agrees and "), nested,
               run(" too."))
        + para(run("References"))
        + para(run("Kanbur, R. (2007). T. J."))
        + para(run("Lee, A. (2011). T. J."))
        + para(run("Sen, A. (1985). T. J.")))

    _, stats = audit_links(parts)

    assert (stats["mentions"], stats["mentions_linked"],
            stats["unlinked"]) == (3, 3, 0)


def test_the_BUILDERS_mask_still_covers_every_field():
    """`link_all`, `link_rest` and `crossrefs` ask the mask where a link
    may be WRITTEN, and the result of a TOC, a REF or a reference
    manager's field is not such a place: the field's next update
    replaces it. That answer does not move."""
    from conftest import field, para, run

    from docxkit.citations import masked_visible_text

    p = para(run("As "), field("ADDIN ZOTERO_ITEM", "Kanbur (2007)"),
             run(" and "), field('HYPERLINK \\l "x"', "Lee"))

    assert masked_visible_text(p) == (
        "As " + "\x00" * 13 + " and " + "\x00" * 3)
    assert masked_visible_text(p, links_only=True) == (
        "As Kanbur (2007) and " + "\x00" * 3)


def test_a_surname_that_STARTS_with_Eq_is_not_an_equation():
    """Every bookmark beginning "Eq" was filed as an equation's and
    taken out of the reference marks, so `link_all`'s own pair for
    "Equinor. (2020)" came back as MISSING REF for `Equinor2020txt` and
    CITE WITHOUT REF for `Equinor2020`, under "2 equation bookmarks"."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links, link_all

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("Equinor (2020) reports and Smith (2019) agrees."))
        + para(run("References"))
        + para(run("Equinor. (2020). Energy Perspectives. Stavanger."))
        + para(run("Smith, A. (2019). T. J.")))
    link_all(parts)

    issues, stats = audit_links(parts)

    assert issues == []
    assert (stats["ref_bookmarks"], stats["cite_bookmarks"],
            stats["eq_bookmarks"]) == (2, 2, 0)


@pytest.mark.parametrize(("name", "equation"), [
    ("Eq1", True), ("Eq12", True), ("Eq_3", True), ("EqA1", True),
    ("Eq3txt", True), ("Equation7", True), ("Eq2020", True), ("Eq", True),
    # an entry of the list owns these
    ("Equinor2020", False), ("Equinor2020txt", False),
    ("Equifax2019a_2", False),
    ("Smith2019", False), ("_Eq1", False),
    # no entry owns these, whatever they look like: equations, as they
    # were before anybody asked
    ("EqSolow1956", True), ("EqA2020", True), ("Eqn2020", True),
    ("Eqn12", True), ("Eq.A2020", True), ("Eq_Solow1956", True),
    ("Eqs2021a", True), ("Equilibrium1954", True), ("Equation2020", True),
    ("EquationOfMotion1905", True), ("Equatorial2021", True),
    ("Equinor2019", True),       # the entry's name, not its year
    ("Equ2020", True),           # its first letters only: a truncation
    ("Equinox2020", True),
])
def test_an_EQUATION_mark_is_Eq_unless_an_ENTRY_owns_the_name(
        name, equation):
    """The spelling cannot say. `Equinor2020` is an entry's marker and
    `Equilibrium1954` an equation's, and both are "Eq", lower-case
    letters and a year; a rule on the letters called the second a
    STALE BOOKMARK, which it never was before the question was asked
    (second re-check, 2026-12-20). The LIST can: a name an entry owns
    is that entry's, and every other "Eq" name is an equation's."""
    from docxkit._cite_audit import _equation_mark

    entries = _parsed(
        "Equinor. (2020). Energy Perspectives. Stavanger.",
        "Equifax. (2019a). Report. Atlanta.",
        "Smith, A. (2019). T. J.")

    assert _equation_mark(name, entries) is equation
    assert _equation_mark(name, []) is name.startswith("Eq")


def test_no_Eq_bookmark_goes_STALE_for_looking_like_a_key():
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links, repair_plan

    names = ["Eqs2021a", "Equilibrium1954", "EquationOfMotion1905",
             "Equation2020", "EqSolow1956"]
    parts = make_parts(
        para(run(_PROSE_LEAD))
        + "".join(para(run("See "), _link(n, f"equation ({k})"), run("."))
                  for k, n in enumerate(names[:2]))
        + "".join(para(_mark(n, 300 + k, run(f"y = x^{k}")), run(f" ({k})"))
                  for k, n in enumerate(names))
        + para(run("As "), _mark("Smith2019txt", 3,
                                 _link("Smith2019", "Smith (2019)")),
               run(" shows."))
        + para(run("References"))
        + para(_mark("Smith2019", 5),
               _link("Smith2019txt", "Smith, A. (2019)"), run(". T. J.")))

    issues, stats = audit_links(parts)

    assert issues == []
    assert (stats["eq_bookmarks"], stats["ref_bookmarks"]) == (5, 1)
    assert "Eq" not in repair_plan(parts)


def test_an_equation_NAMED_FOR_A_PAPER_is_still_an_equation():
    """`EqSolow1956` on a displayed equation, linked from the text. Read
    as a citation key — "Eq" + letters + a year — it was a reference
    marker with no entry: STALE BOOKMARK, and `repair_plan` proposed
    deleting the bookmark a live cross-reference lands on (re-check,
    2026-12-20)."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links, repair_plan

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("Output follows "), _link("EqSolow1956", "equation (1)"),
               run(", as in "), _mark("Smith2020txt", 3,
                                      _link("Smith2020", "Smith (2020)")),
               run("."))
        + para(_mark("EqSolow1956", 40, run("Y = K^a (AL)^(1-a)")),
               run("   (1)"))
        + para(run("References"))
        + para(_mark("Smith2020", 5),
               _link("Smith2020txt", "Smith, J. (2020)"), run(". T. J.")))

    issues, stats = audit_links(parts)

    assert issues == []
    assert (stats["eq_bookmarks"], stats["ref_bookmarks"]) == (1, 1)
    assert "EqSolow1956" not in repair_plan(parts)


def _parsed(*texts: str) -> list[Reference]:
    from docxkit.citations import references
    entries = references(["References", *texts])
    assert len(entries) == len(texts), [e.text for e in entries]
    return entries


def test_a_marker_is_the_entrys_it_SITS_ON_when_that_entry_could_own_it():
    """`EC2020` is the European Commission's by its initials — a key the
    builder links by — and it is also the first two letters of
    "Eckstein". By the name alone it is either's: the surname prefix
    gave it to Eckstein when it sat on the Commission (review,
    2026-12-20), and the licence put first gave it to the Commission
    when it sat on Eckstein (re-check, the same day). WHERE it sits
    says which, and only a marker sitting on an entry that could not
    own it is looked up elsewhere."""
    from docxkit._cite_audit import _marker_owner

    eckstein, commission = entries = _parsed(
        "Eckstein, Z. (2020). T. J.",
        "European Commission. (2020). Report. Brussels.")

    assert _marker_owner("EC2020", entries, commission) is commission
    assert _marker_owner("EC2020txt", entries, commission) is commission
    assert _marker_owner("Ec2020", entries, eckstein) is eckstein
    # by the name alone, two entries could: nobody's
    assert _marker_owner("EC2020", entries) is None
    # one candidate across BOTH rules is an owner without a position…
    assert _marker_owner("Eck2020", entries) is eckstein
    assert _marker_owner("EC2020", [eckstein]) is eckstein
    assert _marker_owner("EC2020", [commission]) is commission
    # …and is the owner of a marker stranded on an entry that could not
    zebra, *_ = stranded = _parsed("Zebra, Q. (2020). T. J.",
                                   "Eckstein, Z. (2020). T. J.")
    assert _marker_owner("Eck2020", stranded, zebra) is stranded[1]


@pytest.mark.parametrize(("texts", "name", "on"), [
    # a truncated surname key beside an entry with those initials
    (["Acemoglu, D. (2019). Automation. JEP.",
      "American Council on Education. (2019). Report. Washington."],
     "Ace2019", 0),
    # initials on an entry of a lettered year, beside another W-B
    (["Wellcome Bioscience. (2025). T. London.",
      "World Bank (2025a). Report. Washington.",
      "World Bank (2025b). Other. Washington."], "WB2025", 1),
    # an accent-folded key, beside a two-word surname sharing the word
    (["Lopez Calva, L. (2020). T. J.", "López, H. (2020). T. J."],
     "Lopez2020", 1),
    # plain names beside a list entry read as one long name
    (["Eugene Fama and Michael Jensen (1983). Separation. JLE.",
      "Jensén, M. (1983). Organization theory. AR."], "Jensen1983", 1),
    (["Lindenberg, S. (2015). T. J.", "Van der Linden, S. (2015). T. J."],
     "Linden2015", 1),
])
def test_a_marker_AT_HOME_is_never_handed_to_another_entry(texts, name, on):
    from docxkit._cite_audit import _marker_owner

    entries = _parsed(*texts)

    assert _marker_owner(name, entries, entries[on]) is entries[on]


def test_a_CO_AUTHORS_name_licenses_no_marker():
    """An entry licenses the short forms of its FIRST author or of the
    institution it is filed under. "Eugene Fama and Michael Jensen
    (1983)" is read as one long name, every word run of which answers a
    citation — so "Jensen" licensed `Jensen1983`, and the marker on
    "Jensén, M. (1983)" was MISPLACED, "its entry is" Fama's."""
    from docxkit._cite_audit import _marker_owner

    fama, smith = entries = _parsed(
        "Eugene Fama and Michael Jensen (1983). Separation. JLE.",
        "Smith, J. (1983). T. J.")

    assert _marker_owner("Jensen1983", entries, smith) is None
    assert _marker_owner("Jensen1983", entries) is None
    assert _marker_owner("Fama1983", entries) is fama
    # an institution's own words still do, either side of its "and"
    (fao,) = _parsed("Food and Agriculture Organization. (2020). T. Rome.")
    assert _marker_owner("FAO2020", [fao]) is fao
    assert _marker_owner("Food2020", [fao]) is fao


@pytest.mark.parametrize(("texts", "name", "on", "cited"), [
    (["Acemoglu, D. (2019). Automation. JEP.",
      "American Council on Education. (2019). Report. Washington."],
     "Ace2019", 0, "Acemoglu (2019)"),
    (["Eckstein, Z. (2020). T. J.",
      "European Commission. (2020). T. Brussels."],
     "Ec2020", 0, "Eckstein (2020)"),
    (["Wellcome Bioscience. (2025). T. London.",
      "World Bank (2025a). Report. Washington.",
      "World Bank (2025b). Other. Washington."],
     "WB2025", 1, "World Bank (2025a)"),
    (["Eugene Fama and Michael Jensen (1983). Separation. JLE.",
      "Jensén, M. (1983). Organization theory. AR."],
     "Jensen1983", 1, "Jensén (1983)"),
])
def test_a_hand_named_marker_at_its_own_entry_is_not_MISPLACED(
        texts, name, on, cited):
    """…and the work it marks is the one the UNLINKED scan knows as
    linked: a later mention of it is a later mention."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("See "), _mark(f"{name}txt", 3, _link(name, "the work")),
               run(" here."))
        + para(run(f"And {cited} again."))
        + para(run("References"))
        + "".join(para((_mark(name, 50) if i == on else "") + run(t))
                  for i, t in enumerate(texts)))

    issues, stats = audit_links(parts)

    assert [i for i in issues if i.startswith(("MISPLACED", "UNLINKED"))
            ] == [], issues
    assert (stats["unlinked"], stats["later_unlinked"]) == (0, 1)


_STRANDED = [
    # the name is another entry's OWN key; the entry under it only
    # starts with the same letters, or holds them as a word
    (["Smith, J. (2020). T. J.", "Smithson, K. (2020). U. J."],
     "Smith2020", 1, 0, "Smithson (2020)"),
    (["Li, Y. (2020). T. J.", "Liu, X. (2020). U. J."],
     "Li2020", 1, 0, "Liu (2020)"),
    (["Adam Smith Institute. (2020). Report. London.",
      "Smith, J. (2020). T. J."],
     "Smith2020", 0, 1, "Adam Smith Institute (2020)"),
    (["World Bank. (2020). Report. Washington.",
      "World Bank Group. (2020). Other. Washington."],
     "WorldBank2020", 1, 0, "World Bank Group (2020)"),
]


@pytest.mark.parametrize(("texts", "name", "on", "owner", "cited"), _STRANDED)
def test_a_name_ONE_entry_owns_exactly_is_that_entrys_wherever_it_sits(
        texts, name, on, owner, cited):
    """"The entry it sits on wins if it could own the name" was too
    loose: `Smith2020` stranded on "Smithson, K. (2020)" could be
    Smithson's by prefix, so the stranding was accepted — no MISPLACED
    MARKER, and Smithson's plain citation cleared as a later mention of
    a linked work (second re-check, 2026-12-20). An entry that owns the
    name EXACTLY, by its own key or its whole name, comes before where
    the marker sits."""
    from docxkit._cite_audit import _marker_owner

    entries = _parsed(*texts)

    assert _marker_owner(name, entries, entries[on]) is entries[owner]
    assert _marker_owner(name, entries, entries[owner]) is entries[owner]
    assert _marker_owner(name, entries) is entries[owner]


@pytest.mark.parametrize(("texts", "name", "on", "owner", "cited"), _STRANDED)
def test_a_STRANDED_marker_is_MISPLACED_and_clears_nothing(
        texts, name, on, owner, cited):
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("See "), _mark(f"{name}txt", 3, _link(name, "the work")),
               run(" here."))
        + para(run(f"Later {cited} is cited plainly."))
        + para(run("References"))
        + "".join(para((_mark(name, 50) if i == on else "") + run(t))
                  for i, t in enumerate(texts)))

    issues, stats = audit_links(parts)

    assert [i[:28 + len(name)] for i in issues if i.startswith("MISPLACED")
            ] == [f"MISPLACED MARKER: '{name}' sits at"], issues
    assert [i for i in issues if i.startswith("UNLINKED")] == [
        f'UNLINKED: "{cited}" (¶3) — looks like a citation but is not '
        "hyperlinked"]
    assert (stats["unlinked"], stats["later_unlinked"]) == (1, 0)


def test_TWO_entries_owning_a_name_exactly_leave_it_to_where_it_sits():
    """Two Smiths of one year are both `Smith2020` by key. The one the
    marker sits on is its entry; with no place known it is nobody's."""
    from docxkit._cite_audit import _marker_owner

    a, j = entries = _parsed("Smith, A. (2020). T. J.",
                             "Smith, J. (2020). U. J.")

    assert _marker_owner("Smith2020", entries, a) is a
    assert _marker_owner("Smith2020_2", entries, j) is j
    assert _marker_owner("Smith2020", entries) is None


def test_an_ACRONYM_marker_is_not_MISPLACED_at_its_own_entry():
    """What the wrong owner printed, on a pair that was whole: MISPLACED
    MARKER for `EC2020` "but its entry is" Eckstein's paragraph — and
    Eckstein's own citation, linked nowhere, counted as a later mention
    of a linked work."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("The "),
               _mark("EC2020txt", 3,
                     _link("EC2020", "European Commission (2020)")),
               run(" and Eckstein (2020) agree."))
        + para(run("References"))
        + para(run("Eckstein, Z. (2020). T. J."))
        + para(_mark("EC2020", 5),
               _link("EC2020txt", "European Commission. (2020)"),
               run(". Report. Brussels.")))

    issues, stats = audit_links(parts)

    assert [i[:35] for i in issues] == [
        'UNLINKED: "Eckstein (2020)" (¶2) — '], issues
    assert (stats["unlinked"], stats["later_unlinked"]) == (1, 0)


_TRACKED = 'w:id="900" w:author="A" w:date="2026-01-01T00:00:00Z"'
_KANBUR_RUN = '<w:r><w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
_GONE = {
    "deleted": (f"<w:del {_TRACKED}>"
                '<w:hyperlink w:anchor="Kanbur2007">' + _KANBUR_RUN
                + "<w:delText>Kanbur (2007)</w:delText></w:r></w:hyperlink>"
                "</w:del>"),
    "moved away": (f"<w:moveFrom {_TRACKED}>"
                   '<w:hyperlink w:anchor="Kanbur2007">' + _KANBUR_RUN
                   + "<w:t>Kanbur (2007)</w:t></w:r></w:hyperlink>"
                   "</w:moveFrom>"),
    "moved away, as a field": None,     # built below: it needs `_field`
}


@pytest.mark.parametrize("how", sorted(_GONE))
def test_a_link_in_text_that_is_LEAVING_is_not_the_first_mention(how):
    """LATE MARKER asks whether the work is linked in a paragraph before
    the one holding its `<Key>txt`, and took the first link to the key
    wherever it stood — inside a tracked deletion too. The author
    deleted the earlier mention; the marker is on the first one LEFT,
    which is where it belongs, and the audit said it was late. The
    mention scan beside it already holds that a link inside deleted
    text is not a link."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links

    gone = _GONE[how] or (f"<w:moveFrom {_TRACKED}>"
                          + _field("Kanbur2007", "Kanbur (2007)")
                          + "</w:moveFrom>")
    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("Start. "), gone, run(" Middle."))
        + para(run("As "),
               _mark("Kanbur2007txt", 7,
                     _link("Kanbur2007", "Kanbur (2007)")),
               run(" shows."))
        + para(run("References"))
        + para(_mark("Kanbur2007", 8),
               _link("Kanbur2007txt", "Kanbur, R. (2007)"),
               run(". T. J.")))

    issues, _ = audit_links(parts)

    assert issues == []


def test_a_LIVE_earlier_link_is_still_a_LATE_MARKER():
    from conftest import ins, make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD))
        + para(run("Start. "), ins("new "),
               _link("Kanbur2007", "Kanbur (2007)"), run(" Middle."))
        + para(run("As "),
               _mark("Kanbur2007txt", 7,
                     _link("Kanbur2007", "Kanbur (2007)")),
               run(" shows."))
        + para(run("References"))
        + para(_mark("Kanbur2007", 8),
               _link("Kanbur2007txt", "Kanbur, R. (2007)"),
               run(". T. J.")))

    issues, _ = audit_links(parts)

    (late,) = issues
    assert late.startswith("LATE MARKER: 'Kanbur2007txt' sits at ¶3 but "
                           "'Kanbur2007' is linked first at ¶2"), late


# --- _span_findings ----------------------------------------------------------


def test_span_findings_reads_on_past_a_BROKEN_and_a_BALANCED_link():
    """Called without texts too, which is the default."""
    links = {"Aaa2001": [(0, "Aaa (2001")],
             "Bbb2002": [(1, "Bbb (2002)"), (2, "Bbb (2002")]}

    found = _span_findings(links, {"Bbb2002": 3}, _where)

    assert [f.subject for f in found] == ["Bbb2002"]


def test_span_findings_says_WHICH_WAY_off_a_label_it_can_find_once():
    trim = "see (Klimaviciute and Pestieau 2023) here"
    twice = "Modigliani (1986) and then Modigliani (1986 again"
    long = "Organisation for Economic Co-operation and Development (2019"
    links = {"Pes2023": [(0, "Pestieau 2023)")],
             "Mod1986": [(1, "Modigliani (1986")],
             "Oecd2019": [(2, long)]}
    texts = [trim, twice, "see " + long + " today"]
    marks = {"Pes2023": 9, "Mod1986": 9, "Oecd2019": 9}

    found = {f.subject: f for f in _span_findings(links, marks, _where,
                                                  texts)}

    assert "reached past its mention" in found["Pes2023"].message
    assert found["Pes2023"].extra == "Pestieau 2023"
    assert "reached past its mention" in found["Mod1986"].message
    assert found["Mod1986"].extra == ""
    assert f'"{long[:48]}"' in found["Oecd2019"].message


def test_the_TILES_of_a_narrative_year_list_are_not_unbalanced_spans():
    """"Sen (1985, 1992)" is two works, and the grammar cuts it at the
    comma on purpose — "Sen (1985" and "1992)" — because two links over
    the same words would be a DOUBLED LINK. `link_all` writes exactly
    that, and this audit then called both links damaged: two findings a
    paper could not clear, on the builder's own output."""
    from conftest import make_parts, note, notes, para, run

    from docxkit.citations import audit_links, link_all

    parts = make_parts(
        para(run("Sen (1985, 1992) argued this, and Rowe (1987, 1990, "
                 "1997) agreed."))
        + para(run("References"))
        + "".join(para(run(f"Rowe, J. ({y}). T. J."))
                  for y in (1987, 1990, 1997))
        + "".join(para(run(f"Sen, A. ({y}). T. J.")) for y in (1985, 1992)),
        footnotes=notes("footnotes",
                        note("See Deaton (2013, 2015) on this.")))
    link_all(parts)

    issues, _ = audit_links(parts)

    assert [i for i in issues if i.startswith("UNBALANCED")] == []


@pytest.mark.parametrize(("text", "label"), [
    ("As Sen (1985, 1992) argued", "Sen (1985"),
    ("As Sen (1985, 1992) argued", "1992)"),
    ("Rowe (1987, 1990, 1997) agreed", "Rowe (1987"),
    ("Rowe (1987, 1990, 1997) agreed", "1997)"),
    ("Sen (1985a,1985b) argued", "1985b)"),
])
def test_a_tile_is_known_by_the_YEAR_LIST_around_it(text, label):
    from docxkit._cite_grammar import year_list_tile

    assert year_list_tile(text, label)


@pytest.mark.parametrize(("text", "label"), [
    # the damage the finding exists for: nothing but ")" follows
    ("Modigliani (1986) and then", "Modigliani (1986"),
    ("see (Klimaviciute and Pestieau 2023) here", "Pestieau 2023)"),
    # a locator is not a second work
    ("Sen (1999, 45) wrote", "Sen (1999"),
    # the label must END at the year, and open nothing else
    ("Sen (1985, 1992) argued", "As (Sen (1985"),
    ("a list (1985, 1992) of years", "92)"),
    ("no such label here (1985, 1992)", "Sen (1985"),
])
def test_what_is_NOT_a_tile_is_still_reported(text, label):
    from docxkit._cite_grammar import year_list_tile

    assert not year_list_tile(text, label)


@pytest.mark.parametrize(("damaged", "anchor"), [
    # the closing half, damaged — and the same characters stand
    # elsewhere in the paragraph as the end of a real year list
    (lambda link, run: (run("As Sen (1985, 1992) shows; damaged: Sen ")
                        + link("Sen1992", "1992)") + run(" again.")),
     "Sen1992"),
    # the opening half, likewise
    (lambda link, run: (run("As ") + link("Sen1985", "Sen (1985")
                        + run(") shows; Sen (1985, 1992).")),
     "Sen1985"),
], ids=["closing", "opening"])
def test_a_tile_is_judged_WHERE_THE_LINK_IS_not_wherever_its_words_recur(
        damaged, anchor):
    """The label was looked up in the paragraph's text, and any place
    it stood as a tile excused it — so a damaged span passed when the
    same characters ended a real year list elsewhere in the paragraph
    (re-check, 2026-12-20). Only an occurrence that IS a link counts."""
    from conftest import make_parts, para, run

    from docxkit.citations import audit_links

    parts = make_parts(
        para(run(_PROSE_LEAD)) + para(damaged(_link, run))
        + para(run("References"))
        + para(_mark("Sen1985", 1), run("Sen, A. (1985). T. J."))
        + para(_mark("Sen1992", 2), run("Sen, A. (1992). T. J.")))

    found = [i for i in audit_links(parts)[0] if i.startswith("UNBALANCED")]

    assert len(found) == 1 and f"'{anchor}'" in found[0], found


@pytest.mark.parametrize(("tiled", "findings"), [(True, 0), (False, 1)])
def test_a_tile_in_a_FOOTNOTE_is_judged_where_its_link_is_too(
        tiled, findings):
    """A note store is read as one text, so the words that recur may be
    another note's. Two tiles that are links: nothing to report. One
    damaged link whose words end a PLAIN year list in the note before:
    reported."""
    from conftest import make_parts, notes, para, run

    from docxkit.citations import audit_links

    def first(label: str) -> str:
        return _link("Sen1992", label) if tiled else run(label)

    parts = make_parts(
        para(run(_PROSE_LEAD)) + para(run("Body."))
        + para(run("References"))
        + para(_mark("Sen1985", 1), run("Sen, A. (1985). T. J."))
        + para(_mark("Sen1992", 2), run("Sen, A. (1992). T. J.")))
    parts["word/footnotes.xml"] = notes(
        "footnotes",
        '<w:footnote w:id="2">'
        + para(run("As Sen (1985, "), first("1992)"), run(" shows."))
        + "</w:footnote>",
        '<w:footnote w:id="3">'
        + (para(run("Plain.")) if tiled else
           para(run("Damaged: Sen "), _link("Sen1992", "1992)"),
                run(" again.")))
        + "</w:footnote>").encode("utf-8")

    found = [i for i in audit_links(parts)[0] if i.startswith("UNBALANCED")]

    assert len(found) == findings, found


# --- the whole audit, where a rule reads the document ------------------------


def P(inner: str) -> str:
    return f"<w:p>{inner}</w:p>"


def R(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def _link(anchor: str, label: str) -> str:
    return (f'<w:hyperlink w:anchor="{anchor}"><w:r>'
            f'<w:t xml:space="preserve">{label}</w:t></w:r></w:hyperlink>')


def _mark(name: str, bid: int, inner: str = "") -> str:
    from docxkit.citations import bookmark
    return bookmark(name, bid, inner)


def _field(anchor: str, label: str) -> str:
    from docxkit.citations import hyperlink_field
    return hyperlink_field(anchor, label)


FILLER = "".join(P(R(f"Filler {i}.")) for i in range(5))


def _entry(key: str, bid: int, extra: str = "") -> str:
    """A reference entry wrapped in its own bookmark, `Adams2001`."""
    return P(_mark(key, bid, R(f"{key[:-4]}, A. ({key[-4:]}). A title."))
             + extra)


def _parts(body: str, *, footnotes: str = "",
           endnotes: str = "") -> dict[str, bytes]:
    parts = {"word/document.xml": ("<w:document><w:body>" + body
                                   + "</w:body></w:document>").encode()}
    if footnotes:
        parts["word/footnotes.xml"] = ('<w:footnotes><w:footnote w:id="1">'
                                       + footnotes
                                       + "</w:footnote></w:footnotes>"
                                       ).encode()
    if endnotes:
        parts["word/endnotes.xml"] = ('<w:endnotes><w:endnote w:id="1">'
                                      + endnotes
                                      + "</w:endnote></w:endnotes>").encode()
    return parts


def _audit(parts: dict[str, bytes]) -> tuple[list[_Finding], dict[str, int]]:
    return _audit_findings(parts)


def _kinds(parts: dict[str, bytes], kind: str) -> list[_Finding]:
    return [f for f in _audit(parts)[0] if f.kind == kind]


def test_REF_WITHOUT_BACKLINK_skips_the_UNCITED_and_counts_the_REACHED():
    """A to D are cited and A to C link home. D does not, though a linked
    `_Ref` beside its entry reaches it; E is cited by nobody. D is the
    finding, and E is left out, an entry with a reason for no link."""
    cites = "".join(P(R("see ") + _mark(f"{k}txt", 10 + n, _link(k, k)))
                    for n, k in enumerate(("Adams2001", "Brown2002",
                                           "Cole2003", "Dean2004")))
    body = (FILLER + cites + P(R("as ") + _link("_Ref7", "above"))
            + P(R("References"))
            + _entry("Adams2001", 20, _field("Adams2001txt", " back"))
            + _entry("Brown2002", 21, _field("Brown2002txt", " back"))
            + _entry("Cole2003", 22, _field("Cole2003txt", " back"))
            + _entry("Dean2004", 23, _mark("_Ref7", 30))
            + _entry("Evans2005", 24))

    found = _kinds(_parts(body), "REF WITHOUT BACKLINK")

    assert [f.subject for f in found] == ["Dean2004"]


# --- code review, 2026-09-13 -------------------------------------------------


def test_an_entry_whose_marker_Word_HOISTED_still_links_home():
    """Word moves a marker at a paragraph's head out to body level, where
    the audit files it at -1, and no link sits in paragraph -1: every such
    entry read as REF WITHOUT BACKLINK with its link home right there. The
    marker is the paragraph BELOW it, as `_reached` and MISPLACED MARKER
    already read it."""
    cites = "".join(P(R("see ") + _mark(f"{k}txt", 10 + n, _link(k, k)))
                    for n, k in enumerate(("Adams2001", "Brown2002",
                                           "Cole2003", "Dean2004")))
    hoisted = _mark("Dean2004", 23) + P(R("Dean, A. (2004). A title.")
                                        + _field("Dean2004txt", " back"))
    body = (FILLER + cites + P(R("References"))
            + _entry("Adams2001", 20, _field("Adams2001txt", " back"))
            + _entry("Brown2002", 21, _field("Brown2002txt", " back"))
            + _entry("Cole2003", 22, _field("Cole2003txt", " back"))
            + hoisted)

    assert _kinds(_parts(body), "REF WITHOUT BACKLINK") == []


def test_off_link_reads_what_a_marker_APART_from_its_link_covers():
    """One space from the link and over another citation: only the gap was
    read, and a space is no words."""
    text = "Jones (2019) Smith (2020) argue"

    assert (_off_link(text, 0, 12, 13, 25)
            == "covers 'Jones (2019)', 1 characters before its link")
    assert (_off_link(text, 26, 31, 13, 25)
            == "covers 'argue', 1 characters after its link")
    assert _off_link(text, 12, 12, 13, 25) is None, "empty, beside it"


def test_an_entry_REACHED_through_a_Word_anchor_is_not_an_orphan():
    body = (FILLER + P(R("see ") + _mark("Adams2001txt", 10,
                                         _link("Adams2001", "Adams")))
            + P(R("as ") + _link("_Ref9", "below"))
            + P(R("References"))
            + _entry("Adams2001", 20)
            + _entry("Brown2002", 21, _mark("_Ref9", 31)))

    assert _kinds(_parts(body), "ORPHAN REF") == []


def test_the_bookmark_findings_come_in_DOCUMENT_order_and_all_of_them():
    """`Zzz1999` names a year no entry carries and sits before the list;
    `Adams2001` is cited by its marker and linked by nothing. Sorted by
    name the orphan would come first, and stopping at the stale one would
    drop it."""
    body = (FILLER + P(R("see ") + _mark("Adams2001txt", 10, R("Adams")))
            + P(R("References")) + _mark("Zzz1999", 40)
            + _entry("Adams2001", 20))

    found = [(f.kind, f.subject) for f in _audit(_parts(body))[0]
             if f.kind in ("STALE BOOKMARK", "ORPHAN REF")]

    assert found == [("STALE BOOKMARK", "Zzz1999"),
                     ("ORPHAN REF", "Adams2001")]


def test_with_NO_reference_list_nothing_is_stale():
    body = FILLER + P(_mark("Adams2001", 20, R("Adams, A. (2001).")))

    assert _kinds(_parts(body), "STALE BOOKMARK") == []


def test_the_MENTION_counts_add_up_and_later_mentions_stay_QUIET():
    """Seven mentions: four linked, one later mention of a linked work, and
    two of works linked nowhere. 7 - 2 - 1 is 4, where + 2 gives 8."""
    keys = ("Adams2001", "Brown2002", "Cole2003", "Dean2004")
    body = (FILLER
            + "".join(P(R("Work pays (") + _link(k, f"{k[:-4]} {k[-4:]}")
                        + R(").")) for k in keys)
            + P(R("Again (Adams 2001).")) + P(R("Also (Evans 2005)."))
            + P(R("And (Fox 2006).")) + P(R("References"))
            + "".join(_entry(k, 20 + n) for n, k in enumerate(
                (*keys, "Evans2005", "Fox2006"))))

    findings, stats = _audit(_parts(body))

    assert (stats["mentions"], stats["unlinked"], stats["later_unlinked"],
            stats["mentions_linked"]) == (7, 2, 1, 4)
    assert not [f for f in findings if f.kind == "LATER-MENTION UNLINKED"]


def test_a_PLAIN_mention_after_a_linked_one_in_one_group_is_counted():
    body = (FILLER + P(R("(") + _link("Adams2001", "Adams 2001")
                       + R("; Evans 2005)."))
            + P(R("References"))
            + _entry("Adams2001", 20) + _entry("Evans2005", 21))

    assert _audit(_parts(body))[1]["unlinked"] == 1


def test_a_citation_in_a_FOOTNOTE_is_a_mention():
    body = (FILLER + P(R("Body.")) + P(R("References"))
            + _entry("Evans2005", 20))

    stats = _audit(_parts(body, footnotes=P(R("See (Evans 2005)."))))[1]

    assert stats["mentions"] == 1


def test_ENDNOTES_are_read_when_there_are_no_footnotes():
    parts = _parts(FILLER + P(R("Body.")),
                   endnotes=P(R("See ") + _link("Nowhere2020", "Nowhere")))

    assert [f.subject for f in _kinds(parts, "BROKEN LINK")] == [
        "Nowhere2020"]


def test_MISPLACED_MARKER_when_the_list_OPENS_the_document():
    """The entries start at paragraph 1. Counting two back from there
    wraps to the last paragraph and puts every marker in the prose."""
    body = (P(R("References"))
            + P(_mark("Brown2002", 20, R("Adams, A. (2001). A title.")))
            + P(_mark("Adams2001", 21, R("Brown, B. (2002). A title."))))

    found = _kinds(_parts(body), "MISPLACED MARKER")

    assert sorted(f.subject for f in found) == ["Adams2001", "Brown2002"]


def test_MISPLACED_MARKER_reads_on_past_a_marker_in_the_PROSE():
    body = (P(R("see ") + _mark("Cole2003", 30, R("Cole (2003)")))
            + P(R("References"))
            + P(_mark("Brown2002", 20, R("Adams, A. (2001). A title.")))
            + P(_mark("Adams2001", 21, R("Brown, B. (2002). A title.")))
            + P(R("Cole, C. (2003). A title.")))

    found = _kinds(_parts(body), "MISPLACED MARKER")

    assert sorted(f.subject for f in found) == ["Adams2001", "Brown2002"]


def test_MARKER_OFF_LINK_skips_a_REPEATED_anchor_and_reads_past_the_rest():
    """A paragraph linking Adams twice cannot say which link owns the
    marker. One that links a table first, then Brown with its marker in
    place, still reaches Cole's marker left at the paragraph's end."""
    repeated = P(_link("Adams2001", "Adams (2001)") + R(" and ")
                 + _link("Adams2001", "Adams (2001)")
                 + R(" again, later on.") + _mark("Adams2001txt", 10))
    onward = P(_link("Other", "a table") + R(", ")
               + _mark("Brown2002txt", 11, _link("Brown2002", "Brown (2002)"))
               + R(", ") + _link("Cole2003", "Cole (2003)")
               + R(" shows, and the paragraph runs on.")
               + _mark("Cole2003txt", 12))

    assert _kinds(_parts(FILLER + repeated), "MARKER OFF LINK") == []
    assert [f.subject for f in _kinds(_parts(FILLER + onward),
                                      "MARKER OFF LINK")] == ["Cole2003txt"]


def test_MARKER_OFF_LINK_in_a_FOOTNOTE_says_fn():
    note = P(_link("Adams2001", "Adams (2001)") + R(" shows, and runs on.")
             + _mark("Adams2001txt", 10))

    (found,) = _kinds(_parts(FILLER, footnotes=note), "MARKER OFF LINK")

    assert "(fn)" in found.message


def test_SELF_LINK_names_its_PARAGRAPH_or_its_note():
    body = (P(R("one")) + P(R("two")) + P(R("three"))
            + P(_mark("Brown2002", 13, R("Brown. ")
                      + _field("Brown2002", "back")))
            + P(_mark("Brown2002txt", 14, R("B."))))
    note = P(_mark("Cole2003", 16, R("C. ") + _field("Cole2003", "back")))

    (body_link,) = _kinds(_parts(body), "SELF LINK")
    (note_link,) = _kinds(_parts(P(_mark("Cole2003txt", 15, R("C."))),
                                 footnotes=note), "SELF LINK")

    assert "(¶4)" in body_link.message
    assert "no bookmark carries yet" not in body_link.message
    assert "(fn)" in note_link.message


# --- the list's bounds: an exhibit anchor is not an entry (2026-10-05) -------


_CITED = ("Adams2001", "Brown2002", "Cole2003")


def _linked_paper(after: str, *, extra_entry: str = "",
                  prose: str = "") -> str:
    """Three works cited and linked both ways, then whatever follows the
    list. Three entries linking home is the floor REF WITHOUT BACKLINK
    waits for, so an anchor read as a fourth entry would be judged."""
    cites = "".join(P(R("see ") + _mark(f"{k}txt", 10 + n, _link(k, k)))
                    for n, k in enumerate(_CITED))
    entries = "".join(_entry(k, 20 + n, _field(f"{k}txt", " back"))
                      for n, k in enumerate(_CITED))
    return (FILLER + cites + prose
            + P(R("References")) + entries + extra_entry + after)


def test_an_EXHIBIT_anchor_past_the_list_is_not_an_entry():
    """Month_of_birth, 2026-10-04: appendix anchors and Word's paste marks
    each came back as REF WITHOUT CITE or REF WITHOUT BACKLINK, and the
    gate on `citations` could never pass. `figure-1` is linked from the
    prose, so read as an entry it was cited and lacked a link home."""
    appendix = (P(R("Appendix A. Tables and figures"))
                + P(_mark("Table_1", 50, R("Panel structure.")))
                + P(_mark("figure-1", 51, R("Enrolment by month.")))
                + P(_mark("OLE_LINK1", 52, R("Pasted text."))))
    prose = P(R("As ") + _link("figure-1", "Figure 1") + R(" shows."))

    findings, stats = _audit(_parts(_linked_paper(appendix, prose=prose)))

    assert [(f.kind, f.subject) for f in findings] == []
    assert stats["ref_bookmarks"] == 3


def test_an_UNCITED_entry_is_still_reported_beside_the_exhibits():
    """The broken half: narrowing the candidates must not narrow the list."""
    appendix = (P(R("Appendix A. Tables"))
                + P(_mark("Table_1", 50, R("Panel structure."))))
    body = _linked_paper(appendix, extra_entry=_entry("Dean2004", 24))

    found = [(f.kind, f.subject) for f in _audit(_parts(body))[0]]

    assert found == [("REF WITHOUT CITE", "Dean2004")]


def test_a_CROSSREF_pair_past_the_list_is_left_to_crossrefs():
    """`Table1txt` -> `Table1` is the crossrefs half of the `<name>txt`
    scheme. With the caption's bookmark no longer an entry, its mention
    marker read as a citation of nothing: a CITE WITHOUT REF and a
    MISSING REF for every exhibit, 5,735 of each over the corpus."""
    prose = P(R("As ") + _mark("Table1txt", 40, _link("Table1", "Table 1"))
              + R(" shows."))
    caption = P(_mark("Table1", 41, R("Table 1. Results"))
                + _field("Table1txt", " back"))

    findings = _audit(_parts(_linked_paper(caption, prose=prose)))[0]

    assert [(f.kind, f.subject) for f in findings] == []


def test_an_AUTHOR_YEAR_bookmark_past_the_list_is_still_judged():
    """A name shaped like an entry's is about a reference wherever it
    sits: here the debris of an entry deleted from an appendix list."""
    appendix = (P(R("Appendix A. Tables"))
                + P(_mark("Ghost2004", 50, R("Some table."))))

    found = [(f.kind, f.subject)
             for f in _audit(_parts(_linked_paper(appendix)))[0]]

    assert found == [("STALE BOOKMARK", "Ghost2004")]


def test_a_marker_HOISTED_above_the_first_entry_is_inside_the_list():
    """Word hoists an entry-head marker into the gap above the entry. The
    list is sliced by XML offset, so that gap is inside it; sliced by
    paragraph, a body-level marker is in none and would be dropped."""
    body = (FILLER + P(R("Prose.")) + P(R("References"))
            + _mark("ref_adams", 20)
            + P(R("Adams, A. (2001). A title.")))

    found = [(f.kind, f.subject) for f in _audit(_parts(body))[0]
             if f.kind == "REF WITHOUT CITE"]

    assert found == [("REF WITHOUT CITE", "ref_adams")]


def test_a_body_level_anchor_BELOW_the_last_entry_is_not_in_the_list():
    """Month_of_birth R37: the list ends on a page-break paragraph, and the
    appendix's `appendix` and `Figure1` anchors stand body-level after it,
    in the gap that belongs to the paragraph BELOW. Sliced to the stop
    line's start they read as entries — REF WITHOUT CITE: 'appendix' in
    every audit since R24, so the paper's link gate could never pass."""
    page_break = P('<w:r><w:br w:type="page"/></w:r>')
    after = (page_break + _mark("Figure1", 50) + _mark("appendix", 51)
             + P(R("Appendix A. Tables and figures")))

    findings, stats = _audit(_parts(_linked_paper(after)))

    assert [(f.kind, f.subject) for f in findings] == []
    assert stats["ref_bookmarks"] == 3


def test_with_NO_reference_list_every_candidate_is_still_judged():
    """No list, no place to judge against: dropping every candidate would
    empty the audit in silence."""
    body = FILLER + P(_mark("Anhang", 20, R("Appendix material.")))

    assert [f.subject for f in _kinds(_parts(body), "REF WITHOUT CITE")] == [
        "Anhang"]


@pytest.mark.parametrize(("paras", "bounds"), [
    (["Intro", "References", "Adams, A. (2001). T.", "Appendix A. X",
      "Brown, B. (2002). T."], (1, 3)),
    (["Intro", "References:", "Adams, A. (2001). T.", "",
      "Table 1. Results", "Brown, B. (2002). T."], (1, 4)),
    (["Intro", "Bibliography", "Adams, A. (2001). T."], (1, 3)),
    (["Intro", "Adams, A. (2001). T."], None),
])
def test_reference_bounds_ends_where_references_stops(paras, bounds):
    from docxkit.citations import reference_bounds, references

    assert reference_bounds(paras) == bounds
    assert [r.index for r in references(paras)] == (
        [] if bounds is None else
        [i for i in range(bounds[0] + 1, bounds[1]) if paras[i]])
