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


@pytest.mark.parametrize(("preset", "switch", "value"), [
    ("PROTOCOL", "reject_check", True),   # the one dropped in silence
    ("PROBE", "lint_check", True),
    ("DIRECT", "verify_in_word", False),
])
def test_a_switch_that_DISAGREES_with_the_policy_beside_it_is_refused(
        monkeypatch, sources, preset, switch, value):
    """Two answers to one question; preferring either silently makes the
    other a lie in the caller's source. A switch written AT its default
    is an answer too: `PROTOCOL, reject_check=True` dropped the True and
    published an unrejectable redline (review of 2026-12-15). The way
    out it names is one value."""
    original, revised, out = sources
    monkeypatch.setattr(tracked, "_word", _FakeWordModule(clean_document()))
    policy = getattr(tracked, preset)

    with pytest.raises(TypeError, match="disagree") as refused:
        tracked.build(original, revised, out, policy=policy,
                      **{switch: value})

    said = str(refused.value)
    assert f"{switch}={value}" in said
    assert f"dataclasses.replace(policy, {switch}={value})" in said
    assert not out.exists()


@pytest.mark.parametrize("preset", ["DIRECT", "PROTOCOL", "PROBE"])
def test_switches_that_AGREE_with_the_policy_are_the_policy(
        monkeypatch, sources, preset):
    """The same answer twice is one answer: every switch written out
    beside the policy it spells builds as the policy alone does. A
    switch moved off DIRECT's default was refused here whatever the
    policy said."""
    original, revised, out = sources
    monkeypatch.setattr(tracked, "_word", _FakeWordModule(clean_document()))
    policy = dataclasses.replace(getattr(tracked, preset),
                                 verify_in_word=False)

    tracked.build(original, revised, out, policy=policy,
                  **dataclasses.asdict(policy))

    assert out.exists()


def test_a_switch_LEFT_OUT_takes_the_policy_and_alone_spells_DIRECT():
    """Read off the call, not the value: the defaults stay in the
    signature, which every paper reads (`tools/api_check.py`)."""
    import inspect

    stated = tracked._resolve_policy
    params = inspect.signature(tracked.build).parameters

    assert {n: params[n].default for n in tracked._SWITCHES} == \
        dataclasses.asdict(tracked.DIRECT)
    assert stated(tracked.PROBE) == tracked.PROBE
    assert stated(None, reject_check=False) == tracked.PROTOCOL
    assert stated(None) == tracked.DIRECT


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


def _keeps(name: str) -> str:
    return next(r.keeps for r in tracked.REPAIRS + tracked.AFTER_GATES
                if r.name == name)


def _rewritten(body: str, **extra: str) -> tracked._Round:
    parts = make_parts(body, extra=extra)
    return dataclasses.replace(_round("x"), parts=parts,
                               original=dict(parts), revised=dict(parts))


def _breaks(round_: tracked._Round, keeps: str, **parts: str) -> bool:
    """Whether a pass writing `parts` (by name) breaks `keeps`."""
    def writes(run_: tracked._Round) -> None:
        for name, xml in parts.items():
            run_.parts[name.replace("_", "/", 1) + ".xml"] = (
                make_parts(xml)[DOCUMENT] if name == "word_document"
                else xml.encode("utf-8"))

    tracked._repair(round_, (tracked.Repair("p", writes, keeps),))
    return bool(round_.report.repair_breaks)


_CITE = para(run("See "), '<w:hyperlink w:anchor="Lee2010">'
             + run("Lee 2010") + "</w:hyperlink>", run("."))


def _entries(*names: str) -> str:
    """The reference list, its three entries marked by `names` in turn."""
    words = ["Kim, J. (2012).", "Lee, K. (2010).", "Wu, L. (2014)."]
    return "".join(
        para(f'<w:bookmarkStart w:id="{i}" w:name="{name}"/>' + run(entry)
             + f'<w:bookmarkEnd w:id="{i}"/>')
        for i, (name, entry) in enumerate(zip(names, words, strict=True),
                                          3))


