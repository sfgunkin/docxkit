"""`docxkit compare-probe` — what Word's Compare makes of an edit.

Three BACKLOG claims about Compare were settled on 2026-09-25, each by a
hand-rolled scratch build, and one of them was false (Compare DOES write
`w:tcPrChange`). The command is that scratch build. Word is the fake the
build tests use: it answers with the body it is given, which is exactly
what a probe needs to be tested against — a known redline.
"""
from __future__ import annotations

import zipfile

import pytest
from conftest import clean_document, para, run
from test_cli import run_cli
from test_tracked_build import _FakeWordModule
from test_tracked_gates import MARK, _compare_output, _pair

from docxkit import tracked
from docxkit._tracked_report import _WARNINGS, BLOCKING, BuildReport


def _probe(monkeypatch, tmp_path, original: str, clean: str, redline: str,
           *extra: str) -> tuple[int | str, list[str]]:
    monkeypatch.setattr(tracked, "_word", _FakeWordModule(redline))
    orig, cln, _ = _pair(tmp_path, original, clean)
    before = sorted(p.name for p in tmp_path.iterdir())
    code, _ = run_cli(monkeypatch, "compare-probe", str(orig), str(cln),
                      *extra)
    after = sorted(p.name for p in tmp_path.iterdir())
    return code, [n for n in after if n not in before]


def test_a_faithful_redline_passes_and_writes_NOTHING_beside_the_inputs(
        monkeypatch, tmp_path, capsys):
    code, new_files = _probe(monkeypatch, tmp_path, clean_document(),
                             clean_document(), clean_document())

    out = capsys.readouterr().out
    assert code == 0
    assert "VERDICT : both views reproduce their documents" in out
    assert new_files == []


def test_a_redline_that_does_not_ACCEPT_to_the_clean_copy_is_a_finding(
        monkeypatch, tmp_path, capsys):
    drifted = clean_document().replace("The revised sentence.",
                                       "A sentence nobody wrote.")

    code, _ = _probe(monkeypatch, tmp_path, clean_document(),
                     clean_document(), drifted)

    out = capsys.readouterr().out
    assert code == 1
    assert "UNACCEPTED" in out and "UNREJECTABLE" in out
    assert "finding(s)" in out


def test_a_LINK_the_accept_loses_is_a_finding_not_a_clean_verdict(
        monkeypatch, tmp_path, capsys):
    """The clean copy links its sentence to `Smith2020`; Compare's redline
    carries the words and not the link. The text of every view agrees and
    no structure count holds a hyperlink, so only `accepted_losses` sees
    it — the list the build refuses on and the probe did not read
    (REVIEW_2026-09-28 §2): it printed "both views reproduce their
    documents" and exited 0."""
    sentence = run("The revised sentence.")
    linked = clean_document().replace(
        sentence, f'<w:hyperlink w:anchor="Smith2020">{sentence}'
                  "</w:hyperlink>")

    code, _ = _probe(monkeypatch, tmp_path, clean_document(), linked,
                     clean_document())

    out = capsys.readouterr().out
    assert "ANCHOR link LOST on accept: -> Smith2020" in out
    assert "both views reproduce" not in out
    assert code == 1


@pytest.mark.parametrize(("field", "label"), BLOCKING,
                         ids=[field for field, _ in BLOCKING])
def test_every_list_the_build_REFUSES_on_fails_the_probe(
        monkeypatch, tmp_path, capsys, field, label):
    """Planted one at a time behind a build that returns it: whatever a
    default build would refuse on, the probe names and exits 1 over."""
    def build(original, clean, out, *_args, **_kwargs):
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("word/document.xml", clean_document())
        report = BuildReport()
        setattr(report, field, ["the finding"])
        return report

    monkeypatch.setattr(tracked, "build", build)
    orig, cln, _ = _pair(tmp_path, clean_document(), clean_document())

    code, _ = run_cli(monkeypatch, "compare-probe", str(orig), str(cln))

    out = capsys.readouterr().out
    assert f"  {label} the finding" in out
    assert "VERDICT : 1 finding(s)" in out
    assert code == 1


