#!/usr/bin/env python
"""Old-vs-new oracle for `tracked.build`, over Word's REAL Compare output.

    python tools/build_replay.py --capture PAIRS.toml [DIR] [--case NAME]
    python tools/build_replay.py [DIR] [--base HEAD] [--show 5] [--expect-same]

`writer_oracle` and `pair_oracle` cannot reach `build`: it opens Word,
and `oracle_reach` exempted the whole of `tracked` for that reason. But
everything `build` does AFTER Compare (the repair passes, the view gates,
the refusals, the write) is plain Python over the package Compare hands
back. Filed as backlog S4 on 2026-11-28, after the split of `build` into
stages (`989c095`) could only be shown to change nothing with two scratch
scripts of exactly this shape: seven real pairs, 14 runs, 0 differences.

**Capture** (needs Word, run rarely). Each case in PAIRS.toml::

    [mob_r35]
    original = "F:/.../revision/build/prev.docx"
    revised  = "F:/.../revision/build/edited_r35.docx"
    options  = { moves = false }        # optional, `tracked.build` keywords

is copied into ``DIR/<case>/`` (the manuscripts are only read), built
once with every refusal off, and Word's raw Flat OPC is kept as
``flat.xml`` beside ``orig.docx``, ``rev.docx``, ``opts.json`` and
``meta.json`` (the docxkit commit that captured it). A capture is a real
manuscript: DIR belongs beside the corpus, never in this repo. It
defaults to ``DOCXKIT_REPLAY``.

**Replay** (no Word, seconds per case). Word is faked: the "Compare" is
the captured flat, so both sides see byte-identical input. Each case is
built twice under the `--base` revision's `src` (via ``git archive``)
and twice under the working tree's: once with every refusal off
(``anyway``: a hash of every part written, every finding, every progress
line) and once with the default policy (``default``: the same, or the
refusal text). Every key that differs is printed. Differences are
REPORTED, not judged; ``--expect-same`` makes any exit 1. Exit 3 is
SKIPPED (no captures), as the other oracles have it.

What the fake does not stand in for: Word's own Compare (a change to
the options `build` passes it is not measured here — recapture), the
math pass's revision walk (``classify`` is off), and the verify reopen
(``verify_in_word`` is off). The fake implements exactly the `_word`
calls `tracked._compare_in_word` makes; a stage that starts calling
another one fails here loudly rather than reaching real Word.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from collections.abc import Callable, Generator, Iterator
from pathlib import Path
from typing import Any
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SKIPPED = 3
REPLAY_ENV = "DOCXKIT_REPLAY"
MODES = ("anyway", "default")
#: The `tracked.build` keywords a capture runs with: every refusal off,
#: so Word's output is kept whatever the gates would say of it.
_CAPTURE_KW: dict[str, Any] = {"classify": None, "reject_check": False, "accept_check": False,
               "lint_check": False, "verify_in_word": False, "force": True}

#: case -> mode -> key -> answer ("refused", "findings", "said", "part <name>")
Answers = dict[str, dict[str, dict[str, str]]]


# ------------------------------------------------------------- capture --


def load_pairs(path: Path) -> dict[str, tuple[Path, Path, dict[str, Any]]]:
    """PAIRS.toml -> case -> (original, revised, build options)."""
    raw = tomllib.loads(path.read_text(encoding="utf-8"))
    pairs: dict[str, tuple[Path, Path, dict[str, Any]]] = {}
    for case, spec in raw.items():
        if not isinstance(spec, dict) or not {"original", "revised"} <= set(spec):
            raise SystemExit(f"{path.name}: [{case}] needs `original` and "
                             "`revised`")
        options = spec.get("options", {})
        clash = sorted(set(options) & (set(_CAPTURE_KW) | {"word_deadline"}))
        if clash:
            raise SystemExit(f"{path.name}: [{case}] options {clash} are "
                             "set by the capture itself")
        pairs[case] = (Path(spec["original"]), Path(spec["revised"]),
                       dict(options))
    return pairs


def capture(pairs: dict[str, tuple[Path, Path, dict[str, Any]]],
            into: Path, *, deadline: float = 900) -> dict[str, str]:
    """Run each pair through the real `tracked.build` and keep Word's raw
    Compare output. case -> "built", or why the build stopped (the
    capture is kept either way: what matters is the flat)."""
    from docxkit import tracked  # noqa: PLC0415

    real = tracked._word.extract_flat_opc
    status: dict[str, str] = {}
    for case, (original, revised, options) in pairs.items():
        case_dir = into / case
        case_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(original, case_dir / "orig.docx")
        shutil.copyfile(revised, case_dir / "rev.docx")
        (case_dir / "flat.xml").unlink(missing_ok=True)

        try:
            with mock.patch.object(tracked._word, "extract_flat_opc",
                                   _keeping(real, case_dir)):
                tracked.build(case_dir / "orig.docx", case_dir / "rev.docx",
                              case_dir / "built.docx", word_deadline=deadline,
                              **_CAPTURE_KW, **options)
            status[case] = "built"
        except Exception as exc:
            status[case] = f"{type(exc).__name__}: {str(exc)[:200]}"
        (case_dir / "opts.json").write_text(json.dumps(options),
                                            encoding="utf-8")
        (case_dir / "meta.json").write_text(json.dumps({
            "original": str(original), "revised": str(revised),
            "docxkit": _commit(), "status": status[case]}, indent=1),
            encoding="utf-8")
        if not (case_dir / "flat.xml").exists():
            status[case] += " (NO flat captured: Compare never returned)"
    return status


def _keeping(real: Callable[[Any, str | Path], Path],
             case_dir: Path) -> Callable[[Any, str | Path], Path]:
    """`extract_flat_opc` that also keeps a copy as the case's flat."""
    def keep(doc: Any, flat: str | Path) -> Path:
        out = real(doc, flat)
        shutil.copyfile(flat, case_dir / "flat.xml")
        return out
    return keep


