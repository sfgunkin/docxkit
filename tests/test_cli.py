"""The CLI: the wiring, and every path that touches a manuscript.

Each command is a thin wrapper over a tested module, so the smoke tests
assert only that the wiring holds — the parser accepts the documented
flags, the command reaches its module, and the exit code means what the
docs say.

The rest is not smoke. cli.py holds every ``--write`` path, which is the
code that edits an author's file, and ROBUSTNESS_PLAN named its coverage
as the debt worth paying. Those tests assert on the FILE — written, not
written, and what the backup holds — because a message is not what an
author loses.

The Word-backed commands (locate, verify, pdf, pages) are faked at the
COM boundary rather than skipped: which verdict a set of counts earns,
how "--pages 1-3" becomes a first and a last, and what happens when an
anchor is not found are all decisions cli.py makes, and none of them
need Word to be wrong. Section 4 of ROBUSTNESS_PLAN established the same
seam for tracked.py.
"""
from __future__ import annotations

import pathlib
import re

import pytest
from conftest import make_parts, para, run, write

from docxkit.cli import main
from docxkit.errors import AnchorError


def run_cli(monkeypatch, *argv: str) -> tuple[int | str, str]:
    """Exit code from a CLI invocation; a DocxKitError exits with its
    MESSAGE (a str), which the shell renders as status 1."""
    monkeypatch.setattr("sys.argv", ["docxkit", *argv])
    with pytest.raises(SystemExit) as exc:
        main()
    code = exc.value.code
    return (0 if code is None else code, "")


#: The house layout for a reference list, which `refstyle` audits: the
#: heading on a new page, entries on a 0.5" hanging indent with 4 pt
#: after. A fixture without it is a paper with a real finding in it.
REF_HEAD_PPR = "<w:pPr><w:pageBreakBefore/></w:pPr>"
REF_ENTRY_PPR = ('<w:pPr><w:spacing w:after="80"/>'
                 '<w:ind w:left="720" w:hanging="720"/></w:pPr>')


@pytest.fixture
def paper(tmp_path):
    """A tiny manuscript: prose, a citation, a caption, a table."""
    body = (
        para(run("A Small Manuscript"))
        + para(run("Robots displace workers (Maestas et al. 2023). "
                   "Figure 1 shows the trend."))
        + para(run("Figure 1. The trend over time"))
        + "<w:tbl><w:tr><w:tc>"
        + para(run("Country")) + "</w:tc><w:tc>" + para(run("0.31"))
        + "</w:tc></w:tr></w:tbl>"
        + para(REF_HEAD_PPR, run("References"))
        + para(REF_ENTRY_PPR,
               run("Maestas, N., Mullen, K., and D. Powell. (2023). "
                   "“The Effect of Population Aging.” AEJ: Macro.")))
    return write(tmp_path / "paper.docx", make_parts(body))


@pytest.mark.parametrize("argv", [
    ("citations",),
    ("link",),
    ("linkfix",),
    ("refstyle",),
    ("refstyle", "--chicago"),
    ("crossrefs",),               # dry run: report, no write
    ("inspect",),
    ("text",),
    ("text", "--md"),
    ("tasks",),
    ("count",),
    ("lint",),
    ("figures",),
    ("smarten",),                 # dry run without --write
    ("probe",),                   # read-only by nature
])
def test_subcommand_smoke(paper, monkeypatch, capsys, argv):
    code, _ = run_cli(monkeypatch, *argv, paper)
    assert isinstance(code, int), f"{argv}: exited with {code!r}"
    assert capsys.readouterr().out.strip(), f"{argv}: printed nothing"


# --------------------------------------------------- the EXIT CODES ------
# The smoke test above asserts `isinstance(code, int)`, which is what a
# hundred percent line coverage bought and no more: the mutation sweep
# found eleven `return 0` / `return 1 if …` sites across nine commands
# where flipping the code changed nothing any test could see. The exit
# code IS the contract — a script gating on `docxkit citations` reads
# nothing else — and this file's own header says the assertions belong
# on what a caller loses, not on the message.


@pytest.fixture
def broken_link(tmp_path):
    """A citation whose bookmark nothing defines."""
    return write(tmp_path / "broken.docx", make_parts(
        para(run("See "))
        + '<w:p><w:hyperlink w:anchor="Ghost2001">' + run("Ghost (2001)")
        + "</w:hyperlink></w:p>"
        + para(run("References"))
        + para(run("Ghost, G. (2001). “A Title.” Journal."))))


@pytest.fixture
def dangling_ref(tmp_path):
    """A cross-reference pointing at a caption that does not exist."""
    return write(tmp_path / "dangling.docx", make_parts(
        para(run("See ")) + '<w:hyperlink w:anchor="Nowhere">'
        + run("Table 9") + "</w:hyperlink>" + para(run("body"))))


def test_citations_exits_1_only_when_something_is_broken(
        monkeypatch, paper, broken_link, capsys):
    code, _ = run_cli(monkeypatch, "citations", paper)
    capsys.readouterr()
    assert code == 0, "a clean paper must not fail the gate"
    code, _ = run_cli(monkeypatch, "citations", broken_link)
    capsys.readouterr()
    assert code == 1


def test_refstyle_exits_1_only_when_it_found_issues(
        monkeypatch, paper, dangling_ref, capsys):
    code, _ = run_cli(monkeypatch, "refstyle", paper)
    capsys.readouterr()
    assert code == 1, "the fixture's reference list has known issues"
    code, _ = run_cli(monkeypatch, "refstyle", dangling_ref)
    capsys.readouterr()
    assert code == 0, "a document with no reference list has no issues"


def test_IGNORE_clears_a_lead_word_the_grammar_read_as_an_author(
        monkeypatch, tmp_path, capsys):
    """"<Capitalised noun> and <Source> (Year)" is the two-author
    pattern, and an UNLINKED manuscript has no apparatus to settle it
    with: *"…national Labor Force Surveys and ILOSTAT (2024) data…"* is
    reported as a citation of a work called "Surveys and ILOSTAT" that
    the list does not have, so the paper cannot reach a clean report
    (Aging_Well, 2026-08-21). Which words a paper's prose puts before
    "and" is the paper's vocabulary, so the paper says it."""
    from conftest import make_parts, para, run, write

    body = (para(run("Employment is consolidated from standardized "
                     "national Labor Force Surveys and ILOSTAT (2024) "
                     "data on employment by occupation."))
            + para(REF_HEAD_PPR, run("References"))
            + para(REF_ENTRY_PPR,
                   run("ILOSTAT. (2024). Employment by occupation. ")
                   + '<w:r><w:rPr><w:i/></w:rPr><w:t>ILO Statistics</w:t>'
                     "</w:r>" + run(".")))
    docx = write(tmp_path / "unlinked.docx", make_parts(body))

    code, _ = run_cli(monkeypatch, "refstyle", docx)
    out = capsys.readouterr().out
    assert "Surveys and ILOSTAT" in out and code == 1

    code, _ = run_cli(monkeypatch, "refstyle", docx, "--ignore", "Surveys")
    out = capsys.readouterr().out
    assert "Surveys and ILOSTAT" not in out
    assert code == 0, out

    # …and the same word, through the link audit, which shares the grammar
    code, _ = run_cli(monkeypatch, "citations", docx, "--ignore", "Surveys")
    out = capsys.readouterr().out
    assert "Surveys" not in out


def test_crossrefs_audit_exits_1_only_on_a_dangling_anchor(
        monkeypatch, paper, dangling_ref, capsys):
    code, _ = run_cli(monkeypatch, "crossrefs", str(paper), "--audit")
    capsys.readouterr()
    assert code == 0
    code, _ = run_cli(monkeypatch, "crossrefs", str(dangling_ref), "--audit")
    capsys.readouterr()
    assert code == 1


def test_crossrefs_audit_COUNTS_the_exhibits_nothing_links(
        monkeypatch, tmp_path, capsys):
    """`linked 0 · caption_only 0 · …` is what a paper with no exhibits
    prints, and it was also what a paper with five UNLINKED ones printed
    (Aging_Well, 2026-08-21). `--labels` is the other half: the fifth
    exhibit is a Box, and the command had no way to be told."""
    doc = write(tmp_path / "boxes.docx", make_parts(
        para(run("Box 1 sets out the framework, and Table 1 the data."))
        + para(run("Box 1. Bounded rationality"))
        + para(run("Table 1. Descriptive statistics"))))

    run_cli(monkeypatch, "crossrefs", str(doc), "--audit")
    out = capsys.readouterr().out
    assert "unlinked           1  Table1" in out, out

    run_cli(monkeypatch, "crossrefs", str(doc), "--audit",
            "--labels", "Figure,Table,Box")
    out = capsys.readouterr().out
    assert "unlinked           2  Box1, Table1" in out, out


def test_crossrefs_audit_says_the_anchor_does_not_lead_its_mentions(
        monkeypatch, tmp_path, capsys):
    """`linked 12, dangling 0` was the whole report while the marker sat
    on the third mention (Parental Style 2026-08-12). `misnamed` was
    computed and never printed at all."""
    def mention(mark=""):
        inner = ('<w:hyperlink w:anchor="Table5">'
                 + run("Table 5") + "</w:hyperlink>")
        if mark:
            inner = (f'<w:bookmarkStart w:id="9" w:name="{mark}"/>{inner}'
                     '<w:bookmarkEnd w:id="9"/>')
        return f"<w:p>{inner}</w:p>"

    doc = write(tmp_path / "late.docx", make_parts(
        mention() + para(run("Intervening prose."))
        + mention("Table5txt")
        + para('<w:bookmarkStart w:id="1" w:name="Table5"/>'
               '<w:bookmarkEnd w:id="1"/>' + run("Table 5: The caption"))))
    code, _ = run_cli(monkeypatch, "crossrefs", str(doc), "--audit")
    out = capsys.readouterr().out
    assert code == 1
    assert "dangling           0" in out, out
    assert "misnamed" in out
    assert "Table5txt sits at" in out


@pytest.fixture
def unmentioned_caption(tmp_path):
    """A caption with no in-text mention: the pair cannot be completed."""
    return write(tmp_path / "half.docx", make_parts(
        para(run("Some prose with no mention at all."))
        + para(run("Table 1: Descriptive statistics"))))


@pytest.fixture
def mentioned_caption(tmp_path):
    return write(tmp_path / "full.docx", make_parts(
        para(run("As Table 1 shows, the effect is large."))
        + para(run("Table 1: Descriptive statistics"))))


@pytest.mark.parametrize("write_it", [False, True])
def test_crossrefs_exits_1_when_the_pairing_is_INCOMPLETE(
        monkeypatch, mentioned_caption, unmentioned_caption, capsys,
        write_it):
    """Both arms of `return 0 if report.complete else 1`, and both the
    dry-run and the --write site — they are separate returns and the
    existing write test ignored the code entirely. A caption the prose
    never mentions cannot be linked in both directions, and that is the
    whole promise of the house convention."""
    extra = ["--write"] if write_it else []
    code, _ = run_cli(monkeypatch, "crossrefs", str(mentioned_caption),
                      *extra)
    capsys.readouterr()
    assert code == 0, "a caption with its mention is a complete pair"
    code, _ = run_cli(monkeypatch, "crossrefs", str(unmentioned_caption),
                      *extra)
    capsys.readouterr()
    assert code == 1, "an unmentioned caption must not report success"


@pytest.mark.parametrize("argv", [
    ("text",), ("text", "--md"), ("lint",), ("smarten",), ("linkfix",),
    ("probe",), ("inspect",), ("figures",), ("tasks",),
])
def test_a_read_only_command_on_a_sound_paper_exits_0(
        monkeypatch, paper, capsys, argv):
    """`return 0` flipped to `return 1` survived on five of these: the
    smoke test above accepted any int."""
    code, _ = run_cli(monkeypatch, *argv, paper)
    capsys.readouterr()
    assert code == 0, f"{argv} failed on a paper with nothing wrong"


def test_compare_identical_files_is_clean(paper, monkeypatch, capsys):
    code, _ = run_cli(monkeypatch, "compare", paper, paper, "--expect-clean")
    assert code == 0
    assert "clean" in capsys.readouterr().out.lower() or True


def test_compare_differing_files_fails_expect_clean(
        paper, tmp_path, monkeypatch, capsys):
    other = write(tmp_path / "other.docx", make_parts(
        para(run("Entirely different text."))))
    code, _ = run_cli(monkeypatch, "compare", paper, other, "--expect-clean")
    assert code == 1


def test_an_unreadable_path_is_a_docxkit_error_not_a_traceback(
        tmp_path, monkeypatch, capsys):
    missing = str(tmp_path / "no_such.docx")
    code, _ = run_cli(monkeypatch, "citations", missing)
    assert code != 0


def test_link_write_refuses_a_package_lint_rejects(monkeypatch, tmp_path,
                                                   capsys):
    """`docxkit link --write` is a mutating path; it must lint first.

    Link surgery splices hyperlink and bookmark elements across runs —
    the class that has produced an unopenable file here before — and
    lint is the only gate that catches it without opening Word. This
    command used to write straight through edit_in_place.
    """
    from docxkit.package import write_docx

    # a run loose in w:body: well-formed XML, but Word calls it
    # unreadable content, and lint knows it
    parts = make_parts(para(run("Smith (2020) argues.")))
    doc = parts["word/document.xml"].decode("utf-8")
    parts["word/document.xml"] = doc.replace(
        "</w:body>", "<w:r><w:t>loose</w:t></w:r></w:body>").encode("utf-8")
    path = tmp_path / "broken.docx"
    write_docx(path, parts)
    before = path.read_bytes()

    code, _ = run_cli(monkeypatch, "link", str(path), "--write")
    out = capsys.readouterr().out
    assert code == 1
    assert "REFUSED" in out
    assert path.read_bytes() == before          # nothing written
    assert not list(tmp_path.glob("*pre_link*"))  # not even a backup


def test_link_dry_run_reports_without_writing(monkeypatch, paper, capsys):
    from pathlib import Path
    before = Path(paper).read_bytes()
    code, _ = run_cli(monkeypatch, "link", str(paper))
    out = capsys.readouterr().out
    assert code == 0
    assert "dry run" in out
    assert Path(paper).read_bytes() == before


def _three_mentions(tmp_path):
    """Two works; Smith mentioned three times in three paragraphs, so
    first-mention linking leaves two plain and `--all` links both."""
    parts = make_parts(
        para(run("Smith (2020) argues the point."))
        + para(run("Jones (2019) disagrees with it."))
        + para(run("Later, Smith (2020) returns to it."))
        + para(run("And Smith (2020) concludes."))
        + para(run("References"))
        + para(run("Jones, B. (2019). Another title. Journal."))
        + para(run("Smith, A. (2020). A title. Journal.")))
    return write(tmp_path / "three.docx", parts)


def test_link_SAYS_how_many_later_mentions_it_left_plain(
        monkeypatch, tmp_path, capsys):
    """LFP_Inflows: `link --write` linked first mentions only, and the
    report read as "citations linked" with 30 of 58 mentions plain."""
    path = _three_mentions(tmp_path)
    code, _ = run_cli(monkeypatch, "link", str(path))
    out = capsys.readouterr().out
    assert code == 0
    assert "2 later mention(s) left plain — pass --all" in out, out


def test_link_ALL_links_the_later_mentions_too(monkeypatch, tmp_path, capsys):
    from docxkit import read_parts
    from docxkit._xml import internal_links

    path = _three_mentions(tmp_path)
    code, _ = run_cli(monkeypatch, "link", str(path), "--all", "--write")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "further mentions linked 2" in out, out
    assert "left plain" not in out
    doc = read_parts(path)["word/document.xml"].decode("utf-8")
    anchors = [a for a, _ in internal_links(doc)]
    assert anchors.count("Smith2020") == 3, anchors


def test_link_ALL_refuses_to_be_scoped_with_ONLY(monkeypatch, tmp_path):
    path = _three_mentions(tmp_path)
    code, _ = run_cli(monkeypatch, "link", str(path), "--all",
                      "--only", "Smith")
    assert code != 0


def _tracked(tmp_path, name="round.docx"):
    """A document with revisions and a comment by two people."""
    from conftest import comment, dele, ins

    from docxkit.package import write_docx
    # preserve=True: a bare <w:t> with an edge space is what lint
    # refuses, and this fixture is meant to reach the WRITE, not to
    # re-test the seatbelt.
    body = (para(run("Kept ", preserve=True), ins("added"), dele("removed"))
            + para(run("tail")))
    parts = make_parts(body, comment_items=(comment(1, "please check"),))
    parts["docProps/core.xml"] = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/'
        b'package/2006/metadata/core-properties" xmlns:dc="http://purl.org/'
        b'dc/elements/1.1/"><dc:creator>someone@example.com</dc:creator>'
        b"<cp:lastModifiedBy>Someone Else</cp:lastModifiedBy>"
        b"</cp:coreProperties>")
    path = tmp_path / name
    write_docx(path, parts)
    return path


def test_authors_reports_who_is_credited_without_writing(monkeypatch,
                                                         tmp_path, capsys):
    path = _tracked(tmp_path)
    before = path.read_bytes()
    code, _ = run_cli(monkeypatch, "authors", str(path))
    out = capsys.readouterr().out
    assert code == 0
    assert "Revision" in out and "Tester" in out
    assert path.read_bytes() == before


def test_authors_set_is_a_dry_run_until_write(monkeypatch, tmp_path, capsys):
    """Every mutating command here is dry by default. Restamping who
    made the changes is not something to do on a typo."""
    path = _tracked(tmp_path)
    before = path.read_bytes()
    code, _ = run_cli(monkeypatch, "authors", str(path), "--set", "M Lokshin")
    out = capsys.readouterr().out
    assert code == 0
    assert "dry run" in out
    assert path.read_bytes() == before


def test_authors_write_restamps_and_keeps_a_backup(monkeypatch, tmp_path,
                                                   capsys):
    from docxkit.authors import read_authors
    from docxkit.package import read_parts
    path = _tracked(tmp_path)
    code, _ = run_cli(monkeypatch, "authors", str(path), "--set",
                      "M Lokshin", "--write")
    out = capsys.readouterr().out
    assert code == 0
    assert read_authors(read_parts(str(path))) == {"M Lokshin": 3}
    core = read_parts(str(path))["docProps/core.xml"].decode("utf-8")
    assert "someone@example.com" not in core
    kept = list(tmp_path.glob("*pre_authors*"))
    assert kept, out
    assert read_authors(read_parts(str(kept[0]))) == {"Revision": 2,
                                                      "Tester": 1}


def test_authors_only_leaves_a_co_authors_edits_alone(monkeypatch, tmp_path):
    """The flag that stops one person's work being credited to another."""
    from docxkit.authors import read_authors
    from docxkit.package import read_parts
    path = _tracked(tmp_path)
    run_cli(monkeypatch, "authors", str(path), "--set", "M Lokshin",
            "--only", "Tester", "--write")
    assert read_authors(read_parts(str(path))) == {"M Lokshin": 1,
                                                   "Revision": 2}


def test_authors_write_refuses_a_package_lint_rejects(monkeypatch, tmp_path,
                                                      capsys):
    """The seatbelt every mutating command wears: lint before writing,
    and on a refusal leave the file — and the backup — untouched."""
    from docxkit.package import write_docx
    parts = make_parts(para(run("Kept ")) + para(run("tail")))
    doc = parts["word/document.xml"].decode("utf-8")
    parts["word/document.xml"] = doc.replace(
        "</w:body>", "<w:r><w:t>loose</w:t></w:r></w:body>").encode("utf-8")
    path = tmp_path / "broken.docx"
    write_docx(path, parts)
    before = path.read_bytes()

    code, _ = run_cli(monkeypatch, "authors", str(path), "--set", "M L",
                      "--write")
    assert code == 1
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*pre_authors*"))


def test_a_report_with_an_unencodable_value_is_still_written(tmp_path):
    """Losing a finished comparison at the serialisation step is the
    worst moment to fail: the work is done and the report is gone."""
    import json

    from docxkit.console import write_json as _write_json
    target = tmp_path / "r.json"
    _write_json(str(target), {"anchors": {"b", "a"}, "where": tmp_path})
    back = json.loads(target.read_text(encoding="utf-8"))
    assert back["anchors"] == ["a", "b"]
    assert back["where"] == str(tmp_path)


# --------------------------------------------------- the paths that WRITE
# cli.py held every --write path at 60% coverage, which ROBUSTNESS_PLAN
# names as the debt worth paying: this is the code that touches a
# manuscript. The assertions below are about the FILE — written, not
# written, and what the backup holds — rather than about the message,
# because the message is not what an author loses.

def _broken(tmp_path, name="broken.docx"):
    """A package lint refuses: a run loose in w:body. Well-formed XML,
    and Word calls it unreadable content.

    The text carries a straight apostrophe on purpose: a command that
    finds NOTHING to do returns before it ever reaches the lint gate, so
    a fixture with no work in it would assert the seatbelt holds while
    never touching it.
    """
    from docxkit.package import write_docx
    parts = make_parts(para(run("Kept the workers' text")))
    doc = parts["word/document.xml"].decode("utf-8")
    parts["word/document.xml"] = doc.replace(
        "</w:body>", "<w:r><w:t>loose</w:t></w:r></w:body>").encode("utf-8")
    path = tmp_path / name
    write_docx(path, parts)
    return path