@pytest.mark.parametrize("step", ["carry rewrites", "comment revisions",
                                  "people registry", "hoist links"])
def test_a_pass_that_moves_ANCHORS_is_named_by_its_invariant(step):
    """Review of 2026-12-15: the passes that cut anchors in and out
    declared only the words, and a link onto another target or a
    bookmark onto other words keeps every word in place. Each such pass
    names it now."""
    body = _CITE + _entries("Kim2012", "Lee2010", "Wu2014")
    retargeted = body.replace('w:anchor="Lee2010"', 'w:anchor="Wu2014"')
    moved = _CITE + _entries("Kim2012", "Wu2014", "Lee2010")

    assert _breaks(_rewritten(body), _keeps(step), word_document=retargeted)
    assert _breaks(_rewritten(body), _keeps(step), word_document=moved)
    assert not _breaks(_rewritten(body), _keeps(step),
                       word_document=body.replace("<w:r>", "<w:r >"))


def test_the_replant_may_give_the_REJECTED_view_its_bookmark_and_no_more():
    """What the replant is FOR moves an anchor: the rejected view gains
    the bookmark Compare left on inserted text. So it keeps the words
    and the ACCEPTED view's anchors, and the stronger invariant would
    call its one repair a break."""
    label = "Chen and Park 2021"
    stamp = 'w:author="Revision" w:date="2026-07-29T00:00:00Z"'
    deleted = (f'<w:del w:id="91" {stamp}><w:r><w:delText>{label}'
               f"</w:delText></w:r></w:del>")
    inserted = f'<w:ins w:id="92" {stamp}>{run(label)}</w:ins>'
    start = '<w:bookmarkStart w:id="7" w:name="Chen2021txt"/>'
    end = '<w:bookmarkEnd w:id="7"/>'
    compared = para(deleted + f'<w:ins w:id="92" {stamp}>{start}'
                    f"{run(label)}{end}</w:ins>")
    replanted = para(start + deleted + inserted + end)
    keeps = _keeps("replant bookmarks")

    assert not _breaks(_rewritten(compared), keeps,
                       word_document=replanted)
    assert _breaks(_rewritten(compared), "the words and anchors",
                   word_document=replanted)
    # off the label in the ACCEPTED view, every word where it was
    assert _breaks(_rewritten(compared), keeps, word_document=para(
        deleted + inserted + start + end))


def test_a_FOOTER_is_one_of_the_stories_an_invariant_reads():
    """No repair exists to change what every page prints, and none was
    measured there: the footer was not a story, so a pass rewriting it
    stopped at the short-circuit."""
    footer = ('<w:ftr xmlns:w="http://schemas.openxmlformats.org/'
              'wordprocessingml/2006/main">{}</w:ftr>')
    round_ = _rewritten(para(run("Body.")),
                        **{"word/footer3.xml": footer.format(
                            para(run("Working paper 2025")))})

    assert _breaks(round_, "the words", word_footer3=footer.format(
        para(run("Working paper 2026"))))


@pytest.mark.parametrize(("prose", "math", "broken"), [
    ("1990–2000", "a−b", False),   # Word's own downgrade: kept
    ("1990-2000", "a−b", True),         # an edited prose dash: a break
])
def test_math_glyphs_aside_folds_INSIDE_equations_only(prose, math, broken):
    """The fold excused the prose too, so an edited en dash in the text
    read as Word's equation downgrade — the narrowing `validate` made on
    2026-11-25, missed here."""
    def body(text: str, maths: str) -> str:
        return para(run(text), f"<m:oMath><m:r><m:t>{maths}</m:t></m:r>"
                    "</m:oMath>")
    round_ = _rewritten(body("1990–2000", "a-b"))

    assert _breaks(round_, _keeps("restore math glyphs"),
                   word_document=body(prose, math)) is broken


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


