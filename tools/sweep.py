r"""Run every read-only docxkit routine over a corpus of real manuscripts.

    python tools/sweep.py [<root> ...] [--limit N] [--slow MS] [--jobs N]
    python tools/sweep.py [<root> ...] --findings after.json [--diff before.json]
    python tools/sweep.py --diff before.json after.json

A unit suite on synthetic fixtures proves the rules; this proves they
survive contact with documents nobody wrote them for — Russian
methodology papers, hand-authored redlines, forty-version histories.
Every routine is read-only and each file is copied to TEMP first, so a
sweep can never touch a manuscript.

Reports, in order of what is worth acting on:
  FAILED      a routine raised — a bug, unless the file is not a docx
  ANOMALY     it returned something implausible (a paper with no
              paragraphs, captions but no figures, citations but no
              reference list)
  SLOW        operations above the --slow threshold

**What did a change to an audit do to the corpus?** ``--findings OUT``
runs the AUDITS instead of the routines — citations, crossrefs, lint —
and records each document's (kind, subject) findings, with the commit
they were made at. Record once at each version; ``--diff BEFORE`` prints
what went and what came, by audit and kind, with the shape of the names
involved (exhibit, author-year key, in-text citation) and the documents.
It exits 0 whatever it finds: it is a measurement, not a gate, and
"how many findings may a change move?" has no right number.

``--jobs N`` (default: three quarters of the logical CPUs, 12 of 16
here) runs the documents in N processes, in both modes. The routine
sweep — the GATE — ran one document at a time until 2026-12-15, while
``--findings`` already had the pool: about a second a document over a
corpus of thousands was 33 minutes of a chain whose every other gate
together is under two (2026-12-12), with one core of sixteen busy.
``--jobs 1`` is the serial sweep, for a run whose worker process died
and has to name the document that killed it.

**For everyday runs, sample.** ``DOCXKIT_CORPUS_LIMIT=480`` sweeps a
strided 480 documents in about 50 s; the whole corpus (3,198 documents
on 2026-12-15) takes about six minutes and belongs before a push. A
defect only an unsampled document shows is then found at the push, not
on every run: later, never missed.

**Where the corpus is.** With no roots on the command line this reads
``DOCXKIT_CORPUS`` — one or more directories, separated the way the
platform separates ``PATH``. Unset, the sweep SKIPS (exit 3) and says
so, because there is no corpus to sweep and pretending otherwise is
worse than not running: this is the gate whose whole subject is
documents nobody anticipated, and a green line over zero of them reads
exactly like a green line over 347.

Wired into ``tools/gates.py`` on 2026-08-30. Until then it was a
documented tool bound to nothing — CONTRIBUTING said "run it before a
release" and no chain, workflow or gate ever did, which is the shape the
curated mutations were in until 2026-08-27. CI cannot run it (there is
no corpus on a runner and a checkout cannot carry one), so the local
chain is the only place it can live.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import io
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import traceback
import zipfile
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docxkit import (
    citations,
    comments,
    compare,
    crossrefs,
    equations,
    figures,
    footnotes,
    house,
    hygiene,
    lint,
    refstyle,
    renumber,
    revisions,
    sections,
    tables,
    tracked,
    wordcount,
)
from docxkit.console import utf8_stdout
from docxkit.errors import AnchorError
from docxkit.testing import read_bytes

SKIP = re.compile(r"~\$|backup|_old|_pre_|\.tmp|userbackup|bak_",
                  re.IGNORECASE)

#: One maths run, whole.
_MATH_RUN_RE = re.compile(r"<m:r\b[^>]*(?<!/)>.*?</m:r>", re.DOTALL)


# --- the cache: a document nobody changed, under code nobody changed ----
#
# The gate was 340 s of a 486 s chain on 2026-12-20 (3,271 documents),
# and most runs of it re-read documents that had not changed with code
# that had not changed either: a second chain after a test-only commit,
# a push after the chain that preceded it. A result is kept under TWO
# hashes and nothing else:
#
# * the document's BYTES — not its path, size or mtime. OneDrive rewrites
#   mtimes and a paper is saved under the same name daily; the routines
#   take the bytes and nothing else, so the bytes are the whole input;
# * the CODE — every file of the package, this file, the interpreter and
#   every installed distribution's version. Coarse on purpose: "which
#   routine reads which module" is a claim nobody can keep true, and a
#   cache keyed on it would answer for code it never ran. Any edit under
#   `src` therefore empties the cache, which is right: a gate over
#   changed code has to run.
#
# Only a CLEAN result is kept. A routine that raised, a file that would
# not open, a zip that is not one: those run again every time, so a
# failure is always a live one and a locked file is always re-tried.
# The count line says how many came from the cache, because `ok` over
# 3,000 documents read and `ok` over 3,000 remembered are different
# sentences. `--no-cache` (or `DOCXKIT_SWEEP_CACHE=off`) runs everything.

#: Where the cache lives, or `off`. Outside the tree: it is derived, it
#: is large, and it describes manuscripts.
CACHE_ENV = "DOCXKIT_SWEEP_CACHE"

#: The parent's code signature, handed to the workers. Computed ONCE,
#: before the pool starts: a worker that hashed the tree for itself
#: could hash an edit made after the code it runs was imported.
_SIGNATURE_ENV = "_DOCXKIT_SWEEP_SIGNATURE"

#: How many code versions' results are kept. Each is a directory of one
#: small file per document; a branch being worked on makes one per edit.
KEEP_SIGNATURES = 4


def cache_root() -> Path | None:
    """The cache directory, or None when the cache is off."""
    raw = os.environ.get(CACHE_ENV, "").strip()
    if raw.lower() in {"off", "0", "no", "none"}:
        return None
    if raw:
        return Path(raw)
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".cache")
    return Path(base) / "docxkit" / "sweep-cache"


def code_signature(repo: Path | None = None) -> str:
    """One hash of everything that decides a result but the document."""
    repo = repo or Path(__file__).resolve().parents[1]
    digest = hashlib.sha256(sys.version.encode())
    for dist in sorted(f"{d.metadata['Name']}=={d.version}"
                       for d in importlib.metadata.distributions()):
        digest.update(dist.encode())
    package = repo / "src" / "docxkit"
    files = sorted(p for p in package.rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts)
    for path in [*files, Path(__file__).resolve()]:
        digest.update(path.name.encode() if path.parent != package
                      and package not in path.parents
                      else path.relative_to(package).as_posix().encode())
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()[:24]


def _cache_file(kind: str, blob: bytes) -> Path | None:
    root, signature = cache_root(), os.environ.get(_SIGNATURE_ENV, "")
    if root is None or not signature:
        return None
    return (root / signature / kind
            / f"{hashlib.sha256(blob).hexdigest()}.json")


def cache_get(kind: str, blob: bytes) -> Any:
    """What `kind` found in these bytes under this code, or None."""
    path = _cache_file(kind, blob)
    if path is None:
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))["result"]
    except (OSError, ValueError, KeyError, TypeError):
        # Absent, torn or foreign: the document simply runs.
        return None


def cache_put(kind: str, blob: bytes, result: object) -> bool:
    """Keep `result`, if JSON hands back exactly what went in.

    A row holding a tuple would come back a list, and the cached run
    would then differ from the live one in a way nothing announces. Such
    a result is not kept, and its document runs every time.
    """
    path = _cache_file(kind, blob)
    if path is None:
        return False
    try:
        text = json.dumps({"result": result}, ensure_ascii=False)
        if json.loads(text)["result"] != result:
            return False
        path.parent.mkdir(parents=True, exist_ok=True)
        # Written beside and renamed: two sessions on one corpus is the
        # ordinary case, and a reader must never meet half a file.
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, TypeError, ValueError):
        return False
    return True


def cache_open(*, enabled: bool = True) -> str:
    """Switch the cache on for this run and its workers; say where.

    Returns the line to print. Older code versions' results are pruned
    here, oldest first, down to :data:`KEEP_SIGNATURES`.
    """
    if not enabled:
        os.environ[CACHE_ENV] = "off"
    root = cache_root()
    if root is None:
        os.environ.pop(_SIGNATURE_ENV, None)
        return "  (cache off: every document runs)"
    signature = code_signature()
    os.environ[_SIGNATURE_ENV] = signature
    try:
        (root / signature).mkdir(parents=True, exist_ok=True)
        os.utime(root / signature)
        kept = sorted((p for p in root.iterdir() if p.is_dir()),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        for stale in kept[KEEP_SIGNATURES:]:
            shutil.rmtree(stale, ignore_errors=True)
    except OSError as exc:
        os.environ.pop(_SIGNATURE_ENV, None)
        return f"  (cache unusable, every document runs: {exc})"
    return f"  (cache: {root / signature})"


Routine = Callable[[], object]
#: A findings record as `--findings` writes it: the commit, and per
#: document either {audit: [[kind, subject], ...]} or an error string.
Record = dict[str, Any]


def _self_diff(raw: dict[str, bytes]) -> int:
    """Gated differences between a document and itself — always 0.

    `compare.GATED` rather than a tuple of the same four names spelled
    out here: two copies would be two answers to "did anything change?".
    """
    doc = compare.load_parts(raw)
    report = compare.compare_docs(doc, doc)
    return sum(len(report[k]) for k in compare.GATED)


def routines(blob: bytes) -> dict[str, Routine]:
    """Every read-only routine, as name -> callable."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = set(z.namelist())
        raw = {n: z.read(n) for n in names}
    doc = raw["word/document.xml"].decode("utf-8")
    foot = raw.get("word/footnotes.xml", b"").decode("utf-8")

    return {
        "lint": lambda: len(lint.lint_parts(dict(raw))),
        "text.final": lambda: len(revisions.text(doc, revisions.FINAL)),
        "text.original": lambda: len(revisions.text(doc, revisions.ORIGINAL)),
        "revisions.counts": lambda: revisions.counts(doc),
        "revisions.spans": lambda: len(revisions.spans(doc)),
        "tables.read_all": lambda: len(tables.read_all(doc)),
        "figures.find_all": lambda: len(figures.find_all(doc)),
        "figures.shared": lambda: sum(
            1 for v in figures.shared_relationships(doc).values() if v > 1),
        # the template a new section is built from: the last section as
        # it stands, without a tracked change's old properties (review,
        # 2026-12-15). Reached by no oracle until that change.
        "figures.section_properties": lambda: _section_template(doc),
        "equations.all": lambda: len(equations.equations(doc)),
        "equations.display": lambda: len(equations.display_equations(doc)),
        # The structure readers the winter review changed and no oracle
        # ran (2026-12-20): the section and exhibit numbering audits,
        # the displays Word will lay out inline, the maths vocabulary,
        # and every equation as LaTeX and by the face of its runs.
        "sections.audit": lambda: _section_audit(dict(raw)),
        "renumber.audit": lambda: sum(
            len(renumber.audit_parts(dict(raw), label))
            for label in ("Table", "Figure")),
        "equations.inline_display": lambda: len(
            equations.inline_display(doc)),
        "equations.symbols": lambda: "".join(
            sorted(equations.document_symbols(doc))),
        "equations.latex": lambda: _latex_size(doc),
        "equations.faces": lambda: _faces(doc),
        "citations.find": lambda: sum(
            len(citations.find_citations(p))
            for p in revisions.text(doc, revisions.FINAL)),
        "citations.refs": lambda: len(
            citations.references(revisions.text(doc, revisions.FINAL))),
        "citations.audit": lambda: len(citations.audit_links(dict(raw))[0]),
        # the repairs the audit's findings propose; reached by no oracle
        # until LATE MARKER gave it a new line (2026-11-19)
        "citations.plan": lambda: len(
            citations.repair_plan(dict(raw)).splitlines()),
        "refstyle.audit": lambda: len(refstyle.audit(dict(raw)).issues),
        "crossrefs.captions": lambda: len(crossrefs.find_captions(doc)),
        "crossrefs.linked": lambda: len(crossrefs.audit(doc)["linked"]),
        "crossrefs.dangling": lambda: len(
            crossrefs.audit(doc)["dangling"]),
        "comments.read_all": lambda: len(comments.read_all(dict(raw))),
        # A document against ITSELF must report nothing. It is the cheapest
        # false-positive gate the authoritative diff has: the day headers,
        # footers and endnotes were included, this caught a Word-written
        # endnotes.xml holding only separator entries being reported as a
        # whole part gained.
        "compare.self": lambda: _self_diff(dict(raw)),
        # media a document "renamed" against ITSELF — always none; it is
        # what reaches the drawing pairing `revision ingest` reads
        "compare.renamed_self": lambda: len(
            compare.renamed_media(dict(raw), dict(raw))),
        # A redline in the corpus whose bookmark sits only on INSERTED
        # text next to a deleted copy — the shape `tracked.build` repairs
        # (Month_of_birth R19). The document is its own original, so
        # this counts the repairs a build on it would make: 0 on a clean
        # file, and on a redline what the repair would touch.
        "tracked.replant": lambda: len(
            tracked.replant_reinserted_bookmarks(dict(raw), dict(raw))),
        "footnotes.find_all": lambda: len(footnotes.find_all(foot))
        if foot else 0,
        # How many DISTINCT face/size combinations the notes state. A
        # house rule ("footnotes are Times New Roman 10") is a claim
        # about this number being one.
        "footnotes.fonts": lambda: len(footnotes.fonts(foot)) if foot else 0,
        "hygiene.strip": lambda: len(hygiene.strip_parts(dict(raw))),
        # The house typography audit, and what it had to read. Absent
        # until 2026-11-14, so a change to it could not be measured on the
        # corpus: a fix that ADDED 93 findings in 22 of 300 sampled
        # documents went through a scratch script (BACKLOG S4).
        "house.audit": lambda: len(house.audit(dict(raw))),
        "house.scope": lambda: _scope_size(dict(raw)),
        # Two readers `tools/oracle_reach.py` found no oracle running
        # (2026-11-14): whether a redline can be commented, and the
        # characterisation a batch reads first.
        "comments.scaffold": lambda: comments.has_scaffold(dict(raw)),
        # Does the file open with a layer of its markup hidden? A
        # setting no text routine reads (BACKLOG S4, 2026-11-25).
        "hygiene.hidden_markup": lambda: bool(
            hygiene.hidden_markup(dict(raw))),
        # The header/footer map `inspect --furniture` prints and the
        # page view compare's FURNITURE layer diffs (BACKLOG S4,
        # 2026-11-28): slots, slots Word does not print, and references
        # to a part the package lacks.
        "hygiene.furniture": lambda: _furniture_size(dict(raw)),
        "probe": lambda: _probe_size(dict(raw)),
        # The journal-cap buckets. Reached by no oracle until its zone
        # rules changed (BACKLOG S2, 2026-12-14): an appendix opened by a
        # sentence and exhibits read as references moved 788 of 2,042
        # documents, measured by a scratch script this line replaces.
        "wordcount.count": lambda: tuple(
            wordcount.count(dict(raw)).as_dict().values()),
    }


