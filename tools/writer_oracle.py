#!/usr/bin/env python
"""Old-vs-new oracle for the WRITERS, over real manuscripts.

    python tools/writer_oracle.py [ROOT ...] [--base REV] [--limit N]
                                  [--probe NAME ...] [--show K]
                                  [--expect-same]

`sweep.py` runs the READERS over the corpus; a writer change had nothing
that runs it across real documents against the commit before it. Each
fix hand-rolled its own: the 2026-09-24 review wrote `real_insert.py`
(insert before every hoisted head bookmark, count the stranded) and
2026-09-25 wrote `cell_probe.py` (rewrite every cell with its own text
under HEAD and under the fix). Both found what the unit tests could not —
the first `insert_before` fix had been checked on captions only, and 220
of 327 reference-entry bookmarks were still stranded.

The base (default ``HEAD``) is extracted with ``git archive`` into a
temporary directory and the working tree's ``src`` is the other side;
each side runs the same PROBES in its own interpreter, over the same
strided sample (`sweep.sample`, ``DOCXKIT_CORPUS`` / ``--limit``), and
the answers are diffed key by key. Every probe is a deterministic write
whose answer should not change unless the writer did:

* ``set_cell`` — every cell rewritten with its own text: the refusal, or
  each line's runs as (text, superscript, italic).
* ``insert_before`` — a probe paragraph inserted before every paragraph
  that a run of body-level markers precedes: which bookmark names end up
  in front of the probe (stranded) rather than behind it.
* ``house`` — `tables.house` on every table: whether the visible text
  survived, the count of each property the pass must not drop (italic,
  bold, alignment, keep-with-next, sub/superscript) before -> after, and
  the table's hash.
* ``crossrefs`` — `crossrefs.link` on the document: each caption
  paragraph's hash afterwards, and the audit's buckets before and after.
* ``link_all`` — `citations.link_all` on the package: every mention it
  linked and every one it skipped, one key each, and the body's hash.
* ``replace`` — `edit.replace_in_para` and `replace_keeping_links`
  across run seams: each run's text and properties afterwards, which is
  where a replacement given the wrong run's look shows (added
  2026-11-17, BACKLOG S2).

``house``, ``crossrefs`` and ``link_all`` were added 2026-11-14 (BACKLOG S4: "probes two writers").
The batch that changed those writers had to measure them with a scratch
probe, and that probe caught a false positive before commit — 32 new
`misplaced_anchor` findings, all on a cached soft-break marker.

Read-only: every manuscript is read into memory, nothing is written.
Differences are REPORTED, not judged — a fix is supposed to change
something; ``--expect-same`` makes any difference exit 1, for a
refactor that claims to change nothing. Exit 3 is SKIPPED (no corpus),
as `sweep.py` has it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SKIPPED = 3
PROBE_PARA = "<w:p><w:r><w:t>WRITER ORACLE PROBE</w:t></w:r></w:p>"

Answers = dict[str, str]
Package = dict[str, bytes]
DOCUMENT = "word/document.xml"
FOOTNOTES = "word/footnotes.xml"
ENDNOTES = "word/endnotes.xml"


# ---------------------------------------------------------------- probes --
# Run in the WORKER, after `sys.path` names the side's own `src`. They
# import only names both sides have had for months, so an old base can
# answer the same questions.


def _runs_signature(xml: str) -> str:
    from docxkit._xml import PARA_RE, RUN_RE, visible_text  # noqa: PLC0415
    lines = []
    for p in PARA_RE.finditer(xml):
        runs = []
        for r in RUN_RE.finditer(p.group(0)):
            text = visible_text(r.group(0))
            if text.strip():
                run = r.group(0)
                runs.append([text, 'w:val="superscript"' in run,
                             bool(re.search(r'<w:i(?: w:val="(?:1|true)")?/>',
                                            run))])
        lines.append(runs)
    return json.dumps(lines, ensure_ascii=False)


def probe_set_cell(xml: str) -> Answers:
    """Every cell rewritten with its own text."""
    from docxkit import tables  # noqa: PLC0415
    from docxkit._xml import element_spans  # noqa: PLC0415
    out: Answers = {}
    for t in tables.read_all(xml):
        for r, row in enumerate(t.rows):
            for c, text in enumerate(row):
                key = f"table {t.index} row {r} cell {c}"
                try:
                    new = tables.set_cell(xml, t, r, c, text)
                except Exception as exc:
                    out[key] = (f"refused: {type(exc).__name__}: "
                                f"{str(exc)[:60]}")
                    continue
                seg = new[t.start:t.end + len(new) - len(xml)]
                trs = element_spans(seg, "tr")
                if r >= len(trs):
                    out[key] = "row not found"
                    continue
                tr = seg[trs[r][0]:trs[r][1]]
                tcs = element_spans(tr, "tc")
                out[key] = (_runs_signature(tr[tcs[c][0]:tcs[c][1]])
                            if c < len(tcs) else "cell not found")
    return out


_GAP_RE = re.compile(
    r"</w:p>((?:\s*<w:(?:bookmarkStart|bookmarkEnd|commentRangeStart"
    r"|commentRangeEnd|permStart|permEnd|proofErr)\b[^<>]*/>)+)\s*(?=<w:p\b)")
_NAME_RE = re.compile(r'<w:bookmarkStart\b[^>]*w:name="([^"]+)"')


def probe_insert_before(xml: str) -> Answers:
    """A probe paragraph before each paragraph a marker run precedes."""
    from docxkit._xml import PARA_RE, visible_text  # noqa: PLC0415
    from docxkit.body import insert_before  # noqa: PLC0415
    out: Answers = {}
    for gap in _GAP_RE.finditer(xml):
        names = _NAME_RE.findall(gap.group(1))
        para = PARA_RE.match(xml, gap.end())
        if not names or para is None:
            continue
        sig = visible_text(para.group(0)).strip()[:60]
        if len(sig) < 12:
            continue
        key = f"before {sig[:40]!r}"
        try:
            new = insert_before(xml, sig, PROBE_PARA)
        except Exception as exc:
            out[key] = f"refused: {type(exc).__name__}"
            continue
        at = new.index(PROBE_PARA)
        stranded = sorted(n for n in names
                          if new.find(f'w:name="{n}"') < at)
        out[key] = f"stranded {stranded}" if stranded else "kept"
    return out


def _sha(text: str | bytes) -> str:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return hashlib.sha1(data).hexdigest()[:12]


#: What `tables.house` must leave alone: it sets face, size and spacing,
#: and on 911 corpus tables its old wholesale replace dropped 72,484
#: alignments and 35,337 italics with every unit test green.
_KEPT_PROPS = {
    "italic": r'<w:i(?:\s+w:val="(?:1|true|on)")?\s*/>',
    "bold": r'<w:b(?:\s+w:val="(?:1|true|on)")?\s*/>',
    "jc": r"<w:jc\b",
    "keepNext": r"<w:keepNext\b",
    "vertAlign": r"<w:vertAlign\b",
}


def _prop_counts(xml: str) -> dict[str, int]:
    return {k: len(re.findall(p, xml)) for k, p in _KEPT_PROPS.items()}


def probe_house(parts: Package) -> Answers:
    """`tables.house` on every table: text kept, properties kept, hash."""
    from docxkit import tables  # noqa: PLC0415
    from docxkit._xml import visible_text  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    out: Answers = {}
    for t in tables.read_all(xml):
        key = f"table {t.index}"
        body = xml[t.start:t.end]
        try:
            new, _ = tables.house(xml, t)
        except Exception as exc:
            out[key] = f"refused: {type(exc).__name__}: {str(exc)[:60]}"
            continue
        seg = new[t.start:t.end + len(new) - len(xml)]
        before, after = _prop_counts(body), _prop_counts(seg)
        props = " ".join(f"{k} {before[k]}->{after[k]}" for k in before)
        text = "same" if visible_text(seg) == visible_text(body) else "CHANGED"
        out[key] = f"text {text}; {props}; sha {_sha(seg)}"
    return out


#: The audit buckets a link pass is meant to move, or must not.
_XREF_BUCKETS = ("linked", "unlinked", "dangling", "misplaced_anchor")


def probe_crossrefs(parts: Package) -> Answers:
    """`crossrefs.link`: each caption afterwards, the audit both sides."""
    from docxkit import crossrefs  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    new, _ = crossrefs.link(xml)
    out: Answers = {}
    for cap in crossrefs.find_captions(new):
        out[f"caption {cap.name}"] = _sha(new[cap.start:cap.end])
    # the reader that answers "is the caption marked", in either place
    # Word saves it; a base older than it answers nothing here
    if hasattr(crossrefs, "caption_bookmarks"):
        for cap in crossrefs.find_captions(xml):
            out[f"marked {cap.name}"] = str(
                cap.name in crossrefs.caption_bookmarks(xml, cap))
    for side, doc in (("before", xml), ("after", new)):
        found = crossrefs.audit(doc)
        for bucket in _XREF_BUCKETS:
            out[f"audit {side} {bucket}"] = str(len(found.get(bucket, ())))
    return out


def probe_link_all(parts: Package) -> Answers:
    """`citations.link_all`: one key per mention linked or skipped."""
    from docxkit.citations import link_all  # noqa: PLC0415
    copy = dict(parts)
    report = link_all(copy)
    out: Answers = {"body": _sha(copy[DOCUMENT])}
    for item in report.linked:
        out[f"linked {item}"[:120]] = "yes"
    for item in report.backlinked:
        out[f"back-linked {item}"[:120]] = "yes"
    for item in report.skipped:
        out[f"skipped {item}"[:120]] = "yes"
    return out


def probe_refile(parts: Package) -> Answers:
    """`refstyle.refile`: what it refused, or each entry it moved, and the
    body after (added 2026-12-11 with the co-author list key)."""
    from docxkit.refstyle import refile  # noqa: PLC0415
    copy = dict(parts)
    report = refile(copy)
    out: Answers = {"body": _sha(copy[DOCUMENT])}
    if report.refused:
        out["refused"] = report.refused[:120]
    for item in report.moved:
        out[f"moved {item}"[:120]] = "yes"
    return out


def probe_refstyle_convert(parts: Package) -> Answers:
    """`refstyle.convert` (`refstyle --fix`): each fix it wrote, refused
    or skipped, and the body after. No probe ran it until its range rule
    learned series numbers (2026-12-14), so a change to what `--fix`
    writes into a bibliography had no corpus measurement."""
    from docxkit import refstyle  # noqa: PLC0415
    copy = dict(parts)
    try:
        report = refstyle.convert(copy)
    except Exception as exc:
        return {"convert": _refusal(exc)}
    out: Answers = {"body": _sha(copy[DOCUMENT])}
    for kind, items in (("changed", report.changed),
                        ("refused", report.refused),
                        ("skipped", report.skipped)):
        for item in items:
            out[f"{kind} {item}"[:120]] = "yes"
    return out


def probe_kept_bookmarks(parts: Package) -> Answers:
    """`tracked.drop_kept_bookmarks` against the document ITSELF as the
    clean copy: every name is the clean copy's, so nothing may go — the
    corpus half of what the unit tests show on a deleted entry. Silent
    unless something went, so a base without the repair answers alike."""
    from docxkit import tracked  # noqa: PLC0415
    if not hasattr(tracked, "drop_kept_bookmarks"):
        return {}
    copy = dict(parts)
    dropped = tracked.drop_kept_bookmarks(copy, parts)
    out: Answers = {f"dropped {name}"[:120]: "yes" for name in dropped}
    if copy[DOCUMENT] != parts[DOCUMENT]:
        out["body"] = _sha(copy[DOCUMENT])
    return out


def probe_link_more(parts: Package) -> Answers:
    """`crossrefs.link_more` after `link`: the mentions it linked, each
    marker it re-homed, and the same with the markers held in place."""
    from docxkit import crossrefs  # noqa: PLC0415
    from docxkit.lint import lint_parts  # noqa: PLC0415
    xml, _ = crossrefs.link(parts[DOCUMENT].decode("utf-8"))
    new, counts = crossrefs.link_more(xml)
    out: Answers = {"body": _sha(new)}
    out.update({f"count {k}"[:120]: str(n) for k, n in counts.items()})
    # Held in place, only where holding CHANGED something: a base older
    # than `rehome=` has no such switch, and a key on one side only is a
    # difference that is not one.
    try:
        held, held_counts = crossrefs.link_more(xml, rehome=False)
    except TypeError:
        held, held_counts = new, counts
    if held != new:
        out["held body"] = _sha(held)
    out.update({f"held {k}"[:120]: str(n) for k, n in held_counts.items()
                if counts.get(k) != n})
    for finding in lint_parts({**parts, DOCUMENT: new.encode("utf-8")}):
        out[f"lint {finding}"[:120]] = "yes"
    return out


def probe_link_notes(parts: Package) -> Answers:
    """`crossrefs.link_notes` over each note part: the mentions it linked,
    the caption bookmarks it planted, and the audit's `note_only` and
    `dangling` afterwards — a planted bookmark that a link misses shows
    as the second."""
    from docxkit import crossrefs  # noqa: PLC0415
    body = parts[DOCUMENT].decode("utf-8")
    out: Answers = {}
    for name in (FOOTNOTES, ENDNOTES):
        if name not in parts:
            continue
        notes = parts[name].decode("utf-8")
        others = [parts[n].decode("utf-8") for n in (FOOTNOTES, ENDNOTES)
                  if n in parts and n != name]
        body, notes, counts = crossrefs.link_notes(body, notes,
                                                   other_parts=others)
        out[f"{name} notes"] = _sha(notes)
        out.update({f"{name} count {k}"[:120]: str(n)
                    for k, n in counts.items()})
        found = crossrefs.audit(body, also=[notes, *others])
        for bucket in ("note_only", "dangling"):
            out[f"{name} audit {bucket}"] = str(len(found.get(bucket, ())))
    out["body"] = _sha(body)
    return out


def probe_math_glyphs(parts: Package) -> Answers:
    """`hygiene.restore_math_glyphs` on a manuscript Word has flattened.

    Every ``m:t`` is put through `MATH_DOWNGRADES` — what Compare does to
    an equation's glyphs — and restored against the original. The answer
    per part: how many runs or equations came back, and whether the part
    is the original again, byte for byte. A glyph the table gains shows
    here as runs restored; an ambiguity the guard drops shows as a part
    that does not come back.
    """
    from docxkit import hygiene  # noqa: PLC0415
    out: Answers = {}
    flat: Package = {}
    for name, blob in parts.items():
        if not name.endswith(".xml") or b"<m:t" not in blob:
            continue
        text = blob.decode("utf-8", "replace")
        flat[name] = re.sub(
            r"(<m:t[^>]*>)([^<]*)(</m:t>)",
            lambda m: m.group(1) + hygiene._downgraded(m.group(2))
            + m.group(3), text).encode("utf-8")
    if not flat:
        return out
    restored = hygiene.restore_math_glyphs(flat, parts)
    out["restored"] = str(len(restored))
    for name, blob in flat.items():
        out[f"{name} whole"] = str(blob == parts[name])
    return out


def probe_markup_view(parts: Package) -> Answers:
    """`hygiene.hidden_markup` and `show_markup` on the manuscript's own
    settings: what it would call hidden, and what the repair would change
    (against the document itself as the clean copy, so only the
    `revisionView` can move)."""
    from docxkit import hygiene  # noqa: PLC0415
    if not hasattr(hygiene, "show_markup"):
        return {}
    copy = dict(parts)
    return {"hidden": hygiene.hidden_markup(parts),
            "repair": " | ".join(hygiene.show_markup(copy, parts))}


def _compare_furniture(parts: Package) -> tuple[Package, list[str]] | None:
    """`parts` as Word's Compare leaves its page furniture: of each kind,
    only the first section's DEFAULT part survives, renumbered to the
    lowest number of that kind (measured on Month_of_birth R33,
    2026-11-27). Returns the copy and the names it lost, or None when
    the shape cannot be simulated (no default part, or a header or footer
    with relationships of its own).

    Self-contained on purpose: the base side of the oracle has none of
    the helpers the fix added, and both sides must be handed the same
    simulated package."""
    names = sorted(n for n in parts if _HDR_FTR.match(n))
    if (not names or DOC_RELS not in parts
            or any(f"word/_rels/{n[5:]}.rels" in parts for n in names)):
        return None
    copy = dict(parts)
    rels = copy[DOC_RELS].decode("utf-8")
    doc = copy[DOCUMENT].decode("utf-8")
    spans = _sections(doc)
    if not spans:
        return None
    part_of = {i.group(1): _in_word(t.group(1))
               for m in re.finditer(r"<Relationship\b[^>]*/>", rels)
               if (i := re.search(r'\bId="([^"]+)"', m.group(0)))
               and (t := re.search(r'\bTarget="([^"]+)"', m.group(0)))}
    first: dict[str, str] = {}              # kind -> the default part
    for m in re.finditer(r"<w:(header|footer)Reference\b[^>]*/>",
                         doc[spans[0][0]:spans[0][1]]):
        rid = re.search(r'r:id="([^"]+)"', m.group(0))
        if (rid and 'w:type="default"' in m.group(0)
                and rid.group(1) in part_of):
            first[m.group(1)] = part_of[rid.group(1)]
    keep: dict[str, str] = {}               # kept part -> its new name
    for kind in ("header", "footer"):
        mine = [n for n in names if f"/{kind}" in n]
        held = first.get(kind)
        if held is not None and mine:
            keep[held] = min(mine, key=lambda n: int(re.sub(r"\D", "", n)))
    lost = [n for n in names if n not in keep.values()]
    for name in names:
        del copy[name]
    for held, new in keep.items():
        copy[new] = parts[held]
    kept_ids = set()
    for m in list(re.finditer(r"<Relationship\b[^>]*/>", rels)):
        target = re.search(r'\bTarget="([^"]+)"', m.group(0))
        rid = re.search(r'\bId="([^"]+)"', m.group(0))
        if target is None or rid is None:
            continue
        name = _in_word(target.group(1))
        if name in keep:
            kept_ids.add(rid.group(1))
            rels = rels.replace(m.group(0), m.group(0).replace(
                target.group(1), keep[name].rsplit("/", 1)[1]))
        elif name in names:
            rels = rels.replace(m.group(0), "")

    def _ref(m: re.Match[str]) -> str:
        rid = re.search(r'r:id="([^"]+)"', m.group(0))
        return m.group(0) if (rid and rid.group(1) in kept_ids
                              and 'w:type="default"' in m.group(0)) else ""

    head, tail = doc[:spans[0][1]], doc[spans[0][1]:]
    doc = (re.sub(r"<w:(?:header|footer)Reference\b[^>]*/>", _ref, head)
           + re.sub(r"<w:(?:header|footer)Reference\b[^>]*/>", "", tail))
    copy[DOC_RELS] = rels.encode("utf-8")
    copy[DOCUMENT] = doc.encode("utf-8")
    return copy, lost


DOC_RELS = "word/_rels/document.xml.rels"
_HDR_FTR = re.compile(r"^word/(?:header|footer)\d+\.xml$")


def _in_word(target: str) -> str:
    """A document relationship's Target as a part name."""
    import posixpath  # noqa: PLC0415
    return posixpath.normpath(posixpath.join(
        "word", target.replace(chr(92), "/"))).lstrip("/")


