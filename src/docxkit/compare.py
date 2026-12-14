#!/usr/bin/env python
r"""Authoritative multi-layer diff between two .docx files.

Built for the `integrate-edits` workflow: compare a freshly *built*
document (from the generation script / source) against the *user-edited*
document and surface EVERY change across every layer, so none is lost.

It compares two .docx files directly (not a docx-vs-script), so it is
architecture-agnostic: it works whether the doc is produced by a
python-docx script (mkp/omath helpers) or a raw-`document.xml` transform
(e.g. AFI's build_v10 + v9_prose_edits.json + an OMML generator).

Parts compared
  Every part a reader sees: document.xml, footnotes, endnotes, and each
  header and footer — paired part by part, so a header paragraph is never
  matched against a body one. Comments are read too, but reported for
  review rather than gated. Cached PAGE/DATE field results are masked
  first: Word stores whatever page an instance last rendered on, and two
  copies of one document disagree (see VOLATILE_FIELDS).

Layers reported
  STRUCTURE  paragraph insert / delete / MOVE (a delete whose text reappears
             as an insert elsewhere), and a whole TEXT part added or removed
  MEDIA      a figure or embedded object added, removed, or changed — by
             name and content digest. The STRUCTURE layer claimed this
             ground and never covered it: until 2026-08-24 a figure
             swapped for a different chart reported as no change at all
  TEXT       word-level diff of EVERY paragraph in each replace block
             (never truncated — the para 9-11 class of misses)
  GLYPH      text diffs that vanish under minus/asterisk/quote normalization
             are split out as likely Word artifacts (U+2212->-, ∗->*, curly
             quotes) — usually NOT user edits; keep the generator's glyph
  FORMULA    per-equation OMML: token stream AND structural skeleton
             (sSub/sSup/nary/f/d/rad/...). Catches the omath_display blind
             spot and structure-only rewrites
  FORMULA TYPOGRAPHY
             an equation that says the same thing and is SET differently:
             upright against math-italic, bold, script, size. Nothing else
             sees this — FORMULA compares tokens and structure, FORMAT
             walks <w:t> runs and an equation has none
  FORMAT     character-level run formatting (italic/bold/super/sub/strike/
             smallCaps) on text-matched paragraphs, ignoring Hyperlink styling
  PARAGRAPH  indent, spacing, alignment, keep-with-next — resolved through
             the style cascade. Nothing read w:pPr until 2026-08-31, so a
             reference list that lost its hanging indent passed
             --expect-clean in silence. A picture paragraph has no text
             to match on, and pairs by its caption (since 2026-12-02)
  INTEGRITY  bookmark start/end balance, dangling hyperlink anchors, cite_/ref_
             pairing, and citation/footnote fields STRIPPED by Word's edit
             (a paragraph that had a field in A but is plain text in B)
  FURNITURE  what each section's odd, even and first pages print in their
             header and footer — which part, and whether even pages or
             titlePg are on. TEXT diffs the parts; this says which part a
             page prints. Reported, not gated (added 2026-11-28)
  SECTIONS   each section's page size, orientation, margins, start,
             numbering and different-first-page switch, attribute by
             attribute. Gated (added 2026-12-14, after AFI r14's last
             section lost its titlePg with every gated layer clean)

Usage
  docxkit compare BUILT.docx USER_EDITED.docx
  docxkit compare BUILT.docx USER_EDITED.docx --json report.json
  docxkit compare BUILT.docx USER_EDITED.docx --expect-clean
        # exit 1 if any non-glyph difference remains (use to gate the
        # rebuild->verify loop: after integration this MUST pass)

Every entry says where it happened: which part, and which cell of which
table ("table 3 r2c1"), because a results table has hundreds of cells
that all read like `0.312`.

Conventions: A = first file = the BUILT/baseline doc; B = second = USER-edited.

This module is the FACADE. The work is in three layers behind it, and
they may only be imported downwards: `_compare_read` (a package to
paragraphs) knows nothing of differences, `_compare_diff` (paragraphs to
a report) knows nothing of files or printing, `_compare_render` (a report
to a page and an exit code) knows nothing of XML. `tests/test_compare.py`
asserts that layering stays acyclic, because a layering nobody checks is
a layering that will not hold.
"""
from __future__ import annotations

import argparse
import re
import sys
from collections import Counter