def _section_audit(raw: dict[str, bytes]) -> tuple[int, int]:
    """(mentions read, breaches) of the typed section numbering."""
    report = sections.audit(raw)
    return report.mentions, len(report.breaches)


def _latex_size(doc: str) -> str:
    """Every equation rendered: how many characters, and a hash of them,
    so a change to one glyph of one equation moves the answer."""
    latex = "|".join(equations.to_latex(e.xml)
                     for e in equations.equations(doc))
    return f"{len(latex)}:{zlib.crc32(latex.encode('utf-8')):08x}"


def _faces(doc: str) -> str:
    """How many maths runs are set in each face."""
    faces = Counter(equations.face(r) for e in equations.equations(doc)
                    for r in _MATH_RUN_RE.findall(e.xml))
    return " ".join(f"{k}={faces[k]}" for k in sorted(faces))


def _furniture_size(raw: dict[str, bytes]) -> str:
    slots = hygiene.furniture(raw)
    pages = hygiene.furniture_pages(raw)
    return (f"{len(slots)} slots, {sum(not s.shows for s in slots)} not "
            f"printed, {sum(s.prints == '(missing)' for s in slots)} "
            f"missing; {len(pages)} sections")


def _section_template(doc: str) -> int:
    """The length of the template, or -1 for a body with no section."""
    try:
        return len(figures.section_properties(doc))
    except AnchorError:
        return -1