def _sections(doc: str) -> list[tuple[int, int]]:
    """Every `w:sectPr`, empty ones included."""
    out = []
    for m in re.finditer(r"<w:sectPr\b[^>]*>", doc):
        if m.group(0).endswith("/>"):
            out.append((m.start(), m.end()))
        elif (shut := doc.find("</w:sectPr>", m.end())) != -1:
            out.append((m.start(), shut + len("</w:sectPr>")))
    return out


def probe_furniture_carry(parts: Package) -> Answers:
    """`hygiene.restore_parts` carrying back the headers and footers a
    simulated Compare dropped and renumbered (`_compare_furniture`): what
    it restored or refused, whether every part is the manuscript's again
    byte for byte, and what `furniture_changes` still finds."""
    from docxkit import hygiene  # noqa: PLC0415
    from docxkit.errors import PackageError  # noqa: PLC0415
    shaped = _compare_furniture(parts)
    if shaped is None:
        return {}
    copy, lost = shaped
    try:
        back = hygiene.restore_parts(copy, parts, prefixes=tuple(lost))
    except PackageError as exc:
        return {"refused": str(exc)[:80]}
    out = {"restored": " ".join(back)}
    for name in sorted(n for n in parts if hygiene._HDR_FTR_RE.match(n)):
        out[f"{name} whole"] = str(copy.get(name) == parts[name])
    if hasattr(hygiene, "furniture_changes"):
        out["changes"] = " | ".join(hygiene.furniture_changes(copy, parts))
    return out


