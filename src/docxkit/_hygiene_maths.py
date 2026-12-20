"""The glyphs a Word round-trip flattens inside OMML.

Split out of ``hygiene.py`` on 2026-12-20; import from
:mod:`docxkit.hygiene`.

:data:`MATH_DOWNGRADES` is what Word turns each glyph into, and
:func:`restore_math_glyphs` puts the source's glyphs back wherever the
source says, unambiguously, which one it was.
"""
from __future__ import annotations

import re

from ._xml import Parts

#: What a Word round-trip downgrades inside OMML, and what it becomes.
#: MINUS SIGN is the one that keeps happening: this toolchain writes
#: U+2212 in generated maths (it is the character a minus IS, and it
#: sets with the right width beside a digit), Word's Compare rewrites
#: the OMML while deriving a redline, and the character comes back as
#: an ASCII hyphen. Measured on AFI 2026-08-17: 2 in the baseline, 0 in
#: the built batch, 57 in the PROSE of both — only maths is rewritten.
#:
#: PRIME is the second, found on Aging_Well 2026-08-23: Word's accept
#: path returns U+2032 as an ASCII apostrophe, so a paper writing
#: `\kappa'(a)` or `f'(x)` could not build at all until someone worked
#: out that the derivative was the problem. Loud rather than silent —
#: the build refuses instead of shipping the wrong glyph, which is the
#: gate working — but a refusal nobody can act on costs the same
#: afternoon as a wrong answer.
#: Glyphs Word's Compare/accept round-trip flattens inside `m:t`, and what
#: it flattens each one TO. Every entry was measured on a manuscript, not
#: guessed: U+2212 and U+2032 on LE and LI, then U+1D71A and U+2113 on
#: Aging_Well 2026-08-26, where a `\varrho` discount rate and an `\ell`
#: instrument index came back as their plain cousins in ten and five
#: equations and `tracked.build` refused the batch on gate 4.
#:
#: The DASHES, measured on FLOPsExport 2026-11-25 (`λ ≈ 0.04` U+2013
#: `0.07` came back as `0.04-0.07`, untracked, in both views) and then on a
#: probe
#: pair of thirteen glyphs: the en dash, the em dash, the non-breaking
#: hyphen and the figure dash all come back as a hyphen between digits or
#: letters — and a LEADING en dash comes back as U+2212 instead. So the
#: flattened form is not one character, which is why every dash maps to
#: the hyphen here and the run pass compares the two sides DOWNGRADED:
#: U+2212 and the hyphen are the same key, and the source says which
#: dash it was. NBSP, the thin and narrow spaces, the double prime, the
#: multiplication sign, curly quotes, the ellipsis and the middle dot all
#: came through unchanged, and are not here for that reason.
#:
#: The ASTERISK OPERATOR U+2217, measured on Weddings 2026-12-03: a build
#: holding four of them (and two ASCII asterisks the author typed) came
#: back from Word's `SaveAs2` with six ASCII asterisks and no U+2217.
#: Missing from this map, the glyph made its equations unmatchable — the
#: source key held U+2217, the saved copy the ASCII one — so every minus
#: in the same equations stayed flattened too, and the call said nothing
#: about any of them.
MATH_DOWNGRADES = {"−": "-", "′": "'", "𝜚": "ϱ", "ℓ": "l",
                   "–": "-", "—": "-", "‑": "-", "‒": "-", "∗": "*"}

_MATH_T_RE = re.compile(r"(<m:t[^>]*>)([^<]*)(</m:t>)")
#: One equation. `[ >]` after the name excludes `m:oMathPara`, which
#: WRAPS an `m:oMath` rather than being one; the non-greedy body then
#: closes on the inner `</m:oMath>`, which is the right end for both.
_OMATH_RE = re.compile(r"<m:oMath[ >].*?</m:oMath>", re.DOTALL)


def _downgraded(text: str) -> str:
    for glyph, plain in MATH_DOWNGRADES.items():
        text = text.replace(glyph, plain)
    return text