def _probe_size(raw: dict[str, bytes]) -> int:
    from docxkit.probe import probe  # noqa: PLC0415
    p = probe("sweep.docx", parts=raw)
    return (len(p.exhibits) + len(p.bookmarks) + len(p.sections)
            + sum(p.element_links.values()) + sum(p.field_links.values()))


def _scope_size(raw: dict[str, bytes]) -> int:
    s = house.scope(raw)
    return s.captions + s.notes + s.numbered_equations


#: One document's sweep as a worker hands it back — plain data, so it
#: crosses a process boundary: `path`; how the file `opened` ("ok",
#: "skipped", "unreadable") and `why` when it did not; each routine's
#: result in `row`; the routines that raised, as (name, traceback), in
#: `failures`; and each routine's wall time in `ms`.
Swept = dict[str, Any]


def _plain(value: object) -> object:
    """A routine's result as JSON keeps it: a tuple is a list.

    Applied to the LIVE result, not on the way into the cache, so a
    document read and a document remembered hand back the same row.
    `revisions.counts` and `wordcount.count` return tuples; unconverted,
    :func:`cache_put` refused every row that held one, which was all of
    them (2026-12-20: 300 documents, 0 kept).
    """
    if isinstance(value, (tuple, list)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def _sweep_job(path: str) -> Swept:
    """Every routine over one document.

    Module level, like :func:`_findings_job`, so a worker process can
    import it by name.
    """
    row: dict[str, object] = {}
    failures: list[tuple[str, str]] = []
    ms: dict[str, float] = {}
    swept: Swept = {"path": path, "opened": "ok", "why": "", "row": row,
                    "failures": failures, "ms": ms, "cached": False}
    try:
        blob = read_bytes(path, skip_if_locked=False)
        kept = cache_get("sweep", blob)
        if isinstance(kept, dict):
            swept.update(row=kept, cached=True)
            return swept
        calls = routines(blob)
    except zipfile.BadZipFile as exc:
        # Not a manuscript: a `.docx` with a zip header and no
        # central directory (`SPI_Case-Ezhik-PC.docx`, 2021) made
        # this gate exit 1 on every run that reached it — the
        # permanently-red shape BACKLOG ranks above a wrong answer.
        # Skipped, COUNTED and named, and only this exception: a
        # PermissionError or a raise inside docxkit is still a
        # failure. Skipping `OSError` too would have swallowed the
        # locked-file case the sweep exists to exercise.
        swept.update(opened="skipped", why=str(exc))
        return swept
    except Exception as exc:
        swept.update(opened="unreadable",
                     why=f"{type(exc).__name__}: {exc}")
        return swept
    for name, call in calls.items():
        start = time.perf_counter()
        try:
            row[name] = _plain(call())
        except Exception:
            failures.append((name, traceback.format_exc(limit=3)))
            row[name] = "FAIL"
        ms[name] = (time.perf_counter() - start) * 1000
    if not failures:
        cache_put("sweep", blob, row)
    return swept


def _swept(paths: list[Path], jobs: int) -> Iterator[Swept]:
    """Each document's sweep, in the order given, from `jobs` processes.

    In ORDER, not as they finish, so the per-document lines read as they
    did serially — and when the run stalls, the document it is waiting
    on is still the one after the last line printed.
    """
    names = [str(p) for p in paths]
    if jobs <= 1 or len(names) <= 1:
        yield from map(_sweep_job, names)
        return
    pool = ProcessPoolExecutor(max_workers=min(jobs, len(names)))
    try:
        # One document a task: they run from 20 kB to 5 MB, and a chunk
        # of large ones queued behind one worker is the run's whole tail.
        yield from pool.map(_sweep_job, names, chunksize=1)
    except BaseException:
        # Anything short of a finished run — a raise, a dead worker,
        # Ctrl-C, the caller leaving the loop — KILLS the workers rather
        # than waiting on them. `finally: shutdown(wait=True)` was the
        # first version, and after a job that could not be pickled (so
        # never reached a worker) it hung for good, joining a pool whose
        # workers were alive and idle (CPython 3.15, 2026-12-15).
        pool.kill_workers()
        raise
    pool.shutdown()


def sweep(paths: list[Path], slow_ms: float, jobs: int = 1) -> int:
    failures: list[tuple[Path, str, str]] = []
    skipped: list[Path] = []
    anomalies: list[tuple[Path, str]] = []
    timings: dict[str, list[float]] = defaultdict(list)
    results: dict[Path, dict[str, object]] = {}
    cached = 0

    try:
        for i, swept in enumerate(_swept(paths, jobs), 1):
            path = Path(swept["path"])
            print(f"[{i:3}/{len(paths)}] {path.name[:62]:<62}", end="",
                  flush=True)
            if swept["opened"] == "skipped":
                print(f"  NOT A DOCUMENT ({swept['why']})")
                skipped.append(path)
                continue
            if swept["opened"] == "unreadable":
                print(f"  UNREADABLE ({swept['why'].split(':', 1)[0]})")
                failures.append((path, "open", swept["why"]))
                continue
            row: dict[str, object] = swept["row"]
            failures.extend((path, name, detail)
                            for name, detail in swept["failures"])
            for name, ms in swept["ms"].items():
                timings[name].append(ms)
            results[path] = row
            cached += bool(swept.get("cached"))
            print(f"  paras={row.get('text.final')}"
                  f" tbl={row.get('tables.read_all')}"
                  f" fig={row.get('figures.find_all')}"
                  f" eq={row.get('equations.all')}"
                  f" cite={row.get('citations.find')}"
                  + ("  (cached)" if swept.get("cached") else ""))
            anomalies.extend((path, a) for a in check(row))
    except BrokenProcessPool as exc:
        # A worker died outright — a crash below Python, or the OS
        # killing it — and the pool cannot say which document it held.
        # The serial sweep stops ON that document, so it is the way to
        # name it.
        print(f"\nFAILED: a worker process died ({exc}). Rerun with "
              f"--jobs 1: the serial sweep stops on the document that "
              f"killed it.")
        return 1

    report(failures, skipped, anomalies, timings, results, slow_ms=slow_ms,
           cached=cached)
    return 1 if failures else 0


def check(row: dict[str, object]) -> list[str]:
    """Implausible results — the interesting half of a sweep."""
    out = []
    if row.get("lint") not in (0, "FAIL"):
        out.append(f"lint reports {row['lint']} structural problem(s)")
    if row.get("compare.self") not in (0, "FAIL"):
        out.append(f"compare reports {row['compare.self']} difference(s) "
                   "between the document and ITSELF")
    if row.get("compare.renamed_self") not in (0, "FAIL"):
        out.append(f"{row['compare.renamed_self']} media part(s) read as "
                   "renamed between the document and ITSELF")
    if row.get("text.final") == 0:
        out.append("no paragraphs of text")
    if isinstance(row.get("figures.shared"), int) and row["figures.shared"]:
        out.append(f"{row['figures.shared']} image relationship(s) shared by "
                   "several drawings — replacing one changes them all")
    cites, refs = row.get("citations.find"), row.get("citations.refs")
    if isinstance(cites, int) and isinstance(refs, int) and cites and not refs:
        out.append(f"{cites} citations but no reference list found")
    if row.get("hygiene.strip"):
        out.append(f"{row['hygiene.strip']} stray customXml part(s)")
    return out


def report(failures, skipped, anomalies, timings, results, *,
           slow_ms, cached: int = 0) -> None:
    # The skip count is on the SAME line as the sweep count, so "swept
    # 300, skipped 1" and "swept 1, skipped 300" cannot read alike — a
    # skip path in a gate is the S3 shape, and the count is what keeps
    # it honest.
    # And so is the cache count: unchanged documents under unchanged code
    # were REMEMBERED, not read, and the line a gate shows has to say so.
    print(f"\n{'=' * 72}\nSWEPT {len(results)} documents"
          + (f" ({cached} unchanged, from the cache)" if cached else "")
          + (f", SKIPPED {len(skipped)} not a document" if skipped else ""))
    for path in skipped:
        print(f"  skipped: {path.name} (not a zip — a .docx with no "
              f"central directory)")

    print(f"\nFAILED ({len(failures)})")
    seen = set()
    for path, name, detail in failures:
        key = (name, detail.strip().splitlines()[-1] if detail else "")
        if key in seen:
            continue
        seen.add(key)
        print(f"  {path.name} :: {name}")
        for line in detail.strip().splitlines()[-2:]:
            print(f"      {line.strip()[:110]}")
    if not failures:
        print("  (none)")

    print(f"\nANOMALIES ({len(anomalies)})")
    by_kind: dict[str, list[str]] = defaultdict(list)
    for path, note in anomalies:
        by_kind[re.sub(r"^\d+", "N", note)].append(path.name)
    for kind, names in sorted(by_kind.items(), key=lambda kv: -len(kv[1])):
        print(f"  [{len(names):3}] {kind}")
        for name in names[:3]:
            print(f"          {name[:66]}")
        if len(names) > 3:
            print(f"          ... and {len(names) - 3} more")
    if not anomalies:
        print("  (none)")

    print("\nTIMING (ms per document)")
    print(f"  {'routine':<22} {'median':>8} {'p95':>8} {'max':>8}")
    for name, raw in sorted(timings.items(),
                            key=lambda kv: -statistics.median(kv[1])):
        times = sorted(raw)
        p95 = times[min(len(times) - 1, int(len(times) * 0.95))]
        flag = "  <-- SLOW" if p95 > slow_ms else ""
        print(f"  {name:<22} {statistics.median(times):8.1f} {p95:8.1f} "
              f"{times[-1]:8.1f}{flag}")


# --- findings: what an audit change does to the corpus ------------------
#
# Narrowing an audit rule is measured over the corpus before and after,
# and until 2026-10-08 every measurement was hand-rolled: `_no_backlink`
# over 100 manuscripts, the UNLINKED label rule over 397, the exhibit-
# anchor fix over 1,784. The routines above keep no findings, so they
# cannot answer "which findings did this change remove or add, and in
# which documents" — and on 2026-10-05 the hand-rolled answer is what
# caught a fix's first version ADDING 11,470 findings while removing
# 2,691. Two runs, one at each version, and a diff.

#: The audits whose findings are recorded. Each returns (kind, subject)
#: pairs; `subject` is what the finding is ABOUT — a bookmark, a
#: citation — so the same finding at both versions is the same pair.
AUDITS = ("citations", "crossrefs", "lint", "house", "view", "refstyle")


def findings_of(blob: bytes) -> dict[str, list[list[str]]]:
    """Every audit's findings for one document, sorted, as JSON pairs.

    crossrefs' ``linked`` bucket is the one that is not a finding: it is
    the exhibits that are RIGHT. lint's messages carry no kind of their
    own, so they file under one, with the message as the subject.

    crossrefs reads the notes too, as `docxkit crossrefs --audit` does:
    a work cited only in a footnote keeps its bookmark there, and the
    body alone reports it DANGLING — a finding no reader of the command
    ever sees, recorded on every run (review of 2026-10-08).
    """
    from docxkit._cite_audit import _audit_findings  # noqa: PLC0415

    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        raw = {n: z.read(n) for n in z.namelist()}
    doc = raw["word/document.xml"].decode("utf-8")
    cite, _ = _audit_findings(dict(raw))
    notes = [raw[n].decode("utf-8") for n in
             ("word/footnotes.xml", "word/endnotes.xml") if n in raw]
    xref = crossrefs.audit(doc, also=notes)
    return {
        "citations": sorted([f.kind, f.subject] for f in cite),
        "crossrefs": sorted([kind.upper(), subject]
                            for kind, subjects in xref.items()
                            if kind != "linked" for subject in subjects),
        "lint": sorted(["LINT", m] for m in lint.lint_parts(dict(raw))),
        # A house finding names its paragraph first ("caption 'Table 1':
        # aligned both, not left"), so what follows is the KIND, and
        # `--diff` can say which kind moved, not only how many.
        "house": sorted(_house_finding(m) for m in house.audit(dict(raw))),
        # Which files open with their markup hidden, by path: the list
        # that took a hand-written scan on 2026-11-25 (128 of 3,113). A
        # record answers it; `--diff` says which files gained or lost it.
        "view": ([["HIDDEN MARKUP", hidden]]
                 if (hidden := hygiene.hidden_markup(dict(raw))) else []),
        # The reference list: added 2026-12-11, when the list's ORDER key
        # changed and the routine mode above could only say how many
        # issues each document had. The subject is the entry's own text
        # (the snippet), not the message: an `order` message names the
        # neighbours the entry files between, and those move with the
        # key being measured, so the same entry would read as one
        # finding gone and another come.
        "refstyle": sorted([i.code, i.snippet or i.message]
                           for i in refstyle.audit(dict(raw)).issues),
    }


_DIGITS_RE = re.compile(r"[0-9]+(?:[.][0-9]+)?")


def _house_finding(message: str) -> list[str]:
    """``["HOUSE <kind>", "<subject>"]`` for one `house.audit` sentence."""
    subject, sep, rest = message.partition("': ")
    if not sep:
        return ["HOUSE", message]
    kind = _DIGITS_RE.sub("N", rest.split(" — ")[0])
    return [f"HOUSE {kind}", subject + "'"]


def _findings_job(path: str) -> tuple[str, dict[str, list[list[str]]] | str]:
    """One document's findings, or the error that stopped them.

    Module level, so a worker process can import it by name.
    """
    try:
        blob = read_bytes(path, skip_if_locked=False)
        kept = cache_get("findings", blob)
        if isinstance(kept, dict):
            return path, kept
        found = findings_of(blob)
    except Exception as exc:          # recorded, and diffed
        return path, f"ERROR {type(exc).__name__}: {exc}"
    cache_put("findings", blob, found)
    return path, found


def record_findings(paths: list[Path], out: Path, jobs: int, *,
                    roots: Sequence[str | Path] = ()) -> Record:
    """Run the audits over `paths` and write what they found to `out`.

    The record carries the commit it was made at and whether the tree
    was dirty: a before/after pair is two runs at two versions, and a
    file that cannot say which version it is a measurement of is the
    mistake this exists to prevent.

    Documents are keyed by :func:`document_key` — relative to their
    root — so two records of one corpus meet whichever way the root was
    spelled.
    """
    docs: dict[str, object] = {}
    names = [str(p) for p in paths]
    keys = {name: document_key(Path(name), roots) for name in names}
    if jobs > 1:
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            for i, (path, res) in enumerate(
                    pool.map(_findings_job, names, chunksize=4), 1):
                docs[keys[path]] = res
                _progress(i, len(names))
    else:
        for i, name in enumerate(names, 1):
            path, res = _findings_job(name)
            docs[keys[path]] = res
            _progress(i, len(names))
    record = {"commit": _commit(), "documents": docs}
    out.write_text(json.dumps(record, ensure_ascii=False, indent=0,
                              sort_keys=True), encoding="utf-8")
    errors = sum(isinstance(v, str) for v in docs.values())
    total = sum(len(pairs) for v in docs.values() if isinstance(v, dict)
                for pairs in v.values())
    print(f"\nRECORDED {len(docs)} documents, {total} findings, "
          f"{errors} error(s) -> {out}  (at {record['commit']})")
    return record


def document_key(path: Path, roots: Sequence[str | Path]) -> str:
    """A document's name in a record: its path under the root holding it.

    Not the path as the root was TYPED. `D:\\corpus` from the
    environment and `D:/corpus` on the command line are one corpus, and
    keyed raw the two records shared no document, so the diff compared
    nothing and said so in one line (review of 2026-10-08). With several
    roots the root's own name leads, so two roots' `paper.docx` stay two.
    """
    resolved = path.resolve()
    for root in roots:
        base = Path(root).resolve()
        if resolved.is_relative_to(base):
            rel = resolved.relative_to(base).as_posix()
            return f"{base.name}/{rel}" if len(roots) > 1 else rel
    return resolved.as_posix()


def _progress(done: int, total: int) -> None:
    if done == total or done % 50 == 0:
        print(f"  {done}/{total}", flush=True)


def _commit() -> str:
    """HEAD, with `+dirty` when what decides the findings differs from it.

    That is `src`, and this file: `findings_of` chooses which audits run
    and which buckets count, so an edit to it between two records is a
    change the diff would otherwise attribute to `src`.
    """
    repo = Path(__file__).resolve().parents[1]
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"],
                              cwd=repo, capture_output=True, text=True,
                              check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "src",
                                "tools/sweep.py"],
                               cwd=repo, capture_output=True, text=True,
                               check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return head + ("+dirty" if dirty else "")


