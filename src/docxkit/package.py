r"""Reading and writing the .docx package itself.

A .docx is a zip of XML parts. Everything in docxkit works on the parts
dict (member name -> bytes) rather than through python-docx, because
python-docx drops parts it does not model — saving through it loses
comments, and it cannot see text inside ``<w:ins>`` at all. Round-tripping
the parts dict preserves every byte the transform did not touch.
"""
from __future__ import annotations

import hashlib
import os
import posixpath
import re
import shutil
import stat
import tempfile
import time
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    # lxml is imported lazily in `part_fingerprint`; named here so the
    # stubs see the walk in `_shape`.
    from lxml.etree import _Element

# `text_parts` is re-exported, not re-implemented: a build that
# post-processes its own output — protect every edge space, everywhere a
# reader looks — needs the text-bearing parts, and the alternative is the
# caller naming one part itself, the drift R6 removed from fourteen
# modules. It belongs here because it takes the parts dict, which is this
# module's subject.
from ._xml import Parts, escape, escape_attr, text_parts, zip_entry
from .errors import DocumentLocked, PackageError

__all__ = [
    "CONTENT_TYPES",
    "CORE_ORDER",
    "CORE_PART",
    "REGENERATED_BY_WORD",
    "USER_PROPERTIES",
    "DocumentLocked",
    "PackageError",
    "Parts",
    "Relationship",
    "add_relationship",
    "assert_unlocked",
    "backup",
    "changed_parts",
    "core_property",
    "declare_default",
    "declare_override",
    "edit_in_place",
    "is_locked",
    "is_part_name",
    "malformed_parts",
    "missing_parts",
    "next_backup_path",
    "next_rid",
    "part_fingerprint",
    "read_parts",
    "read_relationship",
    "readable",
    "regenerated_by_word",
    "relationships",
    "rels_name",
    "resolve_target",
    "rid_for",
    "same_part",
    "set_core_property",
    "target_of",
    "text_parts",
    "write_docx",
]

CORE_PART = "docProps/core.xml"
#: Parts Word writes for itself on every save, so their absence from a
#: rebuilt package says nothing. Everything ELSE that goes missing is a
#: loss somebody has to put back — and both used to be reported with the
#: same "part dropped" line, which is how the customXml data store
#: disappeared from a manuscript inside a warning nobody could read
#: (see :func:`docxkit.tracked.compare_collateral`).
REGENERATED_BY_WORD = ("docProps/",)
#: …and the one part under that prefix that is NOT Word's bookkeeping.
USER_PROPERTIES = "docProps/custom.xml"


def is_part_name(name: str) -> bool:
    """Is this zip member a PART, or a directory entry some tool stored?

    A zip may carry directory entries (``word/``, ``_rels/``,
    ``word/media/`` — names ending in ``/``, no bytes). They are not OPC
    parts: Word never writes them and Compare never keeps them. Read as
    parts, every one is "lost" on the next batch — `revision validate`
    returned VERDICT: FAIL on Life_Expectancy's Russian translation
    (2026-10-04) with five ``LOST`` directories and every substantive gate
    green, and `compare` reported ``[MEDIA REMOVED] word/media/ (0
    bytes)``. Both zip readers filter through this one predicate.
    """
    return not name.endswith("/")


def regenerated_by_word(name: str) -> bool:
    """Is this a part Word rewrites for itself, so its absence says nothing?

    True of ``docProps/app.xml`` — Pages, Words, Lines, which Word
    recomputes on every save — and of the thumbnail beside it, which 39
    of 475 real manuscripts carry.

    False for ``docProps/custom.xml``, and that is the whole point of
    this being a function. Those are USER-DEFINED properties: Word does
    not synthesise them and neither does Compare. On a World Bank
    manuscript the part carries the sensitivity label and the "Official
    Use Only" content marking, so a document that loses it quietly stops
    being labelled. Under one prefix rule it read as "metadata,
    regenerated", the parts gate skipped it by design, and `promote`
    would have copied a redline without it over the manuscript with
    every gate green (Aging_Well R1, 2026-08-21).
    """
    return name.startswith(REGENERATED_BY_WORD) and name != USER_PROPERTIES