from ._compare_diff import BUCKETS as BUCKETS
from ._compare_diff import GATED as GATED
from ._compare_diff import FormulaChange as FormulaChange
from ._compare_diff import Report as Report
from ._compare_diff import bookmark_names as bookmark_names
from ._compare_diff import compare_comments as compare_comments
from ._compare_diff import compare_figures as compare_figures
from ._compare_diff import compare_furniture as compare_furniture
from ._compare_diff import compare_media as compare_media
from ._compare_diff import compare_paras as compare_paras
from ._compare_diff import compare_sections as compare_sections
from ._compare_diff import edge_diff as edge_diff
from ._compare_diff import fmt_diff as fmt_diff
from ._compare_diff import fmt_diff_edited as fmt_diff_edited
from ._compare_diff import formula_diff as formula_diff
from ._compare_diff import hyperlink_labels as hyperlink_labels
from ._compare_diff import integrity as integrity
from ._compare_diff import label_moves as label_moves
from ._compare_diff import media_pairs as media_pairs
from ._compare_diff import renamed_media as renamed_media
from ._compare_diff import stripped_block as stripped_block
from ._compare_diff import stripped_fields as stripped_fields
from ._compare_diff import word_diff as word_diff
from ._compare_read import COMMENTS_PART as COMMENTS_PART
from ._compare_read import MEDIA_PART_RE as MEDIA_PART_RE
from ._compare_read import TEXT_PART_RE as TEXT_PART_RE
from ._compare_read import VOLATILE_FIELDS as VOLATILE_FIELDS
from ._compare_read import Doc as Doc
from ._compare_read import Fields as Fields
from ._compare_read import Media as Media
from ._compare_read import Para as Para
from ._compare_read import Part as Part
from ._compare_read import drawn_media as drawn_media
from ._compare_read import figure_key as figure_key
from ._compare_read import load as load
from ._compare_read import load_parts as load_parts
from ._compare_read import mask_volatile_fields as mask_volatile_fields
from ._compare_read import pair_parts as pair_parts
from ._compare_render import render as render
from ._xml import word_minted

__all__ = [
    "BUCKETS",
    "COMMENTS_PART",
    "GATED",
    "MEDIA_PART_RE",
    "TEXT_PART_RE",
    "VOLATILE_FIELDS",
    "Doc",
    "Fields",
    "FormulaChange",
    "Media",
    "Para",
    "Part",
    "Report",
    "bookmark_names",
    "compare",
    "compare_comments",
    "compare_docs",
    "compare_figures",
    "compare_furniture",
    "compare_media",
    "compare_paras",
    "compare_sections",
    "drawn_media",
    "edge_diff",
    "figure_key",
    "fmt_diff",
    "fmt_diff_edited",
    "formula_diff",
    "hyperlink_labels",
    "integrity",
    "label_moves",
    "load",
    "load_parts",
    "main",
    "mask_volatile_fields",
    "media_pairs",
    "pair_parts",
    "renamed_media",
    "render",
    "stripped_block",
    "stripped_fields",
    "word_diff",
]


def compare(path_a: str, path_b: str) -> Report:
    return compare_docs(load(path_a), load(path_b))


