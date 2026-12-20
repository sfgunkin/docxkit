"""Where a table lands, and what it takes with it."""
from __future__ import annotations

import re

import pytest
from conftest import PAST_THE_INT_CACHE
from lxml import etree

from docxkit import placement

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def P(text: str, ppr: str = "") -> str:
    return f"<w:p>{ppr}<w:r><w:t>{text}</w:t></w:r></w:p>"


def TBL(*rows: str) -> str:
    cells = "".join(
        f"<w:tr><w:tc><w:p><w:r><w:t>{r}</w:t></w:r></w:p></w:tc></w:tr>"
        for r in rows)
    return f"<w:tbl>{cells}</w:tbl>"


def parts(body: str) -> dict[str, bytes]:
    return {"word/document.xml":
            (f"<w:document {W}><w:body>{body}</w:body></w:document>"
             ).encode()}


NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def body_of(out: dict[str, bytes]) -> etree._Element:
    """The `w:body` these parts carry, asserted present.

    Written once because every test that reads the tree needs it, and
    because `find` answers `None`: a test that walks that reads as a
    failure of the thing under test rather than of its own setup.
    """
    body = etree.fromstring(out["word/document.xml"]).find(NS + "body")
    assert body is not None, "no w:body in the parts under test"
    return body


def tbl_of(body: etree._Element) -> etree._Element:
    """The `w:tbl` in this body, asserted present — same reason as
    `body_of`: a test that walks a None reads as the module's failure."""
    tbl = body.find(NS + "tbl")
    assert tbl is not None, "no w:tbl in the body under test"
    return tbl


def order(out: dict[str, bytes]) -> list[str]:
    """Каждый body child as 'p:<text>' or 'tbl:<first cell>', in order."""
    body = body_of(out)
    seq = []
    for el in body:
        text = "".join(t.text or "" for t in el.iter(NS + "t"))
        seq.append(("tbl:" if el.tag == NS + "tbl" else "p:") + text[:28])
    return seq


def test_a_table_moves_to_the_paragraph_that_first_mentions_it():
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + TBL("шапка", "строка")
        + P("Примечание. Что-то.")))
    assert order(out) == [
        "p:Как показано в таблице 1, вс",
        "p:Таблица 1. Заголовок",
        "tbl:шапкастрока",
        "p:Примечание. Что-то.",
        "p:Совершенно другой абзац.",
    ], "the caption, the table AND its note travel together, in that order"
    assert rep.placements[0].moved


def test_a_table_already_beside_its_mention_is_not_moved():
    body = (P("Смотри таблицу 1.")
            + P("Таблица 1. Заголовок") + TBL("шапка"))
    out, rep = placement.place(parts(body))
    assert order(out) == ["p:Смотри таблицу 1.", "p:Таблица 1. Заголовок",
                          "tbl:шапка"]
    assert not rep.placements[0].moved, (
        "a table that is already in place must report no move, or every run "
        "of an idempotent pass looks like it did work")


def test_the_caption_is_not_mistaken_for_the_mention():
    """The caption says «Таблица 1» too. Anchoring on it would be a no-op
    that reports success, and the table would never reach the prose."""
    out, rep = placement.place(parts(
        P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Результаты приведены в таблице 1.")))
    assert order(out)[0] == "p:Результаты приведены в табли"
    assert rep.placements[0].moved


def test_a_table_nothing_mentions_is_left_alone_and_reported():
    out, rep = placement.place(parts(
        P("Проза, не упоминающая ничего.")
        + P("Таблица 7. Сирота") + TBL("шапка")))
    assert order(out) == ["p:Проза, не упоминающая ничего",
                          "p:Таблица 7. Сирота", "tbl:шапка"]
    assert any("table 7" in x and "mentions it" in x for x in rep.problems)


def test_keep_together_binds_the_block_but_frees_its_last_paragraph():
    """The last paragraph must NOT keep with next, or Word drags the text
    after the table up onto the table's page — the opposite of the fix."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка", "строка")
        + P("Примечание. Что-то.")
        + P("Следующий абзац.")))
    body = body_of(out)
    keeps = {}
    for el in body:
        if el.tag == NS + "p":
            text = "".join(t.text or "" for t in el.iter(NS + "t"))
            kn = el.find(NS + "pPr/" + NS + "keepNext")
            keeps[text[:12]] = kn is not None
    assert keeps["Таблица 1. З"] is True, "the caption must hold its table"
    assert keeps["Примечание. "] is False, "the note ends the block"
    rows = tbl_of(body).findall(NS + "tr")
    assert all(r.find(NS + "trPr/" + NS + "cantSplit") is not None
               for r in rows)
    last = rows[-1].find(NS + "p/" + NS + "pPr/" + NS + "keepNext")
    assert last is None, "the last ROW must not keep with what follows either"


def test_no_paragraph_property_is_ever_written_INTO_a_table():
    """`el.tag == W + "p"` is what decides who gets paragraph
    properties, and every loop here asks it: the block walk, the
    keep-together pass, the spacing pass, the page break.

    Read as an ordering or an identity — `>=` is true for `w:tbl`,
    `is not` is true for everything, because `W + "p"` builds a fresh
    string every time — a `w:tbl` takes the branch and gets a `w:pPr`
    as its first child. That is well-formed XML and unreadable content:
    CT_Tbl has no pPr, and Word repairs the document on open. Nothing
    in the report changes, because nothing here counts elements."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка", "строка")
        + P("Примечание. Что-то.")
        + P("Следующий абзац.")))

    body = body_of(out)
    for tbl in body.iter(NS + "tbl"):
        assert tbl.find(NS + "pPr") is None, "a table has no w:pPr"
        assert tbl.find(NS + "keepNext") is None
        assert tbl.find(NS + "spacing") is None
        assert tbl.find(NS + "pageBreakBefore") is None
    for row in body.iter(NS + "tr"):
        assert row.find(NS + "pPr") is None, "nor has a row"


def test_every_row_but_the_LAST_keeps_with_the_one_after_it():
    """`last = n == len(rows) - 1`, where twenty mutants sat.

    keepNext on a row binds it to the row below. On the last row it
    binds the TABLE to whatever follows, which drags the next paragraph
    onto the table's page — the thing this module exists to stop. Off
    by one the other way and the second-to-last row is free, so Word
    may break there.

    Three rows, because two cannot tell `len(rows) - 1` from `len(rows)
    // 2` or from `n == 1`."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка", "строка", "итого")))

    rows = tbl_of(body_of(out)).findall(NS + "tr")
    keeps = [any(para.find(NS + "pPr/" + NS + "keepNext") is not None
                 for para in row.iter(NS + "p"))
             for row in rows]
    assert keeps == [True, True, False], keeps
    assert all(r.find(NS + "trPr/" + NS + "cantSplit") is not None
               for r in rows), "and no row may straddle a page"


def test_keep_together_can_be_turned_OFF_row_by_row():
    """`on and not last` — the flag reaches the rows too, which is what
    a caller undoing a previous pass needs. `or` in its place leaves
    every row but the last one bound however it was called."""
    body = body_of(parts(P("Таблица 1. Заголовок")
                         + TBL("шапка", "строка", "итого")))
    block = list(body)
    placement.keep_together(block)

    placement.keep_together(block, on=False)

    rows = tbl_of(body).findall(NS + "tr")
    assert not any(
        para.find(NS + "pPr/" + NS + "keepNext") is not None
        for row in rows for para in row.iter(NS + "p")), "every row let go"
    assert not any(r.find(NS + "trPr/" + NS + "cantSplit") is not None
                   for r in rows)
    assert body.find(NS + "p/" + NS + "pPr/" + NS + "keepNext") is None


def test_an_english_manuscript_needs_no_new_code():
    """The vocabulary is a pattern the caller owns — that is the seam."""
    out, rep = placement.place(parts(
        P("Estimates appear in Table 2.")
        + P("Filler.")
        + P("Table 2. Estimates") + TBL("head", "row")
        + P("Note. Robust errors.")))
    assert order(out)[1:4] == ["p:Table 2. Estimates", "tbl:headrow",
                               "p:Note. Robust errors."]
    assert rep.placements[0].moved


def test_a_split_table_is_given_its_own_page_and_a_repeating_header():
    """The renderer is the only thing that knows where a page ends, so the
    fix is driven by what it reports, not by counting rows."""
    calls = []

    def render(_parts):
        calls.append(1)
        if len(calls) == 1:                    # first look: it straddles
            return ["См. таблицу 1. Таблица 1. Заголовок шапка", "строка"]
        return ["См. таблицу 1.", "Таблица 1. Заголовок шапка строка"]

    out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок")
              + TBL("шапка", "строка")),
        render=render)
    assert len(calls) == 2, (
        "the report must come from a re-render, not a guess")
    pl = rep.placements[0]
    assert pl.own_page and not pl.split
    body = body_of(out)
    caption = [e for e in body if e.tag == NS + "p"][1]
    assert caption.find(NS + "pPr/" + NS + "pageBreakBefore") is not None
    head = tbl_of(body).findall(NS + "tr")[0]
    assert head.find(NS + "trPr/" + NS + "tblHeader") is not None


def test_drift_beyond_the_limit_is_reported_rather_than_hidden():
    def render(_parts):
        return ["См. таблицу 1.", "x", "x", "Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=render, max_drift=1)
    assert rep.placements[0].drift == 3
    assert any("sheets after its mention" in x for x in rep.problems)


def test_drift_AT_the_limit_is_not_a_problem():
    """`drift > max_drift`, and the boundary is the whole of what the
    limit means: one sheet away is the ordinary result of anchoring a
    table — the caption goes after the mention, and a page turns. Read
    as `>=`, the default limit reports every table that landed exactly
    where it was put."""
    def render(_parts):
        return ["См. таблицу 1.", "Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=render, max_drift=1)

    assert rep.placements[0].drift == 1
    assert rep.problems == [], rep.problems


def test_a_long_caption_is_matched_on_its_FIRST_forty_characters():
    """`_caption_of(block)[:40]`. The needle is cut because a renderer
    lays the caption out its own way — a line break, a hyphenation, a
    non-breaking space where the markup had a plain one — and the tail
    is where that happens. Cut longer and a caption that Word broke
    across two lines is reported "not found", which reads as a table
    the render could not see at all."""
    # the 41st character is a LETTER, deliberately: cut one longer and
    # the needle runs into the word the renderer broke, which is the
    # difference this cut exists to survive
    long_caption = "Таблица 1. Занятость населения по возрасту и полу"
    assert long_caption[40].strip(), "the cut must land mid-word"

    def render(_parts):
        return ["См. таблицу 1.", long_caption[:40] + " ...перенос шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P(long_caption) + TBL("шапка")),
        render=render)

    assert rep.placements[0].caption_sheet == 2, rep.format()


def test_only_and_skip_select_without_touching_the_rest():
    body = (P("В таблице 1 и таблице 2 всё есть.")
            + P("Разделитель.")
            + P("Таблица 1. Первая") + TBL("a")
            + P("Таблица 2. Вторая") + TBL("b"))
    out, _ = placement.place(parts(body), only=[2])
    seq = order(out)
    assert seq[1] == "p:Таблица 2. Вторая", "table 2 moved to the mention"
    assert "p:Разделитель." in seq and seq.index("p:Таблица 1. Первая") > 1


def test_skip_leaves_a_table_alone_and_only_selects_one():
    """`set(only) & set(blocks)` and `wanted -= set(skip)`. The test
    beside this one passes `only` and reads the ORDER, which cannot
    tell a selection from a coincidence — both tables move to the same
    mention paragraph, so table 1 lands next to table 2 either way.
    What decides it is which placements the report holds."""
    body = (P("В таблице 1 и таблице 2 всё есть.")
            + P("Разделитель.")
            + P("Таблица 1. Первая") + TBL("a")
            + P("Таблица 2. Вторая") + TBL("b"))

    _out, only_two = placement.place(parts(body), only=[2])
    _out2, not_two = placement.place(parts(body), skip=[2])

    assert [p.number for p in only_two.placements] == [2]
    assert [p.number for p in not_two.placements] == [1]


def test_a_mention_in_the_paragraph_that_ENDS_a_section_is_inside_it():
    """`index <= end` — a paragraph's `pPr/sectPr` describes the section
    that ends AT it, so that paragraph is the last one INSIDE it, not
    the first of the next. A table moved to it lands AFTER it, which is
    in the next section: so a table that stands in the next section
    already crosses nothing, and moves. Read as `<`, the mention is put
    one section on and the landing two, and the move is refused."""
    landscape = ('<w:pPr><w:sectPr><w:pgSz w:orient="landscape"/>'
                 "</w:sectPr></w:pPr>")
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.", landscape)
        + P("Проза второй секции.")
        + P("Таблица 1. Заголовок") + TBL("шапка")))

    assert rep.problems == [], rep.problems
    assert rep.placements[0].moved
    assert order(out)[:2] == ["p:Как показано в таблице 1, вс",
                              "p:Таблица 1. Заголовок"]


def test_a_table_is_not_moved_PAST_the_section_break_its_mention_carries():
    """The section test compared where the block and the mention ARE,
    and both are in the first section; the block lands after the
    mention, and a paragraph that carries a `sectPr` is the last of its
    section. The table went into the next one — a portrait table into
    the landscape section — with `problems` empty (review, 2026-12-20)."""
    landscape = ('<w:pPr><w:sectPr><w:pgSz w:orient="landscape"/>'
                 "</w:sectPr></w:pPr>")
    doc = parts(
        P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Как показано в таблице 1, всё сходится.", landscape)
        + P("Проза второй секции."))
    out, rep = placement.place(doc, fit=False, space=False)

    assert not rep.placements[0].moved
    assert order(out) == order(doc)
    (problem,) = rep.problems
    assert "ends a section" in problem
    assert "left where it is" in problem


def test_the_last_row_is_looked_for_AFTER_the_caption_not_before():
    """`range(start, …)`. A table's last row is searched for from the
    caption's sheet onward, because the same words can appear earlier —
    a row's value quoted in the prose that introduces the table is the
    ordinary case. Searched from the top, the table reads as ending
    before it began, which comes back as `split` and buys the table a
    page break it did not need."""
    def render(_parts):
        return ["См. таблицу 1. Значение 42 обсуждается ниже.",
                "Таблица 1. Заголовок шапка 42"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1. Значение 42 обсуждается ниже.")
              + P("Таблица 1. Заголовок") + TBL("шапка", "42")),
        render=render)

    pl = rep.placements[0]
    assert (pl.caption_sheet, pl.last_sheet) == (2, 2), (
        "the row is on the caption's sheet, not on the one that quotes it")
    assert not pl.split and not pl.own_page


def test_the_render_is_matched_through_its_WHITESPACE():
    """`" ".join(needle.split())` on both sides. A renderer returns the
    text of a page as it laid it out — one space where the markup had a
    line break, a tab or two spaces — so a caption is found only if the
    comparison ignores the difference. Unmatched, every table reads as
    "not found" and the whole rendered half of the report goes blank."""
    def render(_parts):
        return ["См. таблицу 1.", "Таблица 1. Заголовок таблицы шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.")
              + P("Таблица 1.  Заголовок\tтаблицы") + TBL("шапка")),
        render=render)

    assert rep.placements[0].caption_sheet == 2, rep.format()


def test_a_caption_with_no_table_under_it_is_not_a_block():
    """«Таблица 1» opening a sentence in prose is not a caption to move."""
    out, rep = placement.place(parts(
        P("Таблица 1. Это просто предложение, а не подпись.")
        + P("Больше прозы.")))
    assert order(out) == ["p:Таблица 1. Это просто предло",
                          "p:Больше прозы."]
    assert rep.placements == []


def test_the_headline_counts_each_thing_it_names():
    """Four counters in one sentence, and nothing distinguished them:
    every fixture until now moved, kept and spaced the same tables, so
    any counter would do for any of the four. Here one table moves and
    one does not, and the problems are printed under the head — a
    report that lists a table and swallows the reason is worse than
    one that says nothing."""
    out, rep = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Первая") + TBL("a")
        + P("Таблица 2. Никем не упомянута") + TBL("b")))

    assert (rep.placements[0].moved, rep.placements[1].moved) == (
        False, False), "1 is already in place; 2 has no mention"
    head = rep.format().splitlines()[0]
    assert head == ("2 table(s): 0 moved, 2 kept together, 2 spaced, "
                    "0 given their own page"), head
    assert any("table 2" in line for line in rep.format().splitlines()[1:]), (
        rep.format())
    assert order(out)[0] == "p:См. таблицу 1."


def test_the_caption_a_placement_carries_is_trimmed_and_cut():
    """`_text(el).strip()[:70]` — what the report prints for a table.
    A caption is a sentence and Word indents it with whitespace inside
    the run; uncut, one line of the report becomes three, and untrimmed
    it starts in the middle of the column."""
    long_caption = ("Таблица 1. Занятость населения по возрасту, полу, "
                    "городу и селу, 2019 и 2024")
    assert len(long_caption) > 71
    _out, rep = placement.place(parts(
        P("См. таблицу 1.") + P("   " + long_caption) + TBL("шапка")))

    assert rep.placements[0].caption == long_caption[:70]


def test_the_report_says_when_nothing_was_rendered():
    _out, rep = placement.place(parts(
        P("См. таблицу 1.") + P("Таблица 1. З") + TBL("a")))
    assert "not rendered" in rep.format()
    assert rep.placements[0].drift is None


def test_a_caption_pattern_only_matches_at_the_START_of_a_paragraph():
    """`^` in CAPTION. «…приведены в таблице 1. Далее…» is a sentence,
    not a caption, and prose that says it mid-paragraph is everywhere in
    a paper that discusses tables. Unanchored, that paragraph becomes a
    block — the prose around it travels with the next table, and the
    real caption below is never seen because the number is taken."""
    out, rep = placement.place(parts(
        P("Результаты приведены в Таблица 1. Далее следует разбор.")
        + TBL("шапка")
        + P("Таблица 1. Настоящая подпись") + TBL("данные")))

    assert [p.caption for p in rep.placements] == [
        "Таблица 1. Настоящая подпись"], rep.placements
    assert order(out)[0].startswith("p:Результаты приведены")


def test_a_caption_in_CAPITALS_is_still_a_caption():
    """IGNORECASE, and the manuscripts need it: «ТАБЛИЦА 1.» is how a
    Russian paper writes a caption in a small-caps style, and "TABLE 1."
    is how an English one does. Case-sensitive, those papers get no
    placement at all and a report that says nothing is wrong."""
    out, rep = placement.place(parts(
        P("Как показано в ТАБЛИЦЕ 1, всё сходится.")
        + P("Разделитель.")
        + P("ТАБЛИЦА 1. Заголовок") + TBL("шапка")))

    assert rep.placements[0].moved
    assert order(out)[1] == "p:ТАБЛИЦА 1. Заголовок"


def test_a_property_lands_BEFORE_one_the_schema_puts_after_it():
    """`sib.addprevious(node)` — inserted before the first sibling that
    outranks it. `addnext` puts it after that sibling instead, which is
    the same wrong order the `_in_order` docstring was written about:
    CT_PPr is a sequence, and Word calls a pPr in the wrong order
    unreadable content.

    The paragraph has to CARRY a later-ranked property already —
    `w:spacing` here — or keepNext is simply appended and both
    spellings agree."""
    spaced = '<w:pPr><w:spacing w:after="100"/></w:pPr>'
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок", spaced) + TBL("шапка")))

    kids = [x.tag.split("}")[-1] for x in ppr_of(out, "Таблица 1.")]
    assert kids.index("keepNext") < kids.index("spacing"), kids


def test_a_paragraph_that_had_no_properties_gets_them_FIRST():
    """`el.insert(0, ppr)`. `w:pPr` is CT_P's first child; appended
    after the runs it is unreadable content, and `find` cannot see the
    difference — every assertion in this file would still pass."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Следующий абзац.")))

    for para in body_of(out).iter(NS + "p"):
        ppr = para.find(NS + "pPr")
        if ppr is not None:
            assert para[0] is ppr, "w:pPr is CT_P's first child"