#: The order Word itself writes ``docProps/core.xml`` in, read off real
#: manuscripts rather than from the schema's element declarations — the
#: two disagree, and Word's file is what every other reader has to cope
#: with. A property inserted out of order opens fine and fails a strict
#: validator, which is the kind of defect that surfaces at a journal.
CORE_ORDER = ("dc:title", "dc:subject", "dc:creator", "cp:keywords",
              "dc:description", "cp:lastModifiedBy", "cp:revision",
              "dcterms:created", "dcterms:modified")
_CORE_OPEN_RE = re.compile(r"(<cp:coreProperties\b[^>]*>)")


def _core_re(tag: str) -> re.Pattern[str]:
    """The element, in either of the two forms Word writes it.

    An EMPTY property is `<dc:title/>`, and reading only the paired form
    made `set_core_property` take its "absent" branch on a document that
    HAS the element: the new value was inserted beside the empty one and
    the package came back with two `dc:title`s, which the schema forbids
    (2026-08-19). Group 1 is the value, and None for the empty form.
    """
    return re.compile(rf"<{tag}\b[^>]*?(?:/>|>([^<]*)</{tag}>)")


def core_property(parts: Parts, tag: str) -> str | None:
    """A ``docProps/core.xml`` value — ``dc:title``, ``dc:creator``, …

    None when the part or the element is absent, which are different
    from an empty string and worth telling apart: Word's Compare drops
    the whole part, and the copy Word writes back afterwards is missing
    individual elements.
    """
    blob = parts.get(CORE_PART)
    if blob is None:
        return None
    m = _core_re(tag).search(blob.decode("utf-8"))
    return (m.group(1) or "") if m else None


def set_core_property(parts: Parts, tag: str, value: str) -> bool:
    """Set a core property, CREATING it if absent. True if `parts` moved.

    Absent is the case that matters. A rewrite that only substitutes
    leaves a document with no title and no author while reporting
    success — see :func:`docxkit.authors.set_author`, which is built on
    this. The new element lands in :data:`CORE_ORDER` position; an
    unknown tag goes last, where it cannot displace anything Word wrote.
    """
    blob = parts.get(CORE_PART)
    if blob is None:
        return False
    core = blob.decode("utf-8")
    element = f"<{tag}>{escape(value)}</{tag}>"
    if (m := _core_re(tag).search(core)) is not None:
        if (m.group(1) or "") == escape(value):
            return False
        core = core[:m.start()] + element + core[m.end():]
    else:
        after = CORE_ORDER[CORE_ORDER.index(tag) + 1:] \
            if tag in CORE_ORDER else ()
        nxt = next((f"<{t}" for t in after if f"<{t}" in core), None)
        if nxt is not None:
            core = core.replace(nxt, element + nxt, 1)
        elif "</cp:coreProperties>" in core:
            core = core.replace("</cp:coreProperties>",
                                element + "</cp:coreProperties>", 1)
        else:
            # No closing tag: a root holding no properties at all is written
            # SELF-CLOSING, and its opening tag is then the whole element.
            # The property goes inside a root opened up around it; after
            # `<cp:coreProperties .../>` it was a second root, in a part
            # that no longer parsed (BACKLOG, 2026-09-14).
            core = _CORE_OPEN_RE.sub(
                lambda mm: (mm.group(1)[:-2] + ">" + element
                            + "</cp:coreProperties>"
                            if mm.group(1).endswith("/>")
                            else mm.group(1) + element),
                core, count=1)
    parts[CORE_PART] = core.encode("utf-8")
    return True


