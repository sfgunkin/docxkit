"""Reading the RENDER, which is the only thing that can see pagination.

Two defects shipped in `Parental_style` because nothing surfaced them —
a numbering restart after the References with unnumbered section
openings, and a blank landscape sheet — and BOTH survived every
text-layer gate in this package, correctly, since neither moves a word.

The PDFs here are BUILT by the tests rather than fixtures on disk: the
analysis needs a render and does not need Word, so making the render is
what keeps the whole layer testable on any machine.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import IO, Any

import pytest
from conftest import PAST_THE_INT_CACHE

from docxkit.pages import (
    Sheet,
    problems,
    read_pdf,
    render_anchors,
    sheets,
)

pymupdf = pytest.importorskip("pymupdf",
                              reason="the render layer needs docxkit[pdf]")

A4 = (595, 842)          # points, portrait
A4_LANDSCAPE = (842, 595)


def _render(tmp_path, pages, name: str = "render.pdf"):
    """`pages` is a list of (size, body, footer) or (size, body, footer,
    header) — the text of one sheet, placed where Word would place it.

    `name`, because two renders in one test with one filename are the
    SAME FILE: the second overwrites the first and both variables point
    at it, so a comparison between them silently compares one render
    with itself."""
    doc = pymupdf.open()
    for size, body, footer, *rest in pages:
        header = rest[0] if rest else None
        page = doc.new_page(width=size[0], height=size[1])
        if body:
            page.insert_text((72, 200), body, fontsize=11)
        if footer is not None:
            # the footer band: Word prints the number inside the margin.
            # `footer` may be (text, x) to say WHERE across the sheet.
            text, x = footer if isinstance(footer, tuple) else (footer,
                                                               size[0] / 2)
            page.insert_text((x, size[1] - 40), text, fontsize=11)
        if header is not None:
            page.insert_text((size[0] / 2, 40), header, fontsize=11)
    out = tmp_path / name
    doc.save(str(out))
    doc.close()
    return out


def test_a_sheet_reports_its_orientation_and_printed_number(tmp_path):
    pdf = _render(tmp_path, [(A4, "Section 1", "12"),
                             (A4_LANDSCAPE, "Table 2 sideways", "13")])
    rows = read_pdf(pdf)

    assert [r.number for r in rows] == [1, 2]
    assert [r.orientation for r in rows] == ["portrait", "landscape"]
    assert [r.printed for r in rows] == [12, 13]
    assert not any(r.blank for r in rows)


def test_a_BLANK_sheet_is_found(tmp_path):
    """Two empty paragraphs that would not fit beside Table 2 — no text,
    no image, nothing to read, and no text-layer check can see it."""
    pdf = _render(tmp_path, [(A4, "Table 2", "8"),
                             (A4_LANDSCAPE, "", None),
                             (A4, "Table 3", "10")])
    rows = read_pdf(pdf)

    assert [r.blank for r in rows] == [False, True, False]
    assert "sheet 2 is BLANK" in problems(rows)


def test_a_sheet_holding_only_a_DRAWING_is_not_blank(tmp_path):
    """A figure page can be vector graphics and nothing else — no text,
    no embedded image. Reading it as BLANK fails `--check` on a paper
    whose figures are fine, and a gate that cries wolf on figures is one
    the next batch turns off."""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.draw_line((72, 200), (400, 500))
    page.draw_rect(pymupdf.Rect(72, 520, 400, 700))
    out = tmp_path / "figure.pdf"
    doc.save(str(out))
    doc.close()

    assert read_pdf(out)[0].blank is False


def test_a_sheet_holding_only_an_IMAGE_is_not_blank(tmp_path):
    """The other way a figure page carries nothing readable: one raster,
    a scanned or pasted exhibit, and not a character of text."""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    page.insert_image(pymupdf.Rect(72, 200, 400, 500), pixmap=pix)
    out = tmp_path / "scan.pdf"
    doc.save(str(out))
    doc.close()

    assert read_pdf(out)[0].blank is False


def test_a_sheet_that_prints_NOTHING_is_reported_but_does_not_fail():
    """A title page legitimately carries no number, and a gate that
    fails on every paper is a gate nobody runs."""
    rows = [Sheet(1, "portrait", None, False),
            Sheet(2, "portrait", 2, False)]
    assert problems(rows) == []
    assert "prints    -" in str(rows[0])


def test_the_numbering_RESTART_is_caught():
    """Parental_style rendered `… 28, -, -, 3, -, 5 …`: a second section
    with pgNumType w:start="1" behind four titlePg openings."""
    rows = [Sheet(28, "portrait", 28, False),
            Sheet(29, "portrait", None, False),
            Sheet(30, "portrait", None, False),
            Sheet(31, "portrait", 3, False)]
    found = problems(rows)
    assert any("RESTARTS on sheet 31: 28 -> 3" in note for note in found)


def test_a_GAP_in_the_printed_sequence_is_caught():
    rows = [Sheet(1, "portrait", 5, False), Sheet(2, "portrait", 7, False)]
    # the whole note: the parenthetical is what tells a reader the gap
    # is unnumbered sheets rather than missing pages
    assert problems(rows) == ["printed numbers JUMP on sheet 2: 5 -> 7 "
                              "(the sheets between print nothing)"]


def test_a_REPEATED_number_is_NOT_a_gap_but_a_restart():
    """`now <= was`, not `<`. Two sheets printing 7 is the same defect as
    going backwards: something addressing page 7 finds whichever the
    reader turns to first."""
    rows = [Sheet(1, "portrait", 7, False), Sheet(2, "portrait", 7, False)]

    assert problems(rows) == ["printed numbering RESTARTS on sheet 2: "
                              "7 -> 7"]


def test_CONSECUTIVE_numbers_are_not_a_jump():
    """`now > was + 1`. Off by one here calls every sound document
    broken, which is the loudest way for a gate to stop being read."""
    assert problems([Sheet(1, "portrait", 3, False),
                     Sheet(2, "portrait", 4, False)]) == []


def test_a_blank_sheet_carries_its_flag_in_the_row():
    assert str(Sheet(4, "portrait", 4, True)).endswith(" BLANK")
    assert not str(Sheet(4, "portrait", 4, False)).endswith(" BLANK")


def test_a_clean_render_has_no_problems():
    rows = [Sheet(i, "portrait", i, False) for i in range(1, 6)]
    assert problems(rows) == []


def test_an_ambiguous_footer_answers_None_rather_than_guessing(tmp_path):
    """A wrong number here would read as a numbering defect that is not
    there — worse than saying nothing."""
    pdf = _render(tmp_path, [(A4, "body", "Chapter 3 page 14")])
    assert read_pdf(pdf)[0].printed is None


def test_the_header_is_read_when_the_footer_carries_no_number(tmp_path):
    """A paper that numbers in the header is not a paper with no numbers.

    The body text is not decoration: the band is 12 % of the height, and
    mutated to `height / band` it is eight times too tall — it would
    still find the header on a sheet with nothing else on it. With a
    number in the body, the honest band reads the header alone and the
    swollen one sees two numbers and answers None.
    """
    pdf = _render(tmp_path, [(A4, "42", None, "7")])

    assert read_pdf(pdf)[0].printed == 7


def test_the_FOOTER_wins_when_a_sheet_numbers_in_BOTH(tmp_path):
    """The bands are tried bottom first, and a running head repeating
    the number is common enough that the order has to be stated: the
    footer is where Word's own page field goes."""
    pdf = _render(tmp_path, [(A4, "Section 1", "12", "7")])

    assert read_pdf(pdf)[0].printed == 12


