"""`tracked.build` as stages: the policy value, the declared repairs, and
the reject-side judge it shares with `revision validate`.

The split itself is held by a replay rather than here: seven real Compare
outputs (Month_of_birth R35 with moves on and off, Life_Expectancy,
CC_age_gap, HPPA, AFI v12->v13, FLOPs v34->v35) fed through the old and
the new `build` with every refusal off and with the defaults gave
byte-identical packages, findings, progress lines and refusal texts
(2026-11-28). What is tested here is what the split ADDED.
"""
from __future__ import annotations

import dataclasses
from collections import Counter

import pytest
from conftest import clean_document, make_parts, para, run
from test_tracked_build import _FakeWordModule

from docxkit import tracked
from docxkit._xml import DOCUMENT

# ------------------------------------------------------------ the policy


def test_the_presets_are_the_three_combinations_the_callers_spelled_out():
    assert tracked.BuildPolicy() == tracked.DIRECT
    assert tracked.BuildPolicy(reject_check=False) == tracked.PROTOCOL
    assert tracked.BuildPolicy(
        reject_check=False, accept_check=False, lint_check=False,
        verify_in_word=False, force=True) == tracked.PROBE


def test_a_policy_BESIDE_a_switch_moved_off_its_default_is_refused(sources):
    """Two answers to one question; preferring either silently makes the
    other a lie in the caller's source."""
    original, revised, out = sources

    with pytest.raises(TypeError, match="not both") as refused:
        tracked.build(original, revised, out, policy=tracked.PROBE,
                      reject_check=False)
    assert "reject_check=False" in str(refused.value)
    assert not out.exists()


def test_a_policy_DECIDES_what_refuses(monkeypatch, sources):
    """PROBE writes the deliverable over a lint finding that DIRECT refuses
    on — the same switch, as one value."""
    from docxkit.errors import PackageError

    loose = clean_document().replace(
        "</w:body>", "<w:r><w:t>loose</w:t></w:r></w:body>")
    original, revised, out = sources
    monkeypatch.setattr(tracked, "_word", _FakeWordModule(loose))

    with pytest.raises(PackageError, match="would not open cleanly"):
        tracked.build(original, revised, out,
                      policy=dataclasses.replace(tracked.DIRECT,
                                                 verify_in_word=False))
    report = tracked.build(original, revised, out, policy=tracked.PROBE)

    assert report.lint and out.exists()


# ------------------------------------------------- the declared repairs


def test_every_repair_declares_an_invariant_that_EXISTS():
    passes = tracked.REPAIRS + tracked.AFTER_GATES
    names = [p.name for p in passes]

    assert len(set(names)) == len(names)
    for step in passes:
        assert step.keeps == "nothing" or step.keeps in tracked.INVARIANTS


def _round(body: str) -> tracked._Round:
    parts = make_parts(para(run(body)))
    return tracked._Round(parts=parts, original=dict(parts),
                          revised=dict(parts), report=tracked.BuildReport(),
                          say=lambda _: None, carry=(), whitespace=True,
                          classify=None, generic=None, tables="",
                          author="A")


def _rewrites_the_body(text: str):
    def step(run_: tracked._Round) -> None:
        run_.parts[DOCUMENT] = make_parts(para(run(text)))[DOCUMENT]
    return step


def test_a_pass_that_changes_what_it_KEEPS_is_named_in_the_report():
    """The point of declaring: a gate that fails after the repairs can
    be traced to the pass that changed the words."""
    said: list[str] = []
    round_ = dataclasses.replace(_round("Before."), say=said.append)
    bad = tracked.Repair("bad pass", _rewrites_the_body("After."),
                         "the words")

    tracked._repair(round_, (bad,))

    (note,) = round_.report.repair_breaks
    assert note.startswith("bad pass changed the words")
    assert any("WARNING: repair bad pass" in s for s in said)
    assert [f.code for f in round_.report.findings()] == ["REPAIR_BREAKS"]


def test_a_READER_that_writes_anything_is_named():
    round_ = _round("Text.")

    def writes(run_: tracked._Round) -> None:
        run_.parts["word/settings.xml"] = b"<w:settings/>"

    tracked._repair(round_, (tracked.Repair("reader", writes, "nothing"),))

    assert round_.report.repair_breaks == [
        "reader changed the package (word/settings.xml), which it "
        "declares it keeps"]


@pytest.mark.parametrize(("keeps", "broken"), [
    ("the rejected words", False),     # the accept side may move
    ("the words", True),
])
def test_an_invariant_is_measured_on_the_VIEW_it_names(keeps, broken):
    """An insertion changes the accepted words and not the rejected ones:
    what `return note spaces` is allowed to do and nothing else is."""
    from conftest import ins
    round_ = _round("Kept.")

    def inserts(run_: tracked._Round) -> None:
        run_.parts[DOCUMENT] = make_parts(
            para(run("Kept.") + ins(" added")))[DOCUMENT]

    tracked._repair(round_, (tracked.Repair("p", inserts, keeps),))

    assert bool(round_.report.repair_breaks) is broken


def test_a_pass_that_changes_only_MARKUP_keeps_the_words():
    """Bookmarks, comment anchors and a hoisted link are tags: the words
    of both views are the same."""
    round_ = _round("Text.")

    def marks(run_: tracked._Round) -> None:
        run_.parts[DOCUMENT] = make_parts(para(
            '<w:bookmarkStart w:id="1" w:name="b"/>' + run("Text.")
            + '<w:bookmarkEnd w:id="1"/>'))[DOCUMENT]

    tracked._repair(round_, (tracked.Repair("m", marks, "the words"),))

    assert round_.report.repair_breaks == []


# ------------------------------------------- the shared reject-side judge


def test_validate_asks_the_SAME_judge_as_the_build(monkeypatch, tmp_path):
    """One function, so a new cause reaches both ladders. Asked of the
    call itself, on both sides: a ladder that stopped calling the judge
    would still pass every test that only checks its answer."""
    from conftest import write

    from docxkit import revision

    asked: list[str] = []

    def judge(who):
        def _judge(base, rejected, carried):
            asked.append(who)
            return []
        return _judge

    monkeypatch.setattr(revision._validate, "reject_structure",
                        judge("validate"))
    monkeypatch.setattr(tracked, "reject_structure", judge("build"))
    body = make_parts(para(run("Same.")))
    batch = write(tmp_path / "batch.docx", body)
    base = write(tmp_path / "prev.docx", body)

    tracked._judge_views(_round("Same."))
    revision.validate(batch, base, use_word=False)

    assert asked == ["build", "validate"]


def test_reject_structure_is_the_three_judgments_in_order():
    base = make_parts(para('<w:bookmarkStart w:id="1" w:name="kept"/>'
                           + run("A.") + '<w:bookmarkEnd w:id="1"/>'))
    rejected = make_parts(para(run("A.")))

    found = tracked.reject_structure(base, rejected, Counter())

    assert found == (tracked.structure_diff(
        tracked.structure_counts(base), tracked.structure_counts(rejected),
        skip=("bookmarkStart",))
        + tracked.bookmark_changes(base, rejected, Counter())
        + tracked.cell_property_changes(base, rejected))
    assert any("kept" in f for f in found)