def probe_link_rest(parts: Package) -> Answers:
    """`citations.link_rest` after `link_all`: one key per mention."""
    from docxkit.citations import link_all, link_rest  # noqa: PLC0415
    copy = dict(parts)
    link_all(copy)
    report = link_rest(copy)
    out: Answers = {"body": _sha(copy[DOCUMENT])}
    for item in report.linked:
        out[f"linked {item}"[:120]] = "yes"
    for item in report.unmatched:
        out[f"unmatched {item}"[:120]] = "yes"
    for item in report.skipped:
        out[f"skipped {item}"[:120]] = "yes"
    return out


def probe_renumber(parts: Package) -> Answers:
    """`renumber.shift` of every Table and Figure from 1 by one.

    The renumbering a revision does when it inserts Table 1: what moved,
    and every mention it refused as a range or a list rather than
    half-shifting it. That refusal is where "Table 23, 0.217" used to be
    left behind (Month_of_birth R12).
    """
    from docxkit import renumber  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    out: Answers = {}
    for label in ("Table", "Figure"):
        new, report = renumber.shift(xml, label, frm=1, by=1)
        out[f"{label} counts"] = (
            f"mentions {report.mentions} bookmarks {report.bookmarks} "
            f"anchors {report.anchors} fields {report.fields}")
        out[f"{label} body"] = _sha(new)
        for snippet in report.flagged:
            out[f"{label} flagged {snippet}"[:120]] = "yes"
    return out