def _joined(block: str) -> str:
    """One equation's text, with the run boundaries taken out.

    Which is the point: Word re-fragments the runs on the way through
    Compare, so the boundaries are the one thing about an equation that
    cannot be trusted to survive.
    """
    return "".join(m.group(2) for m in _MATH_T_RE.finditer(block))


def _unambiguous(intent: dict[str, set[str]]) -> dict[str, str]:
    """The downgraded forms exactly one source spelling explains.

    Two source spellings that disagree are dropped rather than guessed,
    and a spelling identical to its downgraded form carries no glyph and
    would be a no-op.
    """
    return {plain: next(iter(texts)) for plain, texts in intent.items()
            if len(texts) == 1 and next(iter(texts)) != plain}


def _as_utf8(blob: bytes) -> str | None:
    """The part as text, or None when it is not UTF-8 at all.

    NOT `errors="replace"`, which is what the read-only scanners in this
    module use. This one WRITES BACK, and a lossy decode re-encoded is
    silent corruption: every undecodable byte returns as U+FFFD. A part
    that cannot be read as UTF-8 is not a part this function can act on,
    so it is left byte for byte alone.

    Bare `.decode("utf-8")` was the third option and the worst of them.
    A `customXml/` data store written by another tool in UTF-16 is legal
    and is carried by `restore_parts` — which `tracked.build` calls
    before this — so one third-party store killed the whole build with a
    UnicodeDecodeError, after Word's Compare had already run.
    """
    try:
        return blob.decode("utf-8")
    except UnicodeDecodeError:
        return None


def restore_math_glyphs(parts: Parts, *sources: Parts,
                        declined: list[str] | None = None) -> list[str]:
    """Put back math glyphs a Word round-trip flattened.

    `sources` are the documents this one was DERIVED from — for a
    redline, the original and the clean edit — and they are the
    statement of intent: if the text a run should hold is spelled with
    U+2212 there and with a hyphen here, Word did that, not an author.

    Conservative on purpose, because the two are indistinguishable
    character by character:

    * a run is only repaired when its exact text appears in a source
      with a downgraded glyph put back, so nothing is inferred from
      context;
    * an ambiguous key is dropped — if two source runs share a
      downgraded form and disagree about the glyphs, neither is used,
      since a hyphen inside maths is a legitimate character (a range, a
      variable name) and guessing would rewrite the author's;
    * prose is never touched: only ``m:t``, which is what the
      round-trip rewrites.

    Matched per ``m:t`` first and then per ``m:oMath``, because the same
    round-trip that flattens the glyph also redraws the run boundaries
    around it — see :func:`_restore_by_equation`. The equation pass
    inherits every guard above; it only stops keying on a boundary Word
    is free to move.

    Mutates `parts`; returns one line per run or equation repaired.

    `declined`, when given, gets one line per equation left AS WRITTEN
    because its sources disagree: the guards above are right to refuse,
    but a caller reading "1 repair" could not tell "1 was needed" from
    "8 were declined" (Weddings, 2026-12-03). Each line names the
    equation and the spellings the sources hold for it.
    """
    # EVERY source run, not only the ones carrying a glyph: a source
    # that spells this run with a plain hyphen is exactly the evidence
    # that says "leave it alone", and collecting only the glyph-bearing
    # ones would make that vote invisible.
    intent: dict[str, set[str]] = {}
    equations: dict[str, set[str]] = {}
    for source in sources:
        for name, blob in source.items():
            if not name.endswith(".xml"):
                continue
            if (src_text := _as_utf8(blob)) is None:
                continue
            for m in _MATH_T_RE.finditer(src_text):
                text = m.group(2)
                intent.setdefault(_downgraded(text), set()).add(text)
            for m in _OMATH_RE.finditer(src_text):
                if joined := _joined(m.group(0)):
                    equations.setdefault(
                        _downgraded(joined), set()).add(joined)
    wanted = _unambiguous(intent)
    wanted_equations = _unambiguous(equations)
    if not (wanted or wanted_equations):
        if declined is not None:
            declined.extend(_declined(parts, equations))
        return []

    restored: list[str] = []
    for name, blob in list(parts.items()):
        if not name.endswith(".xml"):
            continue
        if (text := _as_utf8(blob)) is None:
            continue

        def fix(m: re.Match[str], part: str = name) -> str:
            # Keyed on the built run DOWNGRADED, as the source runs are:
            # Word writes a flattened dash as a hyphen in one position and
            # as U+2212 in another (a leading en dash), so the built text
            # is not always the key itself. Which reopens the guard that
            # was retired on 2026-08-19 as unreachable: a run that already
            # says what the source says downgrades to the key too, and is
            # not a repair.
            built = m.group(2)
            back = wanted.get(_downgraded(built))
            if back is None or back == built:
                return m.group(0)
            restored.append(f"{part}: {built!r} -> {back!r}")
            return m.group(1) + back + m.group(3)

        out = _restore_by_equation(_MATH_T_RE.sub(fix, text),
                                   wanted_equations, name, restored)
        if out != text:
            parts[name] = out.encode("utf-8")
    if declined is not None:
        declined.extend(_declined(parts, equations))
    return restored