def test_the_document_is_written_back_with_the_declaration_word_wants():
    """`xml_declaration=True, standalone=True`. Word writes
    `standalone="yes"` on every part it produces and reads a part
    without a declaration as damaged. Nothing else here looks at the
    bytes — every other test parses them straight back, which cannot
    see a missing prolog at all."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")))

    head = out["word/document.xml"][:80].decode("utf-8")
    assert head.startswith(
        "<?xml version='1.0' encoding='UTF-8' standalone='yes'?>"), head


# Three spellings in this module are equivalent by construction, each
# confirmed with `tools/kill_check.py` (expect_kill=False) rather than
# assumed, and each looks like a gap:
#
# * CAPTION's leading `^`. `_blocks` applies the pattern with `match`,
#   which anchors at the start already — the `^` says so twice. The
#   test above still earns its place: what it pins is that a caption
#   mid-sentence is not a block, which is the reason the anchoring
#   matters however it is written.
# * the fallback rank itself, `len(PPR_ORDER)` as `0`. Every tag this
#   module writes — keepNext, spacing, pageBreakBefore — is in the
#   table, so nothing reaches it.
# * `freeze`'s `xml_declaration=True`. lxml writes the declaration
#   whenever `standalone` is set, which it is on the line above; the
#   flag is the belt to that brace, and the test pins the prolog Word
#   actually needs.
#
# `_in_order`'s `> rank` as `>=` was listed as a fourth, on the argument
# that equal ranks mean the same tag. They mean the same LOCAL name, and
# the early return looks the tag up in W's namespace, so a namesake in
# another namespace ties:
# `test_a_property_goes_AFTER_a_sibling_it_ranks_WITH` holds that one.


def test_a_custom_caption_pattern_overrides_the_default():
    out, rep = placement.place(
        parts(P("See Exhibit 3.") + P("Filler.")
              + P("Exhibit 3. Something") + TBL("a")),
        caption=re.compile(r"^\s*Exhibit\s*(\d+)\s*\.", re.IGNORECASE),
        mention=re.compile(r"Exhibit\s*(\d+)", re.IGNORECASE))
    assert order(out)[1] == "p:Exhibit 3. Something"
    assert rep.placements[0].moved


def test_a_hoisted_bookmark_travels_with_its_table():
    """Word puts a table's bookmarkStart at BODY level, before the caption,
    not inside it. Leaving it behind while the caption moves inverts the
    bookmark — end before start — and `citations.audit_links` reports
    nothing, because it checks that bookmarks PAIR and that links resolve,
    not that one opens before it closes. All twelve of DSI's did this."""
    body = (P("Как показано в таблице 1.")
            + P("Разделитель.")
            + '<w:bookmarkStart w:id="7" w:name="Таблица1"/>'
            + P('Таблица 1. Заголовок<w:bookmarkEnd w:id="7"/>')
            + TBL("шапка"))
    out, _ = placement.place(parts(body))
    root = body_of(out)
    seq = list(root.iter())
    start = next(i for i, e in enumerate(seq) if e.tag == NS + "bookmarkStart")
    end = next(i for i, e in enumerate(seq) if e.tag == NS + "bookmarkEnd")
    assert start < end, "the bookmark must still open before it closes"
    kids = list(root)
    assert kids[1].tag == NS + "bookmarkStart", (
        "the hoisted bookmark moved with its caption, not left behind")
    caption = "".join(t.text or "" for t in kids[2].iter(NS + "t"))
    assert "Таблица 1." in caption


# --- what the report SAYS, and the answers it gives on bad input --------


def test_the_rendered_report_names_every_table_and_where_it_landed():
    """The unrendered branch had a test and the rendered one had none —
    which is the half a person actually reads: sheet, whole or split,
    and how far the table drifted from the words that mention it."""
    def render(_parts):
        return ["См. таблицу 1.", "x", "Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=render, max_drift=5)

    out = rep.format()
    assert "1 table(s):" in out
    assert "table 1: sheet 3, whole, drift +2" in out, out
    assert "not rendered" not in out


def test_a_table_the_render_could_not_FIND_says_so():
    """A caption the renderer's text does not carry — Word laid it out
    as an image, or the callback returned prose the block is not in. The
    line says "not found" rather than printing sheet None, which reads
    as sheet zero."""
    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=lambda _p: ["nothing that matches"])

    assert "table 1: not found" in rep.format(), rep.format()
    assert rep.placements[0].caption_sheet is None
    assert rep.placements[0].drift is None, "no sheet, no distance"


def test_a_table_that_STILL_splits_after_its_own_page_is_reported():
    """`own_page` is the last thing this module can do about a table
    taller than the page. When it does not work the report has to say
    so, or the paper reads "1 given their own page" and takes it as
    fixed."""
    def render(_parts):
        return ["См. таблицу 1.", "Таблица 1. Заголовок шапка", "строка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок")
              + TBL("шапка", "строка")),
        render=render)

    pl = rep.placements[0]
    assert pl.own_page and pl.split
    assert any("still splits across sheets 2-3" in x
               for x in rep.problems), rep.problems


def test_parts_with_no_document_are_refused_by_name():
    """`place` is handed a package's parts, and a caller that passes the
    wrong dict gets a sentence rather than a KeyError from three frames
    down."""
    import pytest

    with pytest.raises(placement.PackageError, match=r"no word/document\.xml"):
        placement.place({})

    with pytest.raises(placement.PackageError, match="no w:body"):
        placement.place({"word/document.xml":
                         f"<w:document {W}></w:document>".encode()})


def test_a_caption_in_the_LAST_paragraph_is_not_a_block():
    """`j >= len(kids)`: a caption with nothing after it at all. The
    other half of this guard — a caption followed by prose — has a test;
    this one runs off the end of the body instead, which is what a
    paper whose last line opens «Таблица 5. …» does."""
    out, rep = placement.place(parts(
        P("См. таблицу 5.") + P("Таблица 5. Это последний абзац.")))

    assert rep.placements == []
    assert [s[:16] for s in order(out)] == ["p:См. таблицу 5.",
                                            "p:Таблица 5. Это"]


def test_a_BLANK_paragraph_between_the_caption_and_the_table_is_stepped_over():
    """Word writers put an empty paragraph under a caption as spacing,
    and it is the block's, not the prose's: the caption must still find
    its table, and the blank must travel with them or it is left behind
    in the middle of the sentence the block used to sit in."""
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + P("") + TBL("шапка")
        + P("Примечание. Что-то.")))

    assert rep.placements[0].moved
    assert order(out) == [
        "p:Как показано в таблице 1, вс",
        "p:Таблица 1. Заголовок",
        "p:",
        "tbl:шапка",
        "p:Примечание. Что-то.",
        "p:Совершенно другой абзац.",
    ]


def test_space_block_on_a_block_with_no_PARAGRAPH_does_nothing():
    """`space_block` is public and takes any block. Spacing is a
    paragraph property, so a block of nothing but a table has nowhere
    to put it — the answer is to do nothing, not to raise from an index
    into an empty list."""
    body = body_of(parts(TBL("шапка")))
    tbl = tbl_of(body)
    before = etree.tostring(tbl)

    placement.space_block([tbl], None)

    assert etree.tostring(tbl) == before


def test_own_page_writes_the_row_properties_a_raw_block_has_none_of():
    """`own_page` is public too, and `place` only ever calls it after
    `keep_together` has already given every row a `w:trPr`. Called on
    its own — which is what a paper does when it knows a table is
    oversized — it has to create them."""
    body = body_of(parts(P("Таблица 1. Заголовок") + TBL("шапка", "строка")
              ))
    block = list(body)

    placement.own_page(block)

    rows = tbl_of(body).findall(NS + "tr")
    assert rows[0].find(NS + "trPr/" + NS + "tblHeader") is not None
    assert rows[0][0].tag == NS + "trPr", (
        "and CT_Row wants it FIRST: a w:trPr after the first cell is "
        "unreadable content, which `find` cannot see")
    assert body.find(NS + "p/" + NS + "pPr/" + NS + "pageBreakBefore") \
        is not None


def test_own_page_breaks_ONCE_and_lets_the_rows_split():
    """Three decisions in four lines, and each is the opposite of what
    `keep_together` wrote:

    * the page break goes on the FIRST paragraph and stops there.
      `continue` in place of the `break` puts one in front of every
      paragraph in the block, so the note starts its own sheet too;
    * `cantSplit` is CLEARED. An oversized table has to split, and the
      goal changes from "do not split" to "split as late as possible";
    * the header row's `w:trPr` is the row's FIRST child, which CT_Row
      requires — inserted anywhere else it is unreadable content, and
      the header that repeats is the whole point of the pass."""
    body = body_of(parts(P("Таблица 1. Заголовок")
                         + TBL("шапка", "строка")
                         + P("Примечание. Что-то.")))
    block = list(body)
    placement.keep_together(block)          # what own_page has to undo

    placement.own_page(block)

    breaks = [el.find(NS + "pPr/" + NS + "pageBreakBefore") is not None
              for el in body if el.tag == NS + "p"]
    assert breaks == [True, False], "one break, on the caption"
    rows = tbl_of(body).findall(NS + "tr")
    assert not any(r.find(NS + "trPr/" + NS + "cantSplit") is not None
                   for r in rows), "an oversized table must be free to split"
    assert rows[0][0].tag == NS + "trPr", "trPr is CT_Row's first child"
    assert rows[0].find(NS + "trPr/" + NS + "tblHeader") is not None


def test_own_page_on_a_table_with_no_rows_is_not_an_error():
    """An empty `w:tbl` is what a half-built table or a stripped one
    leaves, and a header row cannot be marked on it. The page break in
    front still goes on, because that part is about the caption."""
    body = body_of(parts(P("Таблица 1. Заголовок") + "<w:tbl/>"))

    placement.own_page(list(body))

    assert body.find(NS + "p/" + NS + "pPr/" + NS + "pageBreakBefore") \
        is not None


# ------------------------------------------- notes, sections and the gaps --
#
# All three came from one manuscript on 2026-08-19: DSI's таблица 4 lost its
# `*` note and its landscape orientation to a single `place()` call, and
# nothing in the report or the gates said so.

W_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def SECT(orient: str = "landscape") -> str:
    """A paragraph-level section break — it ENDS the section it sits in."""
    w, h = ("16838", "11906") if orient == "landscape" else ("11906", "16838")
    return (f'<w:pPr><w:sectPr><w:pgSz w:w="{w}" w:h="{h}" '
            f'w:orient="{orient}"/></w:sectPr></w:pPr>')


def ppr_of(out: dict[str, bytes], starts: str) -> etree._Element:
    """The `w:pPr` of the paragraph that opens with `starts`.

    Asserted present rather than answered as None: every caller reads a
    property out of it, and a paragraph this module has written to has
    one by construction."""
    for el in body_of(out):
        if el.tag != W_NS + "p":
            continue
        text = "".join(t.text or "" for t in el.iter(W_NS + "t"))
        if text.startswith(starts):
            ppr = el.find(W_NS + "pPr")
            assert ppr is not None, f"{starts!r} has no w:pPr"
            return ppr
    raise AssertionError(f"no paragraph starts {starts!r}")


def spacing_of(out: dict[str, bytes], starts: str) -> dict[str, str | None]:
    sp = ppr_of(out, starts).find(W_NS + "spacing")
    if sp is None:
        return {}
    return {str(k).split("}")[-1]: (None if v is None else str(v))
            for k, v in sp.attrib.items()}


def test_a_hoisted_bookmark_at_the_TOP_of_the_body_stops_the_walk():
    """`head > 0`. The walk back over hoisted bookmarks has to stop at
    the start of the body; `>= 0` reads `kids[-1]` there, which is the
    LAST child — and Word closes a bookmark at the end of a document
    often enough that the walk then runs backwards from it."""
    out, rep = placement.place(parts(
        '<w:bookmarkStart w:id="7" w:name="Таблица1"/>'
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Как показано в таблице 1, всё сходится.")
        + '<w:bookmarkEnd w:id="7"/>'))

    assert rep.placements[0].moved
    kinds = [el.tag.split("}")[-1] for el in body_of(out)]
    assert kinds == ["p", "bookmarkStart", "p", "tbl", "bookmarkEnd"], kinds


def test_a_star_note_travels_with_its_table():
    """DSI's таблица 4 carries «Примечание…» AND a `*` gloss under it. The
    keyword-only pattern ended the block at the first, and the second was
    left behind where the table used to be."""
    out, _ = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Ориентация.")
        + P("* Высокая доля самостоятельной занятости.")))
    assert order(out) == [
        "p:Как показано в таблице 1, вс",
        "p:Таблица 1. Заголовок",
        "tbl:шапка",
        "p:Примечание. Ориентация.",
        "p:* Высокая доля самостоятельн",
        "p:Совершенно другой абзац.",
    ]


def test_prose_after_a_note_is_NOT_absorbed():
    """The other half of the same rule. DSI's таблица 2 is followed by a
    note and then by ordinary prose, and a looser pattern moves the prose."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Разделитель.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Всё перечисленное.")
        + P("Геометрическая форма не является единственной.")))
    seq = order(out)
    assert seq[3] == "p:Примечание. Всё перечисленно"
    assert seq[4] == "p:Разделитель.", (
        "the prose after the note stayed where it was")


def test_a_block_that_owns_a_SECTION_is_not_moved():
    """таблица 4 is wide and owns a landscape section: the note under it
    carries the sectPr. Moving the block left the break behind, so the
    section came to hold one stranded paragraph — a blank landscape sheet —
    and the table was typeset portrait."""
    out, rep = placement.place(parts(
        P("Как показано в таблице 1.")
        + P("Разделитель.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Ориентация.", SECT("landscape"))))
    seq = order(out)
    assert seq[0] == "p:Как показано в таблице 1."
    assert seq[1] == "p:Разделитель.", "the block did NOT move"
    assert not rep.placements[0].moved
    assert any("section break" in x for x in rep.problems)


def test_a_move_that_would_cross_a_section_boundary_is_refused():
    out, rep = placement.place(parts(
        P("Как показано в таблице 1.")
        + P("Конец раздела.", SECT("portrait"))
        + P("Таблица 1. Заголовок") + TBL("шапка")))
    assert order(out)[1] == "p:Конец раздела.", "the block did NOT move"
    assert not rep.placements[0].moved
    assert any("another section" in x for x in rep.problems)


def test_the_gap_below_the_block_sits_on_the_last_NOTE():
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Ориентация.")
        + P("* Гло сса.")
        + P("Следующий абзац.")))
    assert spacing_of(out, "* Гло")["after"] == "160", "8pt under the block"
    assert spacing_of(out, "Следующий")["before"] == "0", (
        "the resuming paragraph is zeroed, so the gap is 8pt and not 8pt "
        "plus whatever it already carried")


def test_a_blank_paragraph_INSIDE_the_block_is_not_where_the_gap_goes():
    """`block[-1].tag == W + "p"` asks whether the block ENDS with a
    paragraph — whether the table has a note under it. Asked of
    `block[0]` it answers about the caption instead, which is a
    paragraph in nearly every block there is.

    The two part company on a note-less table whose caption is followed
    by the blank paragraph Word writers leave there: the gap then lands
    on that blank, between the caption and its own table, and the
    paragraph that resumes after the table gets none."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + P("") + TBL("шапка")
        + P("Следующий абзац.")))

    assert spacing_of(out, "Следующий")["before"] == "160", (
        "the gap sits under the table, on the paragraph that resumes")
    assert spacing_of(out, "Таблица 1.")["after"] == "40", "the caption's 2pt"


def test_a_table_with_NO_note_puts_the_gap_on_the_next_paragraph():
    """A table cannot carry spacing — w:spacing is a paragraph property —
    so this is the only place the gap can live."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Следующий абзац.")))
    assert spacing_of(out, "Следующий")["before"] == "160"


def test_a_HEADING_after_a_block_keeps_its_own_spacing():
    """A heading's space-before belongs to its style. Overriding it here
    would leave the two headings that happen to follow a table sitting
    closer to the text above them than every other heading in the paper."""
    heading = ('<w:pPr><w:pStyle w:val="Heading2"/>'
               '<w:spacing w:before="280" w:after="80"/></w:pPr>')
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Ориентация.")
        + P("5.2. Источники данных", heading)))
    assert spacing_of(out, "Примечание.")["after"] == "160"
    assert spacing_of(out, "5.2.")["before"] == "280", "untouched"


def test_the_caption_is_single_spaced_with_two_points_under_it():
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок") + TBL("шапка")))
    sp = spacing_of(out, "Таблица 1.")
    assert sp["after"] == "40" and sp["line"] == "240"
    assert sp["lineRule"] == "auto"


def test_keepNext_lands_AFTER_pStyle_in_CT_PPr_order():
    """`_flag` inserted at index 0, which is right for pStyle and wrong for
    everything else — it put keepNext ahead of a pStyle already there. lint
    did not catch it: its CT_PPr check asks only that nothing which must
    precede w:rPr follows it."""
    styled = '<w:pPr><w:pStyle w:val="Caption"/></w:pPr>'
    out, _ = placement.place(parts(
        P("См. таблицу 1.")
        + P("Таблица 1. Заголовок", styled) + TBL("шапка")))
    kids = [x.tag.split("}")[-1] for x in ppr_of(out, "Таблица 1.")]
    assert kids.index("pStyle") < kids.index("keepNext")
    assert kids.index("keepNext") < kids.index("spacing")


def test_the_gap_looks_PAST_a_hoisted_bookmark_to_the_next_paragraph():
    """Word hoists a table's bookmark to body level, so the element after a
    block is usually the NEXT table's bookmarkStart, not its caption. A rule
    that only inspects `getnext()` then does nothing, silently — which is how
    DSI's таблица 7 caption kept the before-spacing this rule zeroes."""
    out, _ = placement.place(parts(
        P("См. таблицу 1 и таблицу 2.")
        + P("Таблица 1. Первая") + TBL("a")
        + P("Примечание. Первое.")
        + '<w:bookmarkStart w:id="9" w:name="Таблица2"/>'
        + P("Таблица 2. Вторая") + TBL("b")
        + '<w:bookmarkEnd w:id="9"/>'),
        move=False)
    assert spacing_of(out, "Примечание. Первое")["after"] == "160"
    assert spacing_of(out, "Таблица 2.")["before"] == "0", (
        "the next block's caption was found past the hoisted bookmark")


# --- the run of 2026-08-20: 9.6 % (41/426), the package's worst -------


def test_a_caption_with_NO_TABLE_does_not_end_the_walk():
    """`continue`, on the caption whose table is missing. A paper gets
    one by deleting a table and leaving its caption behind, or by
    numbering a figure caption "Таблица" — and `break` there abandons
    every table further down the document, silently: the report lists
    the ones it found, and the ones it never reached are not mentioned
    at all."""
    out, rep = placement.place(parts(
        P("См. таблицу 2.")
        + P("Таблица 1. Заголовок без таблицы")
        + P("Проза.")
        + P("Таблица 2. Заголовок") + TBL("шапка")))

    assert [pl.number for pl in rep.placements] == [2]
    assert order(out)[:3] == ["p:См. таблицу 2.", "p:Таблица 2. Заголовок",
                              "tbl:шапка"]


def test_a_table_on_its_MENTIONS_OWN_SHEET_is_not_a_problem():
    """`drift > max_drift` read as `is not`. Zero drift is the outcome
    the whole pass is FOR — the table landed on the sheet that mentions
    it — and inequality reports it as a problem needing a hand. The
    boundary case (drift == limit) is pinned above and agrees with
    either reading; this is the one that does not."""
    def render(_parts):
        return ["См. таблицу 1. Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=render, max_drift=1)

    assert rep.placements[0].drift == 0
    assert rep.problems == [], rep.problems


def test_properties_are_inserted_FIRST_not_before_the_last_child():
    """`insert(0, ...)` for both `w:trPr` and `w:pPr`. CT_Row and CT_P
    put their properties first, and Word rejects a row or a paragraph
    that states them anywhere else — but a fixture whose row has one
    cell and whose paragraph has one run cannot see the difference:
    `insert(-1)` and `insert(0)` are the same position there.

    Two cells and two runs are what a table out of a paper has — and
    two rows: the last row's paragraphs are not bound, so nothing is
    written into them and no `w:pPr` is made for one that has none."""
    row = ("<w:tr><w:tc><w:p><w:r><w:t>a</w:t></w:r>"
           "<w:r><w:t>b</w:t></w:r></w:p></w:tc>"
           "<w:tc><w:p><w:r><w:t>c</w:t></w:r></w:p></w:tc></w:tr>")
    body = body_of(parts(P("Таблица 1. Заголовок")
                         + f"<w:tbl>{row}{row}</w:tbl>"))

    placement.keep_together(list(body))

    tr = tbl_of(body).find(NS + "tr")
    assert tr is not None
    assert [etree.QName(c).localname for c in tr] == ["trPr", "tc", "tc"]
    para = tr.find(NS + "tc/" + NS + "p")
    assert para is not None
    assert [etree.QName(c).localname for c in para] == ["pPr", "r", "r"]


def test_a_body_LONGER_than_the_int_cache_walks_off_neither_end():
    """Two identity comparisons against `len(kids)`, one per loop in
    `_blocks`. CPython caches the integers up to a bound, so `j is
    len(kids)` answers the same as `j == len(kids)` for every short
    fixture in this file — and differently for a manuscript whose body
    runs past it. The bound moves — 256 through 3.14, 1024 on 3.15, which
    is why the body is `PAST_THE_INT_CACHE` paragraphs long, measured
    rather than written down; at three hundred children 3.15 let both
    pass. Past it the guard stops firing and the walk indexes off the end
    of the list.

    Both loops reach the end of the body under an ordinary shape: a
    caption at the very bottom with its table lost, and a table that IS
    the last thing in the document. The first is a deleted table's
    caption left behind; the second is an appendix."""
    prose = "".join(P(f"Прозаический абзац {i}.")
                    for i in range(PAST_THE_INT_CACHE))

    ends_with_caption = parts(P("См. таблицу 1.") + prose
                              + P("Таблица 1. Заголовок"))
    _out, rep = placement.place(ends_with_caption)
    assert rep.placements == []

    ends_with_table = parts(P("См. таблицу 1.") + prose
                            + P("Таблица 1. Заголовок") + TBL("шапка"))
    out, rep = placement.place(ends_with_table)
    assert [pl.number for pl in rep.placements] == [1]
    assert order(out)[:3] == ["p:См. таблицу 1.", "p:Таблица 1. Заголовок",
                              "tbl:шапка"]


def test_a_table_OWN_PAGE_fixed_is_not_reported_as_still_splitting():
    """The second measurement, after the fix. The table's end is searched
    from the table's own first row, never from the top of the document,
    where a row's value quoted in the prose matches first. That was
    `_sheet_of(..., start=pl.caption_sheet - 1)` until `_locate` replaced
    it, and the arithmetic readings of that expression each put the start
    somewhere else: `% 1` and `& 1` at the top of the document, `* 1` one
    sheet LATE, where the row on the caption's own sheet is no longer
    visible and the answer is None.

    Every one of them turns a table that own_page FIXED into a problem
    line — "still splits across sheets 2-1", or 2-None. The paper then
    says a table nothing can fix is unfixed, about the one table the
    module just fixed.

    The renderer answers differently on the two calls because the
    document CHANGED between them; a fixture whose render is constant
    cannot see this branch at all."""
    calls: list[int] = []

    def render(_parts):
        calls.append(1)
        if len(calls) == 1:
            return ["См. таблицу 1. строка обсуждается ниже.",
                    "Таблица 1. Заголовок шапка", "строка"]
        return ["См. таблицу 1. строка обсуждается ниже.",
                "Таблица 1. Заголовок шапка строка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1. строка обсуждается ниже.")
              + P("Таблица 1. Заголовок") + TBL("шапка", "строка")),
        render=render)

    pl = rep.placements[0]
    assert len(calls) == 2, "the fix has to be measured again"
    assert pl.own_page is True
    assert (pl.caption_sheet, pl.last_sheet) == (2, 2)
    assert pl.split is False
    assert rep.problems == [], rep.problems


