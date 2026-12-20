"""Properties of two whole-package passes: `comments.annotate` and
`styles.apply_template`.

Both take the parts dict rather than one part's XML, and neither had a
property (2026-12-20). Each oracle is read off the generated package,
never off the function under test.

`annotate` writes balloons on revisions and must do NOTHING else:

* strip the anchors it added and the document is byte for byte the one
  it was given — no run split, no revision moved, no text touched;
* every range opens, closes and has its reference, and every anchor has
  a definition; the side parts grow by exactly the comments added;
* it reports what it wrote, and a second run writes nothing;
* with ``tables=ALL`` and a generic comment, every revision lies inside
  a range.

`apply_template` swaps in a styles part and remaps references:

* every reference is translated from its ORIGINAL id, so a remap cannot
  chain, and `remapped` counts what moved;
* `missing` is exactly what the parts reference and the template does
  not define;
* the text, and every part it does not own, are untouched;
* with no remap a second application changes nothing.
"""
from __future__ import annotations

import re
from collections import Counter

import pytest
from conftest import NS, comment, dele, ins, make_parts, para, run
from lxml import etree

pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from docxkit._xml import visible_text
from docxkit.comments import ALL, COALESCE, GENERIC, annotate
from docxkit.revisions import accept, reject
from docxkit.revisions import spans as revision_spans
from docxkit.styles import apply_template

SETTINGS = settings(max_examples=60, deadline=None,
                    suppress_health_check=[HealthCheck.too_slow])

DOC = "word/document.xml"
COMMENTS = "word/comments.xml"
SIDE_PARTS = {"word/commentsExtended.xml": "<w15:commentEx ",
              "word/commentsIds.xml": "<w16cid:commentId ",
              "word/commentsExtensible.xml": "<w16cex:commentExtensible "}

#: Prose the conftest `run` can take unescaped.
words = st.text(alphabet="abcdefg XYZ", min_size=1, max_size=8)


def parse(blob: bytes) -> None:
    etree.fromstring(blob)


# -------------------------------------------------------------- annotate ---


@st.composite
def revised_body(draw: st.DrawFn) -> str:
    """Paragraphs of plain runs, insertions, deletions, an insertion
    inside a link, an inserted paragraph mark, and a table whose cells
    hold revisions. Revision ids and paraIds unique."""
    ids = iter(range(100, 1000))
    blocks = []
    for b in range(draw(st.integers(1, 4))):
        kind = draw(st.sampled_from(["para", "para", "para", "table",
                                     "mark"]))
        if kind == "mark":
            blocks.append(
                f'<w:p w14:paraId="2222{b:04X}"><w:pPr><w:rPr><w:ins '
                f'w:id="{next(ids)}" w:author="Revision" '
                'w:date="2026-07-29T00:00:00Z"/></w:rPr></w:pPr>'
                f"{run('tail')}</w:p>")
            continue
        if kind == "table":
            cells = []
            for c in range(draw(st.integers(2, 4))):
                inner = draw(st.sampled_from(["run", "ins", "del"]))
                text = draw(words)
                body = (run(text, preserve=True) if inner == "run" else
                        ins(text, rid=next(ids)) if inner == "ins" else
                        dele(text, rid=next(ids)))
                cells.append(f"<w:tc>{para(body, pid=f'3333{b}{c:03X}')}"
                             "</w:tc>")
            half = len(cells) // 2 or 1
            blocks.append(f"<w:tbl><w:tr>{''.join(cells[:half])}</w:tr>"
                          f"<w:tr>{''.join(cells[half:]) or cells[0]}</w:tr>"
                          "</w:tbl>")
            continue
        segs = []
        for _ in range(draw(st.integers(1, 5))):
            piece = draw(st.sampled_from(["run", "ins", "del", "linked"]))
            text = draw(words)
            segs.append(
                run(text, preserve=True) if piece == "run" else
                ins(text, rid=next(ids)) if piece == "ins" else
                dele(text, rid=next(ids)) if piece == "del" else
                f'<w:hyperlink w:anchor="X">{ins(text, rid=next(ids))}'
                "</w:hyperlink>")
        blocks.append(para(*segs, pid=f"1111{b:04X}"))
    return "".join(blocks)