# The exhibit word must END there: `Figlio2010` and `Boxell2017` are
# authors. Two lowercase letters after it mean the word goes on;
# `TableA7` and `figure2txt` do not.
_EXHIBIT = re.compile(
    r"^(?i:table|figure|fig|box|chart|map|exhibit|panel|appendix|section|"
    r"eq)(?![a-z]{2})")
# Any script's letters: `Mühlbach2020` and a Cyrillic surname are keys.
_KEY = re.compile(r"^[^\W\d_](?:[^\W\d_]|\.)*?\d{4}[a-z]?"
                  r"(?:_\d+)?(?:txt)?$")
_CITATION = re.compile(r"\s.*\d{4}")


def shape(subject: str) -> str:
    """What KIND of name a finding is about, for the breakdown.

    The question a delta raises first is "which names went?": the
    exhibit-anchor fix was right to drop `Table4` and `figure2txt`, and
    wrong to drop the 119 author-year keys among them.
    """
    if _KEY.match(subject):
        return "author-year key"
    if _EXHIBIT.match(subject):
        return "exhibit"
    if _CITATION.search(subject):
        return "in-text citation"
    return "other"


def _pairs(entry: object) -> Counter[tuple[str, str, str]] | None:
    if not isinstance(entry, dict):
        return None
    return Counter((audit, kind, subject)
                   for audit, pairs in entry.items()
                   for kind, subject in pairs)


