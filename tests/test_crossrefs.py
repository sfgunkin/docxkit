"""Bidirectional figure/table cross-references."""
from __future__ import annotations

import re

import pytest

from docxkit import crossrefs


def para(*runs: str, ppr: str = "") -> str:
    return f"<w:p>{ppr}{''.join(runs)}</w:p>"


def run(text: str, rpr: str = "") -> str:
    return f'<w:r>{rpr}<w:t xml:space="preserve">{text}</w:t></w:r>'


def doc(*paras: str) -> str:
    return "<w:document><w:body>" + "".join(paras) + "</w:body></w:document>"


def _with_caption_marks(xml: str) -> str:
    """Bookmark every caption, as :func:`crossrefs.link` leaves them.

    `link_more` links only to a caption that carries its bookmark
    (backlog S2, 2026-11-18), and runs after `link`, which plants them.
    Fixtures written before that rule spelled bare captions."""
    for i, cap in enumerate(reversed(crossrefs.find_captions(xml)), 900):
        p = xml[cap.start:cap.end]
        head = p.index("<w:r>") if "<w:r>" in p else p.index("<w:r ")
        p = (p[:head] + f'<w:bookmarkStart w:id="{i}" w:name="{cap.name}"/>'
             f'<w:bookmarkEnd w:id="{i}"/>' + p[head:])
        xml = xml[:cap.start] + p + xml[cap.end:]
    return xml


def paragraph_holding(xml: str, needle: str) -> str:
    """The single <w:p> whose visible text contains `needle`.

    Matching paragraphs with a non-greedy regex over the whole document
    silently spans from one paragraph into the next, so tests that do
    that assert against the wrong block.
    """
    hits: list[str] = re.findall(r"<w:p\b.*?</w:p>", xml, re.DOTALL)
    holding = [p for p in hits
               if needle in "".join(
                   re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p))]
    assert len(holding) == 1, f"{needle!r}: {len(holding)} paragraphs, need 1"
    return holding[0]


# --- naming -----------------------------------------------------------

def test_anchor_names_follow_the_house_convention():
    assert crossrefs.anchor_names("Table", "1") == ("Table1", "Table1txt")
    assert crossrefs.anchor_names("Figure", "3") == ("Figure3", "Figure3txt")


def test_anchor_names_sanitise_what_word_rejects():
    # Word bookmark names take only letters, digits and underscore
    assert crossrefs.anchor_names("Table", "3.2")[0] == "Table3_2"
    assert crossrefs.anchor_names("Figure", "A-1") == ("FigureA_1",
                                                       "FigureA_1txt")


# --- caption detection ------------------------------------------------

def test_caption_needs_a_separator_not_just_the_word():
    xml = doc(
        para(run("Table 1. Employment by age group")),   # caption
        para(run("Table 1 shows employment by age.")),   # prose, not a caption
    )
    caps = crossrefs.find_captions(xml)
    assert [c.name for c in caps] == ["Table1"]


def test_captions_found_for_both_labels_and_russian():
    xml = doc(para(run("Figure 2: Trends")), para(run("Таблица 4. Итоги")))
    assert [c.name for c in crossrefs.find_captions(xml)] == ["Figure2",
                                                             "Таблица4"]


# --- the forms Word writes: a field number, a mention cut into runs ----

def _seq_simple(k: int) -> str:
    """Insert Caption's form — ep3_sc's four captions (2026-11-05)."""
    return para(run("Table "),
                r'<w:fldSimple w:instr=" SEQ Table \* ARABIC ">'
                f"{run(str(k))}</w:fldSimple>", run(f": Costs {k}"))


def _seq_complex(k: int) -> str:
    return para(run("Figure "),
                '<w:r><w:fldChar w:fldCharType="begin"/></w:r>',
                r'<w:r><w:instrText xml:space="preserve"> SEQ Figure \* '
                "ARABIC </w:instrText></w:r>",
                '<w:r><w:fldChar w:fldCharType="separate"/></w:r>',
                run(str(k)), '<w:r><w:fldChar w:fldCharType="end"/></w:r>',
                run(f". Wages {k}"))


def _text(xml: str) -> str:
    return "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


#: "Tabl" | "e 1" inside the author's own HYPERLINK field: split, and
#: already a link, so nothing here may wrap it
_SPLIT_IN_A_FIELD = (
    '<w:r><w:fldChar w:fldCharType="begin"/></w:r>',
    '<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l "Other" '
    "</w:instrText></w:r>",
    '<w:r><w:fldChar w:fldCharType="separate"/></w:r>',
    run("Tabl"), run("e 1"),
    '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def test_a_caption_whose_NUMBER_IS_A_FIELD_is_linked_not_refused():
    """`find_captions` read these by visible text and `link` raised
    "caption label is split across runs" on the first (ep3_sc)."""
    xml = doc(*[para(run(f"Prose cites Table {k} and Figure {k}."))
                for k in (1, 2, 3)],
              *[_seq_simple(k) for k in (1, 2, 3)],
              *[_seq_complex(k) for k in (1, 2, 3)])

    out, report = crossrefs.link(xml)

    assert sorted(report.linked) == sorted(
        [f"Table{k}" for k in (1, 2, 3)] + [f"Figure{k}" for k in (1, 2, 3)])
    assert _text(out) == _text(xml)
    for k in (1, 2, 3):
        cap = paragraph_holding(out, f"Costs {k}")
        link = re.search(rf'<w:hyperlink w:anchor="Table{k}txt">(.*?)'
                         r"</w:hyperlink>", cap, re.DOTALL)
        assert link is not None
        assert "<w:fldSimple" in link.group(1) and "Table " in link.group(1)
        assert link.group(1).count('<w:rStyle w:val="Hyperlink"/>') == 2
        assert f'w:name="Table{k}"' in cap
        fig = paragraph_holding(out, f"Wages {k}")
        flink = re.search(rf'<w:hyperlink w:anchor="Figure{k}txt">(.*?)'
                          r"</w:hyperlink>", fig, re.DOTALL)
        assert flink is not None and 'w:fldCharType="end"' in flink.group(1)


def test_a_MENTION_split_across_runs_is_linked_and_bookmarked():
    """ep3_sc_accepted: "T" | "able " | "3", cut at rsid boundaries, read
    as no mention — while `link_more` could link the same split."""
    xml = doc(*[para(run("As "), run("T"), run("able "), run(f"{k} shows."))
                for k in (3, 5, 7)],
              *[para(run(f"Table {k}. Costs {k}")) for k in (3, 5, 7)])

    out, report = crossrefs.link(xml)

    assert sorted(report.linked) == ["Table3", "Table5", "Table7"]
    assert report.no_mention == []
    assert _text(out) == _text(xml)
    for k in (3, 5, 7):
        prose = paragraph_holding(out, f"{k} shows")
        assert re.search(
            rf'<w:bookmarkStart w:id="\d+" w:name="Table{k}txt"/>'
            rf'<w:hyperlink w:anchor="Table{k}">.*?</w:hyperlink>'
            r'<w:bookmarkEnd w:id="\d+"/>', prose, re.DOTALL)
        assert crossrefs._PENDING not in out


def _renumbered(k: int) -> str:
    """A co-author renumbered the mention with Track Changes on."""
    return para(run("As Table "),
                f'<w:del w:id="{900 + k}" w:author="Co" '
                'w:date="2026-11-01T00:00:00Z"><w:r><w:delText>9'
                "</w:delText></w:r></w:del>",
                f'<w:ins w:id="{950 + k}" w:author="Co" '
                f'w:date="2026-11-01T00:00:00Z">{run(str(k))}</w:ins>',
                run(" shows."))


def test_a_mention_straddling_a_TRACKED_change_is_reported_not_broken():
    """Review, 2026-11-09: the visible-span wrap sliced across the
    `w:ins`, `link` said linked, and the part was malformed — so
    `write_docx` refused it and every other table's links were lost."""
    from lxml import etree

    xml = doc(*[_renumbered(k) for k in (3, 5, 7)],
              para(run("Table 4 shows more.")),
              *[para(run(f"Table {k}. Costs {k}")) for k in (3, 4, 5, 7)])

    out, report = crossrefs.link(xml)

    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    etree.fromstring(out.replace("<w:document>", f"<w:document {ns}>", 1)
                     .encode())
    assert report.linked == ["Table4"]
    assert sorted(report.no_mention) == ["Table3", "Table5", "Table7"]


def test_a_split_mention_whose_CAPTION_cannot_be_wrapped_stops_nothing():
    """The mention now links, so the back step is reached — and a caption
    no wrap can take used to raise out of `link`, losing Table 4 too."""
    xml = doc(para(run("As "), run("T"), run("able "), run("3 shows.")),
              para(run("And Table 4 shows more.")),
              para('<w:t xml:space="preserve">Table 3. Costs</w:t>'),
              para(run("Table 4. Rates")))

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table4"]
    assert "not linked" in report.notes["Table3"]
    assert 'w:anchor="Table3"' not in out, "no link to a caption left bare"


def test_a_split_mention_in_STYLED_runs_wears_the_Hyperlink_style():
    """`wrap_visible_span` keeps a character style a run already has, so
    Emphasis runs came out linked and looking like plain text."""
    emph = '<w:rPr><w:rStyle w:val="Emphasis"/></w:rPr>'
    xml = doc(para(run("As "), run("Tab", emph), run("le 3", emph),
                   run(" shows.")),
              para(run("Table 3. Costs")))

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table3"]
    prose = paragraph_holding(out, "shows")
    link = re.search(r'<w:hyperlink w:anchor="Table3">(.*?)</w:hyperlink>',
                     prose, re.DOTALL)
    assert link is not None
    assert re.findall(r'w:rStyle w:val="(\w+)"', link.group(1)) == [
        "Hyperlink", "Hyperlink"]


# --- the core behaviour -----------------------------------------------

def test_link_creates_both_bookmarks_and_both_hyperlinks():
    xml = doc(
        para(run("Employment rises with age, as shown in Table 1 below.")),
        para(run("Table 1. Employment by age group")),
    )
    out, report = crossrefs.link(xml)

    assert report.linked == ["Table1"]
    # the in-text mention carries Table1txt and links to Table1
    assert 'w:name="Table1txt"' in out
    assert 'w:anchor="Table1"' in out
    # the caption carries Table1 and links back to Table1txt
    assert 'w:name="Table1"' in out
    assert 'w:anchor="Table1txt"' in out


def test_only_the_label_is_hyperlinked_not_the_sentence():
    xml = doc(
        para(run("Employment rises with age, as shown in Table 1 below.")),
        para(run("Table 1. Employment by age group")),
    )
    out, _ = crossrefs.link(xml)
    link = re.search(r"<w:hyperlink w:anchor=\"Table1\">.*?</w:hyperlink>",
                     out, re.DOTALL)
    assert link is not None
    assert "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>",
                              link.group(0))) == "Table 1"
    # and the surrounding words survive
    assert "Employment rises with age, as shown in " in out
    assert " below." in out


