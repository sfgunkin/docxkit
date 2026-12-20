"""``word/settings.xml`` and ``docProps/core.xml`` after a rebuild.

Split out of ``hygiene.py`` on 2026-12-20; import from
:mod:`docxkit.hygiene`.

Two settings a tracked build has to leave right - Track Changes still
on (:func:`keep_tracking`) and the markup in view
(:func:`hidden_markup`, :func:`show_markup`) - and the document
properties a rebuild loses (:func:`carry_properties`).
"""
from __future__ import annotations

import re

from ._hygiene_parts import _CONTENT_TYPES
from ._rels import _PKG_RELS
from ._xml import Parts
from ._xml import append_before_close as _append_before_close
from .package import (
    CORE_PART,
    core_property,
    next_rid,
    set_core_property,
)
from .package import rid_for as _rid_for

#: What ``docProps/core.xml`` says about the DOCUMENT, as against what it
#: says about the last save. ``cp:lastModifiedBy``, ``cp:revision``,
#: ``dcterms:created`` and ``dcterms:modified`` are deliberately not here:
#: they belong to whichever file is being written, and carrying them over
#: would backdate a deliverable to its source.
CARRIED_PROPERTIES = ("dc:title", "dc:subject", "dc:creator",
                      "cp:keywords", "dc:description", "cp:category")

_CORE_CT = ('<Override PartName="/docProps/core.xml" ContentType='
            '"application/vnd.openxmlformats-package.core-properties+xml"/>')
_CORE_REL_TYPE = ("http://schemas.openxmlformats.org/package/2006/"
                  "relationships/metadata/core-properties")
_EMPTY_CORE = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\r\n'
    '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package'
    '/2006/metadata/core-properties"'
    ' xmlns:dc="http://purl.org/dc/elements/1.1/"'
    ' xmlns:dcterms="http://purl.org/dc/terms/"'
    ' xmlns:dcmitype="http://purl.org/dc/dcmitype/"'
    ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
    "</cp:coreProperties>")


def _first_opens(xml: str, tags: tuple[str, ...]) -> list[int]:
    """Where each of `tags` that `xml` holds first opens."""
    return [at for tag in tags if (at := xml.find(f"<w:{tag}")) != -1]


#: The element Word actually READS for Track Changes. Not the schema's
#: `w:trackChanges`: writing that leaves Word reporting Track Changes
#: OFF, with no error and no complaint about an unknown element —
#: measured twice, in two sessions. In `CT_Settings` order it sits after
#: `w:revisionView` and before `w:defaultTabStop`.
_TRACK = "<w:trackRevisions/>"
#: The element in ANY spelling, and ON: CT_OnOff reads `w:val="true"` and
#: `<w:trackRevisions />` as on, and 0/false/off as off. Asked for the
#: exact string `_TRACK`, a baseline that spelled it otherwise (3 of
#: 2,954 corpus settings parts) lost it across the rebuild, and a part
#: already stating it — on in another spelling, or OFF (12 of them) — got
#: a second element beside the first (2026-09-17).
_TRACK_ANY_RE = re.compile(r"<w:trackRevisions\b[^>]*/>")
_TRACK_ON_RE = re.compile(
    r'<w:trackRevisions\b(?![^>]*\bw:val="(?:0|false|off)")[^>]*/>')
