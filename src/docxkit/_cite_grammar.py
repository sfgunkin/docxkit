"""The citation GRAMMAR and the parsing built on it.

What a citation looks like in prose, what a reference entry looks like
in a bibliography, and the key that pairs them. Empirically grown: the
comments through this module are a changelog of false positives found
paper by paper, which is why the patterns are cautious about
capitalised adjacency and lead words.

The bottom layer — it imports nothing from the other citation modules.
"""
from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Callable, Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import NamedTuple

from ._xml import (
    RUN_OPEN_RE,
    RUN_RE,
    balanced,
    escape,
    live_properties,
    own_properties,
    run_holds_content,
    run_spans,
    set_run_text,
    span_holding,
    split_run,
    visible_text,
)
from .edit import _locate
from .errors import AnchorError

# A surname starts with a capital — including accented (U+00C0..U+00FF)
# and Latin Extended-A (U+0100..U+017F), because these papers cite
# Mühlbach — and continues with word characters, hyphen, apostrophe
# (straight or typographic) or period.
_NAME_CHAR = r"\w\-'.’"
# The initial capital, in the alphabets these papers cite in. `\w` already
# admits Cyrillic for the REST of a name, so a Russian paper's ministry
# citation was invisible to the finder for want of one character class — and
# the entry it pointed at then read as an orphan nobody cites. Kazakh and
# Ukrainian capitals are here for the same reason: these are Central Asian
# papers. See test_a_cyrillic_citation_is_found for the case.
_CYRILLIC_UPPER = "А-ЯЁЄІЇҐӘҒҚҢӨҰҮҺ"
_NAME = rf"[A-ZÀ-ÿĀ-ſ{_CYRILLIC_UPPER}][{_NAME_CHAR}]*"
# A surname can span tokens two ways: a capitalised prefix particle
# ("De Giorgi", "Van Reenen", "La Porta") and a lowercase join ("Bank of
# England", "Ministry of Health"). Free capitalised adjacency is NOT
# allowed — "As Smith (2020) shows" would file under "As Smith" — so a
# plain multi-word institution ("World Bank") is captured from its last
# word only; :mod:`docxkit.refstyle` reconciles that against the entry.
_PREFIX = r"(?:Da|De|Del|Della|Der|Des|Di|Du|La|Le|Ten|Ter|Van|Von)"
_PARTICLE = r"(?:da|de|del|den|der|des|di|du|la|le|of|ten|ter|van|von)"
# The lowercase particles may also LEAD a surname — "J. van Ours" is
# cited "(Picchio and van Ours 2013)" — except "of", which only joins
# ("Bank of England"): were it allowed to lead, "the work of Smith
# (2020)" would file under "of Smith".
_LEAD = r"(?:da|de|del|den|der|des|di|du|la|le|ten|ter|van|von)"
_SURNAME = (rf"\b(?:{_PREFIX}\s+|{_LEAD}\s+)*{_NAME}"
            rf"(?:\s+{_PARTICLE}(?:\s+{_PARTICLE})*\s+{_NAME})*")
# "Surname", "Surname et al.", "First and Second",
# "First, Second and Third", "First, Second, and Third"
# The trailing possessive is what a chain needs and a bare surname does
# not: the apostrophe is a name character, so "Becker's" is already
# inside _NAME, but "Doepke et al.'s (2019)" ends past it and the whole
# citation was invisible to the finder. :func:`lead_surname` drops the
# suffix again for the key; the SPAN keeps it, because it is what the
# sentence says.
#
# The word that joins the last author on, and the phrase that stands for
# the rest of them — each with its Russian twin, "и" and "и др.". The
# entry reader has split a Russian author field on "и" since it learned
# Cyrillic (`_AUTHOR_SEP_RE`), and the in-text grammar joined on "and"
# and "&" alone: "(Иванов и Петров 2021)" was a citation of Петров, a
# work the list does not hold, and Иванов's entry had no mention
# (review, 2026-12-20). ONE spelling of each, for the four patterns
# that have to agree on where an author ends.
_AND = r"(?:and|&|и)"
_ET_AL = r"(?:et\s+al|и\s+др)"
_AUTHORS = (rf"{_SURNAME}"
            rf"(?:\s+{_ET_AL}\.?)?"
            rf"(?:(?:,\s+|,?\s+{_AND}\s+){_SURNAME})*"
            r"(?:['’]s)?")
_YEAR = r"\d{4}[a-z]?"
_YEAR_RE = re.compile(_YEAR)
# One author, SEVERAL works: "Sen (1985, 1992)", "Rowe and Kahn (1987,
# 1997)", "Sen's capability approach (1985, 1999, 2009)". A pattern that
# took a parenthesis holding exactly one year matched none of them, and
# the group did not degrade to its first work — it produced NO citation
# at all, so the author went missing with the extra years: `refstyle`
# called five cited works uncited and `link_all` skipped three mentions
# while reporting a clean sweep (Aging_Well, 2026-08-21).
#
# The list stops at anything that is not a year, which is what keeps the
# forms around it: "(Cameron et al. 2008, Roodman et al. 2019)" is still
# two works, and "(Sen 1999, 45)" still one work with a locator.
_YEARS = rf"{_YEAR}(?:\s*,\s*{_YEAR})*"
# In-text citations hide inside parenthesis GROUPS, which real papers
# fill with more than one work: "(Bernheim and Rangel 2009; Chetty
# 2015)", "(Cameron et al. 2008, Roodman et al. 2019)", "(e.g., Cahill
# et al. 2015)", "(Smith 2020, p. 45)". A whole-group pattern found none
# of these — the LE audit read ten cited entries as uncited. So the
# group is scanned for citation SEGMENTS, each anchored so its year
# CLOSES it (the group's end, a semicolon, or a comma) — "in Almaty
# 2005 the" does not cite.
_PAREN_RE = re.compile(r"\(([^()]*)\)")
# A group may HOLD one, and the works beside the nested one are then
# invisible to a pattern that refuses a parenthesis: "(Ravallion 2011;
# see also Deaton (2013))" lost Ravallion entirely, and an institutional
# author carrying its own acronym — "(Children's Fund (UNICEF) 2022)" —
# was not a citation at all, so `link_all` minted the entry's bookmark
# and wired no link (BACKLOG S2, 2026-09-18). One level, because that is
# what the forms are: a nested group is an aside or an acronym, never
# another citation list. `_scannable` below walks the group AND the
# groups inside it, so a citation that only the INNER one closes —
# "(see (Smith 2020))" — is still found.
_GROUP_RE = re.compile(r"\(((?:[^()]|\([^()]*\))*)\)")
_SEGMENT_RE = re.compile(rf"({_AUTHORS})\s+({_YEARS})(?=\s*(?:[;,]|$))")
# The narrative parens may carry a locator: "Maestas et al. (2023, p. 45)".
_NARRATIVE_RE = re.compile(
    rf"({_AUTHORS})\s+\(({_YEARS})(?:,\s+pp?\.[^)]*)?\)")
# The year that dates a reference entry. Both house styles occur across
# these papers and a parser that knows only one finds almost nothing:
#     Maestas, Nicole, ... 2023. "Title."      (AFI)
#     Bucher-Koenen, T., and S. Kluth. (2013). "Title."   (LE, HPPA)
# and a third, with no stop after the parenthesised year at all:
#     Denisova, I., ... and E. Zhuravskaya. (2012) “Everyone hates …”
# which parsed as no entry, so its work had none and nothing said so
# (Support for reforms, BACKLOG S2 2026-10-05). Accepted ONLY in
# parentheses and only before a quote or a capital: body prose carries a
# bare year followed by a space on every page. The two lookbehinds are
# one `\(\d{4}[a-z]?`, split because a lookbehind must be fixed-width.
_REF_YEAR_RE = re.compile(
    rf"\(?\b({_YEAR})\b"
    r"(?:\)?\s*[.,]"
    r"|(?:(?<=\(\d{4})|(?<=\(\d{4}[a-z]))\)(?=\s+[\"'“‘«„A-ZА-ЯЁ]))")
# The two stopped forms alone. A HEADING can carry the third form —
# "Appendix A. Results from the LiTS (2016) Survey" — so `_ends_the_list`
# asks which form made a paragraph an entry before letting it keep the
# list open.
_REF_YEAR_STOPPED_RE = re.compile(rf"\(?\b({_YEAR})\b\)?\s*[.,]")
# Zotero leaves field-code preambles in the paragraph text of the first
# reference when it re-runs inside Word.
_ZOTERO_RE = (
    re.compile(r"^\s*ADDIN\s+ZOTERO_(?:BIBL|ITEM)\b.*?CSL_BIBLIOGRAPHY\s+",
               re.DOTALL),
    re.compile(r"^\s*ADDIN\s+ZOTERO_\S+\s+"),
)
# Headings that start and end a reference list. Russian included: the DSI
# methodology document files its under «Литература».
_DEFAULT_HEADINGS = ("References", "Bibliography", "Литература",
                     "Список литературы")
# What comes AFTER a reference list and must not be read as part of it.
# The exhibits, and the journal back matter — a paper whose "Data
# availability" sentence carried a year had that sentence parsed as an
# entry, filed under the surname "The data are drawn from Eurostat", and
# a real "(Eurostat 2023)" then linked to it.
_DEFAULT_STOPS = (
    "Appendix", "Appendices", "Figures", "Tables",
    "Acknowledgement", "Acknowledgements", "Acknowledgment",
    "Acknowledgments", "Data availability", "Data and code",
    "Funding", "Notes", "Endnotes", "Supplementary", "Supporting",
    "Declaration", "Declarations", "Disclosure", "Conflict",
    "Conflicts", "Competing", "Author contributions", "Abbreviations",
    "Ethics", "ORCID",
    "Приложение", "Приложения", "Благодарности", "Финансирование",
    "Примечания", "Сокращения", "Конфликт")
# In these papers the figures and tables are moved below the references,
# so their captions end the list just as a heading would.
_CAPTION_START_RE = re.compile(
    r"^(?:Figure|Table|Рисунок|Таблица)\s+\S+[.:]")