def test_a_hoisted_bookmark_travels_from_an_EVEN_index_too():
    """`kids[head - 1]`, the walk back over the bookmarks Word hoists to
    body level. Read as `kids[head ^ 1]` it walks FORWARD whenever the
    caption sits at an even index — xor with 1 is minus one for an odd
    number and PLUS one for an even one — and the bookmark is left
    where it stood while the caption moves off, which is the inverted
    bookmark this loop exists to prevent.

    The test above has its caption at index 3, where the two readings
    agree. This one puts it at index 2."""
    body = (P("См. таблицу 1.")
            + '<w:bookmarkStart w:id="9" w:name="Таблица1"/>'
            + P("Таблица 1. Заголовок") + TBL("шапка")
            + '<w:bookmarkEnd w:id="9"/>'
            + P("Следующий абзац."))

    out, _rep = placement.place(parts(body))

    kids = list(body_of(out))
    names = [etree.QName(el).localname for el in kids]
    assert names.index("bookmarkStart") < names.index("tbl"), names
    assert names.index("bookmarkStart") < names.index("bookmarkEnd")
    assert names == ["p", "bookmarkStart", "p", "tbl", "bookmarkEnd", "p"]


def test_a_mention_in_an_EARLIER_section_is_refused_too():
    """`here != there`, read as `>`. The guard is about crossing a
    section boundary, and a boundary has two sides: `>` refuses the
    table that sits AFTER its mention and moves the one that sits
    before it — into another section, which is what the message beside
    it says must not happen. A table in the body mentioned from an
    appendix is the ordinary shape of that."""
    section_end = ('<w:p><w:pPr><w:sectPr>'
                   '<w:pgSz w:w="11906" w:h="16838"/></w:sectPr></w:pPr>'
                   "<w:r><w:t>Конец первого раздела.</w:t></w:r></w:p>")
    body = (P("Таблица 1. Заголовок") + TBL("шапка") + section_end
            + P("См. таблицу 1 в основном тексте."))

    out, rep = placement.place(parts(body))

    assert rep.placements[0].moved is False
    assert any("another section" in x for x in rep.problems), rep.problems
    assert order(out)[:2] == ["p:Таблица 1. Заголовок", "tbl:шапка"]


def test_a_report_says_NOTHING_was_spaced_when_nothing_was():
    """`Placement.spaced` defaults to False because only the branch
    that spaces a block sets it. Defaulted the other way the summary
    line reads "1 spaced" for a run called with `space=False` — the
    same shape as `house`'s width flag, one module over."""
    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок")
              + TBL("шапка")), space=False)

    assert rep.placements[0].spaced is False
    assert "0 spaced" in rep.format().splitlines()[0]


def test_the_report_quotes_SEVENTY_characters_of_the_mention():
    """`anchor_text` is what a caller prints to say WHICH sentence the
    table was anchored to — the paragraph a paper's own script names in
    its log. Seventy characters is a line; a mention runs longer than
    that whenever it is a real sentence."""
    long_mention = ("Как показано в таблице 1, доля занятых в сельском "
                    "хозяйстве снижается во всех регионах выборки.")
    assert len(long_mention) > 71

    _out, rep = placement.place(
        parts(P(long_mention) + P("Таблица 1. Заголовок") + TBL("шапка")))

    assert rep.placements[0].anchor_text == long_mention[:70]
    assert len(rep.placements[0].anchor_text) == 70


def test_a_TABLE_that_mentions_the_table_is_not_the_anchor():
    """`if el.tag != W + "p" or id(el) in owned: continue`. Read as an
    identity — `el.tag is W + "p"`, which is False for every element,
    since the right-hand side is a fresh concatenation — the guard
    collapses to the `owned` half and a `w:tbl` becomes eligible.

    A layout table with no caption is not owned by any block, and a
    note row that says "См. таблицу 1" is an ordinary thing to write
    inside one. The table would then be anchored to a TABLE rather than
    to the sentence that introduces it — moved above the prose that
    mentions it, which is the opposite of the whole pass."""
    body = (P("Прочая проза.")
            + TBL("См. таблицу 1.")            # a layout table, uncaptioned
            + P("См. таблицу 1 в тексте.")     # the mention
            + P("Таблица 1. Заголовок") + TBL("шапка"))

    out, rep = placement.place(parts(body))

    assert rep.placements[0].anchor_text.startswith("См. таблицу 1 в тексте")
    assert order(out) == ["p:Прочая проза.", "tbl:См. таблицу 1.",
                          "p:См. таблицу 1 в тексте.",
                          "p:Таблица 1. Заголовок", "tbl:шапка"]


def test_the_row_and_the_MENTION_are_matched_on_forty_characters_too():
    """The caption's cut has a test; the other two keys — the last row,
    found now by `_locate`, and the mention, by `_sheet_of` — did not.
    All three are cut for the same reason — a
    renderer lays text out its own way, and the tail is where a line
    break or a hyphenation lands — and cutting longer turns "found on
    sheet 2" into "not found", which reads as a table that split
    (`last_sheet`) or a mention nobody can locate (`drift is None`).

    Both needles here agree with the render for forty characters and
    diverge after it."""
    mention = "См. таблицу 1, где занятость населения по возрасту и полу"
    last_row = "Итого по всем регионам выборки за периоды наблюдения"
    caption = "Таблица 1. Заголовок"
    assert mention[40].strip() and last_row[40].strip(), "cut mid-word"

    def render(_parts):
        return [mention[:40] + " ...перенос",
                caption + " шапка " + last_row[:40] + " ...перенос"]

    _out, rep = placement.place(
        parts(P(mention) + P(caption) + TBL("шапка", last_row)),
        render=render)

    pl = rep.placements[0]
    assert (pl.mention_sheet, pl.caption_sheet, pl.last_sheet) == (1, 2, 2)
    assert pl.drift == 1 and pl.split is False
    assert rep.problems == [], rep.problems


# --- the argued half of placement's 41 ---------------------------------
#
# Thirty-five are left after the six tests above, and most of them are
# ONE argument: a tag test standing in front of a structural lookup
# that answers empty for the wrong element anyway.
#
# `_section_ends` reads `el.tag == W + "p" and el.find("pPr/sectPr")`.
# Read as `>=` it also admits `w:tbl` and `w:sectPr`; read as `<=`,
# `w:bookmarkStart` — and none of them HAS a `pPr/sectPr` child, so the
# second half of the condition answers the same. `own_page`'s
# `e.tag == W + "tbl"` generator read as `is not` admits every element
# in the block, and `findall(W + "tr")` answers `[]` for all of them
# except the table it was already going to find. `space_block`'s three
# `following.tag == W + "p"` tests guard a `find("pPr/pStyle")` that is
# None for a table.
#
# The tag test is a fast path, not a decision. Where it IS a decision —
# `_blocks`' `el.tag != W + "p"` in front of the caption match, and
# `_anchor`'s in front of the mention match — a mutant reads a TABLE's
# text as a caption or a mention, which needs a table whose own text
# matches the pattern. Those are named here rather than argued: a note
# row reading "см. таблицу 2" is a real thing to write, and no fixture
# in this file has one.
#
# Also argued and checked: `already = anchor.getnext() is block[0]` read
# as `==`. lxml elements define no `__eq__`, so equality IS identity.
#
# The not-worked list is empty. It held twelve entries this afternoon
# and every one of them came off it: the three arithmetic readings of
# the re-measure's start index, `Placement.spaced`, `here != there`,
# `_anchor`'s tag guard, and the four `[:40]` match keys — pinned by a
# render that agrees with the block for forty characters and diverges
# after, which is the shape the caption test already had.
#
# (Three other entries were on this list and came off it the same
# afternoon: `pl.caption_sheet - 1`, `Placement.spaced`'s default, and
# `here != there`. A list of what is not done is worth keeping for that
# reason — it is the next round's starting point, and it shrinks.)


# --------------------------------------------------- the exhibit block ---
#
# AFI moved four figures to the appendix on 2026-08-19 by hand-rolling
# the span, and the span was wrong: two landscape orientations and eight
# footer parts went with it. Every word survived, so the caption
# inventory balanced, the text diff was clean and a 560-check verifier
# passed. `validate` caught it on a count nobody read.

DRAW = "<w:p><w:r><w:drawing/></w:r></w:p>"
LANDSCAPE = ('<w:p><w:pPr><w:sectPr><w:pgSz w:orient="landscape"/>'
             "</w:sectPr></w:pPr></w:p>")


def test_a_FIGURE_block_carries_the_paragraph_that_looks_empty():
    """That paragraph is the section break, and for the wide panels the
    section it ends is the landscape one. Read as a spacer and left
    behind, the figure lands in a portrait section."""
    block = placement.exhibit_block(
        parts(P("Prose before.") + P("Figure 5. Lorenz curves") + DRAW
              + P("Source: World Bank.") + LANDSCAPE + P("Prose after.")),
        "Figure 5.")

    assert len(block.elements) == 4, [e.tag for e in block.elements]
    assert block.ends_a_section
    assert block.caption == "Figure 5. Lorenz curves"


def test_a_TABLE_block_is_the_same_walk_it_always_was():
    """The rule generalises by one clause — the exhibit's body is a
    `w:tbl` OR a paragraph holding a drawing — and must not change what
    a table's block has always been."""
    block = placement.exhibit_block(
        parts(P("Prose.") + P("Table 3. Counts") + TBL("a")
              + P("Source: mine.") + P("Prose resumes here.")),
        "Table 3.")

    assert [e.tag.split("}")[1] for e in block.elements] == ["p", "tbl", "p"]
    assert not block.ends_a_section


def test_the_block_takes_the_bookmarks_WORD_HOISTED_in_front_of_it():
    """Word puts a table's bookmarkStart at body level, before the
    caption. Leaving it behind inverts the bookmark, and `audit_links`
    reports nothing — it checks pairing, not order."""
    block = placement.exhibit_block(
        parts(P("Prose.") + '<w:bookmarkStart w:id="1" w:name="Table3"/>'
              + '<w:bookmarkEnd w:id="1"/>'
              + P("Table 3. Counts") + TBL("a")),
        "Table 3.")

    assert [e.tag.split("}")[1] for e in block.elements] == [
        "bookmarkStart", "bookmarkEnd", "p", "tbl"]


def test_a_block_whose_OWN_PAGE_comes_from_the_one_before_says_so():
    """No `pageBreakBefore` anywhere: the figure gets its own page only
    because the block in front ends a section. Moved somewhere with
    nothing in front, it shares a page with whatever it lands under."""
    block = placement.exhibit_block(
        parts(P("Prose.") + LANDSCAPE + P("Figure 5. Curves") + DRAW),
        "Figure 5.")

    assert block.shares_a_page


def test_a_block_with_its_OWN_page_break_does_not():
    brk = "<w:pPr><w:pageBreakBefore/></w:pPr>"
    block = placement.exhibit_block(
        parts(P("Prose.") + LANDSCAPE + P("Figure 5. Curves", brk) + DRAW),
        "Figure 5.")

    assert not block.shares_a_page


def test_the_LAST_block_in_the_body_says_so():
    """Moving it leaves the body-level sectPr governing no content, and
    an empty final section renders as a blank page. The last block's
    geometry has to be promoted into the body sectPr instead."""
    last = placement.exhibit_block(
        parts(P("Prose.") + P("Figure 5. Curves") + DRAW), "Figure 5.")
    middle = placement.exhibit_block(
        parts(P("Prose.") + P("Figure 5. Curves") + DRAW + P("After.")),
        "Figure 5.")

    assert last.last_in_body
    assert not middle.last_in_body


def test_a_caption_that_is_ONLY_its_label_is_still_a_caption():
    """The title often sits in the next paragraph, which leaves a
    caption whose whole text is "Figure 1." — and the pattern was
    matched against STRIPPED text while ending in `\\s`, so the strip
    took the one character it needed. `exhibit_block` refused a real
    caption ("a mention of it in prose is not one") and `_beside` could
    not see such a caption standing between a table and another.
    """
    block = placement.exhibit_block(
        parts(P("Prose.") + P("Figure 1.") + DRAW + P("Source: mine.")),
        "Figure 1.")

    assert block.caption == "Figure 1."
    assert len(block.elements) == 3, [e.tag for e in block.elements]


def test_a_MENTION_of_the_caption_in_prose_is_not_a_caption():
    """A caption OPENS its paragraph. Taking a mention would return a
    span of prose and a caller would move it."""
    with pytest.raises(placement.PackageError, match="OPENS its paragraph"):
        placement.exhibit_block(
            parts(P("As Figure 5. shows, it rises.")), "Figure 5.")


def test_a_caption_with_NOTHING_under_it_is_refused():
    """This returns an exhibit's span. A caption over prose is a
    numbering defect for `crossrefs` to report, not a block to move."""
    with pytest.raises(placement.PackageError, match="no table or image"):
        placement.exhibit_block(
            parts(P("Figure 5. Curves") + P("Just prose here.")), "Figure 5.")


def test_TWO_captions_containing_the_string_are_refused():
    with pytest.raises(placement.PackageError, match="2 caption paragraphs"):
        placement.exhibit_block(
            parts(P("Figure 5. Curves") + DRAW
                  + P("Figure 5. Curves again") + DRAW), "Figure 5.")


def test_a_caption_written_INSIDE_A_TABLE_is_not_the_caption_paragraph():
    """Some papers put the caption in a one-cell table above the
    exhibit, so the string "Table 3." is inside a `w:tbl` as well. The
    caption is a PARAGRAPH; reading the table as one makes the block
    start at the wrong element and swallow the caption's own table."""
    boxed = ("<w:tbl><w:tr><w:tc>" + P("Table 3. Distribution")
             + "</w:tc></w:tr></w:tbl>")
    block = placement.exhibit_block(
        parts(P("Prose.") + boxed + P("Table 3. Distribution")
              + TBL("a") + P("Prose after.")),
        "Table 3.")

    assert [e.tag.split("}")[1] for e in block.elements] == ["p", "tbl"]
    assert block.elements[1].findall(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}tr")


def test_exhibit_block_steps_over_the_BLANKS_under_a_caption():
    """Word leaves them behind constantly — a spacer someone typed, an
    empty paragraph left by a deletion. The exhibit is still the
    caption's, and the blanks travel with it."""
    block = placement.exhibit_block(
        parts(P("Prose.") + P("Table 3. Distribution") + P("") + P("")
              + TBL("a") + P("Prose after.")),
        "Table 3.")

    assert [e.tag.split("}")[1] for e in block.elements] == [
        "p", "p", "p", "tbl"]


def test_a_blank_paragraph_before_a_FIGURE_is_stepped_over_too():
    """The drawing clause and the table clause are one rule."""
    block = placement.exhibit_block(
        parts(P("Prose.") + P("Figure 5. Curves") + P("") + DRAW),
        "Figure 5.")

    assert len(block.elements) == 3, [e.tag for e in block.elements]


def test_a_block_never_absorbs_the_NEXT_exhibits_image():
    """An image is a paragraph with no text, and both walks here read
    "no text" as "a spacer": the table's block took the next figure's
    picture with its notes, and `place` then moved it. Aging_Well's Box 1
    and Figure 1, found by the code review of repack's copy of the walk.
    """
    doc = parts(P("См. таблицу 1.") + P("Прочая проза.")
                + P("Таблица 1. Заголовок") + TBL("шапка")
                + P("Примечание. Что-то.") + DRAW + P("Figure 1. Cap")
                + P("After."))

    out, _ = placement.place(dict(doc))
    block = placement.exhibit_block(doc, "Таблица 1.")

    assert order(out) == ["p:См. таблицу 1.", "p:Таблица 1. Заголовок",
                          "tbl:шапка", "p:Примечание. Что-то.",
                          "p:Прочая проза.", "p:", "p:Figure 1. Cap",
                          "p:After."]
    assert [e.tag.split("}")[1] for e in block.elements] == ["p", "tbl", "p"]


def test_exhibit_block_reads_a_figure_captioned_UNDER_its_image():
    """Aging_Well's and Parental_style's figures: image, hoisted
    bookmark, caption. The forward-only walk refused every one of them
    ("no table or image under it"), and each paper hand-rolled the span.
    """
    block = placement.exhibit_block(
        parts(P("Prose.") + DRAW + '<w:bookmarkStart w:id="1" w:name="F1"/>'
              + P("Figure 1. From resources") + P("") + P("After.")),
        "Figure 1.")

    assert [e.tag.split("}")[1] for e in block.elements] == [
        "p", "bookmarkStart", "p", "p"]
    assert block.caption == "Figure 1. From resources"


# `exhibit_block`'s remaining survivors from the 2026-08-21 round,
# argued rather than pinned:
#
# `el.tag == W + "p"` -> `<= W + "p"` in the caption walk. Body-level
# elements are `w:p`, `w:tbl`, `w:bookmarkStart`/`End` and `w:sectPr`,
# and of those only `p` sorts at or below "p" — a `w:tbl` sorts ABOVE
# it, and a bookmark carries no text for the caption test to find. The
# `is not` spelling of the same line is a different question and IS
# pinned, by the boxed-caption test above.
#
# `heads[0]` -> `heads[-1]`: reached only when exactly one paragraph
# opens with the caption, because two is refused three lines earlier.
#
# `if j >= len(kids)` -> `== len(kids)` and `while k < len(kids)` ->
# `!= len(kids)`: both indices are stepped by one from inside the
# bounds, so they meet the length exactly and never pass it.
#
# `_ends_section`'s `el.tag == W + "p"` -> `is not`: `W + "p"` builds a
# new string on every call, so the identity test is always True and the
# answer falls to the `pPr/sectPr` lookup — which no element other than
# a paragraph has as a direct child.


# --- tables with COLUMNS ------------------------------------------------
#
# `TBL` above builds one cell per row, and that is why the render path
# looked like it worked for so long: a single-column table has no cell
# boundary to lose. `_text` joins every `w:t` under an element with
# nothing between them, so a real row came out
# `'Social connectednessNussbaum Affiliation'` while the page reads
# `'Social connectedness Nussbaum Affiliation'` — the needle never
# matched, `last_sheet` stayed None, and None is not split, so no
# escalation, with `rendered` still True (Aging_Well, 2026-08-24).


def WIDE(*rows: tuple[str, ...]) -> str:
    """A table whose rows have more than one cell."""
    out = []
    for cells in rows:
        tcs = "".join(f"<w:tc><w:p><w:r><w:t>{c}</w:t></w:r></w:p></w:tc>"
                      for c in cells)
        out.append(f"<w:tr>{tcs}</w:tr>")
    return f"<w:tbl>{''.join(out)}</w:tbl>"


def test_a_MULTI_COLUMN_table_that_splits_is_found_and_given_its_own_page():
    """The row text only matches the page when the cells are separated,
    which is what the fixtures above never asked for."""
    calls = []

    def render(_parts):
        calls.append(1)
        if len(calls) == 1:
            return ["See table 1. Table 1. Heading Capability Source",
                    "Social connectedness Affiliation 0.42"]
        return ["See table 1.",
                "Table 1. Heading Capability Source "
                "Social connectedness Affiliation 0.42"]

    out, rep = placement.place(
        parts(P("See table 1.") + P("Table 1. Heading")
              + WIDE(("Capability", "Source"),
                     ("Social connectedness", "Affiliation", "0.42"))),
        render=render)

    pl = rep.placements[0]
    assert pl.last_sheet is not None, "the last row was never located"
    assert pl.own_page, rep.format()
    assert not pl.unmeasured
    assert len(calls) == 2
    assert out is not None


