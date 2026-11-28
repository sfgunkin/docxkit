"""`tools/build_replay.py` — `tracked.build`'s old-vs-new oracle.

Filed as backlog S4 (2026-11-28): the split of `build` into stages could
only be shown to change nothing with two scratch scripts. Pinned here:
the pairs file, the capture's layout (with Word faked by a build that
writes a flat), the replay of a capture in both modes, the diff, the
skips, and an end-to-end run of the working tree against HEAD.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import make_parts, para, run

import docxkit
from docxkit.package import write_docx

TOOLS = Path(docxkit.__file__).resolve().parents[2] / "tools"
sys.path.insert(0, str(TOOLS))

import build_replay as br  # noqa: E402  # pyright: ignore[reportMissingImports]

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
PKG = "http://schemas.microsoft.com/office/2006/xmlPackage"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
DOC_CT = ("application/vnd.openxmlformats-officedocument.wordprocessingml."
          "document.main+xml")
RELS_CT = "application/vnd.openxmlformats-package.relationships+xml"
OFFICE_DOC = ("http://schemas.openxmlformats.org/officeDocument/2006/"
              "relationships/officeDocument")


def _redline_body() -> str:
    """'The cat sat.' -> 'The dog sat.', as Compare marks it."""
    stamp = 'w:author="Compare" w:date="2026-11-28T00:00:00Z"'
    return (f'<w:p><w:r><w:t xml:space="preserve">The </w:t></w:r>'
            f'<w:del w:id="1" {stamp}><w:r><w:delText>cat</w:delText>'
            f'</w:r></w:del><w:ins w:id="2" {stamp}><w:r><w:t>dog</w:t>'
            f'</w:r></w:ins><w:r><w:t xml:space="preserve"> sat.</w:t>'
            f"</w:r></w:p>")


def _flat(body: str) -> str:
    """A Flat OPC package of one document, the form Word extracts."""
    def part(name: str, ctype: str, xml: str) -> str:
        return (f'<pkg:part pkg:name="{name}" pkg:contentType="{ctype}">'
                f"<pkg:xmlData>{xml}</pkg:xmlData></pkg:part>")
    rels = (f'<Relationships xmlns="{REL}"><Relationship Id="rId1" '
            f'Type="{OFFICE_DOC}" Target="word/document.xml"/>'
            "</Relationships>")
    doc = f'<w:document xmlns:w="{W}"><w:body>{body}</w:body></w:document>'
    return (f'<?xml version="1.0" standalone="yes"?>'
            f'<pkg:package xmlns:pkg="{PKG}">'
            + part("/_rels/.rels", RELS_CT, rels)
            + part("/word/document.xml", DOC_CT, doc)
            + "</pkg:package>")


def _capture(root: Path, name: str = "cat_dog",
             options: dict[str, Any] | None = None) -> Path:
    """A capture folder as `capture` leaves one."""
    case = root / name
    case.mkdir(parents=True)
    write_docx(case / "orig.docx", make_parts(para(run("The cat sat."))))
    write_docx(case / "rev.docx", make_parts(para(run("The dog sat."))))
    (case / "flat.xml").write_text(_flat(_redline_body()), encoding="utf-8")
    (case / "opts.json").write_text(json.dumps(options or {}),
                                    encoding="utf-8")
    return case


# --- the pairs file -----------------------------------------------------


def test_pairs_read_each_case_with_its_build_options(tmp_path):
    pairs = tmp_path / "pairs.toml"
    pairs.write_text('[mob]\noriginal = "a.docx"\nrevised = "b.docx"\n'
                     'options = { moves = false }\n'
                     '[le]\noriginal = "c.docx"\nrevised = "d.docx"\n',
                     encoding="utf-8")

    got = br.load_pairs(pairs)

    assert got == {"mob": (Path("a.docx"), Path("b.docx"), {"moves": False}),
                   "le": (Path("c.docx"), Path("d.docx"), {})}


@pytest.mark.parametrize(("text", "says"), [
    ('[x]\noriginal = "a.docx"\n', "needs `original` and `revised`"),
    ('[x]\noriginal = "a"\nrevised = "b"\noptions = { force = false }\n',
     "set by the capture itself"),
    ('[x]\noriginal = "a"\nrevised = "b"\n'
     'options = { word_deadline = 1800 }\n', "set by the capture itself"),
])
def test_pairs_refuse_a_case_the_capture_cannot_run(tmp_path, text, says):
    """A missing side, and an option that would turn a refusal back ON:
    the capture keeps Word's output whatever the gates say of it."""
    pairs = tmp_path / "pairs.toml"
    pairs.write_text(text, encoding="utf-8")

    with pytest.raises(SystemExit, match=says):
        br.load_pairs(pairs)


# --- the capture, with Word faked by the build --------------------------