def test_surrounding_text_keeps_its_run_properties():
    rpr = "<w:rPr><w:i/><w:lang w:val=\"es-MX\"/></w:rPr>"
    xml = doc(
        para(run("See Table 2 for detail.", rpr=rpr)),
        para(run("Table 2. Detail")),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Table2"]
    # three runs come out of the split; the two plain ones keep <w:i/>
    mention = paragraph_holding(out, "See ")
    plain = [r for r in re.findall(r"<w:r>.*?</w:r>", mention, re.DOTALL)
             if "rStyle" not in r]
    assert len(plain) == 2, "expected text either side of the label"
    assert all("<w:i/>" in r and 'w:val="es-MX"' in r for r in plain)


def test_figure_one_does_not_match_figure_ten():
    xml = doc(
        para(run("Figure 10 reports the gap.")),
        para(run("Then Figure 1 reports the level.")),
        para(run("Figure 1. Level")),
        para(run("Figure 10. Gap")),
    )
    out, report = crossrefs.link(xml)
    assert set(report.linked) == {"Figure1", "Figure10"}

    # Figure1txt must sit in the "Figure 1" paragraph, not the "Figure 10" one
    paras = re.findall(r"<w:p>.*?</w:p>", out, re.DOTALL)
    holder = next(p for p in paras if 'w:name="Figure1txt"' in p)
    assert "reports the level" in holder


def test_a_lowercase_mention_is_linked():
    xml = doc(
        para(run("The results in table 1 are robust.")),
        para(run("Table 1. Employment")),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Table1"]
    assert 'w:name="Table1txt"' in paragraph_holding(out, "are robust.")


def test_a_russian_mention_is_linked_in_any_case_form():
    # DSI writes «Таблица 4» over the table and «в таблице 4» in the
    # text; matching only the caption form linked nothing at all there.
    xml = doc(
        para(run("Результаты представлены в таблице 4 ниже.")),
        para(run("Таблица 4. Итоговые оценки")),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Таблица4"]
    mention = paragraph_holding(out, "ниже.")
    assert 'w:anchor="Таблица4"' in mention
    # the inflected form is what gets hyperlinked, so the sentence reads
    link = re.search(r"<w:hyperlink[^>]*>.*?</w:hyperlink>", mention,
                     re.DOTALL)
    assert link is not None
    assert "таблице 4" in "".join(
        re.findall(r"<w:t[^>]*>([^<]*)</w:t>", link.group(0)))


def test_the_caption_is_not_treated_as_its_own_mention():
    # only the caption names the table; nothing in prose does
    xml = doc(para(run("Some prose.")), para(run("Table 5. Orphan")))
    out, report = crossrefs.link(xml)
    assert report.no_mention == ["Table5"]
    assert "Table5txt" not in out


def test_link_is_idempotent():
    xml = doc(
        para(run("As Table 1 shows, employment rises.")),
        para(run("Table 1. Employment")),
    )
    once, first = crossrefs.link(xml)
    twice, second = crossrefs.link(once)
    assert twice == once
    assert first.linked == ["Table1"]
    assert second.already_linked == ["Table1"]
    assert second.linked == []


def test_the_caption_is_re_found_by_NAME_not_by_where_it_sorts():
    """`c.name == cap.name`, twice — every edit shifts the offsets, so
    the caption is looked up again by name before it is touched.

    Written as `>=` the lookup takes the first caption that sorts at or
    after the one wanted, and a paper with a table before a figure hands
    it "Table1" when it asked for "Figure1" — T sorts after F. The
    figure's bookmarks are then built against the table's caption, and
    the report still counts three linked objects with balanced ids,
    which is all the fixture beside this one checks.

    So this asserts WHICH names came out and where each one landed."""
    xml = doc(
        para(run("Table 1 and Table 2 and Figure 1 follow.")),
        para(run("Table 1. One")),
        para(run("Table 2. Two")),
        para(run("Figure 1. Three")),
    )

    out, report = crossrefs.link(xml)

    assert sorted(report.linked) == ["Figure1", "Table1", "Table2"]
    assert sorted(re.findall(r'<w:bookmarkStart[^>]*w:name="([^"]+)"',
                             out)) == [
        "Figure1", "Figure1txt", "Table1", "Table1txt", "Table2", "Table2txt"]
    # and each caption bookmark is on its OWN caption
    for name, caption in (("Figure1", "Figure 1. Three"),
                          ("Table1", "Table 1. One"),
                          ("Table2", "Table 2. Two")):
        assert f'w:name="{name}"' in paragraph_holding(out, caption), name


def test_bookmark_ids_are_unique():
    xml = doc(
        para(run("Table 1 and Table 2 and Figure 1 follow.")),
        para(run("Table 1. One")),
        para(run("Table 2. Two")),
        para(run("Figure 1. Three")),
    )
    out, report = crossrefs.link(xml)
    assert len(report.linked) == 3
    ids = re.findall(r'<w:bookmarkStart w:id="(\d+)"', out)
    assert len(ids) == len(set(ids)), "duplicate bookmark id"
    starts = re.findall(r'<w:bookmark(Start|End)[^>]*w:id="(\d+)"', out)
    assert len([s for s, _ in starts if s == "Start"]) == \
        len([s for s, _ in starts if s == "End"]), "unbalanced bookmarks"


def test_existing_bookmark_ids_are_not_reused():
    xml = doc(
        para('<w:bookmarkStart w:id="47" w:name="intro"/>',
             run("As Table 1 shows."), '<w:bookmarkEnd w:id="47"/>'),
        para(run("Table 1. Employment")),
    )
    out, _ = crossrefs.link(xml)
    new = re.search(r'<w:bookmarkStart w:id="(\d+)" w:name="Table1txt"', out)
    assert new is not None and int(new.group(1)) > 47


def test_an_authors_own_hyperlink_keeps_its_anchor():
    xml = doc(
        para('<w:hyperlink w:anchor="custom_target">',
             run("Table 3"), "</w:hyperlink>", run(" is discussed here.")),
        para(run("Table 3. Discussed")),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Table3"]
    assert 'w:anchor="custom_target"' in out       # not rewritten
    assert 'w:name="Table3txt"' in out             # but bookmarked


def test_a_legacy_anchor_on_the_same_caption_is_retargeted():
    # AFI's earlier scheme: the caption carried `tbl3_caption` and the
    # mention pointed at it. Same destination, older name -> retarget.
    xml = doc(
        para('<w:hyperlink w:anchor="tbl3_caption">', run("Table 3"),
             "</w:hyperlink>", run(" is discussed here.")),
        para('<w:bookmarkStart w:id="7" w:name="tbl3_caption"/>',
             run("Table 3. Discussed"), '<w:bookmarkEnd w:id="7"/>'),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Table3"]
    assert "retargeted legacy anchor" in report.notes["Table3"]
    mention = paragraph_holding(out, "is discussed here.")
    assert 'w:anchor="Table3"' in mention
    assert 'w:anchor="tbl3_caption"' not in mention
    # the old bookmark survives — other links may still use it
    assert 'w:name="tbl3_caption"' in out


def test_a_legacy_anchor_in_the_gap_before_the_caption_is_retargeted():
    # AFI's afi_v11 places these BETWEEN paragraphs, as siblings of the
    # caption rather than inside it. Scanning only the caption paragraph
    # missed all four of them.
    xml = doc(
        para('<w:hyperlink w:anchor="fig4_caption">', run("Figure 4"),
             "</w:hyperlink>", run(" shows the index.")),
        # the bookmark is a sibling of the caption, sitting just before it
        '<w:bookmarkStart w:id="9" w:name="fig4_caption"/>'
        '<w:bookmarkEnd w:id="9"/>',
        para(run("Figure 4. Old-Age Sorting Index")),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Figure4"]
    assert "retargeted legacy anchor" in report.notes["Figure4"]
    assert 'w:anchor="Figure4"' in paragraph_holding(out, "shows the index.")


def test_caption_bookmark_sits_after_the_paragraph_properties():
    ppr = '<w:pPr><w:jc w:val="center"/></w:pPr>'
    xml = doc(
        para(run("As Table 1 shows.")),
        para(run("Table 1. Employment"), ppr=ppr),
    )
    out, _ = crossrefs.link(xml)
    caption = paragraph_holding(out, "Employment")
    assert caption.index("</w:pPr>") < caption.index('w:name="Table1"')
    # and the bookmark closes before the paragraph does
    assert caption.index("bookmarkEnd") < caption.index("</w:p>")


def test_caption_label_with_a_non_breaking_space_is_linked():
    xml = doc(
        para(run("As Table 1 shows.")),
        para(run("Table 1. Employment")),
    )
    out, report = crossrefs.link(xml)
    assert report.linked == ["Table1"]
    assert 'w:anchor="Table1txt"' in out


def test_a_label_split_across_runs_is_LINKED_through_its_visible_span():
    """It used to raise "split across runs" and stop the whole call; the
    visible-span wrap links it, both runs in the Hyperlink style."""
    xml = doc(
        para(run("As Table 1 shows.")),
        para(run("Table"), run(" 1. Employment")),      # Word rsid split
    )
    out, report = crossrefs.link(xml)

    assert report.linked == ["Table1"] and not report.notes
    cap = paragraph_holding(out, "Employment")
    link = re.search(r'<w:hyperlink w:anchor="Table1txt">(.*?)</w:hyperlink>',
                     cap, re.DOTALL)
    assert link is not None
    assert "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", link.group(1))) \
        == "Table 1"
    assert link.group(1).count('<w:rStyle w:val="Hyperlink"/>') == 2


def test_unlink_reports_NOTHING_removed_from_a_document_with_no_exhibits():
    """`return xml, 0`. The count is what a batch prints and what a
    person checks a step by — "24 removed" is the number that hid a
    wrong answer on Parental_style — so the no-exhibit answer has to be
    zero, not one. A paper's front matter and its response letter both
    go through this call with nothing to remove."""
    xml = doc(para(run("Prose with no exhibit in it at all.")))

    out, removed = crossrefs.unlink(xml)

    assert removed == 0
    assert out == xml, "and nothing touched"


def test_the_split_label_refusal_quotes_SIXTY_characters_of_the_caption():
    """`visible_text(para_xml)[:60]`. The message is how a person finds
    the caption Word split, and a caption is a sentence: uncut, the
    refusal prints the whole of it, and a run of them prints a page.
    Every fixture here has a caption short enough that the cut does
    nothing."""
    long_caption = ("Table 1. Employment by age group and sex, urban and "
                    "rural, 2019 to 2024, weighted")
    assert len(long_caption) > 60
    xml = doc(
        para(run("As Table 1 shows.")),
        # no run at all: nothing can wrap it, so it is refused by name
        para(f'<w:t xml:space="preserve">{long_caption}</w:t>'),
    )

    out, report = crossrefs.link(xml)

    message = report.notes["Table1"]
    assert "split across runs" in message and out == xml
    quoted = message.split("(", 1)[1].rsplit(")", 1)[0]
    assert quoted == repr(long_caption[:60]), quoted


def test_an_EMPTY_run_before_the_caption_label_is_stepped_over():
    """`continue`, not `break`, in the walk that finds the label. Word
    leaves empty runs everywhere — an rsid split, a deleted character,
    a language mark — and one in front of the caption puts a `w:t` with
    nothing in it ahead of the label.

    Under `break` the walk gives up on the first node that does not
    start with the label, which is that empty one, and the caption is
    refused as "split across runs" — the paper is stopped over a run
    holding no text at all."""
    xml = doc(
        para(run("As Table 3 shows, employment rises.")),
        para(run(""), run("Table 3. Employment by age")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table3"], report.format()
    caption = paragraph_holding(out, "Table 3. Employment by age")
    assert 'w:anchor="Table3txt"' in caption


def test_a_caption_that_could_not_be_linked_does_not_stop_the_ones_after():
    """`continue` again, in `link`'s own loop, on the NOT-FOUND arm: a
    mention whose label Word split across runs is reported and the run
    goes on. `break` there means the FIRST such caption ends the pass,
    and every exhibit after it is left plain while the report names only
    that one — the shape of a paper whose Table 1 was edited in Word."""
    xml = doc(
        para(run("As "), *_SPLIT_IN_A_FIELD, run(" shows, employment rises.")),
        para(run("Table 1. Employment")),
        para(run("And Table 2 shows more.")),
        para(run("Table 2. Employment by sex")),
    )

    out, report = crossrefs.link(xml)

    assert report.no_mention == ["Table1"]
    assert report.linked == ["Table2"], report.format()
    assert 'w:anchor="Table2"' in out


def test_only_restricts_the_work():
    xml = doc(
        para(run("Table 1 and Table 2 follow.")),
        para(run("Table 1. One")),
        para(run("Table 2. Two")),
    )
    out, report = crossrefs.link(xml, only=["Table2"])
    assert report.linked == ["Table2"]
    assert "Table1txt" not in out


# --- audit and unlink -------------------------------------------------

def test_audit_reports_each_state():
    xml = doc(
        para(run("As Table 1 shows.")),
        para(run("Table 1. Linked")),
        para(run("Table 9. Never mentioned")),
    )
    out, _ = crossrefs.link(xml)
    state = crossrefs.audit(out)
    assert state["linked"] == ["Table1"]
    assert state["mention_only"] == []
    assert "Table9" not in state["linked"]


def test_a_document_where_NOTHING_is_linked_is_not_a_clean_report():
    """A caption carrying NEITHER bookmark fell through all three
    buckets and was counted nowhere — which is the state of every
    caption in a manuscript nobody has run this over, and the one case
    the audit exists to report. Aging_Well's five exhibits printed the
    same all-zero line as a paper with no exhibits at all, and the
    paper's notes recorded it as "finds no captions" (2026-08-21)."""
    xml = doc(
        para(run("As Table 1 and Figure 2 show, the pattern holds.")),
        para(run("Table 1. Descriptive statistics")),
        para(run("Figure 2. The gap over time")),
    )

    state = crossrefs.audit(xml)

    assert state["unlinked"] == ["Figure2", "Table1"]
    assert state["linked"] == state["caption_only"] == []
    # …and once linked, they move out of it
    linked, _ = crossrefs.link(xml)
    assert crossrefs.audit(linked)["unlinked"] == []


def test_the_LABELS_are_the_papers_own_word_for_its_exhibits():
    """Aging_Well's fifth exhibit is a BOX. `link` has always taken the
    label set — the caption grammar fits — but a paper could not say so
    without a script."""
    xml = doc(
        para(run("Box 1 sets out how bounded rationality interacts.")),
        para(run("Box 1. Bounded rationality and the capability framework")),
    )

    assert crossrefs.audit(xml)["unlinked"] == []      # not an exhibit yet

    labels = ("Figure", "Table", "Box")
    assert crossrefs.audit(xml, labels=labels)["unlinked"] == ["Box1"]
    linked, report = crossrefs.link(xml, labels=labels)
    assert report.complete
    assert crossrefs.audit(linked, labels=labels)["linked"] == ["Box1"]


def test_audit_finds_a_dangling_anchor():
    xml = doc(para('<w:hyperlink w:anchor="Figure7">', run("Figure 7"),
                   "</w:hyperlink>"))
    assert crossrefs.audit(xml)["dangling"] == ["Figure7"]


# A resolving anchor is not a well-placed anchor. Parental Style carried
# Table5txt on the THIRD mention for a day and every audit in between
# said "linked 12, dangling 0" (2026-08-12); the caption's back-link
# jumps the reader past the discussion it belongs to.

def _mention(anchor: str, text: str, mark: str = "") -> str:
    link = f'<w:hyperlink w:anchor="{anchor}">{run(text)}</w:hyperlink>'
    if not mark:
        return para(link)
    return para(f'<w:bookmarkStart w:id="9" w:name="{mark}"/>{link}'
                '<w:bookmarkEnd w:id="9"/>')


def test_audit_reports_an_anchor_that_does_not_lead_its_mentions():
    xml = doc(
        _mention("Table5", "Table 5"),                      # the FIRST one
        para(run("Intervening prose.")),
        _mention("Table5", "Table 5", mark="Table5txt"),     # marker here
        para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 5. The caption")),
    )
    got = crossrefs.audit(xml)
    # The caption carries no link home, so this is `unreached` rather
    # than `linked` — both bookmarks are present and half the round trip
    # is missing, which is the state the bucket was added for. The
    # subject here is the line below it.
    assert got["unreached"] == ["Table5: the caption links back to nothing"]
    assert not got["linked"] and not got["dangling"]
    assert len(got["misplaced_anchor"]) == 1, got["misplaced_anchor"]
    line = got["misplaced_anchor"][0]
    assert line.startswith("Table5txt sits at ¶3")
    assert "the first at ¶1" in line


def test_the_misplaced_line_names_the_FIRST_mention_that_leads_it():
    """`ahead[0]`. The line exists to send a reader somewhere, and where
    it sends them is the EARLIEST mention that links past the marker —
    a later one is a place the reader has already scrolled through. One
    earlier mention makes `ahead[0]`, `ahead[1]` and `ahead[-1]` the
    same paragraph, which is what every fixture here had."""
    xml = doc(
        _mention("Table5", "Table 5"),                      # ¶1, the first
        _mention("Table5", "Table 5"),                      # ¶2, also ahead
        para(run("Intervening prose.")),
        _mention("Table5", "Table 5", mark="Table5txt"),    # ¶4, the marker
        para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 5. The caption")),
    )

    (line,) = crossrefs.audit(xml)["misplaced_anchor"]

    assert line.startswith("Table5txt sits at ¶4")
    assert "2 earlier mention(s)" in line
    assert "the first at ¶1" in line, line


def test_an_earlier_mention_is_found_from_paragraph_TEN_onwards():
    """`_where(paras, pos) != home`, and `_where` answers a STRING.

    Compared with `<` instead — the mutation this kills — the check
    reads "¶9" as coming AFTER "¶10", because that is what string order
    says, and a mention in a single-digit paragraph drops out of the
    finding as soon as the marker reaches the tenth. A paper's exhibits
    are not in its first nine paragraphs.

    The fixtures above are three and four paragraphs long, where every
    label is one digit and the two orders agree. The nine-then-ten pair
    is the shortest one where they do not."""
    filler = [para(run(f"Paragraph {i} of the introduction."))
              for i in range(1, 9)]
    xml = doc(
        *filler,                                         # ¶1..¶8
        _mention("Table5", "Table 5"),                   # ¶9, the first
        _mention("Table5", "Table 5", mark="Table5txt"),  # ¶10, the marker
        para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 5. The caption")),
    )

    (line,) = crossrefs.audit(xml)["misplaced_anchor"]

    assert line.startswith("Table5txt sits at ¶10")
    assert "1 earlier mention(s)" in line, line
    assert "the first at ¶9" in line, line


def test_the_marker_on_the_first_mention_is_reported_clean():
    xml = doc(
        _mention("Table5", "Table 5", mark="Table5txt"),
        _mention("Table5", "Table 5"),                       # a later one
        para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 5. The caption")),
    )
    assert crossrefs.audit(xml)["misplaced_anchor"] == []


_BREAK_RUN = '<w:r><w:rPr><w:b/></w:rPr><w:br w:type="page"/></w:r>'


_MARKER_RUN = "<w:r><w:lastRenderedPageBreak/></w:r>"


@pytest.mark.parametrize("caption_runs", [
    # a run of breaks only (the LFP_Inflows_ECA generator), reached past
    # a cached soft-break marker
    _MARKER_RUN + _BREAK_RUN + run("Figure 2. Employment"),
    # a run that opens on the break and goes on to its text
    '<w:r><w:rPr><w:b/></w:rPr><w:br w:type="page"/>'
    '<w:t xml:space="preserve">Figure 2. Employment</w:t></w:r>',
])
def test_a_caption_bookmark_starts_AFTER_a_leading_page_break(caption_runs):
    # Word resolves a bookmark before the break to the previous page:
    # 5 of 6 links in a country note landed one page early, audit clean.
    xml = doc(para(run("As Figure 2 shows, employment fell.")),
              para(caption_runs))
    out, _ = crossrefs.link(xml)
    cap = paragraph_holding(out, "Figure 2. Employment")
    start = cap.index('w:name="Figure2"')
    assert cap.rfind('w:type="page"') < start
    assert cap.rfind("lastRenderedPageBreak") < start
    assert cap.index("<w:t") > start          # the label is linked, split
    assert _BREAK_RUN in cap[:start]          # a split keeps its rPr
    assert "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", cap)) == (
        "Figure 2. Employment")
    assert crossrefs.audit(out)["misplaced_anchor"] == []


def test_a_cached_SOFT_break_marker_alone_neither_moves_nor_flags():
    """`w:lastRenderedPageBreak` records where Word last laid a soft break;
    a caption that opens on one starts the new page whichever side of it
    the bookmark is. Counting it flagged 32 captions on 170 corpus
    documents, none of them a link that landed early."""
    xml = doc(para(run("As Figure 2 shows, employment fell.")),
              para(_MARKER_RUN + run("Figure 2. Employment")))
    out, _ = crossrefs.link(xml)
    cap = paragraph_holding(out, "Figure 2. Employment")
    assert cap.index('w:name="Figure2"') < cap.index("lastRenderedPageBreak")
    assert crossrefs.audit(out)["misplaced_anchor"] == []


def test_audit_flags_a_caption_bookmark_opened_BEFORE_its_page_break():
    xml = doc(
        para(run("As ") + '<w:bookmarkStart w:id="2" w:name="Figure2txt"/>'
             '<w:hyperlink w:anchor="Figure2">' + run("Figure 2")
             + '</w:hyperlink><w:bookmarkEnd w:id="2"/>' + run(" shows.")),
        para('<w:bookmarkStart w:id="1" w:name="Figure2"/>' + _BREAK_RUN
             + '<w:hyperlink w:anchor="Figure2txt">' + run("Figure 2")
             + "</w:hyperlink>" + run(". Employment")
             + '<w:bookmarkEnd w:id="1"/>'))
    (line,) = crossrefs.audit(xml)["misplaced_anchor"]
    assert line.startswith("Figure2 opens before the page break"), line
    # the same paragraph with the break AFTER the text is not a finding
    late = xml.replace(_BREAK_RUN, "").replace(
        '<w:bookmarkEnd w:id="1"/>', _BREAK_RUN + '<w:bookmarkEnd w:id="1"/>')
    assert crossrefs.audit(late)["misplaced_anchor"] == []


def test_a_marker_inside_its_own_link_is_not_misplaced():
    """Whether the marker wraps the link or sits INSIDE it is a linker's
    choice that means nothing to a reader. Comparing raw offsets called
    100 of those a finding across the manuscripts on this machine —
    every one of them 'the first mention is this same paragraph'."""
    xml = doc(
        para(f'<w:hyperlink w:anchor="Table5">'
             f'<w:bookmarkStart w:id="9" w:name="Table5txt"/>'
             f'{run("Table 5")}<w:bookmarkEnd w:id="9"/></w:hyperlink>'),
        para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 5. The caption")),
    )
    assert crossrefs.audit(xml)["misplaced_anchor"] == []


def test_both_link_forms_count_as_mentions():
    """A work linked once as a field and once as an element is TWO
    mentions — Word rewrites a field into an element on every author
    save, so a manuscript mid-round holds one of each."""
    field = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             '<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l '
             '"Table5" \\h </w:instrText></w:r>'
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             + run("Table 5")
             + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    xml = doc(
        para(field),                                        # first, a FIELD
        _mention("Table5", "Table 5", mark="Table5txt"),
        para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 5. The caption")),
    )
    assert len(crossrefs.audit(xml)["misplaced_anchor"]) == 1


def test_relinking_an_unlinked_run_leaves_one_rstyle():
    """unlink_by_anchor left run properties alone by design until
    2026-12-14, so a wipe-and-rebuild round re-linked a run that still
    carried the Hyperlink style. It takes the style off now, but a run
    some other tool left styled can still arrive here. Two rStyle
    children is an rPr Word's schema rejects — 24 of them on Parental
    Style's R2 pass, and only lint could see it.
    """
    from docxkit.crossrefs import _with_hyperlink_style

    styled = ('<w:rPr><w:rStyle w:val="Hyperlink"/>'
              '<w:color w:val="1F3864"/></w:rPr>')
    assert _with_hyperlink_style(styled).count("<w:rStyle") == 1
    assert _with_hyperlink_style(styled) == styled          # idempotent

    plain = '<w:rPr><w:color w:val="000000"/></w:rPr>'
    out = _with_hyperlink_style(plain)
    assert out.count("<w:rStyle") == 1 and "Hyperlink" in out

    assert _with_hyperlink_style("").count("<w:rStyle") == 1

    other = '<w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
    out = _with_hyperlink_style(other)
    assert out.count("<w:rStyle") == 1, "a second style was added"
    assert "Hyperlink" in out


def test_wipe_and_relink_is_schema_clean():
    """End to end: link, unlink the whole scheme, link again — the
    round trip must not accumulate run properties."""
    from docxkit.citations import unlink_by_anchor
    from docxkit.lint import lint_parts

    xml = doc(
        para(run("As Table 1 shows, employment rises.")),
        para(run("Table 1. Employment")),
    )
    linked, _ = crossrefs.link(xml)
    wiped, _, _ = unlink_by_anchor(linked, r"^(Table|Figure)[A-Za-z0-9_.]+$")
    relinked, _ = crossrefs.link(wiped)

    problems = lint_parts({"word/document.xml": relinked.encode("utf-8")})
    assert not [p for p in problems if "rStyle" in p], problems
    for m in re.finditer(r"<w:rPr>.*?</w:rPr>", relinked, re.DOTALL):
        assert m.group(0).count("<w:rStyle") <= 1, m.group(0)


def test_a_bookmark_in_another_part_is_not_dangling():
    """A link and its bookmark need not share a part: a work cited only
    in a footnote keeps its in-text bookmark in footnotes.xml while the
    reference entry links to it from the body. Reading the body alone
    called four such pairs dangling on Parental Style — and the false
    flag was written off as a quirk twice before being read as the bug.
    """
    body = doc(para('<w:hyperlink w:anchor="Smith2020txt">',
                    run("Smith, A. (2020)"), "</w:hyperlink>"))
    notes = doc(para('<w:bookmarkStart w:id="9" w:name="Smith2020txt"/>'
                     '<w:bookmarkEnd w:id="9"/>', run("(Smith 2020)")))

    assert crossrefs.audit(body)["dangling"] == ["Smith2020txt"]
    assert crossrefs.audit(body, also=notes)["dangling"] == []
    assert crossrefs.audit(body, also=[notes])["dangling"] == []
    # a genuinely dangling anchor still reports with `also` supplied
    assert crossrefs.audit(
        doc(para('<w:hyperlink w:anchor="Figure7">', run("Figure 7"),
                 "</w:hyperlink>")), also=notes)["dangling"] == ["Figure7"]


def test_unlink_restores_a_plain_document():
    xml = doc(
        para(run("As Table 1 shows, employment rises.")),
        para(run("Table 1. Employment")),
    )
    linked, _ = crossrefs.link(xml)
    plain, removed = crossrefs.unlink(linked)
    assert removed == 2
    assert "w:hyperlink" not in plain
    assert "bookmarkStart" not in plain
    # and its END too: Word pairs the two by id, and one left behind is
    # a document that opens with a repair prompt rather than a document
    # with a stray tag in it
    assert "bookmarkEnd" not in plain
    # the words are all still there
    assert "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", plain)) == \
        "As Table 1 shows, employment rises.Table 1. Employment"


def test_link_finds_the_label_run_whatever_follows_its_NAME():
    """The run holding a mention or a caption label was found as the
    last `<w:r>` or `<w:r ` before its text. A run opened `<w:r\\n…` —
    legal XML, though no corpus package writes one — was no run, and
    neither the mention nor the caption was linked."""
    xml = doc(
        para(run("As Table 1 shows, employment rises.")),
        para(run("Table 1. Employment")),
    ).replace("<w:r>", '<w:r\nw:rsidR="00A1B2C3">')

    linked, _ = crossrefs.link(xml)

    assert linked.count("<w:hyperlink") == 2, linked


#: A linked document as other producers spell it. Each is the same
#: markup Word would read identically; each was read by one spelling.
_RESPELLED = {
    "bookmarkStart name-first": (
        r'<w:bookmarkStart w:id="(\d+)" w:name="([^"]+)"/>',
        r'<w:bookmarkStart w:name="\2" w:id="\1"/>'),
    "bookmarkEnd displaced": (
        r'<w:bookmarkEnd w:id="(\d+)"/>',
        r'<w:bookmarkEnd w:id="\1" w:displacedByCustomXml="next"/>'),
    "rStyle closed with a space": (
        r'<w:rStyle w:val="Hyperlink"/>', r'<w:rStyle w:val="Hyperlink" />'),
}


@pytest.mark.parametrize("spelling", sorted(_RESPELLED))
def test_unlink_restores_a_plain_document_in_ANOTHER_spelling(spelling):
    """Name-first starts (97 in 7 of 2,954 corpus packages), ends with
    `w:displacedByCustomXml` (3 in 1), and a Hyperlink style closed ` />`
    (739 in 20). The start was read with `w:name` LAST, the end with
    `w:id` alone, the style as `…"/>`: each left behind what unlink
    exists to remove — a bookmark, its end, or blue text linking
    nowhere."""
    xml = doc(
        para(run("As Table 1 shows, employment rises.")),
        para(run("Table 1. Employment")),
    )
    linked, _ = crossrefs.link(xml)
    pattern, spelled = _RESPELLED[spelling]
    respelled = re.sub(pattern, spelled, linked)
    assert respelled != linked

    plain, removed = crossrefs.unlink(respelled)

    assert removed == 2
    assert "bookmarkStart" not in plain and "bookmarkEnd" not in plain
    assert "Hyperlink" not in plain and "w:hyperlink" not in plain


def test_unlink_leaves_other_hyperlinks_alone():
    xml = doc(
        para('<w:hyperlink r:id="rId9">', run("a citation"), "</w:hyperlink>",
             run(" and Table 1.")),
        para(run("Table 1. Employment")),
    )
    linked, _ = crossrefs.link(xml)
    plain, _ = crossrefs.unlink(linked)
    assert 'r:id="rId9"' in plain
    assert "a citation" in plain


def test_citation_bookmarks_are_not_mistaken_for_figure_mentions():
    # The papers use the same <name>txt convention for citations, so a
    # naive scan for bookmarks ending in "txt" reported 48 citations as
    # figures whose caption had gone missing.
    xml = doc(
        para('<w:bookmarkStart w:id="2" w:name="Halliday2020txt"/>',
             run("Halliday (2020) finds the opposite."),
             '<w:bookmarkEnd w:id="2"/>'),
        para(run("As Table 1 shows.")),
        para(run("Table 1. Employment")),
    )
    _, report = crossrefs.link(xml)
    assert report.no_caption == []
    assert report.linked == ["Table1"]


def test_link_reports_a_mention_whose_caption_is_gone():
    xml = doc(
        para('<w:bookmarkStart w:id="3" w:name="Table8txt"/>',
             run("Table 8 was deleted."), '<w:bookmarkEnd w:id="3"/>'),
    )
    _, report = crossrefs.link(xml)
    assert report.no_caption == ["Table8"]
    assert not report.complete


def test_a_misnumbered_caption_bookmark_reports():
    """LI7's 'Figure 5' caption carries bookmark Figure6 — every link
    works, one renumbering behind; existence checks cannot see it."""
    from conftest import make_parts, para, run, write  # noqa: F401

    from docxkit.crossrefs import audit
    xml = ("<w:document><w:body>"
           + para(run("Figure 5 shows the trend."))
           + para('<w:bookmarkStart w:id="9" w:name="Figure6"/>'
                  '<w:bookmarkEnd w:id="9"/>'
                  + run("Figure 5: The trend over time"))
           + "</w:body></w:document>")
    report = audit(xml)
    assert report["misnamed"] == ["Figure6 on the 'Figure 5' caption"]


# --- link_more: every later mention, forward only ----------------------

def test_link_more_links_every_later_mention_forward_only():
    xml = doc(
        para(run("Table 1 shows levels.")),
        para(run("As Table 1 confirms, and Table 1 again.")),
        para(run("Table 1. Employment")),
    )
    xml, report = crossrefs.link(xml)
    assert report.linked == ["Table1"]
    xml, counts = crossrefs.link_more(xml)
    assert counts == {"Table1": 2}
    later = paragraph_holding(xml, "confirms")
    assert later.count('w:anchor="Table1"') == 2
    assert "Table1txt" not in later          # forward only, no back-link
    xml2, counts2 = crossrefs.link_more(xml)
    assert counts2 == {} and xml2 == xml     # idempotent


def test_link_more_links_range_and_list_continuations():
    xml = doc(
        para(run("Table 3 shows one thing.")),
        para(run("Table 4 shows another.")),
        para(run("Table 5 shows a third.")),
        para(run("Results appear in Tables 3 to 5, as noted, and in "
                 "Tables 3, 4 and 5 alike.")),
        para(run("Table 3. First")),
        para(run("Table 4. Second")),
        para(run("Table 5. Third")),
    )
    xml, _ = crossrefs.link(xml)
    xml, _counts = crossrefs.link_more(xml)
    p = paragraph_holding(xml, "as noted")
    assert p.count('w:anchor="Table3"') == 2   # both "Tables 3" heads
    assert 'w:anchor="Table4"' in p            # the bare "4"
    assert p.count('w:anchor="Table5"') == 2   # both bare "5"s


def test_a_continuation_does_not_reach_across_ANOTHER_label():
    """Backlog S2, 2026-09-18: the window was clause-bound and not
    label-bound, so the 3 of "Figures 1 and 3" — 22 characters past
    "Tables 1" — was linked to Table 3. Over the corpus the bound
    removed 9 matches of 914, every one of them this shape
    ("Figures 8–9" claimed by Table 9), and added none."""
    xml = doc(
        para(run("Compare Tables 1 and 2 with Figures 1 and 3, and see "
                 "Figures 2 here.")),
        para(run("Table 3. Employment by sector.")),
        para(run("Figure 3. Trends in employment.")),
        para(run("Figure 5. Wages.")),
        para(run("Table 5. Hours.")),
    )

    xml, counts = crossrefs.link_more(_with_caption_marks(xml))

    p = paragraph_holding(xml, "Compare")
    assert 'w:anchor="Table3"' not in p, counts
    assert 'w:anchor="Figure3"' in p                 # the 3 is the figure's


@pytest.mark.parametrize(("prose", "anchor"), [
    ("Tables 1 and 5 report it.", "Table5"),
    ("Figures 2 to 5 report it.", "Figure5"),
    ("Tables 1, 2 and 5 then Figures 1 and 5 report it.", "Table5"),
])
def test_a_continuation_WITHIN_its_own_series_still_links(prose, anchor):
    xml = doc(para(run(prose)), para(run("Table 5. Hours.")),
              para(run("Figure 5. Wages.")))

    xml, _ = crossrefs.link_more(_with_caption_marks(xml))

    assert f'w:anchor="{anchor}"' in paragraph_holding(xml, "report it")


def test_link_more_does_not_link_prose_ranges():
    # "age 3 to 5" is not a table list; words between the label's number
    # and the candidate break the continuation.
    xml = doc(
        para(run("Table 3 shows children age 3 to 5 by cohort.")),
        para(run("Table 3. First")),
        para(run("Table 5. Second")),
    )
    xml, _ = crossrefs.link(xml)
    xml, counts = crossrefs.link_more(xml)
    assert counts.get("Table5", 0) == 0


# --- link_more keeps the marker on the FIRST mention ---------------------
#
# Aging_Well, 2026-09-11 (backlog S4; R87 on 3 Sep was the first time): a
# hand pass rewrote the paragraph holding Figure 2's first mention, Word
# stripped its link and bookmark, `citations.link_all` re-minted
# `Figure2txt` on the LATER mention that still carried a link, `link` saw
# both bookmarks and skipped, and `link_more` linked the earlier mention
# forward-only. `audit` said `misplaced_anchor`; a script re-homed it.

CAPTION2 = para('<w:bookmarkStart w:id="1" w:name="Figure2"/>'
                '<w:bookmarkEnd w:id="1"/>' + run("Figure 2. The framework"))


def test_link_more_moves_the_marker_onto_the_earlier_mention_it_links():
    # The audit cannot see the misplacement YET — the earlier mention is
    # plain, and `misplaced_anchor` counts links. It appeared the moment
    # link_more linked it, which is how the paper found it.
    xml = doc(
        para(run("Figure 2 shows the framework.")),        # plain: stripped
        para(run("Intervening prose.")),
        _mention("Figure2", "Figure 2", mark="Figure2txt"),  # re-minted here
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Figure2": 1, "Figure2txt moved": 1}
    first = paragraph_holding(out, "shows the framework")
    assert 'w:anchor="Figure2"' in first and 'w:name="Figure2txt"' in first
    assert out.count('w:name="Figure2txt"') == 1, "one marker, moved"
    assert crossrefs.audit(out)["misplaced_anchor"] == []
    assert _visible(out) == _visible(xml), "the apparatus lane changes no word"
    again, counts2 = crossrefs.link_more(out)
    assert counts2 == {} and again == out, "a second run does nothing"


def test_a_marker_already_on_the_first_mention_is_not_touched():
    xml = doc(
        _mention("Figure2", "Figure 2", mark="Figure2txt"),
        para(run("Figure 2 again, plain.")),
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Figure2": 1}
    assert out.count('w:name="Figure2txt"') == 1
    assert out.index('w:name="Figure2txt"') < out.index("again, plain"), \
        "the marker stays on the first mention"


def test_a_marker_the_helper_cannot_move_ahead_is_left_and_said_so():
    """The earlier mention is a REF field, which counts as a mention and
    is not a link `wrap_link_in_bookmark` can wrap: the rebuilt marker
    would land where it began, so it is not moved, and the audit still
    reports the misplacement."""
    ref = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
           '<w:r><w:instrText xml:space="preserve"> REF Figure2 </w:instrText>'
           '</w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
           + run("2") + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    xml = doc(
        para(run("See ") + ref + run(" for the framework.")),
        _mention("Figure2", "Figure 2", mark="Figure2txt"),
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {}, (
        "nothing linked and nothing moved: the rebuilt marker would land "
        "in the paragraph it started in, so the walk leaves it alone "
        "rather than reporting a move it did not make")
    assert out.count('w:name="Figure2txt"') == 1
    assert crossrefs.audit(out)["misplaced_anchor"]


def test_new_bookmark_ids_clear_the_other_parts():
    """Bookmark ids are unique document-wide, not part-wide.

    Minting from the body alone can hand back an id footnotes.xml is
    already using, and Word pairs bookmarkStart/End by id — the same
    "unreadable content" class as a duplicate name. citations has always
    passed every part to the allocator; this module used not to.
    """
    body = doc(para(run("As Table 1 shows, the effect is small.")),
               para(run("Table 1. Results")))
    foot = ('<w:footnotes><w:footnote w:id="2"><w:p>'
            '<w:bookmarkStart w:id="900" w:name="Palloni2016txt"/>'
            '<w:bookmarkEnd w:id="900"/>'
            "</w:p></w:footnote></w:footnotes>")

    linked, _ = crossrefs.link(body, other_parts=[foot])
    ids = [int(i) for i in re.findall(r'<w:bookmarkStart w:id="(\d+)"',
                                      linked)]
    assert ids and min(ids) > 900

    # and without the other part, the collision is exactly what happens
    naive, _ = crossrefs.link(body)
    naive_ids = [int(i) for i in re.findall(r'<w:bookmarkStart w:id="(\d+)"',
                                            naive)]
    assert min(naive_ids) < 900


def test_an_ampersand_survives_being_linked():
    """Found by the property suite, and it corrupted the page.

    The text taken from a `w:t` is ALREADY XML-escaped; escaping it
    again turned a caption reading "Income & wealth" into one reading
    "Income &amp; wealth" — visible to the reader, in the manuscript.
    """
    from docxkit._xml import visible_text
    xml = doc(
        para(run("R&amp;D spending rises, see Table 1 below &amp; after.")),
        para(run("Table 1. Income &amp; wealth")))
    out, report = crossrefs.link(xml)
    assert report.linked == ["Table1"]
    assert visible_text(out) == visible_text(xml)
    assert "&amp;amp;" not in out


def test_a_less_than_sign_survives_being_linked():
    from docxkit._xml import visible_text
    xml = doc(para(run("For p &lt; 0.05 see Table 2 below.")),
              para(run("Table 2. Results where p &lt; 0.05")))
    out, _ = crossrefs.link(xml)
    assert visible_text(out) == visible_text(xml)
    assert "&amp;lt;" not in out


# --- runs that hold more than a w:t -----------------------------------


def test_a_caption_run_with_two_text_nodes_keeps_both():
    """Word splits text at rsid boundaries, so one run routinely holds
    several w:t. Rebuilding the run from the ONE matched w:t dropped the
    rest: a caption stored as "Table 1. " + "Results" came back reading
    "Table 1." with the title gone, and no text-level check would show
    it because the linker is not supposed to change text at all."""
    d = doc(para('<w:r><w:t xml:space="preserve">Table 1. </w:t>'
                 '<w:t xml:space="preserve">Results</w:t></w:r>'),
            para(run("See Table 1 for detail.")))
    out, _ = crossrefs.link(d)
    assert "Results" in "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", out))


@pytest.mark.parametrize("extra,marker", [
    ("<w:br/>", "<w:br/>"),
    ('<w:footnoteReference w:id="3"/>', "footnoteReference"),
    ("<w:tab/>", "<w:tab/>"),
])
def test_a_run_child_beside_the_text_survives_linking(extra, marker):
    """A run may carry a break, a tab, a drawing or a note reference
    alongside its text. None of them is visible to a text diff, so
    dropping one is silent."""
    d = doc(para(f'<w:r><w:t xml:space="preserve">Table 1. Results</w:t>'
                 f"{extra}</w:r>"),
            para(run("See Table 1 for detail.")))
    out, _ = crossrefs.link(d)
    assert marker in out, f"{marker} was dropped"


# --- number boundaries -------------------------------------------------


def test_a_hyphen_suffixed_exhibit_is_its_own_object():
    """"Table 1-A" is a different table from "Table 1". Matching the
    prefix linked the wrong one and left "-A" as orphaned plain text."""
    d = doc(para(run("Table 1. Main")), para(run("Table 1-A. Appendix")),
            para(run("See Table 1-A and Table 1.")))
    out, rep = crossrefs.link(d)
    assert sorted(rep.linked) == ["Table1", "Table1_A"]
    assert not rep.no_mention, rep.format()
    linked = dict(re.findall(
        r'<w:hyperlink w:anchor="([^"]+?)(?:txt)?">.*?<w:t[^>]*>([^<]+)',
        out, re.DOTALL))
    assert linked["Table1_A"] == "Table 1-A"


def test_a_hyphen_range_still_links_its_first_number():
    """The other side of the same hyphen: "Tables 1-3" is a RANGE, and
    refusing every hyphen would stop the 1 being linked at all. A digit
    continues a range, a letter starts a suffix."""
    d = doc(para(run("Table 1. A")), para(run("Table 2. B")),
            para(run("Table 3. C")), para(run("See Tables 1-3 for detail.")))
    _, rep = crossrefs.link(d)
    assert rep.linked == ["Table1"]


# --- idempotency reads elements, not text ------------------------------


def test_the_already_linked_check_reads_bookmarks_not_prose():
    """`w:name="Table1"` occurring anywhere — in a w:t, in some other
    attribute — read as "already bookmarked", and the caption silently
    got none."""
    d = doc(para(run('Table 1. A note on w:name="Table1" conventions')),
            para(run("See Table 1 for detail.")))
    out, _ = crossrefs.link(d)
    names = re.findall(r'<w:bookmarkStart[^>]*w:name="([^"]+)"', out)
    assert "Table1" in names and "Table1txt" in names


# --- Russian label forms ----------------------------------------------


@pytest.mark.parametrize("phrase,matches", [
    ("рисунок 1", True), ("рисунка 1", True), ("рисунке 1", True),
    ("рисунком 1", True), ("рисунков 1", True),
    ("рисуночный 1", False), ("рисованию 1", False), ("рису 1", False),
    ("таблица 1", True), ("таблице 1", True), ("таблицы 1", True),
    ("таблицами 1", False), ("табло 1", False),
])
def test_russian_label_stems_accept_inflections_but_not_neighbours(
        phrase, matches):
    """The stem forms are deliberately loose enough for Russian case
    endings. Pinning the close non-matches is what stops a future widening
    from swallowing an unrelated word."""
    label = "Рисунок" if phrase.startswith("рис") else "Таблица"
    form = crossrefs.LABEL_FORMS[label]
    got = re.match(form + r"\s+1\b", phrase, re.IGNORECASE) is not None
    assert got is matches, phrase


# ---------------------------------------- what the mutation sweep found ---
#
# 841 mutants, 168 real survivors (2026-08-11), and every one below was
# CONFIRMED by applying it to the source and watching the whole suite
# stay green. The narrow suite invents survivors on its own — three
# candidates from the same run turned out to be covered by test_cli.py —
# so a survivor is a question until the full suite has been asked.


def test_a_report_is_complete_only_when_BOTH_halves_are_empty():
    """`not self.no_mention and not self.no_caption` is what the CLI
    exits on — `return 0 if report.complete else 1` — so each half has
    to be able to fail it alone. The suite asserted the caption half
    only, and a report with an unlinkable MENTION in it would have
    exited 0: a batch step that says the paper is linked when it is
    not."""
    clean = crossrefs.LinkReport()
    clean.linked.append("Table1")
    assert clean.complete is True

    no_mention = crossrefs.LinkReport()
    no_mention.no_mention.append("Table2")
    assert no_mention.complete is False

    no_caption = crossrefs.LinkReport()
    no_caption.no_caption.append("Figure9")
    assert no_caption.complete is False


def test_a_report_says_every_kind_of_thing_it_found():
    """Four survivors sat on format()'s branches. A report that counts
    what it will not name is the failure compare's renderer had, where
    eleven mutants each emptied one loop and none could be killed."""
    rep = crossrefs.LinkReport()
    rep.linked.append("Table1")
    rep.no_mention.append("Table2")
    rep.no_caption.append("Figure9")
    rep.field_form.append("Table3")
    rep.notes["Table4"] = "mention found but its label is split across runs"
    out = rep.format()
    assert "linked 1" in out
    assert "Table2" in out and "no in-text mention" in out
    assert "Figure9" in out and "no caption" in out
    assert "Table3" in out and "WORD FIELD" in out
    assert "Table4" in out and "split across runs" in out


# --- the mention that is already a hyperlink: which MODE comes back -----

def _already_linked(anchor: str, *, legacy_in_gap: str = "") -> str:
    mention = para(run("As "),
                   f'<w:hyperlink w:anchor="{anchor}">'
                   + run("Table 1") + "</w:hyperlink>",
                   run(" shows, the gap is wide."))
    gap = (f'<w:bookmarkStart w:id="77" w:name="{legacy_in_gap}"/>'
           '<w:bookmarkEnd w:id="77"/>') if legacy_in_gap else ""
    return doc(para(run("Opening prose.")), mention,
               gap + para(run("Table 1. Employment by age")))


@pytest.mark.parametrize("anchor, note, legacy", [
    ("Table1", "wrapped an existing hyperlink", ""),
    ("fig4_caption", "retargeted legacy anchor", "fig4_caption"),
    ("Figure7", "kept the author's own anchor", ""),
])
def test_every_mode_reaches_the_report(anchor, note, legacy):
    """`mode == "NOT-FOUND"` and `mode != "linked"` are what put these in
    the report, and both survived as ORDERINGS (`<`, `>`): one fixture
    puts every value on one side of a string comparison, so half of all
    real disagreements pass. The fix is fixtures on both sides, which is
    what these three are — the same shape as the guard survivors on
    revision's gates."""
    _, rep = crossrefs.link(_already_linked(anchor, legacy_in_gap=legacy))
    assert note in rep.notes.get("Table1", ""), rep.format()
    assert rep.linked == ["Table1"]

def test_a_legacy_bookmark_on_ANOTHER_caption_is_not_this_one_s_to_take():
    """How far back `_caption_bookmarks` reaches. The scope opens just
    after the previous paragraph's `</w:p>`, because a zero-length
    bookmark often sits BETWEEN paragraphs rather than inside the
    caption — and not one character further, because anything earlier
    belongs to another exhibit.

    The distinction is the difference between the two modes the linker
    reports. A bookmark in this caption's own gap is the same
    destination under an older name, so the link is retargeted; one on
    a DIFFERENT caption is where the author deliberately sent a reader,
    and repointing it at this exhibit breaks a cross-reference that was
    right. AFI's "Figure 9.a" links to Figure 7's caption on purpose.

    Every fixture for these modes puts the legacy bookmark in the gap
    that belongs to the caption being linked, so a scope that reaches
    back over the whole document reads the same."""
    legacy = ('<w:bookmarkStart w:id="77" w:name="fig4_caption"/>'
              '<w:bookmarkEnd w:id="77"/>')
    xml = doc(
        para(run("As "),
             '<w:hyperlink w:anchor="fig4_caption">' + run("Table 2")
             + "</w:hyperlink>",
             run(" shows, the gap is wide.")),
        legacy + para(run("Table 1. Employment by age")),
        para(run("Table 2. Employment by sex")),
    )

    _out, report = crossrefs.link(xml)

    assert "kept the author's own anchor" in report.notes.get("Table2", ""), \
        report.format()
    assert "retargeted" not in report.format()


def test_a_citation_link_BEFORE_the_mention_is_stepped_over():
    """`continue`, not `break`. The walk over a paragraph's existing
    hyperlinks skips the ones that do not hold the label, and the very
    first hyperlink in an academic sentence is usually a citation —
    `link_crossrefs` runs after `link_citations`, so by the time this
    walk happens every "(Smith 2020)" in the paragraph is already a
    hyperlink and sits in front of the mention it shares a sentence
    with.

    Under `break` the walk gives up at that first citation and falls
    through to the plain-text path, which cannot find the label inside
    a hyperlink's run: the mention comes back reported as unlinkable in
    exactly the paragraphs a finished manuscript is made of."""
    mention = para(run("As "),
                   '<w:hyperlink w:anchor="ref_Smith2020">'
                   + run("Smith (2020)") + "</w:hyperlink>",
                   run(" notes in "),
                   '<w:hyperlink w:anchor="Table1">'
                   + run("Table 1") + "</w:hyperlink>",
                   run(", the gap is wide."))
    xml = doc(mention, para(run("Table 1. Employment by age")))

    out, rep = crossrefs.link(xml)

    assert rep.linked == ["Table1"], rep.format()
    assert "wrapped an existing hyperlink" in rep.notes.get("Table1", "")
    assert 'w:anchor="ref_Smith2020"' in out, "the citation link is intact"


def test_a_split_label_is_reported_as_a_mention_it_could_not_link():
    """The "NOT-FOUND" mode itself: visible_text finds the label, neither
    the run walk nor the visible-span fallback may link it — it is split
    AND inside the author's own link field — and the object must be
    reported rather than silently skipped. (A split label in plain runs
    is linked now: `test_a_MENTION_split_across_runs_is_linked...`.)"""
    xml = doc(para(run("As "), *_SPLIT_IN_A_FIELD,
                   run(" shows, the gap is wide.")),
              para(run("Table 1. Employment by age")))
    _, rep = crossrefs.link(xml)
    assert rep.no_mention == ["Table1"]
    assert "split across runs" in rep.notes["Table1"]


# --- link_more: two mentions in ONE paragraph ---------------------------

def test_link_more_links_two_mentions_in_one_paragraph():
    """The suite had never put two mentions in one paragraph.

    `sorted(todo, reverse=True)` is what the sweep flagged, and chasing
    it settled a question rather than finding a bug: the order is
    EQUIVALENT here, because `wrap_visible_span` takes VISIBLE-text
    offsets and wrapping a span changes no visible text. Bottom-up
    matters where a pass splices XML — `link` does, and is written that
    way for the reason `link_more` does not need to be."""
    xml = doc(
        para(run("Both Table 1 and Table 2 report the same gradient.")),
        para(run("Table 1. First")), para(run("Table 2. Second")))
    out, counts = crossrefs.link_more(_with_caption_marks(xml))
    assert counts == {"Table1": 1, "Table2": 1}
    body = paragraph_holding(out, "Both Table 1 and Table 2")
    assert "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", body)) == \
        "Both Table 1 and Table 2 report the same gradient."
    assert 'w:anchor="Table1"' in body and 'w:anchor="Table2"' in body


def test_a_mention_ALREADY_inside_a_link_is_invisible_to_the_scan():
    """What stops `link_more` linking a mention twice is the MASK.

    `masked_visible_text` gives back the characters inside a hyperlink
    as NUL, and neither pattern can match one — both spans are an
    escaped label, `\\s+` and the caption's own digits, and no character
    class in either admits NUL. So an already-linked mention is not
    skipped by a guard, it is never found at all, and that is what this
    pins: half-linked prose, where one mention of the same table is a
    link and the other is not.

    (The loop used to test each span for NUL as well. It could not fire
    — checked structurally, by brute force over 400k NUL-bearing strings
    and by asserting it under the whole suite — and it left five
    permanent survivors on a line no input reaches.)"""
    linked = ('<w:hyperlink w:anchor="Table1">' + run("Table 1")
              + "</w:hyperlink>")
    xml = doc(para(run("As "), linked, run(" shows, and Table 1 again.")),
              para(run("Table 1. First")))

    out, counts = crossrefs.link_more(_with_caption_marks(xml))

    assert counts == {"Table1": 1}, "only the plain one"
    body = paragraph_holding(out, "As Table 1 shows, and Table 1 again.")
    assert body.count("<w:hyperlink") == 2, body


def test_an_EMPTY_paragraph_does_not_end_the_walk_either():
    """`if not masked.strip("\\x00 \\t"): continue` — the skip for a
    paragraph with nothing readable in it. Word writes empty paragraphs
    between blocks the way a typist writes blank lines, and the walk
    runs BACKWARDS, so `break` on the first one stops at the last blank
    line in the document and leaves every mention above it plain.

    The paragraph beside this one has text in it and no mention, which
    is a different skip two branches further down."""
    # an empty RUN, not a self-closing `<w:p/>`: the paragraph walk is a
    # regex over the paired form, so the self-closing one never reaches
    # this branch at all
    xml = doc(para(run("See Table 1 for the gradient.")),
              para(run("")),
              para(run("Table 1. First")))

    _out, counts = crossrefs.link_more(_with_caption_marks(xml))

    assert counts == {"Table1": 1}, counts


def test_a_paragraph_with_nothing_to_link_does_not_end_the_walk():
    """`continue`, not `break`, and the walk runs BACKWARDS — from the
    end of the document to the start — so `break` on the first paragraph
    with no mention in it stops at whatever prose comes last and leaves
    everything ABOVE it plain. A paper's exhibits are all above its last
    plain paragraph.

    The fixtures here are all mention, mention, caption; a document is
    mostly prose."""
    xml = doc(para(run("See Table 1 for the gradient.")),
              para(run("An intervening paragraph with no exhibit in it.")),
              para(run("Table 1. First")))

    _out, counts = crossrefs.link_more(_with_caption_marks(xml))

    assert counts == {"Table1": 1}, counts


def test_link_more_is_a_no_op_on_a_second_run():
    """A linked mention is masked out of the next scan, so a second run
    plans nothing."""
    xml = doc(para(run("See Table 1 for the gradient.")),
              para(run("Table 1. First")))
    once, first = crossrefs.link_more(_with_caption_marks(xml))
    twice, again = crossrefs.link_more(once)
    assert first == {"Table1": 1} and again == {}
    assert twice == once


def test_link_more_claims_a_span_once_when_a_caption_is_duplicated():
    """`... or span in claimed` as `and` links the same span twice, and
    the second wrap lands inside the markup the first one wrote.

    It needs a DUPLICATE caption to show: two Caption objects of one
    name put two identical patterns in the list, and `claimed` is the
    only thing between them. A paper gets there by copying a table and
    editing the copy — `link` has a report line for exactly that ("only
    the first linked"), so it is a shape this toolkit already meets."""
    xml = doc(para(run("See Table 1 for the gradient.")),
              para(run("Table 1. First")),
              para(run("Table 1. A copy nobody renumbered")))
    out, counts = crossrefs.link_more(_with_caption_marks(xml))
    assert counts == {"Table1": 1}, counts
    body = paragraph_holding(out, "See Table 1 for the gradient.")
    assert body.count("<w:hyperlink") == 1, body


# --- the loop must not stop at the first thing it skips ------------------

def test_link_keeps_going_past_a_caption_it_skips():
    """Every `continue` in `link` survived as a `break`: nothing had a
    second caption AFTER a skipped one, so a loop that stopped early was
    indistinguishable from one that carried on."""
    xml = doc(
        para(run("Both Table 1 and Table 2 matter.")),
        para(run("Table 1. First")),
        para(run("Table 2. Second")),
    )
    once, _ = crossrefs.link(xml, only=["Table1"])
    _twice, rep = crossrefs.link(once)
    assert rep.already_linked == ["Table1"]
    assert rep.linked == ["Table2"], rep.format()

def test_a_duplicated_caption_claims_a_CONTINUATION_span_once_too():
    """The other half of `span in claimed`. A duplicated caption puts
    two identical patterns in the list, and the second pass re-finds
    every span the first one already planned — including the bare
    number of a range, which is the shortest span this pass wraps and
    the one where a second wrap lands inside the first one's markup.

    The fixture beside this one proves the main pattern's half; the
    continuation's own `claimed` test had nothing asking about it."""
    xml = doc(
        para(run("Tables 2 and 1 report the same gradient.")),
        para(run("Table 1. First")),
        para(run("Table 1. A copy nobody renumbered")),
        para(run("Table 2. Second")),
    )

    out, counts = crossrefs.link_more(_with_caption_marks(xml))

    assert counts == {"Table1": 1, "Table2": 1}, counts
    body = paragraph_holding(out, "Tables 2 and 1 report the same gradient.")
    assert body.count("<w:hyperlink") == 2, body
    assert "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", body)) == \
        "Tables 2 and 1 report the same gradient."


