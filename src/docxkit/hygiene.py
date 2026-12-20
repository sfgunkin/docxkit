r"""Document hygiene: parts a manuscript should not carry, glyphs it
should not mix.

Word accumulates parts nobody asked for. The recurring one is the
``customXml/`` bibliography data store, which it injects when a document
has ever seen its citation manager: it is vestigial, it travels into
submissions, and on the DSI paper it needed its own commit to remove.

Dropping the parts is the easy half. The half that goes wrong is the
references: an ``[Content_Types].xml`` Override or a relationship still
pointing at a part that no longer exists is exactly what Word reports as
"unreadable content".

:func:`smarten` is the other hygiene chore: a manuscript mixes straight
and curly quotes because autocorrect ran on some paragraphs and not
others. The matching side of that is already handled everywhere via
``normalize=True``; this is the REPAIR side, run once so the phantom
class of diffs stops existing.

Six halves live beneath this module since 2026-12-20, when it was one
file of 2,331 lines. The first is the bottom: the other five read it
and none of them reads another.

==========================  ==========================================
:mod:`_hygiene_parts`        strip a part tree, prune unreached media;
                             the helpers the other halves share
:mod:`_hygiene_furniture`    headers and footers: restore, compare, read
:mod:`_hygiene_settings`     Track Changes, the markup view, core
                             properties
:mod:`_hygiene_comments`     a comment written twice
:mod:`_hygiene_typography`   the space after a table, curly quotes
:mod:`_hygiene_maths`        the glyphs Word flattens inside OMML
==========================  ==========================================

Every name is re-exported here, private helpers included, so
``from docxkit.hygiene import ...`` and ``hygiene.<name>`` work as they
did. A test that rebinds a name on this module reaches the callers that
read it THROUGH this module (``tracked`` does); a call from one half to
a function in the same half reads that half's own name.
"""
from __future__ import annotations

from ._hygiene_comments import _COMMENT_RE as _COMMENT_RE
from ._hygiene_comments import _comment_counts as _comment_counts
from ._hygiene_comments import _comment_key as _comment_key
from ._hygiene_comments import _comment_note as _comment_note
from ._hygiene_comments import _comment_paragraphs as _comment_paragraphs
from ._hygiene_comments import _dedupe_comment_keys as _dedupe_comment_keys
from ._hygiene_comments import _drop_comment_anchors as _drop_comment_anchors
from ._hygiene_comments import dedupe_comments as dedupe_comments
from ._hygiene_furniture import _DOC_RELS as _DOC_RELS
from ._hygiene_furniture import _FALLBACK_CLOSE as _FALLBACK_CLOSE
from ._hygiene_furniture import _FALLBACK_OPEN_RE as _FALLBACK_OPEN_RE
from ._hygiene_furniture import _ID_RE as _ID_RE
from ._hygiene_furniture import _ON_OFF_FALSE as _ON_OFF_FALSE
from ._hygiene_furniture import _SECT_REF_RE as _SECT_REF_RE
from ._hygiene_furniture import _SECTION_DEFAULTS as _SECTION_DEFAULTS
from ._hygiene_furniture import _SECTION_PROPS as _SECTION_PROPS
from ._hygiene_furniture import Furniture as Furniture
from ._hygiene_furniture import _balanced_end as _balanced_end
from ._hygiene_furniture import _drop_fallbacks as _drop_fallbacks
from ._hygiene_furniture import _free_rid as _free_rid
from ._hygiene_furniture import _furniture_map as _furniture_map
from ._hygiene_furniture import _furniture_print as _furniture_print
from ._hygiene_furniture import _inherited as _inherited
from ._hygiene_furniture import _page_switches as _page_switches
from ._hygiene_furniture import _part_of_rid as _part_of_rid
from ._hygiene_furniture import _prints_of as _prints_of
from ._hygiene_furniture import _references as _references
from ._hygiene_furniture import (
    _restore_section_references as _restore_section_references,
)
from ._hygiene_furniture import _section_bound as _section_bound
from ._hygiene_furniture import _section_refs as _section_refs
from ._hygiene_furniture import _source_type as _source_type
from ._hygiene_furniture import _switched_on as _switched_on
from ._hygiene_furniture import _typed_ref as _typed_ref
from ._hygiene_furniture import _unrename_furniture as _unrename_furniture
from ._hygiene_furniture import furniture as furniture
from ._hygiene_furniture import furniture_changes as furniture_changes
from ._hygiene_furniture import furniture_pages as furniture_pages
from ._hygiene_furniture import furniture_slots as furniture_slots
from ._hygiene_furniture import renumbered_furniture as renumbered_furniture
from ._hygiene_furniture import restore_parts as restore_parts
from ._hygiene_furniture import section_properties as section_properties
from ._hygiene_furniture import unrenumber_furniture as unrenumber_furniture
from ._hygiene_maths import _MATH_T_RE as _MATH_T_RE
from ._hygiene_maths import _OMATH_RE as _OMATH_RE
from ._hygiene_maths import MATH_DOWNGRADES as MATH_DOWNGRADES
from ._hygiene_maths import _as_utf8 as _as_utf8
from ._hygiene_maths import _declined as _declined
from ._hygiene_maths import _downgraded as _downgraded
from ._hygiene_maths import _joined as _joined
from ._hygiene_maths import _restore_by_equation as _restore_by_equation
from ._hygiene_maths import _unambiguous as _unambiguous
from ._hygiene_maths import restore_math_glyphs as restore_math_glyphs
from ._hygiene_parts import _CONTENT_TYPES as _CONTENT_TYPES
from ._hygiene_parts import _OBJECTS as _OBJECTS
from ._hygiene_parts import CUSTOM_XML as CUSTOM_XML
from ._hygiene_parts import _is_rels as _is_rels
from ._hygiene_parts import _put_back as _put_back
from ._hygiene_parts import _reached as _reached
from ._hygiene_parts import prune_media as prune_media
from ._hygiene_parts import strip_parts as strip_parts
from ._hygiene_settings import _AFTER_TRACK as _AFTER_TRACK
from ._hygiene_settings import _BEFORE_TRACK as _BEFORE_TRACK
from ._hygiene_settings import _CORE_CT as _CORE_CT
from ._hygiene_settings import _CORE_REL_TYPE as _CORE_REL_TYPE
from ._hygiene_settings import _EMPTY_CORE as _EMPTY_CORE
from ._hygiene_settings import _PKG_RELS as _PKG_RELS
from ._hygiene_settings import _REVISION_VIEW_RE as _REVISION_VIEW_RE
from ._hygiene_settings import _SETTINGS as _SETTINGS
from ._hygiene_settings import _TRACK as _TRACK
from ._hygiene_settings import _TRACK_ANY_RE as _TRACK_ANY_RE
from ._hygiene_settings import _TRACK_ON_RE as _TRACK_ON_RE
from ._hygiene_settings import _VIEW_RE as _VIEW_RE
from ._hygiene_settings import CARRIED_PROPERTIES as CARRIED_PROPERTIES
from ._hygiene_settings import _first_opens as _first_opens
from ._hygiene_settings import carry_properties as carry_properties
from ._hygiene_settings import hidden_markup as hidden_markup
from ._hygiene_settings import keep_tracking as keep_tracking
from ._hygiene_settings import show_markup as show_markup
from ._hygiene_typography import _CLOSING_SINGLE_RE as _CLOSING_SINGLE_RE
from ._hygiene_typography import _ELISION_RE as _ELISION_RE
from ._hygiene_typography import _MARK_RPR_RE as _MARK_RPR_RE
from ._hygiene_typography import _OPENS_AFTER as _OPENS_AFTER
from ._hygiene_typography import _SPACING_OPEN_RE as _SPACING_OPEN_RE
from ._hygiene_typography import _WT_RE as _WT_RE
from ._hygiene_typography import NOTE_LEADS as NOTE_LEADS
from ._hygiene_typography import SmartenReport as SmartenReport
from ._hygiene_typography import SpacingReport as SpacingReport
from ._hygiene_typography import _declared_before as _declared_before
from ._hygiene_typography import _is_equation_carrier as _is_equation_carrier
from ._hygiene_typography import _is_heading as _is_heading
from ._hygiene_typography import _is_note as _is_note
from ._hygiene_typography import _live_ppr as _live_ppr
from ._hygiene_typography import _opens_a_quote as _opens_a_quote
from ._hygiene_typography import _own_elements as _own_elements
from ._hygiene_typography import _own_spacing as _own_spacing
from ._hygiene_typography import _set_before as _set_before
from ._hygiene_typography import _smarten_para as _smarten_para
from ._hygiene_typography import smarten as smarten
from ._hygiene_typography import smarten_parts as smarten_parts
from ._hygiene_typography import table_spacing as table_spacing
from ._xml import COMMENT_RANGE_START_RE as COMMENT_RANGE_START_RE
from ._xml import COMMENT_REFERENCE_RE as COMMENT_REFERENCE_RE