def is_locked(path: str | Path) -> bool:
    """True if `path` is held open by another process (usually Word).

    A READ-ONLY file is not locked. Opening it for writing raises the
    same ``PermissionError`` (errno 13) a sharing violation does — the
    CRT folds both into ``EACCES`` — so the mode is what tells them
    apart, and it has to: OneDrive flips the bit mid-write (see
    :func:`_replace_atomically`, which clears it), and "close Word and
    retry" is no advice about a Word that is not open.
    """
    try:
        with open(path, "r+b"):
            return False
    except PermissionError:
        return bool(os.stat(path).st_mode & stat.S_IWRITE)
    except FileNotFoundError:
        return False


def assert_unlocked(path: str | Path) -> None:
    """Raise if `path` is open in Word.

    Worth calling before any write: Word holds an exclusive handle, so the
    write fails half-way and leaves a truncated file where the manuscript
    used to be.
    """
    if is_locked(path):
        raise DocumentLocked(
            f"{Path(path).name} is locked (open in Word). Close it and retry.")


def read_parts(path: str | Path, *, retries: int = 6,
               delay: float = 0.2) -> Parts:
    """Every member of the package, in stored order.

    A missing path or a non-zip file raises :class:`PackageError` — the
    CLI turns that into a message, where a raw ``FileNotFoundError``
    walked straight through it as a traceback.

    A sharing violation is RETRIED, on the same bounded schedule
    :func:`_replace_atomically` uses for the write side. Two suites read
    a manuscript on a OneDrive-backed tree and failed with `[Errno 13]`
    with nothing holding the file; a retry read it on the first attempt
    seconds later (2026-08-20). One direction hardened and the other not
    is what makes a paper's suite randomly red, and a suite that is
    randomly red is one an author learns to re-run instead of read.

    The last failure says the file is LOCKED rather than unreadable,
    because after five retries that is what it is — and it is the
    wording the write side already uses for the same race.
    """
    last: PermissionError | None = None
    for attempt in range(retries):
        try:
            with zipfile.ZipFile(path) as z:
                return {n: z.read(n) for n in z.namelist()
                        if is_part_name(n)}
        except PermissionError as exc:       # sharing violation, or a lock
            last = exc
            _back_off(attempt, retries, delay)
        except (OSError, zipfile.BadZipFile) as exc:
            raise PackageError(f"cannot read {path}: {exc}") from exc
    raise PackageError(
        f"{Path(path).name} is locked (open in Word). Close it and retry. "
        f"({last})") from last


@contextmanager
def readable(path: str | Path) -> Iterator[tuple[Path, bool]]:
    """A path a READ-ONLY routine can open; ``(path, copied)``.

    Word holds ``working.docx`` while the author edits it, and the two
    commands most worth running at exactly that moment — `revision
    status` and `revision ingest`, both documented read-only — refused
    with "close it and retry" (2026-08-21). The protocol's own resume
    ritual is to run them both.

    Measured the same minute: a byte COPY of the locked file succeeded
    and the full ingest ran on it — 43 changed paragraphs, 22 lost
    anchors — while a direct read of the original raised
    `PermissionError` seconds later. Word's share mode is not reliably
    read-permitting; the copy is what works.

    A snapshot taken mid-edit is a true statement about a moment, and
    the alternative is no answer at all — so the flag comes back with
    the path and the caller SAYS which it read. If the copy fails too,
    the original path is yielded and the caller gets the usual refusal.
    """
    path = Path(path)
    if not is_locked(path):
        yield path, False
        return
    tmp = Path(tempfile.mkdtemp(prefix="docxkit_snapshot_"))
    try:
        copy = tmp / path.name
        try:
            shutil.copy2(path, copy)
        except OSError:
            yield path, False        # nothing better to offer; refuse as usual
        else:
            yield copy, True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


#: Attributes Word rewrites on every save. They carry no meaning for a
#: reader: revision-save ids and the paragraph/text ids Word re-mints.
_VOLATILE_ATTR = re.compile(r"rsid|paraId|textId", re.IGNORECASE)