def test_validate_asks_the_SAME_text_judge_as_the_build(monkeypatch,
                                                        tmp_path):
    """The TEXT half of the reject side was validate's alone until
    2026-12-15 — and read no endnote, and `build` read no link. One
    judge now, asked by both, as the structure half already was."""
    from conftest import write

    from docxkit import revision

    asked: list[str] = []
    real = tracked.reject_text

    def judge(who):
        def _judge(base, rejected):
            asked.append(who)
            return real(base, rejected)
        return _judge

    monkeypatch.setattr(revision._validate, "reject_text", judge("validate"))
    monkeypatch.setattr(tracked, "reject_text", judge("build"))
    body = make_parts(para(run("Same.")))
    batch = write(tmp_path / "batch.docx", body)
    base = write(tmp_path / "prev.docx", body)

    tracked._judge_views(_round("Same."))
    revision.validate(batch, base, use_word=False)

    assert asked == ["build", "validate"]


# ------------------------- the build over a package Compare "returned"

_STAMP = 'w:author="Revision" w:date="2026-07-29T00:00:00Z"'


def _build_over(monkeypatch, tmp_path, original, revised, redline, **kw):
    """`build` with Compare's answer given as a package: every stage after
    it runs for real, on endnotes, links and pictures the Flat OPC fake
    has no room for."""
    from conftest import write

    o = write(tmp_path / "original.docx", original)
    v = write(tmp_path / "revised.docx", revised)
    out = tmp_path / "redline.docx"
    monkeypatch.setattr(tracked, "_compare_in_word",
                        lambda *_a, **_k: dict(redline))
    return tracked.build(o, v, out, **kw), o, out


def _endnotes(*texts: str) -> str:
    from conftest import NS
    return (f"<w:endnotes {NS}>" + "".join(
        f'<w:endnote w:id="{i}">{para(run(t))}</w:endnote>'
        for i, t in enumerate(texts, 1)) + "</w:endnotes>")


def _noted(*texts: str) -> dict[str, bytes]:
    refs = "".join(f'<w:r><w:endnoteReference w:id="{i}"/></w:r>'
                   for i in range(1, len(texts) + 1))
    return make_parts(para(run("Body text"), refs, run(".")),
                      extra={"word/endnotes.xml": _endnotes(*texts)})


#: Three endnotes, the third rewritten with no revision on it.
_NOTES = ("Data are from the 2019 survey.", "Weights are household.",
          "Prices are in 2010 dollars.")
_NOTES_NOW = (*_NOTES[:2], "Prices are in 2015 dollars.")


def test_an_ENDNOTE_changed_with_no_revision_FAILS_both_ladders(
        monkeypatch, tmp_path):
    """Review of 2026-12-15: a direct build refused it and `revision
    validate` passed it, because gate 5 compared the body's paragraphs
    and the body's and footnotes' characters only."""
    from docxkit import revision
    from docxkit.errors import PackageError

    direct = dataclasses.replace(tracked.DIRECT, verify_in_word=False)
    with pytest.raises(PackageError, match="does NOT reproduce"):
        _build_over(monkeypatch, tmp_path, _noted(*_NOTES),
                    _noted(*_NOTES_NOW), _noted(*_NOTES_NOW), policy=direct)
    report, base, out = _build_over(
        monkeypatch, tmp_path, _noted(*_NOTES), _noted(*_NOTES_NOW),
        _noted(*_NOTES_NOW),
        policy=dataclasses.replace(direct, reject_check=False))
    checked = revision.validate(out, base, use_word=False)

    assert checked.reject_matches_baseline is False
    assert checked.exit_code != 0
    assert report.unrejectable, "built, and still said"
    assert checked.reject_detail["endnotes"] is False
    assert checked.reject_detail["paragraphs"] is False
    assert [g for g in checked.glyph_diff if g.startswith("(endnotes)")]