def test_the_footer_band_is_a_FRACTION_of_the_page_not_a_power_of_it(
        tmp_path):
    """`height * (1 - band)`, and `**` in place of `*` is the survivor
    that reads as arithmetic nobody would write. It is also the one a
    page of numbers exposes: 842 ** 0.88 is about 400, so the "footer"
    becomes the bottom HALF of the sheet, and a results table sitting
    there is read as page numbers.

    Two numbers in the band is ambiguity, which answers None — so the
    defect this produces is not a wrong number but a paper whose sheets
    all report no printed number at all, which reads as a document that
    was never numbered."""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 200), "Table 3. Coefficients", fontsize=11)
    # a table value halfway down: inside a band of half the page, well
    # outside a band of a tenth
    page.insert_text((72, 500), "42", fontsize=11)
    page.insert_text((A4[0] / 2, A4[1] - 40), "12", fontsize=11)
    pdf = tmp_path / "with-a-table.pdf"
    doc.save(str(pdf))
    doc.close()

    assert read_pdf(pdf)[0].printed == 12


def test_a_sheet_with_no_number_in_either_band_reads_as_None(tmp_path):
    """Not 0, and not the physical index — the whole defect class here
    is the printed number and the sheet's position disagreeing."""
    pdf = _render(tmp_path, [(A4, "Title page", None)])

    assert read_pdf(pdf)[0].printed is None


# What the first mutation run (2026-08-17, 24.3 % real survival) left
# alive here that is not worth chasing, recorded so the next reader does
# not re-derive it:
#
# * `sheets()` — 15 survivors, and this note used to say killing them
#   needed a machine with Word. That was wrong, and it stood for two
#   days: `sheets` calls `export_pdf` and `read_pdf`, and a test that
#   substitutes BOTH exercises every line of it without Word ever
#   starting. The tests are at the bottom of this file. What needs Word
#   is `export_pdf` itself, which is one function further down.
# * `problems`: `now > was + 1` -> `now != was + 1` is EQUIVALENT. That
#   branch is an `elif` under `now <= was`, so `now < was + 1` never
#   reaches it and the two conditions differ nowhere.
# * `read_pdf`: `width > height` -> `>=` differs only on an exactly
#   square sheet, which no paper size is.
# * `_printed_number`: the clip rect's LEFT edge, and `found[0]` written
#   as `found[-1]`. The band is the full page width and the branch runs
#   only when the band holds exactly one number, so neither can differ
#   from what is written.

# --- sheets: where the render goes, and what happens to it afterwards ---
#
# `sheets` had 15 survivors, every one of them because no test ever
# called it. The function is four lines and each one is a decision: a
# named PDF is written where the caller asked and KEPT, an unnamed one
# goes to a staging directory that is removed, and the removal is told
# to ignore errors because on Windows a reader that has not released the
# file makes rmtree raise.

def _fake_render(monkeypatch, seen: dict[str, Any]) -> None:
    """Stand in for Word and for the PDF reader, and record both paths."""
    from docxkit import pages as pages_mod
    from docxkit import word as word_mod

    def export_pdf(docx, out_pdf, **kw):
        seen["asked"] = Path(out_pdf)
        Path(out_pdf).write_bytes(b"%PDF-1.4 not really\n")
        return Path(out_pdf)

    def read_pdf(pdf, *, band=0.0):
        seen["read"] = Path(pdf)
        seen["existed"] = Path(pdf).exists()
        seen["band"] = band
        return []

    monkeypatch.setattr(word_mod, "export_pdf", export_pdf)
    monkeypatch.setattr(pages_mod, "read_pdf", read_pdf)


def test_the_staging_sweep_survives_a_render_still_held_open(tmp_path,
                                                             monkeypatch):
    """`ignore_errors=True`. On Windows a file with a handle still on it
    cannot be removed, and the reader is the thing most likely to hold
    one — pymupdf keeps the PDF mapped until the document is closed.
    Without the flag the sweep raises AFTER the answer is in hand, and
    a table the caller already has is lost to the cleanup."""
    seen: dict[str, Any] = {}
    _fake_render(monkeypatch, seen)
    from docxkit import pages as pages_mod
    held: list[IO[bytes]] = []
    inner = pages_mod.read_pdf

    def read_and_hold(pdf, *, band=0.0):
        rows = inner(pdf, band=band)
        held.append(open(pdf, "rb"))     # noqa: SIM115 — held on purpose
        return rows

    monkeypatch.setattr(pages_mod, "read_pdf", read_and_hold)
    try:
        assert sheets(tmp_path / "paper.docx") == []
    finally:
        for handle in held:
            handle.close()
        # the sweep this test defeats on purpose leaves the staging
        # directory behind, and a test that litters TEMP on every run is
        # its own small defect: finish the job the flag declined to do
        shutil.rmtree(Path(seen["read"]).parent, ignore_errors=True)


def test_a_named_pdf_is_written_where_it_was_asked_for_and_KEPT(tmp_path,
                                                                monkeypatch):
    """`keep_pdf is not None` — the branch that exists so a person can
    look at the render the table was read from."""
    seen: dict[str, Any] = {}
    _fake_render(monkeypatch, seen)
    wanted = tmp_path / "look-at-me.pdf"

    assert sheets(tmp_path / "paper.docx", keep_pdf=wanted, band=0.2) == []

    assert seen["asked"] == wanted
    assert seen["read"] == wanted and seen["band"] == 0.2
    assert wanted.exists(), "a kept PDF is the whole point of the argument"