RULES = {0: "R1: tighten", 1: "R2: a referee", 2: None, 3: "R1: tighten"}


def classify(ctx):
    """Two reasons and a gap, decided by the revision's own text."""
    return RULES[len(ctx.text) % 4]


def comment_ids(com: str) -> list[str]:
    return re.findall(r'<w:comment w:id="(\d+)"', com)


def strip_anchors(doc: str, cids: set[str]) -> str:
    """`doc` without the range and reference `annotate` writes for each
    id, each asserted to occur exactly once."""
    for cid in cids:
        for pattern in (rf'<w:commentRangeStart w:id="{cid}"/>',
                        rf'<w:commentRangeEnd w:id="{cid}"/>',
                        r'<w:r><w:rPr><w:rStyle w:val="[^"]*"/></w:rPr>'
                        rf'<w:commentReference w:id="{cid}"/></w:r>'):
            doc, n = re.subn(pattern, "", doc)
            assert n == 1, f"comment {cid}: {n} of {pattern[:40]}"
    return doc


@SETTINGS
@given(body=revised_body(),
       generic=st.sampled_from([GENERIC, None, "fallback"]),
       policy=st.sampled_from([COALESCE, ALL]))
def test_annotate_adds_balloons_and_nothing_else(body, generic, policy):
    parts = make_parts(body, comment_items=(comment(1, "seed"),))
    before = dict(parts)

    added, unmatched = annotate(parts, classify, generic=generic,
                                tables=policy)
    for blob in parts.values():
        if blob.startswith(b"<"):
            parse(blob)

    doc = parts[DOC].decode("utf-8")
    com = parts[COMMENTS].decode("utf-8")
    new = set(comment_ids(com)) - set(comment_ids(
        before[COMMENTS].decode("utf-8")))
    assert added == len(new) == len(comment_ids(com)) - 1
    assert strip_anchors(doc, new) == before[DOC].decode("utf-8")

    starts = re.findall(r'<w:commentRangeStart w:id="(\d+)"', doc)
    ends = re.findall(r'<w:commentRangeEnd w:id="(\d+)"', doc)
    refs = re.findall(r'<w:commentReference w:id="(\d+)"', doc)
    assert sorted(starts) == sorted(ends) == sorted(refs)
    assert set(starts) <= set(comment_ids(com))
    assert len(set(comment_ids(com))) == len(comment_ids(com))
    for name, tag in SIDE_PARTS.items():
        grew = (parts[name].decode("utf-8").count(tag)
                - before[name].decode("utf-8").count(tag))
        assert grew == added, f"{name} grew by {grew} for {added}"

    said = [" ".join(visible_text(m).split()) for m in re.findall(
        r'<w:comment w:id="(?:' + "|".join(new or {"x"}) + r')".*?'
        r"</w:comment>", com, re.DOTALL)]
    assert set(said) <= {r for r in RULES.values() if r} | {generic}
    # the second number counts what NO RULE matched — as balloons when
    # there is a generic text, as bare revisions when there is not
    # (pinned by test_annotate_generic_none_leaves_unmatched_revisions_bare;
    # the docstring's wording is BACKLOG S4 of 2026-12-20)
    if generic is not None:
        assert said.count(generic) == unmatched
    assert unmatched >= 0


@SETTINGS
@given(body=revised_body(),
       generic=st.sampled_from([GENERIC, None]),
       policy=st.sampled_from([COALESCE, ALL]))