# Both `continue`s inside those two loops are EQUIVALENT to `break`, and
# argued rather than contrived around (`tools/kill_check.py`,
# expect_kill=False). A span is already in `claimed` only when an
# IDENTICAL pattern ran before it — which means a duplicated caption,
# and then every later span in the same loop is claimed as well, so the
# loop has nothing left to do when it stops. The one exception needs two
# captions of different labels whose continuation patterns reach the
# same digits ("Figures 2 and Tables 3 and 1"), which is not a sentence
# a paper writes, and where which caption should claim it is a coin flip
# rather than a behaviour to pin.


def test_a_caption_with_only_one_of_its_two_bookmarks_is_not_skipped():
    """`and` read as `or`: half an apparatus counts as linked, and the
    pass that would have completed it walks past."""
    half = doc(
        para(run("As Table 1 shows, the gap is wide.")),
        para('<w:bookmarkStart w:id="5" w:name="Table1"/>'
             '<w:bookmarkEnd w:id="5"/>' + run("Table 1. Employment")))
    out, rep = crossrefs.link(half)
    assert rep.already_linked == []
    assert rep.linked == ["Table1"]
    assert 'w:name="Table1txt"' in out


# --- audit ---------------------------------------------------------------

def test_audit_separates_a_half_linked_pair_from_a_linked_one():
    xml = doc(
        para('<w:bookmarkStart w:id="1" w:name="Table1"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 1. Caption only")),
        para('<w:bookmarkStart w:id="2" w:name="Figure2txt"/>'
             '<w:bookmarkEnd w:id="2"/>' + run("Figure 2. Mention only")),
    )
    got = crossrefs.audit(xml)
    assert got["caption_only"] == ["Table1"]
    assert got["mention_only"] == ["Figure2"]
    assert got["linked"] == []


@pytest.mark.parametrize("bookmark, caption, misnamed", [
    ("Figure6", "Figure 5. Life expectancy", True),    # LI7's own case
    ("Table1", "Figure 1. Life expectancy", True),     # the LABEL half
    ("Figure5", "Figure 5. Life expectancy", False),
    # Both halves again, from the OTHER side of the comparison. Every
    # row above disagrees upward — "Table" after "Figure", 6 after 5 —
    # so `>` in place of `!=` reads exactly like it on all three, and
    # every disagreement a real paper makes downward goes unreported.
    ("Figure1", "Table 1. Life expectancy", True),     # label, downward
    ("Figure4", "Figure 5. Life expectancy", True),    # number, downward
    # And a two-digit exhibit, correctly named. CPython caches every
    # ONE-character string, so `!=` written as `is not` cannot be seen
    # on a single-digit number: both sides are the same object. "10" is
    # not cached, and a paper with ten tables has one.
    ("Table10", "Table 10. Life expectancy", False),
])
def test_audit_reads_both_halves_of_a_misnamed_bookmark(bookmark, caption,
                                                        misnamed):
    """LI7's "Figure 5" caption carries bookmark Figure6 — every link
    works, one renumbering behind. Fourteen survivors sat on that
    comparison, and a fixture that only ever disagrees about the NUMBER
    cannot tell the label half from a constant."""
    xml = doc(para(f'<w:bookmarkStart w:id="1" w:name="{bookmark}"/>'
                   '<w:bookmarkEnd w:id="1"/>' + run(caption)))
    got = crossrefs.audit(xml)["misnamed"]
    assert bool(got) is misnamed, got


# --- what the crossrefs run of 2026-08-18 found -------------------------
#
# 20.8 % real survival, the least-pinned module in the package now that
# the others have had their rounds, and 14 of the 91 survivors sit on ONE
# line of `_caption_bookmarks`:
#
#     gap_from = prev_close + len("</w:p>") if prev_close != -1 else 0
#
# It decides how far back the scan for "bookmarks that already point at
# this caption" reaches. The test above proves it reaches into the GAP
# before the caption; nothing proved where it STOPS, and a scan that
# starts at the top of the document calls every bookmark in the paper a
# legacy name for this one caption.
#
# Two of the fourteen cannot be killed, and the argument is short enough
# to keep (`tools/kill_check.py`, expect_kill=False):
#
# * `prev_close | 6` and `prev_close - 6` both move the window's start by
#   at most six characters, and those six ARE the `</w:p>` tag — no
#   `<w:bookmarkStart` can begin inside it, so the scope holds the same
#   bookmarks either way;
# * the `prev_close != -1` fallback is unobservable for the same reason.
#   Without it a caption in the first paragraph scans from offset 5
#   instead of 0, and the first five characters of any document are
#   `<w:do`.


def test_a_bookmark_in_an_EARLIER_paragraph_is_not_this_captions():
    """`prev_close + len("</w:p>")` — the scan starts after the previous
    paragraph closes, so what is inside that paragraph belongs to it.
    Mutated to `&` or `|` the window opens near the start of the
    document, and a link to something else entirely is reported as a
    legacy name for this caption and retargeted away from the object the
    author pointed it at."""
    elsewhere = para('<w:bookmarkStart w:id="5" w:name="other_thing"/>',
                     run("An earlier paragraph with a bookmark of its own."),
                     '<w:bookmarkEnd w:id="5"/>')
    mention = para(run("As "),
                   '<w:hyperlink w:anchor="other_thing">' + run("Table 1")
                   + "</w:hyperlink>", run(" shows."))
    xml = doc(elsewhere, mention, para(run("Table 1. Employment by age")))

    _out, report = crossrefs.link(xml)

    assert report.linked == ["Table1"]
    assert "kept the author's own anchor" in report.notes["Table1"]
    assert "retargeted" not in report.notes["Table1"]


def test_a_caption_in_the_FIRST_paragraph_still_finds_its_own_bookmarks():
    """`if prev_close != -1 else 0`: there is no previous `</w:p>` to
    measure from, and the fallback is the top of the document. Without
    it the window starts at 5 — `-1 + len("</w:p>")` — and a legacy
    bookmark on the caption itself goes unseen, so a link that already
    resolves is reported as unlinked and rewritten."""
    caption = para('<w:bookmarkStart w:id="9" w:name="tbl1_caption"/>',
                   run("Table 1. Employment by age"),
                   '<w:bookmarkEnd w:id="9"/>')
    mention = para(run("As "),
                   '<w:hyperlink w:anchor="tbl1_caption">' + run("Table 1")
                   + "</w:hyperlink>", run(" shows."))

    _out, report = crossrefs.link(doc(caption, mention))

    assert report.linked == ["Table1"]
    assert "retargeted legacy anchor 'tbl1_caption'" in report.notes["Table1"]


# `_run_parts` had 11 survivors — the three offsets that cut one run
# into "before the label", "the label" and "after it". The docstring
# names what they cost: a caption stored as two `w:t` elements came back
# reading "Table 1." with the title gone, and no text-level check shows
# it, because the linker is not supposed to change text at all.


def _parses(xml: str) -> None:
    """The three fragments have to be well-formed XML, which is what the
    open tag's own slice and the body's end offset decide: one character
    either way emits `<w:r ...><` or a run that closes twice, and every
    text-level assertion in this file still passes over it."""
    from lxml import etree
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
          '2006/main"')
    etree.fromstring(xml.replace("<w:document>", f"<w:document {ns}>", 1)
                     .encode("utf-8"))