def test_a_FOLDER_given_as_keep_pdf_gets_the_render_named_after_the_document(
        tmp_path, monkeypatch):
    """`pages --keep-pdf <dir>` died with an internal error (exit 70):
    the folder went to Word and to the reader as if it were the PDF
    (Aging_Well R153, 2026-12-01)."""
    seen: dict[str, Any] = {}
    _fake_render(monkeypatch, seen)
    folder = tmp_path / "renders"
    folder.mkdir()

    assert sheets(tmp_path / "paper.docx", keep_pdf=folder) == []

    assert seen["asked"] == folder / "paper.pdf"
    assert (folder / "paper.pdf").exists()


def test_an_unnamed_render_goes_to_a_staging_file_that_is_REMOVED(
        tmp_path, monkeypatch):
    """The other branch: a temporary directory, a file inside it called
    render.pdf, and nothing left behind. `staging / "render.pdf"` is
    eleven of the survivors on its own — every arithmetic spelling of
    the path join raises, and none of them ever ran."""
    seen: dict[str, Any] = {}
    _fake_render(monkeypatch, seen)

    assert sheets(tmp_path / "paper.docx") == []

    staged = seen["read"]
    assert staged.name == "render.pdf"
    assert staged != tmp_path / "render.pdf", "not beside the document"
    assert seen["existed"], "the render is read before it is swept up"
    assert not staged.exists() and not staged.parent.exists()


# `page_texts` — what `fit --render` and `repack` read a render through.
# Every test of those two stubs it, and they live in test_cli.py, which
# is not in this module's mutation harness: its own body ran in no test
# at all. Found by the mutation run of 2026-09-11, twelve survivors.


def test_page_texts_reads_EACH_sheet_of_a_staged_render_and_sweeps_it(
        tmp_path, monkeypatch):
    """The renderer contract `placement` and `repack` expect: one string
    per sheet, in order, from a PDF written to a staging directory that
    is gone afterwards. Three sheets with three different texts, so an
    off-by-one, a reversed walk or a single-page read cannot pass."""
    from docxkit import word as word_mod
    from docxkit.pages import page_texts

    seen: dict[str, Any] = {}
    texts = ("the first sheet", "Table 3 on the second", "and the last")

    def export_pdf(docx, out_pdf, **kw):
        seen.update(docx=Path(docx), pdf=Path(out_pdf))
        doc = pymupdf.open()
        for text in texts:
            doc.new_page(width=A4[0], height=A4[1]).insert_text(
                (72, 200), text, fontsize=11)
        doc.save(str(out_pdf))
        doc.close()
        return Path(out_pdf)

    monkeypatch.setattr(word_mod, "export_pdf", export_pdf)

    got = page_texts(tmp_path / "paper.docx")

    assert [t.strip() for t in got] == list(texts), got
    assert seen["docx"] == tmp_path / "paper.docx"
    assert seen["pdf"].name == "render.pdf"
    assert seen["pdf"].parent != tmp_path, "staged, not beside the document"
    assert not seen["pdf"].parent.exists(), "and the staging swept up"


def test_page_texts_survives_a_render_still_held_open(tmp_path, monkeypatch):
    """`ignore_errors=True`, the flag `sheets` holds for the same reason:
    on Windows a file with a handle on it cannot be removed, and a sweep
    that raised would throw away the texts already read."""
    from docxkit import word as word_mod
    from docxkit.pages import page_texts

    held: list[IO[bytes]] = []
    made: list[Path] = []

    def export_pdf(docx, out_pdf, **kw):
        doc = pymupdf.open()
        doc.new_page(width=A4[0], height=A4[1]).insert_text(
            (72, 200), "held open", fontsize=11)
        doc.save(str(out_pdf))
        doc.close()
        held.append(open(out_pdf, "rb"))    # noqa: SIM115 — held on purpose
        made.append(Path(out_pdf))
        return Path(out_pdf)

    monkeypatch.setattr(word_mod, "export_pdf", export_pdf)
    try:
        got = page_texts(tmp_path / "paper.docx")
        assert [t.strip() for t in got] == ["held open"], got
    finally:
        for handle in held:
            handle.close()
        # finish the sweep this test defeats on purpose
        for pdf in made:
            shutil.rmtree(pdf.parent, ignore_errors=True)

def test_sheets_and_texts_read_ONE_render_and_sweep_it(tmp_path,
                                                        monkeypatch):
    """`--check` asks what each sheet looks like AND where each caption
    landed, and asks it of one render: Word is called once, the band
    reaches the reader, the staging is swept, and a named PDF is kept."""
    from docxkit import pages as pages_mod
    from docxkit import word as word_mod
    from docxkit.pages import sheets_and_texts

    calls: list[Path] = []
    bands: list[float] = []
    texts = ("the first sheet", "Figure 2 on the second", "and the last")
    real_read = pages_mod.read_pdf

    def export_pdf(docx, out_pdf, **kw):
        calls.append(Path(out_pdf))
        doc = pymupdf.open()
        for text in texts:
            doc.new_page(width=A4[0], height=A4[1]).insert_text(
                (72, 200), text, fontsize=11)
        doc.save(str(out_pdf))
        doc.close()
        return Path(out_pdf)

    def read_pdf(pdf, *, band):
        bands.append(band)
        return real_read(pdf, band=band)

    monkeypatch.setattr(word_mod, "export_pdf", export_pdf)
    monkeypatch.setattr(pages_mod, "read_pdf", read_pdf)

    rows, got = sheets_and_texts(tmp_path / "paper.docx", band=0.2)
    kept = tmp_path / "kept.pdf"
    sheets_and_texts(tmp_path / "paper.docx", keep_pdf=kept)

    assert [row.number for row in rows] == [1, 2, 3]
    assert [t.strip() for t in got] == list(texts)
    assert calls[1:] == [kept] and kept.exists()
    assert calls[0].parent != tmp_path and not calls[0].parent.exists()
    assert bands == [0.2, 0.12]


# --- a caption a sheet break parted from its figure ----------------------
#
# BACKLOG S2, Aging_Well R131 (2026-09-12): one sentence too many set the
# last lines of Figure 2's caption on a sheet of their own. That sheet was
# not blank, printed its number and broke no sequence, so every verdict
# above stayed green over it.

_CAPTION_LINES = (
    "Figure 2. The framework as a matrix. Health and economic",
    "security each have one policy area to expand the capability",
    "and one to protect it. The four Rs apply within each area.",
    "The resource margin admits one strategy. Author construction.",
)
_PROSE = ("Prose about something else entirely, running on.",)
_PNG = "media/image1.png"


