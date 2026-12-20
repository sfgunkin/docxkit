"""Properties of the run-aware editors, revisions and renumbering.

`test_properties.py` asks its three invariants of the mutators that
rewrite a whole document. The editors the papers call most —
`replace_in_para`, `insert_in_para`, `replace_with_runs`, `italicize` —
and `revisions.accept`/`reject` and `renumber.shift` had no property at
all (2026-12-20). Each one here states its oracle from the GENERATED
structure, never from the function under test:

* an edit makes the paragraph's editable text exactly the string edit;
* every link keeps its anchor and its label, and no label is left empty;
* every footnote reference survives, at the offset the edit implies;
* every bookmark start and end survives;
* accept and reject give the final and the original reading, leave no
  revision markup, and are idempotent;
* a shift up and back down is the identity, byte for byte.

A refusal is an `AnchorError` — the documented contract — and passes.
Any other exception fails the property.

Paragraphs are built from the pieces Word writes around prose: text
fragmented across runs of different looks, element-form links, bookmark
pairs, footnote references, proofErr marks and empty runs. Run at 3000
examples each when written, the editors held; the structure oracle found
the open label-less-shell defect (`allow_hyperlink=True` emptying a
link's whole label, BACKLOG S4 of 2026-12-20) blind, in 1.4 s.
"""
from __future__ import annotations

import re

import pytest
from conftest import NS
from lxml import etree

pytest.importorskip("hypothesis")
from hypothesis import HealthCheck, assume, event, given, settings
from hypothesis import strategies as st

from docxkit._xml import editable_text, escape, visible_text
from docxkit.edit import (
    insert_in_para,
    italicize,
    replace_in_para,
    replace_with_runs,
)
from docxkit.errors import AnchorError
from docxkit.renumber import shift
from docxkit.revisions import accept, reject

SETTINGS = settings(max_examples=60, deadline=None,
                    suppress_health_check=[HealthCheck.too_slow,
                                           HealthCheck.filter_too_much])

#: `test_properties.GLYPHS` plus what escaping and stripping get wrong:
#: `<` and `>`, and U+00A0, which `str.strip` eats and XML keeps.
ALPHA = "abcXY .,()'’“”–&<>%019\u00a0"
text = st.text(alphabet=ALPHA, min_size=1, max_size=12)

ITALIC = "<w:rPr><w:i/></w:rPr>"
BOLD = "<w:rPr><w:b/></w:rPr>"
NARROW = ('<w:rPr><w:rFonts w:ascii="Arial Narrow"/><w:sz w:val="20"/>'
          "</w:rPr>")
SUBSCRIPT = '<w:rPr><w:i/><w:vertAlign w:val="subscript"/></w:rPr>'
LINK_LOOK = '<w:rPr><w:rStyle w:val="Hyperlink"/></w:rPr>'
PPRS = ["", '<w:pPr><w:pStyle w:val="BodyText"/></w:pPr>',
        '<w:pPr><w:jc w:val="both"/><w:rPr><w:i/></w:rPr></w:pPr>']

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

Segment = tuple[str, str, str]


def t_element(s: str) -> str:
    space = ' xml:space="preserve"' if s != s.strip(" ") else ""
    return f"<w:t{space}>{escape(s)}</w:t>"


def run(s: str, rpr: str = "") -> str:
    return f"<w:r>{rpr}{t_element(s)}</w:r>"


@st.composite
def segments(draw: st.DrawFn) -> list[Segment]:
    """(kind, text, detail) per piece, ids unique within the paragraph."""
    out: list[Segment] = []
    for k in range(draw(st.integers(min_value=1, max_value=7))):
        kind = draw(st.sampled_from(["run", "run", "run", "link",
                                     "bookmark", "note", "proof", "empty"]))
        if kind == "run":
            look = draw(st.sampled_from(["", ITALIC, BOLD, NARROW]))
            out.append((kind, draw(text), look))
        elif kind in ("link", "bookmark"):
            out.append((kind, draw(text), str(10 + k)))
        elif kind == "proof":
            out.append((kind, "", draw(st.sampled_from(
                ["spellStart", "spellEnd", "gramStart", "gramEnd"]))))
        else:
            out.append((kind, "", str(10 + k)))
    return out