def test_the_reject_refusal_names_a_way_out_a_POLICY_caller_can_TAKE(
        monkeypatch, tmp_path):
    """"Pass reject_check=False" beside a policy was a TypeError until
    2026-12-15, and is still one beside a policy that says otherwise:
    the advice names the one-value spelling, and taking it builds."""
    from docxkit.errors import PackageError

    direct = dataclasses.replace(tracked.DIRECT, verify_in_word=False)
    with pytest.raises(PackageError) as refused:
        _build_over(monkeypatch, tmp_path, _noted(*_NOTES),
                    _noted(*_NOTES_NOW), _noted(*_NOTES_NOW), policy=direct)
    advice = "dataclasses.replace(policy, reject_check=False)"

    assert advice in str(refused.value)
    _report, _base, out = _build_over(
        monkeypatch, tmp_path, _noted(*_NOTES), _noted(*_NOTES_NOW),
        _noted(*_NOTES_NOW),
        policy=dataclasses.replace(direct, reject_check=False))
    assert out.exists()


def _cited(*inner: str) -> dict[str, bytes]:
    entry = para('<w:bookmarkStart w:id="1" w:name="Smith2020"/>'
                 + run("Smith, J. 2020. A book.")
                 + '<w:bookmarkEnd w:id="1"/>')
    return make_parts("".join(inner) + entry)


def _link(inner: str) -> str:
    return f'<w:hyperlink w:anchor="Smith2020">{inner}</w:hyperlink>'


def test_a_LINK_lost_on_reject_is_refused_by_the_build_validate_reads(
        monkeypatch, tmp_path):
    """Review of 2026-12-15: a direct build published a redline whose
    Reject All lost a citation's link — every paragraph's words came
    back — and `revision validate` failed it on LINKS. The build asks
    the same judge now, and says what validate says."""
    from docxkit import revision
    from docxkit.errors import PackageError

    original, revised = (
        _cited(para(run(lead, preserve=True), _link(run("Smith 2020")),
                    run(".")))
        for lead in ("See ", "Read "))
    # Compare's shape: the old words deleted whole, the link around an
    # insertion — so rejecting gives the words back without it
    redline = _cited(
        f'<w:p><w:del w:id="10" {_STAMP}><w:r><w:delText xml:space='
        f'"preserve">See Smith 2020</w:delText></w:r></w:del>'
        f'<w:ins w:id="11" {_STAMP}>{run("Read ", preserve=True)}</w:ins>'
        + _link(f'<w:ins w:id="12" {_STAMP}>{run("Smith 2020")}</w:ins>')
        + run(".") + "</w:p>")
    direct = dataclasses.replace(tracked.DIRECT, verify_in_word=False)

    with pytest.raises(PackageError, match="links") as refused:
        _build_over(monkeypatch, tmp_path, original, revised, redline,
                    policy=direct)
    report, base, out = _build_over(
        monkeypatch, tmp_path, original, revised, redline,
        policy=dataclasses.replace(direct, reject_check=False))
    checked = revision.validate(out, base, use_word=False)

    assert checked.lost_links
    assert report.unrejectable_links == [
        f"link LOST on reject: {x}" for x in checked.lost_links]
    assert all(line in str(refused.value)
               for line in report.unrejectable_links)