def test_a_table_whose_END_is_not_on_any_sheet_says_so_instead_of_whole():
    """`split` has two states and a `None` `last_sheet` falls into the
    wrong one: not split, therefore whole, therefore nothing to fix —
    while `rendered` stays True, which is the report's own claim that
    the fit was measured. A check watching a proxy, and the proxy
    agreed."""
    def render(_parts):
        # the caption is on the page; the table's last row is not
        return ["See table 1. Table 1. Heading"]

    _out, rep = placement.place(
        parts(P("See table 1.") + P("Table 1. Heading")
              + WIDE(("Capability", "Source"), ("Nothing", "Rendered"))),
        render=render)

    pl = rep.placements[0]
    assert pl.unmeasured and not pl.split
    assert "END NOT FOUND" in rep.format(), rep.format()
    assert any("UNMEASURED" in p for p in rep.problems), rep.problems
    assert not pl.own_page, "nothing to escalate on a fit nobody measured"


def test_a_single_column_table_still_measures_as_it_did():
    """The shape that worked, and the reason the defect above hid: with
    one cell per row there is no separator to lose, so the old probe and
    the new one read the same string."""
    def render(_parts):
        return ["See table 1.", "Table 1. Heading head row"]

    _out, rep = placement.place(
        parts(P("See table 1.") + P("Table 1. Heading") + TBL("head", "row")),
        render=render)

    pl = rep.placements[0]
    assert pl.caption_sheet == 2 and pl.last_sheet == 2
    assert not pl.split and not pl.unmeasured


# --- the rule read BACK ------------------------------------------------
#
# `keep_together` writes cantSplit on every row, keepNext on every row
# but the last, and keepNext on the caption. Nothing audited for its
# ABSENCE: `refstyle` has `audit` beside its writers and the table rules
# had no equivalent, so the rule was enforceable only by remembering to
# run a writer. Aging_Well's Table 1 was hand-typed and dropped in
# whole, so no build ever styled it, and eight rounds of green gates
# went by while it straddled sheets 8 and 9.


def test_a_hand_typed_table_breaks_all_three_halves_of_the_rule():
    """The state a paper is really in when nobody has run a writer over
    it: no cantSplit anywhere, no keepNext binding the rows, and a
    caption that does not keep with its table."""
    report = placement.audit(parts(
        P("See table 1.") + P("Table 1. Heading")
        + WIDE(("Capability", "Source"), ("Health", "Nussbaum"))))

    kinds = sorted(f.kind for f in report.findings)
    assert kinds == ["caption unbound", "row may split", "row unbound"]
    assert not report.ok
    assert not report.rendered


def test_the_auditor_agrees_with_the_WRITER_it_reads_back():
    """The round trip is the point. An audit that disagreed with
    `place` would be a second opinion about the house rule, and the
    module would then have two."""
    raw = parts(P("See table 1.") + P("Table 1. Heading")
                + WIDE(("Capability", "Source"), ("Health", "Nussbaum")))

    styled, _ = placement.place(dict(raw))

    assert placement.audit(styled).ok, placement.audit(styled).format()


def test_a_property_switched_OFF_is_not_a_property_kept():
    """`<w:cantSplit w:val="false"/>` is the rule being declined, and
    reading a present element as a kept rule is how an audit comes back
    green over a document that says the opposite."""
    off = ('<w:tbl><w:tr><w:trPr><w:cantSplit w:val="false"/></w:trPr>'
           "<w:tc><w:p><w:r><w:t>a</w:t></w:r></w:p></w:tc></w:tr></w:tbl>")

    report = placement.audit(parts(P("See table 1.")
                                   + P("Table 1. Heading") + off))

    assert any(f.kind == "row may split" for f in report.findings), \
        report.format()


def test_with_a_RENDERER_it_reports_what_actually_straddles():
    """The markup question is the one that PREVENTS a split. This is the
    one that catches a table too tall to fit at all, which no property
    can save."""
    def render(_parts):
        return ["See table 1. Table 1. Heading Capability Source",
                "Health Nussbaum"]

    report = placement.audit(
        parts(P("See table 1.") + P("Table 1. Heading")
              + WIDE(("Capability", "Source"), ("Health", "Nussbaum"))),
        render=render)

    assert report.rendered
    (straddle,) = [f for f in report.findings if f.kind == "straddles"]
    assert "sheet 1" in straddle.detail and "sheet 2" in straddle.detail


def test_a_table_the_render_cannot_LOCATE_is_said_so_not_passed():
    """The same third state `place` needed: a caption found and an end
    not found is unmeasured, and silence about it is a gate reporting
    that it checked."""
    def render(_parts):
        return ["See table 1. Table 1. Heading"]

    report = placement.audit(
        parts(P("See table 1.") + P("Table 1. Heading")
              + WIDE(("Capability", "Source"), ("Health", "Nussbaum"))),
        render=render)

    assert any(f.kind == "end not found" for f in report.findings), \
        report.format()


def rendered(report):
    """The findings only a render can make."""
    return [f for f in report.findings
            if f.kind in ("straddles", "end not found")]


#: HCW's shape: two tables opening on the SAME header row
HEAD = ("Country", "Year", "Rate")
QUOTED = "Table 2. Trends in mortality rates"
QUOTING = parts(P(f"As {QUOTED} shows, rates fell.")
                + P("Table 1. Levels") + WIDE(HEAD, ("Serbia", "2017", "0.03"))
                + P(QUOTED) + WIDE(HEAD, ("Sweden", "2017", "0.02")))


def test_a_caption_QUOTED_in_earlier_prose_is_not_where_its_table_starts():
    """HCW, measured on a render: the prose on sheet 13 quotes the full
    captions of Tables 6 and 7, and the first sheet carrying a caption's
    text was taken as its table's. Both tables sat whole on their own
    sheets and read "starts on sheet 13 and ends on sheet 29" — exit 2
    from `fit --render --check`, and `place` giving each a page break.
    Both tables here open on one header row, as five of HCW's do, so the
    row alone cannot say which table it is."""
    def render(_parts):
        return [f"As {QUOTED} shows, rates fell.",
                "Table 1. Levels Country Year Rate Serbia 2017 0.03",
                "prose", "prose",
                f"{QUOTED} Country Year Rate Sweden 2017 0.02"]

    assert rendered(placement.audit(QUOTING, render=render)) == []

    _out, rep = placement.place(QUOTING, render=render, move=False)
    table2 = next(p for p in rep.placements if p.number == 2)
    assert (table2.caption_sheet, table2.last_sheet) == (5, 5)
    assert not table2.own_page, "a whole table must not be given a page"


def test_a_QUOTED_caption_does_not_hide_the_straddle_of_the_real_one():
    """The other half, so the fix cannot pass by reporting less:
    LE_trends' real straddles have to survive it."""
    def render(_parts):
        return [f"As {QUOTED} shows, rates fell.",
                "Table 1. Levels Country Year Rate Serbia 2017 0.03",
                "prose",
                f"{QUOTED} Country Year Rate",
                "Sweden 2017 0.02"]

    (straddle,) = rendered(placement.audit(QUOTING, render=render))
    assert straddle.number == 2
    assert straddle.detail == "it starts on sheet 4 and ends on sheet 5"


def test_a_row_Word_WRAPPED_inside_its_cell_is_found_on_its_sheet():
    """LE_trends, measured: Table 1 ends on a narrow cell holding
    `Japan 1966-2000 (34y)`, and the page text reads `Japan 1966-` then
    `2000 (34y)`. Collapsing whitespace kept that break as a space the
    markup does not have; the table sat whole on sheet 4 and was reported
    UNMEASURED."""
    doc = parts(P("Table 1. Duration")
                + WIDE(("Start", "N", "Longest"),
                       ("70-75", "8", "Japan 1966-2000 (34y)")))

    def render(_parts):
        return ["prose", "prose", "prose",
                "Table 1. Duration\nStart \nN \nLongest \n70-75 \n8 \n"
                "Japan 1966-\n2000 (34y) \n"]

    assert rendered(placement.audit(doc, render=render)) == []


def test_a_BLANK_last_row_is_not_an_end_the_render_cannot_find():
    """A probe of nothing is found on no sheet, so a whole table whose
    last row is empty was reported UNMEASURED: exit 2 on a healthy
    document."""
    doc = parts(P("Table 1. Heading")
                + WIDE(("Capability", "Source"), ("Health", "Nussbaum"),
                       ("", "")))

    def render(_parts):
        return ["prose", "prose",
                "Table 1. Heading Capability Source Health Nussbaum"]

    assert rendered(placement.audit(doc, render=render)) == []


def test_a_caption_set_with_a_TAB_is_found_and_its_straddle_reported():
    """`w:t` carries no tab, so the caption reads `Table 1.Heading` in the
    markup and `Table 1. Heading` on the page, and was found on no sheet:
    no finding at all for a table that straddles."""
    doc = parts("<w:p><w:r><w:t>Table 1.</w:t><w:tab/><w:t>Heading</w:t>"
                "</w:r></w:p>"
                + WIDE(("Capability", "Source"), ("Health", "Nussbaum")))

    def render(_parts):
        return ["prose", "Table 1. Heading Capability Source",
                "Health Nussbaum"]

    (straddle,) = rendered(placement.audit(doc, render=render))
    assert straddle.detail == "it starts on sheet 2 and ends on sheet 3"


# --- the whole sweep of 2026-09-15 ------------------------------------
#
# 210 real survivors against dcbb6f7, most of them in `_locate`. The
# argued ones are in the claims file beside the round, not here.


def test_a_report_says_NOTHING_was_kept_together_when_fit_is_off():
    """`Placement.kept_together` defaults to False because only the
    branch that binds a block sets it — the shape `spaced` has, pinned
    above. Defaulted the other way, a run called with `fit=False`
    reports "1 kept together" over a table no property was written to,
    and a paper reads that as the fit having been handled."""
    out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок")
              + TBL("шапка")), fit=False)

    assert rep.placements[0].kept_together is False
    assert rep.format().splitlines()[0] == (
        "1 table(s): 0 moved, 0 kept together, 1 spaced, "
        "0 given their own page")
    assert tbl_of(body_of(out)).find(NS + "tr/" + NS + "trPr") is None


def test_the_FIT_REPORT_prints_its_head_and_every_finding_WHOLE():
    """`FitReport.format` had no test: every call to it in this file sat
    in an assertion MESSAGE, which is evaluated only when the assertion
    fails. So `[head] + findings` could be any operator — each of the
    eleven others raises TypeError on two lists — and the "markup only"
    tail could hang off the wrong condition, and nothing noticed. The
    unrendered report is what `fit --check` prints for a hand-typed
    table; a styled table measured whole has nothing to add to its head.
    """
    raw = parts(P("See table 1.") + P("Table 1. Heading")
                + WIDE(("Capability", "Source"), ("Health", "Nussbaum")))

    assert placement.audit(raw).format() == "\n".join([
        "1 table(s): 3 fit finding(s) — markup only; pass a renderer to "
        "see what STRADDLES",
        "  ! table 1 (Table 1. Heading): its caption does not keep with "
        "the table, so Word may leave the caption behind on the sheet "
        "above",
        "  ! table 1 (Table 1. Heading): 2 of 2 row(s) carry no "
        "cantSplit — a tall one will break ACROSS a page, mid-row",
        "  ! table 1 (Table 1. Heading): 1 row(s) do not keep with the "
        "row after — the table may break BETWEEN rows"])

    styled, _ = placement.place(dict(raw))
    whole = placement.audit(styled, render=lambda _p: [
        "See table 1.",
        "Table 1. Heading Capability Source Health Nussbaum"])
    assert whole.format() == "1 table(s): 0 fit finding(s)"


def test_an_EMPTY_fit_report_counts_no_tables():
    """`tables: int = 0`. `audit` always passes the count, so the default
    is what a caller gets who builds a report to fill in — the audits of
    several documents added up, say — and an empty report that says
    "1 table(s)" or "-1 table(s)" is a gate that miscounts."""
    report = placement.FitReport()

    assert report.ok
    assert report.format() == (
        "0 table(s): 0 fit finding(s) — markup only; pass a renderer to "
        "see what STRADDLES")


def test_a_BLOCK_and_a_FIT_FINDING_are_FROZEN():
    """Both are answers read after the tree they describe has moved on:
    a Block says what moving a span WOULD cost, and a finding is what a
    gate reported. Unfrozen, a caller that "fixes" a finding by editing
    it turns the report green without touching the document — and a
    finding stops being hashable, so two audits cannot be compared as
    sets."""
    import dataclasses

    doc = parts(P("Prose.") + P("Table 3. Counts") + TBL("a"))
    block = placement.exhibit_block(doc, "Table 3.")
    finding = placement.audit(doc).findings[0]

    for value in (block, finding):
        first = dataclasses.fields(value)[0].name
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(value, first, None)
    assert hash(finding) == hash(dataclasses.replace(finding))


def test_the_probe_is_the_SAME_forty_characters_repack_reads_with():
    """`_PROBE` sets how much of a caption, a row and a mention is looked
    for on a sheet, and `repack` finds the same exhibits on the same
    renders with a probe of its own. The tests beside `repack` and
    `pages` hold theirs equal to this one; held from this side as well,
    a probe changed here alone is caught by this module's own harness
    rather than by a suite that does not measure it."""
    from docxkit import repack

    assert placement._PROBE == repack._PROBE


def test_the_default_drift_limit_is_ONE_sheet():
    """`max_drift: int = 1` — the limit a paper gets without naming one.
    Every render test above passes it explicitly, so the default could
    be two, and a table two sheets past its mention would read as
    placed."""
    def render(_parts):
        return ["См. таблицу 1.", "x", "Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=render)

    assert rep.placements[0].drift == 2
    assert rep.problems == [
        "table 1: 2 sheets after its mention (limit 1) — place it by hand"]


def test_a_table_that_did_not_split_is_rendered_ONCE():
    """`fixed = False`: the second render is bought only by a page break
    this pass wrote. A render is Word laying out the whole document —
    minutes on a real paper — and started True, every call pays for two,
    the second measuring a document nothing changed."""
    calls: list[int] = []

    def render(_parts):
        calls.append(1)
        return ["См. таблицу 1. Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")),
        render=render)

    assert len(calls) == 1
    assert rep.placements[0].own_page is False


def test_a_whole_table_PAST_the_int_cache_neither_splits_nor_straddles():
    """`last_sheet != caption_sheet` in `split`, and `last != first` in
    the audit. Read as `is not`, each compares two sheet numbers computed
    apart — and CPython shares int objects only up to a bound, 256
    through 3.14 and 1024 on 3.15, so every table past it reads as split:
    `place` gives it a page break and reports "still splits across sheets
    N-N", and the audit calls a table that starts and ends on one sheet a
    straddle. A thesis with its appendix passes the first bound; the
    second makes the document rarer, not the defect gone, so the table
    sits on sheet `PAST_THE_INT_CACHE`, and `max_drift` lets it."""
    n = PAST_THE_INT_CACHE
    sheets = (["См. таблицу 1."] + ["проза"] * (n - 2)
              + ["Таблица 1. Заголовок шапка строка"])
    doc = parts(P("См. таблицу 1.") + P("Таблица 1. Заголовок")
                + TBL("шапка", "строка"))

    _out, rep = placement.place(doc, render=lambda _p: sheets, max_drift=n)

    pl = rep.placements[0]
    assert (pl.caption_sheet, pl.last_sheet) == (n, n)
    assert pl.split is False and pl.own_page is False
    assert rep.problems == [], rep.problems
    assert rendered(placement.audit(doc, render=lambda _p: sheets)) == []


def test_a_measurement_that_ENDS_BEFORE_it_begins_is_not_a_whole_table():
    """`split` is "the end is not on the caption's sheet", and an end
    read on an EARLIER sheet is a measurement gone wrong — the row
    matched in prose above the table, which the search from the caption
    exists to prevent. Read as `>`, that answer comes back "whole" and
    nothing escalates; as inequality it is a split, which is what the
    test of the search from the caption has always called it."""
    pl = placement.Placement(number=1, caption="Таблица 1.",
                             caption_sheet=5, last_sheet=4)

    assert pl.split is True


def test_exhibit_block_steps_over_XML_COMMENTS_in_the_body():
    """lxml gives a comment its Comment FUNCTION as a tag. `==` answers
    False for it, and an ordering does not answer at all: `<=` raises
    TypeError. The caption search reads every child of the body, so a
    comment — which Word never writes and a converter does — stops the
    call dead. `exhibits` keeps a comment in front of a caption as a
    marker, which makes it the Block's FIRST element, and the
    section-break test reads that one too."""
    block = placement.exhibit_block(
        parts("<!-- generated -->" + P("Prose.") + "<!-- figure -->"
              + P("Figure 5. Curves") + DRAW + P("Source: mine.")),
        "Figure 5.")

    assert block.caption == "Figure 5. Curves"
    assert [("comment" if isinstance(e, etree._Comment) else e.tag)
            for e in block.elements] == ["comment", NS + "p", NS + "p",
                                         NS + "p"]
    assert not block.ends_a_section and not block.shares_a_page
    assert block.last_in_body


def test_the_block_IN_FRONT_is_the_element_just_above_the_caption():
    """`kids[head - 1]`. Read as `kids[head >> 1]` it is the element
    halfway up the body, which is the one just above only while the
    caption sits at index one or two — where the tests above have it. At
    index three the readings part: one sees the section break directly
    in front, the other a paragraph further up, and each fixture here is
    wrong under one of them."""
    after_break = placement.exhibit_block(
        parts(P("Prose.") + P("More prose.") + LANDSCAPE
              + P("Figure 5. Curves") + DRAW), "Figure 5.")
    after_prose = placement.exhibit_block(
        parts(P("Prose.") + LANDSCAPE + P("More prose.")
              + P("Figure 5. Curves") + DRAW), "Figure 5.")

    assert after_break.shares_a_page
    assert not after_prose.shares_a_page


def test_exhibit_block_finds_a_caption_past_the_int_cache():
    """`x.caption_at == heads[0]`: two indices counted apart, `exhibit_block`'s
    own and `exhibits`', equal only by value. Read as `is`, they are one
    object up to the int cache's bound and two after it — 256 through
    3.14, 1024 on 3.15, hence `PAST_THE_INT_CACHE` paragraphs in front —
    so every caption past that body child has "no table or image beside
    it": the back half of any long paper."""
    prose = "".join(P(f"Prose {i}.") for i in range(PAST_THE_INT_CACHE))

    block = placement.exhibit_block(
        parts(prose + P("Figure 5. Curves") + DRAW + P("After.")),
        "Figure 5.")

    assert block.caption == "Figure 5. Curves"
    assert len(block.elements) == 2


def test_the_LAST_block_is_judged_by_its_LAST_element_not_its_second():
    """`content[-1] is block[-1]`. A caption and its image are two
    elements, and there `block[1]` IS `block[-1]` — the shape of the test
    above. A figure with its source line under it is three, and read as
    `block[1]` the block that ends the body says it does not, so nobody
    promotes its geometry and the move leaves a blank last page."""
    block = placement.exhibit_block(
        parts(P("Prose.") + P("Figure 5. Curves") + DRAW
              + P("Source: World Bank.")), "Figure 5.")

    assert len(block.elements) == 3
    assert block.last_in_body


def test_exhibit_block_never_answers_with_ANOTHER_captions_span():
    """`x.caption_at == heads[0]`, read as `>=`, takes the first exhibit
    captioned at or AFTER the paragraph asked about. The two agree
    wherever `exhibits` reads that paragraph as a caption too, and part
    company where it does not: a line break inside the number, "Table
    1-" and "A." — `_text` drops the break and sees a caption, `text_of`
    keeps it and sees prose. So the answer for Table 1-A is a REFUSAL,
    and the refusal is the guarantee: under `>=` the call answers with
    Table 2's span instead, which a caller would move.

    Written as a try/except/else asserting on either path, so whichever
    way the call went the test passed — and the `else` never ran, which
    means the assertion its name promised was never made (found by
    coverage over the test files, BACKLOG 2026-09-18). There is no
    fixture where the two readings differ AND a block comes back: they
    differ exactly where `==` finds nothing, so the raise IS the claim.
    Measured with `tools/can_it_fail.py`: this kills the `>=` mutant,
    and a happy-path version of the same name does not, because there
    the two readings agree.
    """
    doc = parts(P("Prose.")
                + "<w:p><w:r><w:t>Table 1-</w:t><w:br/>"
                "<w:t>A. Counts</w:t></w:r></w:p>" + TBL("a")
                + P("More prose.") + P("Table 2. Other") + TBL("b"))

    with pytest.raises(placement.PackageError, match=r"Table 1-A\."):
        placement.exhibit_block(doc, "Table 1-A.")


def test_a_table_of_PICTURES_under_a_caption_is_still_its_table():
    """The step over blanks under a caption asks `kids[j].tag == W + "p"`
    and whether the element has no text. A table whose cells hold only
    pictures has no text either: read as `is not` (true of every tag) the
    walk steps over the TABLE as though it were a blank paragraph, lands
    on the note, finds no table, and the caption is not a block at all."""
    pictures = ("<w:tbl><w:tr><w:tc><w:p><w:r><w:drawing/></w:r></w:p>"
                "</w:tc></w:tr></w:tbl>")

    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Карта") + pictures
        + P("Примечание. Картинки в ячейках.")))

    assert [p.moved for p in rep.placements] == [True]
    assert order(out) == [
        "p:Как показано в таблице 1, вс", "p:Таблица 1. Карта", "tbl:",
        "p:Примечание. Картинки в ячейк", "p:Совершенно другой абзац."]