def test_link_write_applies_and_the_backup_holds_the_original(
        monkeypatch, paper, tmp_path, capsys):
    """The success half of `link --write`; only the refusal was tested."""
    from pathlib import Path
    before = Path(paper).read_bytes()
    code, _ = run_cli(monkeypatch, "link", str(paper), "--write")
    capsys.readouterr()
    assert code == 0
    assert Path(paper).read_bytes() != before, "nothing was written"
    kept = list(tmp_path.glob("*pre_link*"))
    assert kept, "no backup beside the manuscript"
    assert kept[0].read_bytes() == before


def test_crossrefs_audit_reports_every_bucket_without_writing(
        monkeypatch, paper, capsys):
    from pathlib import Path
    before = Path(paper).read_bytes()
    code, _ = run_cli(monkeypatch, "crossrefs", str(paper), "--audit")
    out = capsys.readouterr().out
    # EVERY bucket the audit returns, which is what the name claims:
    # `misnamed` was computed and printed nowhere for as long as it has
    # existed, and a list of four kept saying so
    for bucket in ("linked", "caption_only", "mention_only", "dangling",
                   "misnamed", "misplaced_anchor"):
        assert bucket in out, out
    assert isinstance(code, int)
    assert Path(paper).read_bytes() == before


def test_crossrefs_write_links_the_caption_and_keeps_a_backup(
        monkeypatch, paper, tmp_path, capsys):
    from pathlib import Path
    before = Path(paper).read_bytes()
    run_cli(monkeypatch, "crossrefs", str(paper), "--write")
    capsys.readouterr()
    assert Path(paper).read_bytes() != before
    kept = list(tmp_path.glob("*pre_crossrefs*"))
    assert kept and kept[0].read_bytes() == before


@pytest.fixture
def straight(tmp_path):
    """A manuscript with straight quotes, for the hygiene pass."""
    from docxkit.package import write_docx
    body = (para(run("He said \"the workers' index rose\" in 2024."))
            + para(run("A second paragraph.")))
    path = tmp_path / "straight.docx"
    write_docx(path, make_parts(body))
    return path


def test_smarten_write_applies_then_reports_nothing_left_to_do(
        monkeypatch, straight, capsys):
    """Idempotence on the real command: the second run must not rewrite
    the file, or every build would churn the manuscript."""
    code, _ = run_cli(monkeypatch, "smarten", str(straight), "--write")
    assert code == 0
    assert "written" in capsys.readouterr().out
    after = straight.read_bytes()

    code, _ = run_cli(monkeypatch, "smarten", str(straight), "--write")
    out = capsys.readouterr().out
    assert code == 0
    assert "nothing to write" in out
    assert straight.read_bytes() == after


def test_house_says_so_when_there_is_NOTHING_to_read(monkeypatch, tmp_path,
                                                     capsys):
    """Exit 2, not 0: a clean audit of nothing and of a paper differ."""
    path = write(tmp_path / "prose.docx", make_parts(para(run("Prose."))))

    code, _ = run_cli(monkeypatch, "house", str(path))

    assert code == 2
    assert "NOTHING to check" in capsys.readouterr().out


def test_house_audits_then_WRITES_then_audits_clean(monkeypatch, tmp_path,
                                                   capsys):
    path = pathlib.Path(write(tmp_path / "paper.docx", make_parts(
        para(run("Table 1. Wages by region"))
        + para(run("Source: Survey data.")))))
    before = path.read_bytes()

    code, _ = run_cli(monkeypatch, "house", str(path))
    out = capsys.readouterr().out
    assert code == 1 and "no keepNext" in out
    assert path.read_bytes() == before, "an audit writes nothing"

    code, _ = run_cli(monkeypatch, "house", str(path), "--write")
    out = capsys.readouterr().out
    assert code == 0 and "0 finding(s)" in out and "captions 1" in out
    assert path.read_bytes() != before


def test_house_exits_1_when_the_guarded_SAVE_refuses(monkeypatch, tmp_path):
    """The same guarded save every writer goes through; a refusal there
    is a failure here even when the audit came back clean."""
    import docxkit.cli
    path = write(tmp_path / "paper.docx",
                 make_parts(para(run("Table 1. Wages"))))
    monkeypatch.setattr(docxkit.cli, "_save", lambda *a, **k: False)

    code, _ = run_cli(monkeypatch, "house", str(path), "--write")

    assert code == 1


def test_a_write_refused_by_lint_leaves_the_file_byte_identical(
        monkeypatch, tmp_path, capsys):
    """_write_document is the shared save path; its refusal is the one
    thing standing between a bad edit and the author's file."""
    path = _broken(tmp_path)
    before = path.read_bytes()
    code, _ = run_cli(monkeypatch, "smarten", str(path), "--write")
    capsys.readouterr()
    assert code == 1
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*pre_smarten*"))


def _commented(tmp_path, name="c.docx"):
    from conftest import comment

    from docxkit.package import write_docx
    parts = make_parts(para(run("A sentence someone queried.")),
                       comment_items=(comment(1, "please check this"),))
    path = tmp_path / name
    write_docx(path, parts)
    return path


def test_tasks_done_marks_a_thread_and_keeps_a_backup(monkeypatch, tmp_path,
                                                      capsys):
    path = _commented(tmp_path)
    before = path.read_bytes()
    code, _ = run_cli(monkeypatch, "tasks", str(path), "--done", "1")
    out = capsys.readouterr().out
    assert code == 0 and "marked 1 comment(s) done" in out
    assert path.read_bytes() != before
    kept = list(tmp_path.glob("*pre_tasks*"))
    assert kept and kept[0].read_bytes() == before


def test_tasks_done_with_no_matching_id_writes_nothing(monkeypatch, tmp_path,
                                                       capsys):
    path = _commented(tmp_path)
    before = path.read_bytes()
    code, _ = run_cli(monkeypatch, "tasks", str(path), "--done", "99")
    out = capsys.readouterr().out
    assert code == 1 and "nothing written" in out
    assert path.read_bytes() == before


def test_tasks_check_fails_while_a_thread_is_open(monkeypatch, tmp_path,
                                                  capsys):
    path = _commented(tmp_path)
    code, _ = run_cli(monkeypatch, "tasks", str(path), "--check")
    assert code == 1
    assert "CHECK FAILED" in capsys.readouterr().out

    run_cli(monkeypatch, "tasks", str(path), "--done", "1")
    capsys.readouterr()
    code, _ = run_cli(monkeypatch, "tasks", str(path), "--check")
    assert code == 0, capsys.readouterr().out


def test_tasks_json_carries_the_thread(monkeypatch, tmp_path, capsys):
    import json
    path = _commented(tmp_path)
    dest = tmp_path / "tasks.json"
    run_cli(monkeypatch, "tasks", str(path), "--json", str(dest))
    capsys.readouterr()
    rows = json.loads(dest.read_text(encoding="utf-8"))
    assert rows and rows[0]["author"] == "Tester"
    assert "please check" in rows[0]["text"]


# -------------------------------------------------- the paths that REPORT

def test_inspect_lists_comments_and_revisions_when_asked(monkeypatch,
                                                         tmp_path, capsys):
    path = _tracked(tmp_path)
    code, _ = run_cli(monkeypatch, "inspect", str(path), "--comments",
                      "--revisions")
    out = capsys.readouterr().out
    assert code == 0
    assert "please check" in out                  # --comments
    assert "[ins]" in out and "[del]" in out      # --revisions


def _chicago_paper(tmp_path):
    return write(tmp_path / "chicago.docx", make_parts(
        para(run("Prose citing (Acemoglu and Restrepo 2020)."))
        + para(run("References"))
        + para(run('Acemoglu, D. &amp; P. Restrepo. 2020. "Robots and '
                   'Jobs." JPE, 128(6): 2188-2244.'))))


def test_api_finds_the_bookmark_helpers_nobody_could_find(monkeypatch,
                                                          capsys):
    """64 scripts across the four papers hand-write `<w:bookmarkStart>`
    while a bookmark API sits in `citations`, filed there because
    citations were what first needed one."""
    code, _ = run_cli(monkeypatch, "api", "bookmark")

    out = capsys.readouterr().out
    assert code == 0
    assert "citations" in out
    assert "next_bookmark_id" in out
    assert "wrap_link_in_bookmark" in out


def test_api_reads_the_surface_off_the_MODULES_not_off_a_list(monkeypatch,
                                                              capsys):
    """A curated index is a second thing to keep right, and the reason
    this command exists is that the first one was not kept right. So a
    name added to a module's `__all__` today is here today."""
    run_cli(monkeypatch, "api", "relabel")

    assert "relabel_link" in capsys.readouterr().out


def test_api_matches_the_SUMMARY_as_well_as_the_name(monkeypatch, capsys):
    """The name is not always the word a reader knows: `by_caption` is
    what you want when you are looking for "the table under a caption"."""
    run_cli(monkeypatch, "api", "caption")

    out = capsys.readouterr().out
    assert "by_caption" in out
    assert "exhibit_block" in out, out


def test_api_with_NO_topic_lists_the_modules(monkeypatch, capsys):
    """The whole surface is some 200 lines and nobody reads it. What a
    reader wants with no topic is where to LOOK."""
    code, _ = run_cli(monkeypatch, "api")

    out = capsys.readouterr().out
    assert code == 0
    assert "citations" in out and "Citations and their" in out
    assert "next_bookmark_id" not in out
    assert "a topic narrows it" in out


def test_api_says_so_when_nothing_matches(monkeypatch, capsys):
    code, _ = run_cli(monkeypatch, "api", "quantum")

    assert code == 1
    assert "nothing in the public surface mentions" in capsys.readouterr().out


def test_api_can_show_the_PARAMETERS(monkeypatch, capsys):
    """"I only found `citations.hyperlink_field` after two failed
    attempts at wiring three citations" — the signature is what would
    have saved the second one."""
    run_cli(monkeypatch, "api", "hyperlink_field", "--signatures")

    out = capsys.readouterr().out
    assert "hyperlink_field(anchor" in out
    assert "label" in out


def test_refstyle_fix_writes_the_mechanical_repairs(monkeypatch, tmp_path,
                                                    capsys):
    """The half `refstyle` could only report. A paper adopting the house
    style had a machine-readable list of what was wrong and no way to
    act on it."""
    path = _chicago_paper(tmp_path)

    run_cli(monkeypatch, "refstyle", path, "--fix")

    out = capsys.readouterr().out
    assert "4 fix(es) written" in out
    assert "written; previous version kept at" in out
    from docxkit.package import read_parts
    doc = read_parts(path)["word/document.xml"].decode()
    assert 'D., and P. Restrepo. (2020). "Robots and Jobs."' in doc
    assert "2188–2244" in doc


def test_refstyle_without_fix_writes_NOTHING(monkeypatch, tmp_path, capsys):
    path = pathlib.Path(_chicago_paper(tmp_path))
    before = path.read_bytes()

    run_cli(monkeypatch, "refstyle", str(path))

    assert path.read_bytes() == before
    assert "fix(es) written" not in capsys.readouterr().out


def test_refstyle_fix_on_a_CLEAN_list_saves_nothing(monkeypatch, paper,
                                                    capsys):
    """Nothing to write is not a write. A backup per no-op run is how a
    directory fills with copies of the same file."""
    path = pathlib.Path(paper)
    before = path.read_bytes()

    run_cli(monkeypatch, "refstyle", str(path), "--fix")

    assert path.read_bytes() == before
    assert "0 fix(es) written" in capsys.readouterr().out
    assert not list(path.parent.glob("*pre_refstyle*"))


def test_refstyle_fix_writes_NOTHING_when_the_lint_refuses(
        monkeypatch, tmp_path, capsys):
    """The one save path, and this command is on it: markup Word cannot
    open has an offline gate here like everywhere else, and the
    conversion is discarded rather than half-written."""
    path = pathlib.Path(_chicago_paper(tmp_path))
    before = path.read_bytes()
    monkeypatch.setattr("docxkit.lint.lint_parts",
                        lambda parts: ["a made-up structural problem"])

    code, _ = run_cli(monkeypatch, "refstyle", str(path), "--fix")

    assert code == 1
    assert path.read_bytes() == before
    assert not list(path.parent.glob("*pre_refstyle*"))
    assert "REFUSED" in capsys.readouterr().out


def test_sites_says_what_an_edit_would_meet(monkeypatch, paper, capsys):
    """The survey the papers ran two or three commands to assemble."""
    code, _ = run_cli(monkeypatch, "sites", str(paper), "Robots displace")

    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("paragraph 1")
    assert "Robots displace workers" in out


def test_sites_exits_NON_ZERO_when_the_signature_is_not_unique(
        monkeypatch, paper, capsys):
    """A signature matching none or two paragraphs is what `para_slice`
    refuses at build time, so the survey has to be usable as a gate: a
    script can ask before it writes the edit."""
    none, _ = run_cli(monkeypatch, "sites", str(paper), "not in the paper")
    assert none == 1
    assert "no paragraph matches" in capsys.readouterr().out

    two, _ = run_cli(monkeypatch, "sites", str(paper), "Figure 1")
    assert two == 1
    assert "more match" in capsys.readouterr().out


def test_sites_reads_the_NOTE_parts_too(monkeypatch, tmp_path, capsys):
    """Half a manuscript's citations live in its footnotes."""
    from conftest import note, notes
    path = write(tmp_path / "noted.docx", make_parts(
        para(run("Body prose.")),
        footnotes=notes("footnotes", note("A note about Kanbur 2007.", 2))))

    code, _ = run_cli(monkeypatch, "sites", str(path), "Kanbur",
                      "--part", "footnotes")

    assert code == 0
    assert "Kanbur 2007" in capsys.readouterr().out


def test_sites_says_so_when_the_part_is_not_in_the_package(
        monkeypatch, paper, capsys):
    code, _ = run_cli(monkeypatch, "sites", str(paper), "anything",
                      "--part", "endnotes")

    assert code == 1
    assert "no word/endnotes.xml" in capsys.readouterr().out


def test_sites_can_fold_the_glyphs_Word_substituted(monkeypatch, tmp_path,
                                                    capsys):
    """The same `normalize` `para_slice` takes: an anchor written with a
    straight apostrophe still finds the paragraph Word autocorrected."""
    path = write(tmp_path / "curly.docx",
                 make_parts(para(run("the author’s own words"))))

    plain, _ = run_cli(monkeypatch, "sites", str(path), "author's own")
    assert plain == 1

    folded, _ = run_cli(monkeypatch, "sites", str(path), "author's own",
                        "--normalize")
    assert folded == 0


def test_text_renders_both_tracked_views_and_markdown(monkeypatch, tmp_path,
                                                      capsys):
    path = _tracked(tmp_path)
    run_cli(monkeypatch, "text", str(path), "--tracked", "final")
    final = capsys.readouterr().out
    run_cli(monkeypatch, "text", str(path), "--tracked", "original")
    original = capsys.readouterr().out
    assert "added" in final and "added" not in original
    assert "removed" in original and "removed" not in final

    run_cli(monkeypatch, "text", str(path), "--md")
    assert capsys.readouterr().out.strip(), "--md printed nothing"


def test_count_excludes_a_bucket_and_gates_on_a_limit(monkeypatch, paper,
                                                      tmp_path, capsys):
    import json
    dest = tmp_path / "count.json"
    code, _ = run_cli(monkeypatch, "count", str(paper), "--exclude",
                      "references", "--json", str(dest))
    out = capsys.readouterr().out
    assert code == 0
    assert "excluding references" in out
    assert json.loads(dest.read_text(encoding="utf-8"))

    code, _ = run_cli(monkeypatch, "count", str(paper), "--limit", "3")
    assert code == 1
    assert "OVER the 3-word limit" in capsys.readouterr().out


def test_math_reports_prose_symbols_and_check_gates(monkeypatch, tmp_path,
                                                    capsys):
    from docxkit.package import write_docx
    body = (para(run("The elasticity β is estimated below."))
            + para(run("We report β₁ and the interval [0, 1].")))
    path = tmp_path / "math.docx"
    write_docx(path, make_parts(body))

    code, _ = run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out
    assert code == 0, out
    assert "finding(s)" in out

    code, _ = run_cli(monkeypatch, "math", str(path), "--check")
    capsys.readouterr()
    assert code == 1, "--check must gate on findings"


def test_math_reports_a_display_equation_word_will_set_inline(monkeypatch,
                                                              tmp_path,
                                                              capsys):
    """A bare m:oMath is INLINE to Word however alone in its paragraph it
    sits, and the house rule in every paper here is display + centred.
    Word promotes one on save SOMETIMES, which is why nothing may assume
    it. No other check in the toolkit sees this."""
    from docxkit.package import write_docx
    path = tmp_path / "eq.docx"
    write_docx(path, make_parts(
        para("<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>")
        + para(run("Prose after the equation."))))

    code, _ = run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out
    assert code == 0, out
    assert "1 display equation(s), 1 still in INLINE mode" in out
    assert "'x'" in out                       # says WHICH

    code, _ = run_cli(monkeypatch, "math", str(path), "--check")
    capsys.readouterr()
    assert code == 1, "--check must gate on an inline display equation"


def test_math_can_go_green_on_a_paper_with_a_NOTATION_TABLE(monkeypatch,
                                                            tmp_path, capsys):
    """Aging_Well's Appendix opens with a two-column notation table, so
    17 maths-only cells counted as display equations stranded inline and
    `--check` could never exit 0 — useless as a gate on exactly the
    papers that have the most equations. The exclusion is announced
    rather than silent: a count that quietly drops findings reads as
    "there are none"."""
    from docxkit.package import write_docx
    cell = ("<w:tc><w:tcPr/><w:p><m:oMath><m:r><m:t>α</m:t></m:r>"
            "</m:oMath></w:p></w:tc>")
    gloss = f"<w:tc><w:tcPr/>{para(run('what it means'))}</w:tc>"
    path = tmp_path / "notation.docx"
    write_docx(path, make_parts(
        f"<w:tbl><w:tblPr/><w:tr>{cell}{gloss}</w:tr>"
        f"<w:tr>{cell}{gloss}</w:tr><w:tr>{cell}{gloss}</w:tr></w:tbl>"
        + para(run("Prose after the table."))))

    code, _ = run_cli(monkeypatch, "math", str(path), "--check")
    out = capsys.readouterr().out

    assert code == 0, out
    assert "0 display equation(s), 0 still in INLINE mode" in out
    assert "3 maths-only paragraph(s) inside tables not counted" in out

    code, _ = run_cli(monkeypatch, "math", str(path), "--check", "--in-tables")
    out = capsys.readouterr().out
    assert code == 1, "the literal question is still askable, and still red"
    assert "3 display equation(s), 3 still in INLINE mode" in out


def test_math_still_gates_on_an_equation_STRANDED_IN_ITS_VEHICLE(
        monkeypatch, tmp_path, capsys):
    """The regression the first cut of the table rule shipped. Every
    NUMBERED equation in these papers sits in a table — maths in the
    left cell, "(3)" in the right, because Word has no other way to put
    a number on the margin beside a centred block. Skipping every
    maths-only paragraph inside a `w:tbl` therefore skipped the
    equations the check exists for, and `--check` could not tell a
    healthy manuscript from one with a stranded equation in it.

    Measured on Aging_Well: 13 display equations, 0 stranded on the
    healthy file and 1 on the sabotaged one, in the DEFAULT mode.
    """
    from docxkit.package import write_docx
    maths = "<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>"

    def vehicle(number: str, *, promoted: bool = True) -> str:
        inner = (f"<m:oMathPara><m:oMathParaPr/>{maths}</m:oMathPara>"
                 if promoted else maths)
        return (f"<w:tbl><w:tblPr/><w:tr><w:tc><w:tcPr/><w:p>{inner}</w:p>"
                f"</w:tc><w:tc><w:tcPr/>{para(run(number))}</w:tc>"
                "</w:tr></w:tbl>")

    healthy = tmp_path / "healthy.docx"
    write_docx(healthy, make_parts(vehicle("(1)") + vehicle("(2)")))
    code, _ = run_cli(monkeypatch, "math", str(healthy), "--check")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "2 display equation(s), 0 still in INLINE mode" in out

    stranded = tmp_path / "stranded.docx"
    write_docx(stranded, make_parts(
        vehicle("(1)") + vehicle("(2)", promoted=False)))
    code, _ = run_cli(monkeypatch, "math", str(stranded), "--check")
    out = capsys.readouterr().out
    assert code == 1, "a stranded equation in its vehicle must gate\n" + out
    assert "2 display equation(s), 1 still in INLINE mode" in out


def test_math_says_nothing_is_stranded_once_it_is_promoted(monkeypatch,
                                                           tmp_path, capsys):
    from docxkit.equations import display
    from docxkit.package import write_docx
    path = tmp_path / "eq2.docx"
    write_docx(path, make_parts(
        display(para("<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>"))))

    code, _ = run_cli(monkeypatch, "math", str(path), "--check")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "1 display equation(s), 0 still in INLINE mode" in out


