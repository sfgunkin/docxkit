"""The corpus sweep, now that it is a gate.

`tools/sweep.py` runs every read-only routine over real manuscripts. It
was written, documented in CONTRIBUTING ("run it before a release"), and
wired to nothing — no chain, no workflow, no gate — which is the state
the curated mutations were in until 2026-08-27. It is in
`tools/gates.py` now, and this file holds the three things that wiring
depends on: that a machine with no corpus SKIPS rather than passes, that
a misconfigured root FAILS rather than sweeps the remainder, and that a
bounded sweep reads across the corpus instead of one alphabetical
corner.

The sweep of a real tree is not tested here and cannot be: the corpus is
the part that does not fit in a repository. What is tested is every
decision made before the first document is opened.
"""
from __future__ import annotations

import importlib.util
import multiprocessing
import os
import pathlib
import pickle
import re
import sys
import time
import zipfile

import pytest
from conftest import NS, document, para, run

import docxkit

ROOT = pathlib.Path(docxkit.__file__).resolve().parents[2]


def _sweep():
    spec = importlib.util.spec_from_file_location(
        "sweep", ROOT / "tools" / "sweep.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SWEEP = _sweep()


@pytest.fixture(autouse=True)
def _importable_by_name(monkeypatch):
    """The sweep runs in worker processes by default, and a worker
    imports the job BY NAME — so for every test here this module IS
    `sweep`, on a path a spawned worker inherits. Loaded from its file
    and no more, the job cannot be pickled at all: each wiring test
    below failed on exactly that the day the pool became the default."""
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    monkeypatch.setitem(sys.modules, "sweep", SWEEP)


@pytest.fixture(autouse=True)
def _no_cache_but_the_tests_own(monkeypatch):
    """Every test here runs with the result cache OFF unless it asks for
    one (`_cache`): the default cache is the developer's real one, and a
    test that read it would pass or fail by what was swept yesterday.
    Both variables go through `monkeypatch`, so what `cache_open` writes
    into the environment is taken back out."""
    monkeypatch.setenv(SWEEP.CACHE_ENV, "off")
    monkeypatch.setenv(SWEEP._SIGNATURE_ENV, "")


@pytest.fixture
def _cache(monkeypatch, tmp_path_factory):
    where = tmp_path_factory.mktemp("sweep-cache")
    monkeypatch.setenv(SWEEP.CACHE_ENV, str(where))
    return where


# --- where the corpus is ------------------------------------------------


def test_roots_on_the_command_line_win(monkeypatch):
    monkeypatch.setenv(SWEEP.CORPUS_ENV, "D:/from-the-environment")

    assert SWEEP.corpus_roots(["D:/from-argv"]) == ["D:/from-argv"]


def test_roots_come_from_the_environment_when_argv_is_empty(monkeypatch):
    monkeypatch.setenv(SWEEP.CORPUS_ENV, "/srv/papers")

    assert SWEEP.corpus_roots([]) == ["/srv/papers"]


def test_several_roots_split_on_the_PLATFORM_separator(monkeypatch):
    """`os.pathsep`, not a comma: a Windows root contains a colon and a
    POSIX one contains neither, so the separator has to be the one the
    platform already uses for exactly this.

    Which is also why these three tests spell their roots WITHOUT a
    drive letter: `D:/papers` is one root on Windows and two on Linux,
    and written that way they failed on every CI run until 2026-09-03
    — behind a red step nobody read."""
    monkeypatch.setenv(SWEEP.CORPUS_ENV,
                       os.pathsep.join(["/srv/papers", "/srv/redlines"]))

    assert SWEEP.corpus_roots([]) == ["/srv/papers", "/srv/redlines"]


def test_an_EMPTY_entry_is_not_a_root(monkeypatch):
    """A trailing separator is the ordinary way to write one of these,
    and `"".split(os.pathsep)` yields `['']` — a root that resolves to
    the working directory and sweeps whatever happens to be under it."""
    monkeypatch.setenv(SWEEP.CORPUS_ENV, f"/srv/papers{os.pathsep}")

    assert SWEEP.corpus_roots([]) == ["/srv/papers"]


def test_an_UNSET_corpus_is_no_roots_at_all(monkeypatch):
    monkeypatch.delenv(SWEEP.CORPUS_ENV, raising=False)

    assert SWEEP.corpus_roots([]) == []


# --- what happens when it cannot run ------------------------------------


def test_no_corpus_SKIPS_and_says_what_to_set(monkeypatch, capsys):
    """Exit 3, not 0. A sweep of nothing and a sweep of 347 documents
    that found nothing must not print the same word: this gate's whole
    subject is the document nobody anticipated, so "green over zero
    documents" is the one reading it cannot be allowed to have."""
    monkeypatch.delenv(SWEEP.CORPUS_ENV, raising=False)
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    code = SWEEP.main()

    assert code == SWEEP.SKIPPED
    out = capsys.readouterr().out
    assert "SKIPPED" in out
    assert SWEEP.CORPUS_ENV in out


def test_the_skip_reason_is_on_the_FIRST_line(monkeypatch, capsys):
    """`gates.py` shows one line per gate. If the instruction is not on
    it, the chain prints a skip nobody can act on."""
    monkeypatch.delenv(SWEEP.CORPUS_ENV, raising=False)
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    SWEEP.main()

    first = capsys.readouterr().out.splitlines()[0]
    assert "SKIPPED" in first
    assert SWEEP.CORPUS_ENV in first


def test_a_configured_root_that_does_not_exist_FAILS(monkeypatch, capsys,
                                                     tmp_path):
    """Not a skip, and not a sweep of the roots that do resolve.

    A typo'd or moved root is a misconfiguration, and sweeping the
    remainder reports a clean run over a fraction of the corpus — the
    same green line, over fewer documents, with nothing to say so.
    """
    real = tmp_path / "papers"
    real.mkdir()
    monkeypatch.setenv(SWEEP.CORPUS_ENV,
                       os.pathsep.join([str(real), str(tmp_path / "gone")]))
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    code = SWEEP.main()

    assert code == 1
    out = capsys.readouterr().out
    assert "do not exist" in out
    assert "gone" in out


def test_a_root_with_no_documents_SKIPS(monkeypatch, capsys, tmp_path):
    """It exists, it is configured, and there is nothing in it. That is
    still zero documents swept, so it is still not a pass."""
    monkeypatch.setenv(SWEEP.CORPUS_ENV, str(tmp_path))
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    code = SWEEP.main()

    assert code == SWEEP.SKIPPED
    assert "SKIPPED" in capsys.readouterr().out


# --- the bounded sweep --------------------------------------------------


def test_no_limit_keeps_every_document():
    paths = [pathlib.Path(f"{i}.docx") for i in range(10)]

    assert SWEEP.sample(paths, 0) == paths


def test_a_limit_above_the_corpus_keeps_every_document():
    paths = [pathlib.Path(f"{i}.docx") for i in range(3)]

    assert SWEEP.sample(paths, 7) == paths


def test_a_limit_takes_that_many():
    paths = [pathlib.Path(f"{i}.docx") for i in range(100)]

    assert len(SWEEP.sample(paths, 7)) == 7


def test_a_limit_STRIDES_rather_than_taking_a_prefix():
    """The whole point of the change.

    `paths[:limit]` over sorted paths is one alphabetical corner of one
    directory, so a bounded sweep reads the same documents every time
    and can never find anything it has not already found. The documents
    nobody anticipated are distributed through the corpus, not gathered
    under A.
    """
    paths = [pathlib.Path(f"{i:03}.docx") for i in range(100)]

    chosen = SWEEP.sample(paths, 5)

    assert chosen != paths[:5]
    assert chosen[0] == paths[0]
    assert chosen[-1] in paths[-25:]


def test_the_stride_never_repeats_a_document():
    """Two strides landing on one index is a sweep that claims N
    documents and reads N-1, with the count still printed as N."""
    for total in (3, 5, 7, 100, 347):
        paths = [pathlib.Path(f"{i:04}.docx") for i in range(total)]
        for limit in (3, 5, 7):
            chosen = SWEEP.sample(paths, limit)
            assert len(set(chosen)) == len(chosen), (total, limit)


def test_the_stride_stays_INSIDE_the_corpus():
    """An off-by-one in the stride indexes past the end. Checked at
    small counts because that is where a wrong operator coincides with
    the right one."""
    for total in (3, 5, 7, 8, 99):
        paths = [pathlib.Path(f"{i:04}.docx") for i in range(total)]
        for limit in (3, 5, 7):
            assert set(SWEEP.sample(paths, limit)) <= set(paths)


# --- and it really does sweep -------------------------------------------


def _docx(path: pathlib.Path, text: str) -> None:
    """The smallest package the sweep's routines will open."""
    parts = {
        "[Content_Types].xml":
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxml'
            'formats.org/package/2006/content-types"><Default '
            'Extension="xml" ContentType="application/xml"/><Override '
            'PartName="/word/document.xml" ContentType="application/'
            'vnd.openxmlformats-officedocument.wordprocessingml.'
            'document.main+xml"/></Types>',
        "word/document.xml": document(para(run(text))),
    }
    with zipfile.ZipFile(path, "w") as zf:
        for name, body in parts.items():
            zf.writestr(name, body)


def test_a_real_root_is_swept(monkeypatch, capsys, tmp_path):
    """The wiring end to end: two documents on disk, found, opened, and
    reported on, with an exit code the chain can read."""
    for name in ("alpha.docx", "beta.docx"):
        _docx(tmp_path / name, "a paragraph of prose")
    monkeypatch.setenv(SWEEP.CORPUS_ENV, str(tmp_path))
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    code = SWEEP.main()

    assert code in (0, 1)          # swept; whether it found faults is
    out = capsys.readouterr().out  # the corpus's business, not the wiring's
    assert "alpha.docx" in out
    assert "beta.docx" in out


def test_a_skipped_name_is_not_swept(monkeypatch, capsys, tmp_path):
    """Word's lock files and the papers' own backups are not corpus."""
    _docx(tmp_path / "paper.docx", "prose")
    _docx(tmp_path / "~$paper.docx", "prose")
    _docx(tmp_path / "paper_old.docx", "prose")
    monkeypatch.setenv(SWEEP.CORPUS_ENV, str(tmp_path))
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    SWEEP.main()

    out = capsys.readouterr().out
    assert "paper.docx" in out
    assert "~$paper.docx" not in out
    assert "paper_old.docx" not in out


@pytest.mark.parametrize("limit", [1, 2])
def test_the_LIMIT_env_bounds_a_sweep(monkeypatch, capsys, tmp_path, limit):
    for i in range(5):
        _docx(tmp_path / f"paper{i}.docx", "prose")
    monkeypatch.setenv(SWEEP.CORPUS_ENV, str(tmp_path))
    monkeypatch.setenv(SWEEP.LIMIT_ENV, str(limit))
    monkeypatch.setattr("sys.argv", ["sweep.py"])

    SWEEP.main()

    out = capsys.readouterr().out
    assert f"({limit} of 5 documents, strided)" in out


# --- the sweep in worker processes --------------------------------------


def _verdict(out: str) -> tuple[list[str], str]:
    """The per-document lines, and everything from SWEPT to the timing
    table — what a run SAYS, without the milliseconds, which differ
    between any two runs."""
    lines = [line for line in out.splitlines() if line.startswith("[")]
    verdict = out[out.index("SWEPT"):out.index("TIMING")]
    return lines, verdict


def test_the_sweep_says_the_same_in_parallel_as_serially(monkeypatch, capsys,
                                                         tmp_path):
    """Five documents, one of them a `.docx` that is not a zip, at one
    process and at three: the same lines, in the corpus's order, and
    the same verdict. In order is the property that keeps a stalled run
    readable — the document being waited on is the one after the last
    line printed, as it was serially."""
    for i, text in enumerate(["one", "two", "three", "four"]):
        _docx(tmp_path / f"p{i}.docx", f"a paragraph numbered {text}")
    (tmp_path / "p4.docx").write_bytes(b"PK\x03\x04 and no central directory")
    said = {}
    for jobs in (1, 3):
        monkeypatch.setattr("sys.argv", ["sweep.py", str(tmp_path),
                                         "--jobs", str(jobs)])
        assert SWEEP.main() == 0
        said[jobs] = _verdict(capsys.readouterr().out)

    assert said[3] == said[1]
    lines, verdict = said[3]
    assert [line.split()[2] for line in lines] == [
        f"p{i}.docx" for i in range(5)]
    assert "NOT A DOCUMENT" in lines[4]
    assert "SWEPT 4 documents, SKIPPED 1 not a document" in verdict


def test_a_routine_that_raises_in_a_worker_is_a_FAILURE(monkeypatch,
                                                         tmp_path):
    """What the worker hands back for a routine that raised: the name,
    the traceback, `FAIL` in its row — and the routines after it still
    run, as they did serially."""
    _docx(tmp_path / "p.docx", "prose")

    def broken() -> object:
        raise ValueError("the routine's own fault")

    monkeypatch.setattr(SWEEP, "routines", lambda blob: {
        "first": lambda: 3, "broken": broken, "last": lambda: 7})

    swept = SWEEP._sweep_job(str(tmp_path / "p.docx"))

    assert swept["opened"] == "ok"
    assert swept["row"] == {"first": 3, "broken": "FAIL", "last": 7}
    assert [name for name, _ in swept["failures"]] == ["broken"]
    assert "the routine's own fault" in swept["failures"][0][1]
    assert set(swept["ms"]) == {"first", "broken", "last"}


def test_a_file_that_cannot_be_read_is_a_FAILURE_not_a_skip(tmp_path,
                                                            capsys):
    """Only a zip with no central directory is skipped. A file that is
    not there is a failure of `open`, and the gate exits 1 on it."""
    gone = tmp_path / "gone.docx"

    swept = SWEEP._sweep_job(str(gone))
    code = SWEEP.sweep([gone], slow_ms=250.0)

    assert swept["opened"] == "unreadable"
    assert code == 1
    out = capsys.readouterr().out
    assert "UNREADABLE" in out
    assert "gone.docx :: open" in out


def test_a_worker_that_DIES_fails_the_gate_and_says_how_to_find_it(
        monkeypatch, capsys, tmp_path):
    """A crash below Python takes the worker with it, and the pool
    cannot say which document it held. Exit 1, and the instruction that
    names the document: the serial sweep stops on it."""
    from concurrent.futures.process import BrokenProcessPool

    _docx(tmp_path / "p.docx", "prose")
    first = SWEEP._sweep_job(str(tmp_path / "p.docx"))

    def dies(paths, jobs):
        yield first
        raise BrokenProcessPool("a child process terminated abruptly")

    monkeypatch.setattr(SWEEP, "_swept", dies)

    code = SWEEP.sweep([tmp_path / "p.docx"] * 3, slow_ms=250.0, jobs=3)

    assert code == 1
    out = capsys.readouterr().out
    assert "a worker process died" in out
    assert "--jobs 1" in out


@pytest.mark.timeout(60)
def test_a_job_that_never_reaches_a_worker_RAISES_and_leaves_none(
        monkeypatch, tmp_path):
    """The first version's hang. A job that cannot be pickled never
    reaches a worker, and `shutdown(wait=True)` after it joined a pool
    of live, idle workers forever — the test run ended only at
    pytest-timeout, and the workers outlived it. Now the error comes
    back at once and no worker is left behind."""
    monkeypatch.delitem(sys.modules, "sweep")
    for i in range(3):
        _docx(tmp_path / f"p{i}.docx", "prose")

    with pytest.raises(pickle.PicklingError):
        SWEEP.sweep(sorted(tmp_path.glob("*.docx")), slow_ms=250.0, jobs=3)

    deadline = time.monotonic() + 10
    while multiprocessing.active_children() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert multiprocessing.active_children() == []


@pytest.mark.parametrize("cpus", [16, 7, 5, 3, 1, None])
def test_the_default_pool_leaves_part_of_the_machine_free(
        monkeypatch, capsys, cpus):
    """Three quarters of the logical CPUs, never none: 12 of 16 is the
    measured best on the machine that runs the gate (68 s at 6 workers,
    47 s at 12, over 480 documents), and a quarter stays for whoever is
    using it. `--help` says the number, so a run is never a guess."""
    monkeypatch.setattr(os, "cpu_count", lambda: cpus)
    fresh = _sweep()
    jobs = fresh.DEFAULT_JOBS
    assert jobs >= 1
    if cpus and cpus >= 4:
        assert jobs < cpus
    if cpus == 16:
        assert jobs == 12

    monkeypatch.setattr("sys.argv", ["sweep.py", "--help"])
    with pytest.raises(SystemExit):
        fresh.main()
    assert f"default {jobs})" in " ".join(capsys.readouterr().out.split())


# --- findings: what an audit change does to the corpus ------------------


def _linked(path: pathlib.Path, *anchors: str) -> None:
    """A document whose links point at bookmarks it does not hold."""
    body = "".join(
        para(f'<w:hyperlink w:anchor="{a}">{run(a)}</w:hyperlink>',
             pid=f"{i + 1:08X}")
        for i, a in enumerate(anchors))
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", document(body))


def test_findings_are_recorded_per_audit_as_kind_and_subject(tmp_path):
    _linked(tmp_path / "p.docx", "Smith2020", "Jones2011", "Table3")
    found = SWEEP.findings_of((tmp_path / "p.docx").read_bytes())

    assert set(found) == set(SWEEP.AUDITS)
    broken = {s for k, s in found["citations"] if k == "BROKEN LINK"}
    assert broken == {"Smith2020", "Jones2011", "Table3"}
    assert found["citations"] == sorted(found["citations"])


@pytest.mark.parametrize(("subject", "expected"), [
    ("Table3", "exhibit"), ("figure2txt", "exhibit"),
    ("TableA7txt", "exhibit"),
    ("Denisova2012", "author-year key"), ("OBrien2015txt", "author-year key"),
    ("Jackson2009a", "author-year key"),
    ("Meltzer and Richard 1981", "in-text citation"),
    ("Shorrocks (1978)", "in-text citation"),
    ("WB_WDI", "other"), ("Arpino_text", "other"), ("Wikipedia", "other"),
    # authors whose names BEGIN with an exhibit word (review 2026-10-08)
    ("Figlio2010", "author-year key"), ("Boxell2017txt", "author-year key"),
    ("Mapp2015", "author-year key"), ("Chartier2019", "author-year key"),
    ("Panelli2004", "author-year key"), ("Eqbal2012", "author-year key"),
    # and in any script
    ("Mühlbach2020", "author-year key"), ("Иванов2019txt", "author-year key"),
    ("Tables1", "exhibit"), ("Section3_text", "exhibit"), ("Figlio", "other"),
])
def test_a_subject_has_a_shape(subject, expected):
    assert SWEEP.shape(subject) == expected


_HIDDEN_VIEW = ('<w:settings xmlns:w="http://schemas.openxmlformats.org/'
                'wordprocessingml/2006/main"><w:revisionView w:markup="0"/>'
                "</w:settings>")


@pytest.mark.parametrize("settings", [_HIDDEN_VIEW, None],
                         ids=["hidden", "no settings"])
def test_a_file_that_opens_with_its_markup_HIDDEN_is_a_finding(tmp_path,
                                                               settings):
    """The list that took a hand-written scan on 2026-11-25 (128 of
    3,113 files on this machine). A record now carries it by path."""
    with zipfile.ZipFile(tmp_path / "v.docx", "w") as zf:
        zf.writestr("word/document.xml", document(para(run("Body."))))
        if settings:
            zf.writestr("word/settings.xml", settings)
    blob = (tmp_path / "v.docx").read_bytes()

    found = SWEEP.findings_of(blob)["view"]

    assert found == ([["HIDDEN MARKUP", '<w:revisionView w:markup="0"/>']]
                     if settings else [])
    assert SWEEP.routines(blob)["hygiene.hidden_markup"]() is bool(settings)


def test_crossrefs_findings_read_the_NOTES_as_the_command_does(tmp_path):
    """A work cited only in a footnote keeps its bookmark there. Read
    from the body alone, its entry's link is DANGLING — a finding
    `docxkit crossrefs --audit` never reports."""
    note_mark = ('<w:bookmarkStart w:id="9" w:name="Ng2001txt"/>'
                 '<w:bookmarkEnd w:id="9"/>')
    body = para(f'<w:hyperlink w:anchor="Ng2001txt">{run("Ng")}'
                "</w:hyperlink>")
    notes = (f'<w:footnotes {NS}><w:footnote w:id="2">'
             f"{para(note_mark + run('Ng (2001).'))}</w:footnote>"
             "</w:footnotes>")
    with zipfile.ZipFile(tmp_path / "n.docx", "w") as zf:
        zf.writestr("word/document.xml", document(body))
        zf.writestr("word/footnotes.xml", notes)

    found = SWEEP.findings_of((tmp_path / "n.docx").read_bytes())

    assert ["DANGLING", "Ng2001txt"] not in found["crossrefs"], found


def test_a_document_is_keyed_under_its_ROOT_however_it_was_spelled(tmp_path):
    corpus = tmp_path / "corpus"
    (corpus / "sub").mkdir(parents=True)
    doc = corpus / "sub" / "paper.docx"
    spellings = [str(corpus), str(corpus).replace("\\", "/"),
                 str(tmp_path / "corpus" / "sub" / "..")]

    keys = {SWEEP.document_key(doc, [root]) for root in spellings}

    assert keys == {"sub/paper.docx"}


def test_with_several_roots_the_ROOT_name_keeps_two_papers_apart(tmp_path):
    for name in ("alpha", "beta", "gamma"):
        (tmp_path / name).mkdir()
    roots = [tmp_path / n for n in ("alpha", "beta", "gamma")]

    keys = [SWEEP.document_key(root / "paper.docx", roots) for root in roots]

    assert keys == ["alpha/paper.docx", "beta/paper.docx",
                    "gamma/paper.docx"]


def _record(commit: str, **docs: object) -> dict[str, object]:
    return {"commit": commit, "documents": docs}


def test_a_diff_counts_what_went_and_what_came_by_document():
    """Three findings at the start; one goes, two come, one stays — and
    a document present only AFTER is counted out loud, not diffed."""
    before = _record("aaa", a={"citations": [["BROKEN LINK", "Smith2020"],
                                             ["BROKEN LINK", "Table3"]],
                               "crossrefs": [], "lint": []},
                     b={"citations": [["ORPHAN REF", "Jones2011"]],
                        "crossrefs": [], "lint": []})
    after = _record("bbb", a={"citations": [["BROKEN LINK", "Smith2020"]],
                              "crossrefs": [["UNLINKED", "Table3"]],
                              "lint": []},
                    b={"citations": [["ORPHAN REF", "Jones2011"],
                                     ["ORPHAN REF", "Jones2011"]],
                       "crossrefs": [], "lint": []},
                    c={"citations": [["ORPHAN REF", "Ng2001"]] * 7,
                       "crossrefs": [], "lint": []})

    delta = SWEEP.diff_findings(before, after)

    assert [k for _, k in delta["gone"]] == [
        ("citations", "BROKEN LINK", "Table3")]
    assert sorted(k for _, k in delta["new"]) == [
        ("citations", "ORPHAN REF", "Jones2011"),   # a DUPLICATE is new
        ("crossrefs", "UNLINKED", "Table3")]
    assert delta["changed"] == 2
    assert delta["only"] == 1


def test_a_diff_prints_the_commits_the_kinds_and_the_shapes(capsys):
    before = _record("aaa", a={"citations": [["BROKEN LINK", "Table3"]] * 3
                               + [["BROKEN LINK", "Smith2020"]] * 5,
                               "crossrefs": [], "lint": []})
    after = _record("bbb", a={"citations": [], "crossrefs": [], "lint": []})

    SWEEP.diff_findings(before, after)

    out = capsys.readouterr().out
    assert "aaa -> bbb" in out
    assert "GONE 8   NEW 0" in out
    assert "author-year key 5, exhibit 3" in out


def test_an_error_that_changes_is_reported_not_diffed(capsys):
    before = _record("a", d="ERROR KeyError: 'word/document.xml'")
    after = _record("b", d={"citations": [["BROKEN LINK", "X2020"]] * 5,
                            "crossrefs": [], "lint": []})

    delta = SWEEP.diff_findings(before, after)

    assert delta["new"] == [] and len(delta["errors"]) == 1
    assert "ERROR CHANGED d" in capsys.readouterr().out


@pytest.mark.parametrize("jobs", [1, 3])
def test_findings_end_to_end_record_then_diff(monkeypatch, capsys, tmp_path,
                                              jobs):
    """Record, change the corpus, record again with --diff: the delta is
    the change. `jobs=3` runs the worker processes, which must be able
    to import the job by name — so this module IS `sweep` for the test.

    A broken link is two findings, one per audit: citations' BROKEN LINK
    and crossrefs' DANGLING. Each is the right answer for its own audit.
    """
    monkeypatch.syspath_prepend(str(ROOT / "tools"))
    monkeypatch.setitem(sys.modules, "sweep", SWEEP)
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for i, anchors in enumerate([("A2001",), ("B2002", "C2003"),
                                 ("D2004", "E2005", "F2006")]):
        _linked(corpus / f"p{i}.docx", *anchors)
    before, after = tmp_path / "before.json", tmp_path / "after.json"

    monkeypatch.setattr("sys.argv", ["sweep.py", str(corpus), "--findings",
                                     str(before), "--jobs", str(jobs)])
    assert SWEEP.main() == 0
    record = SWEEP._load(before)
    assert sorted(record["documents"]) == ["p0.docx", "p1.docx", "p2.docx"]
    assert record["commit"]

    _linked(corpus / "p1.docx", "B2002")
    monkeypatch.setattr("sys.argv", ["sweep.py", str(corpus), "--findings",
                                     str(after), "--diff", str(before),
                                     "--jobs", str(jobs)])
    capsys.readouterr()
    assert SWEEP.main() == 0
    out = capsys.readouterr().out
    assert "3 documents compared, 1 changed" in out
    assert "GONE 2   NEW 0" in out
    assert "citations BROKEN LINK" in out and "crossrefs DANGLING" in out
    assert "'C2003'" in out

    monkeypatch.setattr("sys.argv", ["sweep.py", "--diff", str(before),
                                     str(after)])
    assert SWEEP.main() == 0
    assert "GONE 2   NEW 0" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ["--diff", "before.json"],                       # nothing to compare
    ["--diff", "a.json", "b.json", "c.json"],
    ["--diff", "a.json", "b.json", "--findings", "c.json"],
])
def test_a_diff_that_cannot_mean_anything_is_refused(monkeypatch, argv):
    monkeypatch.setattr("sys.argv", ["sweep.py", *argv])
    with pytest.raises(SystemExit) as exc:
        SWEEP.main()
    assert exc.value.code == 2