# A repeated-author entry: "———. 2019." or "____. 2019." stands in for the
# author named on the entry above. The space is optional after the
# punctuation — API10 writes "________.(2024)." with none, and missing
# it files the entry under a row of underscores.
_CONTINUATION_RE = re.compile(r"^[-—–_—–]{2,}(?:[.,]\s*|\s)")

# Public names for the grammar and the section markers:
# :mod:`docxkit.refstyle` builds its format checks on the SAME patterns
# rather than defining a second citation grammar that would drift.
AUTHORS_PATTERN = _AUTHORS
YEAR_PATTERN = _YEAR
REF_HEADINGS = _DEFAULT_HEADINGS
REF_STOPS = _DEFAULT_STOPS

# Capitalised words that look like a citation's lead author but are not
# one — "Table (2020)", "in March (2020)". Grown from real false
# positives; used by the link audit here and the format audit in
# :mod:`docxkit.refstyle`.
IGNORED_LEADS = frozenset({
    "Section", "Table", "Figure", "Appendix", "Proposition", "Corollary",
    "Equation", "Step", "Part", "Band", "Index", "Panel", "Model", "Wave",
    "Round", "Vol", "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
})

# A sentence adverb the grammar swallowed as a first author:
# "Similarly, Liebman and Luttmer (2015) show..." reads as a three-author
# citation led by "Similarly". Both audits strip the lead rather than
# drop the citation — the citation itself is real. Found on LE le15 ¶30.
DISCOURSE_LEADS = frozenset({
    "Accordingly", "Additionally", "Alternatively", "Also", "Consequently",
    "Conversely", "Finally", "First", "Fourth", "Further", "Furthermore",
    "Hence", "However", "Importantly", "Indeed", "Instead", "Likewise",
    "Meanwhile", "Moreover", "Nevertheless", "Nonetheless", "Notably",
    "Overall", "Recently", "Relatedly", "Second", "Similarly",
    "Specifically", "Third", "Thus", "Yet",
})
_LEAD_ADVERB_RE = re.compile(r"^([A-ZÀ-ÿĀ-ſ][a-zà-ÿā-ſ]+),\s+(.+)$",
                             re.DOTALL)
# Where one author ends and the next begins, in an in-text chain.
_CHAIN_SPLIT_RE = re.compile(rf",|\s+{_ET_AL}|\s+{_AND}\s+")
# The possessive that ends a name in prose but never in a bibliography:
# "Becker's" straight or typographic, and the plural "the Smiths' (2019)".
_POSSESSIVE_RE = re.compile(r"['’]s?$")


def strip_lead(authors: str) -> str:
    """Drop a leading discourse adverb the grammar mistook for an author."""
    m = _LEAD_ADVERB_RE.match(authors)
    if m and m.group(1) in DISCOURSE_LEADS:
        return m.group(2)
    return authors


def lead_surname(authors: str) -> str:
    """The first author of a chain, as the reference list would file it.

    A POSSESSIVE mention — "Becker's (1981) model", "Doepke et al.'s
    (2019)" — is a citation, and the name the bibliography files it under
    is the plain surname. The apostrophe is a name character (D'Souza,
    O'Brien) so the grammar takes "Becker's" whole and :func:`key_for`
    strips the punctuation without removing the *s*: the key came out
    ``beckers_1981``, matched no entry, and the mention could not be
    linked at all (Parental Style 2026-08-10). Only a TRAILING possessive
    is dropped, so a name whose apostrophe JOINS it is untouched.
    """
    return _POSSESSIVE_RE.sub("", _CHAIN_SPLIT_RE.split(authors)[0].strip())


@dataclass(frozen=True)
class Citation:
    """An in-text citation and where it sits in the paragraph's text."""

    authors: str
    year: str
    start: int
    end: int
    narrative: bool         # "Author (Year)" rather than "(Author Year)"

    @property
    def surname(self) -> str:
        """The first author's surname, as the reference list would file it."""
        return lead_surname(self.authors)

    @property
    def key(self) -> str:
        return key_for(self.surname, self.year)


@dataclass(frozen=True)
class Reference:
    """One entry in the reference list."""

    text: str
    surname: str
    year: str
    index: int              # paragraph index in the document

    @property
    def key(self) -> str:
        return key_for(self.surname, self.year)


#: A surname of two capitalised words or more — the only kind of
#: co-author :func:`known_surnames` hands the scanner; one word the
#: grammar reads on its own. The name class has no period.
_PLAIN_NAME = rf"[A-ZÀ-ÿĀ-ſ{_CYRILLIC_UPPER}][\w'’\-]*"
_MULTI_WORD_NAME_RE = re.compile(rf"{_PLAIN_NAME}(?:\s+{_PLAIN_NAME})+")
#: The separators of an entry's author field: a comma, "&", or the word
#: "and" — or "и", a Russian entry's.
_AUTHOR_SEP_RE = re.compile(r",|&|\band\b|\bи\b")
#: "et al." closing an author field, with whatever separates it.
_ET_AL_TAIL_RE = re.compile(r"[\s,]*\bet\.?\s+al\b\.?$")
#: Given names past this many words are a TITLE, not a name: the field
#: before the year of "Rodrik, Dani. The globalization paradox: ...
#: 2011" is the title, and read as names it filed the entry by "dani the
#: globalization paradox democracy" — 20 corpus findings, 2026-12-11.
_MAX_GIVEN_WORDS = 3


def _is_initials(text: str) -> bool:
    """True for initials as these lists write them — "A.", "J.-P.",
    "M.I.", or a bare "J" when the year's terminator took the period.
    A field made only of these is a name's given half, never a surname.
    Read by `str.isupper`, so "É." and a Cyrillic "А." are initials as
    "A." is: an ASCII class made "É. Berger Gonzalez" a co-author no
    reader saw (review, 2026-12-15)."""
    letters = [t for t in re.split(r"[\s.\-‐]+", text.strip()) if t]
    return bool(letters) and all(len(t) == 1 and t.isupper() for t in letters)


class _AuthorList(NamedTuple):
    """An entry's author field, read as names: what an entry files by."""

    #: the first author's given names, as written ("M. I.")
    given: str
    #: each co-author's SURNAME, as written ("Berger Gonzalez")
    co: tuple[str, ...]
    #: the field closes on "et al.", which names no one
    et_al: bool


def _author_list(text: str) -> _AuthorList | None:
    """An entry's first-author given names and co-authors' surnames.

    THE co-author reader. There were two, with two rules: the scanner's
    (`known_surnames`) knew ASCII initials and the initials-first shape
    only, and `refstyle`'s sort read an inverted two-word surname by its
    last word — so "Ajwad, M. I., & Berger Gonzalez, J. (2018)" told the
    scanner nothing and "Ajwad and Berger Gonzalez (2018)" was read as
    a citation of "Gonzalez (2018)", reported missing (review,
    2026-12-15). One reader, both consumers.

    The author field is everything before the year that dates the entry
    (:data:`_REF_YEAR_RE`, as :func:`parse_reference` reads it). Its
    first segment is the lead surname and its second the lead's given
    names. Every later segment is a co-author in one of the shapes these
    lists use:

    * initials first ("J. Berger Gonzalez", house style): the surname is
      what follows the initials;
    * inverted ("Berger Gonzalez, J.", APA, after "," "&" or "and"): the
      segment before an initials-only segment is the surname whole;
    * inverted with no comma ("Rees H."): the surname is what precedes
      the initials;
    * a full given name first ("Gani Aldashev", Chicago): its last word,
      since nothing in the text says where the given names stop.

    A closing "et al." is no name: `et_al` says it was there.

    None when the field is not a list of names — no year to end it, or
    given names past :data:`_MAX_GIVEN_WORDS` words, which is a title.
    """
    year = _REF_YEAR_RE.search(text)
    if year is None:
        return None
    field = text[:year.start()].strip().rstrip(" .,")
    et_al = (tail := _ET_AL_TAIL_RE.search(field)) is not None
    if tail is not None:
        field = field[:tail.start()]
    parts = [p.strip() for p in _AUTHOR_SEP_RE.split(field)]
    parts = [p for p in parts if p]
    given = parts[1] if len(parts) > 1 else ""
    if len(given.split()) > _MAX_GIVEN_WORDS:
        return None
    rest = parts[2:]
    co: list[str] = []
    for i, part in enumerate(rest):
        if _is_initials(part):
            continue
        words = part.split("(")[0].split() or part.split()
        lo, hi = 0, len(words)
        while lo < hi - 1 and _is_initials(words[lo]):
            lo += 1
        while hi - 1 > lo and _is_initials(words[hi - 1]):
            hi -= 1
        if lo or hi < len(words):
            co.append(" ".join(words[lo:hi]))
        elif i + 1 < len(rest) and _is_initials(rest[i + 1]):
            co.append(" ".join(words))
        else:
            co.append(words[-1])
    return _AuthorList(given=given, co=tuple(co), et_al=et_al)


class KnownSurnames(tuple[str, ...]):
    """What :func:`known_surnames` answers: the surnames, as a tuple —
    and, beside them, WHO WROTE WITH WHOM.

    `chains` is one `(year, first author, co-authors)` per entry that
    has co-authors. It rides on the tuple because every scanner already
    hands that tuple to :func:`find_citations`, and the question it
    answers is the scanner's: see :func:`_unlicensed_join`.
    """

    chains: tuple[tuple[str, str, frozenset[str]], ...] = ()
    #: `(year, surname)` of every entry, as filed: what a citation of
    #: one name finds without any joining.
    leads: frozenset[tuple[str, str]] = frozenset()


_NOTHING_KNOWN = KnownSurnames()