#: the last child of every body Word writes: the final section's geometry
BODY_SECT = '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>'
COMMENT = "<!-- written by a converter -->"


@pytest.mark.parametrize("note", ["", P("Примечание. Что-то.")],
                         ids=["no note", "a note"])
def test_the_BODY_sectPr_after_the_last_table_is_left_alone(note):
    """A table at the end of the body has the body's `w:sectPr` as the
    next element, and three tag tests stand between it and a write.

    The note walk reads `kids[k].tag == W + "p"`: as `>=`, a sectPr sorts
    above "p", carries no text, and is absorbed into the block — which
    then "carries a section break" and is refused. The two gap branches
    read `following.tag == W + "p"`: as `>=` or `is not`, the sectPr is
    handed a `w:pPr` with spacing in it, which CT_SectPr has no place
    for. One branch runs under a note and the other without one, which
    is why there are two cases."""
    out, rep = placement.place(parts(
        P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")
        + note + BODY_SECT))

    assert rep.problems == [], rep.problems
    sect = body_of(out)[-1]
    assert sect.tag == NS + "sectPr"
    assert [etree.QName(c).localname for c in sect] == ["pgSz"]


def test_the_table_under_a_BOX_does_not_travel_as_its_body():
    """`if el.tag != W + "p": continue`, ahead of the caption match. A box
    is a TABLE whose first cell reads like a caption, and `exhibits`
    makes it an exhibit of its own rather than the caption of what comes
    next. Read as `is` (False for every tag, the right-hand side being a
    fresh string) or as `<` (False for `w:tbl`), the box's text is
    matched as a caption, the table under it becomes its body, and the
    data table is moved to the box's mention and given row properties
    nobody asked for."""
    box = WIDE(("Таблица 2. Памятка", "Проверьте источники."))

    out, _rep = placement.place(parts(
        P("См. таблицу 2.") + P("Разделитель.") + box + P("")
        + TBL("данные")))

    seq = order(out)
    assert seq[-1] == "tbl:данные"
    assert seq.index("p:Разделитель.") < len(seq) - 1
    data = body_of(out).findall(NS + "tbl")[-1]
    assert data.find(NS + "tr/" + NS + "trPr") is None


def test_an_XML_COMMENT_anywhere_in_the_body_is_stepped_over_by_place():
    """lxml gives a comment its Comment FUNCTION as a tag: `==` answers
    False, an ordering raises TypeError, and `_ppr` cannot give a
    comment a child. Nearly every `el.tag == W + "p"` in this module
    reads a comment somewhere — the caption walk, the step over blanks
    under a caption, the note walk, the anchor search, the section
    count, and the paragraph after a block that the gap goes on.

    So one comment in front of everything, one under a note-less table,
    one under a caption with no table, and one under a note."""
    out, rep = placement.place(parts(
        COMMENT
        + P("Как показано в таблице 1, всё сходится.")
        + P("Таблица 1. Первая") + TBL("шапка", "строка")
        + COMMENT
        + P("Следующий абзац.")
        + P("Таблица 9. Подпись без таблицы")
        + COMMENT
        + P("См. таблицу 2.")
        + P("Таблица 2. Вторая") + TBL("b")
        + P("Примечание. Что-то.")
        + COMMENT))

    assert [(p.number, p.moved) for p in rep.placements] == [
        (1, False), (2, False)]
    assert rep.problems == [], rep.problems
    assert spacing_of(out, "Примечание.")["after"] == "160"
    assert sum(isinstance(el, etree._Comment) for el in body_of(out)) == 4
    assert placement.audit(out).ok


def test_the_block_writers_step_over_an_XML_COMMENT_in_the_block():
    """`keep_together`, `space_block` and `own_page` are public and take
    any list of elements — the tests here build theirs as `list(body)`.
    Each asks `el.tag == W + "p"` or `== W + "tbl"` of every element; a
    comment answers False, where an ordering raises TypeError and an
    identity sends the comment on to `_ppr`. So a comment first, one
    between the caption and the table, and one last."""
    body = body_of(parts(COMMENT + P("Таблица 1. Заголовок") + COMMENT
                         + TBL("шапка", "строка")
                         + P("Примечание. Что-то.") + COMMENT))
    block = list(body)

    placement.keep_together(block)
    placement.space_block(block, None)
    placement.own_page(block)

    caption, tbl, note = (el for el in block
                          if not isinstance(el, etree._Comment))
    assert [etree.QName(c).localname for c in caption[0]] == [
        "keepNext", "pageBreakBefore", "spacing"]
    assert note.find(NS + "pPr/" + NS + "keepNext") is None
    rows = tbl.findall(NS + "tr")
    assert [[etree.QName(c).localname for c in row[0]] for row in rows] == [
        ["tblHeader"], []]
    assert sum(isinstance(el, etree._Comment) for el in body) == 3


def test_a_HOISTED_bookmark_is_never_taken_for_the_caption_paragraph():
    """Word hoists a table's bookmarkStart to body level in front of the
    caption, and the block takes it along, so the block's FIRST element
    is not a paragraph. Five places look for "the first paragraph" with
    `el.tag == W + "p"`, and `w:bookmarkStart` sorts below "p": read as
    `<=` or as `is not`, each stops at the bookmark. The report's caption
    is then empty; keepNext, the caption's spacing and the page break
    are written INTO the bookmark, which CT_Bookmark has no room for;
    and the audit reads the bookmark's missing pPr as a caption that
    does not keep with its table.

    The first render straddles, so that `own_page` runs as well."""
    calls: list[int] = []

    def render(_parts):
        calls.append(1)
        if len(calls) == 1:
            return ["См. таблицу 1. Таблица 1. Заголовок шапка", "строка"]
        return ["См. таблицу 1.", "Таблица 1. Заголовок шапка строка"]

    out, rep = placement.place(parts(
        P("См. таблицу 1.") + '<w:bookmarkStart w:id="7" w:name="T1"/>'
        + P("Таблица 1. Заголовок") + TBL("шапка", "строка")
        + '<w:bookmarkEnd w:id="7"/>'), render=render)

    assert rep.placements[0].caption == "Таблица 1. Заголовок"
    start = body_of(out).find(NS + "bookmarkStart")
    assert start is not None and len(start) == 0
    assert [etree.QName(c).localname for c in ppr_of(out, "Таблица 1.")] \
        == ["keepNext", "pageBreakBefore", "spacing"]
    assert "caption unbound" not in [
        f.kind for f in placement.audit(out).findings]


def test_keep_together_frees_the_note_ABOVE_an_exhibit_blocks_end_marker():
    """`exhibit_block` hands back a span that can END with the bookmarkEnd
    paired with a start in front of the caption, and says its elements go
    straight to `keep_together`. The walk back from the end has to pass
    that marker and free the note. `w:bookmarkEnd` sorts below "p": read
    as `<=` or as `is not`, the walk stops at the marker, gives it an
    empty `w:pPr`, and leaves the note bound to whatever follows."""
    block = placement.exhibit_block(parts(
        P("Prose.") + '<w:bookmarkStart w:id="5" w:name="T3"/>'
        + P("Table 3. Counts") + TBL("a", "b") + P("Source: mine.")
        + '<w:bookmarkEnd w:id="5"/>' + P("Prose after.")), "Table 3.")
    start, caption, _tbl, note, end = block.elements

    placement.keep_together(block.elements)

    assert (len(start), len(end)) == (0, 0)
    assert caption.find(NS + "pPr/" + NS + "keepNext") is not None
    assert note.find(NS + "pPr/" + NS + "keepNext") is None


def test_only_the_LAST_note_is_freed_the_notes_above_it_stay_bound():
    """The walk back from the end clears keepNext on the first paragraph
    it meets and STOPS. `continue` in place of the `break` clears every
    note back to the table, so a note and the gloss under it can be
    parted by a page — and DSI's таблица 4 has exactly those two."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.") + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Ориентация.") + P("* Высокая доля.")
        + P("Следующий абзац.")))

    def keeps(starts: str) -> bool:
        return ppr_of(out, starts).find(NS + "keepNext") is not None

    assert (keeps("Таблица 1."), keeps("Примечание."),
            keeps("* Высокая")) == (True, True, False)


@pytest.mark.parametrize("n", [2, PAST_THE_INT_CACHE + 1])
def test_the_LAST_row_is_freed_in_a_table_of_EVEN_or_huge_length(n):
    """`last = n == len(rows) - 1`, and two readings the three-row test
    above cannot see. `len(rows) ^ 1` is `len(rows) - 1` only when the
    length is ODD: at two rows it is three, and no row is last. `is`
    holds only while the index is a cached int — to 256 through 3.14, to
    1024 on 3.15 — so the last row of an appendix table longer than that
    is never the last. The huge table's last INDEX is the first uncached
    int, which takes `PAST_THE_INT_CACHE + 1` rows. Either way the last
    row keeps with the paragraph after the table.

    The first keep-together test looks for `w:p` as a CHILD of the row,
    where a cell always stands between, which is why it never said so."""
    out, _ = placement.place(parts(
        P("См. таблицу 1.") + P("Таблица 1. Заголовок")
        + TBL(*(f"строка {i}" for i in range(n)))))

    rows = tbl_of(body_of(out)).findall(NS + "tr")
    keeps = [row.find(f"{NS}tc/{NS}p/{NS}pPr/{NS}keepNext") is not None
             for row in rows]
    assert keeps == [True] * (n - 1) + [False]


def test_a_move_from_the_MIDDLE_section_into_the_LAST_one_is_refused():
    """`_section_of` answers the first section whose end is AT or after
    the index. Read as `index > end` it answers the first whose end is
    BEFORE it — zero for everything past the first break — so a table in
    the middle section and its mention in the last read as one section,
    and the move crosses a boundary. The fixtures above have a single
    break, where the two readings merely swap and still agree that the
    sections differ."""
    out, rep = placement.place(parts(
        P("Конец первого раздела.", SECT("portrait"))
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Конец второго раздела.", SECT("landscape"))
        + P("См. таблицу 1 в последнем разделе.")))

    assert rep.placements[0].moved is False
    assert any("another section" in x for x in rep.problems), rep.problems
    assert order(out)[1:3] == ["p:Таблица 1. Заголовок", "tbl:шапка"]


def test_a_table_after_MORE_section_breaks_than_the_int_cache_still_moves():
    """`here != there`: two section numbers from two calls, equal by
    value. Read as `is not`, they are one object only inside the int
    cache — below 257 through 3.14, below 1025 on 3.15, hence
    `PAST_THE_INT_CACHE` breaks — and past it every move is refused as
    crossing a section boundary it does not cross."""
    n = PAST_THE_INT_CACHE
    breaks = "".join(P(f"Раздел {i}.", SECT("portrait")) for i in range(n))

    out, rep = placement.place(parts(
        breaks + P("См. таблицу 1.") + P("Разделитель.")
        + P("Таблица 1. Заголовок") + TBL("шапка")))

    assert rep.problems == [], rep.problems
    assert rep.placements[0].moved is True
    assert order(out)[n + 1] == "p:Таблица 1. Заголовок"


def test_the_anchor_is_a_mention_of_THIS_number_however_large():
    """`int(m.group(1)) == number`. Read as `>=`, a mention of a LATER
    table is taken for this one: «см. таблицу 2» above «см. таблицу 1»
    anchors table 1 under the wrong sentence. Read as `is`, the number
    parsed from the mention and the one parsed from the caption are one
    object only up to the int cache's bound — 256 through 3.14, 1024 on
    3.15 — and a table numbered past it, `PAST_THE_INT_CACHE` here, is
    mentioned by nothing in the paper that mentions it."""
    out, rep = placement.place(parts(
        P("См. таблицу 2.") + P("См. таблицу 1.") + P("Разделитель.")
        + P("Таблица 1. Заголовок") + TBL("шапка")))
    assert rep.placements[0].anchor_text == "См. таблицу 1."
    assert order(out)[2] == "p:Таблица 1. Заголовок"

    n = PAST_THE_INT_CACHE
    _out, rep = placement.place(parts(
        P(f"См. таблицу {n}.") + P("Разделитель.")
        + P(f"Таблица {n}. Заголовок") + TBL("шапка")))
    assert rep.placements[0].moved is True
    assert rep.placements[0].anchor_text == f"См. таблицу {n}."


def test_own_page_puts_a_NEW_trPr_first_in_a_row_of_TWO_cells():
    """`rows[0].insert(0, trpr)`. The own-page tests above build one cell
    per row, where `insert(-1)` — before the last child — is the same
    position. A header row out of a paper has several cells, and a
    `w:trPr` after the first of them is unreadable content that `find`
    cannot see."""
    body = body_of(parts(P("Таблица 1. Заголовок")
                         + WIDE(("Страна", "Год"), ("Сербия", "2017"))))

    placement.own_page(list(body))

    tr = tbl_of(body).find(NS + "tr")
    assert tr is not None
    assert [etree.QName(c).localname for c in tr] == ["trPr", "tc", "tc"]


def test_own_page_goes_on_PAST_a_table_with_no_rows():
    """`if not rows: continue`. `own_page` takes whatever list it is
    given, and a list can hold two tables; an empty one in front must not
    stop the next one's header being marked. `break` there leaves every
    table after the empty one without a header that repeats."""
    body = body_of(parts(P("Таблица 1. Заголовок") + "<w:tbl/>"
                         + TBL("шапка", "строка")))

    placement.own_page(list(body))

    rows = body.findall(NS + "tbl")[1].findall(NS + "tr")
    assert rows[0].find(NS + "trPr/" + NS + "tblHeader") is not None


def test_the_audit_reads_EVERY_row_but_the_last_not_just_the_first():
    """`rows[:-1]`: every row but the last must bind to the next. Read as
    `rows[:1]` only the first is asked, which agrees on the two-row
    tables above; a three-row table unbound in the MIDDLE — a row pasted
    in by hand after the writer ran — then audits clean."""
    styled, _ = placement.place(parts(
        P("See table 1.") + P("Table 1. Heading")
        + WIDE(("Country", "Rate"), ("Serbia", "0.03"), ("Sweden", "0.02"))))
    root = etree.fromstring(styled["word/document.xml"])
    middle = root.findall(f"{NS}body/{NS}tbl/{NS}tr")[1]
    for kn in list(middle.iter(NS + "keepNext")):
        parent = kn.getparent()
        assert parent is not None
        parent.remove(kn)

    report = placement.audit({"word/document.xml": etree.tostring(root)})

    assert [(f.kind, f.detail) for f in report.findings] == [(
        "row unbound",
        "1 row(s) do not keep with the row after — the table may break "
        "BETWEEN rows")]


def test_the_MENTION_is_found_on_the_sheet_that_carries_it():
    """`_sheet_of` answers the first sheet holding the needle, counted
    from one. `needle or ...` answers the first sheet searched whatever
    the needle, and `i ^ 1` and `i | 1` agree with `i + 1` only on the
    first sheet — which is where every earlier test put its mention. On
    the second, drift is reported from a sheet the mention is not on."""
    def render(_parts):
        return ["Проза.", "См. таблицу 1. Таблица 1. Заголовок шапка"]

    _out, rep = placement.place(
        parts(P("Проза.") + P("См. таблицу 1.") + P("Таблица 1. Заголовок")
              + TBL("шапка")), render=render)

    pl = rep.placements[0]
    assert (pl.mention_sheet, pl.caption_sheet, pl.drift) == (2, 2, 0)


def test_tables_are_measured_in_the_order_the_MOVES_left_them():
    """`_locate_tables` walks the tables by their CURRENT position, and
    each search starts where the table before it ended. A sort key that
    is always 0 keeps the order the captions had BEFORE the moves —
    table 2 first, here — and table 1, now in front of it, is looked for
    after table 2's last row and is never found."""
    def render(_parts):
        return ["См. таблицу 1. Таблица 1. Первая a",
                "Проза. См. таблицу 2. Таблица 2. Вторая b"]

    _out, rep = placement.place(parts(
        P("См. таблицу 1.") + P("Проза.") + P("См. таблицу 2.")
        + P("Таблица 2. Вторая") + TBL("b")
        + P("Таблица 1. Первая") + TBL("a")), render=render)

    assert [(p.number, p.moved, p.caption_sheet, p.last_sheet)
            for p in rep.placements] == [(1, True, 1, 1), (2, False, 2, 2)]


def located(body: str, sheets: list[str],
            ) -> list[tuple[placement.Label, int | None, int | None]]:
    """Each table's (number, caption sheet, last sheet) as `place`
    measures them on `sheets`, moving nothing.

    `place` rather than `audit` because the audit says nothing about a
    table it could not find at all — and a search that loses its cursor
    loses the NEXT table, silently."""
    _out, rep = placement.place(parts(body), render=lambda _p: sheets,
                                move=False)
    return [(p.number, p.caption_sheet, p.last_sheet)
            for p in rep.placements]


LEVELS = P("Table 1. Levels") + WIDE(HEAD, ("Serbia", "2017", "0.03"))
TRENDS = P("Table 2. Trends") + WIDE(HEAD, ("Sweden", "2017", "0.02"))
#: longer than the forty-character probe, so a tail stands between the
#: probe and the header row
LONG = "Table 1. Levels of mortality in the sample by country"
PICTURES = ("<w:tbl><w:tr><w:tc><w:p><w:r><w:drawing/></w:r></w:p></w:tc>"
            "</w:tr></w:tbl>")


@pytest.mark.parametrize(("body", "sheets", "want"), [
    # the quote comes first; every search that does not measure the
    # distance to the rows takes it
    pytest.param(LEVELS, [
        "As Table 1. Levels shows, rates fell.", "prose",
        "Table 1. Levels Country Year Rate Serbia 2017 0.03"],
        [(1, 3, 3)], id="quoted before"),
    # the quote is followed by the LAST row's values: measured to the
    # last row instead of the first, the quote is the nearer one
    pytest.param(LEVELS, [
        "As Table 1. Levels shows, Serbia 2017 0.03 is the lowest.",
        "Table 1. Levels Country Year Rate Serbia 2017 0.03"],
        [(1, 2, 2)], id="quoted with its last row"),
    # the header row is not on the page (set hidden), so the distance is
    # taken to the last row — and without that fallback every occurrence
    # is equally far and the first, the quote, wins
    pytest.param(LEVELS, [
        "As Table 1. Levels shows, rates fell.", "prose",
        "Table 1. Levels Serbia 2017 0.03"],
        [(1, 3, 3)], id="header not on the page"),
    # quoted AFTER the table, just above a table with the same header row,
    # and once more at the end with nothing under it
    pytest.param(LEVELS + TRENDS, [
        "Prose that runs on for a good while before any table at all.",
        "Table 1. Levels Country Year Rate Serbia 2017 0.03",
        "As Table 1. Levels showed,",
        "Table 2. Trends Country Year Rate Sweden 2017 0.02",
        "Table 1. Levels again, in the conclusion."],
        [(1, 2, 2), (2, 4, 4)], id="quoted after"),
    # the gap as a RATIO to the offset: the quote is further from a row
    # than the caption is from its own header, but far down the text
    pytest.param(P(LONG) + WIDE(HEAD, ("Serbia", "2017", "0.03")) + TRENDS, [
        "Mortality is measured in two ways.",
        LONG + " Country Year Rate Serbia 2017 0.03",
        "The second table repeats the layout of " + LONG + ".",
        "Table 2. Trends Country Year Rate Sweden 2017 0.02"],
        [(1, 2, 2), (2, 4, 4)], id="a ratio takes the quote"),
    # the gap as a floor division, an `|` or an `^` of the two offsets:
    # thirty-four characters in front of the quote are where all three
    # rank the quote above the caption
    pytest.param(P(LONG) + WIDE(HEAD, ("Serbia", "2017", "0.03")), [
        "Death rates fell at every age; again, see Table 1. Levels of "
        "mortality in the sample, in all women and men.",
        LONG + " Country Year Rate Serbia 2017 0.03"],
        [(1, 2, 2)], id="a floor or a bit mix takes the quote"),
])
def test_the_caption_is_the_occurrence_its_ROWS_follow_most_closely(
        body, sheets, want):
    """`_locate` takes, of every place a caption's text appears, the one
    whose table rows come soonest after it: `gap = body - after`, kept
    while strictly smaller. Only the HCW fixture above had two
    occurrences in reach of one search, and there the cursor had already
    passed the quote — so the choice itself was never made by a test.

    Every other reading of that arithmetic — the distance to the last row
    instead of the first, a sum, a product, a ratio, a remainder, a bit
    mix, a comparison that keeps the later of two or the larger — ranks
    the occurrences by something that is not distance, and for some
    spacing of the page picks the quote. Each layout here is a spacing
    where some of them do; the sheet numbers are the table's own."""
    assert located(body, sheets) == want