def _shape(el: _Element) -> tuple[object, ...]:
    kids = tuple(_shape(c) for c in el if isinstance(c.tag, str))
    # the stubs allow a bytes key; lxml on Python 3 only ever hands back
    # str, so `str()` is a no-op that lets the str pattern read it
    attrs = tuple(sorted((str(k), str(v)) for k, v in el.attrib.items()
                         if not _VOLATILE_ATTR.search(str(k))))
    # Text is significant in a leaf (a `w:t` holds the prose, spaces and
    # all); between child elements it is only Word's or a writer's
    # indentation, and comparing it would report every re-serialisation.
    text = (el.text or "") if not kids else (el.text or "").strip()
    return (el.tag, attrs, text, kids)


def part_fingerprint(blob: bytes) -> str:
    """A hash of what a part MEANS, blind to how it was serialised.

    Two questions look alike and are not: "do these bytes differ" and "did
    someone change this part". A Word save answers yes to the first for
    almost every part in the package — it re-declares namespace prefixes,
    re-mints `w:rsid*`/`w14:paraId`, reorders attributes, reindents — while
    changing nothing a reader could see. Comparing digests of the raw bytes
    therefore reports a style edit on every author round-trip, and the
    warning that cries wolf is the one nobody reads.

    This ignores namespace DECLARATIONS (the prefix bindings, not the
    resolved names), volatile attributes, attribute order and inter-element
    whitespace, and keeps everything else — including leaf text exactly as
    written, because a space inside a ``w:t`` is content.

    Non-XML members (images, the mimetype) hash their bytes directly.
    """
    # Imported HERE, as `malformed_parts` below already did. `package`
    # is what `import docxkit` reaches, so a module-level `from lxml
    # import etree` made the whole package pay ~9 ms for a parser most
    # of it never uses — against a docstring in `tests/test_layering.py`
    # saying it must not. That deferral was already written once and
    # bought nothing while line 24 stood above it.
    from lxml import etree

    try:
        root = etree.fromstring(blob)
    except etree.XMLSyntaxError:
        return hashlib.sha256(blob).hexdigest()
    return hashlib.sha256(repr(_shape(root)).encode("utf-8")).hexdigest()


def same_part(a: bytes, b: bytes) -> bool:
    """True if two versions of a part differ only by serialisation."""
    return part_fingerprint(a) == part_fingerprint(b)


def changed_parts(before: Parts,
                  after: Parts) -> dict[str, list[str]]:
    """Which parts really changed, added or vanished between two packages.

    Returns ``{"changed": [...], "added": [...], "removed": [...],
    "resaved": [...]}`` — where `resaved` is the noise bucket: parts whose
    bytes differ but whose meaning does not. A Word round-trip puts nearly
    everything there, which is what makes the `changed` list worth reading.
    """
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed: list[str] = []
    resaved: list[str] = []
    for name in sorted(set(before) & set(after)):
        if before[name] == after[name]:
            continue
        bucket = resaved if same_part(before[name], after[name]) else changed
        bucket.append(name)
    return {"changed": changed, "added": added,
            "removed": removed, "resaved": resaved}


def malformed_parts(parts: Parts) -> list[str]:
    """Which XML parts do not parse, and why.

    Well-formedness only — not the structural rules :mod:`docxkit.lint`
    checks. A part that does not parse is never a legitimate output; a
    part that parses but breaks a schema rule sometimes is (a test
    fixture, an intermediate state), which is why the two are separate
    gates.
    """
    from lxml import etree

    bad = []
    for name, blob in parts.items():
        if not name.endswith((".xml", ".rels")):
            continue                      # media, fonts, embedded objects
        try:
            etree.fromstring(blob)
        except etree.XMLSyntaxError as exc:
            bad.append(f"{name}: {exc}")
    return bad