def probe_builders(parts: Package) -> Answers:
    """The property elements the writers stamp into a document.

    `tables.house_rpr` is public and papers build cells with it, but no
    document writer above calls it any more, so a change to it — the
    bold that sat ahead of `w:rFonts`, out of schema order — reached no
    probe. Constant per side, so it answers once, on the first document.
    """
    from docxkit import tables  # noqa: PLC0415
    del parts
    return {f"house_rpr {bold=}": tables.house_rpr("Arial Narrow", 10,
                                                   bold=bold)
            for bold in (False, True)}


def probe_house_apply(parts: Package) -> Answers:
    """`house.apply` on the package: what it set, and the audit after."""
    from docxkit import house  # noqa: PLC0415
    copy = dict(parts)
    # The figure rule is opt-in, so the probe opts in; a base older than
    # the rule has no such field and runs the house it had.
    # spelled as an attribute, not getattr(…, "FIGURE_SIZE"): a string is
    # invisible to `oracle_reach`, which would call the constant unreached
    size = (house.FIGURE_SIZE if hasattr(house, "FIGURE_SIZE")
            else (6.0, 4.0))
    try:
        rules = house.Rules(figure_size=size)
    except TypeError:
        rules = house.HOUSE
    report = house.apply(copy, rules)
    out: Answers = {
        "report": (f"captions {report.captions} notes {report.notes} "
                   f"figure_notes {report.figure_notes} runs {report.runs}"),
        "body": _sha(copy[DOCUMENT]),
    }
    # Only when some were: a base older than the figure rule has no count
    # at all, and "n/a" against "0" is a difference that is not one.
    if hasattr(report, "figures") and report.figures:
        out["figures resized"] = str(report.figures)
    for finding in house.audit(copy, rules):
        out[f"after {finding}"[:120]] = "yes"
    return out


def probe_table_layout(parts: Package) -> Answers:
    """`booktabs`, `fit_columns`, `clone_row`, `keep_together`, `regrid`,
    `set_decimals` and `bottom_border` on every table. `regrid` and
    `set_decimals` since 2026-12-16, when the grid readers became one
    (`_xml.grid_cols`, `cell_span`) and `reach` found no oracle that ran
    them; `bottom_border` since 2026-12-19, when it stopped reading the
    whole cell for its rule and `reach` said the same."""
    from docxkit import tables  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    out: Answers = {}
    writers: tuple[tuple[str, Callable[[Any], str]], ...] = (
        ("booktabs", lambda t: tables.booktabs(xml, t)[0]),
        ("fit_columns", lambda t: tables.fit_columns(xml, t)[0]),
        ("clone_row", lambda t: tables.clone_row(xml, t, 0)),
        ("keep_together", lambda t: tables.keep_together(xml, t)[0]),
        ("regrid", lambda t: tables.regrid(xml, t)[0]),
        ("set_decimals", lambda t: tables.set_decimals(xml, t, 2)[0]),
        ("bottom_border", lambda t: tables.bottom_border(xml, t)[0]))
    for t in tables.read_all(xml)[:12]:
        for name, write in writers:
            key = f"table {t.index} {name}"
            try:
                new = write(t)
            except Exception as exc:
                out[key] = f"refused: {type(exc).__name__}: {str(exc)[:60]}"
                continue
            out[key] = _sha(new[t.start:t.end + len(new) - len(xml)])
    return out


def probe_table_values(parts: Package) -> Answers:
    """`update`, `set_result`, `reorder_rows`, `superscript_stars` and
    `drop_blank_rows` on every table. Since 2026-12-20, when the winter
    review changed what each writes (a bracket and a plus sign kept, a
    blank SE line refilled, vMerge rows refused, split stars raised, a
    row of ticks kept) and `reach` found no oracle that ran them.

    `update` is given each row's own numbers back, a row at a time, so
    the answer is what the writer does to a cell it should leave alone;
    a cell that is no number is given its text."""
    from docxkit import tables  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    out: Answers = {}

    def first_cell(cells: list[str]) -> str:
        return cells[0].casefold()

    def answer(key: str, t: Any, write: Callable[..., Any], *args: Any,
               **kwargs: Any) -> None:
        try:
            new = write(xml, t, *args, **kwargs)
        except Exception as exc:
            out[key] = f"refused: {type(exc).__name__}: {str(exc)[:60]}"
            return
        if not isinstance(new, str):
            new = new[0]                 # (xml, report)
        out[key] = _sha(new[t.start:t.end + len(new) - len(xml)])

    for t in tables.read_all(xml)[:12]:
        name = f"table {t.index}"
        for r, row in enumerate(t.rows[:8]):
            if r == 0:
                continue
            values = [text if (n := tables.parse_number(text)) is None else n
                      for text in row]
            answer(f"{name} update row {r}", t, tables.update, [values],
                   row0=r)
            if len(row) > 1 and r < 4:
                answer(f"{name} set_result row {r}", t, tables.set_result,
                       r, 1, "0.123", stars="**", se="0.045")
        answer(f"{name} reorder_rows", t, tables.reorder_rows, first_cell)
        answer(f"{name} superscript_stars", t, tables.superscript_stars)
        answer(f"{name} drop_blank_rows", t, tables.drop_blank_rows)
    return out