def test_splitting_a_run_keeps_its_attributes_properties_and_SIBLINGS():
    """Everything the run carried has to ride out on one of the three
    fragments: the open tag with its `w:rsidR`, the `w:rPr` on each
    piece, and — the finding this function exists for — the SECOND
    `w:t`, which sits after the matched one and belongs to the trailing
    fragment."""
    from docxkit import text_of
    rich = ('<w:r w:rsidR="00AB12CD">'
            '<w:rPr><w:i/><w:lang w:val="ru-RU"/></w:rPr>'
            '<w:t xml:space="preserve">As Table 1 shows, </w:t>'
            "<w:t>the gap is wide.</w:t></w:r>")
    xml = doc(para(rich), para(run("Table 1. Employment by age")))

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table1"]
    _parses(out)
    mention = paragraph_holding(out, "the gap is wide.")
    assert text_of(mention) == "As Table 1 shows, the gap is wide."
    assert mention.count('w:rsidR="00AB12CD"') == 3, "one per fragment"
    assert mention.count("<w:lang w:val=\"ru-RU\"/>") == 3
    assert "<w:t>the gap is wide.</w:t>" in mention, "the second w:t"
    assert mention.count('<w:rStyle w:val="Hyperlink"/>') == 1


def test_the_label_fragment_takes_the_hyperlink_style_FIRST():
    """CT_RPr is a sequence and `rStyle` opens it, so the style goes
    ahead of what the run already declared rather than beside it."""
    rich = ('<w:r><w:rPr><w:i/></w:rPr>'
            "<w:t>As Table 1 shows.</w:t></w:r>")

    out, _ = crossrefs.link(doc(para(rich),
                                para(run("Table 1. Employment by age"))))

    assert ('<w:rPr><w:rStyle w:val="Hyperlink"/><w:i/></w:rPr>'
            in paragraph_holding(out, "As Table 1 shows."))


# Six of `link`'s survivors are its `continue`s mutated to `break`. Every
# fixture in this file has one caption, or a set where the first is the
# one that links — so the loop never had to carry on past a caption it
# declined. A paper has fifteen exhibits and any of them can be the one
# nobody mentions.


def _numbered_caption(n: int, kind: str = "Table") -> str:
    return para(run(f"{kind} {n}. The {kind.lower()} {n} caption"))


def _numbered_mention(n: int, kind: str = "Table") -> str:
    return para(run(f"As {kind} {n} shows, the gap is wide."))


def test_a_caption_NOBODY_mentions_does_not_stop_the_ones_after_it():
    """`continue`, not `break`. Table 1 has no mention anywhere, and
    under `break` Table 2 and Table 3 are never looked at — a report
    that reads "1 unmentioned" on a paper with two unlinked exhibits and
    no sign that the pass stopped early."""
    xml = doc(_numbered_caption(1),
              _numbered_mention(2), _numbered_caption(2),
              _numbered_mention(3), _numbered_caption(3))

    _out, report = crossrefs.link(xml)

    assert report.no_mention == ["Table1"]
    assert report.linked == ["Table2", "Table3"]


def test_a_DUPLICATE_caption_does_not_stop_the_ones_after_it():
    """Two exhibits numbered the same is an ordinary manuscript error —
    a copied block, usually — and the note says only the first is
    linked. The pass still has the rest of the paper to do."""
    xml = doc(_numbered_mention(1), _numbered_caption(1), _numbered_caption(1),
              _numbered_mention(2), _numbered_caption(2))

    _out, report = crossrefs.link(xml)

    assert "duplicate caption" in report.notes["Table1"]
    assert report.linked == ["Table1", "Table2"]


def test_a_caption_ALREADY_linked_does_not_stop_the_ones_after_it():
    """Re-running the linker is the ordinary case — it is how a paper
    checks the job is done — and the second run must still reach the
    exhibits added since."""
    first, _ = crossrefs.link(doc(_numbered_mention(1), _numbered_caption(1)))
    added = _numbered_mention(2) + _numbered_caption(2)
    xml = first.replace("</w:body>", added + "</w:body>")

    _out, report = crossrefs.link(xml)

    assert report.already_linked == ["Table1"]
    assert report.linked == ["Table2"]