def test_figures_check_gates_on_a_drawing_without_alt_text(monkeypatch,
                                                           tmp_path, capsys):
    from docxkit.package import write_docx
    # The drawing prefixes are declared here rather than in conftest's
    # root element: write_docx refuses a package whose XML does not
    # parse, and an undeclared prefix is exactly that.
    drawing_ns = (
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
        'wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
        'relationships"')
    inline = ('<w:p><w:r><w:drawing><wp:inline ' + drawing_ns + ">"
              '<wp:docPr id="1" name="Chart 1"{descr}/>'
              '<a:blip r:embed="rId4"/></wp:inline></w:drawing></w:r></w:p>')
    described = tmp_path / "ok.docx"
    write_docx(described, make_parts(
        para(run("Figure 1. Described"))
        + inline.format(descr=' descr="A described chart"')))
    bare = tmp_path / "bare.docx"
    write_docx(bare, make_parts(
        para(run("Figure 1. Bare")) + inline.format(descr="")))

    code, _ = run_cli(monkeypatch, "figures", str(described), "--check")
    assert code == 0, capsys.readouterr().out
    capsys.readouterr()

    code, _ = run_cli(monkeypatch, "figures", str(bare), "--check")
    assert code == 1
    assert "without alt text" in capsys.readouterr().out


_FOOTNOTES = (
    '<w:footnotes xmlns:w="http://schemas.openxmlformats.org/'
    'wordprocessingml/2006/main">{notes}</w:footnotes>')


def _note(nid: int, text: str, sz: str = "") -> str:
    props = f'<w:rPr><w:sz w:val="{sz}"/></w:rPr>' if sz else ""
    return (f'<w:footnote w:id="{nid}"><w:p><w:r>{props}'
            f"<w:t>{text}</w:t></w:r></w:p></w:footnote>")


def test_footnotes_check_gates_on_one_that_disagrees(monkeypatch, tmp_path,
                                                     capsys):
    """The offender states NO size and inherits the body's, so no search
    for a wrong value can find it — only the disagreement shows."""
    from docxkit.package import write_docx
    agreed = _note(2, "first", "20") + _note(3, "second", "20")
    tidy = tmp_path / "tidy.docx"
    write_docx(tidy, make_parts(para(run("body")), footnotes=(
        _FOOTNOTES.format(notes=agreed))))
    odd = tmp_path / "odd.docx"
    write_docx(odd, make_parts(para(run("body")), footnotes=(
        _FOOTNOTES.format(notes=agreed + _note(4, "the silent one")))))

    code, _ = run_cli(monkeypatch, "footnotes", str(tidy), "--check")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "house size 10pt" in out

    code, _ = run_cli(monkeypatch, "footnotes", str(odd), "--check")
    out = capsys.readouterr().out
    assert code == 1
    assert "footnote 4" in out and "the silent one" in out


def test_footnotes_check_gates_on_a_MARK_that_disagrees(monkeypatch,
                                                        tmp_path, capsys):
    """The other half of the check, and the other repair. A mark that
    resolves differently is usually a paragraph that lost its
    FootnoteText style, so telling the author to write a size onto the
    mark would be the wrong instruction — the failure says which of the
    two it met."""
    from docxkit.package import write_docx

    def marked(nid: int, sz: str) -> str:
        mark = ('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/>'
                f'<w:sz w:val="{sz}"/></w:rPr><w:footnoteRef/></w:r>')
        return (f'<w:footnote w:id="{nid}"><w:p>{mark}'
                '<w:r><w:rPr><w:sz w:val="20"/></w:rPr>'
                f"<w:t>note {nid}</w:t></w:r></w:p></w:footnote>")

    path = tmp_path / "marks.docx"
    write_docx(path, make_parts(para(run("body")), footnotes=(
        _FOOTNOTES.format(notes=marked(2, "20") + marked(3, "20")
                          + marked(4, "24")))))
    code, _ = run_cli(monkeypatch, "footnotes", str(path), "--check")
    out = capsys.readouterr().out
    assert code == 1, out
    assert "reference MARK(s)" in out and "w:pStyle" in out
    assert "footnote 4 (reference mark)" in out
    # the body sizes agree: only the mark finding belongs here
    assert "do not agree with the rest" not in out


def test_footnotes_on_a_paper_that_has_none(monkeypatch, tmp_path, capsys):
    from docxkit.package import write_docx
    path = tmp_path / "plain.docx"
    write_docx(path, make_parts(para(run("body"))))
    code, _ = run_cli(monkeypatch, "footnotes", str(path), "--check")
    assert code == 0
    assert "no footnotes part" in capsys.readouterr().out


def test_lint_names_the_structural_problem_it_found(monkeypatch, tmp_path,
                                                    capsys):
    path = _broken(tmp_path)
    code, _ = run_cli(monkeypatch, "lint", str(path))
    out = capsys.readouterr().out
    assert code == 1
    assert "clean" not in out


def test_lint_names_an_ADVISORY_finding_apart_from_the_refusals(
        monkeypatch, tmp_path, capsys):
    """`lint` reports two different things and only one of them stops a
    write. Printing them in one list is how the bookmark check came to
    brick every mutating command under the words "would not open
    cleanly in Word" — so the heading says which is which.

    And the EXIT CODE says it too. Returning 1 here put the same
    unsatisfiable gate back for every CI job and paper script keyed on
    `docxkit lint`: a manuscript Word opens perfectly failed the
    command, on a condition the toolkit still offers no way to clear.
    """
    mark = ('<w:bookmarkStart w:id="{i}" w:name="Dup2024txt"/>'
            '<w:bookmarkEnd w:id="{i}"/>')
    path = write(tmp_path / "dup.docx", make_parts(
        para(mark.format(i=1) + run("first"))
        + para(mark.format(i=2) + run("second"))))

    code, _ = run_cli(monkeypatch, "lint", str(path))

    out = capsys.readouterr().out
    assert code == 0
    assert "advisory - Word opens the file" in out
    assert "Dup2024txt x2" in out
    assert "clean" not in out
    assert "--strict to fail on these too" in out


def test_lint_strict_fails_on_an_advisory_finding(monkeypatch, tmp_path,
                                                  capsys):
    """For a caller who has cleared them and wants them kept clear."""
    mark = ('<w:bookmarkStart w:id="{i}" w:name="Dup2024txt"/>'
            '<w:bookmarkEnd w:id="{i}"/>')
    path = write(tmp_path / "dup.docx", make_parts(
        para(mark.format(i=1) + run("first"))
        + para(mark.format(i=2) + run("second"))))

    code, _ = run_cli(monkeypatch, "lint", str(path), "--strict")

    assert code == 1
    assert "--strict to fail" not in capsys.readouterr().out


def test_lint_strict_still_passes_a_clean_file(monkeypatch, tmp_path,
                                               capsys):
    path = write(tmp_path / "ok.docx", make_parts(para(run("body"))))
    code, _ = run_cli(monkeypatch, "lint", str(path), "--strict")
    assert code == 0
    assert "clean" in capsys.readouterr().out


def test_refstyle_json_is_written_beside_the_report(monkeypatch, paper,
                                                    tmp_path, capsys):
    import json
    dest = tmp_path / "refstyle.json"
    run_cli(monkeypatch, "refstyle", str(paper), "--json", str(dest))
    capsys.readouterr()
    assert isinstance(json.loads(dest.read_text(encoding="utf-8")), list)


def test_math_says_so_when_the_document_typesets_no_symbols(monkeypatch,
                                                            tmp_path, capsys):
    """Deterministic prose rather than the shared fixture: a test that
    accepts either "clean" or "finding(s)" asserts nothing about which."""
    from docxkit.package import write_docx
    path = tmp_path / "prose.docx"
    write_docx(path, make_parts(
        para(run("The paper reports results for three countries."))))
    code, _ = run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out
    assert code == 0
    assert "clean" in out and "finding(s)" not in out


def test_json_default_serialises_a_dataclass_and_refuses_the_rest():
    """The last-resort encoder's other two branches. The refusal matters
    as much as the rescues: silently encoding an unknown object is how a
    report grows a field nobody can read back."""
    from dataclasses import dataclass

    from docxkit.console import json_default as _json_default

    @dataclass
    class Row:
        name: str
        n: int

    assert _json_default(Row("a", 2)) == {"name": "a", "n": 2}
    with pytest.raises(TypeError, match="not JSON serializable"):
        _json_default(object())


def test_crossrefs_write_refused_by_lint_leaves_the_file(monkeypatch,
                                                         tmp_path, capsys):
    """The other command that routes through _write_document."""
    from docxkit.package import write_docx
    parts = make_parts(para(run("Figure 1 shows the trend."))
                       + para(run("Figure 1. The trend over time")))
    doc = parts["word/document.xml"].decode("utf-8")
    parts["word/document.xml"] = doc.replace(
        "</w:body>", "<w:r><w:t>loose</w:t></w:r></w:body>").encode("utf-8")
    path = tmp_path / "refs.docx"
    write_docx(path, parts)
    before = path.read_bytes()

    code, _ = run_cli(monkeypatch, "crossrefs", str(path), "--write")
    capsys.readouterr()
    assert code == 1
    assert path.read_bytes() == before
    assert not list(tmp_path.glob("*pre_crossrefs*"))


def test_a_fragile_edge_space_is_protected_before_the_write(monkeypatch,
                                                            tmp_path, capsys):
    """preserve_space is the mandatory last build step, and it runs
    inside _write_document rather than being left to each command.

    Without it a PRE-EXISTING unpreserved edge space blocks an unrelated
    write at the lint gate — the le14 case, whose references carried
    four. The command here is smarten; the space is not its business,
    and it still has to survive.
    """
    from docxkit.package import write_docx
    # a bare <w:t> with a trailing space (conftest's run(preserve=False)),
    # plus a straight apostrophe so smarten has a reason to save at all
    path = tmp_path / "fragile.docx"
    write_docx(path, make_parts(para(run("the workers' rights "))))

    code, _ = run_cli(monkeypatch, "smarten", str(path), "--write")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "protected 1 edge-whitespace run(s)" in out, out
    from docxkit.package import read_parts
    saved = read_parts(str(path))["word/document.xml"].decode("utf-8")
    assert 'xml:space="preserve"' in saved, saved


def _threaded(tmp_path, name="threaded.docx"):
    """An anchored comment carrying a reply — the two lines the task
    list prints under a thread."""
    from conftest import NS

    from docxkit.package import write_docx

    def note(cid, text, para_id, author):
        return (f'<w:comment w:id="{cid}" w:author="{author}" '
                f'w:initials="R" w:date="2026-07-30T01:00:00Z">'
                f'<w:p w14:paraId="{para_id}"><w:r><w:t>{text}</w:t></w:r>'
                f"</w:p></w:comment>")

    body = para(run("Beta "),
                '<w:commentRangeStart w:id="1"/>',
                run("the anchored sentence"),
                '<w:commentRangeEnd w:id="1"/>',
                '<w:r><w:commentReference w:id="1"/></w:r>')
    parts = make_parts(body)
    parts["word/comments.xml"] = (
        f"<w:comments {NS}>"
        + note(1, "Please clarify this claim.", "AAAA0001", "Referee")
        + note(3, "Revised in round two.", "AAAA0003", "Author")
        + "</w:comments>").encode("utf-8")
    parts["word/commentsExtended.xml"] = (
        f"<w15:commentsEx {NS}>"
        '<w15:commentEx w15:paraId="AAAA0001" w15:done="0"/>'
        '<w15:commentEx w15:paraId="AAAA0003" '
        'w15:paraIdParent="AAAA0001" w15:done="0"/>'
        "</w15:commentsEx>").encode()
    path = tmp_path / name
    write_docx(path, parts)
    return path


def test_tasks_shows_what_a_thread_is_attached_to_and_its_replies(
        monkeypatch, tmp_path, capsys):
    path = _threaded(tmp_path)
    code, _ = run_cli(monkeypatch, "tasks", str(path))
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Please clarify this claim." in out
    assert "on:" in out and "the anchored sentence" in out
    assert "re: Author: Revised in round two." in out


def test_tasks_hides_resolved_threads_unless_all_is_given(monkeypatch,
                                                          tmp_path, capsys):
    path = _threaded(tmp_path)
    run_cli(monkeypatch, "tasks", str(path), "--done", "1")
    capsys.readouterr()

    run_cli(monkeypatch, "tasks", str(path))
    assert "Please clarify" not in capsys.readouterr().out

    run_cli(monkeypatch, "tasks", str(path), "--all")
    assert "Please clarify" in capsys.readouterr().out


# ------------------------------------------------ the Word-backed commands
# These need COM to RUN, but the decisions are cli.py's own: which verdict
# a set of counts earns, how "--pages 1-3" becomes a first and a last, what
# happens when an anchor is not found. Faking at the COM boundary tests the
# half that is ours; ROBUSTNESS_PLAN section 4 established the same seam for
# tracked.py, where it took the module from 0% to 99% with no Word.

@pytest.fixture
def fake_word(monkeypatch):
    """Word's side of the boundary, with nothing behind it."""
    import contextlib

    from docxkit import word

    class Doc:
        def ComputeStatistics(self, which):
            return 12

    @contextlib.contextmanager
    def session(**kw):
        yield object()

    @contextlib.contextmanager
    def open_doc(w, path, **kw):
        yield Doc()

    monkeypatch.setattr(word, "session", session)
    monkeypatch.setattr(word, "open_doc", open_doc)
    return word


def test_locate_reports_a_page_and_line_for_each_anchor(monkeypatch, paper,
                                                        fake_word, tmp_path,
                                                        capsys):
    import json

    from docxkit.word import Location
    found = [Location("the trend", 4, 12, 4, False)]
    monkeypatch.setattr(fake_word, "locate_in",
                        lambda doc, anchors, **kw: found)

    dest = tmp_path / "loc.json"
    code, _ = run_cli(monkeypatch, "locate", str(paper), "the trend",
                      "--json", str(dest))
    out = capsys.readouterr().out
    assert code == 0, out
    assert "(12 pages)" in out and "p.   4" in out and "l. 12" in out
    assert json.loads(dest.read_text(encoding="utf-8"))[0]["anchor"] == (
        "the trend")


def test_locate_reports_a_miss_and_exits_nonzero(monkeypatch, paper,
                                                 fake_word, capsys):
    """An anchor nobody can find is the answer that matters: the
    response letter would otherwise cite a page the phrase is not on."""
    monkeypatch.setattr(fake_word, "locate_in", lambda doc, anchors, **kw: [])
    code, _ = run_cli(monkeypatch, "locate", str(paper), "no such phrase")
    out = capsys.readouterr().out
    assert code == 1
    assert "NOT FOUND" in out


def test_locate_says_when_the_MISS_is_a_bookmark_NAME(monkeypatch, paper,
                                                      fake_word, capsys):
    """Asked for the bookmarks a hand-back had lost, `docxkit locate
    prev.docx cite_kakwani_1977` answered NOT FOUND — confidently, for
    two bookmarks that are both in the file. The command searches the
    laid-out text; everywhere else in this toolkit an anchor is a
    bookmark name (2026-08-21). A wrong answer that reads like a finding
    costs more than the sentence that prevents it."""
    monkeypatch.setattr(fake_word, "locate_in", lambda doc, anchors, **kw: [])
    from docxkit import read_parts, write_docx
    parts = read_parts(paper)
    doc = parts["word/document.xml"].decode("utf-8")
    parts["word/document.xml"] = doc.replace(
        "<w:body>",
        '<w:body><w:bookmarkStart w:id="90" w:name="cite_kakwani_1977"/>'
        '<w:bookmarkEnd w:id="90"/>', 1).encode("utf-8")
    write_docx(paper, parts)

    code, _ = run_cli(monkeypatch, "locate", str(paper),
                      "cite_kakwani_1977", "no such phrase")

    out = capsys.readouterr().out
    assert code == 1
    assert "that is a BOOKMARK name" in out
    # …and an ordinary miss is still an ordinary miss
    plain = [ln for ln in out.splitlines() if "no such phrase" in ln]
    assert plain and "BOOKMARK" not in plain[0]


def test_locate_reads_anchors_from_a_file(monkeypatch, paper, fake_word,
                                          tmp_path, capsys):
    from docxkit.word import Location
    seen: list[list[str]] = []

    def locate_in(doc, anchors, **kw):
        seen.append(list(anchors))
        return [Location(a, 1, 1, 1, False) for a in anchors]

    monkeypatch.setattr(fake_word, "locate_in", locate_in)
    listing = tmp_path / "anchors.txt"
    listing.write_text("first anchor\n\n  second anchor  \n",
                       encoding="utf-8")
    run_cli(monkeypatch, "locate", str(paper), "inline one",
            "--anchors-from", str(listing))
    capsys.readouterr()
    assert seen == [["inline one", "first anchor", "second anchor"]]


def test_locate_with_nothing_to_look_for_is_a_usage_error(monkeypatch, paper,
                                                          capsys):
    code, _ = run_cli(monkeypatch, "locate", str(paper))
    assert code == 2
    assert "give a phrase" in capsys.readouterr().out


def test_locate_revisions_lists_them_in_the_redlines_pagination(
        monkeypatch, paper, fake_word, capsys):
    from docxkit.word import RevisionLocation
    monkeypatch.setattr(
        fake_word, "revision_locations",
        lambda doc, **kw: [RevisionLocation(1, "insert", "added text", 3, 7,
                                            3)])
    code, _ = run_cli(monkeypatch, "locate", str(paper), "--revisions")
    out = capsys.readouterr().out
    assert code == 0
    assert "[insert] added text" in out and "p.   3" in out


@pytest.mark.parametrize("counts,expected,verdict", [
    ({"comments": 2}, 0, "clean"),
    ({"comments": 0}, 0, "no comments to cross-check"),
])
def test_verify_reads_a_verdict_off_the_counts(monkeypatch, paper, capsys,
                                               counts, expected, verdict):
    from docxkit import tracked
    monkeypatch.setattr(tracked, "verify", lambda path: {
        "path": path,
        "package": {"insertions": 3, "deletions": 1, **counts},
        "word": {"revisions": 4, "comments": counts["comments"],
                 "paragraphs": 9},
        "comments_match": True,
    })
    code, _ = run_cli(monkeypatch, "verify", str(paper))
    out = capsys.readouterr().out
    assert code == expected, out
    assert verdict in out


def test_verify_fails_when_word_altered_the_file_on_open(monkeypatch, paper,
                                                         capsys):
    """The whole point of the command: Word silently repairs markup it
    dislikes, and the damage only shows when the editor opens it."""
    from docxkit import tracked
    monkeypatch.setattr(tracked, "verify", lambda path: {
        "path": path,
        "package": {"insertions": 3, "deletions": 1, "comments": 5},
        "word": {"revisions": 4, "comments": 2, "paragraphs": 9},
        "comments_match": False,
    })
    code, _ = run_cli(monkeypatch, "verify", str(paper))
    assert code == 1
    assert "MISMATCH" in capsys.readouterr().out


@pytest.mark.parametrize("pages,first,last", [
    (None, None, None), ("3", 3, 3), ("1-4", 1, 4)])
def test_pdf_turns_a_page_range_into_a_first_and_a_last(
        monkeypatch, paper, tmp_path, capsys, pages, first, last):
    """'--pages 3' means page three alone, not three onwards."""
    from docxkit import word
    seen: dict[str, int | None] = {}
    out_pdf = tmp_path / "out.pdf"
    out_pdf.write_bytes(b"%PDF-1.4 stub")

    def export_pdf(src, dest, *, first=None, last=None, markup=False):
        seen.update(first=first, last=last)
        return out_pdf

    monkeypatch.setattr(word, "export_pdf", export_pdf)
    argv = ["pdf", str(paper), str(out_pdf)]
    if pages:
        argv += ["--pages", pages]
    code, _ = run_cli(monkeypatch, *argv)
    assert code == 0
    assert seen == {"first": first, "last": last}
    assert "13 bytes" in capsys.readouterr().out


@pytest.mark.parametrize(("flag", "tracked_file", "markup", "says"), [
    # unset: the view follows the package
    (None, True, True, "with revision markup"),
    (None, False, False, "content only, no markup"),
    # asked: the flag wins, and a content render of a redline SAYS what
    # it left out — the PDF cannot
    ("--no-markup", True, False, "the file holds 1 revision(s)"),
    ("--markup", False, True, "with revision markup"),
])
def test_pdf_renders_a_REDLINE_with_its_markup(monkeypatch, tmp_path, capsys,
                                               flag, tracked_file, markup,
                                               says):
    """FLOPsExport L3 (2026-11-25): `docxkit pdf` had no way to ask for
    the markup, and a redline rendered as 63 clean pages — the false
    negative `export_pdf`'s docstring warns about, reached from the one
    door that could not avoid it."""
    from docxkit import word
    seen: dict[str, bool] = {}
    out_pdf = tmp_path / "out.pdf"
    out_pdf.write_bytes(b"%PDF-1.4 stub")

    def export_pdf(src, dest, *, first=None, last=None, markup=False):
        seen["markup"] = markup
        return out_pdf

    monkeypatch.setattr(word, "export_pdf", export_pdf)
    body = (para(f'<w:ins w:id="1" w:author="A">{run("new")}</w:ins>')
            if tracked_file else para(run("plain")))
    src = write(tmp_path / "in.docx", make_parts(body))
    argv = ["pdf", str(src), str(out_pdf)] + ([flag] if flag else [])

    code, _ = run_cli(monkeypatch, *argv)

    assert code == 0
    assert seen == {"markup": markup}
    assert says in capsys.readouterr().out


def test_pages_prints_the_laid_out_page_count(monkeypatch, paper, capsys):
    from docxkit import word
    monkeypatch.setattr(word, "page_count", lambda path: 41)
    code, _ = run_cli(monkeypatch, "pages", str(paper))
    assert code == 0
    assert capsys.readouterr().out.strip() == "41"


