r"""Citations and their bidirectional links — the public face.

The convention these papers use: the reference entry carries a bookmark
named for the work (``Halliday2020``) and the first in-text mention
carries the same name plus ``txt``, each hyperlinking to the other. So a
reader clicks a citation to reach the entry, and the entry to get back
to where it was discussed.

This module is the API. The work is layered beneath it, bottom-up, and
each layer imports only from the ones below:

===================  =====================================================
:mod:`_cite_grammar`  what a citation and a reference LOOK like
:mod:`_cite_repair`   bookmark and hyperlink surgery
:mod:`_cite_audit`    what is wrong with a document (reports, never fixes)
:mod:`_cite_build`    link_all / link_rest / unlink_by_anchor
===================  =====================================================

Everything those layers export is re-exported here, so
``from docxkit.citations import ...`` keeps working for every name it
ever offered — the papers' build scripts import from this path on every
run, and a split that moved a name would be a split that broke a build.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

# re-exported from _cite_audit: `as` form marks it deliberate
from ._cite_audit import _BOOKMARK_NAME_RE as _BOOKMARK_NAME_RE
from ._cite_audit import _KEY_SHAPE_RE as _KEY_SHAPE_RE
from ._cite_audit import _audit_findings as _audit_findings
from ._cite_audit import _doubled_links as _doubled_links
from ._cite_audit import audit_links as audit_links
from ._cite_audit import balanced_span as balanced_span
from ._cite_audit import unbalanced_span as unbalanced_span

# re-exported from _cite_build: `as` form marks it deliberate
from ._cite_build import LinkAllReport as LinkAllReport
from ._cite_build import LinkRestReport as LinkRestReport
from ._cite_build import (
    _entry_names_from_document as _entry_names_from_document,
)
from ._cite_build import _own_bookmark as _own_bookmark
from ._cite_build import _own_bookmarks as _own_bookmarks
from ._cite_build import link_all as link_all
from ._cite_build import link_rest as link_rest
from ._cite_build import unlink_by_anchor as unlink_by_anchor
from ._cite_grammar import _ACRONYM_RE as _ACRONYM_RE

# re-exported from _cite_grammar: `as` form marks it deliberate
from ._cite_grammar import AUTHORS_PATTERN as AUTHORS_PATTERN
from ._cite_grammar import DISCOURSE_LEADS as DISCOURSE_LEADS
from ._cite_grammar import IGNORED_LEADS as IGNORED_LEADS
from ._cite_grammar import REF_HEADINGS as REF_HEADINGS
from ._cite_grammar import REF_STOPS as REF_STOPS
from ._cite_grammar import YEAR_PATTERN as YEAR_PATTERN
from ._cite_grammar import Citation as Citation
from ._cite_grammar import KnownSurnames as KnownSurnames
from ._cite_grammar import Reference as Reference
from ._cite_grammar import _author_list as _author_list
from ._cite_grammar import _entry_keys as _entry_keys
from ._cite_grammar import anchor_names as anchor_names
from ._cite_grammar import bookmark as bookmark
from ._cite_grammar import citation_shape as citation_shape
from ._cite_grammar import (
    citations_clear_of as citations_clear_of,
)
from ._cite_grammar import extend_to_name as extend_to_name
from ._cite_grammar import find_citations as find_citations
from ._cite_grammar import hyperlink_field as hyperlink_field
from ._cite_grammar import key_for as key_for
from ._cite_grammar import known_surnames as known_surnames
from ._cite_grammar import lead_surname as lead_surname
from ._cite_grammar import link_in_para as link_in_para
from ._cite_grammar import masked_visible_text as masked_visible_text
from ._cite_grammar import parse_reference as parse_reference
from ._cite_grammar import reference_bounds as reference_bounds
from ._cite_grammar import reference_head as reference_head
from ._cite_grammar import references as references
from ._cite_grammar import resolve_lead as resolve_lead
from ._cite_grammar import strip_lead as strip_lead
from ._cite_grammar import wrap_visible_span as wrap_visible_span
from ._cite_grammar import year_list_tile as year_list_tile

# re-exported from _cite_repair: `as` form marks it deliberate
from ._cite_repair import delete_bookmark as delete_bookmark
from ._cite_repair import marker_bookmark as marker_bookmark
from ._cite_repair import next_bookmark_id as next_bookmark_id
from ._cite_repair import remove_outer_field as remove_outer_field
from ._cite_repair import respan_link as respan_link
from ._cite_repair import retarget_self_link as retarget_self_link
from ._cite_repair import rewrap_marker as rewrap_marker
from ._cite_repair import to_narrative as to_narrative
from ._cite_repair import to_parenthetical as to_parenthetical
from ._cite_repair import wrap_link_in_bookmark as wrap_link_in_bookmark
from ._xml import (
    DOCUMENT,
    ENDNOTES,
    FOOTNOTES,
    PARA_RE,
    Parts,
    internal_links,
    visible_text,
)
from ._xml import run_open_before as run_open_before
from .package import read_parts

__all__ = [
    "AUTHORS_PATTERN",
    "IGNORED_LEADS",
    "REF_HEADINGS",
    "REF_STOPS",
    "YEAR_PATTERN",
    "Citation",
    "LinkRestReport",
    "Reference",
    "anchor_names",
    "audit_links",
    "balanced_span",
    "bookmark",
    "check_citations",
    "citation_shape",
    "citations_clear_of",
    "delete_bookmark",
    "extend_to_name",
    "find_citations",
    "hyperlink_field",
    "key_for",
    "known_surnames",
    "link_all",
    "link_in_para",
    "link_rest",
    "marker_bookmark",
    "masked_visible_text",
    "next_bookmark_id",
    "parse_reference",
    "reference_bounds",
    "references",
    "remove_outer_field",
    "repair_plan",
    "respan_link",
    "retarget_self_link",
    "rewrap_marker",
    "to_narrative",
    "to_parenthetical",
    "unbalanced_span",
    "unlink_by_anchor",
    "wrap_link_in_bookmark",
    "wrap_visible_span",
    "year_list_tile",
]


# --------------------------------------------- the repair-plan writer ---

def _one_call(kind: str, name: str, issue: str,
              extra: str) -> tuple[str, str] | None:
    """The bucket and the proposal for a kind whose repair is ONE call.

    A table rather than three branches in `repair_plan`, which the
    MARKER OFF LINK kind took past the complexity limit (2026-09-12).
    """
    calls = {
        "MISPLACED MARKER": (
            "moved", (f'delete_bookmark(doc, "{name}") then '
                      f"marker_bookmark(doc, ENTRY_SIG, ...)   # {issue}")),
        "LATE MARKER": (
            "moved", (f'delete_bookmark(doc, "{name}") then '
                      f'wrap_link_in_bookmark(doc, "{extra}", "{name}", '
                      f'bid, which="first")   # {issue}')),
        "MARKER OFF LINK": (
            "marker", f'rewrap_marker(doc, "{name}")   # {issue}'),
        "SELF LINK": (
            ("self", (f'retarget_self_link(doc, "{name}", "{extra}")   '
                      f"# {issue}")) if extra
            else ("investigate", issue)),
        "DOUBLED LINK": (
            "nested", (f'remove_outer_field(doc, "{extra}", "{name}")   '
                       f"# VERIFY which target is the stale one first; "
                       f"{issue}")),
    }
    return calls.get(kind)


def _stale_call(name: str, issue: str, landing: int) -> tuple[str, str]:
    """The bucket and the proposal for a STALE BOOKMARK: deletion, unless
    a link still lands on it.

    No "VERIFY" hedge on the deletion: the audit checked the reference
    list and the work is not in it, where the other debris kinds only
    guess. But "the entry is gone" is not "nothing uses the bookmark".
    With `landing` links still pointing at it, deleting it makes each
    of them a BROKEN LINK — the plan proposing new damage, under the
    one heading that asks for no second look (re-check, 2026-12-20).
    Which way to mend that is the author's: put the entry back, or
    take the link off the mention. So it goes to a person.
    """
    if not landing:
        return "debris", f'delete_bookmark(doc, "{name}")   # {issue}'
    links = "1 link still points" if landing == 1 else (
        f"{landing} links still point")
    return "investigate", (
        f"{issue} — BUT {links} at it, and deleting the bookmark would "
        "break that: restore the entry, or take the link and the bookmark "
        f'out together (unlink_by_anchor(doc, "^{name}$"))')


def repair_plan(parts: Parts) -> str:
    """Classify the audit's findings into PROPOSED repairs, for a human.

    The LE, API10 and LI7 rounds ran the same forensic loop three times;
    the damage classes repeat, so the classification is mechanical even
    though the REPAIR must never be: every proposal names the evidence
    and the helper call a per-paper script would make, and the header
    says what the three rounds proved — anchors get verified by a
    person, because two of three Lutz diagnoses were wrong before the
    right one.
    """
    doc = parts[DOCUMENT].decode("utf-8")
    findings, _stats = _audit_findings(parts)
    bookmarks = set(_BOOKMARK_NAME_RE.findall(doc))
    # how many links land on each name: see `_stale_call`
    anchors = Counter(a for a, _ in internal_links(doc))
    paras = list(PARA_RE.finditer(doc))
    texts = [visible_text(m.group(0)) for m in paras]
    # BOTH note stores, and their prose as well as their machinery. What
    # this classifies from decides whether a bookmark is proposed for
    # DELETION, so a store it does not open is a live anchor called
    # debris: the endnote half of that was open in BACKLOG as S2 until
    # 2026-08-20, and the same argument covers the mentions — a work
    # cited only in a note is cited, and "not in cited_text" is one of
    # the three tests that make a marker debris.
    note_texts: list[str] = []          # NOT in `texts`: `references`
    for part in (FOOTNOTES, ENDNOTES):  # reads that, and a note is not
        note_xml = parts.get(part, b"").decode("utf-8")   # an entry
        if not note_xml:
            continue
        bookmarks |= set(_BOOKMARK_NAME_RE.findall(note_xml))
        anchors.update(a for a, _ in internal_links(note_xml))
        note_texts += [visible_text(m.group(0))
                       for m in PARA_RE.finditer(note_xml)]
    cited_text = {c.key for t in texts + note_texts
                  for c in find_citations(t)}

    # Bookmarks a LIVE reference entry still owns. Nothing may be called
    # debris while its entry is in the list, and the citation key is the
    # wrong evidence for that: `BhlerNiederberger2022` was minted by an
    # older strip-only stem, while the citation "Bühler-Niederberger
    # (2022)" keys as `bühlerniederberger_2022` — the two never meet, so
    # a live reference was proposed for deletion (2026-08-09). Asking
    # the ENTRY is what the backlog entry demanded, and `_own_bookmark`
    # already knows both stems and reads the body-level gap Word hoists
    # a marker into.
    entries = references(texts)
    # the SET of names, not `_entry_names_from_document`'s mapping: two
    # entries under one key have two names and that dict keeps only one,
    # so the other would read as debris and be proposed for deletion
    live = {own for _, own in _own_bookmarks(doc, entries, paras)}

    buckets: dict[str, list[str]] = {
        "wrap": [], "relink": [], "debris": [], "moved": [], "nested": [],
        "span": [], "marker": [], "self": [], "investigate": []}
    for f in findings:
        issue, name = f.message, f.subject
        if (call := _one_call(f.kind, name, issue, f.extra)):
            buckets[call[0]].append(call[1])
        elif f.kind == "BROKEN LINK":
            base = name.removesuffix("txt")
            if name.endswith("txt") and base in anchors:
                buckets["wrap"].append(
                    f'wrap_link_in_bookmark(doc, "{base}", "{name}", '
                    f"bid)   # {issue}")
            elif name.endswith("txt") and base in bookmarks:
                buckets["relink"].append(
                    f'link_in_para(para, CITE_TEXT, "{base}") + wrap '
                    f'"{name}"   # find the citation first; {issue}')
            else:
                buckets["investigate"].append(issue)
        elif f.kind == "STALE BOOKMARK":
            bucket, said = _stale_call(name, issue, anchors[name])
            buckets[bucket].append(said)
        elif f.kind in ("ORPHAN REF", "REF WITHOUT CITE"):
            km = _KEY_SHAPE_RE.match(name)
            key = (key_for(km.group(1), km.group(2)) if km else "?")
            if km and key not in cited_text and name + "txt" not in \
                    bookmarks and name not in live and name not in anchors:
                buckets["debris"].append(
                    f'delete_bookmark(doc, "{name}")   # VERIFY the entry '
                    f"text is truly gone; {issue}")
            elif name in live and f.kind == "REF WITHOUT CITE":
                buckets["relink"].append(
                    f'link_in_para(para, CITE_TEXT, "{name}")   # the ENTRY '
                    f"is still in the list, so this is a lost citation "
                    f"link, not debris; {issue}")
            elif f.kind == "ORPHAN REF":
                buckets["relink"].append(
                    f'link_in_para(para, CITE_TEXT, "{name}")   # first '
                    f"mention, then wrap {name}txt; {issue}")
            else:
                # A REF WITHOUT CITE none of the three readings fits: no
                # key to check against the citations, or a name whose
                # entry is not the one it sits at. It used to fall out
                # of the loop unfiled, and the header counts FINDINGS --
                # so the plan promised three issues and printed two, and
                # which one it had swallowed was left to the reader
                # (2026-08-19).
                buckets["investigate"].append(issue)
        elif f.kind == "UNBALANCED SPAN":
            # `extra` is the span the audit read as right, empty when it
            # could not read one. Before `respan_link` existed there was
            # nothing to propose and every one of these fell through to
            # "investigate" — while the papers wrote the repair
            # themselves, three times on one manuscript.
            if f.extra:
                buckets["span"].append(
                    f'respan_link(doc, "{name}", "{f.extra}")   # {issue}')
            else:
                buckets["investigate"].append(issue)
        elif f.kind == "BRACKETED SPAN":
            # Not `respan_link`, though it can narrow both edges now: that
            # rebuilds a FIELD as an element, and this paper's links are
            # mostly fields. `to_parenthetical` moves the same two
            # brackets and keeps the form.
            buckets["span"].append(
                f'to_parenthetical(doc, "{name}")   # {issue}')
        else:
            buckets["investigate"].append(issue)

    lines = [(f"REPAIR PLAN — {len(findings)} audit issue(s). Review EVERY "
              "anchor: the classification is mechanical, the repair is not."),
             ""]
    titles = {"wrap": "wrap the surviving link in its txt bookmark",
              "relink": "recreate the lost link (locate the citation)",
              "debris": "debris of a deleted entry — remove",
              "moved": "marker stranded by a paragraph move — re-place",
              "nested": "doubled link — untangle by hand",
              "span": "the link covers the wrong characters — move the edge",
             "marker": "back-link marker off its link — rebuild it",
             "self": "a link to itself — point it at its pair",
              "investigate": "no mechanical reading — investigate"}
    for key, title in titles.items():
        if buckets[key]:
            lines.append(f"== {title} ({len(buckets[key])})")
            lines += [f"  {x}" for x in buckets[key]]
            lines.append("")
    if not findings:
        lines = ["nothing to repair — the audit is clean"]
    return "\n".join(lines).rstrip()


def check_citations(docx_path: str | Path, *,
                    parts: Parts | None = None,
                    later_mentions: bool = False,
                    ignore: frozenset[str] | set[str] = IGNORED_LEADS,
                    accepted: bool = False) -> int:
    """Print the link audit for a manuscript; the count of issues found.

    The CLI entry (``docxkit citations``) and the drop-in replacement for
    the ported ``check_citation_links.py``: same contract (report to
    stdout, 0 issues means clean), same issue prefixes.

    ``later_mentions=True`` also reports each mention of an
    already-linked work that is itself plain text. The MENTION line
    below prints either way — a half-linked paper used to reach "ALL
    CHECKS PASSED" (Aging_Well, 20 of 73 plain), because every count
    here was about works.

    `parts` is a package the caller has ALREADY read, and it is how the
    CLI hands over the snapshot it takes when Word holds the file. This
    used to read `docx_path` itself whatever the caller had done, so
    `citations` alone of the read-only gates refused during an author
    round — while printing the snapshot banner that promises a result.
    `docx_path` is still what the report NAMES, so the header line says
    the manuscript rather than a temporary copy of it.

    ``accepted=True`` says, under the header, that `parts` is a redline's
    accepted view — what ``docxkit citations`` audits a redline as. The
    choice is the CLI's: this module sits below `tracked`.
    """
    if parts is None:
        parts = read_parts(docx_path)
    issues, stats = audit_links(parts, ignore=ignore,
                                later_mentions=later_mentions)
    print(f"Document: {docx_path}")
    if accepted:
        print("Read with every tracked change ACCEPTED (the file holds "
              "revisions)")
    print(f"Paragraphs: {stats['paragraphs']}")
    print(f"Bookmarks: {stats['bookmarks']} ({stats['cite_bookmarks']} "
          f"in-text, {stats['ref_bookmarks']} reference, "
          f"{stats['eq_bookmarks']} equation)")
    print(f"Hyperlinks: {stats['links']} total "
          f"({stats['broken']} broken, {stats['empty']} with no label, "
          f"{stats['unlinked']} unlinked citation-like mentions)")
    print(f"Mentions: {stats['mentions_linked']} of {stats['mentions']} "
          f"linked ({stats['later_unlinked']} later mentions of a linked "
          f"work are plain text)")
    print("=" * 60)
    if not issues:
        print("ALL CHECKS PASSED — no issues found.")
    else:
        print(f"FOUND {len(issues)} ISSUE(S):\n")
        for issue in issues:
            print(f"  - {issue}")
    return len(issues)