def piece(kind: str, s: str, detail: str) -> str:
    if kind == "run":
        return run(s, detail)
    if kind == "link":
        return (f'<w:hyperlink w:anchor="L{detail}">{run(s, LINK_LOOK)}'
                "</w:hyperlink>")
    if kind == "bookmark":
        return (f'<w:bookmarkStart w:id="{detail}" w:name="bm{detail}"/>'
                f'{run(s)}<w:bookmarkEnd w:id="{detail}"/>')
    if kind == "note":
        return ('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
                f'<w:footnoteReference w:id="{detail}"/></w:r>')
    if kind == "proof":
        return f'<w:proofErr w:type="{detail}"/>'
    return f"<w:r>{ITALIC}</w:r>"


def paragraph(segs: list[Segment], ppr: str = "") -> str:
    return f"<w:p>{ppr}{''.join(piece(*s) for s in segs)}</w:p>"


def document(body: str) -> str:
    return f"<w:document {NS}><w:body>{body}</w:body></w:document>"


def parse(para: str) -> etree._Element:
    return etree.fromstring(document(para).encode("utf-8"))


class Anatomy:
    """Where a paragraph's furniture sits, in editable-text offsets."""

    def __init__(self, para: str) -> None:
        self.notes: list[tuple[str, int]] = []
        self.links: list[tuple[str, int, int]] = []
        self.marks: list[tuple[str, str]] = []
        self._pos = 0
        found = parse(para).find(f".//{W}p")
        assert found is not None
        self._walk(found)

    def _walk(self, el: etree._Element) -> None:
        # a comment's tag is a function, whatever lxml-stubs says
        for child in (c for c in el if isinstance(c.tag, str)):
            tag = etree.QName(child).localname
            if tag == "hyperlink":
                start = self._pos
                self._walk(child)
                self.links.append((child.get(f"{W}anchor") or "",
                                   start, self._pos))
            elif tag == "r":
                self._run(child)
            elif tag in ("bookmarkStart", "bookmarkEnd"):
                self.marks.append((tag, child.get(f"{W}id") or ""))
            elif tag != "pPr":
                self._walk(child)

    def _run(self, r: etree._Element) -> None:
        for g in r:
            tag = etree.QName(g).localname
            if tag == "t":
                self._pos += len(g.text or "")
            elif tag == "footnoteReference":
                self.notes.append((g.get(f"{W}id") or "", self._pos))

    def labels(self, para: str) -> list[tuple[str, str]]:
        et = editable_text(para)
        return [(a, et[s:e]) for a, s, e in self.links]


def furniture_holds(before: str, after: str, i: int, j: int,
                    new_len: int) -> None:
    """Links, notes and bookmarks after an edit of [i, j) to `new_len`."""
    was, now = Anatomy(before), Anatomy(after)
    assert was.labels(before) == now.labels(after), "a link's label moved"
    assert all(label for _, label in now.labels(after)), \
        "a link was left with no label"
    assert [n for n, _ in was.notes] == [n for n, _ in now.notes], \
        "a footnote reference was lost or reordered"
    delta = new_len - (j - i)
    for (nid, old), (_, new) in zip(was.notes, now.notes, strict=True):
        assert not i < old < j, f"note {nid} inside {i}:{j} and not refused"
        assert new == (old if old <= i else old + delta), \
            f"note {nid} moved from {old} to {new} for an edit of {i}:{j}"
    assert sorted(was.marks) == sorted(now.marks), "a bookmark was lost"


def a_unique_span(segs: list[Segment], ppr: str,
                  data: st.DataObject) -> tuple[str, str, int, int]:
    para = paragraph(segs, ppr)
    et = editable_text(para)
    assume(et)
    i = data.draw(st.integers(0, len(et) - 1), label="i")
    j = data.draw(st.integers(i + 1, len(et)), label="j")
    assume(et.count(et[i:j]) == 1)
    return para, et, i, j


# --------------------------------------------------------------- editors ---


@SETTINGS
@given(segs=segments(), ppr=st.sampled_from(PPRS), data=st.data())
def test_replace_in_para_is_the_string_edit(segs, ppr, data):
    para, et, i, j = a_unique_span(segs, ppr, data)
    new = data.draw(st.text(alphabet=ALPHA, max_size=8), label="new")
    try:
        out = replace_in_para(para, et[i:j], new)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    parse(out)
    assert editable_text(out) == et[:i] + new + et[j:]
    furniture_holds(para, out, i, j, len(new))