@pytest.mark.parametrize(("body", "sheets", "want"), [
    # a table of pictures: no row has text, so there is no end to find
    pytest.param(P("Table 1. Map") + PICTURES + TRENDS, [
        "prose", "Table 1. Map",
        "Table 2. Trends Country Year Rate Sweden 2017 0.02",
        "As Table 1. Map showed."],
        [(1, 2, None), (2, 3, 3)], id="no text rows"),
    # rows with text, and the render carries none of them
    pytest.param(P("Table 1. Map") + WIDE(("Region", "Share"), ("North", "7"))
                 + TRENDS, [
        "prose", "Table 1. Map",
        "Table 2. Trends Country Year Rate Sweden 2017 0.02"],
        [(1, 2, None), (2, 3, 3)], id="rows not on the page"),
])
def test_a_table_whose_END_is_UNMEASURED_does_not_lose_the_next(
        body, sheets, want):
    """A table whose end is found on no sheet answers (caption sheet,
    None), and the next table's search starts just past its caption. The
    readings that break it do so quietly: a probe of nothing "found" at
    offset 0 or 1 reports a last sheet for a table with no text; a
    start of -1, or the caption's offset multiplied by its length, puts
    the cursor past everything, and table 2 — whole on sheet 3 — is not
    found at all; a tie between two equally unmeasurable occurrences
    that goes to the LATER one does the same. None of that reaches
    `audit`, which is silent about a table it cannot locate."""
    assert located(body, sheets) == want


@pytest.mark.parametrize(("body", "sheets", "want"), [
    # the caption runs past the probe and its tail says "Total", which is
    # also the last row: searched from the caption's probe instead of the
    # header, the end is found inside the caption and the straddle is lost
    pytest.param(P("Table 1. Mortality by country and year, with the Total")
                 + WIDE(("Country", "Rate"), ("Serbia", "0.03"),
                        ("Total", "")), [
        "prose",
        "Table 1. Mortality by country and year, with the Total Country "
        "Rate Serbia 0.03", "Total"],
        [(1, 2, 3)], id="the caption's tail holds the last row"),
    # no row on the page, and "Total" in the caption itself: any start
    # before the probe's end — a remainder, a difference, a floor, a bit
    # mix of the caption's offset (29) and its length (12) — finds the
    # end INSIDE the caption and calls an unmeasured table measured
    pytest.param(P("Table 1. Total") + WIDE(("Region", "Share"),
                                            ("Total", "")), [
        "Every share is shown by its region.", "Table 1. Total"],
        [(1, 2, None)], id="Total in the caption, no rows rendered"),
])
def test_the_last_row_is_looked_for_from_the_table_BODY_onward(
        body, sheets, want):
    """`start = body if body >= 0 else at + len(caption)`: the end search
    starts at the table's first row, or — when no row was found — just
    past the caption's probe, and never inside the caption. A caption is
    a sentence and a last row is often one word; "Total" is both."""
    assert located(body, sheets) == want


@pytest.mark.parametrize(("body", "sheets", "want"), [
    # the last row's final character is the last of sheet 2, at flat
    # offset 49; the next sheet starts at 50, an EVEN number, where
    # `stop ^ 1` is 51 and reads the table as ending on sheet 3
    pytest.param(P("Table 1. Heading")
                 + WIDE(("Capability", "Source"), ("Health", "Nussbaum")), [
        "prose.", "Table 1. Heading Capability Source Health Nussbaum",
        "Next sheet."],
        [(1, 2, 2)], id="the table ends a sheet"),
    # a last row of one figure, alone at the top of sheet 3, at flat offset
    # 35: `stop - 2` and `end | 1` both land on the character before it,
    # on sheet 2, and the straddle is lost
    pytest.param(P("Table 1. Ranks")
                 + WIDE(("Country", "Rank"), ("Serbia", "1"), ("", "2")), [
        "prose", "Table 1. Ranks Country Rank Serbia 1", "2"],
        [(1, 2, 3)], id="one figure on the next sheet"),
])
def test_the_last_sheet_is_the_one_holding_the_rows_LAST_character(
        body, sheets, want):
    """`_sheet_at(starts, stop - 1)` where `stop = end + len(last)`: the
    sheet of the last character of the last row. Every render test
    above ends its table somewhere in the middle of a sheet, where one
    character either way is the same sheet. At a sheet boundary it is
    the difference between a whole table and a straddle."""
    assert located(body, sheets) == want


# ------------------------------------------ what a move must never JOIN --
#
# Three defects out of one triage of this module, 2026-09-16. The first is
# only as bad as Word makes it, so it was measured THROUGH Word before it
# was fixed: two `w:tbl` with nothing between them open as one table of
# every row, and Word writes the package back that way. That measurement is
# `test_WORD_reads_two_ADJACENT_tables_as_ONE`, kept rather than quoted.

CONTINUED = "Таблица 2. Продолжение таблицы 1"


def names_of(out: dict[str, bytes]) -> list[str]:
    """Каждый body child by its local name, an XML comment as `comment`.

    `order` above labels every child that is not a table `p:`, which was
    fine while a block held only paragraphs and a bookmark. These tests
    are about the MARKERS, and a bookmarkEnd reported as a paragraph
    hides the one thing they check."""
    return ["comment" if isinstance(el, etree._Comment)
            else etree.QName(el).localname for el in body_of(out)]


def test_the_caption_of_ANOTHER_exhibit_is_not_a_mention_that_anchors():
    """«Таблица 2. Продолжение таблицы 1» mentions table 1 by the letter
    of `MENTION`, and it is a CAPTION. Anchored on it, table 1's block
    lands just after it — which is between that caption and its own
    table — and the two tables come to rest against each other. Word
    reads those as ONE table (the `word` test below), so the second
    exhibit is not misplaced but gone, its caption still in the text
    naming it.

    Measured before the fix: `moved` True, `problems` empty, and
    `audit` counting one table where the manuscript had two."""
    doc = (P(CONTINUED) + TBL("b") + P("Проза.")
           + P("Таблица 1. Первая") + TBL("a"))

    out, rep = placement.place(parts(doc))

    assert [p.moved for p in rep.placements] == [False, False]
    assert any("table 1" in x and "nothing in the prose mentions it" in x
               for x in rep.problems), rep.problems
    assert placement.audit(out).tables == 2
    tags = names_of(out)
    assert not any(tags[i] == tags[i + 1] == "tbl"
                   for i in range(len(tags) - 1)), tags


def test_a_move_that_would_land_the_table_against_another_is_REFUSED():
    """The anchor is prose this time, and the table under it is a layout
    table no caption owns. Moving the block to its mention sets the
    exhibit's own table immediately in front of that one — the same
    joined table by another route. So the move is refused and SAID,
    rather than performed and reported as a success."""
    doc = (P("Как показано в таблице 1, всё сходится.")
           + TBL("макет")
           + P("Совершенно другой абзац.")
           + P("Таблица 1. Заголовок") + TBL("шапка"))

    out, rep = placement.place(parts(doc))

    assert [p.moved for p in rep.placements] == [False]
    assert any("against that one" in x for x in rep.problems), rep.problems
    assert order(out) == ["p:Как показано в таблице 1, вс", "tbl:макет",
                          "p:Совершенно другой абзац.",
                          "p:Таблица 1. Заголовок", "tbl:шапка"]


def test_a_move_that_would_JOIN_the_tables_it_leaves_behind_is_refused():
    """The other side of the same rule. The block lands against nothing,
    but a layout table stands above it and another below it, and taking
    the block away closes those two together."""
    doc = (P("Прочая проза.") + TBL("верхний макет")
           + P("Таблица 1. Заголовок") + TBL("шапка")
           + P("Примечание. Что-то.")
           + TBL("нижний макет")
           + P("Как показано в таблице 1, всё сходится."))

    out, rep = placement.place(parts(doc))

    assert [p.moved for p in rep.placements] == [False]
    assert any("against each other" in x for x in rep.problems), rep.problems
    assert names_of(out) == ["p", "tbl", "p", "tbl", "p", "tbl", "p"]


def _word_shells():
    """A real package for Word to open. The synthetic fixtures in this
    file are not ones Word will open — "The file appears to be
    corrupted" — which is why this test builds on a manuscript."""
    from pathlib import Path
    for candidate in Path(r"F:\OneDrive\__Documents").glob("*.docx"):
        if not candidate.name.startswith("~$"):
            yield candidate
            return


@pytest.mark.word
def test_WORD_reads_two_ADJACENT_tables_as_ONE(tmp_path):
    """Why the two refusals above are refusals and not warnings.

    This is the measurement that decided it, kept runnable: two tables
    of two rows each, written with nothing between them, and the same
    two with one empty paragraph between. Word answers `Tables.Count` 1
    and four rows for the first, and 2 and two rows for the second. A
    marker between them does not help — a bookmarkEnd, a
    commentRangeEnd and an XML comment each merged too, which is why the
    guard compares the nearest PARAGRAPH or table on each side."""
    from docxkit import package
    from docxkit.word import open_doc, session

    shell = next(_word_shells(), None)
    if shell is None:
        pytest.skip("no real .docx available as a package shell")

    def grid(*rows: str) -> str:
        return TBL(*rows).replace(
            "<w:tbl>", '<w:tbl><w:tblPr/><w:tblGrid>'
                       '<w:gridCol w:w="4000"/></w:tblGrid>')

    def built(body: str, name: str):
        made = package.read_parts(shell)
        doc = made["word/document.xml"].decode("utf-8")
        at = doc.index("<w:body>") + len("<w:body>")
        stop = doc.rindex("</w:body>")
        sect = re.search(r"<w:sectPr\b.*?</w:sectPr>",
                         doc[at:stop], re.DOTALL)
        made["word/document.xml"] = (
            doc[:at] + body + (sect.group(0) if sect else "")
            + doc[stop:]).encode()
        path = tmp_path / name
        package.write_docx(path, made, order=list(made))
        return path

    caption = P("Table 1. First")
    adjacent = caption + grid("a-head", "a-row") + grid("b-head", "b-row")
    apart = (caption + grid("a-head", "a-row") + P("")
             + grid("b-head", "b-row"))

    with session() as word:
        with open_doc(word, built(adjacent, "adjacent.docx")) as doc:
            joined = (doc.Tables.Count, doc.Tables(1).Rows.Count)
        with open_doc(word, built(apart, "apart.docx")) as doc:
            kept = (doc.Tables.Count, doc.Tables(1).Rows.Count)

    assert joined == (1, 4), "Word no longer joins two adjacent tables"
    assert kept == (2, 2)


# ------------------------------- markers between a caption and its table --


@pytest.mark.parametrize("marker, name", [
    ('<w:bookmarkEnd w:id="1"/>', "bookmarkEnd"),
    ('<w:commentRangeEnd w:id="1"/>', "commentRangeEnd"),
    ("<!-- a converter wrote this -->", "comment"),
], ids=["bookmarkEnd", "commentRangeEnd", "XML comment"])
def test_a_MARKER_between_a_caption_and_its_TABLE_keeps_the_exhibit(
        marker, name):
    """A cross-reference to the caption leaves a `bookmarkEnd` under it,
    and a reviewer's comment on the caption a `commentRangeEnd`; both are
    ordinary in a manuscript under revision. The walk from a caption to
    its table stopped at either, so the caption owned no table at all:
    `place` made no placement and `audit` counted no table, while the
    exhibit list still named the caption — nothing done, and nothing
    said.

    The marker travels with the block, because an element standing
    between a caption and its own table belongs to that exhibit."""
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + marker + TBL("шапка")
        + P("Примечание. Что-то.")))

    assert [p.moved for p in rep.placements] == [True]
    assert placement.audit(out).tables == 1
    assert names_of(out) == ["p", "p", name, "tbl", "p", "p"]


def test_a_block_that_ENDS_with_its_own_bookmarkEnd_still_takes_its_note():
    """The paired half of the same walk. The bookmarkEnd closing the
    block's own hoisted start sits between the table and its note, and
    the note walk stopped there — so the note was not the block's, did
    not travel with it, and never got the gap the block owns: `after`
    None where it is 160 twips (8 pt) without the marker."""
    out, _ = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + '<w:bookmarkStart w:id="7" w:name="tbl1"/>'
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + '<w:bookmarkEnd w:id="7"/>'
        + P("Примечание. Что-то.")))

    assert spacing_of(out, "Примечание.")["after"] == "160"
    assert names_of(out) == ["p", "bookmarkStart", "p", "tbl",
                             "bookmarkEnd", "p", "p"]


def test_an_end_marker_the_block_does_NOT_open_is_left_where_it_is():
    """`_closes_inside`, the branch the two tests above do not reach. A
    bookmarkEnd under the table can close something that opened far
    above the caption — a range over the whole section. Taking it along
    would put the end before its start, the inversion the walk in FRONT
    of the caption exists to prevent; so it stays, and what follows it
    is not the block's either."""
    out, _ = placement.place(parts(
        '<w:bookmarkStart w:id="4" w:name="section"/>'
        + P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + '<w:bookmarkEnd w:id="4"/>'
        + P("Примечание. Что-то.")))

    assert names_of(out) == ["bookmarkStart", "p", "p", "tbl", "p",
                             "bookmarkEnd", "p"]


# ----------------------------------- where a row's revision mark belongs --

ROW_MARK = {
    "ins": '<w:ins w:id="9" w:author="A" w:date="2026-01-01T00:00:00Z"/>',
    "del": '<w:del w:id="9" w:author="A" w:date="2026-01-01T00:00:00Z"/>',
    "trPrChange": ('<w:trPrChange w:id="9" w:author="A" '
                   'w:date="2026-01-01T00:00:00Z"><w:trPr/>'
                   "</w:trPrChange>"),
}


def MARKED(mark: str, *rows: str) -> str:
    """A table whose FIRST row already carries a revision mark in its
    `w:trPr` — what a manuscript under revision hands this module."""
    head = (f"<w:tr><w:trPr>{mark}</w:trPr><w:tc><w:p><w:r>"
            f"<w:t>{rows[0]}</w:t></w:r></w:p></w:tc></w:tr>")
    tail = "".join(
        f"<w:tr><w:tc><w:p><w:r><w:t>{r}</w:t></w:r></w:p></w:tc></w:tr>"
        for r in rows[1:])
    return f"<w:tbl>{head}{tail}</w:tbl>"


@pytest.mark.parametrize("mark", ["ins", "del", "trPrChange"])
def test_a_rows_revision_mark_stays_AFTER_what_CT_TrPrBase_owns(mark):
    """`CT_TrPr` extends `CT_TrPrBase`: `cantSplit` and `tblHeader`
    belong to the base, and `ins`, `del` and `trPrChange` are appended
    after it. Every row this module marked came out the other way round —
    `['ins', 'cantSplit']` — because `_in_order` ranked a `w:trPr` child
    by the PARAGRAPH order table, where none of these appears: all of
    them ranked last, nothing sorted above anything, and the new
    property was appended behind the revision mark.

    Word repairs it rather than refusing it, which is why no gate here
    ever said anything: measured through Word on 2026-09-16, the row
    still read as a tracked insertion and still honoured `cantSplit`,
    and Word wrote it back as `['cantSplit', 'ins']`. A repair one
    consumer performs is not a reason to emit the file."""
    out, _ = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Таблица 1. Заголовок")
        + MARKED(ROW_MARK[mark], "шапка", "строка")))

    head = tbl_of(body_of(out)).findall(NS + "tr")[0].find(NS + "trPr")
    assert head is not None
    assert [etree.QName(c).localname for c in head] == ["cantSplit", mark]


@pytest.mark.parametrize("mark", ["ins", "del", "trPrChange"])
def test_own_page_writes_tblHeader_BEFORE_the_rows_revision_mark(mark):
    """`own_page` writes the other property of the base sequence, on a
    row that may carry the same marks — the header row of a tracked
    table is exactly where both meet."""
    body = body_of(parts(P("Таблица 1. Заголовок")
                         + MARKED(ROW_MARK[mark], "шапка", "строка")))

    placement.own_page(list(body))

    head = tbl_of(body).findall(NS + "tr")[0].find(NS + "trPr")
    assert head is not None
    assert [etree.QName(c).localname for c in head] == ["tblHeader", mark]


# ------------------------------------------- where a block's walks END --
#
# Survivors of the 2026-09-17 sweep, in the code 48f17fd wrote: every
# fixture above that reached these branches held a marker the block
# closes, or a table on both sides, or a single-digit id.


@pytest.mark.parametrize(("marker", "name"), [
    ('<w:bookmarkStart w:id="8" w:name="next"/>', "bookmarkStart"),
    ('<w:bookmarkStart w:id="3" w:name="copied"/>', "bookmarkStart"),
    ("<w:bookmarkEnd/>", "bookmarkEnd"),
], ids=["a START", "a START repeating the block's id", "an END with no id"])
def test_a_marker_under_the_table_that_closes_NOTHING_inside_ends_the_block(
        marker, name):
    """`_closes_inside` answers False, and the walk under the table stops,
    for the three markers the paired-`bookmarkEnd` tests never reach. The
    block's own `bookmarkEnd 3` stands in front of each, so the walk is
    past the table when it meets them.

    A START opens something for what follows, whatever its id. Read with
    `and` for `or`, the tag test lets a start through to the id match,
    and a start REPEATING an id the block opened — duplicated ids are
    what a paste or a merge leaves — matches as though it closed it;
    with `return True` for `return False`, any start is the block's. An
    END with no `w:id` closes nothing that can be found. Taken along,
    each carries the note under it up the document with the table."""
    out, _ = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + '<w:bookmarkStart w:id="3" w:name="tbl1"/>'
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + '<w:bookmarkEnd w:id="3"/>'
        + marker
        + P("Примечание. Что-то.")))

    assert names_of(out) == ["p", "bookmarkStart", "p", "tbl", "bookmarkEnd",
                             "p", name, "p"]


#: a caption paragraph carrying a bookmark of its own, `70`
BOOKMARKED_CAPTION = ('<w:p><w:bookmarkStart w:id="70" w:name="cap"/>'
                      "<w:r><w:t>Таблица 1. Заголовок</w:t></w:r>"
                      '<w:bookmarkEnd w:id="70"/></w:p>')


def test_an_end_marker_is_the_blocks_own_only_on_an_EQUAL_id():
    """`node.get(W + "id") == ident`, on the fixture where every other
    comparison answers differently. The block opens `12` (hoisted) and
    `70` (inside its caption); under its table stand its own
    `bookmarkEnd 12`, then `bookmarkEnd 40`, which closes a range opened
    above the mention.

    `<=` matches `40` against `12`, and `>=` against `70`, so the outer
    end and the note under it travel with the table. `is` loses the
    block's OWN end, because an id of two characters is a new string on
    every `get`. One character is not — CPython keeps those — which is
    how `is` passed the paired test above, whose id is `7`."""
    out, _ = placement.place(parts(
        '<w:bookmarkStart w:id="40" w:name="section"/>'
        + P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + '<w:bookmarkStart w:id="12" w:name="tbl1"/>'
        + BOOKMARKED_CAPTION + TBL("шапка")
        + '<w:bookmarkEnd w:id="12"/>'
        + '<w:bookmarkEnd w:id="40"/>'
        + P("Примечание. Что-то.")))

    assert names_of(out) == ["bookmarkStart", "p", "bookmarkStart", "p",
                             "tbl", "bookmarkEnd", "p", "bookmarkEnd", "p"]


#: a picture in custom XML markup: content, and not one `w:t` of text
WRAPPED = ('<w:customXml w:element="chart"><w:p><w:r><w:drawing/></w:r>'
           "</w:p></w:customXml>")


def test_CUSTOM_XML_between_a_caption_and_a_table_is_not_a_blank_line():
    """The walk from a caption to its table steps over markers and over a
    `w:p` with no text — `kids[j].tag == W + "p"`. A wrapper holding no
    `w:t` is not a blank paragraph: this `w:customXml` holds a picture.
    Read as `<=`, every tag sorting below `w:p` qualifies, `customXml`
    among them, and the caption takes the table beyond the picture as
    its own. `exhibits` stops at a wrapper too."""
    doc = parts(P("Как показано в таблице 1, всё сходится.")
                + P("Совершенно другой абзац.")
                + P("Таблица 1. Заголовок") + WRAPPED + TBL("шапка"))

    out, rep = placement.place(doc)

    assert rep.placements == []
    assert placement.audit(doc).tables == 0
    assert names_of(out) == ["p", "p", "p", "customXml", "tbl"]


def test_CUSTOM_XML_under_a_table_is_not_absorbed_as_a_blank_line():
    """The same element on the other side. The note walk ends at what is
    not a paragraph — `under.tag != W + "p"` — and read as `>`, a tag
    sorting below `w:p` falls through to the text test, where no text
    reads as a blank line: the picture travels with the table, away
    from the paragraph it stands under."""
    out, _ = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + WRAPPED + P("Следующий абзац.")))

    assert names_of(out) == ["p", "p", "tbl", "p", "customXml", "p"]


def test_a_caption_over_a_FOREIGN_element_and_no_table_is_not_a_block():
    """An extension element in a `urn:` namespace, which Markup
    Compatibility lets a producer write at body level, is a MARKER
    (`exhibits.is_marker`): the walk steps over it, and what decides is
    what comes after — here prose, which is no table.

    Written for `kids[j].tag != W + "tbl"` read as `<`, when this module
    stopped at such an element and the mutant read it as the table
    itself. Since the marker definition is `exhibits`', the walk never
    stops at one, and what it can stop at — a paragraph, a table, a
    content wrapper — sorts below `w:tbl` unless it is one."""
    doc = parts(P("Как показано в таблице 1, всё сходится.")
                + P("Таблица 1. Заголовок")
                + '<x:extension xmlns:x="urn:vendor:extension"/>'
                + P("Проза под подписью."))

    _out, rep = placement.place(doc)

    assert rep.placements == []
    assert placement.audit(doc).tables == 0