def _commit() -> str:
    head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short",
                           "HEAD"], capture_output=True, text=True,
                          check=False).stdout.strip()
    dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain",
                            "src"], capture_output=True, text=True,
                           check=False).stdout.strip()
    return f"{head}{'+dirty' if dirty else ''}"


# -------------------------------------------------------------- replay --


class _Collection:
    """`doc.Revisions`, `doc.Comments`, ...: empty, as a Compare whose
    output is read from the flat leaves nothing to walk in Word."""

    Count = 0

    def __call__(self, i: int) -> Any:
        raise IndexError(i)

    def __iter__(self) -> Iterator[Any]:
        return iter(())


class _Doc:
    def __init__(self) -> None:
        self.Revisions = _Collection()
        self.Comments = _Collection()
        self.Paragraphs = _Collection()
        self.OMaths = _Collection()

    def Close(self, SaveChanges: int = 0) -> None:
        pass


class FakeWord:
    """`tracked._word` with the captured flat as Compare's output."""

    def __init__(self, flat: Path) -> None:
        self.flat = flat

    @contextlib.contextmanager
    def session(self, **_kw: Any) -> Generator[object]:
        yield object()

    @contextlib.contextmanager
    def open_doc(self, _word: Any, _path: Any, **_kw: Any) -> Generator[_Doc]:
        yield _Doc()

    def compare_documents(self, _word: Any, *_a: Any, **_kw: Any) -> _Doc:
        return _Doc()

    def draft_view(self, _doc: Any) -> None:
        pass

    def revisions(self, _doc: Any) -> Iterator[Any]:
        return iter(())

    def extract_flat_opc(self, _doc: Any, out: str | Path) -> Path:
        shutil.copyfile(self.flat, out)
        return Path(out)

    def flat_opc_to_docx(self, flat: str | Path, out: str | Path) -> int:
        from docxkit.word import flat_opc_to_docx  # noqa: PLC0415
        return flat_opc_to_docx(flat, out)

    def __getattr__(self, name: str) -> Any:
        raise AttributeError(
            f"build_replay's fake Word has no `{name}`: `tracked.build` now "
            "calls a Word function the replay does not stand in for — add "
            "it to FakeWord, or recapture if it changes Compare's output")


def cases(root: Path) -> list[Path]:
    """The capture folders under `root` that hold a flat."""
    if not root.is_dir():
        return []
    return sorted(p for p in root.iterdir() if (p / "flat.xml").is_file())


def replay_case(case_dir: Path, mode: str, scratch: Path) -> dict[str, str]:
    """One build of one capture, with the `docxkit` first on sys.path."""
    from docxkit import tracked  # noqa: PLC0415
    from docxkit.package import read_parts  # noqa: PLC0415

    options = json.loads((case_dir / "opts.json").read_text(encoding="utf-8")
                         if (case_dir / "opts.json").exists() else "{}")
    real = tracked._word
    tracked._word = FakeWord(case_dir / "flat.xml")  # type: ignore[assignment]
    out = scratch / f"{case_dir.name}_{mode}.docx"
    out.unlink(missing_ok=True)
    said: list[str] = []
    kw: dict[str, Any] = {"classify": None, "verify_in_word": False,
                          "force": True, "progress": said.append, **options}
    if mode == "anyway":
        kw.update(reject_check=False, accept_check=False, lint_check=False)
    answer: dict[str, str] = {}
    try:
        report = tracked.build(case_dir / "orig.docx", case_dir / "rev.docx",
                               out, **kw)
    except Exception as exc:
        answer["refused"] = f"{type(exc).__name__}: {exc}"
    else:
        # A side that builds and then cannot say what it built is a
        # difference for this case, not the end of the whole replay.
        try:
            answer["findings"] = "\n".join(f"{f.code} {f.message}"
                                           for f in report.findings())
            for name, blob in sorted(read_parts(out).items()):
                answer[f"part {name}"] = hashlib.sha256(blob).hexdigest()[:16]
        except Exception as exc:
            answer["unreadable"] = f"{type(exc).__name__}: {exc}"
    finally:
        tracked._word = real
    answer["said"] = "\n".join(said)
    return answer