def diff_findings(before: Record, after: Record, *,
                  show: int = 5) -> dict[str, Any]:
    """Print what changed between two records; return the delta.

    Compared over the documents BOTH records hold, and the ones only one
    holds are counted out loud — two strided samples of different sizes
    are different documents, and their difference is not the change's.
    """
    b_docs, a_docs = before["documents"], after["documents"]
    common = sorted(set(b_docs) & set(a_docs))
    only = len(set(b_docs) ^ set(a_docs))
    gone: list[tuple[str, tuple[str, str, str]]] = []
    new: list[tuple[str, tuple[str, str, str]]] = []
    errors: list[tuple[str, object, object]] = []
    changed = 0
    for path in common:
        b, a = _pairs(b_docs[path]), _pairs(a_docs[path])
        if b is None or a is None:
            if b_docs[path] != a_docs[path]:
                errors.append((path, b_docs[path], a_docs[path]))
            continue
        if b != a:
            changed += 1
        gone += [(path, k) for k, n in (b - a).items() for _ in range(n)]
        new += [(path, k) for k, n in (a - b).items() for _ in range(n)]

    print(f"\n{'=' * 72}\nFINDINGS {before.get('commit')} -> "
          f"{after.get('commit')}: {len(common)} documents compared, "
          f"{changed} changed"
          + (f", {only} in ONE record only (not compared)" if only else ""))
    print(f"  GONE {len(gone)}   NEW {len(new)}")
    for label, rows in (("GONE", gone), ("NEW", new)):
        by_kind: dict[tuple[str, str], list[tuple[str, str]]] = \
            defaultdict(list)
        for path, (audit, kind, subject) in rows:
            by_kind[(audit, kind)].append((path, subject))
        for (audit, kind), hits in sorted(by_kind.items(),
                                          key=lambda kv: -len(kv[1])):
            shapes = Counter(shape(s) for _, s in hits)
            files = len({p for p, _ in hits})
            print(f"\n  {label} {len(hits):6}  {audit} {kind}  "
                  f"({files} document(s))")
            print("          " + ", ".join(
                f"{s} {n}" for s, n in shapes.most_common()))
            for path, subject in hits[:show]:
                print(f"          {subject[:40]!r}  {Path(path).name[:40]}")
    for path, was, now in errors:
        print(f"\n  ERROR CHANGED {Path(path).name}\n      before: "
              f"{str(was)[:100]}\n      after:  {str(now)[:100]}")
    return {"gone": gone, "new": new, "errors": errors, "changed": changed,
            "only": only}