def _figure_parts(*, below: bool = True,
                  targets: tuple[str | None, ...] = (_PNG,),
                  caption: str = " ".join(_CAPTION_LINES),
                  ) -> dict[str, bytes]:
    """A document of one figure: a paragraph drawing one image per target,
    and the caption below it when `below`. A None target has no
    relationship at all."""
    blips = "".join(f'<a:blip r:embed="rId{7 + k}"/>'
                    for k in range(len(targets)))
    drawing = f"<w:p><w:r><w:drawing>{blips}</w:drawing></w:r></w:p>"
    text = f'<w:p><w:r><w:t xml:space="preserve">{caption}</w:t></w:r></w:p>'
    body = drawing + text if below else text + drawing
    rels = "".join(f'<Relationship Id="rId{7 + k}" Type="image" '
                   f'Target="{target}"/>'
                   for k, target in enumerate(targets) if target)
    return {"word/document.xml":
            f"<w:document><w:body>{body}</w:body></w:document>".encode(),
            "word/_rels/document.xml.rels":
            f"<Relationships>{rels}</Relationships>".encode()}


def _captioned(tmp_path, *sheets: tuple[tuple[str, ...], int]):
    """A render of `sheets`, each (lines, images): `images` placements of
    one picture, the lines set one under another, and the sheet's number in
    its footer. Returns what `caption_problems` reads, rows and texts."""
    from docxkit.pages import read_texts

    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8),
                         0).tobytes("png")
    doc = pymupdf.open()
    for number, (lines, images) in enumerate(sheets, 1):
        page = doc.new_page(width=A4_LANDSCAPE[0], height=A4_LANDSCAPE[1])
        for k in range(images):
            page.insert_image(pymupdf.Rect(72 + 110 * k, 40, 172 + 110 * k,
                                           120), stream=png)
        for n, line in enumerate(lines):
            page.insert_text((72, 170 + 16 * n), line, fontsize=11)
        page.insert_text((A4_LANDSCAPE[0] - 90, A4_LANDSCAPE[1] - 40),
                         str(number), fontsize=11)
    pdf = tmp_path / "captioned.pdf"
    doc.save(str(pdf))
    doc.close()
    return read_pdf(pdf), read_texts(pdf)


_MOVED = ("Figure 2's caption is on sheet 3, which draws no image: its "
          "figure is on another sheet")
_SPLIT = "Figure 2's caption is SPLIT: it opens on sheet 3 and ends on sheet 4"


def test_a_sheet_counts_every_IMAGE_it_places(tmp_path):
    """Placements, not pictures: one picture placed three times is one
    reference and three images on the page."""
    rows, _ = _captioned(tmp_path, (_PROSE, 3), (_PROSE, 0), (_PROSE, 5))

    assert [row.images for row in rows] == [3, 0, 5]


def test_a_caption_WHOLE_on_its_figures_sheet_is_sound(tmp_path):
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0),
                             (_CAPTION_LINES, 1), (_PROSE, 0))

    assert caption_problems(_figure_parts(), rows, texts) == []


def test_a_caption_SPLIT_across_two_sheets_is_found(tmp_path):
    """R131's shape: the figure and three lines, then the last line on a
    sheet of its own. The figure shares the sheet the caption OPENS on, so
    it is one finding and not two."""
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0),
                             (_CAPTION_LINES[:3], 1),
                             (_CAPTION_LINES[3:], 0), (_PROSE, 0))

    assert caption_problems(_figure_parts(), rows, texts) == [_SPLIT]


def test_a_caption_moved_WHOLE_off_its_figure_is_found(tmp_path):
    """What widow control does with one line of room: the figure stays and
    the whole caption goes over, so nothing is split and the caption's
    sheet draws no image."""
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, (_PROSE, 0), ((), 1),
                             (_CAPTION_LINES, 0), (_PROSE, 0), (_PROSE, 0))

    assert caption_problems(_figure_parts(), rows, texts) == [_MOVED]


@pytest.mark.parametrize(("below", "images"), [(True, (1, 0)),
                                               (False, (0, 1))])
def test_a_split_caption_asks_for_its_figure_on_the_sheet_it_SHARES(
        tmp_path, below, images):
    """A figure above its caption shares the sheet the caption opens on,
    and one below it the sheet the caption ends on."""
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0),
                             (_CAPTION_LINES[:3], images[0]),
                             (_CAPTION_LINES[3:], images[1]))

    assert caption_problems(_figure_parts(below=below), rows,
                            texts) == [_SPLIT]


def test_a_caption_ABOVE_its_figure_on_a_sheet_without_it_is_found(tmp_path):
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0),
                             (_CAPTION_LINES, 0), ((), 1))

    assert caption_problems(_figure_parts(below=False), rows,
                            texts) == [_MOVED]


@pytest.mark.parametrize(("targets", "asked"), [
    (("media/image1.emf",), False),     # a metafile renders as paths
    (("media/image1.wmf",), False),
    ((None,), False),                   # no relationship: not judged
    (("media/IMAGE1.PNG",), True),      # the extension in any case
    (("media/image1.emf", "media/image2.jpeg"), True),   # one is enough
    ((None, _PNG), True),               # a missing one skips to the next
    (("media/image1.svg",), False),     # an SVG renders as paths too
    ((_PNG, "media/image2.svg"), False),     # ...and its PNG is a fallback
    ((_PNG, "media/image2.svg", "media/image3.jpeg"), True),  # not this one
    (("media/image2.jpeg", _PNG, "media/image3.svg"), True),  # nor this
    (("media/image1.emf", _PNG, "media/image3.svg"), False),  # the one BEFORE
    (("media/image1.emf", "media/image2.emf", _PNG,           # ...however far
      "media/image4.svg"), False),                            # along it sits
])
def test_only_a_figure_that_draws_a_RASTER_image_is_asked_for_one(
        tmp_path, targets, asked):
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0),
                             (_CAPTION_LINES, 0))

    found = caption_problems(_figure_parts(targets=targets), rows, texts)

    assert found == ([_MOVED] if asked else [])


def test_a_caption_is_probed_with_the_SAME_length_placement_uses():
    """"The probe `placement` reads a table's caption with": the two
    modules find a caption on a sheet by its opening characters, and a
    render one module places a caption on is the render the other judges
    it against. Pinned as the relation the comment states, not as a
    number."""
    from docxkit import pages, placement

    assert pages._PROBE == placement._PROBE


def test_a_LIST_OF_FIGURES_before_the_caption_is_not_the_caption(tmp_path):
    """Found on the LAST sheet carrying its opening words, because a list
    of figures repeats them earlier. Read from the first, the list's sheet
    would be the caption's, and it draws no image."""
    from docxkit.pages import caption_problems

    rows, texts = _captioned(
        tmp_path, (("List of figures", _CAPTION_LINES[0]), 0), (_PROSE, 0),
        (_CAPTION_LINES, 1))

    assert caption_problems(_figure_parts(), rows, texts) == []