def missing_parts(parts: Parts,
                  baseline: Parts) -> list[str]:
    """Parts the baseline has and `parts` does not, Word's own aside.

    "Did the package survive?" — the question nothing asked. The
    reject-all gate proves the TEXT round-trips; a whole part can go
    missing with every text check green, because no text check reads a
    part that is not there. Word's Compare drops the ``customXml/`` data
    store on every rebuild and `promote` then copies the batch over
    ``working.docx``, so the loss reaches the live manuscript in one
    step (Parental Style 2026-08-12).

    :func:`regenerated_by_word` is excluded: most of ``docProps/*`` is
    Word's own bookkeeping and its absence means nothing.
    ``docProps/custom.xml`` is not, and is gated like any other part.
    """
    return sorted(n for n in baseline
                  if n not in parts and not regenerated_by_word(n))


def write_docx(path: str | Path, parts: Parts,
               *, order: list[str] | None = None) -> None:
    """Repack `parts` as a .docx, atomically (temp file, then move).

    `order` preserves the original member order; parts not in it are
    appended, so a transform that ADDS a part (new media for a figure, a
    comments part) is written rather than silently dropped.

    Refuses to write a package whose XML does not parse. Every editing
    path in the toolkit lands here eventually, so this is the one place
    that can make "a spliced element cut an ancestor in half" impossible
    to ship — the LI7 incident, where only a later `docxkit lint` run
    caught a file Word could not open, and the audit and the diff were
    both blind to it because they read with regexes.

    "Atomically" is load-bearing and has two halves. Staging beside the
    target and renaming is the visible one. The other is the fsync: a
    rename can reach the disk before the bytes it points at do, so an
    interrupted save could leave a manuscript-shaped file full of
    nothing while the old one was already gone. Flushing first closes
    that window — the machine this runs on has unreliable mains power,
    which is the whole reason it matters.

    The rename is also retried, because on a OneDrive-backed tree the
    sync engine intermittently holds the destination open or flips it
    read-only mid-write (the same race Stata reports as r(608)), and a
    save that gives up on the first refusal turns a hiccup into lost
    work.

    The bytes are REPRODUCIBLE: the same parts, in the same order, write
    the same file. `writestr` stamps each entry from the clock, which
    made an idempotent pass over an unchanged manuscript produce a
    different md5 every time it took longer than a second — see
    :data:`docxkit._xml.ZIP_STAMP`. With that out, `md5 before == md5
    after` is a legitimate gate, and a render cache keyed on the file
    hash is one line.
    """
    path = Path(path)
    if problems := malformed_parts(parts):
        listed = "\n  - ".join(problems)
        raise PackageError(
            f"refusing to write malformed XML to {path.name}:\n  - {listed}")
    names = list(parts) if order is None else (
        [n for n in order if n in parts]
        + [n for n in parts if n not in order])
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(tmp, "wb") as fh:
            with zipfile.ZipFile(fh, "w", zipfile.ZIP_DEFLATED) as z:
                for name in names:
                    z.writestr(zip_entry(name), parts[name])
            fh.flush()
            os.fsync(fh.fileno())
        _replace_atomically(tmp, path)
    except BaseException:
        _discard(tmp)
        raise


def _back_off(attempt: int, retries: int, delay: float) -> None:
    """Wait before the next attempt, longer each time, unless none is left.

    The one bounded schedule both directions ride a sharing violation out
    on: :func:`read_parts` and :func:`_replace_atomically` each carried a
    copy of these two lines, and a schedule written twice can drift.
    """
    if attempt < retries - 1:
        time.sleep(delay * (attempt + 1))


def _replace_atomically(tmp: Path, target: Path,
                        *, retries: int = 6, delay: float = 0.2) -> None:
    """Rename `tmp` over `target`, riding out transient Windows locks.

    `os.replace` is a real atomic rename within a volume, which
    `shutil.move` is not guaranteed to be — it falls back to copy when
    it thinks it must, and a copy is exactly the interruptible write
    being avoided. Staging is always a sibling of the target, so the
    volume is the same by construction.
    """
    last: OSError | None = None
    for attempt in range(retries):
        try:
            os.replace(tmp, target)
        except PermissionError as exc:      # sharing violation / read-only
            last = exc
            _clear_readonly(target)
            _back_off(attempt, retries, delay)
        else:
            return
    assert last is not None
    raise last