def known_surnames(entries: Iterable[Reference]) -> KnownSurnames:
    """Every surname the reference list spells, for :func:`find_citations`.

    Each entry's lead surname, and each CO-author's surname of two
    capitalised words, as :func:`_author_list` reads them. The second
    half is what the scanner cannot infer: it refuses free capitalised
    adjacency, so "Ajwad and Berger Gonzalez (2018)" read as a citation
    of "Gonzalez (2018)" — refstyle reported a missing and an uncited
    reference for one correct citation, and `link` left the mention
    plain (LFP_Inflows_ECA, KGZ note, 2026-12-02)."""
    lead: set[str] = set()
    co: set[str] = set()
    chains: list[tuple[str, str, frozenset[str]]] = []
    leads: set[tuple[str, str]] = set()
    for ref in entries:
        lead.add(ref.surname)
        leads.add((ref.year[:4], ref.surname))
        names = _author_list(ref.text)
        if names is not None:
            co.update(n for n in names.co if _MULTI_WORD_NAME_RE.fullmatch(n))
            if names.co:
                chains.append((ref.year[:4], ref.surname,
                               frozenset(names.co)))
    known = KnownSurnames(sorted(n for n in lead | co if n))
    known.chains = tuple(chains)
    known.leads = frozenset(leads)
    return known


#: A Russian "и" JOINING two names of a chain — not the "и" of "и др.".
_RU_JOIN_RE = re.compile(r",?\s+и\s+(?!др\b)")


#: How a Russian surname DECLINES, as (what the nominative ends in, how
#: much of that to drop for the stem, the endings the oblique cases put
#: on the stem). The first row whose ending fits is the surname's; one
#: that fits none (Шевченко, Гюго, anything not Cyrillic) does not
#: decline and matches only itself.
#:
#: The endings are the genitive, dative, accusative, instrumental and
#: prepositional singular: every form a sentence can put a cited author
#: in. Row by row, with the forms each one admits:
#:
#: * indeclinable Черных, Долгих: none;
#: * adjectival masculine, Достоевский / Белый / Толстой: Достоевского,
#:   Достоевскому, Достоевским (Белым), Достоевском;
#: * adjectival feminine, Ковалевская: Ковалевской (all four oblique
#:   cases; Ковалевскою), Ковалевскую;
#: * feminine and masculine nouns and possessives ending as Иванова and
#:   Окуджава do: Ивановой (Ивановою), Иванову, Окуджавы, Окуджаве,
#:   and Глинки for a stem that takes the other vowel;
#: * ending as Данелия does: Данелии, Данелие, Данелию, Данелией;
#: * soft masculine, Гоголь and Гайдай: Гоголя, Гоголю, Гоголем, Гоголе;
#: * masculine on a consonant, the possessive type (Иванов, Пушкин) and
#:   every other, foreign ones included (Парсонс, Кузьмич): Иванова,
#:   Иванову, Ивановым, Парсонсом, Кузьмичем, Иванове.
#:
#: Closed, and only ENDINGS: no row adds a derivational suffix, so
#: Белов is not Беляев, Орлов is not Орлик, and Кимов is not Ким. The
#: plurals (Ивановы, Ивановых) are deliberately absent: a couple or a
#: family is not the author an entry is filed under.
_RU_CASES: tuple[tuple[tuple[str, ...], int, tuple[str, ...]], ...] = (
    (("ых", "их"), 0, ()),
    (("ий", "ый", "ой"), 2, ("ого", "ому", "им", "ым", "ом")),
    (("ая",), 2, ("ой", "ою", "ую")),
    (("а",), 1, ("ой", "ою", "у", "ы", "и", "е")),
    (("я",), 1, ("и", "е", "ю", "ей")),
    (("ь", "й"), 1, ("я", "ю", "ем", "е")),
    (tuple("бвгджзклмнпрстфхцчшщ"), 0, ("а", "у", "ым", "ом", "ем", "е")),
)


def _same_russian_name(said: str, filed: str) -> bool:
    """Is `said` the surname `filed`, in whatever CASE the sentence
    needed? "У Парсонса и Гилмура (2019)" names Парсонс and Гилмур.

    Equal, or the entry's surname with one of ITS OWN case endings
    (:data:`_RU_CASES`) — read from the entry outwards, never the other
    way, so a name is not matched to a shorter one it merely contains.
    The first version asked for a shared stem and at most three letters
    past it on either side, and that is also what separates one surname
    from another: Белов passed as Беляев (second re-check, 2026-12-20).

    One collision is in the language and not in the rule: "Петрова" is
    the genitive of Петров and the nominative of Петрова.
    :func:`_unlicensed_join` settles it before asking here.
    """
    a = said.casefold().replace("ё", "е")
    b = filed.casefold().replace("ё", "е")
    if a == b:
        return True
    for nominative, drop, endings in _RU_CASES:
        if b.endswith(nominative):
            stem = b[:len(b) - drop]
            return any(a == stem + e for e in endings)
    return False


def _unlicensed_join(authors: str, years: str, known: KnownSurnames) -> int:
    """Where in `authors` the citation really starts: 0, or past the
    last "и" when nothing in the reference list joins these names.

    "и" is the word a Russian chain is joined with AND the word a
    Russian sentence is: "По данным Росстат и Иванов (2021)" cites
    Иванов. Joined on sight, it was an unmatched "Росстат и Иванов
    (2021)" — or, with a Росстат entry of that year in the list, a link
    to Росстат across both names and nothing for Иванов (re-check,
    2026-12-20). Nothing in the sentence tells the two apart. The LIST
    does: the names are one citation when an entry of that year has the
    first as its first author and the others among its co-authors, and
    otherwise the last name stands alone, which is how it was read
    before "и" joined anything.

    EXACT comes first, and in this order. The names as an entry spells
    them, to the letter, are that entry's. Failing that, a last name
    that is to the letter the surname an entry of that year is filed
    under (`leads`) is the old reading, and it stands: nothing is
    joined. That is what keeps "Иванов и Петрова (2021)" for "Петрова,
    А. (2021)" when the list also holds Иванов and Петров's joint
    paper, whose co-author in the genitive is spelt the same (second
    re-check, 2026-12-20). Only then are the names tried as CASE forms
    of an entry's (:func:`_same_russian_name`).

    KNOWN GAP. The WHOLE chain must be an entry's. In "По данным
    Росстат, Иванов и Сидоров (2020)" the comma has made the sentence's
    own noun the chain's head, no entry has those three, and the
    citation is cut to an unmatched "Сидоров (2020)" although Иванов
    and Сидоров's paper is listed. Accepting a listed TAIL and leaving
    the head to :func:`resolve_lead` was tried and withdrawn the same
    day: when the head has an entry of its own in that year
    `resolve_lead` keeps it, and the whole span was linked to Росстат
    (2020) with no finding anywhere (third re-check, 2026-12-20). An
    unmatched citation is reported; a wrong link is not.
    """
    joins = list(_RU_JOIN_RE.finditer(authors))
    if not joins:
        return 0
    said = [n for n in (_POSSESSIVE_RE.sub("", p.strip())
                        for p in _CHAIN_SPLIT_RE.split(authors)) if n]
    cited = {y[:4] for y in _YEAR_RE.findall(years)}
    chains = [c for c in known.chains if c[0] in cited]
    if _listed_together(said, chains, str.__eq__):
        return 0
    if any((year, said[-1]) in known.leads for year in cited):
        return joins[-1].end()
    if _listed_together(said, chains, _same_russian_name):
        return 0
    return joins[-1].end()


def _listed_together(said: Sequence[str],
                     chains: Iterable[tuple[str, str, frozenset[str]]],
                     same: Callable[[str, str], bool]) -> bool:
    """Does an entry have these names — ALL of them — as its first
    author and co-authors, by the given test of sameness?"""
    return any(
        same(said[0], first)
        and all(any(same(n, c) for c in co) for n in said[1:])
        for _, first, co in chains)


def key_for(surname: str, year: str) -> str:
    """The anchor key for a citation: ``maestas_2023``.

    Lower-cased and stripped of punctuation so that "Mühlbach", "Muhlbach"
    and "Mühlbach," all land on one anchor.
    """
    slug = re.sub(r"[^\w]+", "", surname.replace("’", "").replace("'", ""))
    return f"{slug.lower()}_{year}"


# ------------------------------------ a surname as a bookmark spells it ---
#
# Here, and not in `_cite_build` where they were written, because BOTH
# ends read a bookmark's name against a surname: the builder to mint a
# marker and know it again, the audit to say whose marker it is. The
# audit had the question and not the answer — see `_stems`.

#: Cyrillic -> Latin, enough for the Russian and Kazakh names these papers
#: cite. Not a standard transliteration: it exists so a bookmark name has
#: Latin letters to be built from.
_CYRILLIC = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Д": "D", "Е": "E", "Ж": "Zh",
    "З": "Z", "И": "I", "К": "K", "Л": "L", "М": "M", "Н": "N", "О": "O",
    "П": "P", "Р": "R", "С": "S", "Т": "T", "У": "U", "Ф": "F", "Х": "Kh",
    "Ц": "Ts", "Ч": "Ch", "Ш": "Sh", "Щ": "Shch", "Ъ": "", "Ы": "Y",
    "Ь": "", "Э": "E", "Ю": "Yu", "Я": "Ya",
    "Ә": "A", "Ғ": "G", "Қ": "K", "Ң": "N", "Ө": "O", "Ұ": "U", "Ү": "U",
    "Һ": "H", "І": "I", "Є": "Ye", "Ї": "Yi",
}
_CYRILLIC.update({k.lower(): v.lower() for k, v in list(_CYRILLIC.items())})


def _ascii_stem(surname: str) -> str:
    """The Latin letters a bookmark name is built from.

    Stripping non-ASCII outright gave "Aczél" the stem "Aczl", and a Cyrillic
    institution no stem at all — so its name became the bare year, "2026",
    which `_cite_audit._KEY_SHAPE_RE` does not accept as a key. `link_all` then
    failed to recognise its own marker on the next run and minted "2026_2",
    then "2026_3": the pass advertises idempotency and quietly lost it.

    Accents fold and Cyrillic transliterates, so the stem is stable and still
    readable. A surname with no Latin letters at all falls back to "Ref", which
    is key-shaped and therefore reusable.
    """
    out = []
    for ch in unicodedata.normalize("NFKD", surname):
        if unicodedata.combining(ch):
            continue
        out.append(_CYRILLIC.get(ch, ch))
    # LETTERS only: _KEY_SHAPE_RE's alpha group is [A-Za-z][A-Za-z.]*, so a
    # digit anywhere in the stem costs the name its key shape — which is the
    # whole point of having one.
    stem = re.sub(r"[^A-Za-z]", "", "".join(out))
    return stem or "Ref"