def test_a_CONTINUATION_already_linked_is_not_linked_again():
    """The masking check on the continuation branch, which the repeat
    branch's idempotence test does not reach: `masked_visible_text`
    fills a linked span with NULs, and a second pass has to see them.
    Under `and` in place of `or` the bare "5" is wrapped a second time,
    nesting a hyperlink inside a hyperlink — which Word opens and no
    text-level check sees.

    It also says WHAT each link covers: the head takes "Tables 3" and
    the continuation takes the bare number alone, which is the whole
    point of the capture group."""
    import re as _re

    from docxkit import text_of
    xml = doc(
        para(run("Table 3 shows one thing.")),
        para(run("Table 5 shows a third.")),
        para(run("Results appear in Tables 3 to 5, as noted.")),
        para(run("Table 3. First")),
        para(run("Table 5. Third")),
    )
    xml, _ = crossrefs.link(xml)

    once, first = crossrefs.link_more(xml)
    twice, second = crossrefs.link_more(once)

    assert first == {"Table3": 1, "Table5": 1}
    assert second == {} and twice == once, "a second pass links nothing"
    p = paragraph_holding(once, "as noted")
    wrapped = [(m.group(1), text_of(m.group(2))) for m in _re.finditer(
        r'<w:hyperlink w:anchor="([^"]+)">(.*?)</w:hyperlink>', p, _re.DOTALL)]
    assert wrapped == [("Table3", "Tables 3"), ("Table5", "5")]


def test_a_continuation_number_ALREADY_linked_by_hand_is_left_alone():
    """A paper that linked one number by hand: the label is plain, the
    number is inside somebody else's hyperlink, and `link_more` has to
    leave it there rather than wrap a hyperlink around a hyperlink.

    What does the leaving is the MASK, not the check beside it.
    `masked_visible_text` fills linked characters with NUL, so the
    pattern then has no "5" to match at all. The NUL check in
    `link_more` is unreachable in both branches and its mutants
    survive on purpose: every element of `_mention_re`, and of the
    continuation's CAPTURE, is a literal, a whitespace class, a word
    boundary or a zero-width lookahead — none of which matches NUL,
    so a match cannot contain one. The guard stays for the day a
    pattern grows a character class that can (the continuation's own
    "[^.;:()]" repeat already does, outside the capture), and
    `tools/kill_check.py` records the two as expect_kill=False.
    """
    import re as _re

    from docxkit import text_of
    hand_linked = (
        '<w:p><w:r><w:t xml:space="preserve">Results appear in Tables 3 to '
        '</w:t></w:r><w:hyperlink w:anchor="Table5"><w:r><w:t>5</w:t></w:r>'
        "</w:hyperlink><w:r><w:t>, as noted.</w:t></w:r></w:p>")
    xml = doc(
        para(run("Table 3 shows one thing.")),
        para(run("Table 5 shows a third.")),
        hand_linked,
        para(run("Table 3. First")),
        para(run("Table 5. Third")),
    )
    xml, _ = crossrefs.link(xml)

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Table3": 1}, "the 5 was already somebody's link"
    p = paragraph_holding(out, "as noted")
    links = [(m.group(1), text_of(m.group(2))) for m in _re.finditer(
        r'<w:hyperlink w:anchor="([^"]+)">(.*?)</w:hyperlink>', p, _re.DOTALL)]
    assert links == [("Table3", "Tables 3"), ("Table5", "5")]
    assert "<w:hyperlink" not in p[p.index("</w:hyperlink>"):
                                   p.rindex("<w:hyperlink")], "not nested"


# --- offsets that are not near zero (2026-08-19) ------------------------
#
# Both rewrites here cut a run at `tm.start() - r_open`: where the text
# node starts, measured from where its run starts. Every fixture in this
# file uses a run with no properties, so that distance is five
# characters and the subtraction agrees with `%`, `//` and `>>` on
# numbers that small. crossrefs measured 12.9 % with its survivors
# clustered on exactly those two lines.
#
# What makes the distance real is `w:rPr`. Word writes one on every run
# it has ever touched — fonts, size, language, and the complex-script
# twin of each — and 210 characters of properties between `<w:r>` and
# `<w:t>` is an ordinary paragraph, not a constructed one.

FAT_RPR = ('<w:rPr><w:rFonts w:ascii="Times New Roman" '
           'w:hAnsi="Times New Roman" w:eastAsia="Times New Roman" '
           'w:cs="Times New Roman"/><w:sz w:val="24"/>'
           '<w:szCs w:val="24"/><w:lang w:val="en-GB" '
           'w:eastAsia="ru-RU"/></w:rPr>')


def _visible(xml: str) -> str:
    """Every w:t in document order, joined — what a reader sees."""
    return "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))