def test_annotate_twice_is_annotate_once(body, generic, policy):
    parts = make_parts(body, comment_items=(comment(1, "seed"),))
    _, unmatched = annotate(parts, classify, generic=generic, tables=policy)
    once = dict(parts)
    added, again = annotate(parts, classify, generic=generic, tables=policy)
    assert added == 0
    assert parts == once
    # a generic balloon marks its revision done; a bare one stays bare
    assert again == (0 if generic is not None else unmatched)


@SETTINGS
@given(body=revised_body())
def test_annotate_ALL_puts_every_revision_inside_a_range(body):
    parts = make_parts(body, comment_items=(comment(1, "seed"),))
    annotate(parts, classify, generic=GENERIC, tables=ALL)
    doc = parts[DOC].decode("utf-8")
    opened = {m.group(1): m.start() for m in re.finditer(
        r'<w:commentRangeStart w:id="(\d+)"/>', doc)}
    closed = {m.group(1): m.end() for m in re.finditer(
        r'<w:commentRangeEnd w:id="(\d+)"/>', doc)}
    for s, e in revision_spans(doc):
        assert any(opened[c] <= s and e <= closed[c] for c in opened), \
            f"no range holds {doc[s:e][:80]!r}"


@SETTINGS
@given(body=revised_body())
def test_annotate_never_changes_either_reading(body):
    parts = make_parts(body, comment_items=(comment(1, "seed"),))
    doc = parts[DOC].decode("utf-8")
    annotate(parts, classify, tables=ALL)
    out = parts[DOC].decode("utf-8")
    assert visible_text(accept(out)) == visible_text(accept(doc))
    assert visible_text(reject(out)) == visible_text(reject(doc))


# -------------------------------------------------------- apply_template ---

#: Real ids, Russian Word's `a`/`a0`, and the punctuation ids carry.
IDS = ["Normal", "Heading1", "Caption", "a", "a0", "TOC1", "My-Style",
       "x.y", "Hyperlink", "FootnoteText", "Header"]
JOURNAL = ["JnlBody", "JnlHead"]
#: The parts `apply_template` documents as the ones that refer to styles.
REFERRING = ("word/document.xml", "word/footnotes.xml",
             "word/endnotes.xml", "word/comments.xml")
REF_RE = re.compile(r'<w:(?:pStyle|rStyle|tblStyle) w:val="([^"]+)"')


def styles_part(sids) -> bytes:
    defs = "".join(f'<w:style w:type="paragraph" w:styleId="{s}">'
                   f'<w:name w:val="{s.lower()}"/></w:style>' for s in sids)
    return f"<w:styles {NS}>{defs}</w:styles>".encode()


@st.composite
def styled_paragraph(draw: st.DrawFn) -> str:
    ppr = ""
    if draw(st.booleans()):
        sid = draw(st.sampled_from(IDS))
        ppr = f'<w:pPr><w:pStyle w:val="{sid}"/></w:pPr>'
    runs = ""
    for _ in range(draw(st.integers(1, 3))):
        rstyle = draw(st.sampled_from([None, *IDS]))
        rpr = (f'<w:rPr><w:rStyle w:val="{rstyle}"/></w:rPr>' if rstyle
               else "")
        runs += f"<w:r>{rpr}<w:t>{draw(words)}</w:t></w:r>"
    return f"<w:p>{ppr}{runs}</w:p>"


@st.composite
def styled_package(draw: st.DrawFn) -> dict[str, bytes]:
    paras = draw(st.lists(styled_paragraph(), min_size=1, max_size=4))
    body = "".join(paras)
    if draw(st.booleans()):
        body += (f'<w:tbl><w:tblPr><w:tblStyle w:val="'
                 f'{draw(st.sampled_from(IDS))}"/></w:tblPr><w:tr><w:tc>'
                 f"{draw(styled_paragraph())}</w:tc></w:tr></w:tbl>")
    parts = {
        "[Content_Types].xml": b"<Types/>",
        "word/theme/theme1.xml": b"<a:theme/>",
        DOC: f"<w:document {NS}><w:body>{body}</w:body></w:document>"
        .encode(),
        "word/styles.xml": styles_part(IDS),
    }
    if draw(st.booleans()):
        parts["word/footnotes.xml"] = (
            f'<w:footnotes {NS}><w:footnote w:id="2">'
            f"{draw(styled_paragraph())}</w:footnote></w:footnotes>").encode()
    if draw(st.booleans()):
        parts["word/comments.xml"] = (
            f'<w:comments {NS}><w:comment w:id="0" w:author="A">'
            f"{draw(styled_paragraph())}</w:comment></w:comments>").encode()
    return parts