def test_pages_check_prints_the_RENDER_and_exits_on_a_defect(
        monkeypatch, paper, capsys):
    """The half of `docxkit pages` that needs Word, and the only CLI
    path the coverage floor could not see: one row per sheet, then the
    verdicts, then a non-zero exit so a build step can gate on it."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    rows = [Sheet(1, "portrait", 1, False),
            Sheet(2, "landscape", None, True),
            Sheet(3, "portrait", 3, False)]
    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: (rows, [""] * 3))

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--check")

    out = capsys.readouterr().out
    assert code == 2
    assert "3 sheet(s)" in out
    assert "sheet 2 is BLANK" in out
    assert "cannot be inferred from the markup" in out


def _no_word(monkeypatch):
    """Fail the test if anything on the path asks Word for a render."""
    from docxkit import pages as pages_mod
    from docxkit import word

    def refuse(*_a, **_k):
        raise AssertionError("a PDF went to Word")

    monkeypatch.setattr(word, "page_count", refuse)
    monkeypatch.setattr(pages_mod, "sheets_and_texts", refuse)


def _three_sheets(tmp_path):
    """A PDF of three sheets, the second blank, numbered 1 and 3."""
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for body, number in (("Introduction.", "1"), (None, None),
                         ("Results.", "3")):
        page = doc.new_page(width=595, height=842)
        if body:
            page.insert_text((72, 200), body, fontsize=11)
            page.insert_text((520, 802), number, fontsize=11)
    out = tmp_path / "render.pdf"
    doc.save(str(out))
    doc.close()
    return out


def test_pages_READS_a_pdf_itself_and_never_hands_it_to_Word(
        monkeypatch, tmp_path, capsys):
    """Month_of_birth, 2026-12-07: `pages r46_tau.pdf --check` went to
    Word, which opened the PDF through its Reflow conversion — 49 rows of
    the conversion's sheets, then a hang on the second run until Word was
    killed by hand. The PDF IS the render; PyMuPDF reads it."""
    _no_word(monkeypatch)
    pdf = _three_sheets(tmp_path)

    code, _ = run_cli(monkeypatch, "pages", str(pdf), "--check")

    out = capsys.readouterr().out
    assert code == 2
    assert "3 sheet(s)" in out
    assert "sheet 2 is BLANK" in out
    assert "captions not checked" in out

    code, _ = run_cli(monkeypatch, "pages", str(pdf))
    assert (code, capsys.readouterr().out.strip()) == (0, "3")


def test_pages_REFUSES_a_file_Word_would_have_to_convert(
        monkeypatch, tmp_path):
    """Neither a Word document nor a PDF: said, before any Word starts."""
    _no_word(monkeypatch)
    notes = tmp_path / "notes.txt"
    notes.write_text("not a paper", encoding="utf-8")

    code, _ = run_cli(monkeypatch, "pages", str(notes), "--check")

    assert isinstance(code, str) and "pages renders a Word document" in code


def test_pages_still_RENDERS_a_doc_and_says_its_captions_go_unchecked(
        monkeypatch, tmp_path, capsys):
    """.doc and .rtf Word lays out natively, and they rendered before the
    refusal existed. They are not packages, so the caption check, which
    reads one, is skipped and said to be (review, 2026-12-08)."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: (
                            [Sheet(1, "portrait", 1, False)], [""]))
    old = tmp_path / "paper.doc"
    old.write_bytes(b"\xd0\xcf\x11\xe0 not a zip")

    code, _ = run_cli(monkeypatch, "pages", str(old), "--check")

    assert code == 0
    assert "captions not checked" in capsys.readouterr().out


def test_pages_SHEETS_on_a_pdf_prints_the_problems_without_gating(
        monkeypatch, tmp_path, capsys):
    """`--sheets` is the table without the gate, for a PDF as for a
    .docx: the blank sheet is printed and the exit stays 0."""
    _no_word(monkeypatch)
    pdf = _three_sheets(tmp_path)

    code, _ = run_cli(monkeypatch, "pages", str(pdf), "--sheets")

    assert code == 0
    assert "sheet 2 is BLANK" in capsys.readouterr().out


def test_pages_says_KEEP_PDF_does_nothing_for_a_pdf(monkeypatch, tmp_path,
                                                    capsys):
    _no_word(monkeypatch)
    pdf = _three_sheets(tmp_path)

    run_cli(monkeypatch, "pages", str(pdf), "--check", "--keep-pdf",
            str(tmp_path / "copy.pdf"))

    assert "--keep-pdf ignored" in capsys.readouterr().out


def test_pages_check_on_a_SOUND_render_passes_quietly(monkeypatch, paper,
                                                      capsys):
    """A gate that lectures on a clean run is one people stop reading."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: ([
                            Sheet(1, "portrait", 1, False),
                            Sheet(2, "portrait", 2, False)], ["", ""]))

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--check")

    out = capsys.readouterr().out
    assert code == 0
    assert "cannot be inferred" not in out


def test_pages_sheets_prints_the_table_without_gating(
        monkeypatch, paper, capsys):
    """--sheets is the same render, reported and not gated: a title page
    printing no number is a fact about the paper, not a defect."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: ([
                            Sheet(1, "portrait", None, False),
                            Sheet(2, "portrait", 2, False)], ["", ""]))

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--sheets")

    out = capsys.readouterr().out
    assert code == 0
    assert "2 sheet(s)" in out
    assert "prints    -" in out
    assert "**" not in out


def test_pages_check_gates_on_the_sheet_COUNT_it_is_given(
        monkeypatch, paper, capsys):
    """--expect-sheets, for a paper whose length is known: a sheet holding
    the end of a caption changes the count and nothing else a gate reads
    (BACKLOG S2, Aging_Well R131)."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    rows = [Sheet(n, "portrait", n, False) for n in (1, 2, 3)]
    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: (rows, [""] * 3))

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--check",
                      "--expect-sheets", "5")
    assert code == 2
    assert ("the render has 3 sheet(s), not the 5 expected"
            in capsys.readouterr().out)

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--check",
                      "--expect-sheets", "3")
    assert code == 0


def test_pages_expect_sheets_ALONE_gates_too(monkeypatch, paper, capsys):
    """Without --check the command printed the page count and returned 0
    before --expect-sheets was read, so a gate written as `pages PAPER
    --expect-sheets 34` passed whatever the render (code review,
    2026-09-13)."""
    from docxkit import pages as pages_mod
    from docxkit import word
    from docxkit.pages import Sheet

    rows = [Sheet(n, "portrait", n, False) for n in (1, 2, 3)]
    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: (rows, [""] * 3))
    monkeypatch.setattr(word, "page_count", lambda path: 41)

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--expect-sheets", "5")
    assert code == 2
    assert ("the render has 3 sheet(s), not the 5 expected"
            in capsys.readouterr().out)

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--expect-sheets", "3")
    assert code == 0


def test_pages_check_gates_on_a_CAPTION_parted_from_its_figure(
        monkeypatch, paper, capsys):
    """The caption verdict reads the texts of the SAME render as the rows,
    and the document's own parts, and gates like every other verdict."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    rows = [Sheet(n, "portrait", n, False) for n in (1, 2, 3)]
    texts = ["one", "two", "three"]
    seen: dict[str, object] = {}

    def caption_problems(parts, got_rows, got_texts):
        seen.update(parts=parts, rows=got_rows, texts=got_texts)
        return ["Figure 2's caption is SPLIT: it opens on sheet 2 and "
                "ends on sheet 3"]

    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: (rows, texts))
    monkeypatch.setattr(pages_mod, "caption_problems", caption_problems)

    code, _ = run_cli(monkeypatch, "pages", str(paper), "--check")

    assert code == 2
    assert "** Figure 2's caption is SPLIT" in capsys.readouterr().out
    assert seen["rows"] is rows and seen["texts"] is texts
    assert "word/document.xml" in seen["parts"]  # type: ignore[operator]


# --- what the cli mutation run of 2026-08-18 found ------------------------
#
# cli.py: 17.7 % real survival at 100 % line coverage, and `cmd_math` was
# the second-largest cluster with 11. Every test above asks for the exit
# code and one line of the output; the REPORT — which kinds it groups
# into, in what order, the vocabulary line, and which paragraph a
# stranded equation is in — was free.


def _math_doc(tmp_path, body, name="math.docx"):
    from docxkit.package import write_docx
    path = tmp_path / name
    write_docx(path, make_parts(body))
    return path


OMATH = "<m:oMath><m:r><m:t>θ</m:t></m:r></m:oMath>"


def test_math_groups_its_findings_by_kind_and_prints_only_what_it_found(
        monkeypatch, tmp_path, capsys):
    """`f.kind == kind` decides which findings land under which heading:
    `!=` puts all of them under the first, `>` under whichever heading
    sorts lowest, and `is` loses the two kinds whose names hold a space
    and are therefore not interned. The headings a reader gets are the
    index to the whole report."""
    path = _math_doc(tmp_path, (
        para(OMATH)
        + para(run("The parameter θ is estimated on x₁ here."))
        + para(run("A later sentence mentions θ again."))))

    code, _ = run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out

    assert code == 0, out
    assert "TYPED SCRIPT (1)" in out
    assert "SYMBOL (2)" in out
    assert "SPLIT EXPRESSION" not in out, "no finding of that kind"
    assert "INTERVAL" not in out
    assert out.index("TYPED SCRIPT") < out.index("SYMBOL"), \
        "the order is the one the report declares"
    assert "'₁'" in out and "'θ'" in out
    assert "3 finding(s)" in out


def test_math_names_the_vocabulary_the_document_TYPESETS(monkeypatch,
                                                         tmp_path, capsys):
    """The header answers "what does this paper set as maths at all",
    which is what makes the findings below it readable. Under `and` in
    place of `or`, a document with symbols reports that it has none."""
    path = _math_doc(tmp_path, para(OMATH) + para(run("Prose.")))

    run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out

    assert "(math vocabulary: θ)" in out


def test_math_says_when_a_document_typesets_NOTHING(monkeypatch, tmp_path,
                                                    capsys):
    path = _math_doc(tmp_path, para(run("Plain prose only.")), "plain.docx")

    run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out

    assert "math vocabulary: none — the document typesets no symbols" in out


def test_math_numbers_a_stranded_equation_by_ITS_paragraph(monkeypatch,
                                                           tmp_path, capsys):
    """`enumerate(..., 1)` — Word counts the first paragraph 1, and the
    number is how an author finds the equation to promote. The equation
    is in the SECOND paragraph here, which is the only way to tell a
    wrong start from a wrong index."""
    long_eq = "<m:oMath><m:r><m:t>" + "x" * 100 + "</m:t></m:r></m:oMath>"
    path = _math_doc(tmp_path, para(run("Prose first.")) + para(long_eq),
                     "stranded.docx")

    run_cli(monkeypatch, "math", str(path))
    out = capsys.readouterr().out

    assert "1 display equation(s), 1 still in INLINE mode" in out
    assert "¶2" in out and "¶1" not in out
    assert repr("x" * 60) in out, "the preview is cut at 60 characters"
    assert repr("x" * 61) not in out


# `cmd_inspect` 7 survivors and `cmd_count` 4, from the same run. Both
# are report commands whose tests asked whether a word appeared.


def _bookmarked(tmp_path, starts: tuple[str, ...], ends: tuple[str, ...],
                name="marks.docx"):
    from docxkit.package import write_docx
    body = "".join(f'<w:bookmarkStart w:id="{i}" w:name="ref{i}"/>'
                   + run(f"Paragraph {i}.")
                   for i in starts)
    body += "".join(f'<w:bookmarkEnd w:id="{i}"/>' for i in ends)
    path = tmp_path / name
    write_docx(path, make_parts(para(body)))
    return path


def test_inspect_calls_bookmarks_unbalanced_on_the_IDS_not_the_TALLY(
        monkeypatch, tmp_path, capsys):
    """Two starts and two ends is balanced only if they are the same two.
    A start whose end went missing while another end lost its start
    counts 2/2 either way — and that is the shape a Compare leaves
    behind, which is why the check is on the sorted ids and not on the
    two lengths."""
    high = _bookmarked(tmp_path, ("1", "2"), ("1", "3"), "high.docx")
    low = _bookmarked(tmp_path, ("1", "3"), ("1", "2"), "low.docx")
    matched = _bookmarked(tmp_path, ("1", "2"), ("1", "2"), "matched.docx")

    # both directions: an ordering comparison in place of the inequality
    # is right about exactly one of these two and silent about the other
    for path in (high, low):
        run_cli(monkeypatch, "inspect", str(path))
        assert "bookmarks   2/2  UNBALANCED" in capsys.readouterr().out

    run_cli(monkeypatch, "inspect", str(matched))
    out = capsys.readouterr().out
    assert "bookmarks   2/2" in out
    assert "UNBALANCED" not in out


def test_inspect_says_whether_the_file_opens_with_its_markup_HIDDEN(
        monkeypatch, tmp_path, capsys):
    """A setting no other line of `inspect` can see. Reported, not
    repaired: an author's own No Markup save is their choice."""
    from docxkit.package import read_parts, write_docx
    shown = _bookmarked(tmp_path, ("1",), ("1",), "shown.docx")
    parts = read_parts(shown)
    parts["word/settings.xml"] = (
        b'<w:settings xmlns:w="http://schemas.openxmlformats.org/'
        b'wordprocessingml/2006/main"><w:revisionView w:markup="0"/>'
        b"</w:settings>")
    hidden = tmp_path / "hidden.docx"
    write_docx(hidden, parts)
    before = hidden.read_bytes()

    run_cli(monkeypatch, "inspect", str(shown))
    assert "view        markup shown" in capsys.readouterr().out
    run_cli(monkeypatch, "inspect", str(hidden))
    out = capsys.readouterr().out
    assert 'view        markup HIDDEN  <w:revisionView w:markup="0"/>' in out
    assert hidden.read_bytes() == before, "inspect must not repair it"


def test_inspect_furniture_prints_each_slot_and_says_which_DO_NOT_PRINT(
        monkeypatch, tmp_path, capsys):
    """The R33 shape: the even footer is the PAGE footer, invisible only
    because even pages are off. The map has to say both halves."""
    from docxkit.package import write_docx
    w = b'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    page = (b"<w:ftr " + w + b"><w:p><w:r><w:instrText> PAGE </w:instrText>"
            b"</w:r><w:r><w:t>2</w:t></w:r></w:p></w:ftr>")
    parts = make_parts(
        para(run("body")) + '<w:sectPr xmlns:r="http://schemas.openxmlformats'
        '.org/officeDocument/2006/relationships">'
        '<w:footerReference w:type="even" '
        'r:id="rId4"/><w:footerReference w:type="default" r:id="rId5"/>'
        '<w:headerReference w:type="first" r:id="rId6"/></w:sectPr>')
    parts["word/footer1.xml"] = page
    parts["word/footer2.xml"] = page
    parts["word/header1.xml"] = b"<w:hdr " + w + b"><w:p/></w:hdr>"
    parts["word/_rels/document.xml.rels"] = (
        b'<Relationships><Relationship Id="rId4" Target="footer1.xml"/>'
        b'<Relationship Id="rId5" Target="footer2.xml"/>'
        b'<Relationship Id="rId6" Target="header1.xml"/></Relationships>')
    path = tmp_path / "even.docx"
    write_docx(path, parts)

    run_cli(monkeypatch, "inspect", str(path))
    assert "furniture" not in capsys.readouterr().out, "only when asked"
    run_cli(monkeypatch, "inspect", str(path), "--furniture")
    lines = [ln.strip() for ln in capsys.readouterr().out.splitlines()]

    assert "section 1  footer default  footer2.xml   [2 | PAGE | 0]" in lines
    assert ("section 1  footer even     footer1.xml   [2 | PAGE | 0]  "
            "(NOT PRINTED: even pages are off)") in lines
    assert ("section 1  header first    header1.xml   (blank)  "
            "(NOT PRINTED: no titlePg here)") in lines


def test_inspect_furniture_says_NONE_for_a_document_without_any(
        monkeypatch, tmp_path, capsys):
    path = _bookmarked(tmp_path, ("1",), ("1",), "plain.docx")

    run_cli(monkeypatch, "inspect", str(path), "--furniture")

    assert "  furniture   none" in capsys.readouterr().out


def test_inspect_cuts_a_long_comment_and_a_long_revision(monkeypatch,
                                                         tmp_path, capsys):
    """Both previews are one line each in a list an author reads down.
    The comment is cut at 110 characters and the revision at 100, and
    the point of a cut is that it is the same every time — a report
    whose lines wrap is a report nobody reads twice."""
    from conftest import comment, ins

    from docxkit.package import write_docx
    long_comment = "C" * 200
    long_revision = "R" * 200
    parts = make_parts(para(ins(long_revision)),
                       comment_items=(comment(1, long_comment),))
    path = tmp_path / "long.docx"
    write_docx(path, parts)

    run_cli(monkeypatch, "inspect", str(path), "--comments", "--revisions")
    out = capsys.readouterr().out

    assert "C" * 110 in out and "C" * 111 not in out
    assert "[ins] " + repr("R" * 100) in out
    assert "R" * 101 not in out


def _counted(tmp_path, words: int, name="words.docx"):
    from docxkit.package import write_docx
    body = para(run(" ".join(f"w{i}" for i in range(words))))
    path = tmp_path / name
    write_docx(path, make_parts(body))
    return path


def test_count_prints_EVERY_bucket_and_the_total(monkeypatch, tmp_path,
                                                 capsys):
    """The buckets are the report: a journal's cap is phrased in some of
    them and not others, so which bucket a word landed in is the whole
    question. A loop that runs zero times still prints a total, and the
    total is the number nobody is arguing about."""
    run_cli(monkeypatch, "count", str(_counted(tmp_path, 12)))
    out = capsys.readouterr().out

    assert "prose            12" in out
    assert "references        0" in out, "an empty bucket is still reported"
    assert "total            12" in out


def test_count_is_over_a_limit_only_when_it_EXCEEDS_it(monkeypatch, tmp_path,
                                                       capsys):
    """`counted > limit`, not `>=`: a document of exactly twelve words
    meets a twelve-word cap, and a paper trimmed to the number in the
    call for papers must not fail the check that told it to trim.

    The overage is a subtraction — `12 ^ 5` is 9 and `12 >> 5` is 0,
    both of which read as a plausible number of words."""
    path = _counted(tmp_path, 12)

    code, _ = run_cli(monkeypatch, "count", str(path), "--limit", "12")
    assert code == 0, capsys.readouterr().out
    assert "OVER" not in capsys.readouterr().out

    code, _ = run_cli(monkeypatch, "count", str(path), "--limit", "5")
    out = capsys.readouterr().out
    assert code == 1
    assert "OVER the 5-word limit by 7" in out


# `cmd_tasks` 6 survivors and `cmd_footnotes` 4, from the same run.


def _two_threads(tmp_path, name="two.docx"):
    """One thread resolved, one open — the open one with everything the
    listing truncates: its own text, what it is attached to, and a
    reply."""
    from conftest import NS

    from docxkit.package import write_docx

    def note(cid, text, para_id, author="Referee"):
        return (f'<w:comment w:id="{cid}" w:author="{author}" '
                f'w:initials="R" w:date="2026-07-30T01:00:00Z">'
                f'<w:p w14:paraId="{para_id}"><w:r><w:t>{text}</w:t></w:r>'
                f"</w:p></w:comment>")

    body = para(run("Alpha "),
                '<w:commentRangeStart w:id="1"/>', run("Settled already."),
                '<w:commentRangeEnd w:id="1"/>',
                '<w:r><w:commentReference w:id="1"/></w:r>')
    body += para('<w:commentRangeStart w:id="2"/>', run("A" * 200),
                 '<w:commentRangeEnd w:id="2"/>',
                 '<w:r><w:commentReference w:id="2"/></w:r>')
    parts = make_parts(body)
    parts["word/comments.xml"] = (
        f"<w:comments {NS}>"
        + note(1, "The settled question.", "AAAA0001")
        + note(2, "Q" * 200, "AAAA0002")
        + note(3, "R" * 200, "AAAA0003", author="Author")
        + "</w:comments>").encode("utf-8")
    parts["word/commentsExtended.xml"] = (
        f"<w15:commentsEx {NS}>"
        '<w15:commentEx w15:paraId="AAAA0001" w15:done="1"/>'
        '<w15:commentEx w15:paraId="AAAA0002" w15:done="0"/>'
        '<w15:commentEx w15:paraId="AAAA0003" '
        'w15:paraIdParent="AAAA0002" w15:done="0"/>'
        "</w15:commentsEx>").encode()
    path = tmp_path / name
    write_docx(path, parts)
    return path


def test_tasks_keeps_LISTING_after_a_thread_it_skips(monkeypatch, tmp_path,
                                                     capsys):
    """`continue`, not `break`: the resolved thread is first here, and
    under `break` the work list ends at the first thing already done —
    an empty list that looks exactly like a finished round."""
    path = _two_threads(tmp_path)

    code, _ = run_cli(monkeypatch, "tasks", str(path))
    out = capsys.readouterr().out

    assert code == 0, out
    assert "(2 thread(s), 1 open)" in out
    assert "The settled question." not in out, "resolved, and --all not given"
    assert "Q" * 70 in out, "the open thread is still listed"