@pytest.mark.parametrize("sheets", [
    ((_PROSE, 0), (_PROSE, 0), (_PROSE, 0)),               # on no sheet
    ((_PROSE, 0), (_PROSE, 0), (_CAPTION_LINES[:3], 1)),   # ends past them
    ((_PROSE, 0), (_PROSE, 0),                             # a note mark
     ((_CAPTION_LINES[0] + "1", *_CAPTION_LINES[1:]), 1), (_PROSE, 0)),
])
def test_a_caption_the_render_does_not_show_whole_is_NOT_judged(
        tmp_path, sheets):
    """Silence, not a verdict: a caption found on no sheet, one whose end
    would lie past the last sheet, and one holding a note mark the markup
    keeps no text for, where the words stop agreeing mid-caption."""
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, *sheets)

    assert caption_problems(_figure_parts(), rows, texts) == []


def test_a_caption_is_NAMED_by_its_label_and_number(tmp_path):
    from docxkit.pages import caption_problems

    lines = ("Figure 12: " + _CAPTION_LINES[0].removeprefix("Figure 2. "),
             *_CAPTION_LINES[1:])
    rows, texts = _captioned(tmp_path, (_PROSE, 0), ((), 1), (lines, 0))

    found = caption_problems(_figure_parts(caption=" ".join(lines)), rows,
                             texts)

    assert found == [_MOVED.replace("Figure 2's", "Figure 12's")]


def test_the_sheet_COUNT_is_checked_when_one_is_expected_and_comes_FIRST():
    rows = [Sheet(n, "portrait", n, n == 4) for n in (1, 2, 3, 4, 5)]

    assert problems(rows, expect_sheets=3) == [
        "the render has 5 sheet(s), not the 3 expected", "sheet 4 is BLANK"]
    assert problems(rows, expect_sheets=5) == ["sheet 4 is BLANK"]
    assert problems(rows) == ["sheet 4 is BLANK"]


# --- the eye gate: render the page an anchor falls on -------------------
#
# BACKLOG S4. The one check no gate in the ladder can make — a glyph that
# went the wrong way, an equation that renders wrong, a table that split
# — because all three are correct MARKUP and defects of the page. Moved
# in from DSI's `revision/scripts/render_pages.py`, the last piece of a
# private gate ladder still alive after that paper re-pointed onto the
# shared commands.


def _pdf(tmp_path, *pages_text: str):
    """A real PDF, one page per string."""
    doc = pymupdf.open()
    for text in pages_text:
        page = doc.new_page(width=A4[0], height=A4[1])
        page.insert_text((72, 200), text, fontsize=11)
    out = tmp_path / "render.pdf"
    doc.save(str(out))
    doc.close()
    return out


def test_an_anchor_is_rendered_from_the_page_it_falls_on(tmp_path):
    """The page number is the point: a PNG of the wrong page is worse
    than none, because it looks like an answer."""
    pdf = _pdf(tmp_path, "the opening page", "Table 3 sits here",
               "the closing page")

    made = render_anchors(pdf, ["Table 3 sits here"], dpi=40)

    (png,) = made.values()
    assert png is not None and png.exists()
    assert png.name.endswith("__p2.png"), png.name
    assert png.read_bytes()[:4] == b"\x89PNG"


def test_an_anchor_that_WRAPS_across_a_line_is_still_on_the_page(tmp_path):
    """The extracted text carries a newline at every line end, and a
    phrase of forty characters wraps on a narrow measure — so the
    anchors `revision validate` names by itself, a paragraph's first
    words, were on no page whenever the line broke inside them.
    Whitespace is folded on both sides."""
    pdf = _pdf(tmp_path, "the opening page",
               "Employment by age\nrises sharply after fifty")

    made = render_anchors(pdf, ["Employment by age rises sharply",
                                "Employment  by\nage"], dpi=40)

    assert all(png is not None and png.name.endswith("__p2.png")
               for png in made.values()), made


def test_an_anchor_on_NO_page_is_named_rather_than_raised(tmp_path):
    """Half a render is worth more than none: the caller asked to LOOK
    at several things, and the one that could not be found is named in
    the answer instead of taking the others down with it."""
    pdf = _pdf(tmp_path, "the opening page", "Table 3 sits here")

    made = render_anchors(pdf, ["Table 3 sits here", "Table 9"], dpi=40)

    assert made["Table 3 sits here"] is not None
    assert made["Table 9"] is None
    assert list(made) == ["Table 3 sits here", "Table 9"], "asked order"


def test_the_FIRST_page_carrying_an_anchor_is_the_one_rendered(tmp_path):
    """A running head repeats a phrase on every page. The first one is
    where a reader goes looking, and rendering all of them is a folder
    of PNGs nobody reads."""
    pdf = _pdf(tmp_path, "prose", "Employment by age", "Employment by age")

    (png,) = render_anchors(pdf, ["Employment by age"], dpi=40).values()

    assert png is not None and png.name.endswith("__p2.png")


def test_the_pngs_land_where_the_caller_asked(tmp_path):
    """`out_dir` and `stem` together: a batch renders beside itself,
    under its own name, so two batches in one folder do not overwrite
    each other's pages."""
    pdf = _pdf(tmp_path, "Table 3 sits here")
    where = tmp_path / "pages"

    (png,) = render_anchors(pdf, ["Table 3"], dpi=40, out_dir=where,
                            stem="batch_r2").values()

    assert png is not None
    assert png.parent == where and png.name == "batch_r2__p1.png"


def test_an_empty_anchor_asks_for_nothing(tmp_path):
    """`--render` with a stray empty string is a shell artifact, not a
    request to render every page."""
    pdf = _pdf(tmp_path, "Table 3 sits here")

    assert render_anchors(pdf, ["", " ".strip()], dpi=40) == {}


def test_the_DEFAULT_render_is_150_dpi(tmp_path):
    """`dpi: int = 150`, and every test here passes 40 to keep itself
    quick — so the number a caller actually gets was free.

    150 is the eye gate's working resolution: `revision validate
    --render` exists to be LOOKED at, and a page rendered at 40 dpi
    answers "is there a table here" but not "is this the right table".
    The pixel width is the only place the choice is visible."""
    pdf = _pdf(tmp_path, "Table 3 sits here")

    (default,) = render_anchors(pdf, ["Table 3"]).values()

    assert default is not None

    def png_width(path) -> int:
        # bytes 16-19 of a PNG are the width, big-endian; no image
        # library needed, and none is a dependency of this package
        return int.from_bytes(path.read_bytes()[16:20], "big")

    with pymupdf.open(str(pdf)) as doc:
        points = doc[0].rect.width          # PDF points, 72 to the inch
    assert png_width(default) == round(points / 72 * 150)