@SETTINGS
@given(segs=segments(), ppr=st.sampled_from(PPRS), data=st.data())
def test_insert_in_para_is_the_string_splice(segs, ppr, data):
    para = paragraph(segs, ppr)
    et = editable_text(para)
    at = data.draw(st.integers(0, len(et)), label="at")
    # content opening on "<" is XML by contract; plain text is the case
    content = data.draw(st.text(alphabet=ALPHA.replace("<", ""),
                                min_size=1, max_size=8), label="content")
    try:
        out = insert_in_para(para, at, content)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    parse(out)
    assert editable_text(out) == et[:at] + content + et[at:]
    furniture_holds(para, out, at, at, len(content))


@SETTINGS
@given(segs=segments(), ppr=st.sampled_from(PPRS), data=st.data())
def test_replace_with_runs_is_the_string_edit(segs, ppr, data):
    para, et, i, j = a_unique_span(segs, ppr, data)
    new_runs = data.draw(st.lists(
        st.tuples(text, st.sampled_from([None, "", ITALIC, SUBSCRIPT])),
        min_size=1, max_size=3), label="new_runs")
    new = "".join(t for t, _ in new_runs)
    try:
        out = replace_with_runs(para, et[i:j], new_runs)
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    parse(out)
    assert editable_text(out) == et[:i] + new + et[j:]
    furniture_holds(para, out, i, j, len(new))


@SETTINGS
@given(segs=segments(), ppr=st.sampled_from(PPRS), data=st.data())
def test_italicize_never_changes_the_text(segs, ppr, data):
    para, et, i, j = a_unique_span(segs, ppr, data)
    try:
        out = italicize(para, et[i:j])
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    parse(out)
    assert editable_text(out) == et
    furniture_holds(para, out, 0, 0, 0)


@SETTINGS
@given(segs=segments(), data=st.data())
def test_replace_then_replace_back_restores_the_text(segs, data):
    para, et, i, j = a_unique_span(segs, "", data)
    new = data.draw(text, label="new")
    try:
        once = replace_in_para(para, et[i:j], new)
        assume(editable_text(once).count(new) == 1)
        back = replace_in_para(once, new, et[i:j])
    except AnchorError as exc:
        event(f"refused: {str(exc)[:40]}")
        return
    assert editable_text(back) == et


# ------------------------------------------------------------- revisions ---

STAMP = 'w:author="A" w:date="2026-01-01T00:00:00Z"'


@st.composite
def tracked_paragraph(draw: st.DrawFn) -> tuple[str, str, str]:
    """(xml, final reading, original reading)."""
    parts, final, original = [], [], []
    for k in range(draw(st.integers(1, 6))):
        kind = draw(st.sampled_from(["run", "ins", "del", "format",
                                     "linked_ins", "ins_then_del"]))
        s = draw(text)
        deleted = (f'<w:del w:id="{600 + k}" {STAMP}><w:r><w:delText '
                   f'xml:space="preserve">{escape(s)}</w:delText></w:r>'
                   "</w:del>")
        if kind == "run":
            parts.append(run(s))
        elif kind == "ins":
            parts.append(f'<w:ins w:id="{500 + k}" {STAMP}>{run(s)}</w:ins>')
        elif kind == "del":
            parts.append(deleted)
        elif kind == "format":
            parts.append(f'<w:r><w:rPr><w:b/><w:rPrChange w:id="{500 + k}" '
                         f"{STAMP}><w:rPr/></w:rPrChange></w:rPr>"
                         f"{t_element(s)}</w:r>")
        elif kind == "linked_ins":
            parts.append(f'<w:hyperlink w:anchor="X"><w:ins w:id="{500 + k}"'
                         f" {STAMP}>{run(s, LINK_LOOK)}</w:ins></w:hyperlink>")
        else:   # inserted, then deleted again: in neither reading
            parts.append(f'<w:ins w:id="{500 + k}" {STAMP}>{deleted}</w:ins>')
        if kind in ("run", "ins", "format", "linked_ins"):
            final.append(s)
        if kind in ("run", "del", "format"):
            original.append(s)
    return (f"<w:p>{''.join(parts)}</w:p>", "".join(final),
            "".join(original))


@SETTINGS
@given(paras=st.lists(tracked_paragraph(), min_size=1, max_size=4))
def test_accept_and_reject_give_the_two_readings(paras):
    xml = document("".join(p for p, _, _ in paras))
    accepted, rejected = accept(xml), reject(xml)

    assert visible_text(accepted) == "".join(f for _, f, _ in paras)
    assert visible_text(rejected) == "".join(o for _, _, o in paras)
    for out in (accepted, rejected):
        etree.fromstring(out.encode("utf-8"))
        assert not re.search(r"<w:(ins|del|delText|rPrChange)\b", out), out
    assert accept(accepted) == accepted
    assert reject(rejected) == rejected