def test_a_mention_behind_a_run_full_of_PROPERTIES_is_cut_at_the_label():
    """`tm.start() - r_open` in `_link_mention`. With 210 characters of
    run properties in front of the text node the distance is 215, and
    `%` gives 0, `//` gives 43 and `>>` gives 6 — each of them cuts the
    sentence somewhere else and re-emits the pieces in order, so the
    visible text still reads right and only the position of the link
    says it went wrong."""
    xml = doc(
        para(run("As shown in Table 1 below, it rises.", rpr=FAT_RPR)),
        para(run("Table 1. Employment by age group")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table1"]
    mention = paragraph_holding(out, "As shown in ")
    assert _visible(mention) == "As shown in Table 1 below, it rises."
    link = re.search(r'<w:hyperlink w:anchor="Table1">.*?</w:hyperlink>',
                     mention, re.DOTALL)
    assert link is not None
    assert _visible(link.group(0)) == "Table 1"


def test_a_caption_LABEL_behind_the_same_properties_is_cut_at_the_label():
    """The back-link half, in `_wrap_label`, on the same arithmetic —
    and the caption is where Word's properties actually pile up, since a
    caption style sets the font and the size explicitly."""
    xml = doc(
        para(run("Employment rises with age, see Table 2 below.")),
        para(run("Table 2. Employment by age group", rpr=FAT_RPR)),
    )

    out, _report = crossrefs.link(xml)

    caption = paragraph_holding(out, "Table 2. Employment")
    assert _visible(caption) == "Table 2. Employment by age group"
    link = re.search(r'<w:hyperlink w:anchor="Table2txt">.*?</w:hyperlink>',
                     caption, re.DOTALL)
    assert link is not None
    assert _visible(link.group(0)) == "Table 2"


def test_an_INDENTED_caption_keeps_its_leading_space_outside_the_link():
    """`content[:len(content) - len(content.lstrip())]` — the run's own
    leading whitespace stays outside the link, because a blue run of
    spaces before a caption is a rendering defect a reader reports.

    Fifteen spaces, deliberately: the two lengths this line subtracts
    are 30 and 15, and `%` gives 0 where `-` gives 15. With an ordinary
    indent the leading space is shorter than the caption text and the
    two agree, which is why every fixture passed either way."""
    xml = doc(
        para(run("See Table 3 for detail.")),
        para(run(" " * 15 + "Table 3. Detail")),
    )

    out, _report = crossrefs.link(xml)

    caption = paragraph_holding(out, "Table 3. Detail")
    link = re.search(r'<w:hyperlink w:anchor="Table3txt">.*?</w:hyperlink>',
                     caption, re.DOTALL)
    assert link is not None
    assert _visible(link.group(0)) == "Table 3"
    assert _visible(caption) == " " * 15 + "Table 3. Detail"


def test_a_MENTION_outside_any_run_is_reported_not_spliced():
    """`r_open < 0`, the guard. A `w:t` that no run opens before it is
    malformed — and the mention is IN it, so the walk reaches the line
    that measures from the run's start with no run to measure from.
    `< 0` steps over it and the caption is reported as having no
    mention; `== 0` (r_open is never 0, since every paragraph opens
    with `<w:p>`) slices from -1 instead and hands an empty string to
    the rewrite, which raises."""
    xml = doc(
        para('<w:t xml:space="preserve">As shown in Table 4 below.</w:t>'),
        para(run("Table 4. Employment")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == []
    assert report.no_mention == ["Table4"]
    assert "As shown in Table 4 below." in out


def test_a_caption_LABEL_outside_any_run_is_refused_not_spliced():
    """The same guard on the back-link side. `r_open` is -1 when no run
    opens before the `w:t` the label sits in, and `< 0` steps over it —
    the caption is then refused by name, with the message that sends a
    person to look at it.

    `== 0` in its place (r_open is never 0: a paragraph opens with
    `<w:p>`) measures the run from -1 instead, which slices from the
    LAST character of the paragraph and hands the rewrite an empty
    string. What comes back is not a refusal but whatever that
    arithmetic raises."""
    xml = doc(
        para(run("As Table 7 shows.")),
        para('<w:t xml:space="preserve">Table 7. Employment</w:t>'),
    )

    out, report = crossrefs.link(xml)

    # refused by name — in the report now, not as an exception that
    # stopped every exhibit after it — and nothing written for it
    assert "split across runs" in report.notes["Table7"]
    assert report.linked == [] and out == xml


def test_ONE_malformed_text_node_does_not_cost_the_whole_paragraph():
    """`continue`, not `break`, under the guard above. The walk steps
    over the `w:t` it cannot measure from and keeps looking: a mention
    later in the same paragraph, in a run that is written properly, is
    still linkable.

    `break` there throws the paragraph away for one bad node — the
    caption is reported as having no mention at all, which is the
    report a person acts on by going and looking for a mention that is
    sitting right there."""
    xml = doc(
        para('<w:t xml:space="preserve">As Table 4 shows, </w:t>'
             + run("and Table 4 again, it rises.")),
        para(run("Table 4. Employment")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table4"], report.format()
    assert 'w:anchor="Table4"' in out
    assert "As Table 4 shows, " in out, "the malformed node is left alone"


def test_a_TAB_between_the_properties_and_the_text_survives_the_split():
    """`t_span`'s first half. `pre` is what sits between the run's
    properties and the text node being cut — a rendered tab, a footnote
    reference, a second text node — and in a run with nothing there it
    is empty whatever the arithmetic says, which is every fixture above.
    A tab is the common one: Word writes `<w:tab/>` inside the run for a
    caption or an indented sentence, and losing it moves the line."""
    xml = doc(
        para('<w:r>' + FAT_RPR + '<w:tab/><w:t xml:space="preserve">'
             "As shown in Table 5 below, it rises.</w:t></w:r>"),
        para(run("Table 5. Employment by age group")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table5"]
    mention = paragraph_holding(out, "As shown in ")
    assert mention.count("<w:tab/>") == 1
    assert _visible(mention) == "As shown in Table 5 below, it rises."
    head = mention[:mention.index("<w:hyperlink")]
    assert head.index("<w:tab/>") < head.index("As shown in ")


def test_a_TAB_before_a_caption_label_survives_the_back_link_split():
    """The same, in `_wrap_label`: a caption numbered from a list opens
    with a tab, and the label follows it in the same run."""
    xml = doc(
        para(run("Employment rises, see Table 6 below.")),
        para('<w:r>' + FAT_RPR + '<w:tab/><w:t xml:space="preserve">'
             "Table 6. Employment by age group</w:t></w:r>"),
    )

    out, _report = crossrefs.link(xml)

    caption = paragraph_holding(out, "Table 6. Employment")
    assert caption.count("<w:tab/>") == 1
    assert _visible(caption) == "Table 6. Employment by age group"


# --- what the sixth sweep left in crossrefs, and why --------------------
#
# 49 real survivors on 2026-08-19, and the tests above took 20. What is
# left is written down here rather than chased, because each one is
# equivalent by construction — every entry CONFIRMED with
# `tools/kill_check.py` (expect_kill=False) rather than assumed, and a
# survivor list that does not say which are permanent gets re-derived
# from scratch every round.
#
# * `_caption_bookmarks`, six of ten. `gap_from` opens the scope just
#   after the previous paragraph's `</w:p>`, and the spellings that
#   survive — `-`, `|`, `^`, the `!= 0` and `!= -2` and `else 1`
#   variants, and the rfind's own start — all move that offset by at
#   most the six characters of the tag itself. A
#   `<w:bookmarkStart … w:name="…"/>` element is fifty, and the regex
#   needs all of it, so a window that short can neither gain a bookmark
#   nor lose one. The four that die are the ones that move the offset
#   FAR: `*`, `%`, `>>` and `&` empty the scope, and `//` opens it near
#   the top of the document, where the test above catches it taking
#   another caption's legacy bookmark for its own.
# * the `rfind("<w:r>", 0, …)` start in `_wrap_label` and
#   `_link_mention`. A paragraph string opens with `<w:p`, so no run
#   begins at index 0 and searching from 1 finds the same run.
# * `_wrap_label`'s `continue` under that guard. The caption's prefix
#   occurs once, so the node the guard steps over is also the last one
#   that could have matched — `break` has nothing left to skip. Its
#   twin in `_link_mention` is NOT equivalent, and has a test: a
#   mention can appear twice in one paragraph.
# * `_run_parts`' `close != -1`. The run it is handed is
#   `para_xml[r_open:r_close]` with `r_close` measured past a `</w:r>`,
#   so the rfind always finds one and every spelling of "found" agrees.
# * the `count=1` in `unlink` was argued the same way — "bookmark ids
#   are unique document-wide, which is what `_next_bookmark_id` is
#   for" — and it was wrong for the same reason: uniqueness is what a
#   WELL-FORMED document has, and Word's Compare duplicates a table
#   when a block containing it is moved (S1 in the backlog), copy and
#   `w:id` and all. See the test above; the removal takes every copy
#   now.
#
#   The same argument was made here for the two in
#   `_with_hyperlink_style` — "`w:rPr` admits a single `w:rStyle`, an
#   rPr string has one opening tag" — and it was WRONG, which the round
#   of 2026-08-20 found by looking at what it excluded. Both halves are
#   true of a valid rPr and false of a valid RUN: `w:rPrChange` holds a
#   snapshot of the formatting a tracked change replaced, and the
#   snapshot is a `w:rPr` INSIDE the `w:rPr`. So the string has two
#   opening tags and may hold a second `w:rStyle` — and the function
#   wrote the Hyperlink style into the historical record while the
#   properties the page shows got none. See the tests above; the code no
#   longer has those lines.
# * the five on `@lru_cache`, maxsize and the decorator itself. The
#   cached functions compile a pattern from their argument and hold no
#   state; the size is a speed choice.
# * `link`'s two `if current is None: continue` arms, both marked
#   defensive: the caption was found a line earlier by the same
#   `find_captions` call over the same string.
# * the two comparisons against a MODE — `mode == "NOT-FOUND"` and
#   `mode != "linked"` — as `is` and `is not`. Both sides are the same
#   literal: `_link_mention` returns it and `link` compares against it,
#   and CPython gives an identifier-like constant one object. The
#   ORDERING spellings go the same way for a different reason: every
#   other mode this function returns begins with a lower-case letter,
#   which sorts after "NOT-FOUND".
# * `pos < at` as `<=` in the misplaced-anchor filter. The only mention
#   at exactly `at` is the marker's own, and the clause beside it drops
#   anything in the marker's own paragraph.
# * the `r_open < 0` guards as `<= 0` (and as `< 1`): `r_open` is -1 or
#   at least 1, so the two spellings differ only at a value the string
#   cannot produce.


def test_the_hyperlink_style_goes_to_the_LIVE_properties():
    """`w:rPrChange` holds the formatting a tracked change replaced, and
    it is a `w:rPr` nested inside the `w:rPr`. A run whose only
    `w:rStyle` sits in that snapshot had the Hyperlink style written
    into the historical record — the page kept the style it had, the
    link showed as plain text, and the tracked-change record said the
    author had once styled it as a hyperlink.

    The defect `_run_italic` and `_run_vert_align` each learned
    separately, and the reason the old survivor note's "an rPr string
    has one opening tag" was wrong."""
    from docxkit.crossrefs import _with_hyperlink_style

    date = 'w:id="7" w:author="A" w:date="2026-01-01T00:00:00Z"'
    rpr = (f'<w:rPr><w:b/><w:rPrChange {date}>'
           f'<w:rPr><w:rStyle w:val="Emphasis"/></w:rPr>'
           f"</w:rPrChange></w:rPr>")

    out = _with_hyperlink_style(rpr)

    live, _, past = out.partition("<w:rPrChange")
    assert '<w:rStyle w:val="Hyperlink"/>' in live
    assert '<w:rStyle w:val="Emphasis"/>' in past, "the past stands"
    assert out.count("<w:rStyle") == 2


def test_an_EMPTY_run_properties_element_is_expanded_not_passed_over():
    """`<w:rPr/>` is real Word output, and the replace was written for
    the paired form — so the run came back untouched and became a link
    wearing no Hyperlink style, which reads on the page as plain text.

    The fourth instance of that shape in this package: `set_run_text`,
    `package.set_core_property` and `lint`'s check 7c for `<w:tcPr/>`."""
    from docxkit.crossrefs import _with_hyperlink_style

    assert (_with_hyperlink_style("<w:rPr/>")
            == '<w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>')
    assert (_with_hyperlink_style("<w:rPr></w:rPr>")
            == '<w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>')


def test_a_run_carrying_TWO_character_styles_comes_out_with_one():
    """The schema allows one `w:rStyle`, and the docstring says this
    never leaves two. It meant "never ADDS a second" — handed a run that
    already had two, it replaced the first and left the other."""
    from docxkit.crossrefs import _with_hyperlink_style

    out = _with_hyperlink_style(
        '<w:rPr><w:rStyle w:val="A"/><w:rStyle w:val="B"/><w:b/></w:rPr>')

    assert out == '<w:rPr><w:rStyle w:val="Hyperlink"/><w:b/></w:rPr>'


# --- what the run of 2026-08-20 added to that list ---------------------
#
# `link_more`'s four, none of them worked and each checked:
#
# * both `if span in claimed: continue` arms, as `break`. A span is
#   claimed only by an EARLIER pattern that matched the same text at the
#   same offsets — and two patterns doing that are two captions of one
#   label and number, whose patterns are identical and whose match sets
#   therefore coincide. (Different labels cannot cross-match: every form
#   is followed by `\s+`, so `Figs?` does not reach into "Figure".) The
#   loop that meets a claimed span has nothing unclaimed left to append,
#   so `break` skips nothing.
# * the continuation span's `m.end(1)` as `m.end(0)`. What follows group
#   1 in `_continuation_re` is `NUMBER_END`, which is three lookaheads
#   and consumes nothing, so the group ends where the match does.
# * `sorted(todo, reverse=True)` as `reverse=False`. NOT equivalent, and
#   recorded rather than pinned: the two orders differ only in which
#   fragments come out carrying a redundant `xml:space="preserve"`. The
#   links land on the same words and the visible text is identical
#   either way, because these are VISIBLE-text offsets and wrapping a
#   span in a hyperlink does not move one. Which is worth knowing: the
#   reverse sort reads like the usual splice-from-the-back rule, and
#   here it is not load-bearing.
#
# And one on the code that round WROTE, from re-measuring the module the
# same afternoon: `open_end = rpr.index(">") + 1` as `^ 1`. `<w:rPr>` is
# seven characters, so the `>` is at index 6 — and 6 ^ 1 IS 6 + 1. The
# two part company only for an odd index, which needs an attribute on
# `w:rPr`, and CT_RPr has none.


def test_unlink_takes_EVERY_copy_of_a_duplicated_bookmark():
    """Word's Compare DUPLICATES a table when a block containing it is
    moved — S1 in the backlog — and the copy carries the same `w:name`
    and the same `w:id`. A paper that has been through one round of
    move-tracking holds the pair.

    Taking one of each left a bookmarkStart and its End standing and
    reported "1 removed", which is the shape this module's own
    docstring refuses elsewhere: "not a partial success, a wrong answer
    that reports a healthy count"."""
    def block(bid: int) -> str:
        return (f'<w:bookmarkStart w:id="{bid}" w:name="Table1"/>'
                "<w:p><w:r><w:t>Table 1. Sources</w:t></w:r></w:p>"
                f'<w:bookmarkEnd w:id="{bid}"/>')

    xml = doc(para(run("See Table 1 above."))) .replace(
        "</w:body>", block(7) + block(7) + "</w:body>")

    out, removed = crossrefs.unlink(xml)

    assert removed == 2, "both, and the count says both"
    assert "<w:bookmarkStart" not in out
    assert "<w:bookmarkEnd" not in out


def test_unlink_removes_one_END_per_START_and_no_more():
    """The other side of the removal, and the reason it is a `count=1`
    inside a loop rather than a `count=0` outside one: an id shared
    with a bookmark this pass does not own is a defect of its own, and
    cutting its close would turn one broken bookmark into two.

    A document with one START and two ENDS of that id is already
    broken. What unlink owes it is not to make it worse."""
    xml = ("<w:document><w:body>"
           "<w:p><w:r><w:t>See Table 1 above.</w:t></w:r></w:p>"
           '<w:bookmarkStart w:id="7" w:name="Table1"/>'
           "<w:p><w:r><w:t>Table 1. Sources</w:t></w:r></w:p>"
           '<w:bookmarkEnd w:id="7"/><w:bookmarkEnd w:id="7"/>'
           "</w:body></w:document>")

    out, removed = crossrefs.unlink(xml)

    assert removed == 1, "one bookmark, however many closes it has"
    assert "<w:bookmarkStart" not in out
    assert out.count("<w:bookmarkEnd") == 1, "one taken, one left alone"


def test_a_caption_whose_runs_all_carry_ATTRIBUTES_is_still_wrapped():
    """`rfind("<w:r>", 0, ...)` and `rfind("<w:r ", 0, ...)` are two
    searches because Word writes both — a run with an rsid is
    `<w:r w:rsidR="00A1">`, and on a real manuscript that is most of
    them. A document with no bare `<w:r>` in it leans entirely on the
    second search, and every fixture here had one.
    """
    attr = '<w:r w:rsidR="00A1"><w:t>%s</w:t></w:r>'
    xml = doc("<w:p>" + attr % "As Table 1 shows." + "</w:p>",
              "<w:p>" + attr % "Table 1. Employment" + "</w:p>")

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table1"], report.format()
    # the caption's label became the BACK-link — which is the half that
    # goes through `_wrap_label`, and the half a run with no bare
    # `<w:r>` in front of it would otherwise skip
    assert 'w:anchor="Table1txt"' in out, out
    assert "<w:hyperlink" in out.split("Employment")[0], out


# crossrefs' other survivors from the 2026-08-21 round, argued:
#
# `_wrap_label`'s `rfind("<w:r>", 0, ...)` read as `rfind("<w:r>", 1,
# ...)`: index 0 of a paragraph is `<w:p`, so no run can open there.
#
# `_caption_bookmarks`' `prev_close != -1 else 0` read as `else 1`, as
# `!= +1` and as `!= ~1`: `prev_close` is a `rfind` result, so it is -1
# or the index of a `</w:p>` — which cannot be 1 or -2 — and the `else`
# arm's 0 versus 1 is the first character of the part, which is `<`.
#
# `_run_parts`' `close != -1` read as `close >= -1`: this is called on
# a run being SPLIT at a text match, so the run has a `</w:r>` by
# construction and the -1 arm is unreachable from here.
#
# `_with_hyperlink_style`'s `rpr.index(">") + 1` read as `^ 1` and `| 1`:
# the three agree whenever that index is even, which is a fact about
# the fixture rather than about the code — pinning it would freeze a
# byte offset, and the malformed output it produces on an odd one is
# what `lint` refuses.
#
# `link`'s `mode == "NOT-FOUND"` as `is`: one literal, in this module.


# --- a bookmark is not a link -----------------------------------------
# The state Word leaves on an ordinary author round: it keeps bookmarks
# and strips run-level hyperlinks out of any paragraph whose text it
# rewrites. Both markers survive, nothing points at either, and until
# 2026-08-23 `audit` called that `linked` and `link()` called it done.


def _both_marks(*, forward: bool, back: bool) -> str:
    """A figure with both bookmarks, and only the links asked for."""
    mention = (('<w:hyperlink w:anchor="Figure1">' + run("Figure 1")
                + "</w:hyperlink>") if forward else run("Figure 1"))
    caption = (('<w:hyperlink w:anchor="Figure1txt">' + run("Figure 1")
                + "</w:hyperlink>") if back else run("Figure 1"))
    return doc(
        para('<w:bookmarkStart w:id="1" w:name="Figure1txt"/>'
             + mention + '<w:bookmarkEnd w:id="1"/>'
             + run(" shows the trend.")),
        para('<w:bookmarkStart w:id="2" w:name="Figure1"/>'
             + caption + run(". The caption") + '<w:bookmarkEnd w:id="2"/>'),
    )


def test_audit_will_not_call_an_exhibit_linked_when_NOTHING_links_to_it():
    got = crossrefs.audit(_both_marks(forward=False, back=False))
    assert got["linked"] == []
    assert got["unreached"] == [
        "Figure1: nothing links to the caption and "
        "the caption links back to nothing"]


def test_audit_names_WHICH_direction_is_gone():
    forward_only = crossrefs.audit(_both_marks(forward=True, back=False))
    assert forward_only["unreached"] == [
        "Figure1: the caption links back to nothing"]
    back_only = crossrefs.audit(_both_marks(forward=False, back=True))
    assert back_only["unreached"] == [
        "Figure1: nothing links to the caption"]


def test_both_links_present_is_the_only_way_to_be_linked():
    got = crossrefs.audit(_both_marks(forward=True, back=True))
    assert got["linked"] == ["Figure1"] and got["unreached"] == []


def test_link_REPAIRS_an_exhibit_whose_links_word_ate():
    """It used to refuse: `already_linked`, because the bookmarks were
    there. The bookmarks are what Word keeps."""
    out, rep = crossrefs.link(_both_marks(forward=False, back=False))
    assert rep.linked == ["Figure1"] and rep.already_linked == []
    assert crossrefs.audit(out)["linked"] == ["Figure1"]


def test_the_repair_does_not_mint_a_SECOND_bookmark_of_the_same_name():
    """The marker survived; a duplicate name is what `link` would have
    written by re-running its whole first-mention path."""
    out, _ = crossrefs.link(_both_marks(forward=False, back=False))
    for name in ("Figure1", "Figure1txt"):
        assert out.count(f'w:name="{name}"') == 1, name


def test_a_field_link_counts_as_reaching_the_caption():
    r"""`HYPERLINK \l` is the same link to a reader, and a paper holds
    both forms at once."""
    field = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             r'<w:r><w:instrText>HYPERLINK \l "Figure1" \h</w:instrText>'
             "</w:r>"
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             + run("Figure 1")
             + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    xml = doc(
        para('<w:bookmarkStart w:id="1" w:name="Figure1txt"/>' + field
             + '<w:bookmarkEnd w:id="1"/>' + run(" shows the trend.")),
        para('<w:bookmarkStart w:id="2" w:name="Figure1"/>'
             '<w:hyperlink w:anchor="Figure1txt">' + run("Figure 1")
             + "</w:hyperlink>" + run(". The caption")
             + '<w:bookmarkEnd w:id="2"/>'),
    )
    got = crossrefs.audit(xml)
    assert got["linked"] == ["Figure1"] and got["unreached"] == []


def test_dangling_sees_a_FIELD_pointing_at_a_bookmark_that_is_gone():
    """The same half-answer on the other side: reading element anchors
    alone, a REF left behind by a deleted figure was invisible."""
    xml = doc(para(run("As set out above"),
                   '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
                   r'<w:r><w:instrText>REF Figure9 \h</w:instrText></w:r>'
                   '<w:r><w:fldChar w:fldCharType="end"/></w:r>'))
    assert crossrefs.audit(xml)["dangling"] == ["Figure9"]

# --- a caption that TYPES its number ---------------------------------
#
# HCW, 2026-08-24, found by eye in a PDF exported for another reason:
# one body caption carried a plain-text "3" where its neighbours carried
# `SEQ Table \* ARABIC`, so the counter never advanced there and every
# caption after it evaluated one low. **The manuscript printed two
# "Table 3"s and had no "Table 8".** Every check in the package said the
# numbering was perfect — the paper's own numbering check, `audit`,
# `renumber` — because all of them read the caption's visible text, and
# for a field that text is the CACHED result of the last render.


def _computed(label: str, number: str) -> str:
    """A caption that numbers itself, the five runs Word writes."""
    return ("<w:p>" + run(f"{label} ")
            + '<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            + '<w:r><w:instrText xml:space="preserve"> SEQ '
            + label + ' \\* ARABIC </w:instrText></w:r>'
            + '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            + run(number)
            + '<w:r><w:fldChar w:fldCharType="end"/></w:r>'
            + run(". A caption.") + "</w:p>")


def _typed(label: str, number: str) -> str:
    return para(run(f"{label} {number}. A caption."))


def test_a_caption_that_TYPES_its_number_in_a_computed_series():
    from docxkit.crossrefs import fieldless

    xml = doc(_computed("Table", "1") + _computed("Table", "2")
                   + _typed("Table", "3") + _computed("Table", "4"))

    (found,) = fieldless(xml)

    assert "Table 3" in found and "types its number" in found


def test_the_finding_names_the_KIND_of_series_and_HOW_MANY_compute():
    """The message carries the two facts a reader acts on: which kind of
    series this is — a body series computes, an annex may legitimately
    not — and how many others in it compute, which is what makes the odd
    one out odd. Fourteen mutants lived on those two, and the assertion
    above them read only the caption's own name."""
    from docxkit.crossrefs import fieldless

    xml = doc(_computed("Table", "1") + _computed("Table", "2")
              + _typed("Table", "3") + _computed("Table", "4"))

    (found,) = fieldless(xml)

    assert found == ("Table 3 (body) types its number; the other 3 in "
                     "the series compute it")


def test_an_annex_series_that_MOSTLY_computes_is_named_an_annex():
    """The other half of the kind: `Table A1`…`A3` with a field on all
    but one is the same defect in a lettered series, and the word says
    which series a reader should go and look at."""
    from docxkit.crossrefs import fieldless

    xml = doc(_computed("Table", "A1") + _computed("Table", "A2")
              + _typed("Table", "A3"))

    (found,) = fieldless(xml)

    assert found == ("Table A3 (annex) types its number; the other 2 in "
                     "the series compute it")


def test_a_LITERAL_series_does_not_stop_the_walk_over_the_others():
    """`Figure` is literal throughout — a house style, skipped — and the
    `Table` series after it carries the real defect. Stopping at the
    first literal series reports nothing at all, in a document that has
    something to report."""
    from docxkit.crossrefs import fieldless

    xml = doc(_typed("Figure", "1") + _typed("Figure", "2")
              + _computed("Table", "1") + _typed("Table", "2"))

    (found,) = fieldless(xml)

    assert "Table 2" in found


def test_the_VISIBLE_text_is_identical_either_way():
    """Why every existing check missed it: the defect is invisible to
    anything reading the caption's text, which is what all of them
    read."""
    from docxkit._xml import visible_text

    assert visible_text(_computed("Table", "3")).strip() == \
        visible_text(_typed("Table", "3")).strip()


def test_an_ANNEX_series_that_is_literal_THROUGHOUT_is_not_a_finding():
    """`Table A1`…`A6` carry no field on purpose. The rule is per
    series, or every paper with an annex reports six defects."""
    from docxkit.crossrefs import fieldless

    xml = doc(_computed("Table", "1") + _computed("Table", "2")
                   + _typed("Table", "A1") + _typed("Table", "A2"))

    assert fieldless(xml) == []


def test_a_series_of_ONE_is_not_a_finding():
    """Nothing to be inconsistent with."""
    from docxkit.crossrefs import fieldless

    assert fieldless(doc(_typed("Figure", "1"))) == []


def test_the_audit_carries_it_and_the_other_buckets_are_unmoved():
    from docxkit.crossrefs import audit

    xml = doc(_computed("Table", "1") + _typed("Table", "2"))

    state = audit(xml)

    assert len(state["fieldless"]) == 1
    assert state["dangling"] == [] and state["misnamed"] == []


# --- half-linked: the forward link survived, the marker did not --------
#
# What an author round produces. Word rewrites the paragraph a mention
# sits in and takes the `<key>txt` bookmark with it, leaving the link
# alone — so `crossrefs --audit` says `caption_only: Figure2,
# dangling: Figure2txt` and `--write` used to answer "already linked by
# a Word field", exit 0, write a file and repair nothing (Aging_Well
# R11, 2026-08-24).

def _ref_field(anchor: str) -> str:
    """Word's own cross-reference back-link, as it writes it."""
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> REF {anchor} '
            + chr(92) + 'h </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            "<w:r><w:t>back</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _half_linked(back: str = "") -> str:
    """A caption bookmarked and reached, with no `Figure2txt` under the
    mention that still links to it."""
    return doc(
        para(run("As shown in "),
             '<w:hyperlink w:anchor="Figure2"><w:r><w:t>Figure 2</w:t>'
             "</w:r></w:hyperlink>", run(", the gap widens.")),
        para('<w:bookmarkStart w:id="9" w:name="Figure2"/>',
             run("Figure 2: The gap over time."), back,
             '<w:bookmarkEnd w:id="9"/>'))


def test_a_half_linked_exhibit_has_its_BOOKMARK_REBUILT_not_refused():
    """The caption's back-link is a FIELD here, and the field guard was
    reaching it: a field pointing at `Figure2txt` while that bookmark is
    GONE is not a link this would double, it is a dangling one whose
    target this can restore."""
    xml = _half_linked(_ref_field("Figure2txt"))

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == ["Figure2"], report.format()
    assert report.field_form == [], report.format()
    assert 'w:name="Figure2txt"' in out
    # a repair, not a second link
    assert out.count('w:anchor="Figure2"') == 1
    assert report.linked == []


def test_the_rebuilt_bookmark_makes_the_AUDIT_come_back_clean():
    """The two halves have to agree. Before, the audit reported the
    dangle, the writer refused it, and the audit reported the same
    dangle afterwards — which is the whole of the complaint."""
    xml = _half_linked(_ref_field("Figure2txt"))

    before = crossrefs.audit(xml, labels=("Figure",))
    out, _ = crossrefs.link(xml, labels=("Figure",))
    after = crossrefs.audit(out, labels=("Figure",))

    assert before["caption_only"] == ["Figure2"]
    assert before["dangling"] == ["Figure2txt"]
    assert not after["caption_only"] and not after["dangling"], after
    assert after["linked"] == ["Figure2"]


def test_half_linked_is_repaired_with_no_field_in_the_document_at_all():
    """The field was incidental to the report and is not what makes this
    case: an element-form forward link with its marker eaten is the same
    half-linked state, and was reached by the guard above it only by
    luck of which half survived."""
    xml = _half_linked()

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == ["Figure2"], report.format()
    assert 'w:name="Figure2txt"' in out


def test_a_REPAIR_finishes_the_exhibit_so_a_second_run_changes_nothing():
    """Month_of_birth R45, 2026-12-07: a marker lost in an author save
    under a caption with no back-link. The repair rebuilt the marker and
    stopped; the next run found both markers, nothing reaching the
    mention, and wrote the caption's back-link. So the file depended on
    how many times the linker had run, while the docstring promised it
    could run on every build. One run now leaves what two left."""
    xml = _half_linked()

    once, first = crossrefs.link(xml, labels=("Figure",))
    twice, second = crossrefs.link(once, labels=("Figure",))

    assert twice == once, second.format()
    assert first.repaired == ["Figure2"], first.format()
    assert first.linked == ["Figure2"], "the back-link is a new link"
    assert 'w:anchor="Figure2txt"' in once
    assert second.already_linked == ["Figure2"], second.format()


def test_a_repair_whose_caption_REFUSES_its_back_link_says_both():
    """The marker is rebuilt, so `repaired` holds the exhibit; the
    caption then refuses its back-link. The note said only "not linked",
    beside a report that said repaired (review, 2026-12-08)."""
    xml = doc(
        para(run("As shown in "),
             '<w:hyperlink w:anchor="Figure2"><w:r><w:t>Figure 2</w:t>'
             "</w:r></w:hyperlink>", run(", the gap widens.")),
        # no run at all around the label: nothing can wrap it
        para('<w:bookmarkStart w:id="9" w:name="Figure2"/>',
             '<w:t xml:space="preserve">Figure 2: The gap.</w:t>',
             '<w:bookmarkEnd w:id="9"/>'))

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == ["Figure2"], report.format()
    assert report.notes["Figure2"].startswith(
        "marker repaired, caption back-link not added: "), report.notes
    assert 'w:name="Figure2txt"' in out


_FIGURE2_CAPTION = para('<w:bookmarkStart w:id="9" w:name="Figure2"/>',
                        run("Figure 2: The gap over time."),
                        '<w:bookmarkEnd w:id="9"/>')


def test_a_GHOST_forward_link_is_no_link_and_the_mention_is_linked():
    """A self-closing `<w:hyperlink/>` is the empty shell Word leaves of a
    link it emptied: nothing on the page shows it, nothing clicks it.
    `reaching` read it as a link, so the caption counted as half-linked,
    the repair raised on a link with no span, and the report said
    "half-linked, not repaired" beside "linked 1" for the mention it had
    just linked. The ghost is no link, so nothing is half-linked."""
    xml = doc(
        para(run("As shown in "), '<w:hyperlink w:anchor="Figure2"/>',
             run("Figure 2, the gap widens.")),
        _FIGURE2_CAPTION)

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == [] and report.notes == {}, report.format()
    marked = ('<w:bookmarkStart w:id="10" w:name="Figure2txt"/>'
              '<w:hyperlink w:anchor="Figure2"><w:r>')
    assert marked in out, out


def test_a_forward_link_it_cannot_WRAP_is_reported_not_called_repaired():
    """The surviving forward link is a REF field, which names its bookmark
    unquoted, so `wrap_link_in_bookmark` finds no link to wrap and
    raises. Saying so beats reporting a repair that did not happen."""
    xml = doc(para(run("As ") + _ref_field("Figure2")
                   + run(" shows, the gap widens.")), _FIGURE2_CAPTION)

    _, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == [], report.format()
    assert "half-linked, not repaired" in report.notes.get("Figure2", ""), \
        report.format()


def test_a_link_in_a_NOTE_is_no_surviving_forward_link_of_the_body():
    """Until 2026-12-15 the case above was a NOTE's link: read from every
    part, it sent the exhibit to the half-linked repair, which then
    failed in the body. A note's link is :func:`link_notes`'s; the body
    never names Figure 2, and that is what the report says."""
    note = ('<w:footnotes><w:footnote w:id="1"><w:p>'
            '<w:hyperlink w:anchor="Figure2">' + run("Figure 2")
            + "</w:hyperlink></w:p></w:footnote></w:footnotes>")
    xml = doc(para(run("As shown below, the gap widens.")), _FIGURE2_CAPTION)

    out, report = crossrefs.link(xml, labels=("Figure",), other_parts=[note])

    assert (report.repaired, report.notes) == ([], {}), report.format()
    assert report.no_mention == ["Figure2"]
    assert out == xml
    assert crossrefs.audit(out, also=note)["note_only"] == ["Figure2"]


def test_a_GHOST_link_neither_REACHES_nor_MENTIONS_an_exhibit():
    """The same shell, asked by `audit`. Read as a link, it reached the
    caption, so an exhibit nothing on the page links to was filed under
    `linked`; and it was a MENTION, so a marker on the first mention a
    reader can see was reported as sitting past an earlier one."""
    ghost = '<w:hyperlink w:anchor="Table5"/>'
    caption = para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
                   '<w:hyperlink w:anchor="Table5txt">' + run("Table 5")
                   + '</w:hyperlink><w:bookmarkEnd w:id="1"/>'
                   + run(". The caption"))
    unreached = doc(
        para('<w:bookmarkStart w:id="9" w:name="Table5txt"/>' + ghost
             + run("Table 5") + '<w:bookmarkEnd w:id="9"/>'),
        caption)
    first = doc(para(run("See ") + ghost + run("the discussion.")),
                _mention("Table5", "Table 5", mark="Table5txt"),
                caption)

    assert "Table5" not in crossrefs.reaching(unreached)
    got = crossrefs.audit(unreached)
    assert got["linked"] == [], got
    assert got["unreached"] == ["Table5: nothing links to the caption"], got
    assert crossrefs.audit(first)["misplaced_anchor"] == []


# --- the report's line, and the two helpers' defaults ------------------

def test_the_report_names_what_it_REPAIRED_and_a_clean_run_is_silent():
    """`repaired` is a bucket of its own — nothing new points anywhere,
    something that already pointed somewhere can be followed back again
    — and it reads as a repair only while the line says so. Inverted,
    the line appears on every run that repaired NOTHING, naming nobody,
    and is missing from the one run a person needs it on."""
    done = crossrefs.LinkReport(linked=["Table1"], repaired=["Figure2"])
    clean = crossrefs.LinkReport(linked=["Table1"])

    assert ("half-linked, bookmark rebuilt under the surviving link: "
            "Figure2") in done.format()
    assert "bookmark rebuilt" not in clean.format(), clean.format()


def test_the_helper_MARKS_the_mention_unless_it_is_told_not_to():
    """`mark=True` by default, in both halves of the splice. Marking is
    the ordinary job; `mark=False` exists for the repair of a mention
    whose link Word ate, where the `<key>txt` bookmark SURVIVED and a
    second one under the same name is a duplicate no gate would enjoy.
    Defaulted the other way, every ordinary link comes out unmarked and
    the caption has nothing to point back at."""
    from docxkit.crossrefs import _link_mention, _split_run_at
    from docxkit.find import mention_re

    xml = doc(para(run("As Table 4 shows, it rises.")),
              para(run("Table 4. Employment")))
    (cap,) = crossrefs.find_captions(xml)
    mention = paragraph_holding(xml, "As Table 4 shows")

    marked, mode = _link_mention(mention, cap, 7)

    assert mode == "linked"
    assert '<w:bookmarkStart w:id="7" w:name="Table4txt"/>' in marked
    assert '<w:bookmarkEnd w:id="7"/>' in marked
    plain, _ = _link_mention(mention, cap, 7, mark=False)
    assert "bookmark" not in plain, plain

    # and the run-splitter under it, which carries the same default
    content = "As Table 4 shows, it rises."
    run_xml = run(content)
    m = mention_re("Table", "4").search(content)
    assert m is not None, "the fixture must contain the mention it splits on"
    split = _split_run_at(
        run_xml, content, m,
        t_span=(run_xml.index("<w:t"),
                run_xml.index("</w:t>") + len("</w:t>")),
        anchor="Table4", bookmark_name="Table4txt", bid=7)

    assert '<w:bookmarkStart w:id="7" w:name="Table4txt"/>' in split
    assert '<w:bookmarkEnd w:id="7"/>' in split


def test_the_marker_around_a_WRAPPED_hyperlink_gets_both_of_its_ends():
    """The mention is already a link — an author's own cross-reference —
    so the walk marks it where it stands instead of splitting a run. A
    bookmark is a PAIR: a start whose end never arrives runs to the end
    of the document as far as Word is concerned, and the next round's
    `delete_bookmark` finds no end to take with it."""
    from docxkit.crossrefs import _link_mention

    xml = doc(para(run("As "),
                   '<w:hyperlink w:anchor="Elsewhere">' + run("Figure 2")
                   + "</w:hyperlink>", run(" shows.")),
              para(run("Figure 2. The framework")))
    (cap,) = crossrefs.find_captions(xml)
    mention = paragraph_holding(xml, "As Figure 2 shows.")

    wrapped, mode = _link_mention(mention, cap, 7)

    assert mode == "kept the author's own anchor 'Elsewhere'"
    assert (wrapped.index('<w:bookmarkStart w:id="7" w:name="Figure2txt"/>')
            < wrapped.index("<w:hyperlink"))
    assert (wrapped.index('<w:bookmarkEnd w:id="7"/>')
            > wrapped.index("</w:hyperlink>"))
    plain, _ = _link_mention(mention, cap, 7, mark=False)
    assert "bookmark" not in plain, plain


def test_ONE_malformed_node_in_a_CAPTION_does_not_cost_its_back_link():
    """`continue`, not `break`, under `_wrap_label`'s own `r_open` guard
    — the twin of the mention-side test above. A `w:t` that no run opens
    before it cannot be measured from, and the label the caption is
    actually wrapped by is in the run after it. Breaking there refuses a
    caption whose label is sitting right there, with the message that
    says it is split across runs — and the refusal is an exception, so
    it costs the whole document and not one caption."""
    xml = doc(
        para(run("As Table 4 shows, it rises.")),
        para('<w:t xml:space="preserve">Table 4. </w:t>'
             + run("Table 4. Employment")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == ["Table4"], report.format()
    caption = paragraph_holding(out, "Table 4. Table 4. Employment")
    assert 'w:anchor="Table4txt"' in caption, caption
    assert '<w:t xml:space="preserve">Table 4. </w:t>' in caption, \
        "the malformed node is left exactly as it was"


def test_an_anchor_reached_BOTH_ways_is_still_one_anchor_reached():
    """`|`, not `^`. A manuscript mid-round holds both forms of the same
    link — Word rewrites a field into an element whenever the author
    saves — and an anchor reached TWICE is reached, not neither. Under
    symmetric difference the exhibit linked most thoroughly in the paper
    is the one `audit` files as unreached and `link` offers to repair."""
    xml = doc(para(run("See ") + _ref_field("Table5")),
              _mention("Table5", "Table 5"),
              para(run("Table 5. The caption")))

    assert crossrefs.reaching(xml) == {"Table5"}


# --- half-linked, where the surviving link is a FIELD ------------------

def _hyperlink_field(anchor: str, text: str) -> str:
    """The same link Word wrote as a field: `HYPERLINK \\l "X"`, whose
    anchor is QUOTED — which is what makes it one the repair can wrap,
    where a `REF` naming its bookmark bare is not."""
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            '<w:r><w:instrText xml:space="preserve"> HYPERLINK '
            + chr(92) + f'l "{anchor}" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            + run(text)
            + '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def test_a_half_linked_exhibit_whose_FORWARD_link_is_a_field_is_repaired():
    """`reaches | fielded`, and the UNION is what makes the repair reach
    the case it was written for. A forward link in field form is still a
    forward link with its marker eaten. Subtract the fielded names
    instead — or take the symmetric difference, which here is the same
    subtraction, since every fielded name is one `reaching` returns —
    and the one half-linked state this cannot see is the state Word
    itself produces, reported as "ALREADY LINKED BY A WORD FIELD" and
    repaired by nobody (Aging_Well R11)."""
    xml = doc(
        para(run("As shown in "),
             _hyperlink_field("Figure2", "Figure 2"),
             run(", the gap widens.")),
        _FIGURE2_CAPTION)

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == ["Figure2"], report.format()
    assert report.field_form == [], report.format()
    assert 'w:name="Figure2txt"' in out


def test_a_REPAIRED_exhibit_does_not_stop_the_ones_after_it():
    """`continue`, not `break`. Word eats the run-level hyperlinks of
    every paragraph an author rewrites, so a round produces half-linked
    exhibits by the dozen — and a pass that repairs the first and walks
    away is one the author runs once per figure."""
    xml = doc(
        para(run("As shown in "),
             '<w:hyperlink w:anchor="Figure2">' + run("Figure 2")
             + "</w:hyperlink>", run(", the gap widens.")),
        _FIGURE2_CAPTION,
        para(run("And in "),
             '<w:hyperlink w:anchor="Figure3">' + run("Figure 3")
             + "</w:hyperlink>", run(", it narrows.")),
        para('<w:bookmarkStart w:id="11" w:name="Figure3"/>'
             + run("Figure 3: The narrowing.")
             + '<w:bookmarkEnd w:id="11"/>'),
    )

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.repaired == ["Figure2", "Figure3"], report.format()
    assert out.count('w:name="Figure2txt"') == 1
    assert out.count('w:name="Figure3txt"') == 1


def test_a_FIELD_over_a_missing_bookmark_is_reported_not_doubled():
    """`not (have_cap and have_txt)`: a field reaches one of this
    object's two names and only ONE of the two bookmarks is there, so
    linking it would stack a second scheme on the same caption. Say so.
    Read as "neither bookmark is there" — which cannot be true, since a
    name the field reaches is a bookmark that exists — the guard never
    fires and the pass writes the second scheme it exists to refuse."""
    xml = doc(
        para('<w:bookmarkStart w:id="9" w:name="Figure2txt"/>'
             + run("As Figure 2 shows, the gap widens.")
             + '<w:bookmarkEnd w:id="9"/>'),
        para(run("Figure 2: The gap over time.") + _ref_field("Figure2txt")),
    )

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.field_form == ["Figure2"], report.format()
    assert report.linked == [] and report.repaired == []
    assert out == xml, "a document it refuses to double is one it leaves"


def test_a_caption_whose_back_link_is_a_FIELD_gets_no_SECOND_one():
    """`not have_cap`, and the `or` in front of it. The caption is
    bookmarked and a REF field already links home from it, so the back
    step is done and the guard's job is to skip it. Drop the negation
    and "done" becomes the reason to do it again: the caption comes back
    carrying a field back-link and an element one over the same label,
    which is the doubled scheme the whole module is written to avoid."""
    xml = doc(
        para('<w:bookmarkStart w:id="9" w:name="Figure2txt"/>'
             + run("As Figure 2 shows, the gap widens.")
             + '<w:bookmarkEnd w:id="9"/>'),
        para('<w:bookmarkStart w:id="1" w:name="Figure2"/>'
             + run("Figure 2: The gap over time.")
             + _ref_field("Figure2txt")
             + '<w:bookmarkEnd w:id="1"/>'),
    )

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.linked == ["Figure2"], report.format()
    caption = paragraph_holding(out, "Figure 2: The gap over time.")
    assert 'w:anchor="Figure2txt"' not in caption, caption


def _forward_link_dropped(back_in_caption: bool = True) -> str:
    """LI7 H4 (2026-12-12): the author reworded the paragraph holding the
    first mention, and Word's save dropped its link and the `Figure2txt`
    marker. The caption kept its bookmark and its back-link, which the
    save rewrote as a HYPERLINK field."""
    back = _hyperlink_field("Figure2txt", "back")
    return doc(
        para(run("As Figure 2 shows, the gap widens.")),
        para(run("The text cites it again here.")
             + ("" if back_in_caption else back)),
        para('<w:bookmarkStart w:id="1" w:name="Figure2"/>'
             + run("Figure 2: The gap over time.")
             + (back if back_in_caption else "")
             + '<w:bookmarkEnd w:id="1"/>'),
    )


def test_a_caption_whose_FORWARD_link_Word_dropped_is_linked_forward():
    """The field refusal is for a SECOND scheme. Here the only field is
    the caption's own back-link: the back step is done (the caption is
    bookmarked and a field links home from it), so the forward link and
    its marker are the whole repair, and nothing gets doubled. It
    answered "ALREADY LINKED BY A WORD FIELD" and repaired nothing."""
    xml = _forward_link_dropped()

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.linked == ["Figure2"], report.format()
    assert report.field_form == []
    mention = paragraph_holding(out, "As Figure 2 shows")
    assert 'w:anchor="Figure2"' in mention, mention
    assert out.count('w:name="Figure2txt"') == 1
    caption = paragraph_holding(out, "Figure 2: The gap over time.")
    assert 'w:anchor="Figure2txt"' not in caption, "no second back-link"
    assert caption.count("HYPERLINK") == 1
    again, second = crossrefs.link(out, labels=("Figure",))
    assert second.already_linked == ["Figure2"] and again == out


def test_a_field_to_the_marker_OUTSIDE_the_caption_is_still_refused():
    """The field must be the caption's own back-link. One elsewhere is a
    link this module did not write and cannot read the role of, so the
    exhibit is reported, as before."""
    xml = _forward_link_dropped(back_in_caption=False)

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.field_form == ["Figure2"], report.format()
    assert out == xml


def test_a_forward_link_that_SURVIVED_is_not_linked_again():
    """`cap.name not in reaches`. The forward link is still there, as a
    REF field the marker repair cannot wrap (it names its bookmark
    bare), so the forward step would put an element link over a field
    one. Without that clause the caption's field back-link waved it
    through."""
    xml = _forward_link_dropped().replace(
        run("As Figure 2 shows, the gap widens."),
        run("As ") + _ref_field("Figure2") + run(" shows, the gap widens."))

    out, report = crossrefs.link(xml, labels=("Figure",))

    assert report.field_form == ["Figure2"], report.format()
    assert 'w:anchor="Figure2"' not in out


# --- rehoming a marker: which mentions count, and what stops the walk --

def _marked(anchor: str, text: str, mark: str, bid: int) -> str:
    """A mention that is a link, with its `<key>txt` marker around it."""
    return para(f'<w:bookmarkStart w:id="{bid}" w:name="{mark}"/>'
                f'<w:hyperlink w:anchor="{anchor}">{run(text)}</w:hyperlink>'
                f'<w:bookmarkEnd w:id="{bid}"/>')


def _caption_for(anchor: str, text: str, bid: int) -> str:
    return para(f'<w:bookmarkStart w:id="{bid}" w:name="{anchor}"/>'
                f'<w:bookmarkEnd w:id="{bid}"/>' + run(text))


def test_an_exhibit_with_NO_marker_does_not_end_the_rehoming_walk():
    """`continue`, not `break`, on the marker that is not there at all.
    An exhibit nobody has linked yet has no `<key>txt` bookmark, and a
    paper holds both kinds at once — so breaking there leaves every
    exhibit after the first unlinked one exactly where it was."""
    xml = doc(
        para(run("Figure 2 is introduced here.")),
        para(run("Table 5 is introduced here.")),
        _marked("Table5", "Table 5", "Table5txt", 9),
        CAPTION2,
        _caption_for("Table5", "Table 5. The caption", 2),
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Figure2": 1, "Table5": 1, "Table5txt moved": 1}, counts
    assert out.count('w:name="Table5txt"') == 1


def test_a_marker_that_NEED_NOT_move_does_not_end_the_walk_either():
    """`continue`, not `break`, on the marker that is already home. The
    common case in a paper that has been through this once: most markers
    are where they belong and the one that is not is the point."""
    xml = doc(
        _marked("Figure2", "Figure 2", "Figure2txt", 9),
        para(run("Table 5 is introduced here.")),
        _marked("Table5", "Table 5", "Table5txt", 8),
        CAPTION2,
        _caption_for("Table5", "Table 5. The caption", 2),
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Table5": 1, "Table5txt moved": 1}, counts
    assert out.index('w:name="Figure2txt"') < out.index("introduced"), \
        "the marker that was already home is still there"


def test_a_marker_whose_OTHER_mention_comes_LATER_is_where_it_belongs():
    """`pos < at` — EARLIER, and only earlier. The convention puts the
    marker on the FIRST mention, so a second mention further down the
    paper is not a reason to touch it. Reach for it anyway and the move
    is attempted against a link the helper may not be able to rebuild,
    which reports a failure about a document that is correct."""
    xml = doc(
        para('<w:bookmarkStart w:id="9" w:name="Figure2txt"/>'
             + run("As ") + _ref_field("Figure2")
             + run(" shows, it rises.")
             + '<w:bookmarkEnd w:id="9"/>'),
        para(run("And again in ") + _ref_field("Figure2") + run(".")),
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {}, counts
    assert out == xml


def test_a_mention_in_the_SAME_paragraph_is_not_a_reason_to_move():
    """PARAGRAPHS, not offsets: `_where(paras, pos) != home`. Whether
    the marker wraps its own link or sits a few characters after it is a
    linker's choice and means nothing to a reader — comparing the raw
    offsets called 100 of those a finding. Identity in place of equality
    says the same thing in a subtler way: two paragraph labels built
    apart are never the same OBJECT, so every paragraph differs from
    itself and every marker in the paper is reached for."""
    xml = doc(
        para(run("As ") + _ref_field("Figure2") + run(" shows, ")
             + '<w:bookmarkStart w:id="9" w:name="Figure2txt"/>'
             + run("it rises.") + '<w:bookmarkEnd w:id="9"/>'),
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {}, counts
    assert out == xml


def test_a_marker_in_paragraph_TEN_still_sees_the_mention_in_NINE():
    """`!=`, and `_where` answers a STRING: "¶9" sorts AFTER "¶10", so
    an ORDERING test drops every single-digit paragraph out of the
    comparison the moment the marker reaches the tenth — both in the
    reason to move and in the check on where the move landed. A paper's
    exhibits are not in its first nine paragraphs, so the ordering forms
    agree on every short fixture and on no real document."""
    filler = [para(run(f"Paragraph {i} of the introduction."))
              for i in range(1, 9)]
    xml = doc(
        *filler,
        para(run("Figure 2 is introduced here.")),
        _marked("Figure2", "Figure 2", "Figure2txt", 9),
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Figure2": 1, "Figure2txt moved": 1}, counts
    first = paragraph_holding(out, "Figure 2 is introduced here.")
    assert 'w:name="Figure2txt"' in first
    assert out.count('w:name="Figure2txt"') == 1


def test_a_marker_the_helper_CANNOT_rebuild_is_COUNTED_and_the_walk_goes_on():
    """The earlier mention is a REF field: a mention, and not a link
    `wrap_link_in_bookmark` can wrap, because a REF names its bookmark
    unquoted. So the marker stays where it is and the count says so —
    a silent failure here reads as a document that needed nothing. The
    refusal belongs to ONE exhibit; the walk goes on to the next."""
    xml = doc(
        para(run("As ") + _ref_field("Figure2") + run(" shows, it rises.")),
        para(run("Intervening prose.")),
        para('<w:bookmarkStart w:id="9" w:name="Figure2txt"/>'
             + run("Later, the same picture.")
             + '<w:bookmarkEnd w:id="9"/>'),
        para(run("Table 5 is introduced here.")),
        _marked("Table5", "Table 5", "Table5txt", 8),
        CAPTION2,
        _caption_for("Table5", "Table 5. The caption", 2),
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Table5": 1,
                      "Figure2txt not moved": 1,
                      "Table5txt moved": 1}, counts
    assert out.count('w:name="Figure2txt"') == 1, "left where it was"


def test_a_marker_that_lands_where_it_STARTED_does_not_end_the_walk():
    """`continue`, not `break`, on the move that would change nothing.
    Landing in its own paragraph means the earlier mention was not one
    the helper could wrap, which is this exhibit's news and not the
    paper's: the rest of the exhibits are still waiting behind it."""
    xml = doc(
        para(run("As ") + _ref_field("Figure2") + run(" shows, it rises.")),
        _marked("Figure2", "Figure 2", "Figure2txt", 9),
        para(run("Table 5 is introduced here.")),
        _marked("Table5", "Table 5", "Table5txt", 8),
        CAPTION2,
        _caption_for("Table5", "Table 5. The caption", 2),
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Table5": 1, "Table5txt moved": 1}, counts
    assert out.count('w:name="Figure2txt"') == 1, "left where it started"


# --- a mention in TRACKED text (backlog S2, LFP_Inflows 2026-11-15) -------
#
# The paragraph mentioning Figure 5 had been moved as a tracked deletion
# plus insertion, and `link` wrapped the mention where it stood: inside
# the `w:ins`, which holds runs and not hyperlinks. Word repairs such a
# file, and no gate saw it.

_INS = '<w:ins w:id="7" w:author="A" w:date="2026-11-01T00:00:00Z">'


def _lint(xml: str) -> list[str]:
    from lxml import etree

    from docxkit.lint import lint
    ns = ('xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
          '2006/main"')
    return lint(etree.fromstring(
        xml.replace("<w:document>", f"<w:document {ns}>", 1).encode()))


def _rejected(xml: str) -> str:
    """The visible text once every insertion is rejected."""
    return _visible(re.sub(r"<w:ins\b[^>]*>.*?</w:ins>", "", xml,
                           flags=re.DOTALL))


def test_a_mention_in_a_tracked_INSERTION_is_linked_around_the_change():
    xml = doc(
        para(run("Before. "),
             _INS + run("As Figure 5 shows, it grew.") + "</w:ins>"),
        para(run("Figure 5. Participation")),
    )

    out, report = crossrefs.link(xml)

    assert report.linked == ["Figure5"]
    assert _lint(out) == [], _lint(out)
    link = re.search(r'<w:hyperlink w:anchor="Figure5">(.*?)</w:hyperlink>',
                     out, re.DOTALL)
    assert link is not None and link.group(1).startswith("<w:ins "), out
    assert out.count('w:author="A"') == 3, "before, the link, after"
    assert _visible(out) == _visible(xml)
    assert _rejected(out) == _rejected(xml)
    _parses(out)


def test_the_split_change_takes_ids_free_across_the_PACKAGE():
    from docxkit._xml import hoist_links_out_of_tracked
    body = doc(para(
        _INS + run("one ") + '<w:hyperlink w:anchor="X">' + run("two")
        + "</w:hyperlink>" + run(" three ") + '<w:hyperlink w:anchor="Y">'
        + run("four") + "</w:hyperlink>" + run(" five") + "</w:ins>"))
    notes = '<w:ins w:id="40" w:author="B" w:date="2026-11-01T00:00:00Z"/>'

    out, hoisted = hoist_links_out_of_tracked(body, [notes])

    assert hoisted == 2
    assert re.findall(r'<w:ins w:id="(\d+)"', out) == [
        "7", "41", "42", "43", "44"]
    assert _lint(out) == []
    assert _visible(out) == "one two three four five"
    assert hoist_links_out_of_tracked(out, [notes]) == (out, 0), \
        "a second pass finds nothing"


def test_link_more_links_a_tracked_mention_around_the_change_too():
    xml = doc(
        _mention("Figure5", "Figure 5", mark="Figure5txt"),
        para(_INS + run("Again Figure 5 grew.") + "</w:ins>"),
        para('<w:bookmarkStart w:id="1" w:name="Figure5"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Figure 5. Participation")),
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Figure5": 1}
    assert _lint(out) == [], _lint(out)
    assert _rejected(out) == _rejected(xml)


def test_lint_FAILS_a_hyperlink_inside_a_tracked_change():
    xml = doc(para(_INS + '<w:hyperlink w:anchor="X">' + run("x")
                   + "</w:hyperlink></w:ins>"))

    assert _lint(xml) == ["w:hyperlink inside w:ins — the link must wrap "
                          "the tracked change, not sit in it"]


def test_a_mention_CROSSING_the_edge_of_a_tracked_change_is_left_plain():
    """"Figure" plain and " 3" inserted: the link would open outside the
    `w:ins` and close inside it. `link_more` wrote exactly that on a
    Month_of_birth redline, which no later pass could parse (writer
    oracle, 2026-11-15). Now the wrap refuses and the count says so."""
    from docxkit.citations import wrap_visible_span
    from docxkit.errors import AnchorError

    crossing = para(run("See Figure"), _INS + run(" 3 here.") + "</w:ins>")
    with pytest.raises(AnchorError, match="crosses the edge"):
        wrap_visible_span(crossing, 4, 12, "Figure3")

    xml = doc(
        _mention("Figure3", "Figure 3", mark="Figure3txt"),
        crossing,
        para('<w:bookmarkStart w:id="1" w:name="Figure3"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Figure 3. Participation")),
    )
    out, counts = crossrefs.link_more(xml)

    assert counts == {"Figure3 not linked": 1}
    assert out == xml
    assert _lint(out) == []


def test_link_more_leaves_a_range_end_plain_when_its_caption_has_NO_bookmark():
    """Month_of_birth, 2026-11-18 (backlog S2): "(Tables 20–24)" linked
    its range end to `Table24`, the paper's one exhibit kept unlinked on
    purpose, so its caption had no bookmark and both links dangled. A
    link is written only where something waits for it; the skip is
    counted under its own name, so it is not silent either."""
    xml = doc(
        para(run("As Tables 2–3 show, the gap is stable.")),
        para('<w:bookmarkStart w:id="1" w:name="Table2"/>'
             '<w:bookmarkEnd w:id="1"/>' + run("Table 2. Wages")),
        para(run("Table 3. Hours, kept unlinked")),
    )

    out, counts = crossrefs.link_more(xml)

    assert counts == {"Table2": 1,
                      "Table3 not linked: no caption bookmark": 1}, counts
    assert 'w:anchor="Table3"' not in out
    assert crossrefs.audit(out)["dangling"] == []


def test_link_more_finds_a_caption_bookmark_in_OTHER_parts():
    """The bookmark set spans `other_parts`, as `audit`'s does."""
    xml = doc(para(run("See Table 7 here.")),
              para(run("Table 7. In a part of its own")))
    elsewhere = doc(para('<w:bookmarkStart w:id="5" w:name="Table7"/>'
                         '<w:bookmarkEnd w:id="5"/>'))

    _out, bare = crossrefs.link_more(xml)
    _out, found = crossrefs.link_more(xml, other_parts=[elsewhere])

    assert bare == {"Table7 not linked: no caption bookmark": 1}
    assert found == {"Table7": 1}


def test_the_hoist_leaves_markup_that_does_not_CLOSE_alone():
    from docxkit._xml import hoist_links_out_of_tracked
    broken = ("<w:p><w:hyperlink w:anchor=\"X\">" + run("a") + _INS
              + run("b") + "</w:hyperlink>" + run("c") + "</w:ins></w:p>")

    assert hoist_links_out_of_tracked(broken) == (broken, 0)


# --- a PLACED marker stays where the author put it (backlog S3) ----------

def test_rehome_False_reports_the_move_and_does_not_make_it():
    """LFP_Inflows: the author chose Table 3's back-link on a later
    mention, and `link_more` moved it to a paragraph added afterwards."""
    xml = doc(
        para(run("Figure 2 shows the framework.")),
        para(run("Intervening prose.")),
        _mention("Figure2", "Figure 2", mark="Figure2txt"),
        CAPTION2,
    )

    out, counts = crossrefs.link_more(xml, rehome=False)

    assert counts == {"Figure2": 1, "Figure2txt not moved: placed": 1}
    first = paragraph_holding(out, "shows the framework")
    assert 'w:anchor="Figure2"' in first, "the mention is still linked"
    assert 'w:name="Figure2txt"' not in first
    assert out.count('w:name="Figure2txt"') == 1


# --- mentions in the NOTES (backlog S4, Month_of_birth R23-R26) -------
#
# Once a round moved the appendix pointers into footnotes, all seven
# appendix exhibits were named only in `footnotes.xml`, and the link
# tools never wrote a link there: every footnote mention stayed plain
# while every body mention was a link.


def _notes(*bodies: str) -> str:
    """A footnotes part, one footnote per body, ids from 2."""
    return ("<w:footnotes>" + "".join(
        f'<w:footnote w:id="{i}">{b}</w:footnote>'
        for i, b in enumerate(bodies, 2)) + "</w:footnotes>")


def _body(*, bookmarked: bool) -> str:
    xml = doc(para(run("The main text never names the appendix.")),
              para(run("Table A3. Estimates by cohort")),
              para(run("Table A4. Estimates by region")))
    return _with_caption_marks(xml) if bookmarked else xml


def test_link_notes_links_a_footnote_mention_to_the_body_caption():
    body = _body(bookmarked=True)
    notes = _notes(para(run("Table A3 reports these estimates.")))

    new_body, new_notes, counts = crossrefs.link_notes(body, notes)

    assert new_body == body, "a bookmarked caption is not touched"
    assert counts == {"TableA3": 1}
    assert '<w:hyperlink w:anchor="TableA3"' in new_notes
    assert "TableA3txt" not in new_notes, "a note is not the first mention"


def test_link_notes_links_a_RANGE_in_a_note_as_link_more_does():
    body = _body(bookmarked=True)
    notes = _notes(para(run("Tables A3 and A4 report them.")))

    _, new_notes, counts = crossrefs.link_notes(body, notes)

    assert counts == {"TableA3": 1, "TableA4": 1}
    assert new_notes.count("<w:hyperlink") == 2


def test_link_notes_BOOKMARKS_a_caption_that_has_none():
    """The note is that exhibit's only mention, so nothing else will
    plant its bookmark, and the link would dangle without one. The id is
    free across the body, the notes and every other part given."""
    body = _body(bookmarked=False)
    notes = _notes(para(run("Table A4 reports these.")),
                   '<w:p><w:bookmarkStart w:id="7" w:name="n"/>'
                   '<w:bookmarkEnd w:id="7"/></w:p>')

    new_body, new_notes, counts = crossrefs.link_notes(
        body, notes, other_parts=['<w:bookmarkStart w:id="8" w:name="e"/>'])

    assert counts == {"TableA4 bookmarked": 1, "TableA4": 1}
    assert '<w:bookmarkStart w:id="9" w:name="TableA4"/>' in new_body
    assert "TableA3" not in new_body, "an exhibit nobody names stays bare"
    assert crossrefs.audit(new_body, also=new_notes)["dangling"] == []


def test_link_notes_is_a_no_op_the_second_time():
    body = _body(bookmarked=False)
    notes = _notes(para(run("Table A3 reports these.")))

    body1, notes1, _ = crossrefs.link_notes(body, notes)
    body2, notes2, counts = crossrefs.link_notes(body1, notes1)

    assert (body2, notes2, counts) == (body1, notes1, {})


def test_audit_files_an_exhibit_cited_only_from_a_note_as_NOTE_ONLY():
    """`caption_only` meant "uncited OR cited from a note", so a paper had
    to exempt the bucket, and a note mention that LOST its link would go
    unseen. Linked from a note, it is `note_only`; unlinked again, it is
    back in `caption_only` where a gate sees it."""
    body = _body(bookmarked=True)
    _, linked_notes, _ = crossrefs.link_notes(
        body, _notes(para(run("Table A3 reports these."))))

    found = crossrefs.audit(body, also=linked_notes)
    plain = crossrefs.audit(
        body, also=_notes(para(run("Table A3 reports these."))))

    assert found["note_only"] == ["TableA3"]
    assert found["caption_only"] == ["TableA4"]
    assert plain["note_only"] == []
    assert plain["caption_only"] == ["TableA3", "TableA4"]


def _named_in_body_and_note() -> tuple[str, str]:
    """Tables A3 and A4, each named in the BODY in plain text, and A3
    again in a footnote that `link_notes` has linked."""
    body = doc(para(run("Table A3 and Table A4 give the estimates.")),
               para(run("Table A3. Estimates by cohort")),
               para(run("Table A4. Estimates by region")))
    return crossrefs.link_notes(
        body, _notes(para(run("Table A3 reports these."))))[:2]


def test_an_exhibit_the_BODY_names_is_not_NOTE_ONLY_for_a_linked_note():
    """Review, 2026-12-15: `note_only` asked only whether a note links to
    the caption, so an exhibit the body names — its first mention plain,
    the state before `link` runs — was filed as one only a note cites,
    the bucket a paper's gate exempts. Its missing marker is the body's
    to fix, and `caption_only` is where a gate sees it: the note's link
    changes nothing about how the audit files it."""
    body, notes = _named_in_body_and_note()

    found = crossrefs.audit(body, also=notes)
    unlinked_note = crossrefs.audit(
        body, also=_notes(para(run("Table A3 reports these."))))

    assert found["note_only"] == []
    assert found["caption_only"] == ["TableA3"]
    assert found == unlinked_note


def test_link_gives_the_BODY_mention_its_marker_whatever_a_note_links():
    """`link`'s half-linked repair read "a link reaches the caption" from
    every part, the notes too, so the footnote's link was taken for the
    body's surviving forward link: the repair could not wrap it there,
    noted "half-linked, not repaired" and left A3 unlinked. Only a BODY
    link is a surviving forward link; A3 links as A4 does."""
    body, notes = _named_in_body_and_note()

    out, report = crossrefs.link(body, other_parts=[notes])

    assert report.notes == {}
    assert report.repaired == []
    assert sorted(report.linked) == ["TableA3", "TableA4"]
    assert crossrefs.audit(out, also=notes)["linked"] == ["TableA3",
                                                          "TableA4"]


# --- the caption bookmark's TWO places (backlog S4, 2026-11-20) ------
#
# Word decides on every save, by what the caption starts with: a HYPERLINK
# field label puts the bookmark at body level, a plain label inside the
# paragraph, whichever was written (measured 2026-11-25).

_MARK = '<w:bookmarkStart w:id="40" w:name="Table2"/>'
_MARK_END = '<w:bookmarkEnd w:id="40"/>'


def _caption_doc(*, inside: bool) -> str:
    cap = (f"<w:p>{_MARK if inside else ''}"
           f"{run('Table 2. Results by region')}{_MARK_END}</w:p>")
    return doc(para(run("As Table 2 shows, it rises.")),
               ("" if inside else _MARK) + cap)


@pytest.mark.parametrize("inside", [True, False])
def test_caption_bookmarks_reads_BOTH_places_Word_writes(inside):
    xml = _caption_doc(inside=inside)
    (cap,) = crossrefs.find_captions(xml)

    assert "Table2" in crossrefs.caption_bookmarks(xml, cap)


@pytest.mark.parametrize("inside", [True, False])
def test_link_over_a_caption_marked_in_EITHER_place_adds_no_second_mark(
        inside):
    """The round after an author's save: the caption already carries its
    bookmark, in whichever place Word left it, and `link` adds the
    back-link and the in-text marker around it rather than a second
    `Table2` beside the first."""
    linked, report = crossrefs.link(_caption_doc(inside=inside))

    assert report.linked == ["Table2"]
    assert linked.count('w:name="Table2"') == 1
    assert '<w:hyperlink w:anchor="Table2txt">' in linked
    assert crossrefs.audit(linked)["linked"] == ["Table2"]


# --- a rebuilt link wears the colour of the part's links of its kind ----

_BLACK = '<w:color w:val="000000"/>'


def _ex_link(n: int, colour: str = _BLACK) -> str:
    return (f'<w:hyperlink w:anchor="Table{n}"><w:r><w:rPr>'
            f'<w:rStyle w:val="Hyperlink"/>{colour}</w:rPr>'
            f"<w:t>Table {n}</w:t></w:r></w:hyperlink>")


def _cite_link() -> str:
    return ('<w:hyperlink w:anchor="Card1999"><w:r><w:rPr>'
            '<w:rStyle w:val="Hyperlink"/></w:rPr>'
            "<w:t>Card (1999)</w:t></w:r></w:hyperlink>")


def _ex_caption(n: int) -> str:
    return para(f'<w:bookmarkStart w:id="{n}" w:name="Table{n}"/>'
                + run(f"Table {n}. Panel {n}")
                + f'<w:bookmarkEnd w:id="{n}"/>')


def _house_doc(*colours: str, mention: str = run("Table 2 summarizes.")
               ) -> str:
    return doc(para(run("Results ") + "".join(
                   _ex_link(k % 3 + 1, c) for k, c in enumerate(colours))),
               para(run("See ") + _cite_link() + _cite_link()
                    + _cite_link() + _cite_link() + _cite_link()),
               para(mention),
               *(_ex_caption(n) for n in (1, 2, 3)))


def test_a_rebuilt_exhibit_link_is_set_like_the_papers_other_exhibit_links():
    """Month_of_birth R44 (2026-11-30): Word dropped a paragraph's run
    colour, the rebuilt Table 7 link took the split run's properties and
    rendered in the style's blue among 34 black exhibit links. Citation
    links are another kind and do not vote: five style-blue ones here
    against three black exhibit links."""
    xml, counts = crossrefs.link_more(_house_doc(_BLACK, _BLACK, _BLACK))

    assert counts["Table2"] == 1
    rebuilt = paragraph_holding(xml, "summarizes")
    assert _BLACK in rebuilt, "the new link must be black like the others"
    assert rebuilt.index('<w:rStyle w:val="Hyperlink"/>') < rebuilt.index(
        _BLACK), "w:color follows w:rStyle in the schema"


def test_a_house_of_STYLE_COLOURED_links_takes_an_explicit_colour_OFF():
    """The other direction: the prose run states black, the paper's
    exhibit links state nothing, so the new link must state nothing."""
    black_prose = (f"<w:r><w:rPr>{_BLACK}</w:rPr>"
                   "<w:t>Table 2 summarizes.</w:t></w:r>")

    xml, _ = crossrefs.link_more(_house_doc("", "", "", mention=black_prose))

    rebuilt = paragraph_holding(xml, "summarizes")
    link = rebuilt[rebuilt.index("<w:hyperlink"):
                   rebuilt.index("</w:hyperlink>")]
    assert _BLACK not in link
    assert rebuilt.count(_BLACK) == 1, "the prose after it keeps it"


def test_with_NO_majority_a_rebuilt_link_keeps_the_split_runs_properties():
    red = '<w:color w:val="FF0000"/>'
    src = _house_doc(_BLACK, red, "", _BLACK, red)

    xml, _ = crossrefs.link_more(src)

    rebuilt = paragraph_holding(xml, "summarizes")
    assert "<w:color" not in rebuilt


def test_an_author_link_already_there_keeps_its_bytes():
    """Only NEW links are dressed: the odd red one stays red."""
    red = '<w:color w:val="FF0000"/>'
    src = _house_doc(_BLACK, _BLACK, _BLACK, _BLACK, red)

    xml, _ = crossrefs.link_more(src)

    assert paragraph_holding(xml, "Results") == paragraph_holding(src,
                                                                  "Results")
    assert _BLACK in paragraph_holding(xml, "summarizes")


def test_the_house_colour_reads_FIELD_links_too():
    field = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
             '<w:r><w:instrText xml:space="preserve"> HYPERLINK \\l "Table1" '
             "</w:instrText></w:r>"
             '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
             f"<w:r><w:rPr>{_BLACK}</w:rPr><w:t>Table 1</w:t></w:r>"
             '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    xml = doc(para(field), para(field), para(field + _ex_link(2, "")))

    assert crossrefs.house_link_colour(xml, {"Table1", "Table2"}) == _BLACK


# ------------------ a caption whose separator is followed by a TAB --------

_TABBED = ("<w:p><w:r><w:t>Table 1.</w:t><w:tab/>"
           "<w:t>Means by group</w:t></w:r></w:p>")


def test_a_caption_set_with_a_TAB_after_its_separator_is_a_caption():
    """`Table 1.<tab>Means` is `Table 1.Means` to `visible_text`, where
    a tab is nothing, and `caption_re` wants a space or the end after
    the separator — so the paragraph was no caption at all. `exhibits`
    has read the tab as whitespace since its `text_of`; this reader had
    not, and the two disagreed about which captions a paper has
    (review, 2026-12-20)."""
    xml = doc(_TABBED, para(run("Table 2. Medians")),
              para(run("See Table 1 and then Table 2.")))

    caps = crossrefs.find_captions(xml)

    assert [(c.label, c.number) for c in caps] == [("Table", "1"),
                                                   ("Table", "2")]
    # the text stays the reading every offset is written against
    assert caps[0].text == "Table 1.Means by group"
    assert xml[caps[0].start:caps[0].end] == _TABBED


def test_a_LINE_BREAK_after_the_separator_is_whitespace_too():
    xml = doc("<w:p><w:r><w:t>Figure 3:</w:t><w:br/>"
              "<w:t>Trends</w:t></w:r></w:p>")

    assert [c.name for c in crossrefs.find_captions(xml)] == ["Figure3"]


def test_a_tab_does_not_make_a_caption_of_PROSE():
    """Only the separator's neighbour changed: a paragraph that merely
    holds a tab, or whose label is followed by words, is still prose."""
    xml = doc("<w:p><w:r><w:t>Table 1 shows</w:t><w:tab/>"
              "<w:t>the means.</w:t></w:r></w:p>",
              "<w:p><w:r><w:t>Tablets</w:t><w:tab/><w:t>1.</w:t></w:r></w:p>")

    assert crossrefs.find_captions(xml) == []


def test_link_reaches_a_tabbed_caption_and_keeps_its_tab():
    xml = doc(para(run("As Table 1 shows, means differ.")), _TABBED)

    out, _report = crossrefs.link(xml)

    assert 'w:name="Table1"' in out, out
    assert '<w:t xml:space="preserve">.</w:t><w:tab/>' in out, out
    state = crossrefs.audit(out)
    assert state["linked"] == ["Table1"], state
    assert not any(v for k, v in state.items() if k != "linked"), state