def worker(src: str, root: str, out: str) -> int:
    """One side: every capture, both modes, with `src` first on path."""
    sys.path.insert(0, src)
    result: Answers = {}
    with tempfile.TemporaryDirectory() as tmp:
        for case_dir in cases(Path(root)):
            result[case_dir.name] = {m: replay_case(case_dir, m, Path(tmp))
                                     for m in MODES}
    Path(out).write_text(json.dumps(result, ensure_ascii=False),
                         encoding="utf-8")
    return 0


def diff(base: Answers, head: Answers
         ) -> list[tuple[str, str, str, str | None, str | None]]:
    """[(case, mode, key, base answer, head answer)] where they differ."""
    out = []
    for case in sorted(set(base) | set(head)):
        b, h = base.get(case, {}), head.get(case, {})
        for mode in sorted(set(b) | set(h)):
            mb, mh = b.get(mode, {}), h.get(mode, {})
            out += [(case, mode, key, mb.get(key), mh.get(key))
                    for key in sorted(set(mb) | set(mh))
                    if mb.get(key) != mh.get(key)]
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


def _side(src: Path, root: Path, out: Path) -> Answers:
    subprocess.run([sys.executable, str(Path(__file__).resolve()),
                    "--worker", str(src), str(root), str(out)], check=True)
    loaded: Answers = json.loads(out.read_text(encoding="utf-8"))
    return loaded


def _short(answer: str | None, width: int = 160) -> str:
    if answer is None:
        return "(absent)"
    line = answer.replace("\n", " | ")
    return line if len(line) <= width else line[:width] + "…"


def main(argv: list[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["--worker"]:
        return worker(*args_in[1:4])

    from docxkit.console import utf8_stdout  # noqa: PLC0415
    utf8_stdout()
    ap = argparse.ArgumentParser(
        description="Old-vs-new oracle for tracked.build over captured "
                    "Compare output.")
    ap.add_argument("dir", nargs="?", default=os.environ.get(REPLAY_ENV),
                    help=f"the captures (default ${REPLAY_ENV})")
    ap.add_argument("--capture", metavar="PAIRS.toml", type=Path,
                    help="capture these pairs through Word into DIR")
    ap.add_argument("--case", action="append",
                    help="with --capture: only this case (repeatable)")
    ap.add_argument("--base", default="HEAD")
    ap.add_argument("--show", type=int, default=5)
    ap.add_argument("--expect-same", action="store_true")
    args = ap.parse_args(args_in)

    if args.case and not args.capture:
        ap.error("--case selects pairs to capture; it needs --capture")
    if args.capture and not args.dir:
        ap.error(f"--capture needs DIR (or {REPLAY_ENV}) to write into")
    if not args.dir:
        print(f"SKIPPED: no capture directory — set {REPLAY_ENV} or pass DIR")
        return SKIPPED
    root = Path(args.dir)
    if args.capture:
        pairs = load_pairs(args.capture)
        if args.case:
            unknown = sorted(set(args.case) - set(pairs))
            if unknown:
                raise SystemExit(f"no such case in {args.capture.name}: "
                                 f"{unknown}")
            pairs = {c: pairs[c] for c in args.case}
        for case, said in capture(pairs, root).items():
            print(f"  {case}: {said}")
        return 0

    found_cases = cases(root)
    if not found_cases:
        print(f"SKIPPED: no captures under {root}")
        return SKIPPED
    with tempfile.TemporaryDirectory() as tmp:
        base_src = _extract(args.base, Path(tmp))
        base = _side(base_src, root, Path(tmp) / "base.json")
        head = _side(ROOT / "src", root, Path(tmp) / "head.json")
    found = diff(base, head)
    runs = sum(len(v) for v in head.values())
    print(f"{len(found_cases)} capture(s), {runs} build(s) a side; base "
          f"{args.base} vs the working tree: {len(found)} differ")
    for case in sorted(head):
        rows = [r for r in found if r[0] == case]
        modes = ", ".join(
            f"{m} " + ("refused" if "refused" in head[case][m] else
                       f"{sum(k.startswith('part ') for k in head[case][m])}"
                       " parts")
            for m in MODES if m in head[case])
        print(f"  {case}: {len(rows)} differ ({modes})")
        for _c, mode, key, b, h in rows[:args.show]:
            print(f"    [{mode}] {key}\n      base: {_short(b)}\n"
                  f"      head: {_short(h)}")
    return 1 if args.expect_same and found else 0


if __name__ == "__main__":
    sys.exit(main())