def test_capture_keeps_the_flat_Word_extracted_and_copies_the_inputs(
        tmp_path, monkeypatch):
    from docxkit import tracked
    orig = tmp_path / "paper" / "prev.docx"
    rev = tmp_path / "paper" / "edited.docx"
    orig.parent.mkdir()
    write_docx(orig, make_parts(para(run("The cat sat."))))
    write_docx(rev, make_parts(para(run("The dog sat."))))
    before = (orig.read_bytes(), rev.read_bytes())
    seen: dict[str, Any] = {}

    def fake_extract(_doc: Any, flat: str | Path) -> Path:
        Path(flat).write_text(_flat(_redline_body()), encoding="utf-8")
        return Path(flat)

    def fake_build(o: Path, r: Path, out: Path, **kw: Any) -> None:
        seen.update(kw)
        tracked._word.extract_flat_opc(None, out.with_name("raw.xml"))

    monkeypatch.setattr(tracked._word, "extract_flat_opc", fake_extract)
    monkeypatch.setattr(tracked, "build", fake_build)

    status = br.capture({"cat": (orig, rev, {"moves": False})},
                        tmp_path / "captures")

    case = tmp_path / "captures" / "cat"
    assert status == {"cat": "built"}
    assert (case / "flat.xml").read_text(encoding="utf-8") == _flat(
        _redline_body())
    assert (case / "orig.docx").read_bytes() == before[0]
    assert (case / "rev.docx").read_bytes() == before[1]
    assert (orig.read_bytes(), rev.read_bytes()) == before, "only READ"
    assert json.loads((case / "opts.json").read_text()) == {"moves": False}
    meta = json.loads((case / "meta.json").read_text())
    assert meta["original"] == str(orig) and meta["status"] == "built"
    # every refusal off, and the case's own option passed through
    assert seen["moves"] is False and seen["force"] is True
    assert not (seen["reject_check"] or seen["accept_check"]
                or seen["lint_check"] or seen["verify_in_word"])
    assert tracked._word.extract_flat_opc is fake_extract, "put back"


def test_capture_says_when_the_build_stopped_and_when_no_flat_came_back(
        tmp_path, monkeypatch):
    from docxkit import tracked
    src = tmp_path / "a.docx"
    write_docx(src, make_parts(para(run("x"))))

    def stopped(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("Word timed out")

    monkeypatch.setattr(tracked, "build", stopped)

    status = br.capture({"x": (src, src, {})}, tmp_path / "c")

    assert status["x"].startswith("RuntimeError: Word timed out")
    assert status["x"].endswith("(NO flat captured: Compare never returned)")


# --- the replay ---------------------------------------------------------


def test_a_capture_replays_in_both_modes_and_the_same_way_twice(tmp_path):
    case = _capture(tmp_path / "captures")

    first = {m: br.replay_case(case, m, tmp_path) for m in br.MODES}
    again = {m: br.replay_case(case, m, tmp_path) for m in br.MODES}

    assert first == again
    anyway = first["anyway"]
    assert "refused" not in anyway, anyway.get("refused")
    assert "part word/document.xml" in anyway
    assert "revisions: 2" in anyway["said"]


def test_a_side_that_cannot_READ_its_build_differs_for_that_case_only(
        tmp_path, monkeypatch):
    """Review of ec8534e: an error after the build ended the worker, and
    the whole replay with it."""
    from docxkit import package

    def broken(_path: Any) -> dict[str, bytes]:
        raise ValueError("not a zip")

    monkeypatch.setattr(package, "read_parts", broken)

    got = br.replay_case(_capture(tmp_path / "c"), "anyway", tmp_path)

    assert got["unreadable"] == "ValueError: not a zip"
    assert "refused" not in got and "said" in got


@pytest.mark.parametrize(("argv", "says"), [
    (["--case", "x"], "needs --capture"),
    (["--capture", "pairs.toml"], "--capture needs DIR"),
])
def test_main_refuses_arguments_that_do_nothing(argv, says, monkeypatch,
                                                capsys):
    """Not exit 3: SKIPPED is "nothing to replay", and a wrapper that
    takes it as fine would carry on with nothing captured."""
    monkeypatch.delenv(br.REPLAY_ENV, raising=False)

    with pytest.raises(SystemExit) as stop:
        br.main(argv)

    assert stop.value.code == 2
    assert says in capsys.readouterr().err


def test_the_replay_puts_Word_back(tmp_path):
    from docxkit import tracked
    real = tracked._word

    br.replay_case(_capture(tmp_path / "c"), "anyway", tmp_path)

    assert tracked._word is real


def test_the_fake_Word_names_a_call_it_does_not_stand_in_for():
    fake = br.FakeWord(Path("flat.xml"))

    with pytest.raises(AttributeError, match="no `select_all`"):
        _ = fake.select_all


def test_cases_are_the_folders_holding_a_flat(tmp_path):
    _capture(tmp_path, "b")
    _capture(tmp_path, "a")
    (tmp_path / "empty").mkdir()

    assert [p.name for p in br.cases(tmp_path)] == ["a", "b"]
    assert br.cases(tmp_path / "nowhere") == []


def test_diff_names_every_key_that_moved_and_one_side_lacks():
    base = {"x": {"anyway": {"said": "a", "part p": "1"},
                  "default": {"refused": "no"}}}
    head = {"x": {"anyway": {"said": "a", "part p": "2", "part q": "3"},
                  "default": {"refused": "no"}}}

    assert br.diff(base, head) == [("x", "anyway", "part p", "1", "2"),
                                   ("x", "anyway", "part q", None, "3")]
    assert br.diff(base, base) == []


def test_main_SKIPS_without_captures(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv(br.REPLAY_ENV, raising=False)

    assert br.main([]) == br.SKIPPED
    assert br.main([str(tmp_path)]) == br.SKIPPED
    out = capsys.readouterr().out
    assert f"set {br.REPLAY_ENV}" in out and "no captures under" in out


def test_main_replays_the_tree_against_HEAD(tmp_path, capsys):
    """End to end: both sides in their own process, `git archive` for the
    base. HEAD and the tree run the same build here unless this very
    change moved it, so the run is asserted to complete and to count."""
    _capture(tmp_path)

    code = br.main([str(tmp_path), "--base", "HEAD"])

    out = capsys.readouterr().out
    assert code == 0, out
    assert "1 capture(s), 2 build(s) a side" in out
    assert "cat_dog:" in out
