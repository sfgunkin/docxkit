"""`link_all` under the PAPER's naming convention, and scoped to a repair.

The names this builder mints are its own — `UnitedNations2024`,
`Schunemann2017_2` — and LI7 wires all 79 of its existing pairs as
`Kanbur2007` / `Kanbur2007txt`. With no way to say so, its six new
citations were hand-wired from the field-form pattern read off an
existing pair (2026-08-15). And with no way to scope the pass, the dry
run offered to touch far more than the six: the same builder took that
paper's audit from 26 findings to 56 the one time it ran document-wide.
"""
from __future__ import annotations

from conftest import make_parts, para, run

from docxkit.citations import key_for, link_all


def SURNAME_YEAR(surname: str, year: str) -> str:
    """LI7's convention, used by all 79 of its wired pairs."""
    return f"{surname}{year}"


def _paper() -> dict[str, bytes]:
    body = (
        para(run("Loneliness rises with age (Kanbur 2007), and the "
                 "gradient steepens (Ravallion 2016).")),
        para(run("References")),
        para(run("Kanbur, R. (2007). Poverty and distribution. "
                 "Journal of Development Economics.")),
        para(run("Ravallion, M. (2016). The Economics of Poverty. "
                 "Oxford University Press.")),
    )
    return make_parts("".join(body))


def _bookmarks(parts: dict[str, bytes]) -> set[str]:
    from docxkit._xml import BOOKMARK_NAME_RE
    return set(BOOKMARK_NAME_RE.findall(
        parts["word/document.xml"].decode("utf-8")))


def test_the_papers_convention_names_the_bookmarks():
    parts = _paper()
    report = link_all(parts, naming=SURNAME_YEAR)

    assert report.linked, report.format()
    names = _bookmarks(parts)
    assert "Kanbur2007" in names and "Kanbur2007txt" in names
    assert "Ravallion2016" in names


def test_without_a_convention_the_minted_names_are_unchanged():
    """The default is not a behaviour change: a paper that never states
    a convention gets exactly what it got before."""
    parts = _paper()
    link_all(parts)
    assert "Kanbur2007" in _bookmarks(parts)     # this one coincides
    parts2 = _paper()
    link_all(parts2, naming=SURNAME_YEAR)
    assert _bookmarks(parts) == _bookmarks(parts2)


def test_a_convention_name_over_words_CAP_falls_back_and_says_so():
    """Word truncates a bookmark ON SAVE and does not retarget the links
    that pointed at the full name — every anchor silently orphaned."""
    parts = _paper()
    report = link_all(parts, naming=lambda s, y: f"{s}_{'x' * 60}_{y}")

    assert any("cap" in note for note in report.skipped), report.skipped
    assert not any(len(n) > 40 for n in _bookmarks(parts))


def test_only_scopes_the_pass_to_the_works_named():
    parts = _paper()
    report = link_all(parts, naming=SURNAME_YEAR, only=["Kanbur"])

    names = _bookmarks(parts)
    assert "Kanbur2007" in names
    assert not any(n.startswith("Ravallion") for n in names), \
        "a work nobody asked for was wired"
    assert all("Ravallion" not in entry for entry in report.linked)


def test_only_accepts_a_key_or_a_bookmark_name_too():
    for token in ("kanbur_2007", "Kanbur2007", "kanbur"):
        parts = _paper()
        link_all(parts, naming=SURNAME_YEAR, only=[token])
        assert "Kanbur2007" in _bookmarks(parts), token


def test_only_still_reads_the_whole_reference_BLOCK():
    """`only` decides what is written, not what is understood: the block
    bounds are what tell an entry from a sentence, and narrowing them
    would set the builder loose inside the reference list."""
    parts = _paper()
    link_all(parts, naming=SURNAME_YEAR, only=["Kanbur"])
    doc = parts["word/document.xml"].decode("utf-8")
    tail = doc[doc.index("Ravallion, M. (2016)"):]
    assert "<w:hyperlink" not in tail, \
        "the reference entry itself was linked as if it were prose"


def _linden(mark: str = "") -> dict[str, bytes]:
    """Misconceptions' shape: a particle surname, cited lower-case, and
    an entry that may already carry the paper's own `Linden2015`."""
    entry = ("Van der Linden, S. (2015). The social-psychological "
             "determinants of climate change risk perceptions. Journal of "
             "Environmental Psychology.")
    body = (para(run("Concern is social (van der Linden 2015), and so is "
                     "poverty (Kanbur 2007).")),
            para(run("References")),
            para(run("Kanbur, R. (2007). Poverty and distribution. "
                     "Journal of Development Economics.")),
            para(mark + run(entry)))
    return make_parts("".join(body))


_LINDEN_MARK = ('<w:bookmarkStart w:id="7" w:name="Linden2015"/>'
                '<w:bookmarkEnd w:id="7"/>')