def test_a_property_goes_AFTER_a_sibling_it_ranks_WITH():
    """`_in_order` inserts in front of the first sibling that ranks
    strictly HIGHER — `>`, so the insertion is stable, as `bisect_right`
    is — and `>=` puts it in front of the first one of its own rank.

    Ranks go by local name and the early return by qualified name, so
    the only sibling that ties is a namesake in another namespace: a
    producer's `x:keepNext`. What the paragraph already carries stays in
    front of what this module adds."""
    body = body_of(parts(
        P("Таблица 1. Заголовок",
          '<w:pPr><x:keepNext xmlns:x="urn:vendor:extension"/>'
          '<w:jc w:val="left"/></w:pPr>')
        + TBL("шапка")))

    placement.keep_together(list(body))

    ppr = body[0].find(NS + "pPr")
    assert ppr is not None
    assert [c.tag for c in ppr] == ["{urn:vendor:extension}keepNext",
                                    NS + "keepNext", NS + "jc"]


@pytest.mark.parametrize(("body", "want"), [
    # the block ends in its NOTE, and a table follows the mention
    pytest.param(P("Как показано в таблице 1, всё сходится.") + TBL("макет")
                 + P("Совершенно другой абзац.")
                 + P("Таблица 1. Заголовок") + TBL("шапка")
                 + P("Примечание. Что-то."),
                 ["p:Как показано в таблице 1, вс", "p:Таблица 1. Заголовок",
                  "tbl:шапка", "p:Примечание. Что-то.", "tbl:макет",
                  "p:Совершенно другой абзац."],
                 id="a note between it and the table it lands on"),
    # prose ABOVE the block, and a table under its note
    pytest.param(P("Как показано в таблице 1, всё сходится.")
                 + P("Совершенно другой абзац.")
                 + P("Таблица 1. Заголовок") + TBL("шапка")
                 + P("Примечание. Что-то.") + TBL("макет"),
                 ["p:Как показано в таблице 1, вс", "p:Таблица 1. Заголовок",
                  "tbl:шапка", "p:Примечание. Что-то.",
                  "p:Совершенно другой абзац.", "tbl:макет"],
                 id="prose above the hole, a table below"),
    # a table above the block, and prose under it
    pytest.param(P("Как показано в таблице 1, всё сходится.")
                 + P("Совершенно другой абзац.") + TBL("макет")
                 + P("Таблица 1. Заголовок") + TBL("шапка")
                 + P("Примечание. Что-то.") + P("Проза после таблицы."),
                 ["p:Как показано в таблице 1, вс", "p:Таблица 1. Заголовок",
                  "tbl:шапка", "p:Примечание. Что-то.",
                  "p:Совершенно другой абзац.", "tbl:макет",
                  "p:Проза после таблицы."],
                 id="a table above the hole, prose below"),
])
def test_a_PARAGRAPH_on_one_side_is_all_a_move_needs(body, want):
    """`_would_join_tables` refuses only where a TABLE would meet a TABLE,
    and in each of these a paragraph stands on one side.

    The two refusal tests above put a table on BOTH sides, which cannot
    tell `== W + "tbl"` from `<=` — a paragraph sorts below `w:tbl` — nor
    from `is not`, true of everything against a freshly built string;
    nor the hole measured at the block's LAST element instead of its
    first, whose neighbour above is the block's own table whenever the
    block has a note. Each of those refuses one of these moves, saying
    two tables would join where a paragraph keeps them apart."""
    out, rep = placement.place(parts(body))

    assert [p.moved for p in rep.placements] == [True]
    assert rep.problems == []
    assert order(out) == want


@pytest.mark.parametrize("note", [True, False], ids=["a note", "no note"])
def test_space_block_handed_the_COMMENT_under_a_block_writes_nothing_past_it(
        note):
    """`following` is the caller's, and `getnext()` is the obvious thing
    to hand in — a converter's XML comment, when one sits under the
    block. It is not a paragraph, so no gap is written through it, and
    nothing raises: `following.tag == W + "p"` asks whether a factory
    equals a string, which is simply False, where an ordering — `<=`,
    `>=` — raises TypeError. Three places ask: the heading lookup, and
    the gap under a note and under a table with none."""
    body = body_of(parts(
        P("Таблица 1. Заголовок") + TBL("шапка")
        + (P("Примечание. Что-то.") if note else "")
        + COMMENT + P("Следующий абзац.")))
    kids = list(body)
    block = kids[:-2]
    following = block[-1].getnext()
    assert isinstance(following, etree._Comment)

    placement.space_block(block, following)

    assert kids[-1].find(NS + "pPr") is None
    if note:
        gap = kids[2].find(f"{NS}pPr/{NS}spacing")
        assert gap is not None
        assert gap.get(NS + "after") == "160"


def test_a_block_ending_in_what_is_NOT_a_paragraph_takes_its_gap_below_it():
    """`last` is the block's last paragraph only when the last element
    that carries something IS one — `tail.tag == W + "p"`. A caller's
    block can end in something else: here a source line in custom XML
    markup under the note. Then no paragraph is last, and the gap goes
    where it goes under a table with no note, on the paragraph that
    resumes. Read as `<=`, `customXml` passes for a paragraph: the gap
    lands on the NOTE above the wrapper, and the paragraph after it is
    zeroed."""
    body = body_of(parts(
        P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Что-то.")
        + '<w:customXml w:element="source">'
        + P("Источник: Росстат.") + "</w:customXml>"
        + P("Следующий абзац.")))
    kids = list(body)

    placement.space_block(kids[:4], kids[4])

    assert kids[2].find(NS + "pPr") is None
    resumed = kids[4].find(f"{NS}pPr/{NS}spacing")
    assert resumed is not None
    assert resumed.get(NS + "before") == "160"


def test_the_RENDERED_audit_steps_over_an_XML_COMMENT_before_the_table():
    """Both render-side lookups of a block's table — `audit`'s and
    `_locate`'s — ask `e.tag == W + "tbl"` of each element in front of
    it, and since 48f17fd an XML comment between the caption and the
    table is one of those. Asked as `>=`, a comment's tag — the factory
    that makes one — cannot be ordered against a string, and the audit
    raises instead of reporting the straddle."""
    def render(_parts):
        return ["See table 1. Table 1. Heading Capability Source",
                "Health Nussbaum"]

    report = placement.audit(
        parts(P("See table 1.") + P("Table 1. Heading") + COMMENT
              + WIDE(("Capability", "Source"), ("Health", "Nussbaum"))),
        render=render)

    (straddle,) = rendered(report)
    assert straddle.detail == "it starts on sheet 1 and ends on sheet 2"


# ------------------------------------ three defects of the 2026-09-17 round --
#
# Found working the survivors above: each was a survivor the fixture could
# not kill because the REAL code gave the wrong answer there.

#: Word's hoisting where two exhibits meet: table 2's bookmark opens in
#: front of its caption and closes behind its table, and table 1's caption
#: follows at once — so that bookmarkEnd stands IN FRONT of table 1's
#: caption, closing something table 2 opened
MEETING = ('<w:bookmarkStart w:id="5" w:name="_Ref_table2"/>'
           + P("Таблица 2. Вторая") + TBL("row-b")
           + '<w:bookmarkEnd w:id="5"/>'
           + P("Таблица 1. Первая") + TBL("row-a"))


def test_a_bookmarkEnd_where_two_exhibits_MEET_stays_with_the_one_it_closes():
    """Two walks took it. Table 2's note walk takes it because it closes
    table 2's own bookmark, and table 1's walk in FRONT of its caption
    took any bookmarkStart or bookmarkEnd — so both blocks held it, and
    it went wherever the last move put it. `exhibits` never lets two
    spans share an element, and leaves an END marker in front of a
    caption where it is: it closes something opened earlier.

    Table 2 is mentioned nowhere and stays; table 1 moves up to its
    mention. Measured before the fix: bookmark 5 came back END at child
    1 and START at child 5, and the report said only that nothing
    mentions table 2."""
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.") + MEETING + P("Конец.")))

    assert [p.moved for p in rep.placements] == [True, False]
    assert names_of(out) == ["p", "p", "tbl", "p", "bookmarkStart", "p",
                             "tbl", "bookmarkEnd", "p"]


def test_two_exhibits_that_MEET_are_both_measured_after_both_move():
    """The same shared element, both tables moving. Table 1 moves first
    and takes the bookmarkEnd; table 2 moves second and takes it back —
    so table 1's block still named it as its FIRST element, now standing
    after table 2. `_position` orders the render search by a block's
    first element, table 2 was searched first, and table 1's caption was
    behind the cursor: measured before the fix, `caption_sheet None` for
    a table the one-sheet render holds whole, and no problem said so."""
    doc = parts(P("Как показано в таблице 1, всё сходится.")
                + P("Как показано в таблице 2, тоже.")
                + P("Совершенно другой абзац.") + MEETING + P("Конец."))

    def render(now):
        return ["".join(t.text or "" for t in body_of(now).iter(NS + "t"))]

    _out, rep = placement.place(doc, render=render)

    assert [(p.number, p.moved, p.caption_sheet, p.last_sheet)
            for p in rep.placements] == [(1, True, 1, 1), (2, True, 1, 1)]
    assert rep.problems == []


def test_a_note_pattern_that_matches_a_CAPTION_does_not_share_it():
    """The other road to one element in two blocks. A caller's `note`
    written for notes that open «Таблица составлена…» matches the next
    caption too, and the note walk took that caption into the block
    above it — while the caption's own block began with it. `exhibits`
    reads a caption first and a note only after, so a caption ends the
    walk there; it does here."""
    out, rep = placement.place(
        parts(P("Как показано в таблице 1, всё сходится.")
              + P("Совершенно другой абзац.")
              + P("Таблица 1. Первая") + TBL("row-a")
              + P("Таблица 2. Вторая") + TBL("row-b")),
        note=re.compile(r"^\s*(?:Примечание|Таблица)"))

    assert [p.moved for p in rep.placements] == [True, False]
    assert order(out) == ["p:Как показано в таблице 1, вс",
                          "p:Таблица 1. Первая", "tbl:row-a",
                          "p:Совершенно другой абзац.",
                          "p:Таблица 2. Вторая", "tbl:row-b"]


#: body children `exhibits` reads as carrying nothing, and `placement` did not
UNLISTED = [
    pytest.param('<w:proofErr w:type="gramEnd"/>', "proofErr",
                 id="a spelling mark"),
    pytest.param('<x:extension xmlns:x="urn:vendor:extension"/>',
                 "extension", id="an extension element"),
]


@pytest.mark.parametrize(("marker", "name"), UNLISTED)
def test_what_EXHIBITS_calls_a_marker_does_not_hide_the_table_under_a_caption(
        marker, name):
    """`placement` kept its own list of ten marker tags, and `exhibits`
    reads every body child that is not a paragraph, a table or a content
    wrapper as a marker — Word's spelling marks among them. One of those
    between a caption and its table hid the exhibit from this module as a
    `bookmarkEnd` did before 48f17fd: `exhibits` named the table, `place`
    made no placement and `audit` counted no table. One definition now,
    imported."""
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + P("Таблица 1. Заголовок") + marker + TBL("шапка")
        + P("Примечание. Что-то.")))

    assert [p.moved for p in rep.placements] == [True]
    assert placement.audit(out).tables == 1
    assert names_of(out) == ["p", "p", name, "tbl", "p", "p"]


@pytest.mark.parametrize(("marker", "name"), UNLISTED)
@pytest.mark.parametrize(("layout", "said"), [
    pytest.param(lambda m: (P("Как показано в таблице 1, всё сходится.") + m
                            + TBL("макет") + P("Совершенно другой абзац.")
                            + P("Таблица 1. Заголовок") + TBL("шапка")),
                 "against that one", id="where it lands"),
    pytest.param(lambda m: (P("Прочая проза.") + TBL("верхний макет") + m
                            + P("Таблица 1. Заголовок") + TBL("шапка") + m
                            + TBL("нижний макет")
                            + P("Как показано в таблице 1, всё сходится.")),
                 "against each other", id="the hole it leaves"),
])
def test_only_a_PARAGRAPH_keeps_two_tables_apart(marker, name, layout, said):
    """`_would_join_tables`' measurement through Word: a bookmarkEnd, a
    commentRangeEnd and an XML comment between two tables each merged
    them, and only a paragraph kept them apart. The neighbours it
    compared were `_next_content`'s, which stepped over this module's
    ten marker tags and stopped at anything else — so a spelling mark
    or an extension element passed for a separator, and the move set
    the table against another with nothing but that between them.
    Not measured through Word for these two; the rule is the one that
    was, and refusing is the side that loses nothing."""
    out, rep = placement.place(parts(layout(marker)))

    assert [p.moved for p in rep.placements] == [False]
    assert any(said in x for x in rep.problems), rep.problems
    assert name in names_of(out)


def children_of(el: etree._Element) -> list[str]:
    """Each child by local name, an XML comment as `comment`."""
    return ["comment" if isinstance(c, etree._Comment)
            else etree.QName(c).localname for c in el]


#: a one-row table whose row properties carry a converter's comment
COMMENTED_ROW = (f"<w:tbl><w:tr><w:trPr>{COMMENT}"
                 '<w:jc w:val="center"/></w:trPr>'
                 "<w:tc><w:p><w:r><w:t>шапка</w:t></w:r></w:p></w:tc>"
                 "</w:tr></w:tbl>")


def test_a_COMMENT_inside_properties_is_stepped_over_not_ranked():
    """`_in_order` ranked every child of a `w:pPr` or `w:trPr` through
    `etree.QName`, and a comment's tag is the factory that makes one:
    `ValueError: Invalid input tag of type cython_function_or_method`,
    out of `place` before anything was reported. A comment is no
    property and has no rank; the new one goes in front of the first
    PROPERTY that outranks it, as it would without the comment."""
    out, _ = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Таблица 1. Заголовок",
            f'<w:pPr>{COMMENT}<w:jc w:val="left"/></w:pPr>')
        + COMMENTED_ROW))

    assert children_of(ppr_of(out, "Таблица 1.")) == [
        "comment", "keepNext", "spacing", "jc"]
    trpr = tbl_of(body_of(out)).find(f"{NS}tr/{NS}trPr")
    assert trpr is not None
    assert children_of(trpr) == ["comment", "cantSplit", "jc"]


def test_own_page_steps_over_a_COMMENT_in_the_header_rows_properties():
    """`own_page` writes `tblHeader` through the same `_in_order`, on the
    row whose properties a converter is likeliest to have annotated."""
    body = body_of(parts(P("Таблица 1. Заголовок") + COMMENTED_ROW))

    placement.own_page(list(body))

    trpr = tbl_of(body).find(f"{NS}tr/{NS}trPr")
    assert trpr is not None
    assert children_of(trpr) == ["comment", "tblHeader", "jc"]


@pytest.mark.parametrize("marker", [
    COMMENT, '<w:proofErr w:type="gramEnd"/>'],
    ids=["an XML comment", "a spelling mark"])
def test_a_marker_in_FRONT_of_the_caption_is_not_taken_for_it(marker):
    """The walk in front of a caption takes every marker now, not only
    bookmarks, so a block can open with a comment or a spelling mark —
    and both readings of «the caption is the first paragraph» ask
    `e.tag == W + "p"`: `_caption_of`, which names the placement, and
    `audit`, which reads the caption's `keepNext`. As `>=`, a comment's
    tag cannot be ordered against a string, and `proofErr` sorts above
    `p`: the placement is named "" and the caption reads as unbound."""
    out, rep = placement.place(parts(
        P("Как показано в таблице 1, всё сходится.")
        + P("Совершенно другой абзац.")
        + marker + P("Таблица 1. Заголовок") + TBL("шапка")))

    assert [p.caption for p in rep.placements] == ["Таблица 1. Заголовок"]
    assert placement.audit(out).ok


def test_the_walk_in_front_of_a_caption_stops_at_the_TOP_of_the_body():
    """`head > 0`. A caption at child 0 has nothing in front of it, and
    a walk reading `>= 0` (or `> -1`) asks about `kids[-1]` — the LAST
    child of the body, which in a manuscript under revision is often a
    marker. The walk then runs backwards from the END of the document
    and the block comes out of a slice that begins behind its own
    table: empty here, and `place` raises on it."""
    out, rep = placement.place(parts(
        P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Как показано в таблице 1, всё сходится.")
        + '<w:bookmarkEnd w:id="4"/>'))

    assert [p.moved for p in rep.placements] == [True]
    assert names_of(out) == ["p", "p", "tbl", "bookmarkEnd"]


def test_the_table_ABOVE_the_hole_is_looked_for_BACKWARDS():
    """`_paragraph_or_table(..., backwards=True)`. The block opens at its
    caption here, because the `bookmarkEnd` in front of it closes a range
    opened above the upper table and stays; so the walk for the neighbour
    ABOVE starts at that marker, and read forwards it arrives at the
    block's own caption — no table above, no refusal, and the two layout
    tables close together when the block leaves."""
    _out, rep = placement.place(parts(
        P("Прочая проза.") + '<w:bookmarkStart w:id="4" w:name="range"/>'
        + TBL("верхний макет") + '<w:bookmarkEnd w:id="4"/>'
        + P("Таблица 1. Заголовок") + TBL("шапка")
        + P("Примечание. Что-то.") + TBL("нижний макет")
        + P("Как показано в таблице 1, всё сходится.")))

    assert [p.moved for p in rep.placements] == [False]
    assert any("against each other" in x for x in rep.problems), rep.problems


#: a row carrying table-property EXCEPTIONS, as Word writes for a row whose
#: borders, width or margins differ from the table's
EXCEPTED_ROW = ("<w:tbl><w:tr><w:tblPrEx><w:tblBorders/></w:tblPrEx>"
                "<w:tc><w:p><w:r><w:t>шапка</w:t></w:r></w:p></w:tc>"
                "</w:tr></w:tbl>")


@pytest.mark.parametrize("writer", ["place", "own_page"])
def test_a_new_trPr_lands_AFTER_the_rows_tblPrEx(writer):
    """CT_Row is a SEQUENCE — `w:tblPrEx?`, then `w:trPr?`, then the
    cells — and both writers of row properties created theirs at index
    0, in front of exceptions the row already carried. Word repairs that
    on open, as it repairs a row mark written before `cantSplit`
    (`_TRPR_ORDER`, measured 2026-09-16), so no gate here ever said
    anything; every other reader of the package sees the invalid order
    until Word has opened and saved the file."""
    doc = parts(P("Как показано в таблице 1, всё сходится.")
                + P("Таблица 1. Заголовок") + EXCEPTED_ROW)

    if writer == "place":
        body = body_of(placement.place(doc)[0])
    else:
        body = body_of(doc)
        placement.own_page(list(body))

    row = tbl_of(body).find(NS + "tr")
    assert row is not None
    assert children_of(row)[:2] == ["tblPrEx", "trPr"]


# ---------------------------------------------------------- keep LAST --


def test_a_caption_at_the_very_TOP_of_the_first_sheet_is_found():
    """`while at >= 0` and `cursor = 0`. Offset 0 of the flowed text is
    a real place for a caption: a document that opens with its table, or
    a render that starts at the table's sheet. Read as `at > 0`, or with
    the first search starting at 1, that caption is on no sheet, and the
    straddle it makes is not reported.

    Last in the file, deliberately: three readings of `at + len(caption)`
    multiply by a zero offset and search the same place forever. The
    tests above kill those first, and `-x` stops there."""
    doc = parts(P("Table 1. Heading")
                + WIDE(("Capability", "Source"), ("Health", "Nussbaum")))

    def render(_parts):
        return ["Table 1. Heading Capability Source", "Health Nussbaum"]

    (straddle,) = rendered(placement.audit(doc, render=render))
    assert straddle.detail == "it starts on sheet 1 and ends on sheet 2"


# ------------------------------------------- review of 2026-12-20 ---------

TABBED = ("<w:p><w:r><w:t>Table 2.</w:t><w:tab/>"
          "<w:t>Every group</w:t></w:r></w:p>")


def test_exhibit_block_finds_a_caption_set_with_a_TAB():
    """`_exhibit_at` read the caption through this module's `_text`,
    where a tab is nothing: `Table 2.Every group` is no caption to
    `caption_re`, so the block was refused — "no caption paragraph
    containing 'Table 2.'" — for an exhibit `exhibits.exhibits`, the
    engine it then asks, finds. One reading now: `exhibits.text_of`."""
    doc = parts(P("Prose about Table 2.") + TABBED + TBL("a") + P("After."))

    block = placement.exhibit_block(doc, "Table 2.")

    assert [etree.QName(e).localname for e in block.elements] == ["p", "tbl"]
    # and the caller may write the caption as the page shows it
    assert placement.exhibit_block(doc, "Table 2. Every group").elements


def test_landscape_turns_an_exhibit_whose_caption_holds_a_TAB():
    sect = ('<w:sectPr><w:pgSz w:w="12240" w:h="15840"/></w:sectPr>')
    doc = parts(P("Prose about Table 2.") + TABBED + TBL("a")
                + P("After.") + sect)

    made = placement.landscape(doc, "Table 2.")

    assert made.sections == 3