def _declined(parts: Parts, equations: dict[str, set[str]]) -> list[str]:
    """The equations of `parts` the restore had to leave as written: their
    sources spell them more than one way, and the part holds NONE of
    those spellings. One that holds a source's spelling is not left
    behind — the run pass may just have repaired it, or it was right."""
    out: list[str] = []
    for name, blob in parts.items():
        if not name.endswith(".xml") or (text := _as_utf8(blob)) is None:
            continue
        for m in _OMATH_RE.finditer(text):
            joined = _joined(m.group(0))
            ways = equations.get(_downgraded(joined), set())
            if len(ways) > 1 and joined not in ways:
                out.append(f"{name}: equation {joined!r} left as written — "
                           f"the sources spell it {len(ways)} ways: "
                           + ", ".join(map(repr, sorted(ways))))
    return out


def _restore_by_equation(text: str, wanted: dict[str, str], part: str,
                         restored: list[str]) -> str:
    """The second pass: repair an equation whose RUNS Word refragmented.

    The run map above can only answer for a run whose whole text it has
    seen, and Word's Compare rewrites the glyphs AND redraws the run
    boundaries in the same pass — so a character it could otherwise put
    back is missed whenever the run it lands in is not the run it came
    from. Measured on Aging_Well (A7), 2026-08-27: the source held
    ``'+'`` and ``'𝜚'`` as separate runs, the built batch held ``'+ϱ'``
    as one, no source run holds that key, and `tracked.build` refused
    the whole batch over the one character after restoring fourteen
    others in the same document.

    So when the runs miss, ask the EQUATION. Its joined text has the run
    boundaries taken out of it, which is the only part Word moved; if
    exactly one source equation flattens to the same thing, that is what
    this one is meant to say, and its characters are laid back along
    whatever boundaries the built copy now has.

    Nothing is guessed that the run pass would not have guessed: the
    one-spelling-only guard is the same, applied to a longer key.
    """
    if not wanted:
        return text

    def fix(equation: re.Match[str]) -> str:
        block = equation.group(0)
        built = _joined(block)
        back = wanted.get(_downgraded(built))
        # A length mismatch cannot happen while every downgrade is one
        # character for one — which a test pins, because this walk is
        # positional and would otherwise truncate in silence. It is the
        # belt for the day the table gains a multi-character mapping.
        if back is None or back == built or len(back) != len(built):
            return block
        cursor = 0

        def relay(run: re.Match[str]) -> str:
            nonlocal cursor
            width = len(run.group(2))
            chunk = back[cursor:cursor + width]
            cursor += width
            return run.group(1) + chunk + run.group(3)

        out = _MATH_T_RE.sub(relay, block)
        restored.append(f"{part}: equation {built!r} -> {back!r}")
        return out

    return _OMATH_RE.sub(fix, text)