def test_a_particle_surname_is_selected_by_its_CORE_and_year():
    """`only=["Linden2015"]` selected nothing and said nothing, so the
    paper hand-wired it (Misconceptions W21, 2026-10-25). The key drops
    the particles, as citation keys usually do."""
    parts = _linden()
    report = link_all(parts, only=["Linden2015"])

    assert len(report.linked) == 1 and not report.skipped
    assert "VanderLinden2015txt" in _bookmarks(parts)


def test_a_particle_surname_ADOPTS_the_entrys_own_core_named_bookmark():
    """With only «vanderlinden» to compare, the entry's `Linden2015`
    was not recognised as its own, and a whole-document pass minted
    `VanderLinden2015` beside it."""
    parts = _linden(_LINDEN_MARK)
    link_all(parts)

    names = _bookmarks(parts)
    assert {"Linden2015", "Linden2015txt"} <= names
    assert not any(n.startswith("VanderLinden") for n in names)


def test_only_REPORTS_a_name_that_selects_no_entry():
    parts = _linden()
    report = link_all(parts, only=["Linden2015", "Nobody1999"])

    assert report.skipped == ["only: 'Nobody1999' names no reference entry"]


# --- ADOPT: a mention linked to the convention's name, with no entry end --

def UN_NAMING(surname: str, year: str) -> str:
    """LI7's convention: the United Nations is `UN<year>`."""
    return f"UN{year}" if surname == "United Nations" else surname + year


def _un(*, twin: bool = False, elsewhere: str = "",
        anchor: str = "UN2019b") -> dict[str, bytes]:
    """LI7 SIR-2 (2026-12-11): "(UN 2019b)" links to `UN2019b`, and no
    bookmark of that name exists; the entry never had one."""
    link = (f'<w:hyperlink w:anchor="{anchor}">' + run("UN 2019b")
            + "</w:hyperlink>")
    if twin:
        link = (f'<w:bookmarkStart w:id="5" w:name="{anchor}txt"/>' + link
                + '<w:bookmarkEnd w:id="5"/>')
    body = (
        "<w:p>" + run("Populations age everywhere (") + link
        + run("), and loneliness follows (Kanbur 2007).") + "</w:p>",
        elsewhere,
        para(run("References")),
        para(run("Kanbur, R. (2007). Poverty and distribution. "
                 "Journal of Development Economics.")),
        para(run("United Nations. (2019b). World Population Prospects "
                 "2019. New York: United Nations.")),
    )
    return make_parts("".join(body))


def _un_link_all(parts: dict[str, bytes], naming=UN_NAMING):
    return link_all(parts, naming=naming, aliases={"UN": "United Nations"},
                    only=[key_for("United Nations", "2019b")])


def _anchors(parts: dict[str, bytes]) -> list[str]:
    import re
    return re.findall(r'w:anchor="([^"]+)"',
                      parts["word/document.xml"].decode("utf-8"))


def test_a_mention_linked_to_the_conventions_name_is_ADOPTED():
    """The entry takes the name the link reaches for, and the link is
    wrapped as its twin. It read as `already` linked, the twin was never
    written, and the back-link was removed as dangling."""
    parts = _un()

    report = _un_link_all(parts)

    assert report.skipped == [], report.format()
    assert report.repaired == ["UN2019b @ ¶1"], report.format()
    assert {"UN2019b", "UN2019btxt"} <= _bookmarks(parts)
    assert sorted(_anchors(parts)) == ["UN2019b", "UN2019btxt"]
    again = dict(parts)
    second = _un_link_all(again)
    assert again == parts, second.format()


def test_with_its_twin_WRAPPED_by_hand_the_name_is_still_adopted():
    """The twin is this pair's own half, not a collision. Read as one,
    the entry was minted `UnitedNations2019b` and the mention's link
    still reached nothing."""
    parts = _un(twin=True)

    report = _un_link_all(parts)

    assert report.skipped == [], report.format()
    assert not any(n.startswith("UnitedNations") for n in _bookmarks(parts))
    assert sorted(_anchors(parts)) == ["UN2019b", "UN2019btxt"]


def test_a_name_some_BOOKMARK_already_holds_is_not_adopted():
    """The link reaches a bookmark, so it is not dangling, and the name is
    someone else's: the entry is minted, as before."""
    held = ('<w:p><w:bookmarkStart w:id="7" w:name="UN2019b"/>'
            + run("Box 1: Ageing.") + '<w:bookmarkEnd w:id="7"/></w:p>')
    parts = _un(elsewhere=held)

    _un_link_all(parts)

    assert "UnitedNations2019b" in _bookmarks(parts)


def test_a_name_over_words_CAP_is_not_adopted():
    """Word truncates it on save, so the link would orphan again."""
    long = "UN_" + "x" * 40 + "_2019b"
    parts = _un(anchor=long)

    _un_link_all(parts, naming=lambda s, y: "UN_" + "x" * 40 + "_" + y)

    assert long not in _bookmarks(parts)