# Every line below is a deliberate re-export: `as` marks it, or
# ruff --fix strips it and the papers stop importing. The names
# from `_xml`, `package` and `errors` were in this module's namespace
# while it was one file, so they stay reachable through it; the four
# under a private alias cannot carry the `x as x` signal.
from ._xml import COMMENTS as COMMENTS
from ._xml import DOCUMENT as DOCUMENT
from ._xml import HDR_FTR_PART_RE as _HDR_FTR_RE  # noqa: F401
from ._xml import P_TAG_RE as P_TAG_RE
from ._xml import PARA_RE as PARA_RE
from ._xml import T_PARTS_RE as T_PARTS_RE
from ._xml import Parts as Parts
from ._xml import _own_children as _own_children
from ._xml import append_before_close as _append_before_close  # noqa: F401
from ._xml import element_spans as element_spans
from ._xml import escape as escape
from ._xml import live_properties as live_properties
from ._xml import live_section as live_section
from ._xml import mask_volatile_fields as mask_volatile_fields
from ._xml import own_properties as own_properties
from ._xml import section_spans as _section_spans  # noqa: F401
from ._xml import set_para_property as set_para_property
from ._xml import text_parts as text_parts
from ._xml import visible_text as visible_text
from .errors import PackageError as PackageError
from .package import CORE_PART as CORE_PART
from .package import core_property as core_property
from .package import next_rid as next_rid
from .package import relationships as relationships
from .package import rels_name as rels_name
from .package import rid_for as _rid_for  # noqa: F401
from .package import set_core_property as set_core_property
from .package import target_of as target_of

__all__ = [
    "CARRIED_PROPERTIES",
    "CUSTOM_XML",
    "MATH_DOWNGRADES",
    "NOTE_LEADS",
    "Furniture",
    "PackageError",
    "SmartenReport",
    "SpacingReport",
    "carry_properties",
    "dedupe_comments",
    "furniture",
    "furniture_changes",
    "furniture_pages",
    "furniture_slots",
    "hidden_markup",
    "keep_tracking",
    "prune_media",
    "renumbered_furniture",
    "restore_math_glyphs",
    "restore_parts",
    "section_properties",
    "show_markup",
    "smarten",
    "smarten_parts",
    "strip_parts",
    "table_spacing",
    "unrenumber_furniture",
]