_SETTINGS = "word/settings.xml"
#: `CT_Settings` is a SEQUENCE, and Word refuses a settings part whose
#: children are out of order — so the position is decided by both
#: neighbours, not by a handful of elements to sit after.
#:
#: The old list had four entries and one of them was on the wrong side:
#: `w:documentProtection` FOLLOWS `w:trackChanges` in the sequence, so
#: "insert after it" put the element out of order in the commonest
#: shape there is. It also named none of `proofState`,
#: `attachedTemplate` or `mailMerge`, so a settings part carrying those
#: and nothing from the list got `w:trackRevisions` inserted FIRST,
#: ahead of them. Measured on all four shapes: only a lone
#: `w:revisionView` — the case the test pinned — came out right.
_BEFORE_TRACK = (
    "writeProtection", "view", "zoom", "removePersonalInformation",
    "removeDateAndTime", "doNotDisplayPageBoundaries",
    "displayBackgroundShape", "printPostScriptOverText",
    "printFractionalCharacterWidth", "printFormsData",
    "embedTrueTypeFonts", "embedSystemFonts", "saveSubsetFonts",
    "saveFormsData", "mirrorMargins", "alignBordersAndEdges",
    "bordersDoNotSurroundHeader", "bordersDoNotSurroundFooter",
    "gutterAtTop", "hideSpellingErrors", "hideGrammaticalErrors",
    "activeWritingStyle", "proofState", "formsDesign", "attachedTemplate",
    "linkStyles", "stylePaneFormatFilter", "stylePaneSortMethod",
    "documentType", "mailMerge", "revisionView",
)
_AFTER_TRACK = (
    "doNotTrackMoves", "doNotTrackFormatting", "documentProtection",
    "autoFormatOverride", "styleLockTheme", "styleLockQFSet",
    "defaultTabStop", "autoHyphenation", "consecutiveHyphenLimit",
    "hyphenationZone", "doNotHyphenateCaps", "showEnvelope",
    "summaryLength", "clickAndTypeStyle", "defaultTableStyle",
    "evenAndOddHeaders", "bookFoldRevPrinting", "bookFoldPrinting",
    "bookFoldPrintingSheets", "drawingGridHorizontalSpacing",
    "drawingGridVerticalSpacing", "displayHorizontalDrawingGridEvery",
    "displayVerticalDrawingGridEvery", "characterSpacingControl",
    "noPunctuationKerning", "printTwoOnOne", "strictFirstAndLastChars",
    "savePreviewPicture", "doNotValidateAgainstSchema",
    "saveInvalidXml", "ignoreMixedContent", "alwaysShowPlaceholderText",
    "doNotDemarcateInvalidXml", "saveXmlDataOnly", "useXSLTWhenSaving",
    "showXMLTags", "alwaysMergeEmptyNamespace", "updateFields",
    "footnotePr", "endnotePr", "compat", "docVars", "rsids",
    "attachedSchema", "themeFontLang", "clrSchemeMapping",
    "doNotIncludeSubdocsInStats", "doNotAutoCompressPictures",
    "forceUpgrade", "captions", "readModeInkLockDown", "smartTagType",
    "shapeDefaults", "doNotEmbedSmartTags", "decimalSymbol",
    "listSeparator",
)


def keep_tracking(parts: Parts, source: Parts) -> bool:
    """Carry `<w:trackRevisions/>` across a Compare that dropped it.

    Word's Compare writes a fresh `settings.xml`, so a batch that turned
    Track Changes ON — because the paper had never set it and the
    author's own typing was therefore not being recorded — hands back a
    manuscript with it OFF again. The author then edits a "tracked"
    document and nothing is tracked, which is the quietest way to lose
    an author round: their edits arrive as ordinary text and the next
    reject-all cannot separate them.

    True when it had to put the element back. `source` is the document
    whose setting is being preserved — the baseline the redline was
    built from.
    """
    if _TRACK_ON_RE.search(parts.get(_SETTINGS, b"").decode("utf-8",
                                                            "replace")):
        return False
    if not _TRACK_ON_RE.search(source.get(_SETTINGS, b"").decode("utf-8",
                                                                 "replace")):
        return False
    # An element stating it OFF goes first: carried back means ON, once.
    xml = _TRACK_ANY_RE.sub("", parts.get(_SETTINGS, b"").decode("utf-8",
                                                                  "replace"))
    if not xml:
        return False
    # After the elements that precede it in CT_Settings, or first in the
    # body if none of them is there. Order is not decoration: Word
    # refuses a settings part whose children are out of sequence.
    opened = re.search(r"<w:settings\b[^>]*>", xml)
    if opened is None:
        return False
    shut = xml.rfind("</w:settings>")
    body = (opened.end(), shut if shut != -1 else len(xml))

    # After everything that PRECEDES it and before anything that
    # FOLLOWS. Either bound alone gets it wrong: a part with only
    # followers takes the element first, and a part with only
    # predecessors takes it last, and both are what real settings look
    # like.
    after = max([body[0]] + [xml.index(">", at) + 1
                             for at in _first_opens(xml, _BEFORE_TRACK)])
    before = min([body[1], *_first_opens(xml, _AFTER_TRACK)])
    # A document whose own children are already out of sequence is not
    # this function's to repair; the follower wins, because inserting
    # after one is the arrangement Word refuses.
    at = min(after, before)
    parts[_SETTINGS] = (xml[:at] + _TRACK + xml[at:]).encode("utf-8")
    return True


#: `w:revisionView` in either spelling Word writes: empty, or opened and
#: closed with nothing inside.
_REVISION_VIEW_RE = re.compile(
    r"<w:revisionView\b[^>]*?(?:/>|>\s*</w:revisionView>)")
_VIEW_RE = re.compile(r"<w:view\b[^>]*?(?:/>|>\s*</w:view>)")


def hidden_markup(parts: Parts) -> str:
    """The `w:revisionView` that hides something on open, or "".

    A redline exists to SHOW its revisions. `w:revisionView` with any of
    `w:markup`, `w:insDel`, `w:formatting`, `w:comments` or `w:inkAnnotations`
    off opens the file with that layer hidden, and a reader sees a
    manuscript that looks clean while the package holds thousands of
    marks (FLOPsExport L3, 2026-11-25: 3,670 `w:ins`, opened as nothing).
    No text gate can see it, and neither can a PDF export of the default
    view — it is a setting, not content.
    """
    xml = parts.get(_SETTINGS, b"").decode("utf-8", "replace")
    m = _REVISION_VIEW_RE.search(xml)
    if m is None:
        return ""
    off = re.search(r'\bw:(?:markup|insDel|formatting|comments|'
                    r'inkAnnotations)="(?:0|false|off)"', m.group(0))
    return m.group(0) if off else ""