def test_the_output_directory_is_created_with_its_PARENTS(tmp_path):
    """`mkdir(parents=True)`. `--render` is given a path a person typed,
    and `revision/build/pages/` under a fresh project has neither
    component: without the parents the run dies on the first anchor with
    a FileNotFoundError instead of writing what it was asked for."""
    pdf = _pdf(tmp_path, "Table 3 sits here")
    deep = tmp_path / "revision" / "build" / "pages"

    (png,) = render_anchors(pdf, ["Table 3"], dpi=40, out_dir=deep).values()

    assert png is not None and png.parent == deep


def test_a_SQUARE_sheet_is_not_landscape(tmp_path):
    """`rect.width > rect.height`, and `>=` calls a square page
    landscape. A square sheet is not exotic in this corpus — a poster
    or a figure page set to 210x210mm — and "landscape" is what
    `problems` uses to explain a blank sheet, so the wrong answer sends
    a person looking for a section break that is not there."""
    pdf = _render(tmp_path, [((500, 500), "A square figure page", "3")])

    (row,) = read_pdf(pdf)

    assert row.orientation == "portrait"


def test_a_number_printed_ABOVE_the_footer_band_is_not_read(tmp_path):
    """`height * (1 - band)` — the footer band is the bottom 12% of the
    sheet, and a number is only the sheet's number if Word printed it
    there (or in the matching band at the top).

    A digit in the BODY — a table cell, a year, a coefficient — is not
    a page number, and a band computed as `1 + band` or `band` alone
    swallows the whole page: every table of figures then reads as a
    numbering defect."""
    pdf = _render(tmp_path, [(A4, "The coefficient is 7", None)])

    (row,) = read_pdf(pdf)

    assert row.printed is None, "a number in the body is not the folio"


def test_a_number_in_the_HEADER_band_is_read(tmp_path):
    """The other band, and the reason there are two: a paper that
    numbers in the header is not a paper with no numbers. `(0, height *
    band)` is that band, and a mutant that collapses it reads every
    header-numbered paper as unnumbered."""
    pdf = _render(tmp_path, [(A4, "Section 1", None, "41")])

    (row,) = read_pdf(pdf)

    assert row.printed == 41


def test_a_JUMP_is_reported_on_page_numbers_ABOVE_the_int_cache(tmp_path):
    """`now > was + 1` — and `is not` in its place is true of every pair
    of ints CPython does not cache, so a document whose folios pass the
    cache reports a jump between every consecutive sheet. The cache ends
    at 256 through 3.14 and at 1024 on 3.15, so the folios start at
    `PAST_THE_INT_CACHE`, measured rather than written down: at 300,
    3.15 let `is not` pass.

    A thesis reaches page 257, and a long appendix carries a document on
    from there — exactly the part of it nobody rereads."""
    p = PAST_THE_INT_CACHE
    rows = [Sheet(number=n, orientation="portrait", printed=printed,
                  blank=False)
            for n, printed in ((1, p), (2, p + 1), (3, p + 5))]

    found = problems(rows)

    assert len(found) == 1, found
    assert "JUMP" in found[0] and f"{p + 1} -> {p + 5}" in found[0]


# --- what is left in pages.py, and why ----------------------------------
#
# `clip = page.rect.__class__(0, top, page.rect.width, bottom)` -> a
# left edge of 1 instead of 0. The clip is a horizontal band across the
# whole sheet and a page number sits in the middle of it; one point of
# margin at the left cannot exclude anything Word prints there. Argued
# rather than tested — a fixture would have to place a digit in the
# first point of the page, which is not a folio.
#
# `elif now > was + 1` -> `!= was + 1`. The branch is only reached when
# `now > was` (the `if` above catches the restart), so "not exactly one
# more" and "more than one more" are the same question there. The
# IDENTITY spelling of it is a real defect and is tested, past the int
# cache (`PAST_THE_INT_CACHE`: 300 was enough through 3.14, not on 3.15).