def test_the_ACCEPTED_view_s_structure_refuses_under_PROTOCOL_too(
        monkeypatch, tmp_path):
    """Review of 2026-12-15: the accepted view's structure rode in the
    rejected view's list, refused only under `reject_check` — which
    `revision build` turns off, and no later gate reads that view. A
    picture lost on accept published. Its own list now, refused under
    `accept_check` with the accept side's way out, and said as found."""
    from docxkit._tracked_report import _ACCEPT_ESCAPE
    from docxkit.errors import PackageError

    drawing = "<w:r><w:drawing/></w:r>"
    original = make_parts(para(run("Intro.")))
    revised = make_parts(para(drawing + run("Figure 1")) + para(run("Intro.")))
    mark = f'<w:pPr><w:rPr><w:ins w:id="5" {_STAMP}/></w:rPr></w:pPr>'
    redline = make_parts(f'<w:p>{mark}<w:ins w:id="6" {_STAMP}>'
                         f"{run('Figure 1')}</w:ins></w:p>"
                         + para(run("Intro.")))
    protocol = dataclasses.replace(tracked.PROTOCOL, verify_in_word=False)

    with pytest.raises(PackageError, match="accepted view") as refused:
        _build_over(monkeypatch, tmp_path, original, revised, redline,
                    policy=protocol)
    said: list[str] = []
    report, _, _out = _build_over(
        monkeypatch, tmp_path, original, revised, redline,
        policy=dataclasses.replace(protocol, accept_check=False),
        progress=said.append)

    assert report.structure_diff == []
    assert report.accepted_structure
    assert all(d in str(refused.value) for d in report.accepted_structure)
    assert str(refused.value).endswith(_ACCEPT_ESCAPE)
    assert [s for s in said if "STRUCTURE once accepted" in s] == [
        f"  STRUCTURE once accepted: {d}" for d in report.accepted_structure]
    assert "ACCEPTED_STRUCTURE" in {f.code for f in report.blocking()}


def test_validate_judges_a_picture_by_its_BYTES(tmp_path):
    """Review of 2026-12-15: gate 1 read `lost_parts` by name, so
    Compare renumbering the media from 1 reported the renamed pictures
    lost and the one really gone kept — its name held another."""
    from conftest import write

    from docxkit import revision

    body = make_parts(para(run("Text.")))
    pictures = [b"\x89PNG-chart", b"\x89PNG-map", b"\x89PNG-photo"]
    base = write(tmp_path / "prev.docx", {**body, **{
        f"word/media/image{n}.png": blob
        for n, blob in zip((1, 3, 5), pictures, strict=True)}})
    batch = write(tmp_path / "batch.docx", {
        **body, "word/media/image1.png": pictures[2],
        "word/media/image2.png": pictures[1]})

    checked = revision.validate(batch, base, use_word=False)

    assert checked.lost_parts == ["word/media/image1.png"]


# ------------------------------------- the mutation round of 2026-12-21 --
#
# What the build SAYS and when it judges, read off `build` itself. The
# lists were each tested where they are computed; that they reach the
# progress stream, and which switch of the report silences one, was not.

#: An en dash the redline holds as a hyphen with no revision on it: one
#: paragraph and one character that Reject All cannot give back.
_DASHED = "Prices rose 3–5 percent."
_HYPHENED = "Prices rose 3-5 percent."


def _build_resolving(monkeypatch, tmp_path, original, revised, redline,
                     resolved, **kw):
    """`_build_over`, with Compare's Word session reporting `resolved`
    math revisions accepted — the one number of its report the judges
    read."""
    from conftest import write

    def compared(*_a, report, **_k):
        report.math_resolved = resolved
        return dict(redline)

    o = write(tmp_path / "original.docx", original)
    v = write(tmp_path / "revised.docx", revised)
    monkeypatch.setattr(tracked, "_compare_in_word", compared)
    return tracked.build(o, v, tmp_path / "redline.docx", **kw)


def test_the_CHARACTERS_are_judged_unless_math_was_resolved(
        monkeypatch, tmp_path):
    """An accepted math revision is one the author was not offered, by
    design, so its characters are not a finding — and with none accepted
    every character Reject All changes is one. The switch is the count
    of math resolved, read here both ways."""
    from docxkit._tracked_gates import reject_text

    original = make_parts(para(run(_DASHED)) + para(run("End.")))
    redline = make_parts(para(run(_HYPHENED)) + para(run("End.")))
    expected = reject_text(original, redline).glyph_findings()

    judged = _build_resolving(monkeypatch, tmp_path, original, redline,
                              redline, 0, policy=tracked.PROBE)
    excused = _build_resolving(monkeypatch, tmp_path, original, redline,
                               redline, 3, policy=tracked.PROBE)

    assert len(expected) == 1 and "U+2013" in expected[0]
    assert judged.unrejectable_glyphs == expected
    assert excused.unrejectable_glyphs == []
    assert len(excused.unrejectable) == 1, "the paragraph still is"


