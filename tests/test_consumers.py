r"""The consumer contract: what the papers actually import.

`__all__` declares 626 names across 35 modules. The nine papers here —
274 scripts — import 128 of them (measured 2026-09-01), and 20 of those
reach through a module private by name. That gap is the difference
between what the package OFFERS and what it has PROMISED, and until
`tools/consumers.py` wrote it down nothing recorded the second half:
`test_api_surface` pins that a name is listed, `tools/api_check.py`
guarded every listed name equally, and neither knew which names a
consumer is written against.

The snapshot is committed, so these run on any machine; refreshing it
needs the corpus and is `tools/consumers.py`'s job.

Two questions here. Does every recorded import still resolve — a paper
that breaks tomorrow breaks on exactly this list. And which of them go
through a private path, pinned as a set that may only SHRINK, because
each one is either a name to promote or a paper to migrate.
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import consumers  # pyright: ignore[reportMissingImports]

PAIRS = sorted(consumers.load())

#: Imports the papers make through a module whose name says private.
#: **This set may shrink and may not grow.** A new entry means a paper
#: was written against private machinery while nobody was looking.
#:
#: **Six of these are imported only by SPENT builders** — measured
#: 2026-09-02, and it is the difference between a to-do list and a
#: record. `set_run_text`, `own_properties`, `RUN_RE`,
#: `_cite_repair.field_spans` and both `_table_layout` entries appear
#: only under `scripts/applied/` or an archive folder: scripts that ran
#: once and are the record of a round. Under the forward-only rule that
#: `revision.doctor` applies, editing one falsifies the record, so they
#: stay here and are not work. `tools/consumers.py` prints which is
#: which.
#:
#: What is actionable is the LIVE half, and it is three files rather
#: than fourteen names. `Aging_Well/revision/scripts/r2_link_apparatus.py`
#: alone accounts for eight of them in one parenthesised import — the
#: field regexes, the hyperlink pattern, the run walk and the citation
#: grammar — which is a script building the citation apparatus out of
#: primitives while `citations.link_all` exists. That is the same shape
#: as the `_citation_audit` port CONTRIBUTING describes, and the
#: question it raises is not "promote these eight" but "can `citations`
#: do what this script does". If it can, eight entries leave at once.
PRIVATE = {
    ("docxkit._cite_grammar", "masked_visible_text"),
    ("docxkit._cite_grammar", "reference_head"),
    ("docxkit._cite_grammar", "visible_text"),
    ("docxkit._cite_repair", "field_spans"),
    ("docxkit._cite_repair", "next_bookmark_id"),
    ("docxkit._cite_repair", "wrap_link_in_bookmark"),
    ("docxkit._table_layout", "_column_needs"),
    ("docxkit._table_layout", "_side_margins"),
    ("docxkit._table_layout", "booktabs"),
    ("docxkit._table_layout", "plan_booktabs"),
    ("docxkit._xml", "DOCUMENT"),
    ("docxkit._xml", "ENDNOTES"),
    ("docxkit._xml", "FOOTNOTES"),
    ("docxkit._xml", "INSTR_ANCHOR_RE"),
    ("docxkit._xml", "INSTR_RE"),
    ("docxkit._xml", "PARA_RE"),
    ("docxkit._xml", "RUN_RE"),
    ("docxkit._xml", "_FIELD_RE"),
    ("docxkit._xml", "_HYPERLINK_EL_RE"),
    ("docxkit._xml", "field_spans"),
    ("docxkit._xml", "internal_links"),
    # LFP_Inflows' revise_assumptions_box.py, the 2026-12-06 Box 1 round
    # that reached into the layer; withdrawn, kept as the round's record.
    # Public as `docxkit.live_properties` since 2026-12-16
    ("docxkit._xml", "live_properties"),
    # AFI's revision/scripts/r8_redline.py (2026-12-11), folding glyphs
    # before a text comparison. Public as `docxkit.normalize_glyphs`
    # since 2026-12-16, so a path to move off
    ("docxkit._xml", "normalize_glyphs"),
    # LI7's revision/scripts/apply_sir1.py; also public as
    # `docxkit.citations.wrap_visible_span`, a path to move off
    ("docxkit._cite_grammar", "wrap_visible_span"),
    ("docxkit._xml", "own_properties"),
    ("docxkit._xml", "run_open_before"),
    ("docxkit._xml", "set_para_property"),
    ("docxkit._xml", "set_run_property"),
    ("docxkit._xml", "set_run_text"),
    ("docxkit._xml", "visible_text"),
    # 2026-10-09, four HPPA_Index scripts already in `scripts/applied/`
    # (spent). The public spelling has always existed —
    # `docxkit.revision.load_paper` — so this is a path to move off, not
    # machinery to promote.
    ("docxkit.revision._config", "load_paper"),
    # 2026-10-14, seen when the snapshot was refreshed after the review
    # of that day: HPPA_Index's `scripts/applied/streamline_comments.py`
    # (spent; the 500-line script `tracked.annotate_in_place` replaced)
    # and Misconceptions' `revision/do/W19_eh_7500.py`. `rescue_path` is
    # also public as `docxkit.revision.rescue_path`.
    ("docxkit._xml", "COMMENTS"),
    ("docxkit._xml", "Parts"),
    ("docxkit._xml", "delta_text"),
    ("docxkit._xml", "editable_text"),
    ("docxkit.revision._promote", "rescue_path"),
    # 2026-11-14, seen when the snapshot was refreshed in e84596f:
    # LFP_Inflows' `code/50_export/revise_*.py` (three scripts). Public
    # as `docxkit.tracked.rejected_view` since 2026-09-29, so like
    # `load_paper` a path to move off. e84596f refreshed the snapshot
    # without rerunning this test, and master carried it red.
    ("docxkit._tracked_gates", "rejected_view"),
    # 2026-12-15, seen when the snapshot was refreshed after the review
    # of that day: LI7's revision/scripts/apply_sir3.py and apply_sir4.py.
    # Public as `docxkit.citations.key_for`, which apply_sir1.py and
    # apply_sir2.py import, so a path to move off.
    ("docxkit._cite_grammar", "key_for"),
    # 2026-12-20, seen when the snapshot was refreshed in the table-round
    # push: AFI's revision/scripts/r22_redline.py and r22_spans.py, the
    # live r22 round. Neither has a public spelling — `element_spans`
    # (a tag's OUTERMOST spans, nesting-aware) and `run_spans` (THE run
    # walk) — so these are candidates to promote, as `live_properties`
    # and `normalize_glyphs` were on 2026-12-16, not paths to move off.
    ("docxkit._xml", "element_spans"),
    ("docxkit._xml", "run_spans"),
    # An underscore NAME from a public module is the same reach. The
    # pin read the module path only until 2026-12-16 (BACKLOG S4), so
    # these twenty arrived unseen; five came with the 2026-12-15
    # refresh (`comments._now`, the three `placement` row writers, and
    # `refstyle._list_key`). Pinned as they stand, so the next one shows.
    ("docxkit.comments", "_now"),
    ("docxkit.edit", "_links_to"),
    ("docxkit.edit", "_locate"),
    ("docxkit.edit", "_plain_runs"),
    ("docxkit.placement", "_flag"),
    ("docxkit.placement", "_ppr"),
    ("docxkit.placement", "_trpr"),
    ("docxkit.refstyle", "_fold"),
    ("docxkit.refstyle", "_list_key"),
    ("docxkit.renumber", "_shift_in_para"),
    ("docxkit.renumber", "_shift_names"),
    ("docxkit.revision", "_build"),
    ("docxkit.tables", "_RUN_RE"),
    ("docxkit.tables", "_SPAN_RE"),
    ("docxkit.tables", "_TC_RE"),
    ("docxkit.tables", "_TR_RE"),
    ("docxkit.tables", "_table_spans"),
    ("docxkit.tracked", "_accept"),
    ("docxkit.tracked", "_reject"),
    ("docxkit.tracked", "_simulate"),
}


def _private(module: str, name: str) -> bool:
    """Through a module private by name, or a private NAME of any."""
    last = module.rsplit(".", maxsplit=1)[-1]
    return last.startswith("_") or name.startswith("_")


#: The four promoted on 2026-09-01, with the public path they now have.
#: `_xml` is 41 of 58 modules' bottom layer and keeps its name; what
#: changed is that a paper no longer HAS to spell the underscore.
#: Nine more on 2026-09-29, from the refreshed snapshot (the six
#: private pairs it added are recorded above: the papers still spell the
#: old path, and a promotion gives them the public one to move to).
#: Two more on 2026-12-16, the two `_xml` helpers papers needed that had
#: no public spelling at all (BACKLOG S4).
PROMOTED = {"DOCUMENT": "docxkit", "PARA_RE": "docxkit",
            "RUN_RE": "docxkit", "visible_text": "docxkit",
            "ENDNOTES": "docxkit", "FOOTNOTES": "docxkit",
            "field_spans": "docxkit", "internal_links": "docxkit",
            "own_properties": "docxkit", "run_open_before": "docxkit",
            "set_para_property": "docxkit", "set_run_property": "docxkit",
            "set_run_text": "docxkit",
            "live_properties": "docxkit", "normalize_glyphs": "docxkit"}


def test_the_snapshot_is_not_empty():
    """A consumer list refreshed over zero scripts would be an empty
    promise that reads as a kept one — the `sweep` lesson, in the file
    the API gate reads."""
    assert len(PAIRS) > 100, f"only {len(PAIRS)} imports — was it refreshed?"


def _resolves(module: str, name: str) -> bool:
    """Does `from module import name` work, as a paper writes it?

    Either an attribute or a SUBMODULE: `from docxkit import body` is a
    legitimate import and `hasattr(docxkit, "body")` is False until
    something imports it, which is a fact about import order and not
    about the package's contract. Reading it as a missing name failed
    twelve of these on the first run.
    """
    mod = importlib.import_module(module)
    if hasattr(mod, name):
        return True
    try:
        importlib.import_module(f"{module}.{name}")
    except ImportError:
        return False
    return True


@pytest.mark.parametrize("module,name", PAIRS,
                         ids=[f"{m}.{n}" for m, n in PAIRS])
def test_every_import_a_paper_makes_still_resolves(module, name):
    """The list is only worth having if it is checked. A paper that
    breaks tomorrow breaks on exactly one of these lines."""
    assert _resolves(module, name), (
        f"a paper imports {name} from {module} and it is gone — either "
        f"restore it or migrate the paper, but not silently")


def test_the_private_path_imports_are_the_known_set():
    """Pinned so a new one cannot arrive unnoticed. Shrinking this is
    the work; growing it is the thing to notice."""
    found = {(m, n) for m, n in PAIRS if _private(m, n)}

    assert found <= PRIVATE, (
        f"a paper now reaches into private machinery that nothing "
        f"recorded: {sorted(found - PRIVATE)}")
    # Nothing is asserted the other way, and nothing can be: shrinking
    # is the work this list exists to see done. The line that stood here
    # (`assert not PRIVATE - found or True`) could not fail.


@pytest.mark.parametrize("module,name,private", [
    ("docxkit._xml", "PARA_RE", True),          # a private module
    ("docxkit.revision._config", "load_paper", True),
    ("docxkit.edit", "_locate", True),          # a private NAME
    ("docxkit.revision", "_build", True),       # ...a private submodule
    ("docxkit.edit", "replace_in_para", False),
    ("docxkit", "visible_text", False),
])
def test_a_private_NAME_is_a_private_import_whatever_the_module(
        module, name, private):
    """BACKLOG S4, 2026-12-16: the pin read the module path alone, so
    `from docxkit.edit import _locate` passed as public and twenty such
    imports arrived unrecorded."""
    assert _private(module, name) is private


def test_the_promoted_names_are_importable_from_the_public_path():
    """The four the review promoted. The papers still spell them
    `docxkit._xml` and the entries above say so; what this holds is that
    the public spelling EXISTS, so a paper being touched can move."""
    for name, module in PROMOTED.items():
        mod = importlib.import_module(module)
        assert hasattr(mod, name), f"docxkit.{name} was promoted; keep it"
        assert name in mod.__all__


def test_a_consumed_name_lives_in_the_module_it_is_imported_from():
    """`from docxkit.x import y` has to work as written, not only
    because `y` happens to be re-exported somewhere else. This is what
    makes the list usable as the strict tier in `api_check`."""
    for module, name in PAIRS:
        assert _resolves(module, name), f"{module}.{name}"