def _clear_readonly(path: Path) -> None:
    try:
        if path.exists():
            os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
    except OSError:
        pass


def _discard(path: Path) -> None:
    try:
        _clear_readonly(path)
        path.unlink(missing_ok=True)
    except OSError:
        pass


def edit_in_place(path: str | Path,
                  transform: Callable[[Parts], object],
                  *, dry: bool = False) -> object:
    """Hand `path`'s parts to `transform` and rewrite the file in place.

    The transform mutates the dict and returns whatever report it likes.
    Every part it does not touch survives byte-for-byte, and parts it adds
    are written. The file is not touched until :func:`write_docx` stages
    the result beside it and renames, so a crash anywhere — in the
    transform or in the write — leaves the original where it was. Until
    2026-09-03 this staged into TEMP and then COPIED the result over the
    manuscript, which is the interruptible write the rename exists to
    avoid, and read through its own unretried copy rather than
    :func:`read_parts`. `dry=True` returns the report without writing.
    """
    path = Path(path)
    if not path.exists():
        raise PackageError(f"Target docx missing: {path}")
    assert_unlocked(path)
    parts = read_parts(path)
    order = list(parts)
    report = transform(parts)
    if dry:
        return report
    write_docx(path, parts, order=order)
    return report


def next_backup_path(path: str | Path, tag: str = "backup", *,
                     into: str | Path | None = None) -> Path:
    """First free ``<stem>_<tag>N.docx`` beside `path` (N starts at 1).

    A tag that ENDS IN A DIGIT is followed by ``_`` before the number:
    ``before_tracked_2026-11-08`` gave ``…_2026-11-081.docx``, the 81st of
    November, and its second backup ``…-082``, a different date
    (LFP_Inflows, 2026-11-08). Every other tag keeps the old form, which
    the rescue globs and the papers' handovers already name.

    `into` puts it in another folder instead, keeping the name. Beside
    the manuscript is right for a file the author keeps in a folder of
    their own, and wrong in a revision-protocol folder, whose first rule
    is ONE file: a second .docx there is one keystroke from being the
    one the author opens and edits. See :func:`backup`.
    """
    path, n = Path(path), 1
    folder = Path(into) if into is not None else path.parent
    seam = "_" if tag[-1:].isdigit() else ""
    while True:
        cand = folder / f"{path.stem}_{tag}{seam}{n}{path.suffix}"
        if not cand.exists():
            return cand
        n += 1


def backup(path: str | Path, tag: str = "backup", *,
           into: str | Path | None = None) -> Path:
    """Copy `path` to the next free numbered backup and return that path.

    Call this before any build that writes to the file the author edited —
    the build clobbers their work otherwise, and OneDrive version history
    is a poor substitute for a snapshot you took deliberately.

    `into` names the folder the copy goes to, created if it is not
    there. It is how a caller inside the single-file protocol keeps
    prior generations in ``build/rescue/`` rather than beside
    ``working.docx``, where `docxkit smarten --write` put one on
    Aging_Well and a hand `move` took it out again.
    """
    dest = next_backup_path(path, tag, into=into)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, dest)
    return dest


# ----------------------------------------------- relationships and types --
# Two things every NEW part needs outside its own bytes, and which the
# papers kept writing by hand: a relationship from the part that uses it,
# and a content type for it. Here because they are the container's
# business — `figures` embeds a picture and `pages` writes a footer, and
# both answer to the same two files.

CONTENT_TYPES = "[Content_Types].xml"
_TYPES_EMPTY_RE = re.compile(r"<Types\b[^>]*/>")
_TYPES_OPEN_RE = re.compile(r"<Types\b[^>]*(?<!/)>")
_RELS_EMPTY_RE = re.compile(r"<Relationships\b[^>]*/>")
_RELS_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<Relationships xmlns="http://schemas.openxmlformats.org/'
             'package/2006/relationships"></Relationships>')


def rels_name(part: str) -> str:
    """``word/document.xml`` -> ``word/_rels/document.xml.rels``."""
    folder, name = posixpath.split(part)
    return posixpath.join(folder, "_rels", name + ".rels")