def show_markup(parts: Parts, source: Parts) -> list[str]:
    """Open a redline the way a redline is read: markup shown.

    Word's Compare result is put in Draft view with markup hidden while
    `tracked.build` works on it — balloon layout is pure cost — and Word
    serialises that WINDOW state into the extracted `settings.xml`:
    ``<w:revisionView w:markup="0"/>`` and ``<w:view w:val="normal"/>``,
    in neither input. Measured on a two-paragraph probe pair, 2026-11-25:
    both elements, every build. Why a FLOPsExport build of 2026-11-15
    carried neither was not found, which is the reason this repairs the
    package rather than the COM window — it holds whatever Word decided
    to persist.

    `w:revisionView` goes whatever it says, since a redline that hides a
    layer is never what is meant; `w:view` is taken from `source`, the
    clean document, or dropped if that has none (Print Layout, Word's
    default). Mutates `parts`; returns one line per element changed.
    """
    xml = parts.get(_SETTINGS, b"").decode("utf-8", "replace")
    if not xml:
        return []
    done: list[str] = []
    if (m := _REVISION_VIEW_RE.search(xml)) is not None:
        xml = xml[:m.start()] + xml[m.end():]
        done.append(f"settings.xml: {m.group(0)} removed (the redline "
                    f"opened with its markup hidden)")
    want = _VIEW_RE.search(source.get(_SETTINGS, b"").decode("utf-8",
                                                              "replace"))
    have = _VIEW_RE.search(xml)
    if have is not None and (want is None or want.group(0) != have.group(0)):
        new = want.group(0) if want is not None else ""
        xml = xml[:have.start()] + new + xml[have.end():]
        done.append(f"settings.xml: {have.group(0)} -> "
                    f"{new or 'none (Print Layout)'}")
    if done:
        parts[_SETTINGS] = xml.encode("utf-8")
    return done


def carry_properties(parts: Parts, source: Parts,
                     tags: tuple[str, ...] = CARRIED_PROPERTIES) -> list[str]:
    """Copy what a document says about ITSELF across a rebuild.

    :func:`restore_parts` one level down. Word's Compare regenerates
    ``docProps/core.xml`` holding only ``lastModifiedBy``, ``revision``,
    ``created`` and ``modified`` — so the part is present, the part-level
    check is satisfied, and ``dc:title``, ``dc:creator``, ``dc:subject``
    and ``cp:keywords`` are gone. LI7's title was set on 2026-08-08 in a
    batch of its own, because Word, Explorer and PDF export were all
    falling back on the filename; it was missing again by 2026-08-11 and
    nobody saw it for four days. Metadata is not tracked-changeable, so
    there is no revision to reject and no text, link or format layer that
    looks at ``docProps`` — only a carry or a warning can catch it.

    Copying the PART wholesale is what this deliberately does not do:
    ``core.xml``'s ``modified`` and ``revision`` belong to the file being
    written, and a redline stamped with its source's save time is a
    worse defect than an untitled one. Hence field by field, and only
    the fields in :data:`CARRIED_PROPERTIES`.

    A value already present is left alone — the target's is the newer
    one, and this is a rescue, not a sync. The part is REBUILT if it is
    missing entirely (Flat OPC carries no ``docProps`` at all), with its
    content-type override and a package relationship on a free id.

    Mutates `parts`; returns the tags carried.
    """
    wanted = {tag: value for tag in tags
              if (value := core_property(source, tag))
              and not core_property(parts, tag)}
    if not wanted:
        return []

    if CORE_PART not in parts:
        parts[CORE_PART] = _EMPTY_CORE.encode("utf-8")
        if _CONTENT_TYPES in parts:
            types = parts[_CONTENT_TYPES].decode("utf-8")
            if f'PartName="/{CORE_PART}"' not in types:
                parts[_CONTENT_TYPES] = _append_before_close(
                    types, "</Types>", _CORE_CT).encode("utf-8")
        if _PKG_RELS in parts:
            rels = parts[_PKG_RELS].decode("utf-8")
            if _rid_for(rels, _PKG_RELS, CORE_PART) is None:
                entry = (f'<Relationship Id="{next_rid(rels)}" '
                         f'Type="{_CORE_REL_TYPE}" Target="{CORE_PART}"/>')
                parts[_PKG_RELS] = _append_before_close(
                    rels, "</Relationships>", entry).encode("utf-8")

    return [tag for tag, value in wanted.items()
            if set_core_property(parts, tag, value)]