#: The particles a surname may OPEN on, in either case: the entry says
#: "Van der Linden", the text "van der Linden", and a key often drops them.
_LEADING_PARTICLES_RE = re.compile(rf"^(?:(?:{_LEAD}|della)\s+)+",
                                   re.IGNORECASE)


def _stems(r: Reference) -> set[str]:
    """The spellings a bookmark may file this work's surname under.

    BOTH stems: the current one, and the strip-only stem earlier runs
    minted. A document linked before `_ascii_stem` existed carries
    «Aczl1966», and recognising only «Aczel» would orphan it and mint a
    second marker.

    And each of them for the surname WITHOUT its leading particles too.
    Misconceptions files "Van der Linden, S. (2015)" as ``Linden2015``,
    the usual citation-key habit, and with only «vanderlinden» to go on
    the entry's own bookmark was not recognised: a whole-document pass
    minted a second one beside it, and ``only=["Linden2015"]`` selected
    nothing and said nothing (BACKLOG, 2026-10-25; filed as a case
    mismatch, which it was not — "Van" and "van" fail alike).

    The AUDIT reads a marker by these too (`_cite_audit._marker_owner`,
    `_foreign_owner`). It compared the name with the surname stripped of
    punctuation and nothing else, so the builder's own `Muhlbach2020` on
    "Mühlbach, N. (2020)" and `Ivanov2021` on «Иванов» had no owner: the
    work was not known to be linked, and a later mention of it worded
    unlike the linked one was an UNLINKED finding where the same
    sentence about "Smith" is a later mention (review, 2026-12-20).
    """
    out: set[str] = set()
    for name in {r.surname, _LEADING_PARTICLES_RE.sub("", r.surname)}:
        out |= {_ascii_stem(name).casefold(),
                re.sub(r"[^0-9A-Za-z]", "", name).casefold()}
    return out


# ------------------------------------ the keys an entry answers to ---
#
# Here for the same reason as the stems above: `_cite_build` wrote them
# to decide what a citation links to, and `_cite_audit` asks the same
# question to decide whether a citation's WORK is linked. It answered
# from the canonical keys alone -- see `_answers`.

_ACRONYM_RE = re.compile(r"\(([A-Z]{2,})\)")


def _entry_keys(r: Reference) -> set[str]:
    """Every citation key this entry can answer to.

    Beyond the canonical key, an entry licenses (found on LE le15 and
    API10):

    - the acronym it names itself by — "Health Promotion Board (HPB).
      (2023)." is what "(HPB 2023)" cites;
    - its all-caps lead token — "UNDP (United Nations Development
      Programme). (2025)." files under the acronym itself, which falls
      out of the word-run rule below rather than needing its own;
    - its own initialism — "United Nations, Department of..." is cited
      "(UN 2024)" and "World Health Organization" "(WHO 2015)"; the
      reader connects those without a map, so the audit must too;
    - every word RUN of a multi-word institutional name, because the
      citation grammar refuses free capitalised adjacency (or "As
      Smith" would be a surname): a narrative "World Bank (2025a)" is
      captured as "Bank (2025a)", and "(World Bank 2024)" must find
      the entry filed under "World Bank Group".

    An abbreviation that is neither named nor an initialism — a paper
    citing "(GoK 2021)" for "Government of Kazakhstan" — stays a
    finding; that map is the paper's, passed via ``aliases``.
    """
    keys = {r.key}
    m = _REF_YEAR_RE.search(r.text)
    head = r.text[:m.start()] if m else r.text
    for acro in _ACRONYM_RE.findall(head):
        keys.add(key_for(acro, r.year))
    words = r.surname.split()
    # The all-caps lead token needs no rule of its own. It had one, and
    # four mutants lived in it because it could not change the answer:
    # with a single word `words[0]` IS the surname, so its key is
    # `r.key`; with more, the word RUN at i=0, j=1 is exactly that word.
    # Found the same way as `label_extent`'s dead leftward walk
    # (2026-08-16), and `test_an_ALL_CAPS_lead_token_is_a_key_of_its_own`
    # holds the behaviour it was meant to provide.
    if len(words) > 1:
        for i in range(len(words)):
            for j in range(i + 1, len(words) + 1):
                keys.add(key_for(" ".join(words[i:j]), r.year))
        initials = "".join(w[0] for w in words if w[0].isupper())
        if len(initials) >= 2:
            keys.add(key_for(initials, r.year))
    return keys


def _answers(entries: list[Reference],
             ) -> tuple[dict[str, str], dict[str, list[Reference]]]:
    """Which entries each citation key reaches: `(answers, by_key)`.

    `answers` maps every key a citation can be written under to the key
    its entries are filed by, and `by_key` holds those entries. One
    entry is a link; several are a citation this pass cannot choose
    between, and `_cite_build._ambiguity` says so.

    The audit asks it too, of a mention it found unlinked: is the WORK
    this names linked anywhere? It looked the citation's literal key up
    among the entries' own, so "(WHO 2015)" after a linked "World Health
    Organization (2015)" was an UNLINKED finding on a paper `link_all`
    had just finished, where a later "Smith (2019)" is a later mention.

    Two rules, in this order, and both were missing while the keys were
    handed out by `setdefault` in list order (review, 2026-12-20):

    * **An entry's OWN key is its own.** Every word run of an
      institution's name is a key (:func:`_entry_keys`), so "Government
      of Kazakhstan" licenses "Kazakhstan" — and, listed first, took
      "(Kazakhstan 2020)" from the entry filed under exactly that name.
    * **A short form two entries license belongs to neither.** "UN" is
      a word of "UN Women" and the initials of "United Nations"; the
      first in the list won, was linked and bookmarked, and the report
      said linked. Filed under the short form itself, with both entries,
      it is the two-Smiths case and is reported the same way. The
      paper's `aliases` settle it: they map to a surname, which is an
      exact key.
    """
    by_key: dict[str, list[Reference]] = {}
    for r in entries:
        by_key.setdefault(r.key, []).append(r)
    licensed: dict[str, dict[str, Reference]] = {}
    for r in entries:
        for k in _entry_keys(r):
            if k not in by_key:
                licensed.setdefault(k, {}).setdefault(r.key, r)
    answers = {key: key for key in by_key}
    for k, owners in licensed.items():
        if len(owners) == 1:
            answers[k] = next(iter(owners))
        else:
            answers[k] = k
            by_key[k] = list(owners.values())
    return answers, by_key


def resolve_lead(c: Citation, *,
                 known: Collection[str] = (),
                 ignore: Collection[str] = ()) -> Citation:
    """The citation without the lead word the grammar mistook for an author.

    "Word, First and Second" is exactly the shape of a three-author
    citation, so the grammar swallows whatever capitalised word sits
    before the comma. Two kinds really occur:

    * a sentence adverb — "Similarly, Liebman and Luttmer (2015)" (LE
      le15 ¶30), handled by the closed :data:`DISCOURSE_LEADS` list;
    * the tail of a longer capitalised phrase, which the grammar can
      only capture from its last word because free capitalised adjacency
      is not a surname — "in the United Kingdom, Chan and Koo (2011)"
      files under "Kingdom" (Parental Style). That left the mention
      unlinked, reported an already-linked one as UNLINKED, and had
      :mod:`docxkit.refstyle` asking the author for "Kingdom et al."

    Syntax cannot tell the second from a real three-author chain:
    "Kingdom, Chan and Koo" and "Chan, Koo and Smith" are the same
    string shape. So it is decided on EVIDENCE. Pass ``known``, the keys
    the reference list answers to, and the head is dropped only when the
    bibliography files nothing under it at ANY year and does file the
    next name at this citation's year.

    With no evidence — no ``known``, or neither name listed — the
    citation comes back untouched and is reported unmatched. What that
    leaves is narrow: a citation whose lead author is missing from the
    bibliography while a co-author has an entry of the same year. A
    document in that state has a worse problem than this link.

    ``ignore`` is the third kind, and the one an UNLINKED manuscript
    needs: a word the PAPER has declared is not an author. "…national
    Labor Force Surveys and ILOSTAT (2024) data…" is the two-author
    pattern with a capitalised common noun in front, and with no
    apparatus to read there is no fact to correct it with (Aging_Well,
    2026-08-21). Dropping the whole citation instead — which is what a
    caller filtering on the surname does — takes the REAL half with it,
    and ILOSTAT's entry is then reported as uncited: one false finding
    traded for another. So the head is stripped and the rest kept.

    The SPAN moves with the text. Trimming only ``authors`` left the
    hyperlink wrapping "Similarly, Liebman and Luttmer (2015)" — the
    right target under the wrong words, in every paper linked so far.
    """
    authors = strip_lead(c.authors)
    if known:
        authors = _drop_unlisted_head(authors, c.year, known)
    if ignore:
        authors = _drop_ignored_head(authors, ignore)
    if authors == c.authors:
        return c
    return replace(c, authors=authors,
                   start=c.start + len(c.authors) - len(authors))


# The word immediately before a span, across a space or a NON-BREAKING
# space — Word writes the latter inside an institution's name.
_PREV_WORD_RE = re.compile(r"(\S+)[ \u00a0]+$")
# Punctuation that ends a name: whatever precedes it belongs to a
# different phrase, however well its words match.
_STOPS_A_NAME = ",;:.…)]"
# …and punctuation that OPENS one. The word carrying it is part of the
# name; anything before it is not, so the walk takes it and stops.
_OPENS_A_PHRASE = "([{«\"'“"


def _bare(word: str) -> str:
    return re.sub(r"[^\w]", "", word).casefold()