def probe_footnotes(parts: Package) -> Answers:
    """`footnotes.prune_orphans`, then `renumber.footnotes`."""
    from docxkit import footnotes, renumber  # noqa: PLC0415
    copy = dict(parts)
    out: Answers = {}
    for orphan in footnotes.prune_orphans(copy):
        out[f"pruned {orphan}"[:120]] = "yes"
    moved = renumber.footnotes(copy)
    out["renumbered"] = str(sorted(moved.items()))[:200]
    for part in ("word/document.xml", "word/footnotes.xml",
                 "word/endnotes.xml"):
        if part in copy:
            out[f"sha {part}"] = _sha(copy[part])
    return out


#: A comment's timestamp is the clock's, so the two sides never agree on
#: it; everything else a comment writer puts down must.
_DATE_RE = re.compile(r'\bw:date="[^"]*"')
_COMMENT_PARTS = ("word/document.xml", "word/comments.xml",
                  "word/commentsExtended.xml")


def _stamped(parts: Package, out: Answers, label: str) -> None:
    for part in _COMMENT_PARTS:
        if part in parts:
            text = _DATE_RE.sub("", parts[part].decode("utf-8"))
            out[f"{label} sha {part}"] = _sha(text)


def _refusal(exc: Exception) -> str:
    return f"refused: {type(exc).__name__}: {str(exc)[:60]}"


def probe_comments(parts: Package) -> Answers:
    """The comment writers: annotate, annotate_blocks, reclassify, add_at,
    and `hygiene.dedupe_comments`. Each on its own copy."""
    from docxkit import comments, hygiene, revisions  # noqa: PLC0415
    out: Answers = {}
    xml = parts[DOCUMENT].decode("utf-8")

    def attempt(label: str, write: Callable[[Package], object]) -> None:
        copy = dict(parts)
        try:
            out[label] = str(write(copy))[:200]
        except Exception as exc:
            out[label] = _refusal(exc)
            return
        _stamped(copy, out, label)

    attempt("annotate", lambda p: comments.annotate(p, lambda ctx: "probe"))
    attempt("reclassify",
            lambda p: comments.reclassify(p, lambda ctx: "probe"))
    attempt("dedupe_comments", hygiene.dedupe_comments)
    spans = revisions.spans(xml)
    attempt("annotate_blocks", lambda p: comments.annotate_blocks(
        p, [(range(len(spans)), "probe")], author="Oracle", initials="O",
        date="2026-01-01T00:00:00Z", partial=True))
    def add_at(anchor: str) -> Callable[[Package], object]:
        return lambda p: comments.add_at(p, anchor, "probe")

    for i, anchor in enumerate(_anchors(xml, 3)):
        attempt(f"add_at {i}", add_at(anchor))
    return out