def test_EVERY_unrejectable_finding_is_said_as_it_is_found(
        monkeypatch, tmp_path):
    """Turning the reject gate off is for looking at the artefact, so
    each paragraph, link and character it would have refused on is said
    — a build that only counted them printed nothing to look for."""
    original = _cited(para(run(_DASHED)) + para(
        run("See ", preserve=True), _link(run("Smith 2020")), run(".")))
    redline = _cited(para(run(_HYPHENED)) + para(
        run("See ", preserve=True), run("Smith 2020"), run(".")))
    said: list[str] = []

    report, _, _out = _build_over(monkeypatch, tmp_path, original, redline,
                                  redline, policy=tracked.PROBE,
                                  progress=said.append)

    assert len(report.unrejectable) == 1
    assert len(report.unrejectable_links) == 1
    assert len(report.unrejectable_glyphs) == 1
    assert [s for s in said if "UNREJECTABLE" in s] == [
        f"  UNREJECTABLE {found}" for found in (
            *report.unrejectable, *report.unrejectable_links,
            *report.unrejectable_glyphs)]


@pytest.mark.parametrize(("body", "names", "silent"), [
    ((_DASHED, "End."), "over-eager math accept", "FINAL paragraph"),
    (("Start.", _DASHED), "FINAL paragraph", "over-eager math accept"),
], ids=["no named cause: the math accept is offered",
        "a named cause: it is said, and the guess is not"])
def test_the_UNREJECTABLE_refusal_guesses_only_when_it_has_no_cause(
        monkeypatch, tmp_path, body, names, silent):
    """`resolve_math=False` is the usual way out and a guess. Where the
    build can NAME why Reject All fails — here the body's last
    paragraph, Compare's own gap — the cause is what the refusal says,
    and the guess beside it would send the reader to the wrong switch."""
    from docxkit.errors import PackageError

    def parts(swap):
        return make_parts("".join(para(run(swap.get(t, t))) for t in body))

    original, redline = parts({}), parts({_DASHED: _HYPHENED})
    direct = dataclasses.replace(tracked.DIRECT, verify_in_word=False)

    with pytest.raises(PackageError, match="does NOT reproduce") as refused:
        _build_over(monkeypatch, tmp_path, original, redline, redline,
                    policy=direct)

    assert names in str(refused.value)
    assert silent not in str(refused.value)


def test_what_the_accept_CANNOT_keep_is_a_warning_line_each(
        monkeypatch, tmp_path):
    """`display_lost` and `accepted_extras` never refuse: no redline can
    hold display mode, and a bookmark is not revisable. So the progress
    line IS the report to whoever runs the build — one per equation and
    one per bookmark, named, for the repair after the verdict."""
    from test_tracked_edges import _CLEAN, _EQ, _HEAD, _KEPT, _display

    heads = ("p", "N", "T")
    clean = make_parts("".join(_HEAD.format(_display(t, "right"))
                               for t in heads) + _CLEAN)
    redline = make_parts("".join(_HEAD.format(_EQ.format(t))
                                 for t in heads) + _KEPT)
    said: list[str] = []

    report, _, _out = _build_over(monkeypatch, tmp_path, clean, clean,
                                  redline, policy=tracked.PROBE,
                                  progress=said.append)

    assert len(report.display_lost) == 3, report.display_lost
    assert len(report.accepted_extras) == 2, report.accepted_extras
    warned = [s for s in said if s.startswith("  WARNING: ")]
    assert [s for s in warned if "display at" in s] == [
        f"  WARNING: {note}" for note in report.display_lost]
    assert [s for s in warned if "bookmark" in s] == [
        f"  WARNING: {note}" for note in report.accepted_extras]


# ---------------------------------- the repairs, read one pass at a time