def extend_to_name(text: str, c: Citation, name: str) -> Citation:
    """Widen a citation's span back over the institutional name it ends.

    The grammar captures a plain multi-word institution from its LAST
    word only — free capitalised adjacency is not a surname, or "As
    Smith" would be one. That is right for FINDING the entry, which
    answers to every word run of its name. It is wrong for the LINK: the
    Global Initiative to End All Corporal Punishment, cited "(End
    Corporal Punishment 2024)", was underlined from "Punishment"
    (Parental Style). The underline is what a reader sees.

    The entry's own filed name says how far back to go: a preceding word
    counts only if the entry names it, so ordinary prose ("the", "in")
    stops the walk, and so does punctuation. The span then settles on a
    capitalised word — an institution's name does not begin with "of".
    Anything else is returned untouched, including a chain of human
    authors and an acronym the name does not spell.
    """
    if len(_CHAIN_SPLIT_RE.split(c.authors)) > 1:
        return c                       # a chain of authors, not a name
    words = {_bare(w) for w in name.split()}
    if len(words) < 2 or _bare(c.authors.split()[0]) not in words:
        return c
    at = c.start
    while (m := _PREV_WORD_RE.search(text[:at])):
        word = m.group(1)
        if word[-1] in _STOPS_A_NAME or _bare(word) not in words:
            break
        at = m.start(1)
        if word[0] in _OPENS_A_PHRASE:     # "(End Corporal Punishment"
            break
    # Settle on a capital: the walk may have crossed "of" or "to", and the
    # word it stopped on can carry the citation group's own "(".
    for wm in re.finditer(r"\S+", text[at:c.start]):
        first = re.search(r"[^\W\d_]", wm.group(0))
        if first is not None and first.group(0).isupper():
            return replace(c, start=at + wm.start() + first.start())
    return c


def _settled_by_context(text: str, c: Citation,
                       hits: list[Reference]) -> list[Reference]:
    """Of the entries a SHORT FORM reached, those the words before it name.

    The grammar takes a plain institution from its last word, so "The
    World Bank (2020)" arrives as "Bank (2020)" — and with an Asian
    Development Bank of that year in the list, two entries license it.
    That is reported as ambiguous, rightly, when "Bank (2020)" is all
    the sentence says. Here it is not: the capitalised words standing
    before it are part of the name, and the pass that reported it had
    linked nothing where the old first-in-the-list rule linked one —
    the right one or the wrong one, by list order (re-check,
    2026-12-20).

    So the name is widened leftwards through that run, longest first,
    across a no-break space as :func:`extend_to_name` walks it, and the
    entries kept are those that license the wider name (their own key,
    or a word run of it: "World Bank" for "World Bank Group"). The
    first width any entry answers to decides. `hits` comes back as it
    was when one entry or one key is all there is, or when no width
    helps — the caller reports what is left.
    """
    if len({r.key for r in hits}) < 2:
        return hits
    run: list[str] = []
    before = text[:c.start]
    while (m := _PREV_WORD_RE.search(before)):
        word = m.group(1).lstrip(_OPENS_A_PHRASE)
        if not word[:1].isupper() or word[-1] in _STOPS_A_NAME:
            break
        run.insert(0, word)
        before = before[:m.start(1)]
        if word != m.group(1):             # it opened the phrase
            break
    for k in range(len(run)):
        key = key_for(" ".join([*run[k:], c.surname]), c.year)
        if left := [r for r in hits if key in _entry_keys(r)]:
            return left
    return hits


#: where one author ends and the NEXT begins — the same separators
#: :data:`_AUTHORS` joins a chain with, read left to right
_FIRST_SEP_RE = re.compile(rf",\s+|,?\s+{_AND}\s+")


def _drop_ignored_head(authors: str, ignore: Collection[str]) -> str:
    """Strip a lead the paper has declared is not an author.

    Only from a CHAIN, and only the head: a lone ignored word ("Table
    (2020)") has no rest to keep, and its caller filters it out
    afterwards. Repeated, so "Surveys and Table and ILOSTAT" reduces
    the whole way down.

    The contract is the ignore list's own: this word is NEVER an author.
    A paper that cites James March has to take "March" off its list —
    which is already true today, because a caller filtering on the
    surname drops that citation whole. What changes is the failure:
    narrowed and visible rather than silently absent from both the audit
    and the linker.
    """
    ignored = {s.casefold() for s in ignore}
    while (m := _FIRST_SEP_RE.search(authors)) is not None:
        head, rest = authors[:m.start()], authors[m.end():]
        if _POSSESSIVE_RE.sub("", head).casefold() not in ignored or not rest:
            break
        authors = rest
    return authors


def _drop_unlisted_head(authors: str, year: str,
                        known: Collection[str]) -> str:
    head, sep, rest = authors.partition(",")
    if not sep or not (rest := rest.strip()):
        return authors
    # `key_for(head, "")` is the key's alpha part with its separator —
    # "kingdom_" — so this asks "filed under that name at any year".
    prefix = key_for(head.strip(), "")
    if any(k.startswith(prefix) for k in known):
        return authors
    return rest if key_for(lead_surname(rest), year) in known else authors


def anchor_names(key: str) -> tuple[str, str]:
    """(citation anchor, reference anchor) for a key.

    The house convention across these papers: the in-text mention is
    wrapped in ``cite_<key>`` and links to ``ref_<key>``; the reference
    entry is wrapped in ``ref_<key>`` and links back to ``cite_<key>``.
    That pairing is what makes the links bidirectional, and what
    :func:`check_citations` audits.
    """
    return f"cite_{key}", f"ref_{key}"


# Every citation form carries a four-digit year. One C-speed scan
# rejects the ~90% of paragraphs that cannot cite before the expensive
# author grammar runs — the audits call this on every paragraph of
# every document they touch.
_YEAR_HINT_RE = re.compile(r"[12]\d{3}")


#: No work in these papers is published after this. A four-digit PAGE
#: number is indistinguishable from a year by shape, so the ordering
#: rule below does most of the work and this is the backstop for a
#: locator that happens to sort after the year it follows.
_LATEST_PLAUSIBLE_YEAR = 2100


def _works(found: list[re.Match[str]]) -> int:
    """How many of a group's four-digit numbers are WORKS, not a locator.

    "Sen (1985, 1992)" is two works; "Acemoglu and Robinson (2012,
    1215)" is one work and a page. Both read as a comma-separated list
    of years, and a locator of four digits is routine — AER, JPE and QJE
    volumes all run past page 1000 — so counting it as a second work
    invented a citation of the year 1215, reported the phantom as
    `UNLINKED: "1215)"`, and inflated the `Mentions: X of Y linked`
    completeness line by one per occurrence.

    A list of one author's works runs FORWARD, so a number earlier than
    the first year is a page and closes the list. The upper bound
    catches the other direction, where a page sorts after the year it
    follows.
    """
    first = int(found[0].group(0)[:4])
    n = 1
    for m in found[1:]:
        year = int(m.group(0)[:4])
        if year < first or year > _LATEST_PLAUSIBLE_YEAR:
            break
        n += 1
    return n


def _per_year(authors: str, years: str, *, at: int, years_at: int,
              end: int, narrative: bool) -> list[Citation]:
    """One :class:`Citation` per year in a group, spans TILING the match.

    "Rowe and Kahn (1987, 1997)" cites two works and a reader clicks two
    labels: "Rowe and Kahn (1987" and "1997)". So the matched span is
    cut at the commas rather than repeated — the first piece carries the
    authors and its own year, each later piece carries just its year,
    and the last takes whatever closed the match. Overlapping spans
    would be worse than the defect: the linker wraps each one, and two
    hyperlinks over the same words is the shape `audit_links` calls a
    DOUBLED LINK.

    A single year is the whole match, exactly as before — and so is a
    year followed by a four-digit PAGE (:func:`_works`), whose span
    keeps the locator because that is what the sentence says.
    """
    found = list(_YEAR_RE.finditer(years))
    found = found[:_works(found)]
    return [Citation(
        authors=authors, year=m.group(0),
        start=at if i == 0 else years_at + m.start(),
        end=end if i == len(found) - 1 else years_at + m.end(),
        narrative=narrative) for i, m in enumerate(found)]


#: The two END tiles of a narrative year list, as :func:`_per_year` cuts
#: them, each with the context that makes it one: "Sen (1985" is a tile
#: when more years and the closing bracket follow it, "1992)" when an
#: opened list of years runs up to it. The last tile "takes whatever
#: closed the match", so it may carry the narrative form's locator.
_TILE_OPENS_RE = re.compile(rf"\({_YEAR}$")
_TILE_GOES_ON_RE = re.compile(rf"(?:\s*,\s*{_YEAR})+(?:,\s+pp?\.[^()]*)?\)")
_TILE_CLOSES_RE = re.compile(rf"{_YEAR}(?:,\s+pp?\.[^()]*)?\)")
_TILE_CAME_FROM_RE = re.compile(rf"\({_YEAR}(?:\s*,\s*{_YEAR})*\s*,\s*$")


def year_list_tile(text: str, label: str,
                   linked: str | None = None) -> bool:
    """Is `label`, somewhere in `text`, one tile of a narrative year list?

    "Sen (1985, 1992)" is two works under two links, and the links TILE
    the group — "Sen (1985" and "1992)" — because overlapping ones would
    be a DOUBLED LINK (:func:`_per_year`). Each end tile holds one
    bracket of the pair, which is also what a damaged span looks like,
    and `audit_links` reported both halves of every such citation as
    UNBALANCED SPAN on the output of `link_all` itself (review,
    2026-12-20). The label cannot tell the two apart; what stands NEXT
    to it can, and this reads that with the grammar's own year.

    Middle tiles ("1990" of three) are balanced and never asked about.

    `linked` is the same text with every character inside a link masked
    (`masked_visible_text(links_only=True)`), and given it only a place
    where the label IS a link is asked. Without it "somewhere" excused
    a damaged span whenever the same characters ended a real year list
    elsewhere in the paragraph, in plain text (re-check, 2026-12-20).
    """
    found: list[int] = []
    at = text.find(label) if label else -1
    while at >= 0:
        if linked is None or linked[at:at + len(label)].count("\x00") \
                == len(label):
            found.append(at)
        at = text.find(label, at + 1)
    first = _TILE_OPENS_RE.search(label)
    if first is not None and "(" not in label[:first.start()] \
            and ")" not in label:
        return any(_TILE_GOES_ON_RE.match(text, at + len(label))
                   for at in found)
    if _TILE_CLOSES_RE.fullmatch(label):
        return any(_TILE_CAME_FROM_RE.search(text[:at]) for at in found)
    return False