#: Exit code for "this did not run, and here is why" — distinct from
#: both 0 (swept, nothing failed) and 1 (a routine raised). `gates.py`
#: prints it as `skip`, so a chain over a machine with no corpus reads
#: as six gates and one nag rather than seven greens.
SKIPPED = 3

#: Where the corpus is, when it is not on the command line. Several
#: roots separated the way the platform separates PATH.
CORPUS_ENV = "DOCXKIT_CORPUS"

#: An upper bound for the gate. A full sweep of a manuscript tree on a
#: sync-on-demand drive is minutes of enumeration alone, and a gate that
#: slow gets switched off, which costs more than a bounded one.
LIMIT_ENV = "DOCXKIT_CORPUS_LIMIT"

#: Worker processes when `--jobs` is not given: three quarters of the
#: logical CPUs, leaving the rest to whoever is using the machine. On 8
#: cores / 16 threads, over a strided 480 documents (2026-12-15): 6
#: workers 68 s, 8 workers 56 s, 12 workers 47 s. The whole corpus in
#: the gate: 438 s at 6, 376 s at 12 (a run whose pytest was half again
#: its usual time, so the machine was busy too). Past the physical
#: cores each routine runs slower (394 s of routine time at 6, 542 s at
#: 12), so the TIMING table reads higher; the results are the same.
DEFAULT_JOBS = max(1, (os.cpu_count() or 1) * 3 // 4)


def corpus_roots(argv_roots: Sequence[str]) -> list[str]:
    """Roots from the command line, else from the environment."""
    if argv_roots:
        return list(argv_roots)
    raw = os.environ.get(CORPUS_ENV, "")
    return [part for part in raw.split(os.pathsep) if part.strip()]


def sample(paths: list[Path], limit: int) -> list[Path]:
    """At most `limit` documents, STRIDED across the corpus.

    Not `paths[:limit]`, which is what this did. Sorted paths are
    alphabetical, so a prefix is one corner of one directory — and a
    bounded sweep that reads the same corner every time is a sweep that
    can never find anything it has not already found. That is the exact
    failure this tool exists to avoid: its whole subject is the document
    nobody anticipated, and those are distributed through the corpus,
    not gathered under A.
    """
    if limit <= 0 or len(paths) <= limit:
        return paths
    stride = len(paths) / limit
    return [paths[int(i * stride)] for i in range(limit)]


def main() -> int:
    utf8_stdout()
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("roots", nargs="*")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--slow", type=float, default=250.0,
                    help="flag routines whose p95 exceeds this, in ms")
    ap.add_argument("--findings", type=Path, metavar="OUT",
                    help="record the audits' findings to OUT instead of "
                         "running the routines")
    ap.add_argument("--diff", type=Path, nargs="+", metavar="RECORD",
                    help="BEFORE (with --findings), or BEFORE AFTER")
    ap.add_argument("--jobs", type=int, default=DEFAULT_JOBS,
                    help="worker processes, for the sweep and --findings "
                         f"alike (1 = serial; default {DEFAULT_JOBS})")
    ap.add_argument("--no-cache", action="store_true",
                    help="run every document, and keep no result: the "
                         "cache holds what unchanged documents gave under "
                         f"unchanged code (or set {CACHE_ENV}=off)")
    args = ap.parse_args()

    if args.diff and len(args.diff) > 2:
        ap.error("--diff takes BEFORE, or BEFORE AFTER")
    if args.diff and len(args.diff) == 2:
        if args.findings or args.roots:
            ap.error("--diff BEFORE AFTER compares two records; it sweeps "
                     "nothing")
        diff_findings(*(_load(p) for p in args.diff))
        return 0
    if args.diff and not args.findings:
        ap.error("--diff BEFORE needs --findings OUT to compare it with")

    roots = corpus_roots(args.roots)
    if not roots:
        # The FIRST line is the one `gates.py` shows, so it carries the
        # instruction; the rest is for somebody reading the tool's own
        # output and wondering whether to bother.
        print(f"SKIPPED: no corpus — set {CORPUS_ENV} to the manuscript "
              f"root(s)")
        print(f"  Several roots separate with {os.pathsep!r}, or pass "
              f"them as arguments.")
        print("  The synthetic suite cannot answer what this asks: it "
              "holds only the")
        print("  shapes somebody already knew to write.")
        return SKIPPED

    missing = [r for r in roots if not Path(r).is_dir()]
    if missing:
        # A configured root that is not there is a MISCONFIGURATION, not
        # an empty corpus: silently sweeping the roots that do resolve
        # would report a clean sweep over a fraction of the documents.
        print("FAILED: configured corpus root(s) do not exist:")
        for root in missing:
            print(f"  {root}")
        return 1

    limit = args.limit or int(os.environ.get(LIMIT_ENV, "0") or 0)
    paths: list[Path] = []
    for root in roots:
        base = Path(root)
        paths.extend(sorted(p for p in base.rglob("*.docx")
                            if not SKIP.search(str(p))))
    if not paths:
        print(f"SKIPPED: no .docx under {', '.join(roots)}")
        return SKIPPED
    chosen = sample(paths, limit)
    if len(chosen) < len(paths):
        print(f"  ({len(chosen)} of {len(paths)} documents, strided)")
    print(cache_open(enabled=not args.no_cache))
    if args.findings:
        # Read BEFORE the run: a bad path should cost a second, not the
        # ten minutes of a corpus.
        before = _load(args.diff[0]) if args.diff else None
        after = record_findings(chosen, args.findings, max(1, args.jobs),
                                roots=roots)
        if before is not None:
            diff_findings(before, after)
        return 0
    return sweep(chosen, args.slow, jobs=max(1, args.jobs))


def _load(path: Path) -> Record:
    record: Record = json.loads(path.read_text(encoding="utf-8"))
    return record


if __name__ == "__main__":
    sys.exit(main())