def next_rid(rels_xml: str) -> str:
    """The next ``rIdN`` free in `rels_xml`."""
    used = {int(n) for n in re.findall(r'Id="rId(\d+)"', rels_xml)}
    return f"rId{max(used, default=0) + 1}"


# ---------------------------------------------------- reading relationships --
# One reading of a rels part (2026-12-16). It had been written ten times:
# eight loops in `hygiene`, `figures._relationship_target` and
# `_compare_read._rel_targets`, with three spellings of the element,
# two of the attributes and two ways of turning a Target into a part
# name. `figures` prefixed "word/" to the Target: an absolute Target
# (`/media/image.png`, one corpus package) named a part that is not in
# the package, and `replace_image` wrote the new picture there.


class Relationship(NamedTuple):
    """One ``<Relationship>`` of a rels part."""

    #: ``Id``, empty when the element states none
    id: str
    #: ``Target`` as written
    target: str
    #: the PART the target names (:func:`resolve_target`); None for an
    #: external one (``TargetMode="External"``), which names a URL
    part: str | None
    #: the element's span in the rels part, for a writer
    start: int
    end: int


_RELATIONSHIP_OPEN_RE = re.compile(r"<Relationship\b[^>]*?(/?)>")
_REL_ID_RE = re.compile(r'\bId="([^"]*)"')
_REL_TARGET_RE = re.compile(r'\bTarget="([^"]+)"')


def resolve_target(rels_part: str, target: str) -> str:
    """A relationship Target read as a PART NAME.

    A Target is relative to the folder of the part its rels file
    describes, which is the parent of the ``_rels`` folder it sits in:
    ``word/_rels/document.xml.rels`` resolves ``footer3.xml`` to
    ``word/footer3.xml`` and ``../customXml/item1.xml`` to
    ``customXml/item1.xml``. An absolute Target (``/media/image.png``)
    is from the package root.

    Reading the Target as a part name with ``../`` stripped answered the
    second form and only the second form, so every part under ``word/``
    — footers, headers, a lost ``footnotes.xml`` — sat in a hole where
    ``hygiene.restore_parts`` copied the file back and matched no
    relationship at all (Aging_Well R1, 2026-08-21).

    The SEPARATOR first: a Target may legally be written with
    backslashes. ``_compare_read`` normalised them while ``hygiene`` did
    not, so one package was read two ways — ``compare`` matched the
    relationship, and every ``hygiene`` operation that restores or strips
    a part did not. Nothing in the corpus writes that spelling; what
    earned the change is that two readers of one format had drifted apart.
    """
    base = posixpath.dirname(posixpath.dirname(rels_part))
    flat = target.replace(chr(92), "/")
    return posixpath.normpath(posixpath.join(base, flat)).lstrip("/")


def read_relationship(element: str, rels_part: str, at: int = 0,
                      ) -> Relationship | None:
    """The relationship `element` (one ``<Relationship …>`` tag) states,
    or None when it has no Target. `at` is its offset in the rels part;
    the span returned covers the tag."""
    target = _REL_TARGET_RE.search(element)
    if target is None:
        return None
    rid = _REL_ID_RE.search(element)
    external = 'TargetMode="External"' in element
    return Relationship(
        rid.group(1) if rid else "", target.group(1),
        None if external else resolve_target(rels_part, target.group(1)),
        at, at + len(element))


def relationships(rels_xml: str, rels_part: str) -> list[Relationship]:
    """Every relationship of the rels part `rels_part`, in order.

    Either form of the element, ``<Relationship …/>`` or
    ``<Relationship …></Relationship>``; the span of the second runs
    through its close. Attributes in any order.
    """
    out = []
    for m in _RELATIONSHIP_OPEN_RE.finditer(rels_xml):
        rel = read_relationship(m.group(0), rels_part, m.start())
        if rel is None:
            continue
        if not m.group(1):
            close = rels_xml.find("</Relationship>", m.end())
            if close != -1:
                rel = rel._replace(end=close + len("</Relationship>"))
        out.append(rel)
    return out