@pytest.mark.parametrize(
    "field", sorted(_WARNINGS - {"declined_glyphs"}))
def test_every_WARNING_the_build_raises_is_printed_and_fails_nothing(
        monkeypatch, tmp_path, capsys, field):
    """Read off the report's table, as the refusals are. The R27 replant
    note moved into `replanted_elsewhere` and the probe, which printed
    `replanted_bookmarks` by name, went quiet about it (2026-12-15).
    A warning wants a look; it is not a finding, and the exit stays 0."""
    def build(original, clean, out, *_args, **_kwargs):
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("word/document.xml", clean_document())
        report = BuildReport()
        setattr(report, field, ["the note"])
        return report

    monkeypatch.setattr(tracked, "build", build)
    orig, cln, _ = _pair(tmp_path, clean_document(), clean_document())

    code, _ = run_cli(monkeypatch, "compare-probe", str(orig), str(cln))

    out = capsys.readouterr().out
    assert f"  warning: {field.upper()} the note" in out
    assert "VERDICT : both views reproduce their documents" in out
    assert code == 0


def test_what_the_build_REPAIRED_is_printed(monkeypatch, tmp_path, capsys):
    """The note-mark space: the probe reports the repair and, since the
    views then match, passes."""
    def doc(body: str) -> str:
        return clean_document().replace("<w:body>", "<w:body>" + body, 1)

    original = doc(para(run("(Latre 2017)"), MARK,
                        run(". Japan suspended.", preserve=True)))
    clean = doc(para(run("(Latre 2017)."), MARK,
                     run(" Japan suspended.", preserve=True)))

    code, _ = _probe(monkeypatch, tmp_path, original, clean,
                     doc(_compare_output()))

    out = capsys.readouterr().out
    assert "repaired: returned the space after a note mark" in out
    assert code == 0


def test_what_the_build_DECLINED_is_printed_apart_from_its_repairs(
        monkeypatch, tmp_path, capsys):
    """An equation left flattened is not a repair, and a probe that kept
    quiet about it would read as clean (review, 2026-12-03)."""
    def restore(*_a: object, declined: list[str]) -> list[str]:
        declined.append("equation 'a-b' left as written — 2 ways")
        return []

    monkeypatch.setattr(tracked._hygiene, "restore_math_glyphs", restore)

    _probe(monkeypatch, tmp_path, clean_document(), clean_document(),
           clean_document())

    out = capsys.readouterr().out
    assert "  NOT repaired: equation 'a-b' left as written" in out
    assert "repaired: equation" not in out.replace("NOT repaired", "")


def test_keep_saves_the_redline_where_it_is_told(monkeypatch, tmp_path,
                                                 capsys):
    kept = tmp_path / "kept" / "redline.docx"
    kept.parent.mkdir()

    code, _ = _probe(monkeypatch, tmp_path, clean_document(),
                     clean_document(), clean_document(), "--keep",
                     str(kept))

    assert code == 0
    assert kept.is_file()
    assert f"redline kept: {kept}" in capsys.readouterr().out


def test_the_probe_builds_REPORTING_offline_and_as_asked_about_maths(
        monkeypatch, tmp_path):
    """The build the probe asks for: every refusal off, Word not opened
    for a verify, FORCE (the copies are scratch), and the maths resolved
    unless `--keep-math` — pinned by the call itself, since a fake Word
    answers the same whichever of these is flipped (sweep, 2026-09-29)."""
    seen: dict[str, object] = {}

    def build(original, clean, out, *_args, **kwargs):
        seen.update(kwargs)
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("word/document.xml", clean_document())
        return BuildReport()

    monkeypatch.setattr(tracked, "build", build)
    orig, cln, _ = _pair(tmp_path, clean_document(), clean_document())

    run_cli(monkeypatch, "compare-probe", str(orig), str(cln))
    assert seen["policy"] == tracked.PROBE
    assert tracked.BuildPolicy(
        verify_in_word=False, reject_check=False, accept_check=False,
        lint_check=False, force=True) == tracked.PROBE
    assert seen["resolve_math"] is True

    run_cli(monkeypatch, "compare-probe", str(orig), str(cln), "--keep-math")
    assert seen["resolve_math"] is False