#: The in-text scanner, told what the reference list already knows.
#:
#: The grammar cannot read a surname of two capitalised words on its
#: own, and deliberately: free capitalised adjacency would file "As
#: Smith (2020) shows" under "As Smith". That refusal is right for
#: guessing and wrong when the answer is in the document — "de São José
#: et al. (2019)" linked as "José et al. (2019)", leaving `de São `
#: black immediately before a blue underlined `José` (Aging_Well,
#: 2026-08-23). The entry side parses the surname correctly, particle
#: and all; only the in-text side was guessing.
#:
#: Cached because a scan calls this once per paragraph with the same
#: name list, and compiling an alternation of ninety surnames each time
#: is the sort of cost that turns a document-wide pass into a coffee
#: break.
@lru_cache(maxsize=8)
def _patterns_for(names: tuple[str, ...]) -> tuple[re.Pattern[str],
                                                   re.Pattern[str]]:
    if not names:
        return _SEGMENT_RE, _NARRATIVE_RE
    # LONGEST first: with both "José" and "de São José" known, the
    # alternation must not settle for the shorter one and re-create the
    # defect it is here to fix.
    known = "|".join(re.escape(n) for n in
                     sorted({n for n in names if n}, key=len, reverse=True))
    surname = rf"(?:{known}|{_SURNAME})"
    authors = (rf"{surname}"
               rf"(?:\s+{_ET_AL}\.?)?"
               rf"(?:(?:,\s+|,?\s+{_AND}\s+){surname})*"
               r"(?:['’]s)?")
    return (re.compile(rf"({authors})\s+({_YEARS})(?=\s*(?:[;,]|$))"),
            re.compile(rf"({authors})\s+\(({_YEARS})"
                       r"(?:,\s+pp?\.[^)]*)?\)"))


def _scannable(group: re.Match[str]) -> list[tuple[int, str]]:
    """A group's own text, and each group nested inside it, with offsets.

    Both, because either can close a citation and only one of them can
    close any given one. "(Ravallion 2011; see also Deaton (2013))" cites
    Ravallion in the OUTER text — the segment's year is closed by the
    semicolon — while "(see (Smith 2020))" cites Smith in the INNER one,
    where the year is closed by the group's end; in the outer text a
    bracket follows it and nothing does.
    """
    inside = group.group(1)
    return [(group.start(1), inside),
            *((group.start(1) + m.start(1), m.group(1))
              for m in _PAREN_RE.finditer(inside))]


def find_citations(text: str,
                   names: Sequence[str] | tuple[str, ...] = ()) -> list[
                       Citation]:
    """Every in-text citation in a paragraph's visible text.

    Both forms, in document order. A parenthesis group holding several
    works — "(Bernheim and Rangel 2009; Chetty 2015)" — yields one
    :class:`Citation` per work, each with its own span, and so does a
    group holding several YEARS under one author: "Sen (1985, 1992)" is
    two citations of Sen whose spans tile the group. A narrative
    citation inside a parenthetical aside — "(see Maestas et al.
    (2023))" — is reported once, as the narrative form; the two loops
    cannot double-report, because a segment ends `authors year` with
    nothing between the two and a narrative match must hold its
    "(year)", so the year that closes one cannot close the other.

    `names` is what the REFERENCE LIST says the surnames are, and
    passing it is how a caller stops this from guessing at the ones the
    grammar cannot infer. A surname of two capitalised words is the
    case: "de São José et al. (2019)" scanned as "José et al. (2019)",
    because free capitalised adjacency is refused here on purpose — it
    would file "As Smith (2020) shows" under "As Smith". Told the name,
    the scanner matches it whole.

    And it is what says whether a Russian "и" between two names joins
    them (:func:`_unlicensed_join`): with no list, or none that wrote
    the names together, the citation is the last name's alone.
    """
    if _YEAR_HINT_RE.search(text) is None:
        return []
    segment_re, narrative_re = _patterns_for(tuple(names))
    chains = names if isinstance(names, KnownSurnames) else _NOTHING_KNOWN
    found: list[Citation] = []
    for pm in _GROUP_RE.finditer(text):
        for base, inside in _scannable(pm):
            for m in segment_re.finditer(inside):
                cut = _unlicensed_join(m.group(1), m.group(2), chains)
                found += _per_year(m.group(1)[cut:], m.group(2),
                                   at=base + m.start() + cut,
                                   years_at=base + m.start(2),
                                   end=base + m.end(), narrative=False)
    for m in narrative_re.finditer(text):
        cut = _unlicensed_join(m.group(1), m.group(2), chains)
        found += _per_year(m.group(1)[cut:], m.group(2),
                           at=m.start() + cut,
                           years_at=m.start(2), end=m.end(), narrative=True)
    return sorted(found, key=lambda c: c.start)


def citations_clear_of(text: str, masked: str,
                       names: Sequence[str] = ()) -> list[Citation]:
    r"""Citations whose span is not already inside a link.

    The wide span a known surname gives is an improvement — until the
    earlier words are already inside somebody else's link, where taking
    it would nest one link in another. `link_rest`'s widening had a
    guard for exactly that and abandoned the widening, keeping the
    narrow span: *"linking less prettily, never worse"*.

    Telling the scanner the surname made the wide span the FIRST one it
    sees, so the blocked case stopped falling back and started skipping
    the mention altogether — worse, not less pretty. This restores the
    ladder: the wide capture when it is clear, the grammar's narrower
    one when it is not, and nothing only when both are blocked.

    `masked` is :func:`masked_visible_text` of the same paragraph — a
    NUL at an offset means that offset is already linked.
    """
    out: list[Citation] = []
    narrow: list[Citation] | None = None
    for wide in find_citations(text, names):
        if "\x00" not in masked[wide.start:wide.end]:
            out.append(wide)
            continue
        if narrow is None:                    # scanned once, and only if
            narrow = find_citations(text)     # a wide span was blocked
        out += [n for n in narrow
                if n.year == wide.year
                and wide.start <= n.start and n.end <= wide.end
                and "\x00" not in masked[n.start:n.end]]
    return out


def parse_reference(text: str, index: int = -1) -> Reference | None:
    """Parse a reference entry into (surname, year), or None.

    The surname is everything before the FIRST comma; an institutional
    entry with no comma before the year takes everything up to the
    preceding period, so "Eurofound. 2021." files under Eurofound.
    """
    for pattern in _ZOTERO_RE:
        text = pattern.sub("", text)
    m = _REF_YEAR_RE.search(text)
    if not m:
        return None
    lead = text[:m.start()].rstrip(" .,")
    if "," in lead:
        surname = lead.split(",", 1)[0]
    else:
        # The institutional split stops at a SENTENCE period, not at a
        # dotted acronym's: "U.S. Census Bureau. (2023)" must file under
        # the full name — splitting at the first period filed it under
        # "U", which broke the order check and the cited/listed pairing
        # on LI7. A period preceded by a single capital is the acronym's.
        m2 = re.search(r"(?<!\b[A-Z])\.(?=\s)", lead)
        surname = lead[:m2.start()] if m2 else lead
    surname = surname.strip()
    if not surname:
        return None
    return Reference(text=text.strip(), surname=surname, year=m.group(1),
                     index=index)


def reference_head(text: str) -> str | None:
    """An entry's head: everything through the year, terminator dropped.

    "Kanbur, R. (2007). Poverty and distribution. Journal." has the head
    "Kanbur, R. (2007)", and that is the span `link_all` wraps to point
    the entry back at the sentence citing it.

    It reads the year with :data:`_REF_YEAR_RE`, the same expression
    :func:`parse_reference` uses to decide the paragraph IS an entry.
    That is the point of the function. `_cite_build` had its own regex
    for the head, and the two disagreed over one token — `_REF_YEAR_RE`
    allows whitespace before the year's terminator and the other did
    not — so "Kanbur, R. (2007) . Poverty." parsed as an entry and then
    had no head, and the entry shipped with no back-link while its
    in-text mention was linked: half a pair, and only a line in the
    report to say so.
    """
    m = _REF_YEAR_RE.search(text)
    if m is None:
        return None
    return text[:m.end()].rstrip().rstrip(".,").rstrip() or None


# Words that legitimately sit lowercase inside an author field, so that
# "van der Berg" and "Ministry of Health of the Republic" are names and
# "The data are drawn from Eurostat" is not.
_CONNECTIVES = frozenset((
    "of", "for", "and", "the", "in", "on", "at", "de", "del", "della",
    "der", "den", "des", "di", "do", "dos", "du", "da", "el", "la", "le",
    "van", "von", "y", "ter", "ten", "af", "av", "bin", "ibn", "al"))


def _reads_as_prose(surname: str) -> bool:
    """Does this author field read as a SENTENCE rather than a name?

    A paragraph of back matter carrying a year parses as a reference
    entry — `parse_reference` cannot tell "The data are drawn from
    Eurostat (2023)." from "World Bank Group. (2024)." because they have
    the same shape — and the entry then answers to a real citation. The
    bounds in `references` are the fix; this is what catches the case
    the bounds miss, so that it is REPORTED rather than silent.

    The test is a lowercase word that is not a connective, which is why
    it is limited to Latin script: a Cyrillic institution is full of
    lowercase content words ("Министерство здравоохранения Республики
    Казахстан") and would be called prose every time. Being wrong there
    would cost the DSI paper a false line on every build, and a report
    nobody believes is worse than no report.
    """
    words = [w.strip(".,;:()[]") for w in surname.split()]
    if len(words) < 4:
        return False                  # "de Souza", "U.S. Census Bureau"
    if not all(unicodedata.name(ch, "").startswith("LATIN")
               for ch in surname if ch.isalpha()):
        return False
    return any(w and w[0].islower() and w.casefold() not in _CONNECTIVES
               for w in words)