def compare_docs(a: Doc, b: Doc) -> Report:
    report: Report = {bucket: [] for bucket in BUCKETS}

    # Every field name side B still carries, PACKAGE-wide. A target the
    # author moved is not a target the author lost, and it can move
    # between parts as easily as within one — a citation that went from
    # the prose into a footnote accounted for the last 27 of the false
    # "lost" claims over 748 real comparisons. Bookmarks are package-wide
    # in Word too, so the narrower reading was never the right one.
    surviving = {n for part in b.parts for p in part.paras
                 for key in ("anchors", "cites") for n in p.fields[key]}

    for pa, pb in pair_parts(a.parts, b.parts):
        # A part that exists on one side only and carries no visible text
        # is not a difference: Word writes endnotes.xml into nearly every
        # document (306 of the 507 here) holding nothing but the
        # separator entries, so a build that does not emit the part has
        # lost nothing. Gating on it would fail --expect-clean over a
        # part with no reader-visible content.
        if pa is not None and pb is not None:
            compare_paras(pa.paras, pb.paras, report, pa.label,
                          surviving=surviving)
            compare_figures(pa, pb, report)
        elif pa is not None and pa.paras:
            report["structure"].append({"type": "PART REMOVED",
                                        "part": pa.label,
                                        "text": pa.blob[:110]})
        elif pb is not None and pb.paras:
            report["structure"].append({"type": "PART ADDED",
                                        "part": pb.label,
                                        "text": pb.blob[:110]})

    compare_comments(a, b, report)
    compare_media(a, b, report)
    compare_furniture(a, b, report)
    compare_sections(a, b, report)

    # Hyperlink-label diff: a link whose visible text differs between the
    # built and user docs (a content-fix that bled prose into a link grows
    # its label, but the prose text still matches, so TEXT and FORMAT both
    # miss it). Set difference, so legitimately long but identical labels
    # (reference entries) never show.
    la: Counter[str] = sum((hyperlink_labels(p.xml) for p in a.parts),
                           Counter())
    lb: Counter[str] = sum((hyperlink_labels(p.xml) for p in b.parts),
                           Counter())
    gone, gained = la - lb, lb - la
    for pair in label_moves(gone, gained):
        report["hyperlinks"].append(pair)
    for lab, n in gone.items():
        report["hyperlinks"].append({"side": "built-only",
                                     "label": lab[:90], "n": n})
    for lab, n in gained.items():
        report["hyperlinks"].append({"side": "user-only",
                                     "label": lab[:90], "n": n})

    # Validate the BUILT doc (A): it is the authoritative output. The
    # user's doc (B) often has Word-stripped citation bookmarks and
    # renumbered ids — that damage is what the build RESTORES, so
    # checking B would false-alarm. A dangling anchor in A means a
    # citation the build itself failed to keep. Names are collected
    # across every part first: bookmarks are package-wide, and resolving
    # a footnote's citation link against the footnote part alone calls
    # every one of them dangling.
    names: set[str] = (set().union(*(bookmark_names(p.xml) for p in a.parts))
                       if a.parts else set())
    for part in a.parts:
        # No test pins the operator here, and the reason is _compare_read
        # PARTS_RE: every stem it admits — document, footnotes, endnotes,
        # header/footer N — sorts AFTER "body", and the label is that
        # same literal, so `is` and `<=` cannot part company with `==`
        # on any package this reads.
        label = "BUILT" if part.label == "body" else f"BUILT/{part.label}"
        report["integrity"] += integrity(part.xml, label, names)

    # ONE way only. The EDITED side routinely LACKS bookmarks Word
    # stripped (above), so a two-way layer would fail ordinary ingests;
    # a name it HOLDS that the built side does not is another matter.
    # Word mints no such name itself, bar its `_` names and the
    # `OLE_LINKn` a paste leaves. AFI r8 (2026-12-11): an accepted redline
    # held three entry bookmarks the clean build had deleted and this
    # printed EXPECT-CLEAN OK. Measured before it gated: of 690 version
    # pairs in the corpus whose later file holds such a name, none passed
    # `--expect-clean` without it (2026-12-12).
    edited = (set().union(*(bookmark_names(p.xml) for p in b.parts))
              if b.parts else set())
    extra = sorted(n for n in edited - names
                   if not word_minted(n) and not _OLE_LINK_RE.match(n))
    if extra:
        report["integrity"].append(
            f"EDITED: bookmark(s) the built side does not have {extra} — "
            f"after a redline's accept, tracked.drop_kept_bookmarks")
    return report


#: The mark Word leaves on a paste-link: not Word's `_` reserve, and not
#: the author's (`_cite_audit` reads it the same way).
_OLE_LINK_RE = re.compile(r"OLE_LINK\d+$")


def main() -> None:
    # UTF-8 first: --help prints the (∗/−/arrow-bearing) docstring during
    # parse_args, before any later reconfigure would take effect.
    from .console import utf8_stdout
    utf8_stdout()
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("built", help="A: freshly built / baseline .docx")
    ap.add_argument("edited", help="B: user-edited .docx")
    ap.add_argument("--json", metavar="PATH",
                    help="also write the report as JSON")
    ap.add_argument("--expect-clean", action="store_true",
                    help="exit 1 if any non-glyph difference remains")
    args = ap.parse_args()
    rep = compare(args.built, args.edited)
    if args.json:
        # Through console.write_json, which carries the last-resort
        # encoder:
        # a value json cannot serialise would otherwise lose a finished
        # comparison at the final step. That guard was added to the
        # `docxkit compare` path and NOT to this one, which is the
        # module's own entry point — the same bug, in the file the fix
        # was written for.
        from .console import write_json
        write_json(args.json, rep)
    sys.exit(render(rep, args.expect_clean))


if __name__ == "__main__":
    main()