def _anchors(xml: str, n: int) -> list[str]:
    """Up to `n` body paragraphs' opening words, each unique in the body."""
    from docxkit._xml import PARA_RE, visible_text  # noqa: PLC0415
    texts = [visible_text(m.group(0)) for m in PARA_RE.finditer(xml)]
    body = "\n".join(texts)
    picked: list[str] = []
    step = max(1, len(texts) // (n * 3 or 1))
    for text in texts[::step]:
        sig = text.strip()[:30]
        if len(text.strip()) >= 60 and body.count(sig) == 1:
            picked.append(sig)
        if len(picked) == n:
            break
    return picked


def probe_paragraphs(parts: Package) -> Answers:
    """`paragraph.split`, `merge`, `drop` and `footnotes.add` on a few
    body paragraphs, each on its own copy."""
    from docxkit import footnotes, paragraph  # noqa: PLC0415
    from docxkit._xml import PARA_RE, visible_text  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    texts = [visible_text(m.group(0)).strip()
             for m in PARA_RE.finditer(xml)]
    out: Answers = {}
    for i, sig in enumerate(_anchors(xml, 3)):
        text = next(t for t in texts if t.startswith(sig))
        mid = text[len(text) // 2:len(text) // 2 + 12]
        after = texts[texts.index(text) + 1] if text != texts[-1] else ""
        # attribute calls, never getattr(paragraph, name): `oracle_reach`
        # reads which writers this probe names off the source
        ops: tuple[tuple[str, Callable[[str, str, str], str]], ...] = (
            ("split", lambda s, m, _a: paragraph.split(xml, s, m)),
            ("merge", lambda s, _m, a: paragraph.merge(xml, s, a)),
            ("drop", lambda s, _m, _a: paragraph.drop(xml, s)))
        for name, op in ops:
            try:
                out[f"{name} {i}"] = _sha(op(sig, mid, after[:20]))
            except Exception as exc:
                out[f"{name} {i}"] = _refusal(exc)
        copy = dict(parts)
        try:
            nid = footnotes.add(copy, after=sig, text="probe")
            out[f"footnotes.add {i}"] = f"id {nid}"
            for part in ("word/document.xml", "word/footnotes.xml"):
                out[f"footnotes.add {i} sha {part}"] = _sha(copy[part])
        except Exception as exc:
            out[f"footnotes.add {i}"] = _refusal(exc)
    return out


def _faced_runs(para_xml: str) -> str:
    """Each run that shows text, as (text, hash of its own ``w:rPr``)."""
    from docxkit._xml import RUN_RE, own_properties, visible_text  # noqa: PLC0415
    runs = []
    for r in RUN_RE.finditer(para_xml):
        text = visible_text(r.group(0))
        if text:
            props = own_properties(r.group(0), "rPr")
            runs.append([text, _sha(props[2]) if props else ""])
    return json.dumps(runs, ensure_ascii=False)


def probe_replace(parts: Package) -> Answers:
    """`edit.replace_in_para` and `replace_keeping_links` across run SEAMS.

    For up to 60 seams between two runs that show text, a 10-character
    anchor straddling the seam is replaced three ways: upper-cased whole
    (a change on both sides), with its last two characters changed (a
    change after the seam only), and with one character inserted AT the
    seam (a pure insertion there, the case BACKLOG S1 of 2026-11-19 is
    about: whose look, and whether to refuse). The answer is the refusal, or every
    run's text and properties afterwards — the question BACKLOG S2
    (2026-11-16) asked, which a text answer cannot see: whose look the
    new words took.
    """
    from docxkit import edit  # noqa: PLC0415
    from docxkit._xml import PARA_RE, RUN_RE, visible_text  # noqa: PLC0415
    xml = parts[DOCUMENT].decode("utf-8")
    out: Answers = {}
    seams = 0
    for n, p in enumerate(PARA_RE.finditer(xml)):
        para = p.group(0)
        if "<w:ins " in para or "<w:del " in para or "<m:oMath" in para:
            continue
        text = edit.editable_text(para)
        cursor = 0
        for r in RUN_RE.finditer(para):
            width = len(visible_text(r.group(0)))
            cursor += width
            if not width or not 5 <= cursor <= len(text) - 5:
                continue
            old = text[cursor - 5:cursor + 5]
            if text.count(old) != 1 or not old.strip():
                continue
            for label, new in (("both", old.upper() + "~"),
                               ("after", old[:-2] + "~~"),
                               ("seam", old[:5] + "~" + old[5:])):
                key = f"p{n} seam {cursor} {label}"
                for name, write in (("in_para", edit.replace_in_para),
                                    ("keeping_links",
                                     edit.replace_keeping_links),
                                    ("with_runs", _styled_replace)):
                    try:
                        out[f"{key} {name}"] = _faced_runs(
                            write(para, old, new))
                    except Exception as exc:
                        out[f"{key} {name}"] = _refusal(exc)
            # The two characters ACROSS the seam as an equation, within
            # the anchor (added 2026-11-25, BACKLOG S4): every run's look
            # afterwards, and the size the equation took. A base that
            # predates the writer answers with its AttributeError.
            key = f"p{n} seam {cursor} with_math"
            try:
                new = edit.replace_with_math(para, old[4:6], _PROBE_EQ,
                                             within=old, occurrence=0)
                out[key] = (_faced_runs(new) + " "
                            + ",".join(re.findall(r'<w:sz w:val="(\d+)"',
                                                  _first_omath(new))))
            except Exception as exc:
                out[key] = _refusal(exc)
            seams += 1
            if seams == 60:
                return out
    return out


#: The equation `probe_replace` writes: one run, no look of its own, so
#: the size it ends up with is the one `replace_with_math` gave it.
_PROBE_EQ = "<m:oMath><m:r><m:t>q</m:t></m:r></m:oMath>"


def _first_omath(para_xml: str) -> str:
    m = re.search(r"<m:oMath>.*?</m:oMath>", para_xml, re.DOTALL)
    return m.group(0) if m else ""


def _styled_replace(para: str, old: str, new: str) -> str:
    """`edit.replace_with_runs` with `new` split italic + plain, so the
    answer shows each run's look (added 2026-11-19, BACKLOG S4). A base
    that predates the writer answers with its AttributeError."""
    from docxkit import edit  # noqa: PLC0415
    return edit.replace_with_runs(
        para, old, [(new[:3], "<w:rPr><w:i/></w:rPr>"), (new[3:], "")])


def probe_layer_tables(parts: Package) -> Answers:
    """`layer.Layer.insert_column` and `insert_block` on each table a
    "Table N" caption names. The column takes a third of the last
    column's width; the block is the table itself again and a paragraph,
    after its caption (a table straight before a table is refused, as
    Word would join them). Each answer is the refusal, or the hash of the
    document and
    whether the corpus table read back: rejected, the input's texts;
    accepted, the new cells in place. A base without the writers answers
    nothing."""
    from docxkit import crossrefs, layer, revisions, tables  # noqa: PLC0415
    from docxkit._xml import visible_text  # noqa: PLC0415
    if not hasattr(layer.Layer, "insert_column"):
        return {}
    xml = parts[DOCUMENT].decode("utf-8")
    # the input REJECTED too: a redline carries other authors' marks, and a
    # full reject takes theirs as well as this round's
    texts = visible_text(revisions.reject(xml))
    out: Answers = {}

    def attempt(label: str, write: Callable[[layer.Layer], None],
                new_text: str) -> None:
        lay = layer.Layer(dict(parts), "Oracle", date="2026-01-01T00:00:00Z")
        try:
            write(lay)
            done = lay.finish()[DOCUMENT].decode("utf-8")
        except Exception as exc:
            out[label] = _refusal(exc)
            return
        back = visible_text(revisions.reject(done)) == texts
        kept = new_text in visible_text(revisions.accept(done))
        out[label] = f"reject back {back}; accept holds {kept}; {_sha(done)}"

    for cap in crossrefs.find_captions(xml):
        if cap.label != "Table":
            continue
        name = f"Table {cap.number}"
        table = tables.by_caption(xml, name, required=False)
        if table is None:
            continue
        rows = table.rows
        cols = re.findall(r'<w:gridCol w:w="(\d+)"', xml[table.start:table.end])
        if not rows or not cols:
            continue
        cells = [f"oracle {i}" for i in range(len(rows))]
        width = int(cols[-1]) // 3
        block = xml[table.start:table.end] + _ORACLE_NOTE
        anchor = cap.text[:40]

        def column(lay: layer.Layer, n: str = name, c: list[str] = cells,
                   a: int = len(rows[0]), w: int = width) -> None:
            lay.insert_column(n, a, c, w)

        def copy(lay: layer.Layer, b: str = block, a: str = anchor) -> None:
            lay.insert_block(b, after=a)

        attempt(f"column {name}", column, cells[-1])
        attempt(f"block {name}", copy, "oracle note")
    return out


_ORACLE_NOTE = "<w:p><w:r><w:t>oracle note</w:t></w:r></w:p>"


def probe_refstyle_layout(parts: Package) -> Answers:
    """`refstyle.layout` on the package: its report, and the reference
    entries' paragraph properties afterwards."""
    from docxkit import refstyle  # noqa: PLC0415
    copy = dict(parts)
    try:
        report = refstyle.layout(copy)
    except Exception as exc:
        return {"layout": _refusal(exc)}
    return {"layout": report.format()[:200],
            "document sha": _sha(copy[DOCUMENT].decode("utf-8"))}


def probe_smarten(parts: Package) -> Answers:
    """`hygiene.smarten_parts`: what it changed, what it left ambiguous,
    and each text part afterwards."""
    from docxkit import hygiene  # noqa: PLC0415
    copy = dict(parts)
    try:
        report = hygiene.smarten_parts(copy)
    except Exception as exc:
        return {"smarten": _refusal(exc)}
    out: Answers = {"smarten": report.format()[:200]}
    for name in (DOCUMENT, FOOTNOTES, ENDNOTES):
        if name in copy:
            out[f"sha {name}"] = _sha(copy[name].decode("utf-8"))
    return out


def probe_table_spacing(xml: str) -> Answers:
    """`hygiene.table_spacing` on the body: what it spaced, pinned and
    skipped, and the body afterwards. Added 2026-12-20: the split of
    `hygiene.py` was the first change `oracle_reach` saw to it, and
    nothing reached it."""
    from docxkit import hygiene  # noqa: PLC0415
    try:
        out, report = hygiene.table_spacing(xml)
    except Exception as exc:
        return {"table_spacing": _refusal(exc)}
    return {"table_spacing": report.format()[:200],
            "document sha": _sha(out)}


#: Captions and mentions that capture an appendix LETTER. `placement`
#: keyed its blocks by `int` and raised on "A1" until 2026-12-14 (BACKLOG
#: S3), so the probe asks it about the shape that crashed.
_PLACEMENT_CAPTION = re.compile(
    r"^\s*(?:Таблица|Table)\s*([A-Z]?\d+)\s*[.:]", re.IGNORECASE)
_PLACEMENT_MENTION = re.compile(
    r"(?:таблиц\w*|table)\s*([A-Z]?\d+)", re.IGNORECASE)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _one_sheet(parts: Package) -> list[str]:
    """A render with every word on sheet 1: nothing straddles, and the
    measuring half of `audit` and `place` runs on every table."""
    from lxml import etree  # noqa: PLC0415
    root = etree.fromstring(parts[DOCUMENT])
    return [" ".join(t.text or "" for t in root.iter(_W + "t"))]


def probe_placement(parts: Package) -> Answers:
    """`placement`: the fit audit and `place` under an appendix-letter
    caption pattern, each with a one-sheet render, and the row writers
    `cant_split` and `keep_tail_with_notes` on every table exhibit — the
    findings, the placements, the refusals and the body afterwards
    (BACKLOG S3 and S4, 2026-12-14)."""
    from lxml import etree  # noqa: PLC0415

    from docxkit import exhibits, placement  # noqa: PLC0415
    from docxkit.errors import PackageError  # noqa: PLC0415
    out: Answers = {}
    try:
        fit = placement.audit(dict(parts), caption=_PLACEMENT_CAPTION,
                              render=_one_sheet)
        out["audit"] = (f"{fit.tables} tables: "
                        + "; ".join(str(f) for f in fit.findings))[:300]
    except Exception as exc:
        out["audit"] = _refusal(exc)
    try:
        placed, report = placement.place(
            dict(parts), caption=_PLACEMENT_CAPTION,
            mention=_PLACEMENT_MENTION, render=_one_sheet)
        out["place"] = report.format()[:300]
        out["place sha"] = _sha(placed[DOCUMENT])
    except Exception as exc:
        out["place"] = _refusal(exc)
    try:
        root = etree.fromstring(parts[DOCUMENT])
        body = root.find(_W + "body")
        split = tails = bare = 0
        for x in exhibits.exhibits(body) if body is not None else []:
            tbl = next((e for e in x.elements if e.tag == _W + "tbl"), None)
            if tbl is None:
                continue
            split += placement.cant_split(tbl)
            try:
                placement.keep_tail_with_notes(list(x.elements))
                tails += 1
            except PackageError:
                bare += 1
        out["rows"] = (f"{split} rows cantSplit, {tails} tails bound, "
                       f"{bare} tables without notes")
        out["rows sha"] = _sha(etree.tostring(root))
    except Exception as exc:
        out["rows"] = _refusal(exc)
    return out


def probe_structure(parts: Package) -> Answers:
    """The structure writers no probe ran until the winter review changed
    them (2026-12-20): `sections.renumber`, `renumber.shift_parts` across
    the notes, `equations.display` on every paragraph `inline_display`
    lists, and `placement.exhibit_block` and `landscape` on the first
    exhibits. Each answers with what it changed or the refusal it made."""
    from lxml import etree  # noqa: PLC0415

    from docxkit import (  # noqa: PLC0415
        equations,
        exhibits,
        placement,
        renumber,
        sections,
    )
    out: Answers = {}
    try:
        done = sections.renumber(dict(parts))
        out["sections"] = (f"{len(done.headings)} headings, "
                           f"{len(done.mentions)} mentions")
        for part, was, now in done.mentions:
            out[f"section mention {part} {was}"[:120]] = now[:80]
        out["sections sha"] = _sha(done.parts[DOCUMENT])
    except Exception as exc:
        out["sections"] = _refusal(exc)
    if hasattr(renumber, "shift_parts"):
        for label in ("Table", "Figure"):
            moved = dict(parts)
            try:
                renumber.shift_parts(moved, label, frm=1, by=1)
            except Exception as exc:
                out[f"{label} parts"] = _refusal(exc)
                continue
            # silent where the notes hold nothing of it, so a base
            # without the function answers alike there
            for name in (FOOTNOTES, ENDNOTES):
                if name in moved and moved[name] != parts[name]:
                    out[f"{label} {name}"] = _sha(moved[name])
    xml = parts[DOCUMENT].decode("utf-8")
    for n, m in enumerate(equations.inline_display(xml)[:40]):
        key = f"display {n} {_sha(m.group(0))[:8]}"
        try:
            out[key] = _sha(equations.display(m.group(0)))
        except Exception as exc:
            out[key] = _refusal(exc)
    try:
        body = etree.fromstring(parts[DOCUMENT]).find(_W + "body")
        found = exhibits.exhibits(body) if body is not None else []
    except Exception as exc:
        found = []
        out["exhibits"] = _refusal(exc)
    for x in found[:8]:
        key = f"block {x.caption}"[:100]
        try:
            block = placement.exhibit_block(dict(parts), x.caption[:40])
            out[key] = (f"{len(block.elements)} elements, ends a section "
                        f"{block.ends_a_section}")
        except Exception as exc:
            out[key] = _refusal(exc)
    for x in found[:2]:
        key = f"landscape {x.caption}"[:100]
        copy = dict(parts)
        try:
            placement.landscape(copy, x.caption[:40])
            out[key] = _sha(copy[DOCUMENT])
        except Exception as exc:
            out[key] = _refusal(exc)
    return out


def _on_document(probe: Callable[[str], Answers]
                 ) -> Callable[[Package], Answers]:
    """A probe of the body XML alone, given the package."""
    def run(parts: Package) -> Answers:
        return probe(parts[DOCUMENT].decode("utf-8"))
    return run


PROBES: dict[str, Callable[[Package], Answers]] = {
    "set_cell": _on_document(probe_set_cell),
    "insert_before": _on_document(probe_insert_before),
    "house": probe_house,
    "crossrefs": probe_crossrefs,
    "link_all": probe_link_all,
    "refile": probe_refile,
    "refstyle_convert": probe_refstyle_convert,
    "kept_bookmarks": probe_kept_bookmarks,
    "link_more": probe_link_more,
    "link_notes": probe_link_notes,
    "math_glyphs": probe_math_glyphs,
    "markup_view": probe_markup_view,
    "furniture_carry": probe_furniture_carry,
    "link_rest": probe_link_rest,
    "renumber": probe_renumber,
    "builders": probe_builders,
    "house_apply": probe_house_apply,
    "table_layout": probe_table_layout,
    "table_values": probe_table_values,
    "footnotes": probe_footnotes,
    "comments": probe_comments,
    "paragraphs": probe_paragraphs,
    "replace": probe_replace,
    "layer_tables": probe_layer_tables,
    "refstyle_layout": probe_refstyle_layout,
    "smarten": probe_smarten,
    "table_spacing": _on_document(probe_table_spacing),
    "placement": probe_placement,
    "structure": probe_structure,
}


def _read_package(path: str) -> Package:
    """The package's XML parts, and its PNG and JPEG media.

    The images are what the figure rule reads: without them every
    picture's own size is unknown, `house_apply` skipped every figure on
    both sides, and a broken resize printed "0 differ" while
    `oracle_reach` counted `_resize_figures` as measured (review,
    2026-11-15). Other media (EMF, WMF, embedded workbooks) nothing
    reads, and they can run to megabytes."""
    with zipfile.ZipFile(path) as z:
        return {n: z.read(n) for n in z.namelist()
                if n.endswith((".xml", ".rels"))
                or (n.startswith("word/media/")
                    and n.lower().endswith((".png", ".jpg", ".jpeg")))}


def worker(src: str, out: str, probes: list[str], files: list[str]) -> int:
    """One side: run the probes over the files with `src` first on path."""
    sys.path.insert(0, src)
    result: dict[str, dict[str, Answers]] = {}
    spent: dict[str, float] = {}
    for f in files:
        try:
            parts = _read_package(f)
            parts[DOCUMENT].decode("utf-8")
        except Exception as exc:
            result[f] = {"_": {"unreadable": type(exc).__name__}}
            continue
        result[f] = {}
        for name in probes:
            t0 = time.perf_counter()
            try:
                result[f][name] = PROBES[name](parts)
            except Exception as exc:
                result[f][name] = {"_probe": f"crashed: {exc!r}"[:200]}
            spent[name] = spent.get(name, 0.0) + time.perf_counter() - t0
    result["_seconds"] = {k: {"total": f"{v:.1f}"} for k, v in spent.items()}
    Path(out).write_bytes(json.dumps(result, ensure_ascii=False).encode())
    return 0


# ------------------------------------------------------------------ diff --


def diff(base: dict[str, dict[str, Answers]],
         head: dict[str, dict[str, Answers]]
         ) -> dict[str, list[tuple[str, str, str | None, str | None]]]:
    """probe -> [(file, key, base answer, head answer)] where they differ."""
    out: dict[str, list[tuple[str, str, str | None, str | None]]] = {}
    for f in sorted(set(base) | set(head)):
        b, h = base.get(f, {}), head.get(f, {})
        for probe in sorted(set(b) | set(h)):
            pb, ph = b.get(probe, {}), h.get(probe, {})
            for key in sorted(set(pb) | set(ph)):
                if pb.get(key) != ph.get(key):
                    out.setdefault(probe, []).append(
                        (f, key, pb.get(key), ph.get(key)))
    return out


def _extract(rev: str, into: Path) -> Path:
    """`rev`'s `src` tree, via git archive, under `into`."""
    tar = into / "src.tar"
    with tar.open("wb") as fh:
        subprocess.run(["git", "-C", str(ROOT), "archive", rev, "src"],
                       stdout=fh, check=True)
    with tarfile.open(tar) as t:
        t.extractall(into, filter="data")
    return into / "src"


def _side(src: Path, probes: list[str], files: list[str],
          out: Path) -> dict[str, dict[str, Answers]]:
    # The paths go in a FILE: on argv, 1,813 manuscript paths are 183,290
    # characters, and Windows refuses a command line past 32,767 with
    # WinError 206 before the worker starts (2026-11-14).
    listing = out.with_suffix(".files.json")
    listing.write_text(json.dumps(files), encoding="utf-8")
    subprocess.run([sys.executable, str(Path(__file__).resolve()),
                    "--worker", str(src), str(out), ",".join(probes),
                    str(listing)], check=True)
    loaded: dict[str, dict[str, Answers]] = json.loads(out.read_bytes())
    return loaded


def main(argv: list[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["--worker"]:
        src, out, names, listing = args_in[1:]
        files = json.loads(Path(listing).read_text(encoding="utf-8"))
        return worker(src, out, names.split(","), files)

    sys.path.insert(0, str(HERE))
    import sweep  # noqa: PLC0415  # pyright: ignore[reportMissingImports]

    from docxkit.console import utf8_stdout  # noqa: PLC0415
    utf8_stdout()
    ap = argparse.ArgumentParser(
        description="Old-vs-new oracle for the writers, over real "
                    "manuscripts.")
    ap.add_argument("roots", nargs="*")
    ap.add_argument("--base", default="HEAD")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--probe", action="append", choices=sorted(PROBES))
    ap.add_argument("--show", type=int, default=5)
    ap.add_argument("--expect-same", action="store_true")
    args = ap.parse_args(args_in)

    roots = sweep.corpus_roots(args.roots)
    if not roots:
        print(f"SKIPPED: no corpus — set {sweep.CORPUS_ENV} or pass roots")
        return SKIPPED
    # `get(…, "0") or 40` never reached the 40: "0" is a truthy string, so
    # an unset variable meant NO limit and the whole corpus (2026-11-14).
    limit = args.limit or int(os.environ.get(sweep.LIMIT_ENV) or 40)
    paths = sorted(p for root in roots for p in Path(root).rglob("*.docx")
                   if not sweep.SKIP.search(str(p)))
    chosen = [str(p) for p in sweep.sample(paths, limit)]
    if not chosen:
        print("SKIPPED: no .docx under the roots")
        return SKIPPED
    probes = args.probe or sorted(PROBES)
    with tempfile.TemporaryDirectory() as tmp:
        base_src = _extract(args.base, Path(tmp))
        base = _side(base_src, probes, chosen, Path(tmp) / "base.json")
        head = _side(ROOT / "src", probes, chosen, Path(tmp) / "head.json")
    seconds = head.pop("_seconds", {})
    base.pop("_seconds", None)
    found = diff(base, head)
    print(f"{len(chosen)} of {len(paths)} documents; base {args.base} vs "
          f"the working tree")
    for probe in probes:
        answers = sum(len(v.get(probe, {})) for v in head.values())
        rows = found.get(probe, [])
        # A probe that crashes on every document answers ONE key per
        # document, the same on both sides, and reads "0 differ".
        crashed = sum(1 for v in head.values() if "_probe" in v.get(probe, {}))
        spent = seconds.get(probe, {}).get("total", "?")
        print(f"  {probe}: {answers} answers, {len(rows)} differ"
              + (f", CRASHED on {crashed}" if crashed else "")
              + f" ({spent} s)")
        for f, key, b, h in rows[:args.show]:
            print(f"    {Path(f).name} {key}\n      base: {b}\n      "
                  f"head: {h}")
    return 1 if args.expect_same and found else 0


if __name__ == "__main__":
    sys.exit(main())