def test_a_MISSING_pymupdf_names_the_extra_that_installs_it(monkeypatch):
    """The whole render layer is optional — `docxkit[pdf]` — and every
    other module works without it. The one thing a person needs when it
    is absent is the name of the extra, so the ImportError is caught and
    re-raised with it.

    `# pragma: no cover` keeps this branch out of the coverage figure,
    which is right — it cannot run on a machine that HAS PyMuPDF — but
    it does not keep a mutant out of it: the `except ImportError` was
    free until something asked what it says."""
    import builtins

    real_import = builtins.__import__

    def refuse(name, *args, **kw):
        if name == "pymupdf":
            raise ImportError("No module named 'pymupdf'")
        return real_import(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", refuse)
    monkeypatch.delitem(__import__("sys").modules, "pymupdf", raising=False)

    from docxkit.pages import _import_pymupdf

    with pytest.raises(ImportError) as exc:
        _import_pymupdf()

    assert "docxkit[pdf]" in str(exc.value)
    assert "works without it" in str(exc.value)


def test_an_import_that_fails_for_ANOTHER_reason_keeps_its_message(
        monkeypatch):
    """`except ImportError`, not `except Exception`. PyMuPDF ships
    compiled binaries, and on Windows a broken install raises from its
    own module init — an OSError about a DLL, not an ImportError.

    Caught here, that becomes "pip install docxkit[pdf]", which sends a
    person to reinstall a package they already have. The real message is
    the only thing that says which DLL."""
    import builtins

    real_import = builtins.__import__

    def explode(name, *args, **kw):
        if name == "pymupdf":
            raise OSError("[WinError 126] The specified module could not "
                          "be found: libmupdf.dll")
        return real_import(name, *args, **kw)

    monkeypatch.setattr(builtins, "__import__", explode)
    monkeypatch.delitem(__import__("sys").modules, "pymupdf", raising=False)

    from docxkit.pages import _import_pymupdf

    with pytest.raises(OSError) as exc:
        _import_pymupdf()

    assert "libmupdf.dll" in str(exc.value)
    assert "docxkit[pdf]" not in str(exc.value)


# `pages.py` measured 3.3 % (6/180) on 2026-08-20, and all six are
# equivalent:
#
# * `int(found[0])` written `found[-1]`, under `if len(found) == 1`.
# * `elif now > was + 1` written `!=`. The branch above it has already
#   taken `now <= was`, so `now` is at least `was + 1` here and the two
#   readings agree on every integer that reaches the line.
# * the four on the clip rectangle's origin — `(0, height * band)` and
#   `rect(0, top, …)` written with -1 or 1. A negative origin is
#   clipped back to the page by PyMuPDF, and a positive one moves the
#   window one POINT: a page number printed inside the first point of
#   the sheet is not a page number, it is a sheet with no margin.


# --- WHERE the number is printed --------------------------------------
# Being present and being in the right place are two claims, and only
# the first was measured: the band scan read the whole width, so a paper
# numbering bottom-left looked exactly like the house's bottom-right.


def test_a_sheet_says_which_corner_its_number_is_in(tmp_path):
    right = _render(tmp_path, [(A4, "body", ("7", A4[0] - 90))], "r.pdf")
    left = _render(tmp_path, [(A4, "body", ("7", 60))], "l.pdf")
    centre = _render(tmp_path, [(A4, "body", "7")], "c.pdf")

    assert read_pdf(right)[0].corner == "lower right"
    assert read_pdf(left)[0].corner == "lower left"
    assert read_pdf(centre)[0].corner == "lower centre"


def test_the_corner_names_the_BAND_it_was_found_in(tmp_path):
    pdf = _render(tmp_path, [(A4, "body", None, "7")])
    (row,) = read_pdf(pdf)
    assert row.printed == 7
    assert row.corner == "upper centre"


def test_a_number_in_the_WRONG_corner_is_a_problem():
    rows = [Sheet(1, "portrait", 1, False, "lower right"),
            Sheet(2, "portrait", 2, False, "lower left")]
    assert problems(rows) == ["sheet 2 prints its number lower left, "
                              "not lower right"]


def test_the_house_corner_is_the_DEFAULT_so_the_check_runs():
    rows = [Sheet(1, "portrait", 1, False, "lower centre")]
    assert problems(rows)


def test_a_paper_that_numbers_elsewhere_can_turn_the_check_off():
    rows = [Sheet(1, "portrait", 1, False, "lower centre"),
            Sheet(2, "portrait", 2, False, "upper right")]
    assert problems(rows, corner=None) == []


def test_a_sheet_printing_NO_number_is_not_in_the_wrong_corner():
    """A title page carries no number, and a gate that fails on every
    paper is a gate nobody runs."""
    rows = [Sheet(1, "portrait", None, False, None),
            Sheet(2, "portrait", 2, False, "lower right")]
    assert problems(rows) == []


def test_the_row_prints_the_corner_beside_the_number():
    assert "lower right" in str(Sheet(4, "portrait", 4, False, "lower right"))
    assert str(Sheet(4, "portrait", 4, False)).endswith("prints    4")


def test_FOOTNOTES_in_the_band_do_not_hide_the_page_number(tmp_path):
    """The band is not the footer. A paper with footnotes puts them in
    the same 12 % of the sheet, and their text is full of bare numbers —
    the marker opening each note, and the note's own citations. On
    Aging_Well that read as three sheets printing NOTHING and one taking
    a footnote marker for its page number: `… 3, -, 5 …` and a
    "numbering RESTARTS 7 -> 5" about a correctly numbered document.

    Word sets the footer BELOW the footnote separator, so the number is
    the last line on the sheet."""
    doc = pymupdf.open()
    page = doc.new_page(width=A4[0], height=A4[1])
    page.insert_text((72, 200), "Body text.", fontsize=11)
    # a two-line footnote, inside the band, opening with its marker
    page.insert_text((72, A4[1] - 62),
                     "4 The agenda sits within the WHO Decade of Healthy",
                     fontsize=9)
    page.insert_text((72, A4[1] - 50), "Ageing, 2021-2030 (WHO 2020).",
                     fontsize=9)
    page.insert_text((A4[0] - 90, A4[1] - 30), "4", fontsize=11)
    out = tmp_path / "notes.pdf"
    doc.save(str(out))
    doc.close()

    (row,) = read_pdf(out)
    assert row.printed == 4
    assert row.corner == "lower right"


def test_a_RUNNING_HEAD_sharing_the_last_line_is_still_ambiguous(tmp_path):
    """Narrowing to the outermost line must not turn a guess into an
    answer: a footer that reads "Chapter 3 page 14" has two numbers on
    one line and no way to tell which is the page."""
    pdf = _render(tmp_path, [(A4, "body", "Chapter 3 page 14")])
    assert read_pdf(pdf)[0].printed is None



# --- where the thresholds actually decide (mutation round, 2026-08-24) --
#
# 21 of pages.py's 30 real survivors were in `_printed_number`, and they
# are all geometry: the margin BAND, and the thirds that name the
# corner. Nothing moved a number to where those numbers matter, so every
# one of them could be widened, halved or floored and still answer the
# same. These are the cases that separate them.


def _page_with(tmp_path, *placed, name="placed.pdf", size=A4):
    """A sheet with text at exact points: `(x, y, text)` each."""
    doc = pymupdf.open()
    page = doc.new_page(width=size[0], height=size[1])
    for x, y, text in placed:
        page.insert_text((x, y), text, fontsize=11)
    out = tmp_path / name
    doc.save(str(out))
    doc.close()
    return out


def test_a_lone_NUMBER_in_the_BODY_is_not_read_as_the_page_number(tmp_path):
    """What the band is FOR. A table cell holding `42` in the middle of
    the sheet is not a page number, and a band widened to the whole page
    reads it as one — silently, and as a numbering defect that is not
    there. Placed at two-thirds height: outside the real band, inside
    every widened one."""
    pdf = _page_with(tmp_path, (72, 600, "42"))

    (row,) = read_pdf(pdf)

    assert row.printed is None, "a body number is not a printed number"
    assert row.corner is None


def test_the_THIRDS_name_the_corner_from_where_the_number_actually_IS(
        tmp_path):
    """`left` is the first third, `centre` the second. A number at 40%
    of the width is CENTRE and reads as left if the boundary moves to
    half; one at 28% is LEFT and reads as centre if it moves to a
    quarter. Both are ordinary placements — a footer indented by a
    stray tab lands in exactly that range, which is the case the corner
    is read from the word's own box to catch."""
    width = A4[0]
    low = A4[1] - 40

    (left,) = read_pdf(_page_with(tmp_path, (width * 0.28, low, "7"),
                                  name="left.pdf"))
    (centre,) = read_pdf(_page_with(tmp_path, (width * 0.40, low, "7"),
                                    name="centre.pdf"))

    assert left.corner == "lower left", left.corner
    assert centre.corner == "lower centre", centre.corner


def test_an_ambiguous_footer_is_ambiguous_even_when_the_NUMBER_is_first(
        tmp_path):
    """The existing ambiguity case puts the running head first, so a
    check that looked only at the FIRST word still answered None — for
    the wrong reason. With the number first, only counting the words
    gets it right: two things in the footer band means the sheet cannot
    say which is the page number."""
    low = A4[1] - 40
    pdf = _page_with(tmp_path, (72, low, "7"), (300, low, "Introduction"))

    (row,) = read_pdf(pdf)

    assert row.printed is None, "two words in the band is not an answer"



def test_two_words_a_SHADE_apart_are_still_one_footer_line(tmp_path):
    """2.5 pt apart — a page number and a running head set at different
    sizes. They are one line, the footer is ambiguous, and the sheet
    answers None rather than picking the lower word.

    Without the tolerance the two are separate lines, the number is
    alone on the lower one, and a footer that says "Introduction 7"
    reports 7 as the printed number — confidently, and on a sheet whose
    numbering nobody can check by eye."""
    low = A4[1] - 40
    pdf = _page_with(tmp_path, (72, low, "7"),
                     (300, low - 2.5, "Introduction"))

    (row,) = read_pdf(pdf)

    assert row.printed is None, "one line, two words, no answer"


def test_two_words_FAR_apart_are_two_lines_and_the_lower_one_answers(
        tmp_path):
    """3.5 pt apart — a footnote sitting above the footer, which is the
    case `_outermost_line` exists for: on Aging_Well the notes' text put
    bare numbers in the same band and three sheets read as printing
    nothing. The lower line is the footer, and it answers alone."""
    low = A4[1] - 40
    pdf = _page_with(tmp_path, (72, low, "7"),
                     (300, low - 3.5, "see note"), name="apart.pdf")

    (row,) = read_pdf(pdf)

    assert row.printed == 7, "the footer is the LAST line on the sheet"


# --- the survivors of 2026-09-14 ------------------------------------------
#
# The sweep of `pages.py` left 48 real survivors. Every caption above
# opens on sheet 3, index 2 counted from 0, where `+ 1` and `| 1` agree;
# every figure document holds one figure; every expected count was larger
# than the render; and no render ran past 256 sheets.


def test_a_sheet_built_WITHOUT_an_image_count_draws_none(tmp_path):
    """`images` defaults to 0, and a Sheet built by hand, as this file
    builds them for `problems`, is a sheet that draws no image. A raster
    caption on it has lost its figure."""
    from docxkit.pages import caption_problems

    _, texts = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0),
                          (_CAPTION_LINES, 1))
    rows = [Sheet(n, "landscape", n, False) for n in (1, 2, 3)]

    assert caption_problems(_figure_parts(), rows, texts) == [_MOVED]