# -------------------------------------------------------------- renumber ---


@st.composite
def numbered_document(draw: st.DrawFn) -> str:
    """Captions with bookmarks, and mentions plain, linked and split
    across runs ("Tab" + "le 3"), in any order."""
    nums = sorted(draw(st.sets(st.integers(1, 6), min_size=1, max_size=5)))
    blocks = [f'<w:p><w:bookmarkStart w:id="{k}" w:name="Table{k}"/>'
              f"<w:r><w:t>Table {k}. Caption {k}</w:t></w:r>"
              f'<w:bookmarkEnd w:id="{k}"/></w:p>' for k in nums]
    forms = {
        "plain": '<w:p><w:r><w:t xml:space="preserve">see Table {k} below'
                 "</w:t></w:r></w:p>",
        "linked": '<w:p><w:r><w:t xml:space="preserve">As </w:t></w:r>'
                  '<w:hyperlink w:anchor="Table{k}"><w:r><w:t>Table {k}'
                  '</w:t></w:r></w:hyperlink><w:r><w:t xml:space="preserve">'
                  " shows.</w:t></w:r></w:p>",
        "split": '<w:p><w:r><w:t xml:space="preserve">in Tab</w:t></w:r>'
                 '<w:r><w:t xml:space="preserve">le {k}</w:t></w:r></w:p>',
    }
    for _ in range(draw(st.integers(0, 4))):
        form = forms[draw(st.sampled_from(sorted(forms)))]
        blocks.append(form.format(k=draw(st.sampled_from(nums))))
    return document("".join(draw(st.permutations(blocks))))


@SETTINGS
@given(xml=numbered_document(), frm=st.integers(1, 7))
def test_shift_up_then_down_is_the_identity(xml, frm):
    up, _ = shift(xml, "Table", frm=frm, by=1)
    etree.fromstring(up.encode("utf-8"))
    down, _ = shift(up, "Table", frm=frm + 1, by=-1)
    assert down == xml


#: A mention's number, in any of the three spellings the generator writes.
_NUMBER = re.compile(r"(Tab(?:</w:t></w:r><w:r><w:t[^>]*>)?le )(\d+)")


@SETTINGS
@given(xml=numbered_document(), frm=st.integers(1, 7))
def test_shift_moves_every_number_at_or_above_frm(xml, frm):
    up, _ = shift(xml, "Table", frm=frm, by=1)

    def moved(m: re.Match[str]) -> str:
        n = int(m.group(2))
        return m.group(1) + str(n + 1 if n >= frm else n)

    assert visible_text(up) == visible_text(_NUMBER.sub(moved, xml))


# ------------------------------------------------- the oracle can fail ---
#
# A property passes when the editors hold OR when its oracle sees
# nothing. Each break below is one an editor has really shipped, written
# out by hand, so the check is shown to fail without waiting for a
# defect to supply the counter-example.

_BEFORE = paragraph([("run", "As ", ""), ("link", "Table 1", "1"),
                     ("run", " shows", ""), ("note", "", "7"),
                     ("bookmark", " here.", "3")])


def test_the_oracle_sees_a_link_left_with_no_label():
    """BACKLOG S4's shape: the anchor resolves, the words read right."""
    after = _BEFORE.replace("Table 1", "")
    with pytest.raises(AssertionError, match="label"):
        furniture_holds(_BEFORE, after, 3, 10, 0)


def test_the_oracle_sees_a_footnote_marker_that_moved():
    """LI7's shape (`replace_in_para`'s docstring): text after the
    marker written ahead of it, so the marker lands later."""
    after = _BEFORE.replace("> shows<", "><").replace(
        "> here.<", "> shows here.<")
    assert editable_text(after) == editable_text(_BEFORE)
    with pytest.raises(AssertionError, match="note 7 moved"):
        furniture_holds(_BEFORE, after, 0, 0, 0)


def test_the_oracle_sees_a_lost_bookmark():
    after = re.sub(r"<w:bookmarkEnd [^>]*/>", "", _BEFORE)
    with pytest.raises(AssertionError, match="bookmark"):
        furniture_holds(_BEFORE, after, 0, 0, 0)