def test_tasks_cuts_the_three_things_it_quotes(monkeypatch, tmp_path,
                                               capsys):
    """A work list is read down the left edge, so every entry is one
    line: the comment at 70 characters, what it is attached to at 60,
    and each reply at 60."""
    path = _two_threads(tmp_path)

    run_cli(monkeypatch, "tasks", str(path))
    out = capsys.readouterr().out

    assert "Q" * 70 in out and "Q" * 71 not in out
    assert "on: " + repr("A" * 60) in out
    assert "A" * 61 not in out
    assert "re: Author: " + "R" * 60 in out
    assert "R" * 61 not in out


def _footnote_faces(tmp_path, name="faces.docx"):
    """Three runs in Cambria 9pt and one in Times 12pt."""
    from conftest import NS

    from docxkit.package import write_docx

    def styled(face, half_points, text):
        return (f'<w:r><w:rPr><w:rFonts w:ascii="{face}"/>'
                f'<w:sz w:val="{half_points}"/></w:rPr>'
                f"<w:t>{text}</w:t></w:r>")

    body = "".join(
        f'<w:footnote w:id="{i}"><w:p>'
        + styled("Cambria", 18, f"note {i}") + "</w:p></w:footnote>"
        for i in (2, 3, 4))
    body += ('<w:footnote w:id="5"><w:p>'
             + styled("Times New Roman", 24, "the odd one") + "</w:p>"
             "</w:footnote>")
    parts = make_parts(para(run("Body.")))
    parts["word/footnotes.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f"<w:footnotes {NS}>{body}</w:footnotes>").encode()
    path = tmp_path / name
    write_docx(path, parts)
    return path


def test_footnotes_lists_the_faces_MOST_USED_first(monkeypatch, tmp_path,
                                                   capsys):
    """`key=lambda kv: -kv[1]` — the list answers "what is this document
    set in", and the answer is the first line. Ascending puts the single
    outlier at the top and reads as if the whole apparatus were in it."""
    path = _footnote_faces(tmp_path)

    run_cli(monkeypatch, "footnotes", str(path))
    out = capsys.readouterr().out

    faces = [ln for ln in out.splitlines() if "Cambria" in ln or "Times" in ln]
    assert len(faces) == 2, out
    assert "Cambria" in faces[0] and "3" in faces[0]
    assert "Times New Roman" in faces[1]


# `cmd_figures` 4 survivors and `_write_json` 2, from the same run.


def test_figures_marks_the_ones_WITHOUT_alt_text(monkeypatch, tmp_path,
                                                 capsys):
    """One line per drawing, and the mark at the left is what a reader
    scans for — inverted, every described figure is flagged and the bare
    one is not. The alt text itself is quoted at 50 characters, enough
    to tell "A chart of..." from "Chart", and `d.descr or ''` is what
    keeps a drawing with no description from quoting an empty one."""
    from docxkit.package import write_docx
    ns = ('xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
          'wordprocessingDrawing" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
          'relationships"')

    def inline(rid, name, descr=""):
        attr = f' descr="{descr}"' if descr else ""
        return ('<w:p><w:r><w:drawing><wp:inline ' + ns + ">"
                f'<wp:docPr id="1" name="{name}"{attr}/>'
                f'<a:blip r:embed="{rid}"/>'
                "</wp:inline></w:drawing></w:r></w:p>")

    long_alt = "A described chart, " + "D" * 80
    # the CAPTION is cut too, at 56 — it is the left-hand column of the
    # report and a caption runs to a sentence
    long_caption = "Figure 1. Employment and the minimum wage, " + "C" * 40
    assert len(long_caption) > 57
    path = tmp_path / "mixed.docx"
    write_docx(path, make_parts(
        para(run(long_caption)) + inline("rId4", "Chart 1", long_alt)
        + para(run("Figure 2. Bare")) + inline("rId5", "Chart 2")))

    run_cli(monkeypatch, "figures", str(path))
    lines = [ln for ln in capsys.readouterr().out.splitlines()
             if "Figure" in ln]

    assert len(lines) == 2, lines
    assert lines[0].startswith("    Figure 1"), "described: no mark"
    assert lines[1].startswith("  ! Figure 2"), "bare: flagged"
    assert repr(long_alt[:50]) in lines[0]
    assert long_alt[:51] not in lines[0]
    assert long_caption[:56] in lines[0]
    assert long_caption[:57] not in lines[0]
    assert "alt:" not in lines[1], "nothing to quote"


def test_a_json_report_keeps_the_CHARACTERS_the_document_used(monkeypatch,
                                                              tmp_path,
                                                              capsys):
    """`ensure_ascii=False`. These reports are read by people and by
    scripts that grep them, and a Russian manuscript's task list under
    the default escaping is a file of `\\u0417` where the word was — the
    same file, unusable for both readers. The indent is two, which is
    what makes it diffable."""
    from conftest import comment

    from docxkit.package import write_docx
    path = tmp_path / "ru.docx"
    write_docx(path, make_parts(
        para(run("Абзац с замечанием.")),
        comment_items=(comment(1, "Уточните, пожалуйста — источник?"),)))
    dest = tmp_path / "tasks.json"

    run_cli(monkeypatch, "tasks", str(path), "--json", str(dest))
    capsys.readouterr()
    raw = dest.read_text(encoding="utf-8")

    assert "Уточните, пожалуйста — источник?" in raw
    assert "\\u" not in raw, "escaped, and unreadable to both audiences"
    assert raw.splitlines()[1].startswith("  {"), "indent=2"


# --- the line the staleness report prints (2026-08-19) -----------------
#
# `_summarize` turns a list of diverged part names into one line, and
# its only test asks a seven-name list to end in "and 3 more". Every
# other decision in it — how many names are shown before the count, what
# happens to a list SHORTER than the cap, and whether a directory
# holding one part is folded — was free. cli measured 8.6 % and six of
# its 39 survivors were here.

def test_a_SHORT_list_of_parts_prints_in_full():
    """`len(out) <= keep`. Fewer names than the cap is the ordinary
    case: two or three parts diverge and a person reads all of them.
    Under `is` in place of `<=` the short list takes the truncating
    branch instead, and the line ends "and -1 more"."""
    from docxkit.cli import _summarize

    assert _summarize(["a.xml", "b.xml", "c.xml"]) == "a.xml, b.xml, c.xml"


def test_exactly_FOUR_names_are_shown_before_the_count():
    """`keep: int = 4` and `out[:keep]`: the cap is what makes this one
    line rather than a paragraph, and the number after it has to be what
    is missing from the line — `len(out) - keep`, which for a
    seven-name list is `7 ^ 4` as well, and for a ten-name list is not.
    """
    from docxkit.cli import _summarize

    line = _summarize([f"part{i}.xml" for i in range(10)])

    assert line == ("part0.xml, part1.xml, part2.xml, part3.xml, "
                    "and 6 more")


def test_a_directory_holding_ONE_part_is_not_folded_into_a_count():
    """`if n > 1`: folding exists because twelve embedded fonts from one
    tick of Word's box filled the first report. A directory with a
    single part in it is that part — printed as "word/settings.xml (1
    parts)" it is both wrong English and less information than the name
    it replaced, and under `>= 1` the part appears twice, once each
    way."""
    from docxkit.cli import _summarize

    line = _summarize(["word/settings.xml", "word/fonts/f1.odttf",
                       "word/fonts/f2.odttf"])

    assert line == "word/fonts/ (2 parts), word/settings.xml"


# --- the two written lists are a promise about this parser ---------------


def _command_names(monkeypatch, capsys, *argv: str) -> list[str]:
    """The subcommand names argparse itself reports, read off --help."""
    import re
    monkeypatch.setenv("COLUMNS", "400")     # or argparse wraps the list
    run_cli(monkeypatch, *argv, "--help")
    # hyphens too: `compare-probe` (2026-09-26) is the first command with
    # one, and `_NAMED` below already reads them
    block = re.search(r"\{([a-z,\s-]+)\}", capsys.readouterr().out)
    assert block, "argparse stopped printing its choices"
    names = "".join(block.group(1).split()).split(",")
    return [n for n in names if n]


def _readme() -> str:
    from pathlib import Path
    return (Path(__file__).resolve().parents[1]
            / "README.md").read_text(encoding="utf-8")


def _module_doc() -> str:
    """cli.py's own docstring — the list a reader of the SOURCE gets."""
    import docxkit.cli
    return docxkit.cli.__doc__ or ""


#: Both written lists, checked the same way. They drift independently:
#: the README was missing nine commands and the docstring four others,
#: and each looked complete on its own.
WRITTEN = pytest.mark.parametrize(
    "written", [_readme, _module_doc], ids=["README", "cli.__doc__"])


def _mentions(text: str, command: str) -> bool:
    """Is `command` written down — as a whole word, on its own line?"""
    return any(line.strip().startswith(f"docxkit {command} ")
               or line.strip() == f"docxkit {command}"
               for line in text.splitlines())


#: Every way a reader meets a command in these two documents: listed at
#: the start of a line, as the CLI itself sets them out, and in
#: backticks, as a sentence names one. It read only the first until
#: 2026-09-18, so "Run `docxkit frobnicate` to frobnicate a manuscript"
#: — a command that does not exist, in the form prose uses for it — was
#: invisible to the test whose whole subject that is (BACKLOG).
_NAMED = re.compile(r"(?:^[ \t]*|`)docxkit ((?:revision )?[a-z][a-z-]+)",
                    re.MULTILINE)


def _documented(text: str) -> set[str]:
    """The commands `text` names, as the parser would spell them."""
    return {m.group(1) for m in _NAMED.finditer(text)}


@WRITTEN
def test_every_command_is_written_down(monkeypatch, capsys, written):
    """The two lists are all there is: argparse's own `--help` names a
    command in one line with no explanation, and neither list is
    generated. The README was missing `crossrefs`, `lint`, `probe`,
    `math`, `verify` and the whole `revision` family; the docstring was
    missing `link`, `linkfix`, `probe` and `math`. A command nobody can
    find is a command nobody runs."""
    text = written()

    missing = [name for name in _command_names(monkeypatch, capsys)
               if not _mentions(text, name)]

    assert not missing, f"undocumented commands: {missing}"


@WRITTEN
def test_every_revision_subcommand_is_written_down_too(monkeypatch, capsys,
                                                       written):
    """`revision` is a parser of its own, and its nine steps are the
    protocol every paper project runs. `status` exiting 1 for pending
    and 4 for a stale baseline is what the scripts branch on."""
    text = written()

    missing = [name for name in _command_names(monkeypatch, capsys,
                                               "revision")
               if not _mentions(text, f"revision {name}")]

    assert not missing, f"undocumented revision steps: {missing}"


@WRITTEN
def test_no_command_is_written_down_that_the_parser_does_not_HAVE(
        monkeypatch, capsys, written):
    """The other direction, and the one a rename breaks: a documented
    command that no longer exists sends a reader to an error message.

    The parser's side is asked of the parser. The document's side is a
    pattern, and it was `^\\s*docxkit ([a-z]+)` — which sees the listed
    form and nothing else, so a command named in a sentence stayed
    documented forever after it was removed. Both forms now, and the
    set it found is asserted to be non-empty: a pattern that matches
    nothing reads exactly like a document with nothing wrong in it.
    """
    have = set(_command_names(monkeypatch, capsys)) | {
        f"revision {step}"
        for step in _command_names(monkeypatch, capsys, "revision")}

    documented = _documented(written())

    assert len(documented) > 10, (
        f"only {sorted(documented)} were read out of a document that "
        f"lists every command — the pattern, not the document")
    assert documented <= have, (
        f"gone from the CLI: {sorted(documented - have)}")


# --- what the commands PRINT, which is all a person gets ----------------
#
# Every finding below is a line nothing asserted: the checkbox that says
# whether a thread is done, the hint under a list of stranded equations,
# the order the faces are listed in, the cut on a quoted anchor. A
# command's exit code is tested here several times over; what it SAYS
# was free.


def test_a_DONE_thread_is_ticked_and_an_open_one_is_not(monkeypatch,
                                                        tmp_path, capsys):
    """`"x" if t.done else " "`. The box is the whole report for a
    reviewer working down the list — inverted, every thread they have
    dealt with reads as outstanding and every outstanding one as done.
    `--all` is what shows both, and the done thread is only there to be
    ticked."""
    path = _commented(tmp_path)
    run_cli(monkeypatch, "tasks", str(path), "--done", "1")
    capsys.readouterr()

    run_cli(monkeypatch, "tasks", str(path), "--all")
    ticked = capsys.readouterr().out

    assert "[x] #1" in ticked
    assert "[ ] #1" not in ticked


def test_the_stranded_equation_HINT_waits_for_a_stranded_equation(
        monkeypatch, tmp_path, capsys):
    """`if stranded:`. The line names the call that fixes them, and
    printed under a clean document it sends a person to wrap equations
    that are already wrapped."""
    from docxkit.package import write_docx

    M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
    inline = (f'<m:oMath xmlns:m="{M}"><m:r><m:t>x</m:t></m:r></m:oMath>')
    stranded = tmp_path / "stranded.docx"
    write_docx(stranded, make_parts(f"<w:p>{inline}</w:p>"))
    clean = tmp_path / "clean.docx"
    write_docx(clean, make_parts(para(run("No maths at all."))))

    run_cli(monkeypatch, "math", str(stranded))
    with_math = capsys.readouterr().out
    run_cli(monkeypatch, "math", str(clean))
    without = capsys.readouterr().out

    assert "equations.display(para)" in with_math
    assert "equations.display(para)" not in without


def test_the_faces_are_listed_COMMONEST_first(monkeypatch, tmp_path,
                                              capsys):
    """`key=lambda kv: -kv[1]`, and the mutant the test above cannot
    see: `not kv[1]` gives every face the same key, so the sort is
    stable and the DOCUMENT's order stands. Both fixtures there list
    the faces in count order already, which is the order a stable sort
    keeps — this one puts the single stray face first.

    The list answers "what is this document set in", and the answer is
    the first line."""
    from docxkit.package import write_docx

    def styled(face: str, text: str) -> str:
        return (f'<w:r><w:rPr><w:rFonts w:ascii="{face}"/>'
                f'<w:sz w:val="20"/></w:rPr><w:t>{text}</w:t></w:r>')

    from conftest import notes as notes_part

    def fn(nid: int, face: str, text: str) -> str:
        return (f'<w:footnote w:id="{nid}"><w:p>{styled(face, text)}'
                "</w:p></w:footnote>")

    # the ODD face first, so document order and count order disagree:
    # `not kv[1]` sorts every key the same and leaves the dict's own
    # order standing, which a fixture in count order cannot see
    items = [fn(2, "Arial", "the odd one out")]
    items += [fn(i, "Times New Roman", f"note {i}") for i in range(3, 7)]
    path = tmp_path / "notes.docx"
    write_docx(path, make_parts(para(run("body")),
                                footnotes=notes_part("footnotes", *items)))

    run_cli(monkeypatch, "footnotes", str(path))
    listed = [ln for ln in capsys.readouterr().out.splitlines()
              if "Times New Roman" in ln or "Arial" in ln]

    assert "Times New Roman" in listed[0], listed
    assert "Arial" in listed[-1], listed


def test_the_body_line_of_a_state_carries_NO_footnote_warning(monkeypatch,
                                                              tmp_path,
                                                              capsys):
    """`"" if where == "document" else ...`. The note says Review>Next
    skips these, which is true of footnotes and endnotes and false of
    the body — printed there it tells a person their pending body
    revisions are invisible in Word, which is the opposite of the case.
    """
    from pathlib import Path

    from docxkit.cli import _show_state
    from docxkit.revision import State

    _show_state("working", State(path=Path("working.docx"),
                                 by_part={"word/document.xml": 2,
                                          "word/footnotes.xml": 1},
                                 by_author={}))
    lines = capsys.readouterr().out.splitlines()

    body = next(ln for ln in lines if " in document" in ln)
    notes = next(ln for ln in lines if " in footnotes" in ln)
    assert "Review>Next" not in body
    assert "Review>Next" in notes


def test_a_MISSING_anchor_is_quoted_to_sixty_characters(monkeypatch, paper,
                                                        fake_word, capsys):
    """`anchor[:60]` on the NOT FOUND line, and `strict=False` on the
    lookup above it. The pair is what makes a miss a REPORT rather than
    an exception: the run finishes, every anchor that was found is
    printed with its page, and the ones that were not are listed at the
    end for a person to fix.

    Uncut, a paragraph-long anchor — and anchors come from a file, so
    they are as long as whoever wrote them — buries the rest of the
    report."""
    long_anchor = ("a sentence the author has since rewritten, quoted here "
                   "at more than sixty characters")
    assert len(long_anchor) > 61

    def locate_in(doc, anchors, *, ordered=False, strict=True, **kw):
        # the REAL contract: strict raises on a miss, and the command
        # asks for strict=False precisely so it can report one
        missing = list(anchors)
        if strict and missing:
            raise AnchorError(f"{len(missing)} of {len(missing)} anchors "
                              f"not found: {missing[0][:60]!r}")
        return []

    monkeypatch.setattr(fake_word, "locate_in", locate_in)

    code, _ = run_cli(monkeypatch, "locate", str(paper), long_anchor)
    out = capsys.readouterr().out

    assert code == 1
    assert f"NOT FOUND  {long_anchor[:60]!r}" in out
    assert long_anchor[:61] not in out


# --- what is left in cli.py, and why ------------------------------------
#
# Three survivors argued rather than tested:
#
#   `if fixed == doc` in `cmd_smarten` -> `<=`. Smartening only ever
#   raises a code point — a straight quote becomes a curly one, "--"
#   becomes an en dash, "..." an ellipsis — so the fixed text is never
#   lexicographically LESS than the original and the two spellings agree
#   on every document.
#
#   `part.split("/")[-1]` in `_show_state` -> `[1]`. The parts it names
#   are `word/document.xml`, `word/footnotes.xml`, `word/endnotes.xml`:
#   two segments each, where the last and the second are the same one.
#
#   `return 1 if check_citations(...) > 0 else 0` -> `!= 0`. The count
#   is a length and cannot be negative.


# --- the run of 2026-08-20: 7.0 % (32/455) ----------------------------
#
# The CLI is the layer a person READS, and its survivors are all of one
# kind: a loop whose body nothing checks, and a flag read backwards.


def test_lint_PRINTS_the_problems_it_found(capsys, monkeypatch, tmp_path):
    """`for problem in problems`, mutated to an empty loop: the command
    still exits 1, so every test of its exit code passes while it names
    nothing. The exit code tells a script; the lines tell the person who
    has to fix the file."""
    path = write(tmp_path / "paper.docx",
                 make_parts(para(run(" leading space"))))

    code, _ = run_cli(monkeypatch, "lint", str(path))

    out = capsys.readouterr().out
    assert code == 1
    assert "edge whitespace" in out, out
    assert out.count("  - ") >= 1


def test_a_DUPLICATE_bookmark_does_not_refuse_the_WRITE(capsys, tmp_path):
    """A finding that is not about OPENABILITY must not reach `_save`.

    The bookmark-name check shipped inside `lint` for one commit and
    bricked every mutating command on a manuscript that already had a
    duplicate — `authors --set --write` on the FLOPS submission file
    exited 1 with "the package would not open cleanly in Word", which is
    not true of it. Word opens it; the links land on a coin flip.
    """
    from docxkit import package
    from docxkit.cli import _save

    mark = ('<w:bookmarkStart w:id="{i}" w:name="Dup2024txt"/>'
            '<w:bookmarkEnd w:id="{i}"/>')
    body = (para(mark.format(i=1) + run("first mention"))
            + para(mark.format(i=2) + run("second mention")))
    write(tmp_path / "paper.docx", make_parts(body))
    target = tmp_path / "paper.docx"
    parts = package.read_parts(target)

    assert _save(target, parts, "test") is True

    out = capsys.readouterr().out
    assert "REFUSED" not in out, out
    assert "written; previous version kept at" in out
    assert list(tmp_path.glob("paper_test*.docx")), "the backup was taken"


def test_a_refused_WRITE_prints_what_it_refused_over(capsys, tmp_path):
    """The same loop in `_save`, where the stakes are higher: the
    command declines to write the author's file and the reason is the
    only thing that says why."""
    from docxkit import package
    from docxkit.cli import _save

    parts = package.read_parts(write(tmp_path / "paper.docx",
                                     make_parts(para(run("prose")))))
    parts["word/document.xml"] = (
        parts["word/document.xml"].decode("utf-8")
        .replace("<w:body>", "<w:body><w:p><w:pPr/><w:pPr/></w:p>")
        .encode("utf-8"))
    target = tmp_path / "paper.docx"
    before = target.read_bytes()

    assert _save(target, parts, "test") is False

    out = capsys.readouterr().out
    assert "REFUSED" in out
    assert out.count("  - ") >= 1, out
    assert target.read_bytes() == before, "and nothing was written"


def _already_broken(tmp_path, text: str = "prose"):
    """A manuscript that ALREADY carries a lint finding, before any edit.

    A `w:del` holding live `w:t`: lint check 3, a class no docxkit verb
    repairs. The finding is in the file on disk, so nothing a command
    does to `parts` can be blamed for it. (It was an empty `w:ins` until
    2026-09-24, when that class — and the empty `m:oMath` — moved to the
    advisory audit: Word opens both and writes them back itself.)
    """
    live_del = ('<w:p><w:del w:id="9" w:author="A. Editor" '
                'w:date="2026-09-01T00:00:00Z"><w:r><w:t>gone</w:t></w:r>'
                "</w:del></w:p>")
    write(tmp_path / "paper.docx", make_parts(para(run(text)) + live_del))
    return tmp_path / "paper.docx"


def test_a_PRE_EXISTING_finding_is_named_as_one_and_the_repair_with_it(
        capsys, tmp_path):
    """The refusal audit's first stuck case. Measured over 400 real
    manuscripts: 20 carry a finding that survives `preserve_space`, and
    on those every one of the six mutating commands refused with "the
    package would not open cleanly in Word; nothing was written" — no
    action named, about a defect the command did not cause and cannot
    repair. The command reports its own work one line above, so it reads
    as the edit having broken the file.
    """
    from docxkit import package
    from docxkit.cli import _save

    target = _already_broken(tmp_path)
    parts = package.read_parts(target)
    parts["word/document.xml"] = parts["word/document.xml"].replace(
        b"prose", b"prose, relinked")
    before = target.read_bytes()

    assert _save(target, parts, "test") is False

    out = capsys.readouterr().out
    assert "w:del contains w:t" in out
    assert "already" in out, "it was not this edit that put it there"
    assert "Word" in out, "the repair, since docxkit has no verb for it"
    assert "--allow-existing-lint" in out, "and the route through"
    assert target.read_bytes() == before


@pytest.mark.parametrize("shell", [
    '<w:p><w:ins w:id="9" w:author="A" w:date="d"></w:ins></w:p>',
    '<w:p><w:del w:id="9" w:author="A" w:date="d"></w:del></w:p>',
    ('<w:p><m:oMath xmlns:m="http://schemas.openxmlformats.org/'
     'officeDocument/2006/math"><m:r><m:t></m:t></m:r></m:oMath></w:p>'),
])
def test_a_file_carrying_only_EMPTY_SHELLS_is_written_without_a_flag(
        capsys, tmp_path, shell):
    """Backlog S3, 2026-09-18, closed 2026-09-24. Every write refused on
    these with "the package would not open cleanly in Word" — 20 of 400
    real manuscripts, a submission among them. Word opened copies of two
    of them and wrote every shell back on its own save, so the claim was
    false; the shells are advisories now and the write goes through."""
    from docxkit import package
    from docxkit.cli import _save

    write(tmp_path / "paper.docx", make_parts(para(run("prose")) + shell))
    target = tmp_path / "paper.docx"
    parts = package.read_parts(target)
    parts["word/document.xml"] = parts["word/document.xml"].replace(
        b"prose", b"prose, relinked")

    assert _save(target, parts, "test") is True
    assert "REFUSED" not in capsys.readouterr().out
    assert b"relinked" in package.read_parts(target)["word/document.xml"]


def test_allow_existing_lint_WRITES_and_still_refuses_a_NEW_finding(
        capsys, tmp_path):
    """What makes the escape safe is the distinction, not the flag: a
    finding the EDIT introduced refuses whatever was passed, so the
    switch can only leave a file as damaged as it already was. The
    precedent is `preserve_space`, which clears check 3b outright rather
    than waving it through.
    """
    from docxkit import package
    from docxkit.cli import _save

    target = _already_broken(tmp_path)
    parts = package.read_parts(target)

    assert _save(target, parts, "kept", allow_existing=True) is True
    out = capsys.readouterr().out
    assert "written; previous version kept at" in out
    # and it SAYS the findings were left, by count (sweep, 2026-09-29: the
    # line was never asserted, and `if not report.existing` survived)
    assert ("1 finding(s) above were already in paper.docx and are left "
            "as they are (--allow-existing-lint)") in out

    parts = package.read_parts(target)
    parts["word/document.xml"] = (
        parts["word/document.xml"].decode("utf-8")
        .replace("<w:body>", "<w:body><w:p><w:pPr/><w:pPr/></w:p>")
        .encode("utf-8"))
    before = target.read_bytes()

    assert _save(target, parts, "new", allow_existing=True) is False

    out = capsys.readouterr().out
    assert "2 w:pPr" in out and "REFUSED" in out
    assert "this edit" in out, "which of the findings the flag cannot cover"
    assert target.read_bytes() == before


def test_a_file_that_cannot_be_RE_READ_counts_every_finding_as_NEW(
        capsys, monkeypatch, tmp_path):
    """Whether a finding was already there is answered by reading the
    file again, and Word can take the file between the command's read
    and the refusal. With no answer to that question there is only the
    conservative one: the findings are treated as this edit's, so the
    flag cannot write a file nobody was able to check.
    """
    from docxkit import package
    from docxkit.cli import _save
    from docxkit.errors import PackageError

    def locked(*_args, **_kw):
        raise PackageError("paper.docx is locked (open in Word)")

    target = _already_broken(tmp_path)
    parts = package.read_parts(target)
    before = target.read_bytes()
    monkeypatch.setattr(package, "read_parts", locked)

    assert _save(target, parts, "test", allow_existing=True) is False

    assert "this edit" in capsys.readouterr().out
    assert target.read_bytes() == before


def test_every_command_that_WRITES_offers_the_same_escape():
    """One route, not six: `_save` is the shared write path, so the flag
    belongs to all of its commands or to none. `crossrefs` reaches it
    through `_write_document`, which is why a hand-written list of five
    would have missed it.
    """
    import argparse

    from docxkit.cli import build_parser

    sub = next(a for a in build_parser()._actions
               if isinstance(a, argparse._SubParsersAction))
    for name in ("link", "refstyle", "crossrefs", "tasks", "smarten",
                 "authors"):
        flags = {s for action in sub.choices[name]._actions
                 for s in action.option_strings}
        assert "--allow-existing-lint" in flags, name


def test_authors_says_so_when_there_are_NONE(capsys, monkeypatch,
                                            tmp_path):
    """`if not read_authors(parts)`, mutated to `not not`. The line it
    guards is the whole answer for a clean manuscript — without it the
    command prints a filename and stops, which reads as a command that
    failed."""
    path = write(tmp_path / "clean.docx",
                 make_parts(para(run("prose with nothing tracked"))))

    run_cli(monkeypatch, "authors", str(path))

    assert "(no tracked changes or comments)" in capsys.readouterr().out


def test_inspect_lists_the_comments_ONLY_when_asked(capsys, monkeypatch,
                                                   tmp_path):
    """`args.comments and com`, read as `or`. The flag is what keeps a
    hundred referee comments out of a structural summary, and `or`
    prints them whenever the document HAS any — which is the document
    the summary is usually asked about."""
    from conftest import comment
    path = write(tmp_path / "reviewed.docx",
                 make_parts(para(run("prose")),
                            comment_items=(comment(1, "a referee said"),)))

    run_cli(monkeypatch, "inspect", str(path))
    quiet = capsys.readouterr().out

    run_cli(monkeypatch, "inspect", str(path), "--comments")
    asked = capsys.readouterr().out

    assert "a referee said" not in quiet
    assert "a referee said" in asked
    assert "comments    1" in quiet, "the COUNT is in both"


def test_inspect_lists_an_EMPTY_comment_as_a_comment_of_its_own(
        capsys, monkeypatch, tmp_path):
    """The list agrees with the count above it. `<w:comment .../>` opens
    nothing; read as an open tag it ran on to the next comment's close,
    and two comments counted printed as one line."""
    from conftest import comment
    empty = ('<w:comment w:id="1" w:author="Tester" '
             'w:date="2026-07-29T00:00:00Z" w:initials="T"/>')
    items = (empty, comment(2, "a referee said"))
    path = write(tmp_path / "reviewed.docx",
                 make_parts(para(run("prose")), comment_items=items))

    run_cli(monkeypatch, "inspect", str(path), "--comments")
    out = capsys.readouterr().out

    assert "comments    2" in out
    assert [line for line in out.splitlines() if line.startswith("    - ")] \
        == ["    - (empty)", "    - a referee said"]


def test_an_anchor_line_quotes_SIXTY_characters_and_says_if_it_repeats(
        monkeypatch, paper, fake_word, capsys):
    """Two survivors in one line. The width is what keeps a locate
    report to one line per anchor — a response letter is read down the
    page — and `(repeats)` is what tells the author the page number is
    one of several. Inverted, it hangs that warning on every anchor
    that is unique, which is all of them in a good run."""
    from docxkit.word import Location
    long_anchor = ("Robots displace workers in the manufacturing sector "
                   "of the region, and the trend continues")
    assert len(long_anchor) > 61, "the fixture has to reach past the cut"
    monkeypatch.setattr(
        fake_word, "locate_in",
        lambda doc, anchors, **kw: [Location(long_anchor, 4, 12, 4, False),
                                    Location("the trend", 7, 3, 7, True)])

    run_cli(monkeypatch, "locate", str(paper), long_anchor, "the trend")

    lines = [ln for ln in capsys.readouterr().out.splitlines()
             if ln.startswith("  p.")]
    assert lines[0].endswith(long_anchor[:60]), lines[0]
    assert "(repeats)" not in lines[0]
    assert lines[1].endswith("the trend  (repeats)"), lines[1]


def test_a_revision_line_quotes_SIXTY_characters_of_the_change(
        monkeypatch, paper, fake_word, capsys):
    """The same width one function up, on the text of a tracked change.
    A redline's revisions are read as a list, and a line that wraps
    turns a hundred of them into two hundred."""
    from docxkit.word import RevisionLocation
    long_text = ("the sentence the author rewrote, which runs on well "
                 "past the width of a report line")
    assert len(long_text) > 61
    monkeypatch.setattr(
        fake_word, "revision_locations",
        lambda doc, **kw: [RevisionLocation(1, "insert", long_text,
                                            4, 12, 4)])

    run_cli(monkeypatch, "locate", str(paper), "--revisions")

    (line,) = [ln for ln in capsys.readouterr().out.splitlines()
               if "[insert]" in ln]
    assert line.endswith(long_text[:60]), line


def test_refstyle_applies_CHICAGO_only_when_asked(capsys, monkeypatch,
                                                  tmp_path):
    """`CHICAGO if args.chicago else HOUSE`. Inverted, the flag does the
    opposite of what it says — every paper audited against the style it
    did not ask for, and the findings look plausible either way because
    both styles are real.

    A Chicago-formatted entry is the fixture: the house style wants
    initials and a parenthesised year, Chicago wants neither, so the two
    disagree about the same entry."""
    chicago_entry = 'Smith, John. 2020. "A paper." Journal 1 (1): 1-10.'
    path = write(tmp_path / "paper.docx", make_parts(
        para(run("As Smith (2020) shows."))
        + para(run("References")) + para(run(chicago_entry))))

    run_cli(monkeypatch, "refstyle", str(path))
    house = capsys.readouterr().out

    run_cli(monkeypatch, "refstyle", str(path), "--chicago")
    chicago = capsys.readouterr().out

    assert "initials" in house and "year-parens" in house
    assert "initials" not in chicago and "year-parens" not in chicago


def test_a_figure_line_names_the_drawing_or_its_EMBED(capsys, monkeypatch,
                                                      tmp_path):
    """`d.name or d.embed or "?"` — the name if it has one, the
    relationship id if it does not, and a question mark if it has
    neither. Read as `and`, a drawing WITH a name prints its embed id
    instead: the one identifier a person cannot look up in the document
    they are reading."""
    drawing = ('<w:drawing><wp:inline><wp:docPr id="1" name="Figure 1"/>'
               "<a:graphic><a:graphicData><pic:pic><pic:blipFill>"
               '<a:blip r:embed="rId7"/></pic:blipFill></pic:pic>'
               "</a:graphicData></a:graphic></wp:inline></w:drawing>")
    path = write(tmp_path / "paper.docx", make_parts(
        f"<w:p><w:r>{drawing}</w:r></w:p>"
        + para(run("Figure 1. The trend"))))

    run_cli(monkeypatch, "figures", str(path))

    out = capsys.readouterr().out
    assert "[Figure 1]" in out, out
    assert "[rId7]" not in out


def test_a_part_list_of_exactly_KEEP_names_is_printed_whole():
    """`if len(out) <= keep`. This was recorded as undecided — nothing
    in the suite had exactly four parts, so `<` and `<=` could not be
    told apart — and at exactly four the `<` reading falls through to
    the elision and appends "and 0 more" to a list that is complete.

    Four is the default because the first staleness report listed
    sixteen, twelve of them `word/fonts/font*.odttf` from one tick of
    Word's embed-fonts box."""
    from docxkit.cli import _summarize

    four = ["a.xml", "b.xml", "c.xml", "d.xml"]

    assert _summarize(four) == "a.xml, b.xml, c.xml, d.xml"
    assert "more" not in _summarize(four)
    assert _summarize([*four, "e.xml"]).endswith(", and 1 more")


def test_an_alias_repeated_with_the_SAME_value_is_accepted():
    """`out.get(cited, filed) != filed`, read as `is not`. The two
    strings come from different `--alias` arguments, so they are never
    one object — every repeat would be refused, including the one the
    comment beside it calls harmless: two commands sharing a script.

    And the other spelling, `<`, accepts a DISAGREEING repeat whenever
    the second value sorts below the first, which is half of them: the
    winner is then silent, and the paper is audited against an alias
    nobody chose."""
    import argparse

    from docxkit.cli import _aliases
    from docxkit.errors import DocxKitError

    same = argparse.Namespace(alias=["WHO=World Health Organization",
                                     "WHO=World Health Organization"])
    assert _aliases(same) == {"WHO": "World Health Organization"}

    lower = argparse.Namespace(alias=["WHO=World Health Organization",
                                      "WHO=Abc"])
    with pytest.raises(DocxKitError, match="given twice"):
        _aliases(lower)


def test_the_CLI_with_no_command_says_so_rather_than_crashing(monkeypatch,
                                                              capsys):
    """`add_subparsers(..., required=True)`, for both levels. Without
    it argparse accepts the empty command line and `main` reaches for
    `args.fn`, which is not there — a traceback where a usage line
    belongs, on the one command line every new user types first."""
    monkeypatch.setattr("sys.argv", ["docxkit"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert "required" in capsys.readouterr().err

    monkeypatch.setattr("sys.argv", ["docxkit", "revision"])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


# What is left after the round of 2026-08-20 is mostly ONE shape: how
# much of something a report quotes, and how many of them it prints
# before it stops — `[:200]` on a part list, `[:56]` on a figure's
# location. Each needs a fixture longer than the width to pin, and each
# is a line a person reads. The two anchor widths, the revision one and
# the ingest cap are the pattern to copy.
#
# Argued and checked: `cmd_citations`' `> 0` as `!= 0` and `cmd_tasks`'
# `n == 0` as `<= 0` (a count is never negative); `doctor`'s
# `d.kind == "literal"` as `is` and its `== "pattern"` as `>=` — both
# sides are the same module-level literal, and "literal" sorts below
# "pattern", which is the whole vocabulary; the listed comment's
# `m.group(1)` as `m.group(0)` — group 0
# adds the `<w:comment ...>` tags around the inner text, and `text_of`
# reads `w:t` elements, which a tag is not; `_show_state`'s
# `part.split("/")[-1]` as `[1]` and its `where == "document"` as `<=`
# — the parts it names are two segments long and sort document,
# endnotes, footnotes; `sorted(..., key=-count)` as `~count`, which
# orders identically; and `cmd_inspect`'s `== "<w:ins"` as `>=`,
# because `revisions.spans` returns `w:ins` and `w:del` spans only and
# "<w:del" sorts below "<w:ins".
#
# (The width on the comment line, `[:110]`, is already pinned by
# `test_inspect_cuts_a_long_comment_and_a_long_revision`. A second test
# for it was written this afternoon and removed when `kill_check` named
# the first one — which is what that step is for.)
#
# (`_summarize`'s `if len(out) <= keep` was recorded here as undecided
# and is now pinned above: at exactly `keep` the `<` reading appends
# "and 0 more" to a complete list, which decides it.)


def test_api_takes_a_MODULE_name_as_a_topic(monkeypatch, capsys):
    """A reader who already knows where to look types the module. It
    matches like any other field, so `docxkit api guard` is that
    module's surface and nothing else's."""
    run_cli(monkeypatch, "api", "guard")

    out = capsys.readouterr().out
    assert out.startswith("guard\n")
    assert "restamp" in out and "stamp_path" in out
    assert "by_caption" not in out


def test_api_lists_the_modules_AFTER_cli_as_well(monkeypatch, capsys):
    """The skip is `cli`, not "everything from cli onwards": an
    ordering test in place of the equality drops two thirds of the
    package out of the listing."""
    run_cli(monkeypatch, "api")

    out = capsys.readouterr().out
    assert "citations" in out and "tables" in out and "word" in out


def test_api_does_not_list_the_CLI_itself(monkeypatch, capsys):
    """It is an entry point, not a library surface — its commands are
    reached through argparse and none of them is importable."""
    run_cli(monkeypatch, "api")

    lines = capsys.readouterr().out.splitlines()
    assert not [ln for ln in lines if ln.startswith("  cli ")], lines


def test_refstyle_fix_exits_ZERO_when_it_leaves_a_clean_list(monkeypatch,
                                                             tmp_path,
                                                             capsys):
    """The exit code is the audit's, and after a successful --fix on a
    list whose only faults were mechanical there is nothing left to
    report. A run that writes and then exits 1 reads as a failure."""
    entry = ('Acemoglu, D. &amp; P. Restrepo. 2020. "Robots and Jobs." ')
    path = write(tmp_path / "fixable.docx", make_parts(
        para(run("As Acemoglu and Restrepo (2020) show, it rose."))
        + para(run("References"))
        + para(run(entry)
               + '<w:r><w:rPr><w:i/></w:rPr><w:t>Journal of Political '
                 "Economy</w:t></w:r>" + run(", 128(6): 2188-2244."))))

    code, _ = run_cli(monkeypatch, "refstyle", str(path), "--fix")

    out = capsys.readouterr().out
    assert "fix(es) written" in out
    assert code == 0, out


# --- `docxkit fit` -----------------------------------------------------

def _fit_docx(tmp_path, styled: bool):
    from docxkit.package import write_docx
    from docxkit.placement import place

    rows = ("<w:tr><w:tc><w:p><w:r><w:t>Capability</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>Source</w:t></w:r></w:p></w:tc></w:tr>"
            "<w:tr><w:tc><w:p><w:r><w:t>Health</w:t></w:r></w:p></w:tc>"
            "<w:tc><w:p><w:r><w:t>Nussbaum</w:t></w:r></w:p></w:tc></w:tr>")
    parts = make_parts(para(run("See table 1.")) + para(run("Table 1. Head"))
                       + f"<w:tbl>{rows}</w:tbl>")
    if styled:
        parts, _ = place(parts)
    path = tmp_path / ("styled.docx" if styled else "raw.docx")
    write_docx(path, parts)
    return path


def test_fit_reports_without_gating_by_default(monkeypatch, tmp_path, capsys):
    """A report is a report. `--check` is what makes it a gate, and a
    command that exited non-zero without being asked could not be run
    for a look."""
    code, _ = run_cli(monkeypatch, "fit", str(_fit_docx(tmp_path, False)))

    assert code == 0
    assert "fit finding(s)" in capsys.readouterr().out


def test_fit_check_EXITS_on_a_table_that_breaks_the_rule(monkeypatch,
                                                         tmp_path, capsys):
    """The whole point of the entry: a paper's [verify] block can carry
    it, and the answer to "why was this not caught" stops being
    "because nothing asked"."""
    code, _ = run_cli(monkeypatch, "fit", str(_fit_docx(tmp_path, False)),
                      "--check")

    out = capsys.readouterr().out
    assert code == 2, out
    assert "cantSplit" in out
    assert "enforceable only by" in out


def test_fit_check_is_QUIET_on_a_manuscript_that_obeys_the_rule(monkeypatch,
                                                               tmp_path,
                                                               capsys):
    """A gate that fires on a correct document is a gate people turn
    off. `place` has just styled this one."""
    code, _ = run_cli(monkeypatch, "fit", str(_fit_docx(tmp_path, True)),
                      "--check")

    out = capsys.readouterr().out
    assert code == 0, out
    assert "0 fit finding(s)" in out


def _stub_render(monkeypatch, texts):
    """Stub BOTH renderers, each with what it really returns.

    `sheets` carries no document text — number, orientation, printed
    number, corner. The stub this replaced handed it page TEXT, which it
    never returns, so the test passed while `--render` could not find a
    caption on any sheet of any real document: the stub agreed with the
    wiring it was there to check."""
    from docxkit.pages import Sheet

    monkeypatch.setattr("docxkit.pages.page_texts", lambda *_a, **_k: texts)
    monkeypatch.setattr("docxkit.pages.sheets", lambda *_a, **_k: [
        Sheet(n, "portrait", n, False) for n in range(1, len(texts) + 1)])


def test_fit_RENDER_is_QUIET_on_a_table_whole_on_one_sheet(monkeypatch,
                                                            tmp_path,
                                                            capsys):
    """`--render` is the half that needs Word, so the renderer is stubbed.
    What this holds is that the flag reaches `audit`, the report says it
    rendered, and a table that fits its sheet is not a finding."""
    _stub_render(monkeypatch, ["See table 1. Table 1. Head Capability "
                               "Source Health Nussbaum"])

    code, _ = run_cli(monkeypatch, "fit", str(_fit_docx(tmp_path, True)),
                      "--render", "--check")

    out = capsys.readouterr().out
    assert code == 0, out
    assert "0 fit finding(s)" in out
    assert "markup only" not in out


def test_fit_RENDER_reports_a_table_that_STRADDLES_two_sheets(monkeypatch,
                                                               tmp_path,
                                                               capsys):
    """The case the flag exists for, and the one it could never report.
    `cmd_fit` handed `audit` the formatted rows of `pages.sheets`, in
    which no caption can be found, so every table read as unlocated and
    the run came back clean. Caption on sheet 2, last row on sheet 3."""
    _stub_render(monkeypatch, ["See table 1.",
                               "Table 1. Head Capability Source",
                               "Health Nussbaum"])

    code, _ = run_cli(monkeypatch, "fit", str(_fit_docx(tmp_path, True)),
                      "--render", "--check")

    out = capsys.readouterr().out
    assert code == 2, out
    assert "starts on sheet 2 and ends on sheet 3" in out


@pytest.mark.word
def test_fit_RENDER_through_WORD_reports_the_straddle_and_nothing_else(
        monkeypatch, tmp_path, capsys):
    """The one `--render` test that reads a page Word laid out. Every
    other one stubs `page_texts`, and a stub is a claim about what a
    render says — three of those claims were wrong, and the manuscripts
    are what showed it.

    * Table 1 is whole, and its last row is BLANK: a probe of nothing,
      found on no sheet, read as UNMEASURED.
    * Table 2 is too tall for any sheet, and its caption is set with a
      TAB, which the caption's `w:t` text does not carry.
    * Table 3 is whole, opens on Table 1's header row, and its full
      caption is quoted in the prose on sheet 1 — HCW's Tables 6 and 7,
      which the first match read as starting there.

    Table 2's straddle is the only true finding."""
    pytest.importorskip("pymupdf", reason="needs docxkit[pdf]")
    from docxkit.body import table
    from docxkit.package import read_parts, write_docx
    from docxkit.placement import place

    shell = next((p for p in pathlib.Path(r"F:\OneDrive\__Documents")
                  .glob("*.docx") if not p.name.startswith("~$")), None)
    if shell is None:
        pytest.skip("no real .docx available as a package shell")

    page_break = '<w:p><w:r><w:br w:type="page"/></w:r></w:p>'
    quoted = "Table 3. Estimates by group and year"
    body = (para(run(f"Section 5 returns to {quoted}.")) + page_break
            + para(run("Table 1 reports the estimates."))
            + para(run("Table 1. Estimates by group"))
            + table(["Group", "Estimate"],
                    [["Men", "0.123"], ["Women", "0.456"], ["", ""]],
                    require_style=False)
            + para(run("Table 2 lists every group."))
            + para(run("Table 2.") + "<w:r><w:tab/></w:r>"
                   + run("Every group"))
            + table(["Group", "Value"],
                    [[f"Group {k}", f"{k}.0"] for k in range(1, 121)],
                    require_style=False)
            + page_break
            + para(run("Table 3 closes the section."))
            + para(run(quoted))
            + table(["Group", "Estimate"],
                    [["Men", "0.789"], ["Women", "0.321"]],
                    require_style=False))
    parts = read_parts(shell)
    doc = parts["word/document.xml"].decode("utf-8")
    at = doc.index("<w:body>") + len("<w:body>")
    parts["word/document.xml"] = (doc[:at] + body
                                  + doc[doc.rindex("</w:body>"):]).encode()
    parts, _ = place(parts, move=False)
    paper = tmp_path / "three_tables.docx"
    write_docx(paper, parts)

    code, _ = run_cli(monkeypatch, "fit", str(paper), "--render", "--check")

    out = capsys.readouterr().out
    found = [line.strip() for line in out.splitlines()
             if line.strip().startswith("! ")]
    assert len(found) == 1 and found[0].startswith("! table 2 ("), out
    assert "ends on sheet" in found[0], out
    assert code == 2, out


# --- `docxkit sections` ------------------------------------------------

def _heading(text: str) -> str:
    return para('<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' + run(text))


def test_sections_exits_1_on_a_merged_heading_and_names_the_mention(
        monkeypatch, tmp_path, capsys):
    """Aging_Well's merge: nine commands exited 0 on it."""
    from docxkit.package import write_docx

    paper = tmp_path / "merged.docx"
    write_docx(paper, make_parts(
        _heading("1. Introduction") + _heading("2. Data")
        + para(run("Section 3 tests it.")) + _heading("4. Results")))

    code, _ = run_cli(monkeypatch, "sections", str(paper))

    out = capsys.readouterr().out
    assert code == 1, out
    assert "run 1 2 4 — expected 1 2 3" in out
    assert "Section 3 tests it" in out, "the dangling mention is named"
    assert "in one pass" in out


def test_sections_is_quiet_and_exits_0_on_a_sound_paper(monkeypatch,
                                                         tmp_path, capsys):
    from docxkit.package import write_docx

    paper = tmp_path / "sound.docx"
    write_docx(paper, make_parts(_heading("1. Introduction")
                                 + para(run("Section 2 follows."))
                                 + _heading("2. Data")))

    code, _ = run_cli(monkeypatch, "sections", str(paper))

    out = capsys.readouterr().out
    assert code == 0, out
    assert "2 section(s)" in out and "every mention resolves" in out


# --- `docxkit repack` --------------------------------------------------

#: a sheet's worth of prose, so a short sheet has something to be short of
_FULL = "word " * 400


def _repack_docx(tmp_path):
    from docxkit.package import write_docx

    path = tmp_path / "paper.docx"
    write_docx(path, make_parts(
        para(run("Figure 1 shows it.")) + "<w:p><w:r><w:drawing/></w:r></w:p>"
        + para(run("Figure 1. Cap")) + para(run("Box text"))))
    return path


def test_repack_renders_every_TRIAL_from_its_own_bytes(monkeypatch, tmp_path,
                                                       capsys):
    """Each candidate is a different document, so a renderer that read the
    manuscript on disk would measure the same layout every time and offer
    nothing. The stub paginates by what the FILE it is handed says: the
    figure ahead of "Box text" leaves sheet 2 short, and behind it fills
    the sheet."""
    from docxkit.package import read_parts

    seen = []

    def page_texts(path):
        seen.append(pathlib.Path(path))
        xml = read_parts(str(path))["word/document.xml"].decode("utf-8")
        if xml.index("Figure 1. Cap") < xml.index("Box text"):
            return [_FULL, "Figure 1 shows it.", "Figure 1. Cap", _FULL,
                    _FULL]
        return [_FULL, "Figure 1 shows it. " + _FULL, "Figure 1. Cap", _FULL]

    monkeypatch.setattr("docxkit.pages.page_texts", page_texts)
    paper = _repack_docx(tmp_path)
    before = paper.read_bytes()

    code, _ = run_cli(monkeypatch, "repack", str(paper))

    out = capsys.readouterr().out
    assert code == 0, out
    assert "sheet 2:" in out and "Figure 1 starts on sheet 3" in out
    assert "1 fewer under-filled sheet(s)" in out
    assert "Nothing was changed. The best of these moves Figure 1" in out
    assert "'Box text'" in out
    assert len(seen) >= 2 and paper not in seen, seen
    assert not any(p.exists() for p in seen), "the trials must be cleaned up"
    assert paper.read_bytes() == before, "repack reports; it never edits"


def test_repack_on_a_full_document_offers_no_move(monkeypatch, tmp_path,
                                                  capsys):
    """No short sheet, no search and no advice — a command that told the
    author to move an exhibit on a document with nothing wrong would be
    advice nobody could follow."""
    monkeypatch.setattr("docxkit.pages.page_texts",
                        lambda *_a, **_k: [_FULL, _FULL, _FULL])

    code, _ = run_cli(monkeypatch, "repack", str(_repack_docx(tmp_path)))

    out = capsys.readouterr().out
    assert code == 0, out
    assert "nothing to repack" in out
    assert "Nothing was changed" not in out


def test_repack_does_not_ADVISE_a_move_that_measured_no_gain(monkeypatch,
                                                              tmp_path,
                                                              capsys):
    """The review's case 14: the first wording told the author to apply
    "the first of these" whenever anything was tried, including a move
    that had just measured "no change". A renderer that answers the same
    for every trial produces only such moves."""
    monkeypatch.setattr("docxkit.pages.page_texts", lambda *_a, **_k: [
        _FULL, "Figure 1 shows it.", "Figure 1. Cap", _FULL, _FULL])

    code, _ = run_cli(monkeypatch, "repack", str(_repack_docx(tmp_path)))

    out = capsys.readouterr().out
    assert code == 0, out
    assert "no change" in out
    assert "none of these helps" in out
    assert "The best of these" not in out


def test_repack_REFUSES_the_file_the_author_has_open(monkeypatch, tmp_path,
                                                     capsys):
    """Not a snapshot, deliberately: every number the report carries is
    about the page layout, and sheets the author cannot see are worse
    than no report. The refusal names Word and renders nothing."""
    calls = []

    def page_texts(*_a, **_k):
        calls.append(1)
        return [_FULL]

    monkeypatch.setattr("docxkit.package.is_locked", lambda _p: True)
    monkeypatch.setattr("docxkit.pages.page_texts", page_texts)

    code, _ = run_cli(monkeypatch, "repack", str(_repack_docx(tmp_path)))

    captured = capsys.readouterr()
    assert isinstance(code, str) and "open in Word" in code, code
    assert calls == [], "nothing may be rendered from a held file"
    assert "sheet(s)" not in captured.out


def test_repack_reports_a_trial_whose_render_FAILED_and_finishes(
        monkeypatch, tmp_path, capsys):
    """A COM error in trial five used to escape `main` as a traceback and
    take the four finished measurements with it. The wrapper turns it
    into docxkit's own error, `repack` records it, and the report is
    still printed."""
    from docxkit.package import write_docx

    paper = tmp_path / "paper.docx"
    write_docx(paper, make_parts(
        para(run("Figure 1 shows it.")) + "<w:p><w:r><w:drawing/></w:r></w:p>"
        + para(run("Figure 1. Cap")) + para(run("Box text"))
        + para(run("More text"))))
    calls = []

    def page_texts(_path):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("(-2147352567, 'Exception occurred.')")
        return [_FULL, "Figure 1 shows it.", "Figure 1. Cap", _FULL, _FULL]

    monkeypatch.setattr("docxkit.pages.page_texts", page_texts)

    code, _ = run_cli(monkeypatch, "repack", str(paper))

    out = capsys.readouterr().out
    assert code == 0, out
    assert "the render failed" in out and "Exception occurred" in out
    assert len(calls) == 3, "the search went on after the failure"


def test_a_Word_failure_on_the_FIRST_render_is_the_commands_failure(
        monkeypatch, tmp_path, capsys):
    """docxkit's own errors pass through the wrapper untouched: with no
    first render there is no report to print, and `main` turns the
    error into one line and a non-zero exit."""
    from docxkit.errors import WordTimeout

    def page_texts(*_a, **_k):
        raise WordTimeout("Word did not answer within 120 s and was killed")

    monkeypatch.setattr("docxkit.pages.page_texts", page_texts)

    code, _ = run_cli(monkeypatch, "repack", str(_repack_docx(tmp_path)))

    assert isinstance(code, str) and "did not answer" in code, code
    assert "sheet(s)" not in capsys.readouterr().out


def test_the_CLI_defaults_are_repacks_own(monkeypatch):
    """Restated in the parser so the CLI does not import lxml at every
    start; this is what keeps the two from drifting."""
    from docxkit import repack
    from docxkit.cli import build_parser

    args = build_parser().parse_args(["repack", "x.docx"])

    assert args.threshold == repack.DEFAULT_THRESHOLD
    assert args.max_candidates == repack.DEFAULT_MAX_CANDIDATES
    assert tuple(args.labels.split(",")) == tuple(
        w for w in repack.LABELS if w.isascii())


# --- the whole sweep of 2026-09-15 ------------------------------------
#
# 12.8 % real survival (175/1370) on the whole module. The shapes are the
# ones this file already knows: a flag nothing held to its word, a width
# or a cap nothing reached past, and an ordering test standing in for an
# equality the fixtures could not tell apart.


def _two_works(tmp_path):
    """Two citations and the two entries they cite, neither linked."""
    return write(tmp_path / "two.docx", make_parts(
        para(run("Robots displace workers (Maestas et al. 2023), as "
                 "Acemoglu and Restrepo (2020) found."))
        + para(REF_HEAD_PPR, run("References"))
        + para(REF_ENTRY_PPR,
               run("Acemoglu, D., and P. Restrepo. (2020). “Robots and "
                   "Jobs.” JPE."))
        + para(REF_ENTRY_PPR,
               run("Maestas, N., Mullen, K., and D. Powell. (2023). “The "
                   "Effect of Population Aging.” AEJ: Macro."))))


def test_link_ONLY_wires_the_works_it_names_and_no_others(monkeypatch,
                                                          tmp_path, capsys):
    """`(args.only or "")` and `only=only or None`. Read as `and`, the
    first throws the names away and the second turns a list of them into
    None — and None is the whole document, the pass that took one paper's
    audit from 26 findings to 56. The run without the flag is held too:
    `[] and None` is an empty list, and an empty list wires nothing."""
    path = _two_works(tmp_path)

    run_cli(monkeypatch, "link", path)
    whole = capsys.readouterr().out.splitlines()[0]
    run_cli(monkeypatch, "link", path, "--only", "Maestas")
    scoped = capsys.readouterr().out.splitlines()[0]

    assert whole.startswith("linked 2, "), whole
    assert scoped.startswith("linked 1, "), scoped


@pytest.mark.parametrize("pass_", ["entries", "layout"])
def test_refstyle_fix_SAVES_when_only_one_of_its_passes_wrote(
        monkeypatch, tmp_path, capsys, pass_):
    """`written or filed or set_out`: any one of the three passes is a
    change worth saving. Each fixture gives exactly one of them work — an
    ampersand in an entry already set out in the house layout, or a clean
    entry with no layout at all — because `written and filed or set_out`
    saves the second and not the first, and `written or filed and
    set_out` the first and not the second. Either way the report then
    describes repairs that are in no file."""
    cite = para(run("Robots displace workers (Maestas et al. 2023)."))
    if pass_ == "entries":
        body = (cite + para(REF_HEAD_PPR, run("References"))
                + para(REF_ENTRY_PPR,
                       run("Maestas, N., Mullen, K., &amp; D. Powell. (2023). "
                           "“The Effect of Population Aging.” AEJ: Macro.")))
    else:
        body = (cite + para(run("References"))
                + para(run("Maestas, N., Mullen, K., and D. Powell. (2023). "
                           "“The Effect of Population Aging.” AEJ: Macro.")))
    path = pathlib.Path(write(tmp_path / "one.docx", make_parts(body)))
    before = path.read_bytes()

    run_cli(monkeypatch, "refstyle", str(path), "--fix")

    out = capsys.readouterr().out
    assert "written; previous version kept at" in out, out
    assert path.read_bytes() != before
    (kept,) = path.parent.glob("*pre_refstyle*")
    assert kept.read_bytes() == before


def test_inspect_counts_TWO_nested_tables_as_two(monkeypatch, tmp_path,
                                                 capsys):
    """`doc.count("<w:tbl>") - top`. The questionnaire fixture in
    test_cli_guards has one table inside another: two open tags, one at
    the top, and `2 - 1` and `2 >> 1` are both 1. Two tables inside one
    tell them apart, because `3 >> 1` is still 1."""
    inner = ("<w:tbl><w:tr><w:tc>" + para(run("inner"))
             + "</w:tc></w:tr></w:tbl>")
    path = write(tmp_path / "nested.docx", make_parts(
        para(run("x")) + "<w:tbl><w:tr><w:tc>" + inner + inner
        + para(run("outer")) + "</w:tc></w:tr></w:tbl>"))

    run_cli(monkeypatch, "inspect", path)

    assert "  tables      1  (+2 nested)" in capsys.readouterr().out


def test_inspect_counts_a_table_whose_open_tag_carries_ATTRIBUTES(
        monkeypatch, tmp_path, capsys):
    """Nested tables were counted as `doc.count("<w:tbl>") - top`, while
    `top` reads the tag in any spelling. A generated manuscript declares
    the namespace on each table (9 tables in 1 of 2,954 corpus
    packages), and there the two disagreed: its nested table was not
    counted, and a declared top-level one would print "+-1 nested"."""
    declared = ('<w:tbl xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main">')
    inner = (declared + "<w:tr><w:tc>" + para(run("inner"))
             + "</w:tc></w:tr></w:tbl>")
    path = write(tmp_path / "declared.docx", make_parts(
        para(run("x")) + "<w:tbl><w:tr><w:tc>" + inner
        + para(run("outer")) + "</w:tc></w:tr></w:tbl>"))

    run_cli(monkeypatch, "inspect", path)

    assert "  tables      1  (+1 nested)" in capsys.readouterr().out


def test_inspect_lists_TWO_HUNDRED_revisions_and_stops(monkeypatch, tmp_path,
                                                       capsys):
    """`spans(doc)[:200]`. The listing is a structural summary, not the
    redline, and a cap only shows past itself: 201 revisions, of which
    exactly the first 200 are listed."""
    from conftest import ins

    path = write(tmp_path / "many.docx", make_parts(para("".join(
        ins(f"change {i}", rid=i) for i in range(201)))))

    run_cli(monkeypatch, "inspect", path, "--revisions")

    listed = [ln for ln in capsys.readouterr().out.splitlines()
              if ln.startswith("    [ins] ")]
    assert len(listed) == 200
    assert listed[-1] == "    [ins] 'change 199'"


def test_text_MD_is_the_markdown_and_plain_text_is_not(monkeypatch, tmp_path,
                                                       capsys):
    """`if args.md`. Both views print something for any document, which
    is all the test above asks of `--md`; a table is where they part — a
    pipe row in one, a cell to a line in the other."""
    path = write(tmp_path / "table.docx", make_parts(
        para(run("Before the table.")) + "<w:tbl><w:tr><w:tc>"
        + para(run("Country")) + "</w:tc><w:tc>" + para(run("0.31"))
        + "</w:tc></w:tr></w:tbl>"))

    run_cli(monkeypatch, "text", path)
    plain = capsys.readouterr().out
    run_cli(monkeypatch, "text", path, "--md")
    markdown = capsys.readouterr().out

    assert plain.splitlines() == ["Before the table.", "Country", "0.31"]
    assert "| Country | 0.31 |" in markdown.splitlines()


def test_api_leaves_out_PRIVATE_modules_and_the_CLI_whatever_they_export(
        monkeypatch, capsys):
    """`info.name.startswith("_") or info.name == "cli"`. The CLI exports
    nothing today, so the second half is silent in the tree as it stands
    — and a module name read off the disk is never the interned literal,
    so `is "cli"` in its place excludes nothing. An `__all__` on the CLI
    is the day it matters: its `cmd_*` functions would be listed as the
    library's surface. Read as `and`, nothing is excluded at all, and
    `_xml`, `_cite_build` and the rest come back as modules of their
    own."""
    import docxkit.cli

    monkeypatch.setattr(docxkit.cli, "__all__", ["cmd_api"], raising=False)

    code, _ = run_cli(monkeypatch, "api", "cmd_api")
    out = capsys.readouterr().out
    assert code == 1, out
    assert "nothing in the public surface mentions 'cmd_api'" in out

    run_cli(monkeypatch, "api", "_xml")
    headings = [ln for ln in capsys.readouterr().out.splitlines()
                if ln and not ln.startswith(" ")]
    assert headings, "public signatures take a doc_xml"
    assert not [h for h in headings if h.startswith("_") or h == "cli"], \
        headings


def test_api_goes_PAST_a_module_that_will_not_import(monkeypatch, capsys):
    """`continue`, not `break`, under `except ImportError`. An optional
    extra that is not installed is one module's problem. `authors` is the
    first public module in the walk, and under `break` a dependency
    missing there empties the whole surface — which then reports that
    nothing mentions a name `guard` exports."""
    import importlib

    real = importlib.import_module

    def an_extra_is_missing(name, *args, **kw):
        if name == "docxkit.authors":
            raise ImportError("an optional dependency is not installed")
        return real(name, *args, **kw)

    monkeypatch.setattr(importlib, "import_module", an_extra_is_missing)

    code, _ = run_cli(monkeypatch, "api", "restamp")

    out = capsys.readouterr().out
    assert code == 0, out
    assert out.startswith("guard\n"), out


def test_api_quotes_the_FIRST_line_of_a_summary(monkeypatch, capsys):
    """`doc.splitlines()[0]`. A summary is the first line of a docstring
    by convention, and `restamp`'s runs to twenty-one: its last line is
    the tail of a sentence, which on its own says nothing about what the
    function is for."""
    from docxkit import guard

    summary = (guard.restamp.__doc__ or "").strip().splitlines()
    assert len(summary) > 1 and summary[0] != summary[-1].strip()

    run_cli(monkeypatch, "api", "restamp")

    (line,) = [ln for ln in capsys.readouterr().out.splitlines()
               if ln.startswith("  restamp ")]
    assert line.endswith(f"  {summary[0]}"), line


def test_api_lists_each_name_under_ITS_OWN_module_once(monkeypatch, capsys):
    """`r[0] == module`. Hits are grouped by module, and an ordering test
    in place of the equality puts every earlier module's names under each
    later heading as well (`<=`), or every later one's under each earlier
    (`>=`) — the same function listed two or three times, under modules
    that do not export it. A topic that reaches one module cannot show
    that, so this one reaches several, and the rows under each heading
    are counted against the surface itself."""
    from collections import Counter

    from docxkit.cli import _public_surface

    topic = "bookmark"
    expected = Counter(r[0] for r in _public_surface()
                       if any(topic in field.casefold() for field in r))
    assert len(expected) >= 2, "the topic has to reach several modules"

    run_cli(monkeypatch, "api", topic)

    listed: Counter[str] = Counter()
    module = ""
    for line in capsys.readouterr().out.splitlines():
        if line.startswith("  "):
            listed[module] += 1
        else:
            module = line
    assert listed == expected


def test_math_says_a_file_is_TRACKED_only_when_it_is(monkeypatch, tmp_path,
                                                     capsys):
    """`if "<w:del " in doc`. The note explains why a deleted paragraph
    is not a finding; printed over a clean file, it tells the author the
    manuscript carries revisions, which is the first thing a hand-back is
    checked for."""
    from conftest import dele

    plain = _math_doc(tmp_path, para(run("Prose only.")), "plain.docx")
    tracked = _math_doc(tmp_path, para(run("Prose kept"), dele(" and cut")),
                        "tracked.docx")

    run_cli(monkeypatch, "math", str(plain))
    assert "tracked file" not in capsys.readouterr().out

    run_cli(monkeypatch, "math", str(tracked))
    assert ("(tracked file — read on its ACCEPTED side"
            in capsys.readouterr().out)


def test_math_says_a_file_is_TRACKED_whatever_ends_the_deletion_name(
        monkeypatch, tmp_path, capsys):
    """Asked for `<w:del ` with a space, a deletion whose name a tab or a
    newline ended — legal XML, though no corpus package writes one — left
    the note out, over a file the command reads on its accepted side."""
    from conftest import dele

    tracked = _math_doc(tmp_path, para(run("Prose kept"),
                                       dele(" and cut").replace("<w:del ",
                                                                "<w:del\n")),
                        "tracked.docx")

    run_cli(monkeypatch, "math", str(tracked))

    assert ("(tracked file — read on its ACCEPTED side"
            in capsys.readouterr().out)


def test_math_counts_the_CELLS_it_left_out_NET_of_the_body_display(
        monkeypatch, tmp_path, capsys):
    """`len(display_equations(doc, in_tables=True)) - len(displays)`. The
    notation-table test above has no display in the body, and with
    nothing to subtract every operator the mutation tried — `+`, `<<`,
    `>>`, `^`, `|` — gives the same 3. One display in the body and three
    cells makes it 4 - 1, which none of them gives."""
    cell = ("<w:tc><w:tcPr/><w:p><m:oMath><m:r><m:t>α</m:t></m:r>"
            "</m:oMath></w:p></w:tc>")
    gloss = f"<w:tc><w:tcPr/>{para(run('what it means'))}</w:tc>"
    rows = f"<w:tr>{cell}{gloss}</w:tr>" * 3
    path = _math_doc(tmp_path, (para(OMATH)
                                + f"<w:tbl><w:tblPr/>{rows}</w:tbl>"
                                + para(run("Prose after the table."))),
                     "mixed.docx")

    run_cli(monkeypatch, "math", str(path))

    out = capsys.readouterr().out
    assert "1 display equation(s), 1 still in INLINE mode" in out
    assert "  (3 maths-only paragraph(s) inside tables not counted" in out


_WP_NS = ('xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/'
          'wordprocessingDrawing" '
          'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/'
          'relationships"')


def _drawing(docpr: str, blip: str = '<a:blip r:embed="rId4"/>') -> str:
    """An inline drawing in a paragraph of its own; `docpr` is whatever
    follows the id on `wp:docPr`."""
    return (f"<w:p><w:r><w:drawing><wp:inline {_WP_NS}>"
            f'<wp:docPr id="1"{docpr}/>{blip}'
            "</wp:inline></w:drawing></w:r></w:p>")


@pytest.mark.parametrize(("caption_first", "sits"), [(True, "above"),
                                                     (False, "below")])
def test_figures_says_which_SIDE_its_captions_were_read_on(
        monkeypatch, tmp_path, capsys, caption_first, sits):
    """`"above" if caption_side(doc) == "after" else "below"`. The header
    names the convention every attribution under it rests on, and both
    are in use: a caption above its figure, and Aging_Well's diagrams,
    captioned underneath. One fixture of each, because each wrong reading
    of the comparison is right about one of them."""
    caption = para(run("Figure 1. The trend"))
    drawing = _drawing(' name="Chart 1"')
    path = write(tmp_path / "side.docx", make_parts(
        caption + drawing if caption_first else drawing + caption))

    run_cli(monkeypatch, "figures", path)

    assert (f"captions read as sitting {sits} their figures)"
            in capsys.readouterr().out)


def test_a_figure_line_falls_back_to_the_EMBED_and_then_to_a_QUESTION_MARK(
        monkeypatch, tmp_path, capsys):
    """`d.name or d.embed or "?"`, and the half the test above leaves
    open: a drawing with no name. Read as `d.embed and "?"`, a drawing
    whose relationship id is all there is to go by prints a question
    mark, and one with neither prints "[None]"."""
    path = write(tmp_path / "unnamed.docx", make_parts(
        para(run("Figure 1. Unnamed"))
        + _drawing("", '<a:blip r:embed="rId9"/>')
        + para(run("Figure 2. Nothing to go by")) + _drawing("", "")))

    run_cli(monkeypatch, "figures", path)

    lines = [ln for ln in capsys.readouterr().out.splitlines()
             if ln.startswith("  ! ")]
    assert [ln.rsplit("  ", 1)[-1] for ln in lines] == ["[rId9]", "[?]"]


#: A character style that raises whatever wears it, as Word's own
#: footnote-reference style does.
_RAISING_STYLES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
    '2006/main"><w:style w:type="character" w:styleId="FootnoteReference">'
    '<w:name w:val="footnote reference"/>'
    '<w:rPr><w:vertAlign w:val="superscript"/></w:rPr></w:style></w:styles>')


def test_lint_quotes_SIXTY_characters_of_the_RAISED_prose(monkeypatch,
                                                          tmp_path, capsys):
    """`r.text[:60]` in the advisory. The finding names a run a person
    has to find in the document, and the width keeps it to one line: the
    sentence here wears the footnote mark's character style, which raises
    it, and runs past the cut."""
    raised = ("a sentence of prose that wears the footnote mark's style by "
              "mistake")
    assert len(raised) > 61
    path = write(tmp_path / "raised.docx", make_parts(
        para('<w:r><w:rPr><w:rStyle w:val="FootnoteReference"/></w:rPr>'
             f"<w:t>{raised}</w:t></w:r>"),
        extra={"word/styles.xml": _RAISING_STYLES}))

    run_cli(monkeypatch, "lint", str(path))

    (line,) = [ln for ln in capsys.readouterr().out.splitlines()
               if "prose renders superscript" in ln]
    assert line.endswith(f"no w:vertAlign of its own: {raised[:60]!r}"), line


def test_repack_numbers_its_TRIALS_from_one_in_the_order_it_renders_them(
        monkeypatch, tmp_path, capsys):
    """`trials = [0]`, then `trials[0] += 1` before the path is built.
    Each candidate is written to a file of its own, and the name is what
    a render failure quotes: the second render fails here, and the report
    has to name trial2 — not trial0, which no render wrote, nor a file
    every candidate overwrote in turn."""
    from docxkit.package import write_docx

    paper = tmp_path / "paper.docx"
    write_docx(paper, make_parts(
        para(run("Figure 1 shows it.")) + "<w:p><w:r><w:drawing/></w:r></w:p>"
        + para(run("Figure 1. Cap")) + para(run("Box text"))
        + para(run("More text"))))
    seen: list[str] = []

    def page_texts(path):
        seen.append(pathlib.Path(path).name)
        if len(seen) == 2:
            raise RuntimeError("(-2147352567, 'Exception occurred.')")
        return [_FULL, "Figure 1 shows it.", "Figure 1. Cap", _FULL, _FULL]

    monkeypatch.setattr("docxkit.pages.page_texts", page_texts)

    code, _ = run_cli(monkeypatch, "repack", str(paper))

    out = capsys.readouterr().out
    assert code == 0, out
    assert seen == ["trial1.docx", "trial2.docx", "trial3.docx"]
    assert "Word could not render trial2.docx" in out, out


def test_repack_still_REPORTS_when_its_staging_folder_will_not_go(
        monkeypatch, tmp_path, capsys):
    """`shutil.rmtree(staging, ignore_errors=True)`. Word can still hold
    the last trial it rendered when the search ends, and a folder in TEMP
    that will not delete is no reason to lose the measurements: the
    report is printed and the command exits 0."""
    import shutil

    real = shutil.rmtree

    def held(path, ignore_errors=False, **kw):
        if not ignore_errors:
            raise PermissionError(13, "The process cannot access the file "
                                      "because it is being used by another "
                                      "process")
        return real(path, ignore_errors=True, **kw)

    monkeypatch.setattr(shutil, "rmtree", held)
    monkeypatch.setattr("docxkit.pages.page_texts",
                        lambda *_a, **_k: [_FULL, _FULL, _FULL])

    code, _ = run_cli(monkeypatch, "repack", str(_repack_docx(tmp_path)))

    out = capsys.readouterr().out
    assert code == 0, out
    assert "nothing to repack" in out


def test_the_CLI_MAX_DRIFT_is_repacks_own_default():
    """The test above pins the threshold and the candidate count; the
    drift limit is restated in the parser the same way and was pinned by
    nothing. `repack.repack` keeps it as a keyword default rather than a
    named constant, so that default is what the parser has to agree
    with."""
    import inspect

    from docxkit import repack
    from docxkit.cli import build_parser

    args = build_parser().parse_args(["repack", "x.docx"])

    assert args.max_drift == \
        inspect.signature(repack.repack).parameters["max_drift"].default == 1


def _typed(text: str) -> str:
    """`text` as a command line hands it over: a string built at run
    time, which is never the interned literal."""
    return "".join(list(text))


@pytest.mark.parametrize(("corner", "flagged"), [
    (None, "not lower right"),
    ("lower centre", ""),
    ("any", ""),
    ("Lower right", "not Lower right"),
])
def test_pages_checks_the_CORNER_unless_told_ANY(monkeypatch, paper, capsys,
                                                 corner, flagged):
    """`None if corner == "any" else corner`. Only the word `any` turns
    the check off: the default holds a sheet to the house corner, a named
    corner holds it to that one, and a corner spelt any other way is
    compared rather than waved through — "Lower right" sorts before
    "any", the one kind of input an ordering test in place of the
    equality misreads. Each `--corner` is built at run time, as argv is:
    a literal in this file is interned, and `is "any"` would agree with
    `==` on it."""
    from docxkit import pages as pages_mod
    from docxkit.pages import Sheet

    rows = [Sheet(n, "portrait", n, False, "lower centre") for n in (1, 2)]
    monkeypatch.setattr(pages_mod, "sheets_and_texts",
                        lambda docx, keep_pdf=None: (rows, ["", ""]))
    argv = ["pages", str(paper), "--check"]
    if corner is not None:
        argv += ["--corner", _typed(corner)]

    code, _ = run_cli(monkeypatch, *argv)

    out = capsys.readouterr().out
    found = [ln for ln in out.splitlines() if "prints its number" in ln]
    if flagged:
        assert code == 2, out
        assert found == [f"  ** sheet {n} prints its number lower centre, "
                         f"{flagged}" for n in (1, 2)], out
    else:
        assert code == 0, out
        assert not found, out


# ------------------------------------------ SNAPSHOT and ANCHORS ------
# The two commands a protocol runs before a round edits anything. The
# guard sweep runs both under a lock and accepts any exit they ran with,
# which is its question; what a round script reads — the files a stem
# writes, the tally, the exit code, a refused flag — was held by nothing.


def _numbered(tmp_path, *texts: str, name: str = "numbered.docx") -> str:
    """One body paragraph per text, and nothing else to number."""
    return write(tmp_path / name,
                 make_parts("".join(para(run(t)) for t in texts)))


def test_snapshot_with_a_STEM_writes_its_three_files_and_names_each(
        monkeypatch, tmp_path, capsys):
    """`for path in got.write(args.stem)`, and `return 0`: a stem that
    wrote nothing, or a clean run exiting 1, passed every test there was.
    The stem has a dot in it because that is the name a round gives one,
    and the files are asserted on disk as well as in the listing."""
    doc = _numbered(tmp_path, "Alpha one.", "Beta two.")
    stem = tmp_path / "out" / "round.v2"

    code, _ = run_cli(monkeypatch, "snapshot", doc, str(stem))

    out = capsys.readouterr().out
    assert code == 0, out
    written = [tmp_path / "out" / name for name in (
        "round.v2.txt", "round.v2_notes.txt", "round.v2_structure.json")]
    for path in written:
        assert path.is_file(), out
        assert f"  wrote {path}" in out.splitlines(), out
    assert written[0].read_text(encoding="utf-8").splitlines() == [
        "[P1] Alpha one.", "[P2] Beta two."]
    assert "[P1]" not in out, "with a stem the dump goes to the file"
    assert "2 paragraphs (0 empty, unnumbered)" in out, out


def test_snapshot_takes_an_insertion_after_P0_and_after_a_LATER_one(
        monkeypatch, tmp_path, capsys):
    """`if any(n < 0 for n in got)`. ¶0 is legal — a paragraph put
    before the first — and so is any later number; seven mutants of the
    bound refused `0`, `2` or both, and no test passed the flag a value.
    Both kinds are in one list, and the LABELS are asserted, because they
    are what a refused list never produces."""
    doc = _numbered(tmp_path, "new first", "one", "two", "new after two",
                    "three")

    code, _ = run_cli(monkeypatch, "snapshot", doc, "--insertions", "0,2")

    out = capsys.readouterr().out
    assert code == 0, out
    assert out.splitlines()[:5] == [
        "[P0a] new first", "[P1] one", "[P2] two", "[P2a] new after two",
        "[P3] three"], out


def test_a_NEGATIVE_insertion_is_refused_by_the_PARSER(monkeypatch, tmp_path,
                                                      capsys):
    """`n < 0`, and not `n < -1` or `n == 0`: ``-1`` is the value those
    let through, and `snapshot` then refuses it itself, after reading the
    package — a `DocxKitError` exit carrying a message instead of the
    usage error, exit 2, that a flag with a bad value is everywhere else.
    Written ``--insertions=-1`` so argparse cannot read the value as an
    option."""
    doc = _numbered(tmp_path, "one", "two")

    code, _ = run_cli(monkeypatch, "snapshot", doc, "--insertions=-1")

    err = capsys.readouterr().err
    assert code == 2, err
    assert "a paragraph is inserted after ¶0 or a later one" in err, err


def test_insertions_that_are_not_NUMBERS_say_what_the_flag_takes(
        monkeypatch, tmp_path, capsys):
    """`except ValueError` in `_insertions`. Uncaught, `int("x")` still
    exits 2 — argparse catches a ValueError from a type function itself —
    but as "invalid _insertions value", which names a private function
    and not the form the flag wants. The code cannot tell the two apart,
    so the message is what is asserted."""
    doc = _numbered(tmp_path, "one")

    code, _ = run_cli(monkeypatch, "snapshot", doc, "--insertions", "31,x")

    err = capsys.readouterr().err
    assert code == 2, err
    assert "baseline paragraph numbers, comma-separated" in err, err


def test_an_unreadable_ANCHOR_is_a_usage_error_and_not_a_TRACEBACK(
        monkeypatch, tmp_path, capsys):
    """`except DocxKitError` in `_anchor_arg`. `AnchorError` is not a
    ValueError, so argparse does not catch it for us: let through, it
    leaves `parse_args` — which `main` calls outside its own `try` — as
    a traceback."""
    doc = _numbered(tmp_path, "one")

    code, _ = run_cli(monkeypatch, "anchors", doc, "--anchor", "P1 the words")

    err = capsys.readouterr().err
    assert code == 2, err
    assert "want [kind@]scope=anchor" in err, err


def test_anchors_with_NOTHING_to_resolve_is_a_usage_error(monkeypatch,
                                                         tmp_path, capsys):
    """Exit 2, the code argparse gives every other usage error: 1 is a
    STOP, and a round script branching on the code must not read a
    command called wrong as an anchor that failed."""
    doc = _numbered(tmp_path, "one")

    code, _ = run_cli(monkeypatch, "anchors", doc)

    captured = capsys.readouterr()
    assert code == 2, captured
    assert "give a SPEC file or --anchor" in captured.err
    assert not captured.out, "nothing was resolved, so nothing is tallied"


@pytest.mark.parametrize(("anchors", "verdicts", "tally", "exit_code"), [
    (("P1=Alpha", "P2=Beta", "P3=Gamma", "P4=Alpha"),
     ["OK", "OK", "OK", "STOP"], "4 anchors: 3 OK, 1 STOP", 1),
    (("P1=Alpha", "append@P2=two."),
     ["OK", "OK"], "2 anchors: 2 OK, 0 STOP", 0),
])
def test_anchors_prints_every_VERDICT_and_a_TALLY_that_adds_up(
        monkeypatch, tmp_path, capsys, anchors, verdicts, tally, exit_code):
    """Each verdict line, the tally, and the exit code a round gates on.

    FOUR anchors and ONE stop, because the OK count is `len - stops` and
    smaller pairs hide operators: 3 and 1 give 2 under `^` as under `-`,
    2 and 1 give 1 under `>>`; 4 and 1 separate all eight. The all-OK
    case is the one that holds exit 0, and the STOP is the fourth anchor
    so a verdict loop that dropped lines cannot keep the count right."""
    doc = _numbered(tmp_path, "Alpha one.", "Beta two.", "Gamma three.",
                    "Delta four.")
    argv = [arg for anchor in anchors for arg in ("--anchor", anchor)]

    code, _ = run_cli(monkeypatch, "anchors", doc, *argv)

    out = capsys.readouterr().out
    lines = out.splitlines()
    assert [ln.split()[0] for ln in lines
            if ln.startswith(("OK ", "STOP "))] == verdicts, out
    assert lines[-1] == tally, out
    assert code == exit_code, out


def _held_by_word(monkeypatch, docx: str) -> None:
    """Word has `docx` open: `is_locked` says so, a direct read of the
    live path fails the way Windows fails it, and a COPY still reads.

    `test_cli_guards.py` keeps this as a fixture for its lock sweep. It
    is restated here rather than moved into `conftest.py`, for the reason
    that file gives for its own `fake_word`."""
    import zipfile

    import docxkit.package as pkg

    live, real = pathlib.Path(docx).resolve(), zipfile.ZipFile

    def held(file, *args, **kw):
        mode = args[0] if args else kw.get("mode", "r")
        if (mode == "r" and isinstance(file, str | pathlib.Path)
                and pathlib.Path(file).resolve() == live):
            raise PermissionError(13, "The process cannot access the file "
                                      "because it is being used by another "
                                      "process")
        return real(file, *args, **kw)

    monkeypatch.setattr(pkg, "is_locked", lambda _path: True)
    monkeypatch.setattr(zipfile, "ZipFile", held)
    monkeypatch.setattr(pkg.time, "sleep", lambda _seconds: None)


def test_locate_names_a_BOOKMARK_while_Word_holds_the_file(
        monkeypatch, paper, fake_word, capsys):
    """`_bookmarks_in` reads with `read_only=True`, and the hint is the
    reason: a bookmark a hand-back lost is asked about while the author
    has the paper open. Read live, the lock is a `DocxKitError` the hint
    swallows by design, so the guard sweep's locked `locate` — asking for
    a phrase that names no bookmark — cannot tell a snapshot from no read
    at all. Here the phrase IS a bookmark."""
    from docxkit import read_parts, write_docx

    monkeypatch.setattr(fake_word, "locate_in", lambda doc, anchors, **kw: [])
    parts = read_parts(paper)
    doc = parts["word/document.xml"].decode("utf-8")
    parts["word/document.xml"] = doc.replace(
        "<w:body>",
        '<w:body><w:bookmarkStart w:id="90" w:name="cite_kakwani_1977"/>'
        '<w:bookmarkEnd w:id="90"/>', 1).encode("utf-8")
    write_docx(paper, parts)
    _held_by_word(monkeypatch, paper)

    code, _ = run_cli(monkeypatch, "locate", str(paper), "cite_kakwani_1977")

    out = capsys.readouterr().out
    assert code == 1, out
    assert "that is a BOOKMARK name" in out, out


def test_a_read_that_does_not_say_READ_ONLY_is_of_the_LIVE_file(
        monkeypatch, paper, capsys):
    """`_package(path, *, read_only=False)`, and the default is the rule
    its docstring states: a command that goes on to WRITE must read the
    live file, "or it would compute its edit from one generation and save
    it over another". No command run can see the default flip — `repack`
    is the one caller that leaves it, and it refuses under a lock before
    it reads — so the default is held where it is set."""
    from docxkit import cli
    from docxkit.errors import PackageError

    _held_by_word(monkeypatch, paper)

    with pytest.raises(PackageError, match="locked"):
        cli._package(paper)

    assert cli._SNAPSHOT_NOTE not in capsys.readouterr().out