# --- the cache: unchanged documents under unchanged code ----------------

def _run(monkeypatch, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.setattr("sys.argv", ["sweep.py", *argv])
    capsys.readouterr()
    code = SWEEP.main()
    return code, capsys.readouterr().out


def _marked_off(out: str) -> tuple[list[str], str]:
    """A run's lines and verdict with the cache's own words taken out."""
    lines, verdict = _verdict(out.replace("  (cached)", ""))
    return lines, re.sub(r" \(\d+ unchanged, from the cache\)", "", verdict)


@pytest.mark.parametrize("jobs", ["1", "3"])
def test_a_second_sweep_REMEMBERS_and_says_how_many(monkeypatch, capsys,
                                                    tmp_path, _cache, jobs):
    """Three documents and one that is not a zip, swept twice under one
    code version: the second run reads none of the three, says so on the
    count line, and otherwise says what the first said. The one that is
    not a document is skipped LIVE both times."""
    for i, text in enumerate(["seven", "five", "three"]):
        _docx(tmp_path / f"p{i}.docx", f"a paragraph numbered {text}")
    (tmp_path / "p3.docx").write_bytes(b"PK\x03\x04 and no central directory")

    code, first = _run(monkeypatch, capsys, str(tmp_path), "--jobs", jobs)
    assert code == 0 and "(cached)" not in first
    assert "SWEPT 3 documents, SKIPPED 1 not a document" in first

    code, second = _run(monkeypatch, capsys, str(tmp_path), "--jobs", jobs)
    assert code == 0
    assert ("SWEPT 3 documents (3 unchanged, from the cache), "
            "SKIPPED 1 not a document") in second
    assert second.count("  (cached)") == 3
    assert _marked_off(second) == _marked_off(first)


def test_a_document_that_CHANGED_is_read_again(monkeypatch, capsys,
                                               tmp_path, _cache):
    for i, text in enumerate(["seven", "five", "three"]):
        _docx(tmp_path / f"p{i}.docx", f"a paragraph numbered {text}")
    _run(monkeypatch, capsys, str(tmp_path), "--jobs", "1")

    _docx(tmp_path / "p1.docx", "the author saved it again")
    _, out = _run(monkeypatch, capsys, str(tmp_path), "--jobs", "1")

    assert "(2 unchanged, from the cache)" in out
    lines = [ln for ln in out.splitlines() if ln.startswith("[")]
    assert ["(cached)" in ln for ln in lines] == [True, False, True]


def test_the_same_bytes_under_ANOTHER_name_are_the_same_document(
        monkeypatch, capsys, tmp_path, _cache):
    """Keyed on the bytes: a copy is remembered, and reported under its
    own name."""
    _docx(tmp_path / "a.docx", "one paragraph")
    _run(monkeypatch, capsys, str(tmp_path), "--jobs", "1")
    (tmp_path / "b.docx").write_bytes((tmp_path / "a.docx").read_bytes())

    _, out = _run(monkeypatch, capsys, str(tmp_path), "--jobs", "1")

    assert "(2 unchanged, from the cache)" in out
    assert [ln.split()[2] for ln in out.splitlines()
            if ln.startswith("[")] == ["a.docx", "b.docx"]


def test_a_FAILURE_is_never_remembered(monkeypatch, tmp_path, _cache):
    """A routine that raised runs again on every sweep: a failure read
    out of a cache is one nobody can reproduce by fixing the code."""
    _docx(tmp_path / "p.docx", "prose")
    calls: list[int] = []

    def broken() -> object:
        calls.append(1)
        raise ValueError("the routine's own fault")

    monkeypatch.setattr(SWEEP, "routines", lambda blob: {
        "first": lambda: 3, "broken": broken})
    print(SWEEP.cache_open())

    for _ in range(2):
        swept = SWEEP._sweep_job(str(tmp_path / "p.docx"))
        assert not swept["cached"]
        assert [name for name, _ in swept["failures"]] == ["broken"]
    assert len(calls) == 2


def test_a_row_comes_back_EXACTLY_as_it_went(monkeypatch, tmp_path, _cache):
    """`wordcount.count` and `revisions.counts` return tuples, and JSON
    has none. The live row is made plain first, so read and remembered
    are equal — and a result JSON would alter is not kept at all."""
    _docx(tmp_path / "p.docx", "prose")
    monkeypatch.setattr(SWEEP, "routines", lambda blob: {
        "counts": lambda: (3, (5, 7)), "names": lambda: {"a": ("b",)}})
    SWEEP.cache_open()

    live = SWEEP._sweep_job(str(tmp_path / "p.docx"))
    kept = SWEEP._sweep_job(str(tmp_path / "p.docx"))

    assert live["row"] == {"counts": [3, [5, 7]], "names": {"a": ["b"]}}
    assert not live["cached"] and kept["cached"]
    assert kept["row"] == live["row"]
    blob = (tmp_path / "p.docx").read_bytes()
    assert not SWEEP.cache_put("other", blob, {"a": (1, 2)})
    assert not SWEEP.cache_put("other", blob, {3: "an int key"})
    assert SWEEP.cache_get("other", blob) is None


def test_no_cache_runs_everything_and_keeps_nothing(monkeypatch, capsys,
                                                    tmp_path, _cache):
    _docx(tmp_path / "p.docx", "prose")

    for _ in range(2):
        _, out = _run(monkeypatch, capsys, str(tmp_path), "--jobs", "1",
                      "--no-cache")
        assert "cache off" in out and "from the cache" not in out
        # `--no-cache` wrote `off` into the environment; the next run of
        # this loop is a new process in life, and a new setting here.
        monkeypatch.setenv(SWEEP.CACHE_ENV, str(_cache))
    assert not any(_cache.rglob("*.json"))


def test_the_code_signature_moves_with_ANY_file_of_the_package(tmp_path):
    """Coarse on purpose: one hash of the whole package, so no edit can
    be answered for by a result made before it."""
    package = tmp_path / "src" / "docxkit"
    (package / "revision").mkdir(parents=True)
    (package / "edit.py").write_text("A = 3\n", encoding="utf-8")
    (package / "revision" / "_losses.py").write_text("B = 5\n",
                                                     encoding="utf-8")
    (package / "data.xsl").write_text("<x/>", encoding="utf-8")
    was = SWEEP.code_signature(tmp_path)
    assert SWEEP.code_signature(tmp_path) == was

    seen = {was}
    for name, text in [("revision/_losses.py", "B = 7\n"),
                       ("data.xsl", "<y/>"), ("new.py", "")]:
        (package / name).write_text(text, encoding="utf-8")
        seen.add(SWEEP.code_signature(tmp_path))
    assert len(seen) == 4

    (package / "edit.py").rename(package / "edit2.py")
    assert SWEEP.code_signature(tmp_path) not in seen


def test_results_under_ANOTHER_code_version_are_not_read(monkeypatch,
                                                        tmp_path, _cache):
    _docx(tmp_path / "p.docx", "prose")
    SWEEP.cache_open()
    assert not SWEEP._sweep_job(str(tmp_path / "p.docx"))["cached"]
    assert SWEEP._sweep_job(str(tmp_path / "p.docx"))["cached"]

    monkeypatch.setenv(SWEEP._SIGNATURE_ENV, "an-edit-later")

    assert not SWEEP._sweep_job(str(tmp_path / "p.docx"))["cached"]


def test_old_code_versions_are_PRUNED_oldest_first(monkeypatch, _cache):
    for age, name in enumerate(["v7", "v5", "v3", "v2", "v1"]):
        (_cache / name).mkdir()
        when = 1_000_000 - age * 100
        os.utime(_cache / name, (when, when))
    monkeypatch.setattr(SWEEP, "code_signature", lambda: "now")

    SWEEP.cache_open()

    assert SWEEP.KEEP_SIGNATURES == 4
    assert sorted(p.name for p in _cache.iterdir()) == [
        "now", "v3", "v5", "v7"]


def test_a_torn_cache_file_is_a_document_that_RUNS(tmp_path, _cache):
    _docx(tmp_path / "p.docx", "prose")
    SWEEP.cache_open()
    SWEEP._sweep_job(str(tmp_path / "p.docx"))
    (kept,) = _cache.rglob("*.json")
    kept.write_text('{"result": {"text.fin', encoding="utf-8")

    assert not SWEEP._sweep_job(str(tmp_path / "p.docx"))["cached"]
    assert SWEEP._sweep_job(str(tmp_path / "p.docx"))["cached"]


def test_findings_are_remembered_the_same_way(monkeypatch, tmp_path, _cache):
    _docx(tmp_path / "p.docx", "prose")
    calls: list[int] = []
    real = SWEEP.findings_of

    def counted(blob: bytes) -> object:
        calls.append(1)
        return real(blob)

    monkeypatch.setattr(SWEEP, "findings_of", counted)
    SWEEP.cache_open()

    first = SWEEP._findings_job(str(tmp_path / "p.docx"))
    second = SWEEP._findings_job(str(tmp_path / "p.docx"))

    assert first == second and isinstance(first[1], dict)
    assert len(calls) == 1