templates = st.sets(st.sampled_from(IDS + JOURNAL), max_size=8).map(
    lambda sids: {"word/styles.xml": styles_part(sorted(sids))})
remaps = st.dictionaries(st.sampled_from(IDS),
                         st.sampled_from(IDS + JOURNAL), max_size=4)


def references(parts: dict[str, bytes], names) -> dict[str, list[str]]:
    return {n: REF_RE.findall(parts[n].decode("utf-8"))
            for n in names if n in parts}


@SETTINGS
@given(parts=styled_package(), template=templates, remap=remaps)
def test_apply_template_translates_each_reference_from_its_original(
        parts, template, remap):
    before = dict(parts)
    refs = references(before, REFERRING)

    report = apply_template(parts, template, remap=remap)

    assert parts["word/styles.xml"] == template["word/styles.xml"]
    assert references(parts, REFERRING) == {
        n: [remap.get(s, s) for s in ids] for n, ids in refs.items()}
    assert report.remapped == dict(Counter(
        s for ids in refs.values() for s in ids if s in remap))
    for name, blob in before.items():
        if name in REFERRING:
            parse(parts[name])
            assert visible_text(parts[name].decode("utf-8")) == \
                visible_text(blob.decode("utf-8"))
        elif name != "word/styles.xml":
            assert parts[name] == blob, f"{name} is not apply_template's"


@SETTINGS
@given(parts=styled_package(), template=templates, remap=remaps)
def test_apply_template_reports_exactly_the_missing_styles(
        parts, template, remap):
    report = apply_template(parts, template, remap=remap)
    defined = set(re.findall(r'w:styleId="([^"]+)"',
                             template["word/styles.xml"].decode()))
    used = {s for ids in references(parts, REFERRING).values() for s in ids}
    assert report.missing == sorted(used - defined)


@SETTINGS
@given(parts=styled_package(), template=templates, remap=remaps)
def test_apply_template_again_without_a_remap_changes_nothing(
        parts, template, remap):
    apply_template(parts, template, remap=remap)
    once = dict(parts)
    report = apply_template(parts, template)
    assert parts == once
    assert report.remapped == {}


@pytest.mark.xfail(strict=True, reason="BACKLOG S1 2026-12-20: headers "
                   "and footers are neither remapped nor audited")
@SETTINGS
@given(parts=styled_package(), template=templates,
       header_style=st.sampled_from(IDS))
def test_apply_template_remaps_and_audits_a_header_like_the_body(
        parts, template, header_style):
    """A header paragraph carries a style (Word's own: "Header"), and
    the docstring promises the remap reaches "every part that can carry
    one" and that `missing` names every place that will fall back.
    Strict: the fix turns this red, and the marker comes off."""
    parts["word/header1.xml"] = (
        f'<w:hdr {NS}><w:p><w:pPr><w:pStyle w:val="{header_style}"/>'
        "</w:pPr><w:r><w:t>Running head</w:t></w:r></w:p></w:hdr>").encode()
    remap = {header_style: "JnlHead"}
    report = apply_template(parts, template, remap=remap)
    defined = set(re.findall(r'w:styleId="([^"]+)"',
                             template["word/styles.xml"].decode()))
    header = REF_RE.findall(parts["word/header1.xml"].decode("utf-8"))
    assert header == ["JnlHead"]
    assert ("JnlHead" in report.missing) == ("JnlHead" not in defined)