def _ends_the_list(text: str, stops: set[str]) -> bool:
    """Does this paragraph end the reference list?

    A stop word used to have to be the WHOLE paragraph, which is true of a
    bare "Appendix" and false of every appendix heading that carries a letter
    and a title — "Приложение А. Характеристика показателей", "Appendix B.
    Robustness". The list then ran on into the appendix, where one prose
    paragraph containing "(Jensen 1906)" parsed as an entry, minted a bookmark
    out of the surrounding equation glyphs, and left the real Jensen entry
    reading as never cited.

    So a stop word now counts at the START of the paragraph too — but only
    when the paragraph is not itself an entry. A reference is never a heading,
    and that is what stops an author named Tables from ending the list.

    The start is matched as a PREFIX at a word boundary rather than as the
    first word, because the back-matter headings are two words ("Data
    availability", "Author contributions") and a first-word test can only
    ever see one of them.

    An entry in the UNSTOPPED form — "Denisova, I. (2012) “Title”" — is
    weaker evidence, because a heading carries it too: "Appendix A.
    Results from the LiTS (2016) Survey" parses as an entry filed under
    "Appendix A". Read that way, the heading kept the list open into the
    appendix, which is the Jensen failure above arriving through the
    year form added for Denisova (review of 2026-10-08). So that form
    keeps the list open only for an author whose surname is the stop
    word followed by its COMMA — "Tables, J. (2010) “Title”". The comma
    is the evidence: "Data availability (2024) Statement" files under
    the stop word too, with nothing after it.
    """
    flat = text.rstrip(":").casefold()
    if flat in stops:
        return True
    if not any(flat.startswith(stop)
               and (len(flat) == len(stop) or not flat[len(stop)].isalnum())
               for stop in stops):
        return False
    ref = parse_reference(text)
    if ref is None:
        return True
    if _REF_YEAR_STOPPED_RE.search(text):
        return False
    return not any(flat.startswith(stop + ",") for stop in stops)


def reference_bounds(paragraphs: list[str], *,
                     heading: str | tuple[str, ...] = _DEFAULT_HEADINGS,
                     stop: tuple[str, ...] = _DEFAULT_STOPS,
                     ) -> tuple[int, int] | None:
    """Where the reference SECTION sits: ``(heading, end)``, or None.

    `heading` is the index of the heading paragraph, and `end` that of
    the first paragraph past the list — the heading that ends it
    (Appendices, Figures, Tables), a caption, or ``len(paragraphs)``.
    The entries are what lies strictly between.

    One reading for both callers. :func:`references` parses the entries
    from it, and the citation audit asks it which bookmarks can be an
    entry's marker at all; a second copy of the stop rule is how the two
    would disagree about where the list ends.
    """
    wanted = {h.casefold()
              for h in ((heading,) if isinstance(heading, str) else heading)}
    start = next((i for i, p in enumerate(paragraphs)
                  if p.strip().rstrip(":").casefold() in wanted), None)
    if start is None:
        return None
    stops = {s.casefold() for s in stop}
    for i in range(start + 1, len(paragraphs)):
        text = paragraphs[i].strip()
        if text and (_ends_the_list(text, stops)
                     or _CAPTION_START_RE.match(text)):
            return start, i           # caption: figures/tables at the end
    return start, len(paragraphs)


def references(paragraphs: list[str], *,
               heading: str | tuple[str, ...] = _DEFAULT_HEADINGS,
               stop: tuple[str, ...] = _DEFAULT_STOPS) -> list[Reference]:
    """Parse the reference SECTION, not the whole document.

    :func:`parse_reference` answers "could this paragraph be an entry?",
    and body prose containing "(2023)." can. Applied document-wide it
    finds 63 entries in a paper with 28. The reference list has to be
    located first (:func:`reference_bounds`).
    """
    bounds = reference_bounds(paragraphs, heading=heading, stop=stop)
    if bounds is None:
        return []
    out: list[Reference] = []
    for i in range(bounds[0] + 1, bounds[1]):
        text = paragraphs[i].strip()
        if not text:
            continue
        ref = parse_reference(text, i)
        if ref is None:
            continue
        if _CONTINUATION_RE.match(text) and out:
            # "———. 2019." repeats the previous author rather than naming
            # them; without this the entry files under a row of dashes and
            # reads as never cited.
            ref = Reference(text=ref.text, surname=out[-1].surname,
                            year=ref.year, index=i)
        out.append(ref)
    return out


def hyperlink_field(anchor: str, label: str, *, style: str = "Hyperlink",
                    rpr: str = "") -> str:
    """A ``HYPERLINK \\l`` field pointing at an internal bookmark.

    Written as a field rather than a ``w:hyperlink`` element because that
    is what Word produces for a cross-reference, and what the papers'
    existing documents contain — mixing the two makes the audit's
    back-link pairing fail.
    """
    props = rpr or f'<w:rPr><w:rStyle w:val="{style}"/></w:rPr>'
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText>HYPERLINK \\l "{anchor}" \\h</w:instrText>'
            "</w:r>"
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f"<w:r>{props}<w:t>{escape(label)}</w:t></w:r>"
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def link_in_para(para_xml: str, text: str, anchor: str, *,
                 style: str = "Hyperlink") -> str:
    """Wrap exactly `text` in a ``<w:hyperlink w:anchor=...>`` element.

    The repair form for a citation that LOST its link: Word converts
    field links to elements on every save anyway, so a repair writes the
    element directly. A span fragmented across runs (Word splits entry
    heads at rsid boundaries — LI7's Hudiyana entry) is wrapped whole:
    the edge runs are split at the span's edges, every covered run gains
    the character style, and anything sitting between runs (a bookmark,
    a proof-error mark) rides along inside the link.
    """
    _, _, at, end = _locate(para_xml, text)
    return wrap_visible_span(para_xml, at, end, anchor, style=style)


def wrap_visible_span(para_xml: str, at: int, end: int, anchor: str, *,
                      style: str = "Hyperlink") -> str:
    """Wrap the visible-text span ``[at, end)`` in an internal hyperlink.

    The positional core of :func:`link_in_para`, public because the
    every-mention passes (:func:`link_rest` here and
    :func:`docxkit.crossrefs.link_more`) target a SPECIFIC occurrence —
    "(Doepke et al. 2019)" cited twice in one paragraph is exactly the
    case a unique-anchor locate cannot express.

    Offsets are into the paragraph's VISIBLE text, not its XML, and they
    are checked: an inverted or out-of-range span used to pass silently
    — the "before" and "after" slices then overlapped and the paragraph
    came out with a stretch of manuscript text DUPLICATED, no exception
    raised and nothing in any report to say so.
    """
    text_len = len(visible_text(para_xml))
    if not 0 <= at <= end <= text_len:
        raise AnchorError(
            f"wrap_visible_span: span [{at}, {end}) is not inside the "
            f"paragraph's {text_len} characters of visible text "
            f"({visible_text(para_xml)[:40]!r})")
    # COUNT WHAT SITS BETWEEN THE RUNS. The offsets come from
    # visible_text(para_xml), which includes OMML — maths lives in `m:r`, and
    # RUN_RE matches `w:r` only. Advancing the cursor solely across w:r runs
    # therefore under-counted every paragraph containing an equation, and each
    # span after the maths landed short by its glyph count: on DSI §6.2 the
    # citation moved 20 characters and the link wrapped the closing full stop
    # instead of "(Foster et al. 2013a)".
    runs, spans, _cursor = run_spans(para_xml)
    covered = [(sp, r) for sp, r in zip(spans, runs, strict=True)
               if sp[1] > at and sp[0] < end]
    if not covered:
        raise AnchorError(f"wrap_visible_span: span {at}..{end} is empty")
    (fs, _fe), first = covered[0]
    (ls, le), last = covered[-1]
    # A START no `w:r` holds is a start inside an EQUATION: the offsets
    # count OMML and the runs do not. Refused here, in this function's own
    # words — it used to reach `split_run` as a negative offset and come
    # back as a helper's `ValueError` naming no paragraph (backlog S3,
    # 2026-09-18). The END has no mirror of this on purpose: `split_run`
    # takes a cut past a run's length and the link stops at the prose,
    # which `test_a_span_ending_INSIDE_the_maths_past_its_last_run` pins.
    if at < fs:
        raise AnchorError(
            f"wrap_visible_span: span [{at}, {end}) starts inside an "
            f"equation, which a hyperlink cannot split "
            f"({visible_text(para_xml)[:40]!r})")

    # CUT the runs rather than rebuilding each fragment from the whole
    # one. `set_run_text` keeps a run's structure, which is right for a
    # run being rewritten and wrong for one being SPLIT: a
    # `w:noBreakHyphen` is structure by that reading and a printed
    # character by every other, so before/inner/after each got a copy.
    # Aging_Well's §1 turned one hyphen into seven over four wraps and
    # printed them inside the citations, and no layer of `compare` could
    # see it — `visible_text` walks `w:t` only (backlog S1, 2026-08-21).
    if first is last:
        before, rest = split_run(first.group(0), at - fs)
        mid, after = split_run(rest, end - at)
        inner = _add_style(mid, style)
    else:
        before, head = split_run(first.group(0), at - fs)
        tail, after = split_run(last.group(0), end - ls)
        middle = RUN_RE.sub(lambda m: _add_style(m.group(0), style),
                            para_xml[first.end():last.start()])
        inner = (_add_style(head, style) + middle
                 + _add_style(tail, style))
    # A half cut at the run's own edge is usually the run's SHELL — open
    # tag, properties, close — and putting that beside the link leaves a
    # zero-width formatting island the next edit inherits. It is not
    # always the shell: every printing child in front of the run's first
    # `w:t` rides LEFT with it, by the document order that keeps the end
    # of a wrap whole, so dropping the half on sight deleted a tab, a
    # no-break hyphen or a line break from the page — and `visible_text`
    # renders none of them, so every text assertion here still passed.
    # **The two are not mirrors, although they read as a pair.**
    # `split_run` puts a child standing AT the cut on the left, so the
    # left half can be a shell — `<w:r></w:r>`, or one carrying the
    # run's `w:rPr` — and that guard does real work. The RIGHT half of
    # a cut at or past a run's own end is `''` outright, measured over
    # every shape named above (plain, styled, tab-after, hyphen-after,
    # break-after), so the second guard assigns "" to something already
    # empty and cannot currently act. Ten mutants sat on it undisturbed
    # for exactly that reason, and no fixture can kill one (2026-09-18).
    #
    # It stays: `split_run` HAS returned a shell on the right, which is
    # the defect the paragraph above describes, and this is the
    # belt-and-braces against its return. What would notice a change is
    # `test_no_wrap_leaves_behind_a_run_that_holds_NOTHING`, which asks
    # the property through `run_holds_content` rather than looking for a
    # literal `<w:r></w:r>` — a shell carrying `xml:space` slips past
    # that spelling.
    if at <= fs and not run_holds_content(before):
        before = ""
    if end >= le and not run_holds_content(after):
        after = ""

    # A span that crosses the EDGE of a container — into or out of a
    # tracked `w:ins`, a `w:smartTag`, a field's `w:fldSimple` — carries
    # half of it into the link: the hyperlink opened in one element and
    # closed in another, which is not XML. `link_more` and `link_rest`
    # wrote that on corpus redlines and nothing refused it until a later
    # pass could not parse the paragraph (writer oracle, 2026-11-15).
    # A span wholly INSIDE a tracked change is fine here: the writers
    # turn that link inside out (`_xml.hoist_links_out_of_tracked`).
    if not balanced(inner):
        raise AnchorError(
            f"wrap_visible_span: span [{at}, {end}) crosses the edge of an "
            f"element — a tracked change, say — and a link cannot "
            f"({visible_text(para_xml)[at:end]!r})")

    linked = f'<w:hyperlink w:anchor="{escape(anchor)}">{inner}</w:hyperlink>'
    return (para_xml[:first.start()] + before + linked + after
            + para_xml[last.end():])