def _step(name: str) -> tracked.Repair:
    return next(r for r in tracked.REPAIRS + tracked.AFTER_GATES
                if r.name == name)


def _revision_ids(parts: dict[str, bytes]) -> list[str]:
    import re
    return [i for name in sorted(parts) if name.endswith(".xml")
            for i in re.findall(r'<w:(?:ins|del) w:id="(\d+)"',
                                parts[name].decode("utf-8"))]


@pytest.mark.parametrize(("in_body", "in_footnotes"), [(4, 5), (5, 4)],
                         ids=["the highest id in a LATER part",
                              "the highest id in an EARLIER part"])
def test_a_hoisted_link_takes_ids_NO_other_part_of_the_package_uses(
        in_body, in_footnotes):
    """The hoist splits a tracked change round its link and each new
    piece needs a revision id; `lint` refuses one used twice anywhere in
    the package. So every OTHER part is read for the ids it holds —
    the body before the endnotes and the footnotes after them — while a
    picture, which is not XML at all, is not read. The part with the
    link is neither first nor last, and the body holds none."""
    from conftest import ins, notes

    from docxkit._xml import hoist_links_out_of_tracked

    linked = (f'<w:ins w:id="3" {_STAMP}>{run("See ", preserve=True)}'
              + _link(run("Smith 2020")) + run(".") + "</w:ins>")
    picture = b"\x89PNG\r\n\x1a\n\xff\xfe\x00IHDR"
    parts = make_parts(
        para(run("Body ", preserve=True), ins("text", rid=in_body)),
        extra={"word/endnotes.xml": notes(
                   "endnotes", f'<w:endnote w:id="1">{para(linked)}'
                   "</w:endnote>"),
               "word/footnotes.xml": notes(
                   "footnotes", '<w:footnote w:id="1">'
                   + para(ins("a note", rid=in_footnotes))
                   + "</w:footnote>")})
    parts["word/media/image1.png"] = picture
    round_ = dataclasses.replace(_round("x"), parts=parts)
    before = dict(parts)

    tracked._repair(round_, (_step("hoist links"),))

    assert round_.report.hoisted_links == [
        "word/endnotes.xml: 1 link(s) Compare wrote inside a tracked "
        "change, now wrapped around it"]
    assert round_.report.repair_breaks == []
    ids = _revision_ids(parts)
    assert len(ids) == 5 and len(set(ids)) == 5, ids
    hoisted = parts["word/endnotes.xml"].decode("utf-8")
    assert hoist_links_out_of_tracked(hoisted) == (hoisted, 0)
    assert {n for n in parts if parts[n] != before[n]} == {
        "word/endnotes.xml"}


@pytest.mark.parametrize(("step", "math", "broken"), [
    ("restore math glyphs", "a−c", True),
    ("carry properties", "a−b", True),
    ("restore math glyphs", "a−b", False),
], ids=["another LETTER is not a glyph Word downgrades",
        "only the glyph restore is excused a glyph",
        "the restore itself"])
def test_the_GLYPH_excuse_is_one_pass_s_and_covers_glyphs_only(
        step, math, broken):
    """The glyph restore turns the hyphen Word wrote back into a minus
    sign, which changes an equation's characters — its one job, and
    excused by its own invariant. No other pass is excused it, and the
    excuse covers Word's downgrades, not whatever else the equation
    says: a pass that came back with `c` where `b` stood broke it."""
    def body(maths: str) -> str:
        return para(run("Prices fell by "), "<m:oMath><m:r><m:t>"
                    f"{maths}</m:t></m:r></m:oMath>")

    assert _breaks(_rewritten(body("a-b")), _keeps(step),
                   word_document=body(math)) is broken