TWO_AT_ONE = (P("Table 1 reports means, while Table 2 reports medians.")
              + P("Other prose.")
              + P("Table 1. Means") + TBL("a")
              + P("Table 2. Medians") + TBL("b"))


def test_two_tables_first_mentioned_in_ONE_paragraph_keep_their_order():
    """Each block went in directly after the anchor, in number order, so
    the second pushed the first down: anchor, Table 2, Table 1 — and no
    problem reported. A block now lands after the blocks of the same
    anchor that come before it."""
    out, rep = placement.place(parts(TWO_AT_ONE))

    assert rep.problems == [], rep.problems
    assert order(out) == [
        "p:Table 1 reports means, while",
        "p:Table 1. Means", "tbl:a",
        "p:Table 2. Medians", "tbl:b",
        "p:Other prose."]


def test_placing_two_tables_at_one_paragraph_TWICE_moves_nothing():
    """The second run reported `moved` for both again — two moves that
    cancelled, so the bytes agreed and the report did not."""
    once, _ = placement.place(parts(TWO_AT_ONE))
    twice, rep = placement.place(once)

    assert [p.moved for p in rep.placements] == [False, False]
    assert twice == once


def test_a_table_placed_ALONE_lands_after_the_one_already_at_its_anchor():
    """`only=[2]`: Table 1 already stands under the sentence that
    introduces both, and Table 2 belongs after it, not between."""
    out, rep = placement.place(parts(
        P("Table 1 reports means, while Table 2 reports medians.")
        + P("Table 1. Means") + TBL("a")
        + P("Other prose.")
        + P("Table 2. Medians") + TBL("b")), only=[2])

    assert rep.problems == [], rep.problems
    assert order(out)[:5] == [
        "p:Table 1 reports means, while",
        "p:Table 1. Means", "tbl:a",
        "p:Table 2. Medians", "tbl:b"]


def test_a_table_mentioned_FIRST_elsewhere_does_not_hold_the_place():
    """Table 1 stands under the paragraph, and is introduced further up:
    it is not one of this anchor's, so Table 2 goes straight after the
    sentence that introduces it, as it always did."""
    out, rep = placement.place(parts(
        P("Table 1 comes first.")
        + P("Table 2 reports medians.")
        + P("Table 1. Means") + TBL("a")
        + P("Table 2. Medians") + TBL("b")), only=[2])

    assert order(out)[:4] == [
        "p:Table 1 comes first.",
        "p:Table 2 reports medians.",
        "p:Table 2. Medians", "tbl:b"]
    assert rep.placements[0].moved


def test_the_gap_under_a_table_is_written_on_what_follows_it_AFTER_the_moves():
    """Spaced block by block, Table 1's gap went on "Other prose." — what
    followed it before Table 2 landed between them — and nothing kept
    Table 1 off Table 2's caption until a second run."""
    out, _ = placement.place(parts(TWO_AT_ONE))
    paras = body_of(out).findall(NS + "p")
    second = next(p for p in paras
                  if "Table 2. Medians" in placement.text_of(p))
    spacing = second.find(f"{NS}pPr/{NS}spacing")

    assert spacing is not None
    assert spacing.get(NS + "before") == "160"


# ------- a page break under a table: what `place` does TODAY (12-20) -----
#
# A paragraph with no text under a table is the block's, a page-break
# paragraph included. Leaving the break behind (struct-6) was tried and
# withdrawn the same day: these papers keep their exhibits at the end,
# one to a page, with a page-break paragraph between them, and with the
# breaks left behind three of them stood in a row at the tail — which
# is how blank sheets are made. Whether the break belongs to the table
# or to the page after it needs a render to say. This pins the outcome
# as it was before the attempt.

PAGE_BREAK = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'


def pages_of(out: dict[str, bytes]) -> list[str]:
    """`order`, with each page-break paragraph shown as "PB"."""
    body = body_of(out)
    return ["PB" if el.find(f".//{NS}br[@{NS}type='page']") is not None
            else text for el, text in zip(body, order(out), strict=True)]


def test_the_PAGE_BREAK_under_an_exhibit_at_the_end_travels_with_it():
    out, rep = placement.place(parts(
        P("Table 1 reports means.") + P("Middle.")
        + P("Table 2 reports medians.") + P("Conclusion.")
        + PAGE_BREAK + P("Table 1. Means") + TBL("a") + P("Note: one.")
        + PAGE_BREAK + P("Table 2. Medians") + TBL("b") + P("Note: two.")
        + PAGE_BREAK + P("Appendix text.")), fit=False, space=False)

    assert [p.moved for p in rep.placements] == [True, True]
    assert pages_of(out) == [
        "p:Table 1 reports means.",
        "p:Table 1. Means", "tbl:a", "p:Note: one.", "PB",
        "p:Middle.", "p:Table 2 reports medians.",
        "p:Table 2. Medians", "tbl:b", "p:Note: two.", "PB",
        "p:Conclusion.", "PB", "p:Appendix text."]
    # no two breaks stand together: no blank sheet
    assert "PB PB" not in " ".join(pages_of(out))


def test_an_EMPTY_paragraph_and_a_LINE_break_travel_with_the_table():
    """The spacer under a table is the block's, and a plain `w:br` is a
    line break: nothing about the page."""
    out, _ = placement.place(parts(
        P("Table 1 reports means.") + P("Other prose.")
        + P("Table 1. Means") + TBL("a")
        + "<w:p/>" + "<w:p><w:r><w:br/></w:r></w:p>"
        + '<w:p><w:pPr><w:pageBreakBefore w:val="0"/></w:pPr></w:p>'
        + P("More prose.")), fit=False, space=False)

    assert order(out) == ["p:Table 1 reports means.", "p:Table 1. Means",
                          "tbl:a", "p:", "p:", "p:", "p:Other prose.",
                          "p:More prose."]


# ------- a range opened above a table: what `place` does TODAY (12-20) ---
#
# A start marker hoisted in front of a caption travels with the block
# whatever it closes. Leaving one behind when its end lies outside the
# block (struct-12) was tried and withdrawn the same day: left behind,
# the start came out AFTER its end whenever the end sat in the next
# table's caption and that table moved too, and a block already under
# its anchor was moved out of the range that enclosed it. Which of the
# two orders Word forgives is a question for a render. These pin the
# outcome as it was before the attempt.

def kinds_of(out: dict[str, bytes]) -> list[str]:
    """Each body child: its text, or the marker it is with its id."""
    seq = []
    for el in body_of(out):
        name = el.tag.split("}")[-1]
        if name in ("p", "tbl"):
            text = "".join(t.text or "" for t in el.iter(NS + "t"))
            ends = "".join(f"[end {b.get(NS + 'id')}]"
                           for b in el.iter(NS + "bookmarkEnd"))
            seq.append(text + ends)
        else:
            seq.append(f"<{name} {el.get(NS + 'id')}>")
    return seq


RANGE_START = '<w:bookmarkStart w:id="3" w:name="r"/>'


def test_a_range_that_closes_in_the_NEXT_caption_keeps_its_order():
    """Both tables move, and the start goes with the first: the range
    still opens before it closes."""
    out, rep = placement.place(parts(
        P("Table 1 reports means.") + P("Middle.") + P("Table 2 too.")
        + P("Conclusion.") + RANGE_START
        + P("Table 1. Means") + TBL("a") + P("Note: one.")
        + P('Table 2. Medians<w:bookmarkEnd w:id="3"/>') + TBL("b")),
        fit=False, space=False)

    assert [p.moved for p in rep.placements] == [True, True]
    assert kinds_of(out) == [
        "Table 1 reports means.", "<bookmarkStart 3>", "Table 1. Means",
        "a", "Note: one.", "Middle.", "Table 2 too.",
        "Table 2. Medians[end 3]", "b", "Conclusion."]


def test_a_block_ALREADY_under_its_anchor_inside_a_range_is_not_moved():
    """The marker between the mention and the caption is the block's
    own first element, so the block already follows its anchor."""
    doc = parts(
        P("Table 1 reports means.") + RANGE_START
        + P("Table 1. Means") + TBL("a") + P("Note: one.")
        + P("More prose.")
        + P('Closing prose.<w:bookmarkEnd w:id="3"/>') + P("Conclusion."))

    out, rep = placement.place(doc, fit=False, space=False)

    assert [p.moved for p in rep.placements] == [False]
    assert kinds_of(out) == kinds_of(doc)


def test_a_range_closed_BEYOND_the_block_travels_with_its_start():
    """The withdrawn fix's own case, as it stands: the start goes up
    with the table and the range stretches over what lies between."""
    out, _ = placement.place(parts(
        P("Table 1 reports means.") + P("Middle.") + RANGE_START
        + P("Table 1. Means") + TBL("a") + P("Note: one.")
        + P("More prose.")
        + P('Closing prose.<w:bookmarkEnd w:id="3"/>')),
        fit=False, space=False)

    assert kinds_of(out) == [
        "Table 1 reports means.", "<bookmarkStart 3>", "Table 1. Means",
        "a", "Note: one.", "Middle.", "More prose.",
        "Closing prose.[end 3]"]


def test_clearing_keepNext_writes_NO_empty_pPr():
    """The last row's paragraphs and the note under the table must not
    keep with next, and the flag was cleared on `_ppr(el)` — which makes
    the `w:pPr` it is asked for. Every such paragraph that had none came
    out with an empty `<w:pPr/>`: bytes changed to say nothing (review,
    2026-12-20)."""
    out, _ = placement.place(parts(
        P("Table 1 reports means.") + P("Table 1. Means")
        + TBL("head", "last") + P("Note: none.")), space=False)
    xml = out["word/document.xml"].decode()

    assert "<w:pPr/>" not in xml, xml
    assert xml.count("<w:keepNext/>") == 2          # the caption, the row
    assert "<w:p><w:r><w:t>last</w:t>" in xml
    assert "<w:p><w:r><w:t>Note: none.</w:t>" in xml


def test_switching_the_binding_OFF_writes_no_empty_pPr_either():
    doc = parts(P("Table 1. Means") + TBL("head", "last") + P("Note: x."))
    body = body_of(doc)

    placement.keep_together(list(body), on=False)

    assert body.find(f".//{NS}pPr") is None
    assert body.find(f".//{NS}trPr") is None


def test_a_keepNext_that_is_THERE_is_still_cleared_from_the_last_row():
    keep = '<w:pPr><w:keepNext/><w:jc w:val="center"/></w:pPr>'
    doc = parts(P("Table 1. Means")
                + "<w:tbl><w:tr><w:tc>" + P("only", keep)
                + "</w:tc></w:tr></w:tbl>" + P("Note: x.", keep))
    body = body_of(doc)

    placement.keep_together(list(body))

    cell, note = body.findall(f".//{NS}p")[1:]
    for para in (cell, note):
        assert para.find(f"{NS}pPr/{NS}keepNext") is None
        assert para.find(f"{NS}pPr/{NS}jc") is not None


# ------------------- a table first mentioned in a LIST (review, 12-20) ---

THREE = (P("Table 1. A") + TBL("a") + P("Table 2. B") + TBL("b")
         + P("Table 3. C") + TBL("c") + P("Table 4. D") + TBL("d"))


def _anchors(prose: str) -> dict[placement.Label, str]:
    _, rep = placement.place(parts(prose + THREE), fit=False, space=False)
    return {pl.number: pl.anchor_text for pl in rep.placements}


@pytest.mark.parametrize(("sentence", "members"), [
    ("Tables 2 and 3 report the main results.", {2, 3}),
    ("Tables 2, 3 and 4 report the main results.", {2, 3, 4}),
    ("Tables 2, 3, and 4 report the main results.", {2, 3, 4}),
    ("Tables 2–4 report the main results.", {2, 3, 4}),
    ("Tables 2-4 report the main results.", {2, 3, 4}),
    ("Tables 1, 3–4 report the main results.", {1, 3, 4}),
    ("The Tables 2 and 3 appendix-free results hold.", {2, 3}),
    ("(Tables 2 and 3) report the main results.", {2, 3}),
    ("Tables 2 and 3 gain 4 pp. The rest is flat.", {2, 3}),   # no page
])
def test_every_member_of_a_LIST_is_mentioned_where_the_list_is(
        sentence, members):
    """The pattern captures the number after the label and nothing more,
    so "Tables 2 and 3" was a mention of no table at all — the plural
    was not the label — and Table 3 went to "Finally, Table 3 again",
    pages after the sentence that introduces it."""
    last = "Finally, Tables 1, 2, 3 and 4 again, in the conclusion."
    anchors = _anchors(P(sentence) + P("Robustness.") + P(last))

    assert {n for n, text in anchors.items() if text == sentence} == members
    assert {n for n, text in anchors.items() if text == last} == (
        {1, 2, 3, 4} - members)


def test_a_russian_list_is_read_the_same_way():
    anchors = _anchors(P("В таблицах 2 и 3 приведены результаты.")
                       + P("Наконец, таблица 3 ещё раз."))

    assert anchors[3] == "В таблицах 2 и 3 приведены результаты."


@pytest.mark.parametrize("sentence", [
    "In Table 2, 3 percent of households are poor.",   # a count
    "Table 2 has 3 columns.",
    "Table 2 and 3.5 percent of the sample.",          # a decimal
    "Tables 2, 3.",                                    # nothing joins on
    "Table 2 – 3 percent in all.",                     # a clause's dash
    "Tables 4–3 are reversed.",
    # After a SINGULAR label nothing is a list: each of these put Table 3
    # under the sentence, with no problem reported (review of the fix,
    # 2026-12-20).
    "The share is 12 percent in Table 2 and 3 percent elsewhere.",
    "Poverty falls in Table 2, and 3 regions drive it.",
    "Table 2-3 percent is the gap.",
    "See Table 2 and 3 other sources.",
    "Как видно из таблицы 2 и 3 процента выборки.",    # genitive SINGULAR
    # ...and after a plural one, a number before a unit is a count
    "In Tables 1 and 2, 3 percent of households are poor.",
    "Tables 1 and 2 and 3 percent of the sample.",
    "Tables 1, 2 and 3% of the sample.",
    "Tables 1–3 percent wide.",
])
def test_a_number_that_is_not_a_member_anchors_nothing(sentence):
    later = "Finally, Table 3 again, in the conclusion."
    anchors = _anchors(P(sentence) + P(later))

    assert anchors[3] == later


@pytest.mark.parametrize("sentence", [
    "Из таблиц 2 и 3 видно, что результаты устойчивы.",
    "По таблицам 2 и 3 видно, что результаты устойчивы.",
    "TABLES 2 AND 3 REPORT THE MAIN RESULTS.",
])
def test_a_PLURAL_label_is_what_opens_a_list(sentence):
    later = "Finally, Table 3 again, in the conclusion."
    anchors = _anchors(P(sentence) + P(later))

    assert anchors[3] == sentence


# ---- a list is the BUILT-IN pattern's reading, on its own label word ----
#
# "Plural" was decided on the last word before the digits, and with a
# caller's own pattern that word is not the label: under
# `Table\s*S(\d+)` the "S" of "Table S1" was an English plural, so
# "Table S1 and 2 other sources" was a list, and (for one commit) a
# plural with no list after it mentioned nothing and no table was
# placed (second review of the fixes, 2026-12-20). With a caller's
# pattern every match is ONE mention, as it was before lists were read.

def _under(prose: str, numbers: tuple[str, ...], word: str = "Table",
           *, caption: re.Pattern[str],
           mention: re.Pattern[str]) -> dict[placement.Label, str]:
    exhibits = "".join(P(f"{word} {n}. Caption") + TBL(f"t{n}")
                       for n in numbers)
    _, rep = placement.place(parts(prose + P("Tail.") + exhibits),
                             fit=False, space=False, caption=caption,
                             mention=mention)
    assert rep.problems == [], rep.problems
    return {pl.number: pl.anchor_text for pl in rep.placements}


CALLERS = {
    "S outside the group": (
        ("S1", "S2"), "Table", r"^\s*Table\s*S(\d+)\s*\.",
        r"Table\s*S(\d+)", "Table S1 reports means.",
        "Table S2 reports medians."),
    "a dotted letter": (
        ("S.1", "S.2"), "Table", r"^\s*Table\s*S\.(\d+)\s*\.",
        r"Tables?\s*S\.(\d+)", "Table S.1 reports means.",
        "Table S.2 reports medians."),
    "nos before the number": (
        ("1", "2"), "Table", r"^\s*Table\s*(\d+)\s*\.",
        r"Tables?\s+(?:No\.\s*|nos\s+)?(\d+)", "Table nos 1 reports means.",
        "Table No. 2 reports medians."),
    "a label that ends in s": (
        ("1", "2"), "Annexes", r"^\s*Annexes\s*(\d+)\s*\.",
        r"Annexes\s*(\d+)", "Annexes 1 reports means.",
        "Annexes 2 reports medians."),
}


@pytest.mark.parametrize("case", CALLERS.values(), ids=list(CALLERS))
def test_a_CALLERS_pattern_places_each_table_at_its_own_mention(case):
    numbers, word, caption, mention, first, second = case
    under = _under(P(first) + P("Middle.") + P(second), numbers, word,
                   caption=re.compile(caption), mention=re.compile(mention))

    assert list(under.values()) == [first, second]


@pytest.mark.parametrize("case", [
    (("S1", "S2"), "Table", r"^\s*Table\s*S(\d+)\s*\.", r"Table\s*S(\d+)",
     "See Table S1 and 2 other sources.", "Later, Table S2 gives medians."),
    (("1", "2"), "Annexes", r"^\s*Annexes\s*(\d+)\s*\.", r"Annexes\s*(\d+)",
     "Annexes 1 and 2 of them matter.", "Later, Annexes 2 is discussed."),
    (("1", "2"), "Table", r"^\s*Table\s*(\d+)\s*\.", r"Tables?\s*(\d+)",
     "Tables 1 and 2 report the results.", "Later, Table 2 gives medians."),
], ids=["S read as a plural", "a label ending in s", "the caller's plural"])
def test_a_CALLERS_pattern_reads_no_list(case):
    """Every match is one mention: the second number is found where the
    caller's pattern finds it."""
    numbers, word, caption, mention, first, second = case
    under = _under(P(first) + P("Middle.") + P(second), numbers, word,
                   caption=re.compile(caption), mention=re.compile(mention))

    assert list(under.values()) == [first, second]


@pytest.mark.parametrize("sentence", [
    "The room tables 2 groups of people.",
    "The committee tables 2, the chair said.",
    "The chair’s room tables 2 percent of the motions.",
])
def test_the_built_in_plural_with_NO_list_after_it_mentions_nothing(sentence):
    """"Tables" is in the built-in pattern so that a list can be read.
    With one number after it there is none, and before lists were read
    "tables 2" matched nothing — it is how the VERB is used."""
    later = "Finally, Table 2 again, in the conclusion."
    anchors = _anchors(P(sentence) + P(later))

    assert anchors[2] == later


# ---- a plural list of SOMEBODY ELSE'S tables is not the paper's ----
#
# The list reading pulled the paper's own Tables 1 and 2 up to a
# sentence about other tables: an appendix's, another work's cited with
# its pages, or no tables at all — "Timetables 1 and 2" (third review of
# the fixes, 2026-12-20). Before lists were read, the pattern did not
# match a plural, and each table went to its own later mention.

@pytest.mark.parametrize("sentence", [
    # the label is qualified as another series
    "Appendix Tables 1 and 2 report robustness.",
    "Supplementary Tables 1-3 report robustness.",
    "Supplemental Tables 1 and 2 report robustness.",
    "Annex Tables 1 and 2 report robustness.",
    "Online Tables 1 and 2 report robustness.",
    "Online Appendix Tables 1, 2 and 3 report robustness.",
    "APPENDIX TABLES 1 AND 2 REPORT ROBUSTNESS.",
    # a page reference in the same clause: a citation of another work
    "See Smith (2020), Tables 1 and 2, pp. 12-14.",
    "See Smith (2020), Tables 1 and 2 (pp. 12-14).",
    "See Tables 1 and 2 pp. 12–14 of the annex.",
    "See Smith (2020), Tables 1 and 2, p. 12.",
    "In Tables 1 and 2, 3 pp. 40-41 are cited.",
    # the label does not start a word
    "Timetables 1 and 2 changed.",
    "The vegetables 1 and 2 groups eat differ.",
])
def test_a_plural_list_of_OTHER_tables_anchors_none_of_the_papers(sentence):
    one, two = "Later, Table 1 appears.", "Later, Table 2 appears."
    anchors = _anchors(P(sentence) + P("Middle.") + P(one) + P(two))

    assert (anchors[1], anchors[2]) == (one, two)


@pytest.mark.parametrize("sentence", [
    "В приложении таблицах 1 и 2 приведены проверки.",
    "Из приложения таблиц 1 и 2 видно, что всё устойчиво.",
    "См. Иванов (2020), в таблицах 1 и 2, с. 12.",
])
def test_a_RUSSIAN_plural_of_other_tables_mentions_its_first_number(
        sentence):
    """What the pattern gave before lists were read: «таблиц\\w*» always
    matched, and captured the one number after it."""
    two = "Наконец, таблица 2 ещё раз."
    anchors = _anchors(P(sentence) + P("Middle.") + P(two))

    assert (anchors[1], anchors[2]) == (sentence, two)