def target_of(rels_xml: str, rels_part: str, rid: str) -> str | None:
    """The part relationship `rid` names; None when there is no such
    relationship, or it is external."""
    return next((r.part for r in relationships(rels_xml, rels_part)
                 if r.id == rid), None)


def rid_for(rels_xml: str, rels_part: str, part: str) -> str | None:
    """The id of the first relationship that names `part`, if any.

    One with no id, or ``Id=""``, is passed over: its callers go on to
    look for ``r:id="…"`` in a body, and the empty id is found in every
    empty attribute there.
    """
    return next((r.id for r in relationships(rels_xml, rels_part)
                 if r.part == part and r.id), None)


def add_relationship(parts: Parts, source: str, rel_type: str,
                     target: str) -> str:
    """Relate `source` to `target` with a fresh id; returns the id.

    `target` is written as given — relative to `source`'s folder, as the
    format wants (``media/image1.png`` from ``word/document.xml``). The
    rels part is created if `source` has none, and one with nothing in it
    — written ``<Relationships …/>`` — is expanded: a
    ``.replace("</Relationships>", …)`` finds no close tag there, returns
    the part unchanged, and whatever used the id points at nothing.
    """
    name = rels_name(source)
    xml = parts[name].decode("utf-8") if name in parts else _RELS_XML
    rid = next_rid(xml)
    rel = (f'<Relationship Id="{rid}" Type="{escape_attr(rel_type)}" '
           f'Target="{escape_attr(target)}"/>')
    if (m := _RELS_EMPTY_RE.search(xml)) is not None:
        xml = (xml[:m.start()] + m.group(0)[:-2] + ">" + rel
               + "</Relationships>" + xml[m.end():])
    elif "</Relationships>" in xml:
        xml = xml.replace("</Relationships>", rel + "</Relationships>", 1)
    else:
        raise PackageError(f"{name} has no <Relationships> element")
    parts[name] = xml.encode("utf-8")
    return rid


def _declare(parts: Parts, present: re.Pattern[str], element: str) -> bool:
    blob = parts.get(CONTENT_TYPES)
    if blob is None:
        raise PackageError("the package has no [Content_Types].xml")
    xml = blob.decode("utf-8")
    if present.search(xml):
        return False
    if (m := _TYPES_EMPTY_RE.search(xml)) is not None:
        xml = (xml[:m.start()] + m.group(0)[:-2] + ">" + element
               + "</Types>" + xml[m.end():])
    elif (m := _TYPES_OPEN_RE.search(xml)) is not None:
        xml = xml[:m.end()] + element + xml[m.end():]
    else:
        raise PackageError("[Content_Types].xml has no <Types> element")
    parts[CONTENT_TYPES] = xml.encode("utf-8")
    return True


def declare_default(parts: Parts, extension: str, content_type: str) -> bool:
    """Give `extension` a ``Default`` unless it has one; True if added.

    A part whose type the package does not declare is one Word refuses to
    open: a paper with no pictures has no ``png`` Default, and the first
    picture added to it needs one. Matched without regard to case, as
    the format does.
    """
    return _declare(parts, re.compile(
        rf'<Default\b[^>]*\bExtension="{re.escape(extension)}"',
        re.IGNORECASE),
        f'<Default Extension="{escape_attr(extension)}" '
        f'ContentType="{escape_attr(content_type)}"/>')


def declare_override(parts: Parts, part: str, content_type: str) -> bool:
    """Give the part `part` an ``Override``; True if added.

    For a part whose extension says nothing about it — every ``.xml``
    part of a document is some other kind of XML.
    """
    name = "/" + part.lstrip("/")
    return _declare(parts, re.compile(
        rf'<Override\b[^>]*\bPartName="{re.escape(name)}"'),
        f'<Override PartName="{escape_attr(name)}" '
        f'ContentType="{escape_attr(content_type)}"/>')