def test_the_CARRY_may_change_a_footer_and_must_keep_the_body():
    """Putting back the headers and footers Compare dropped is what the
    carry is for, so it keeps the BODY's words and is not measured on
    the furniture it restores — every other pass is."""
    footer = ('<w:ftr xmlns:w="http://schemas.openxmlformats.org/'
              'wordprocessingml/2006/main">{}</w:ftr>')
    was = {"word/footer3.xml": footer.format(para(run("Page")))}
    now = footer.format(para(run("Working paper 2026")))
    carry = _keeps("carry parts")

    assert not _breaks(_rewritten(para(run("Body.")), **was), carry,
                       word_footer3=now)
    assert _breaks(_rewritten(para(run("Body.")), **was),
                   _keeps("carry properties"), word_footer3=now)
    assert _breaks(_rewritten(para(run("Body.")), **was), carry,
                   word_document=para(run("Another body.")))


def test_a_READER_that_wrote_back_the_SAME_bytes_changed_nothing():
    """A part is changed when its bytes are, not when it is another
    object: a pass that decodes a part, finds nothing to do and encodes
    it again has kept the package."""
    round_ = _round("Text.")

    def rewrites(run_: tracked._Round) -> None:
        for name, blob in list(run_.parts.items()):
            run_.parts[name] = blob.decode("utf-8").encode("utf-8")
            assert run_.parts[name] is not blob

    tracked._repair(round_, (tracked.Repair("reader", rewrites, "nothing"),))

    assert round_.report.repair_breaks == []


def test_a_READER_that_wrote_MANY_parts_is_shown_the_first_four():
    """Enough names to find the pass by, on one line: seven parts
    written, four of them listed, in the order a package lists them."""
    round_ = _round("Text.")

    def writes(run_: tracked._Round) -> None:
        for n in (7, 5, 3, 1, 6, 4, 2):
            run_.parts[f"customXml/item{n}.xml"] = b"<x/>"

    tracked._repair(round_, (tracked.Repair("reader", writes, "nothing"),))

    assert round_.report.repair_breaks == [
        "reader changed the package (customXml/item1.xml, "
        "customXml/item2.xml, customXml/item3.xml, customXml/item4.xml), "
        "which it declares it keeps"]


def _note_space_round(gap: str, said: list[str], *,
                      whitespace: bool) -> tracked._Round:
    """Compare's redline of a full stop moved in front of a note mark,
    for a clean copy that has `gap` after the mark."""
    from test_tracked_gates import MARK, _compare_output

    original = make_parts(para(run("(Latre 2017)"), MARK,
                               run(". Japan suspended.", preserve=True)))
    clean = make_parts(para(run("(Latre 2017)."), MARK,
                            run(f"{gap}Japan suspended.", preserve=True)))
    return dataclasses.replace(
        _round("x"), parts=make_parts(_compare_output()), original=original,
        revised=clean, say=said.append, whitespace=whitespace)


def test_a_returned_note_space_is_SAID_with_whose_doing_it_was():
    """The build changed the redline; the line says what and that the
    deletion was Compare's, not the author's edit."""
    said: list[str] = []
    round_ = _note_space_round(" ", said, whitespace=True)

    tracked._repair(round_, (_step("return note spaces"),))

    assert round_.report.returned_spaces == [
        "returned the space after a note mark, before 'Japan'"]
    assert said == ["  returned the space after a note mark, before 'Japan' "
                    "(Compare deleted it with the full stop)"]
    assert round_.report.repair_breaks == []


@pytest.mark.parametrize(("whitespace", "returned"), [(True, 0), (False, 1)],
                         ids=["an exact build", "a whitespace-blind build"])
def test_the_space_is_judged_the_way_the_BUILD_compares(whitespace,
                                                        returned):
    """A space is given back only when the accepted text then matches
    the clean copy, and "matches" is the build's own comparison. The
    clean copy has TWO spaces after the mark: one returned is the clean
    copy to a build that folds whitespace, and still not it to a build
    that compares exactly, which leaves Compare's redline alone."""
    said: list[str] = []
    round_ = _note_space_round("  ", said, whitespace=whitespace)

    tracked._repair(round_, (_step("return note spaces"),))

    assert len(round_.report.returned_spaces) == returned
    assert len(said) == returned