@pytest.mark.parametrize(("sheets", "found"), [
    (((_PROSE, 0),) * 3 + ((_CAPTION_LINES[:3], 1),
                           (_CAPTION_LINES[3:], 0)),
     "Figure 2's caption is SPLIT: it opens on sheet 4 and ends on sheet 5"),
    (((_PROSE, 0),) * 2 + (((), 1), (_CAPTION_LINES, 0)),
     "Figure 2's caption is on sheet 4, which draws no image: its figure is "
     "on another sheet"),
], ids=["split from sheet 4", "moved to sheet 4"])
def test_a_caption_on_an_ODD_sheet_index_is_named_and_followed(
        tmp_path, sheets, found):
    """Sheet 4 is index 3 counted from 0, odd, where `first + 1` and
    `first | 1` part company. Every caption above opened on sheet 3, so
    the sheet a finding names, and the sheet a split caption is followed
    onto, could have been either."""
    from docxkit.pages import caption_problems

    rows, texts = _captioned(tmp_path, *sheets)

    assert caption_problems(_figure_parts(), rows, texts) == [found]


def test_a_caption_on_the_LAST_of_many_sheets_is_not_followed_past_it():
    """Whether a sheet follows the caption's is a comparison of two ints,
    and past the int cache — 256 through 3.14, 1024 on 3.15 — CPython
    builds a new object for each, so two equal counts compared by
    identity differ and the walk reads a sheet after the last. The texts
    stand in for a render of `PAST_THE_INT_CACHE` sheets, which is all
    `_placed_captions` reads of one; three hundred stopped being enough
    on 3.15."""
    from docxkit.pages import _placed_captions

    n = PAST_THE_INT_CACHE
    texts = [_PROSE[0]] * (n - 1) + [" ".join(_CAPTION_LINES)]
    parts = _figure_parts()

    placed = _placed_captions(
        parts["word/document.xml"].decode("utf-8"),
        parts["word/_rels/document.xml.rels"].decode("utf-8"), texts)

    assert placed == [("Figure 2", n - 1, n - 1, True)]


@pytest.mark.parametrize("past", [0, 1])
def test_rows_SHORTER_than_the_texts_are_not_read_past_their_end(tmp_path,
                                                                  past):
    """`rows` and `texts` are two readings of one render, and a caller can
    hand over two renders by mistake. A caption placed at or past the last
    row is not asked for its image rather than raising IndexError; a
    render of the wrong length is `problems`' count check to report."""
    from docxkit.pages import caption_problems

    rows, _ = _captioned(tmp_path, (_PROSE, 0), (_PROSE, 0), (_PROSE, 0))
    texts = [_PROSE[0]] * (3 + past) + [" ".join(_CAPTION_LINES)]

    assert caption_problems(_figure_parts(), rows, texts) == []


def test_a_figure_the_render_does_NOT_show_does_not_end_the_walk(tmp_path):
    """A caption the render does not show is skipped, and a document holds
    more than one figure, so the figure after it is still followed. Every
    document above held a single figure."""
    from docxkit.pages import caption_problems

    hidden = _figure_parts(caption="Figure 1. A figure the render leaves out.")
    shown = _figure_parts()
    body = "<w:document><w:body>"
    doc = (hidden["word/document.xml"].decode("utf-8")
           .removesuffix("</w:body></w:document>")
           + shown["word/document.xml"].decode("utf-8").removeprefix(body))
    parts = {"word/document.xml": doc.encode("utf-8"),
             "word/_rels/document.xml.rels":
             shown["word/_rels/document.xml.rels"]}
    rows, texts = _captioned(tmp_path, (_PROSE, 0), ((), 1),
                             (_CAPTION_LINES, 0))

    assert caption_problems(parts, rows, texts) == [_MOVED]


def test_a_render_SHORTER_than_expected_is_reported_too():
    """The count case above has more sheets than expected. A render that
    lost sheets is the same defect the other way round."""
    rows = [Sheet(n, "portrait", n, False) for n in (1, 2, 3, 4, 5)]

    assert problems(rows, expect_sheets=7) == [
        "the render has 5 sheet(s), not the 7 expected"]


def test_a_render_PAST_the_int_cache_that_MATCHES_the_count_is_not_reported():
    """Past the int cache — 256 through 3.14, 1024 on 3.15, hence
    `PAST_THE_INT_CACHE` sheets — CPython builds a new object for each
    int, so a count compared by identity with an equal expected count
    reads as the wrong length."""
    n = PAST_THE_INT_CACHE
    rows = [Sheet(k, "portrait", k, False) for k in range(1, n + 1)]

    assert problems(rows, expect_sheets=n) == []