#: A reference manager's field holding a CITATION: Zotero's, the CSL
#: plug-ins' (Mendeley's among them, under either name) and EndNote's.
#: Not the same managers' bibliography fields — ZOTERO_BIBL — which hold
#: the list, not a mention of a work.
_MANAGED_CITE_RE = re.compile(
    r"\s*ADDIN\s+(?:ZOTERO_ITEM|CSL_CITATION|EN\.CITE|Mendeley)\b",
    re.IGNORECASE)


def masked_visible_text(para_xml: str, *, links_only: bool = False,
                        show_managed: bool = False) -> str:
    """The paragraph's visible text with already-linked characters masked.

    Characters inside a ``<w:hyperlink>`` element or a field span come
    back as ``\\x00``, so a scanner can find the occurrences of a phrase
    that are still PLAIN — the only ones an every-mention pass may
    touch. Same node walk as :func:`_xml.visible_text`, so offsets line
    up with :func:`wrap_visible_span`.

    EVERY field, because the question is where a link may be WRITTEN,
    and the result of a TOC, a REF or a reference manager's field is not
    such a place: its next update replaces what is there.

    `links_only` asks the other question — is this character INSIDE a
    link — and masks only the fields whose own instruction is a
    HYPERLINK, read by depth (:func:`_xml.fields`) so one nested in
    another field still counts and the field around it does not. That
    is how `link_all` tells a mention somebody already linked from one
    that merely sits in a field.

    `show_managed` is the AUDIT's mask: the default one, less the fields
    a reference manager keeps a citation in (:data:`_MANAGED_CITE_RE`).
    The audit read the builder's mask as "linked" and counted every
    such citation as a linked mention — "2 of 2, 0 unlinked" on a
    manuscript with no hyperlink in it (review, 2026-12-20). Those are
    mentions an author can act on, by converting the field to text. A
    citation in the result of a TOC, a REF or a PAGEREF is not: it is
    copied from somewhere else and no pass will ever wire it, so
    unmasking every non-link field reported findings nothing could
    clear (re-check, the same day). A link or any other field INSIDE a
    manager's field is still masked, by depth.
    """
    from ._xml import _FIELD_RE, _HYPERLINK_EL_RE, _keyword, fields
    regions = [(m.start(), m.end())
               for m in _HYPERLINK_EL_RE.finditer(para_xml)]
    if links_only:
        regions += [(f.start, f.end) for f in fields(para_xml)
                    if f.end > 0 and _keyword(f.instr) == "HYPERLINK"]
        return _nul_inside(para_xml, regions)
    held = [f for f in fields(para_xml) if f.end > 0] if show_managed else []
    managed = {f.start for f in held if _MANAGED_CITE_RE.match(f.instr)}
    regions += [(m.start(), m.end()) for m in _FIELD_RE.finditer(para_xml)
                if m.start() not in managed]
    regions += [(f.start, f.end) for f in held if f.start not in managed]
    return _nul_inside(para_xml, regions)


def _nul_inside(para_xml: str, regions: list[tuple[int, int]]) -> str:
    """The visible text, a NUL for each character inside `regions`."""
    from ._xml import T_RE
    out = []
    for tm in T_RE.finditer(para_xml):
        txt = html.unescape(tm.group(1))
        if span_holding(tm.start(), regions) is not None:
            out.append("\x00" * len(txt))
        else:
            out.append(txt)
    return "".join(out)


#: A run of text the author MOVED away, tracked. The `(?<!/)>` keeps
#: out the self-closing form, which marks a moved paragraph MARK from
#: inside its `w:rPr`; `\b` keeps out `w:moveFromRangeStart`.
_MOVED_AWAY_RE = re.compile(
    r"<w:moveFrom\b[^>]*(?<!/)>.*?</w:moveFrom>", re.DOTALL)


def _staying_text(para_xml: str) -> str:
    """The visible text to look for MENTIONS in: what is moved away
    comes back as NULs, at the same offsets.

    A tracked deletion holds `w:delText`, which no reader returns. A
    tracked MOVE's source holds ordinary `w:t` — Word shows it struck
    through in green — so `visible_text` returns it, and it leaves the
    document when the move is accepted just as a deletion does. The
    scans read it as prose: `link_all` took the moved-away copy as a
    work's first mention and put the link and the `<Key>txt` bookmark
    there, leaving the copy that STAYS plain (review, 2026-12-20). A
    citation cannot match across a NUL, so nothing in such a run is
    found, claimed, linked or counted, and every offset still lines up
    with :func:`wrap_visible_span`.
    """
    return _nul_inside(para_xml, [(m.start(), m.end())
                                  for m in _MOVED_AWAY_RE.finditer(para_xml)])


def _styled_run(run_xml: str, text: str, style: str) -> str:
    """The run with `text` and a character style added."""
    return _add_style(set_run_text(run_xml, text), style)


def _add_style(run_xml: str, style: str) -> str:
    """Add a character style to a run, text untouched (rStyle is FIRST
    in the rPr sequence, so insertion is unambiguous)."""
    tag = f'<w:rStyle w:val="{style}"/>'
    # The run's OWN properties, in any spelling. Asked for the exact
    # string `<w:rPr>`, an EMPTY `<w:rPr/>` — 18,172 in 248 of 2,954
    # corpus packages — was not found, and a second `w:rPr` went in front
    # of it; and a style only in a `w:rPrChange` snapshot, what the run
    # USED to wear, read as present and left it unstyled (2026-09-17).
    own = own_properties(run_xml, "rPr")
    if own is None:
        m = RUN_OPEN_RE.search(run_xml)
        assert m is not None
        return run_xml[:m.end()] + f"<w:rPr>{tag}</w:rPr>" + run_xml[m.end():]
    start, end, inner = own
    if "<w:rStyle" in live_properties(inner):
        return run_xml
    return run_xml[:start] + f"<w:rPr>{tag}{inner}</w:rPr>" + run_xml[end:]


def bookmark(name: str, bookmark_id: int, inner: str = "") -> str:
    """Wrap `inner` in a bookmark. With no inner, a zero-length marker.

    Ids must be unique across the document: a duplicate leaves Word with
    an unbalanced start/end pair, which the papers have hit as
    "unreadable content".
    """
    return (f'<w:bookmarkStart w:id="{bookmark_id}" w:name="{name}"/>'
            f'{inner}<w:bookmarkEnd w:id="{bookmark_id}"/>')


#: What a citation LINK's label says, in each house form: names, then the
#: year or years — "Rowe and Kahn 1987, 1997". Written against `_YEAR`,
#: the one definition of a year this grammar has. The names are read
#: loosely (any text holding a letter and no bracket) because the label is
#: already a link to an entry: whether it names someone is settled, and
#: `_AUTHORS` would refuse an acronym like "WHO" that the papers cite.
_LABEL_YEARS = rf"{_YEAR}(?:,\s*{_YEAR})*"
_LABEL_NAMES = r"[^()]*?[^\W\d_][^()]*?"
_LABEL_SHAPES = (
    ("narrative", re.compile(
        rf"(?P<names>{_LABEL_NAMES})\s+\((?P<years>{_LABEL_YEARS})\)")),
    ("bracketed", re.compile(
        rf"\((?P<names>{_LABEL_NAMES})\s+(?P<years>{_LABEL_YEARS})\)")),
    ("bare", re.compile(
        rf"(?P<names>{_LABEL_NAMES})\s+(?P<years>{_LABEL_YEARS})")),
)


def citation_shape(label: str) -> tuple[str, str, str] | None:
    """Which house FORM a citation link's label is in:
    ``(form, names, years)``, or None.

    The forms are the ones the house convention tells apart:

    * ``"narrative"`` — ``Name (Year)``, the year's brackets inside the
      link;
    * ``"bare"`` — ``Name Year``, a parenthetical citation whose brackets
      belong to the sentence and stay outside the link;
    * ``"bracketed"`` — ``(Name Year)``, a parenthetical citation whose
      link swallowed both brackets. A convention in some papers and a
      defect in others, which is why the audit judges it against the
      document rather than here.

    None for anything that is not one work and a year — an exhibit link
    ("Table 5"), a year alone ("(2019)"), a span with an unmatched bracket
    (:func:`unbalanced_span`'s business), a reference entry's back-link —
    so a caller converting or judging a citation refuses rather than
    guesses. Read by `to_narrative` and `to_parenthetical`, which move the
    brackets between the forms, and by the audit's BRACKETED SPAN, which
    counts the forms a document uses.
    """
    text = label.strip()
    for form, pattern in _LABEL_SHAPES:
        if (m := pattern.fullmatch(text)) is not None:
            return form, m.group("names").strip(), m.group("years")
    return None


