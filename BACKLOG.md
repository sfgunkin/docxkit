# docxkit backlog

Defects and gaps found while using docxkit on real manuscripts, recorded
where the fix belongs. Append as you hit them; process in batches.

**Severity sets the order.** S1 silent wrong answer (reports success,
does the wrong thing) · S3 dead or permanently-red gate (people stop
reading it) · S2 wrong output no gate sees · S4 ergonomics. S3 outranks
S2 deliberately: a gate that cannot fail buys false confidence, and this
toolkit has been bitten twice that way.

**Done means:** fix + a test that fails without it + the per-paper
workaround deleted + entry moved to `## Fixed` in
[`BACKLOG-ARCHIVE.md`](BACKLOG-ARCHIVE.md) with its commit. Keep fixed
entries; "did we ever fix that?" is a real question later. The move is
`python tools/backlog_close.py "<heading start>" --commit <hash>
--note-file <note.md>` — not a hand-rolled script.

**Every entry declares its own status**, on the line under its heading:

    ### S2 — the thing that is wrong
    <!-- status: open -->

`open` · `fixed` · `withdrawn` · `not-a-defect` · `note`. Invisible in
rendered markdown, and `tools/backlog_status.py` gates on it across both
files: `open` may only sit under `## Open` and `fixed` only under
`## Fixed`, while the three record statuses may sit in either, because
some are kept in `## Open` deliberately.

Declared rather than inferred, and that was measured. A detector reading
strikethrough, `FIXED`, `RETRACTED` and a commit hash out of the headings
scored **93 findings, 2 of them real** — because one entry's body says
"Raised by the same review, and not fixed" in its first paragraph and
"Closed 2026-08-18" in its fifth. Entries accumulate history and only the
last word counts; no pattern can tell which sentence is the verdict, and
the author can, once, while writing it.

**Write `Refs BACKLOG.md` in the commit that carries a fix**, and
`tools/backlog_refs.py` — in the suite, so it is a gate — turns the
missing move into a red build instead of a thing somebody notices weeks
later. The entry may move in that commit or the next; what it refuses is
a fix sitting at the tip with the record never written. That last clause
of the rule above is the one that gets dropped, every time, because it
is last: on 2026-08-27 five of the ten entries under `## Open` were
already fixed, and the batch was ordered off the stale list.

---

## Open

### S4 — `consumers.py` writes its snapshot CRLF on Windows, in a repo whose working trees are LF
<!-- status: open -->

**Measured 2026-12-20**, after the 2026-12-18 refresh:
`tools/consumers.txt` in the worktree held 269 CRLF line ends, the
committed blob none, and every `git add` warned "CRLF will be replaced
by LF". `consumers.py` writes it with
`SNAPSHOT.write_text(text, encoding="utf-8")`, which on Windows turns
each `\n` into `\r\n`. `.gitattributes` holds line endings LF "in the
index AND in every working tree", because the mutation tools compare
bytes. Git normalises the snapshot on add and the `consumers` gate
reads it with universal newlines, so nothing goes wrong in the repo:
S4.

The same call without `newline=` writes tracked files in `golden.py`
(`MANIFEST`) and `coverage_floor.py` (its own source, when a floor
moves); not run here. `backlog_close.py` writes bytes for exactly this
reason (its docstring names a September scratch script that did not).

**Fix:** `write_text(..., newline="\n")`, or `write_bytes`, in each, with
a test that runs the writer and reads the file back as bytes.

**Workaround in use:** none needed; git normalises on add.
### S4 — a claim on a mutant cosmic-ray JOINED across lines cannot be verified as the sweep ran it
<!-- status: open -->

The sibling of the `replay_survivors` entry above, on the claims side.
A survivor list shows a joined mutant's line as `became` renders it —
the row and the one above as ONE line — so a claim written from the
list has `was` the row and `line` the joined text, and
`verify_equivalents.cases_for` applies it as a one-line replacement of
the row. It reads no session file, by design, so it has no diff to
replay. Measured 2026-12-18 with `kill_check._vet` on `_table_layout`
(round scratch `verify_joined_probe.py`):

- on a literal's FIRST key (`238:` in `_ARIAL_BOLD = _widths({`), the
  case does not compile ("'{' was never closed") and is SKIPPED: a
  correct claim cannot be verified at all;
- on any other line (`389:` -> `390:`) it pastes the line above into
  the row and verifies THAT. A dict forgives it — the pasted keys come
  back with the same values, and the dict tested had 390 and not 389 —
  but a list or a tuple would be checked a different length, a
  mutation nobody argued.

Loud in the first shape and accidentally right in the common second,
so S4. No committed claim is affected: across every session file in
the repo, 26 surviving mutants have a diff that spans lines, 4 are
claimed (`find` row 409 twice, `snapshot` row 610 twice), and all 4 are
the other shape — a one-line edit whose diff also redraws the blank
line after it, which the one-line application gets exactly right.

**Fix:** a claim could carry the joined mutant as a two-line `was`, or
`mutation_survivors` could render such a survivor as the one-line edit
it is (the joined text minus the line above), so that a claim keyed on
it applies by line like any other. Until then, kill such a mutant
rather than claim it — every one in the round was killable.

**Workaround in use:** none needed; nothing is claimed in that shape.
### ~~S4 — `crossrefs.link` walks the whole body once per exhibit~~ — NOT WORTH A CACHE 15.12
<!-- status: not-a-defect -->

**Measured on real documents the same day, the growth is real and the
cost is not.** Over a strided 200 of the corpus, one `link` call takes
41 ms at the median, 0.32 s at p90 and 1.24 s at worst (AFI's redlines:
29 exhibits, 1.6 MB), and a build calls it once. Keeping
`find_captions` current would save about a second a build on the
largest paper while touching the code every link passes through. Reopen
if a paper approaches 100 exhibits, or a pipeline calls `link` in a
loop. The synthetic measurement it rests on:

Review 2026-12-15, synthetic paper with 3 mentions per exhibit: 60
exhibits take 0.92 s on 0.51 MB, 3.0 s on 1.83 MB, 9.4 s on 5.39 MB; 120
exhibits on 1.0 MB take 3.75 s against 0.92 s for 60 on 0.5 MB, so the
cost is exhibits x size. At 1.83 MB: 391,980 `visible_text` calls;
re-finding captions after each exhibit is 65 % of the time,
`_find_mention` 22 %. `link_more`: 2.7 s at 1.87 MB, 6.5 s at 5.4 MB
(`_plain_mentions` 1.1 s, `_rehome_markers` 0.95 s of 2.5 s). Fix: keep
`find_captions`' result current as links are added instead of
re-walking, and one combined pattern per label in `_plain_mentions`. No
paper is blocked by it.

### ~~S4 — every `layer` edit re-reads every paragraph of every text part~~ — NOT WORTH A CACHE 15.12
<!-- status: not-a-defect -->

**Measured on real documents the same day, the cost per edit is
milliseconds.** `Layer._find` over 15 phrases from each of a strided 200
corpus documents: 4.3 ms at the median, 15 ms at p90; 10 to 14 ms on
AFI's 1.3 to 1.6 MB redlines, 31 ms on the largest paper-like document
(3.9 MB), and 97 ms only on an 11 MB survey questionnaire. A 100-edit
round on AFI spends about a second here. A paragraph cache would have
to shift its offsets after every `_put`, a new way for an edit to land
in the wrong place, for that second. Reopen if rounds reach thousands of
edits or papers grow past about 5 MB. The synthetic measurement it rests
on:

Review 2026-12-15: 100 `replace` calls take 1.0 s at 0.9 MB, 4.1 s at
3.8 MB and 8.4 s at 7.6 MB — about 20 ms per edit per MB. cProfile puts
`_find` (`layer.py`, the scan of every paragraph of every part) at
1.66 s of 1.92 s; `_put` adds about 4 ms per edit at 3.8 MB re-encoding
the whole part. Fix: cache each part's paragraph texts and shift the
offsets after `_put`.

### Latent revision shapes the 2026-10-24 review reasoned out but found in no file
<!-- status: note -->

Review, all PLAUSIBLE, none seen in the corpus today; recorded so they are
not re-derived. **A record, not a defect list** (2026-10-24): each is a
claim about what Word writes or does that no file here shows, and the
rule for this package is to measure a shape before changing a view —
the accept/reject views are held byte-identical on 1,053 kept redlines,
and a fix for a shape nobody has met would trade that for a guess. Each
becomes a defect, with its own entry, the day a real file shows it. 5 had
a fix that cannot change any real output and is its own entry, fixed.

1. `revisions._FLAG_PARENTS` lacks `numPr`: a `w:ins` inside `numPr` is
   treated as content, and reject keeps the numbering (V22b).
2. a `moveTo` holding a nested `w:ins` drops its bookmark on reject —
   probably Word's behaviour too; the docstring should say (V22c).
3. `_BOOKMARKED` omits `commentReference`: a bookmark over deleted text plus
   a comment mark is dropped on accept, lands in `accepted_losses`, and the
   build refuses "a move is the usual cause" (V22d).
4. `_marks_between` counts the cell end of a row `_apply_rows` later drops
   as surviving, so a bookmark the rule says to drop is kept.
5. `tracked._graft_styles`' `_STYLE_RE` lets a self-closing `<w:style/>`
   swallow the next style, appending a duplicate CommentText; 0 of 37,698
   styles in Word files are self-closing (`styles.ensure` exists). FIXED,
   its own entry in the archive.
6. `_registry.register`'s TEMP filter with a drive-root TEMP unregisters
   every paper on that drive and `init` ignores the False (not this
   machine's TEMP).

**Processed 2026-10-31: measured, not reasoned.** Every `.docx` under
`F:/OneDrive/__Documents`, `D:/Aging_AI_GDP`, `D:/bih_elderly_replication`
and `D:/PaperAttic`: 3,418 files, 3,226 unique, **847 holding revisions**,
2,282 accepted/rejected views of their text parts. A shape counts as met
when a candidate fix CHANGES a view, and then Word's own Accept All /
Reject All (read back through `Content.WordOpenXML`, nothing saved)
decides which side is right.

- **1 — still latent.** `numPr/w:ins` and `numPr/w:del`: 0 in 847.
- **2 — still latent.** 17 `w:moveTo` hold a nested `w:ins`; 0 of them
  holds a bookmark.
- **3 — NOT a defect; the reasoning was wrong.** One real file has it
  (`D:/PaperAttic/Parental_style/documents_superseded/ps5_r1_tracked.docx`):
  counting `commentReference` as kept content keeps `fig1txt`, `fig2` on
  accept and `Table1txt` + 3 `*txt` back-link targets on reject. **Word
  drops all six**, as the engine does today; the "fix" would have made
  both views wrong. A comment mark is not content Word keeps a bookmark
  for. Do not re-derive this one.
- **4 — still latent.** 19 flagged rows hold a bookmark marker; skipping a
  dropped row's paragraphs in `_marks_between` changes 0 of 2,282 views.
- **5 — fixed** (24.10, `bee928a`). **6 — fixed** (31.10, `aae1399`),
  its own entry in the archive.

**The parent tally found what the review did not:** 5,640 `w:ins`/`w:del`
in `m:ctrlPr` — the flag Word uses for a whole equation OBJECT — read by
the engine as a wrapper. That one was real: fixed 31.10, `1400f2f`, its
entry in the archive.

**The first pass of this measurement measured nothing**, and said 0 for
3 and 4 with full confidence: `_simulate_clean` is `lru_cache`d on the
XML, so every patched re-run was served the unpatched view. The tool
for it now is `tools/view_oracle.py` (archive: the S4 on measuring a
view change).

### ~~S1 — `revision promote` silently strips tracked-change markup from one paragraph~~ — RETRACTED 04.09
<!-- status: withdrawn -->

**Not a defect. `promote` wrote the batch byte for byte, and the batch
was intact.** Filed the same day from Health_Capacity_to_Work: after
`promote(T8_4_batch.docx)`, Table 9's shared Note was reported in
`working.docx` with the NEW text and **zero** `<w:ins>`/`<w:del>` —
2078 raw chars against the batch's 3259 — and `reject()` on it left
the new text in place, while `revision status` still counted 48
pending. The entry asked whether promote re-derives the redline
internally.

It does not, and the files say so. Measured 2026-09-04, evening:

* **three hashes agree.** `T8_4_batch.docx`, the redline `promote`
  kept in `build/redlines/` at 17:36:24, and the ledger's
  `batch_sha256` are all `333eefd53337d1c2…`; `promote` copies with
  `shutil.copyfile` and then REFUSES unless `sha256(live) ==
  sha256(batch)`, so `working.docx` at 17:36 was the same bytes;
* **the paragraph in those bytes is tracked.** Paragraph 1662 of the
  batch's `document.xml`: 3259 raw chars, 2 `w:ins`, 2 `w:del`, 7
  runs — the "pre-promote" figure the entry quoted, in the file
  promote wrote;
* **reject reproduces the baseline, accept the clean edit**, paragraph
  by paragraph, 0 mismatches of 2740 in the body, 15 in footnotes, 3
  in endnotes — against the rescue copy of the replaced file
  (`fb825d6f…`, the batch stamp's own `base_sha256`) and against
  `T8_4_table9_repair.docx`;
* **2078 matches nothing on disk.** That paragraph is 1777 chars in the
  clean edit, 1631 in the baseline, 1475/2522 in T8.5's clean/batch and
  1657 in T9's — no version of the file has the paragraph the entry
  measured, and the 48 it quotes could not survive a paragraph losing
  four marks. Whatever was read was not `working.docx` as promote left
  it — this paper runs a two-lane layout in which task scripts write
  the CLEAN edit onto `working.docx` (`T8_4_table9_repair.py --write`
  rebuilds exactly this Note as one untracked run), and the lane can
  be told apart only by counting marks.

**What it cost:** every batch since (T8.5 → T13) was installed by
hand-copying the batch onto `working.docx` "rather than trusting
promote" — which is what promote does, minus the rescue copy, the kept
redline, the ledger line, the lock and the two staleness refusals. The
ledger for this paper shows one promote and three baselines: the
protocol's record of four rounds is missing.

**What was real in it — the second, "unconfirmed" observation.**
`working.docx.buildinfo.json` DID name a prior batch after the promote,
because promote never touched the stamp beside the manuscript. Filed
and fixed as its own entry (archive, S3, 04.09). And the gate the entry
asked for — promote re-verifying accept/reject on its own output — is
`validate`'s gate 5 run twice on the same bytes; what promote reports
now is the hash of what it wrote, so the next "this differs from the
batch" is settled by re-hashing in a second rather than by reading
paragraphs for an afternoon.

Kept, like the `link_all` retraction below, for the shape: **a file
that differs from a byte copy was written by something else
afterwards.** The tool's first question about a promoted file is
`sha256`, not "does this paragraph carry marks" — and the entry's own
"measured, not inferred" was a measurement of a file whose identity was
inferred.

### Not seven defects — one habit: a `*.py` glob is a claim that the package is flat
<!-- status: note -->

Seven of the entries closed on 2026-08-30 are the same line of code written
seven times. `revision.py` became `revision/`, and every tool that enumerated
the package with `glob("*.py")` stopped seeing it — `test_api_surface`,
`test_layering`, `test_harness_map`, `coverage_floor`, `mutation_session`,
`measure_all`, `stale_figures`.

**Not one of them failed.** That is the whole finding. Each went on printing a
confident answer about a package it could no longer read: a coverage floor met
by a file that no longer exists, a layering graph with a hole in it, a
whole-package sweep that opened 43 of 57 modules, an API-surface test that
resolved to `docxkit` and passed. The gates in this repository are unusually
strong AND they are keyed by filename, so a rename is a two-part change whose
second part is invisible.

The lesson is not "use rglob". It is that **a gate which enumerates the thing
it guards should say how many it found**, so that a number dropping is
visible without anyone anticipating the reason. `test_harness_map` and
`test_api_surface` now derive their lists from the tree and fail on a module
they cannot place; `coverage_floor` fails on a floor naming a file that is
gone. Those three would each have caught this alone.

Left open as a note because the rule is not implemented anywhere — it is a
thing to ask when writing the next gate, not a check that exists.

**Built 2026-09-24, and it found the case it was written for.** Four walks
were still flat: the duplicate-pattern gate in `test_xml_primitives`, the
ledger's no-reader promise in `test_revision_ledger` (which read `revision/`
alone, so `cli` could have imported the ledger unseen), a control-character
test in `test_tables_fit_edges` that `test_control_characters` already
covered over the whole tree (deleted), and `tools/verify_committed.py`,
which imported 50 of 66 modules. Widened onto `source_files()`, the first
of them went red at once: `revision._losses` and `styles` each compiled the
tracked-deletion pattern `<w:del\b[^>]*(?<!/)>.*?</w:del>` — the exact
drift that gate exists to refuse, sitting where it could not look. It is
`_xml.DEL_RE` now.

The rule itself is `test_no_gate_enumerates_the_package_FLAT` in
`test_source_walk.py`: every `<x>.glob("*.py")` and `iter_modules(...)`
CALL in `src/`, `tests/` and `tools/` — read off the AST, so the eight
comments quoting the trap are not findings — must sit in `FLAT_OK` with the
reason its folder is flat, or be rewritten on the shared walk. Five are
allowed (`tools/` and `tests/` are flat; `docxkit api` lists the public
surface, where a subpackage IS its facade), and an allowlist entry whose
walk has gone fails too. Each widened scan now asserts it reached a
subpackage or the top level, which is the "say how many" half: a named
canary rather than a count, for the reason `test_source_walk` gives.

---

**One open, filed 2026-08-23** (above). Before it the section was empty: the three that were open — `crossrefs` calling an exhibit linked when nothing linked to it, and the two `refstyle` entries from Aging_Well's reference list — are in `Fixed` below, closed the day after they were filed. Before them: the cross-reference entry
raised by HCW closed the same day it was filed; **NOTHING WAS OPEN on
2026-08-21** either, the first time since this file was started that the
section held no live defect. Two records stay below because both are
instructive: a retraction, and a Word behaviour worth not chasing twice.

**Fifteen more closed on 2026-08-22, and not one came from a
manuscript.** They came from a code review of the round just
committed — the `REF` cross-reference work and the eight commits around
it — every finding reproduced against the live tree before it was
believed. Worth recording because the shapes were not the ones the
papers turn up:

* **five of the fifteen were the SAME change arriving somewhere it had
  not been carried.** `internal_links` learned the third link form;
  `crossrefs` still knew two, so `unlink` deleted bookmarks and left
  the fields dangling. The loss gates learned it by accident and began
  refusing every build, because Word re-mints those names. A change
  that teaches one reader a new fact has to be walked to every other
  reader of the same fact, and the walk is not optional when one of
  them REFUSES a build.
* **two were a rule stated in a docstring and not in the code.** `\h`
  is what makes a REF a link — written down, not required. "Only Word's
  own anchor confers reach" — written down, and then defeated by two
  gaps sharing a key.
* **two were a flag that only half worked**: `--ignore` reaching one of
  two `_resolve_lead` calls, `--strict` absent where the exit code
  needed it.

The whole round is below under 22.08. The suite went 4588 → 4610.

**Twenty-one closed on 2026-08-21**, in batches as the manuscripts
turned them up — and the last four were raised by RETIRING the
paper-side workarounds the earlier ones replaced, which is the round
worth repeating: a workaround deleted is a claim that has to be checked,
and checking it found the lettered year, the mention Word left behind,
and the two findings that were one.

**The last one out is the one to remember.** The heredoc entry said
twice, in its own text, that nothing here could fix it — and nobody had
run the one command that tests it. The same payload through the
PowerShell tool comes out intact. An entry that explains why a thing
cannot be fixed is an entry nobody re-reads; it needs the measurement
that would refute it, not the argument that supports it.

Nine came from Aging_Well's first five rounds, seven from AFI, one from
a review of the tracked gates, one was answered by simply re-reading a
manuscript (`probe` had been able to say it all along), one was measured
into existence with no manuscript involved, and one was closed as a
DECISION rather than a fix so it is not proposed again. Three shapes ran
through them.

**A number that cannot tell two states apart.** "Unlinked" counted works
and could not see a half-linked apparatus; "part dropped" counted
`docProps/*` as Word's own and could not see a sensitivity label leaving
the document; the batch stamp named `prev.docx` as a FILE and could not
say which baseline it meant; and `crossrefs --audit` printed all zeroes
for five unlinked exhibits, which is what a paper with no exhibits at
all prints. Each read as a clean report of a document in the wrong state.

**A rule written from ONE example.** The rels walk answered the
`../customXml/` spelling and no other; the year matcher took the one-year
parenthesis and dropped the group whole; the year FOLD ended at the
digits and could not see a 2023b; the italics exemption knew "working
paper" and not the four other names a numbered series goes by. The fix
in each case was to read what the format actually says — resolve the
target, expand the list, spend the letter, match the shape — rather than
to add the second example.

**The document already knew.** The one that cost the most was `link`
minting a name while a broken back-link in the same paragraph named the
anchor to create; `probe` could already say AFI's captions were
field-form; a locked file could already be copied and read. Three
separate hours went into repairs, hand-wiring and refusals for facts
that were in the file, or in this toolkit, the whole time. Before adding
a rule, look for the answer the document is already giving.

**Nothing else open, as of 2026-08-19.** Six were raised and closed that day; five
came from one manuscript and the sixth from mutation testing `placement` the
day after it landed — the accept-all half of gate 5's text check
(`unaccepted`), the re-labelled link that blocked `baseline`
(`relabelled_links`), the eye gate that had stayed in one paper's scripts
(`render_accepted`), and the two `placement` defects that cost DSI a blank
landscape page — a block moved out of its own section, and a note the block
never knew it had (`831ef24`) — plus the report that called a table it could
not fix fixed. All six are in Fixed. Four were raised from an earlier manuscript round
(DSI: the §6 restructure, the C/B exposition batches and F1). Three were real
and closed the same day; the fourth was **retracted — it was never a defect**,
and is kept below because the mistake is instructive. The three that were real:

* the gate that let the rest through — `reject-all == baseline` compares
  STRUCTURE COUNTS as well as text now, so a duplicated table, a dropped
  bookmark and a destroyed section break fail it BY NAME;
* the anchors a move used to lose, which are lifted out of a revision before it
  is removed rather than going with it;
* the table Word's Compare writes twice and marks neither copy of, which
  `build` now refuses at build time.

Two of those three are refusals rather than repairs, and deliberately: an
unmarked duplicate is not a revision, and an anchor cannot be put back around
words that are being restored elsewhere without pairing information this side
cannot verify. **A moved block containing a table, or a bookmarked paragraph,
still cannot go through Compare and come back cleanly** — what changed is that
nothing ships silently now.

### ~~S2 `link_all` makes no back-link for a newly-cited entry~~ — RETRACTED 19.08
<!-- status: withdrawn -->

**Not a defect. `link_all` was right and the report was wrong.** It said
`linked 0, already linked 54, back-links added 0, unmatched 0, skipped 0` for
five works that had just been given in-text citations, and that reads like a
no-op on new work. It was an accurate description: all five were **already
cited, in FOOTNOTES**, in the baseline, and already carried both bookmarks —
the entry anchor and the `…txt` back-link target. `link_all`'s docstring says it
takes a work's first mention "body first, then footnotes", and that is what it
had done, on an earlier run.

The check that produced the report looked for `Moran1950txt` in
`word/document.xml` only. The bookmark lives in `word/footnotes.xml`. **A
back-link that is not where you looked is not a back-link that is missing** —
and `audit_links` reporting 66/66 with 0 issues was telling the truth the whole
time.

Kept rather than deleted because the shape recurs: a report of "nothing to do"
is indistinguishable from a report of "nothing was done", and the way to tell
them apart is to look for the artefact in every part of the package, not in the
one the work happened to touch.

### Two guards in `_xml.fields` decide nothing, and are kept anyway
<!-- status: not-a-defect -->

Found 2026-09-18 by the `fields()` round, and found by mutants that would
not die rather than by reading — which is why they are recorded here: the
next person to notice them will reach for the delete key, and should know
this was examined.

**`close + 1 if close >= 0 else m.end()`** (the mid-tag fallback). `close`
is `-1` only when no `>` follows the separator's attribute — which means no
end marker can follow either, so the field is never closed and its result
comes from the leftover loop as `None` whatever `sep_end` holds. The other
reader, `sep_end < 0` on a later instruction, reads `0` and `m.end()` alike.
So four of the six survivors on that line are equivalent, not killable.

**`field_spans`' own `if f.end < 0: continue`.** A field with `end == -1` is
refused a line later by `close < 0`, because `xml.find("</w:r>", -1)`
searches the last character alone and cannot match a six-character tag.

The second is the more interesting one: `internal_links` writes the SAME
line, and THERE it is load-bearing — the mutants that break it were killed
by tests that already existed. One line, two readers, two different worths.
The test's docstring now says so.

Neither is wrong; both are belt-and-braces. Removing them would be a
readability argument, not a correctness one, and this entry exists so that
argument starts from what is known rather than from a survivor list.

### Not a defect — recorded so it is not chased twice
<!-- status: not-a-defect -->

Editing a table CELL, or deleting paragraphs just above a table caption, makes
Word's Compare rewrite that caption's HYPERLINK FIELD as a `w:hyperlink`
ELEMENT. The count moves (16 -> 17, in the accepted and the rejected view alike)
and neither accept nor reject removes it. It is a representation change only:
the caption already rendered blue and underlined via `rStyle=Hyperlink` inside
the field, and both audits stay clean. Unwrapping it makes things WORSE —
`audit_links` then reports NO BACK-LINK, because that element has become the
link's only remaining form.

**The same churn runs the OTHER way on an ordinary author save.** AFI,
2026-08-21: a repair wrote twelve `w:hyperlink` elements; the author opened
the manuscript in Word, made two word edits, saved, and eight of them came
back as `HYPERLINK` fields, with every bookmark id renumbered low and rsids
on the runs. Nothing was lost — 104 bookmarks, every anchor resolving — but
the file no longer looks like what the repair wrote, and it cost twenty
minutes of believing the repair had never applied. `ingest` calls it
save-noise, correctly.

**An UNREFERENCED `word/numbering.xml` goes the same way, and the agent
is Word rather than Compare.** Aging_Well, 2026-08-24: a build was
refused with `LOST word/numbering.xml`, which read as Compare dropping
it. One handback later `ingest` on the AUTHOR's returned file reported
`removed: ['word/numbering.xml']` — the author's own save deleted it, in
a manuscript with zero `numPr` and zero `numId`. Word drops an
unreferenced numbering part on any save; Compare was never the agent,
only the first save anyone happened to be watching.

**So do not carry it, and do not add it to `CARRIED_PARTS`.** Carrying
means restoring at every build for Word to delete at every accept —
a config line that never wins, and one that reads as a live constraint
to whoever finds it next. Worse, it would have LOOKED right
indefinitely: the part present in every redline, absent from every
accepted file, and no gate compares those two.

**Nor can it go in `regenerated_by_word`**, which is the obvious home
and the wrong one. That function takes a NAME, and the rule here is
conditional on the document: a paper that uses numbered lists and loses
this part has lost something real. A blanket exclusion would buy silence
on the harmless case by going blind on the harmful one, which is the
`docProps/custom.xml` mistake that function's own docstring exists to
record.

**One observation of the new mechanism, on one manuscript.** Recorded as
a warning against a plausible fix rather than as an established fact.
The path there is the part worth keeping: three positions in one evening
— a per-paper script, a config entry, nothing — and the third was right
because the third OBSERVATION explained the first two. The disconfirming
evidence also arrived from a direction nobody had proposed to look in;
the experiment being designed was a second paper, and the answer was in
this paper's next handback. The cheaper experiment was the one already
running.

And the rule that generalises out of it, which is NOT "wait for a second
sighting": **ask what a second sighting could rule OUT.** Here it could
rule out nothing — Compare and the author's save both drop the part, so
two independent-looking observations would have agreed for a reason
neither observer knew, and the agreement would have read as replication.
A second observation that cannot fail is not evidence; it is
repetition.

So: **the form of a link is not evidence about who wrote it.** Verify a
repair by counting anchors and resolving them, never by "mine writes
elements and this file has fields". Both forms are live in any manuscript a
human has opened, and `wrap_link_in_bookmark` counts them together for
exactly this reason.

---

*Kept for the shape of the file.* This section was empty on 2026-08-18, the
first time since it was started. Thirteen were opened and closed on the 17th–
18th and not one came from a manuscript: eight from the mutation rounds and five
from a review of that day's commits — the first time this file had been filled
by looking rather than by being bitten. **The mutation rounds found offsets
nothing asserted**; the question that finds those is not "is the element in the
output" but "WHERE did it go". **The review found the case each fix's own test
did not build:** a fix and its test are written together and share an author's
blind spot, which is what the second reader is for.

The four raised on the 19th broke that run — all four came from a manuscript,
and being bitten is still how the gate-shaped ones get found. **Three of the
four were found by comparing STRUCTURE across the baseline, accepted, rejected
and target views** of the same redline, which is a check no gate was making.
The fourth was found the same way and was wrong anyway, because the artefact it
looked for was in a part of the package it never opened.

### Mutation analysis — the equivalent mutants, by module
<!-- status: note -->

Recorded rather than chased. A survivor that CANNOT change behaviour is
a fact about the code, and the next sweep should not spend an afternoon
rediscovering it.

**Do not choose the next module from `stale_figures --figures`, and do
not quote a figure from it without re-measuring.** Two independent
reasons, both established 2026-08-24 and both worth stating before the
entries below, because every entry below is a figure and a reader will
reach for the newest one they can see.

*The figures age, and the worst rows age worst.* The three highest in
the table each measured 3-10x lower when swept again, before a single
test was written: `guard.py` 43.6% -> 4.5%, `styles.py` 51.2% -> 13.9%,
`pages.py` 42.8% -> 9.0%. A figure ages against the SOURCE and against
the HARNESS, and `styles.py` fell from 36 real survivors to 10 on one
line added to the harness map — the recorded figure had been measuring
the map, not the module. `tools/replay_survivors.py` re-asks a stale
list in a minute; use it before mining one.

*And 23 of the rows were SAMPLES that did not say so.* `--sample` marks
the mutants it will not run SKIPPED, and a skip is a row, so `partial`
read them as complete: `_table_layout.py` at 460 of 2757, `placement.py`
at 260 of 1689, `edit.py` at 260 of 1411. They carry `SAMPLED n/N` now.
A share over a fifth of a module is a real estimate and worth having —
it is not a measurement of the module, and the column could not tell
you which it was.

**Setup, for cosmic-ray 8.7** (8.4's recipe in the toolkit memory is out
of date in three ways): `work_items` keeps only `job_id`, so the
operator and position come from `cosmic-ray dump`; the dump spells
outcomes lower case where the sqlite column holds them upper; and the
annotation-equivalent class has MOVED — 8.4 had an operator whose name
said "annotation", 8.7 reaches the same code through
`ReplaceBinaryOperator_BitOr_*`, because a modern annotation is a binary
or (`str | None`). Under `from __future__ import annotations` those are
never evaluated. They are 341 of `styles.py`'s 604 mutants, and counting
them scored it 41.9% against a real 85.5%. `PYTHONIOENCODING=utf-8` is
needed on the DUMP side too, for the same reason as the exec side: it
re-emits pytest output full of em dashes, dies on a cp1252 pipe, and
hands back an empty stdout — every module then reads 0.0%.

**`citations.py` — 141 mutants, 119 real, 5 equivalent (95.8%).** Twelve
survived the sweep; seven are killed by the `repair_plan` bucket tests
and the `check_citations` report tests added with this entry. The five
that remain are equivalent because the KINDS ARE A CLOSED SET of six
strings, and a comparison can only differ from `==` on a value that can
reach it:

* `f.kind == "BROKEN LINK"` → `<=`. "BROKEN LINK" sorts first of the
  six, so nothing is less than it.
* `f.kind == "REF WITHOUT CITE"` → `>=` and `f.kind == "ORPHAN REF"` →
  `<=`. Both sit inside `elif f.kind in ("ORPHAN REF", "REF WITHOUT
  CITE")`, so only those two strings reach them, and neither comparison
  can separate them differently.
* `f.kind == "DOUBLED LINK"` → `<=`. Every other kind is matched by an
  earlier branch, so only "DOUBLED LINK" arrives.
* `check_citations(docx_path, *, ...)` → the keyword-only marker
  mutated as a binary operator. Equivalent by construction.

**Re-swept 2026-09-12, after the S4/S2 citation-form fix: 131 real, none
alive (replayed).** The `DOUBLED LINK` bullet above was wrong by then, if
not from the start. `CITE WITHOUT REF` sorts before `DOUBLED LINK` and
reaches that branch, so `<=` filed it as a doubled link to untangle;
`test_the_plan_files_CITE_WITHOUT_REF_under_investigate_not_DOUBLED` kills
it. The four comparisons that ARE equivalent, the new `BRACKETED SPAN`
branch among them, carry claims in `tools/equivalents.toml` now.

**The S4/S2 lines in `_cite_repair.py`, `_cite_audit.py` and
`citations.py`, 2026-09-12.** The modules were swept whole; this entry is
about the lines that fix wrote. `_cite_grammar.py`'s share of it,
`citation_shape`, left no survivor.

    module            survivors on the fix's lines   killed   equivalent
    _cite_repair.py   66                             52       14
    _cite_audit.py     7                              4        3
    citations.py       1                              0        1

Fifteen tests in `test_citations.py` did the killing. **37 of the 52 in
`_cite_repair.py` were the three guards in `_convert` and the excerpt the
text guard quotes.** No test had ever tripped a guard, so each could be
weakened to `<` or deleted with the suite green. The tests now trip each one
by sabotaging the helper it checks: `insert_in_para` doubling or swapping a
bracket, and `relabel_link` dropping a bookmark or renaming a link. Two
older comparisons, the start-edge and end-edge tests in `respan_link`,
became equivalent when the both-edges fallback landed, and are claimed as
such.

Replayed against the new tests, `_cite_repair.py` has **67 of 1070 real
mutants alive (6.3%)**, every one on older lines: `respan_link`'s rebuild
internals, `wrap_link_in_bookmark` and `remove_outer_field`. They were not
mined. `replay_survivors` reported four of the 52 as SKIPPED rather than
killed: a mutant of a statement that spans lines does not compile when
applied to one line. `kill_check` applied those four with the whole
statement as the anchor, and all four died.

**Mined the same day: every survivor in the three modules is killed or
argued.** `_cite_repair.py` and `_cite_audit.py` were swept whole again
after the day's two repairs, `rewrap_marker` and `retarget_self_link`.
`_cite_grammar.py`'s older survivors were replayed.

    module            survivors   killed   argued
    _cite_grammar.py   67          34       33
    _cite_repair.py   144         119       23
    _cite_audit.py    199         147       46

Two rows fall short of their survivors, and both gaps are refactors. A
claim anchors on a unique line, so two identical one-line removals in
`rewrap_marker` became one statement, and its 144 survivors ran as 142
cases. For the same reason `_cite_audit.py`'s two owner readers now end on
one helper, `_sole`, and its 46 argued survivors take 45 claims. The six
that row is short went with a check in `_off_link` that the branch below
it already answered.

**Eleven `_cite_repair.py` kills were rebuild slices in `respan_link`
whose wrong answer still read right.** Every test compared visible text,
and a stray `>` or half a closing tag between runs is legal character
data, so even parsing the result passed them. `test_cite_repair_edges.py`
now rejects text outside a `w:t`. In `_cite_audit.py` the survivors sat on
thresholds and places: 45 on the majority REF WITHOUT BACKLINK waits for,
and 27 on the paragraph or gap `_reached` files a bookmark under.

Some claims rest on CPython, not on the language. `ch is "("` holds
because iterating a str yields the interpreter's cached one-character
strings; another interpreter would expire the claim, and
`verify_equivalents.py` would say so.

**`_compare_diff.py` — 743 mutants, 653 real, 617 killed (94.5%).** Of
the 36 that remain, 34 cannot change a report and 2 are cosmetic. The
sweep also puts a NUMBER on the staleness rule `tools/stale_figures.py`
already enforces: it reported 60 survivors against a worktree snapshot
taken twenty minutes before three tests landed, and **17 of the 60 were
already dead** when replayed against the harness as it stood. The tool
called it correctly and specifically — `_compare_diff.py  stale:
tests/test_compare.py`, the harness side alone, the source not having
moved — so what this adds is the cost of ignoring it: 28% of a survivor
list, all of it in the part of the module most recently worked on, which
is where the next round would have mined first. Four tests then killed 7
more — `autojunk`, the field report's paragraph number, and two
truncation widths.

The one that mattered: **`compare_paras` passes `autojunk=False` and
nothing pinned it.** difflib calls an element junk when it appears in
more than 1% of the sequence and the sequence is 200 or longer, and then
declines to match it — which describes a regression table exactly, being
hundreds of paragraphs drawn from a vocabulary of "Yes", "-", "(0.00)",
"***". Measured with autojunk left on, one added cell in a 210-paragraph
table comes back as **211 paragraphs replaced**: every cell from the
insertion to the end of the document. That is the same
report-a-human-cannot-audit failure `word_diff`'s docstring measures at
the WORD level, one level up, and the paragraph-level twin had no test.

The two left alive are the `[:60]` context width in `replaced`'s
second exit — the loss whose paragraph never reached the text layer.
Reachable only through the glyph-identical path, and cosmetic there.

The 34 equivalents fall into five classes, none worth a sixth look:

* **Interned string literals under `is` (14).** difflib's opcode tags
  and this module's own `kind`/`where` values are all identifier-like,
  so CPython interns them and `is` agrees with `==` on every input.
  Fragile as style, equivalent as behaviour.
* **Ordering over a closed domain (10)** — `citations.py`'s class,
  again. `elif tag <= "delete"` is reached only by "delete", "insert"
  and "replace", of which "delete" sorts first. The sharpest is
  `m.group(1) <= "begin"`, whose domain is fixed by the alternation
  `(begin|end)` two characters away in the regex that produced it.
* **`label_moves` (5), each for a different structural reason.**
  `-len(s)` → `~len(s)` in two sort keys is a monotone transform, so the
  order is identical; `continue` → `break` on the too-short label is
  equivalent because the walk is sorted by DESCENDING length, so once
  one is too short every later one is; `break` → `continue` on an
  exhausted count only adds iterations whose `while` guard is already
  false; and `>` → `>=` in "grew"/"shrank" cannot separate, because
  pairing requires one label to contain the other and to differ from it,
  which equal lengths forbid.
* **`hyperlink_labels`' `m.group(1)` → `m.group(0)` (2).** Group 0 adds
  the `<w:hyperlink …>` wrapper and nothing else, and `WT_RE` matches
  `<w:t>`, which the wrapper has none of. Same for the field form.
* **Three mutants on two guards whose second clause cannot fire.**
  `fmt_diff`'s `or len(pa.fmt) != len(pb.fmt)`: `_char_fmt` appends a
  character and its flags in lockstep, so equal `wtext_f` forces equal
  `len(fmt)`. `_marker_segments`' `len(before) != len(text)`: `marks` is
  collected from the `<m:r>` matches INSIDE the block `toks` is
  collected from, so `len(marks) <= len(toks)` and `!=` cannot separate
  from `<`. **That is the third and fourth dead clause this same family
  of construction invariants has produced** — `replaced` records two
  more in a comment — and the first found by a sweep rather than by
  reading. Both are kept: the invariant is a property of one helper, and
  a future `wtext_f` that normalizes where `fmt` does not would make
  them live again.

**`guard.py` — 178 mutants, 88 real, 84 killed (95.5%).** The four
survivors are `indent=1` in the two `json.dumps` calls, mutated to 0 and
to 2. The stamp is machine-read and nothing branches on its whitespace:
cosmetic, and recorded here rather than tested.

The finding is not in the survivors. It is that **`base_of` had no test
anywhere in the suite** — the function the whole staleness gate rests
on, whose own docstring records what its absence cost (`validate`
reporting twenty findings against a batch nobody was working on, and
`promote` about to copy a redline built before an entire author round
over the manuscript, Aging_Well R5). Line coverage said 96% and was not
lying: `revision.py` calls it in passing, so the lines execute. Nothing
asserted the contract, and the contract is almost entirely about the
four ways it must answer "cannot tell" rather than guess — no stamp, a
stamp predating the field, a stamp that will not parse, and a field that
is present but not a hash. The last is the sharp one: `""` is falsy but
present, so an `isinstance` check alone would return it, and a caller
comparing hashes would then find no match and call a FRESH batch stale.

Six tests, written BEFORE the sweep rather than after it, because the
harness is half of what a figure measures and there is no point
measuring a harness you already know is missing a function.

**The recorded figure was 43.6% (61/140), from 2026-08-21.** Today's is
4.5% (4/88), against a module byte-identical in length. The two cannot
be compared mutant for mutant — `--fresh` discarded the old session, so
the denominator's move from 140 to 88 has no evidence left to explain
it, and this entry does not invent one. What is certain: the figure
quoted in the table was three days old, `base_of` was untested for all
of them, and the number a reader would have acted on was wrong by an
order of magnitude in the direction that wastes an afternoon.

**`styles.py` — 604 mutants, 259 real, 252 killed (97.3%).** The seven
survivors are the `_own_rpr` set, argued equivalent one by one in a
comment at the foot of `test_styles.py` and not re-argued here.

**It was not the worst module in the package; it was the worst-MAPPED.**
The table read 51.2% (200/391). A full sweep read 13.9% (36/259), and 29
of those 36 sat in `paragraph_property` and `_ppr_attr` — whose tests
live in `test_refstyle_layout.py`, because that is where the question
comes up, and which the harness map did not name. Adding that one line
took it to 10, with no test written. This is the third instance of the
same shape (`errors.py`, `_table_core.py`, now this), and the first
found by asking the map a question rather than by being surprised by a
figure: every test file that IMPORTS a module, against the files the map
names for it.

The three that survived the map fix were a FIXTURE problem, not a
missing test. `test_paragraph_property_walks_based_on_then_doc_defaults`
walks a chain whose parent style carries no `w:pPr` of its own, so `Ref`
-> `Normal` -> docDefaults, and a mutant that breaks the middle step
arrives at the same 160 by the same route. An inherited value has to
DISAGREE with the default before the walk is observable. The third is
the one worth having beyond its mutant: a paragraph naming a style the
stylesheet does not define — the exact case this module's docstring is
about, Word rendering it in its defaults silently — was never passed to
the resolver, and the mutant there is a `KeyError` in a function every
caller is asking in order to decide whether to write a value.

**Twice in one day a stale figure sent the round at the wrong module.**
`guard.py` read 43.6% and measures 4.5%; `styles.py` read 51.2% and
measures 3.9% before any work at all. Both were the top of the table.
Pick a target by replaying or re-sweeping, never by the recorded number
— which is what `stale_figures` has been saying about QUOTING a figure,
now also true of choosing one.

**`batch.py` — 222 mutants, 166 real, 148 killed (89.2%).** Its FIRST
measurement: the module had no entry in the harness map, so no round had
ever picked it. It opened at 17.5% (29/166), the highest real figure
measured here in a day of measuring, and five tests took it to 10.8%
(18/166). Eleven mutants died for those five, replayed rather than
re-swept — the source had not moved, only the tests, which is the case
`replay_survivors` exists for and answered in a minute.

Four of the five are about what the module is FOR, and each was invisible
for a reason worth keeping:

* **the invariant gate only knew how to catch a FALL.** Every case in
  the file loses something — bookmarks 1 -> 0, paragraphs 2 -> 1 — so
  `!=` read as `<` still blocked all of them, and a carrier that
  DUPLICATES sailed through: an edit applied twice, a bookmark cloned
  with its name, a row copied. Same invisible-to-a-text-diff damage the
  gate exists for, arriving from the other side.
* **`apply_steps` "keeps going so one failure does not hide the rest"**
  — its existing test says exactly that in its docstring, and passes ONE
  step, so it cannot see it. Both `continue`s read as `break` and
  survived.
* **`preflight` reports every failure in one pass** — tested, and tested
  for the no-op verdict, and never with a no-op FIRST, so the no-op
  branch was free to end the pass there. That is the round-trip the
  whole module exists to remove.
* **the value objects are frozen, and nothing said so.** A preflight
  verdict means something only because the edits cannot change between
  being preflighted and being applied — a `Step`'s `fn` is arbitrary
  caller code holding whatever the script handed it. Three mutants turn
  `frozen=True` off.

The 18 left are bounded, and none of them moves a gate or a written
document. Eight are truncation widths in `diagnose`'s advisory sentence
(`old[:20]`, `near[0][:80]`). Five are equivalent: `hits[0]` -> `hits[-1]`
and `> 1` -> `!= 1` sit after `if not hits` and `if len(hits) > 1` have
both returned, so the list has exactly one element; `ok: bool = True` is
overwritten by `report.ok = not report.failures` on every path that
reaches it; and two `!=` -> `is not` are the interned-small-int class
recorded above. The remaining three change WHICH explanation `diagnose`
gives — wrong advice rather than wrong behaviour, costing a reader a
cycle and nothing else. Left, and named here so the next round does not
re-derive them.

**`placement.py` — recorded 8.6% (21/245), replayed 6.5% (16/245).** No
tests written: five of the twenty-one were already dead against the
harness as it stands. Listed here because the module was INVISIBLE until
today — the largest in the package, with no entry in the harness map, so
the overview a round is planned from had no line for it (see the map's
own note). The sixteen are the classes recorded above almost to a
mutant: `==` -> `>=`/`<=` over closed domains, `==` -> `is not` on
interned values, one `True` -> `False` and one number. Not mined
further, and the figure quoted here is the replayed one — the session
file still records the run it actually made.

**`pages.py` — 480 mutants, 333 real, 314 killed (94.3%), and the 19
that remain are equivalent to a mutant.** Recorded at 42.8%, the top of
the table; a full sweep read 9.0% before any work, and five tests took
it to 5.7% (19/333). **That is the third module in one
day whose recorded figure overstated it by 3-10x** — after `guard.py`
(43.6% -> 4.5%) and `styles.py` (51.2% -> 13.9%) — and the three between
them were the three worst rows in the table. Choosing by that column
sent every round of the day at a module that did not need one.

Twenty-one of the thirty were in `_printed_number`, and all of them are
GEOMETRY: the margin band a page number must sit in, and the thirds that
name its corner. Every existing case put the number unambiguously inside
both, so each threshold could be widened, halved or floored and still
answer the same. The fixtures did not disagree with the code; they never
asked it anything.

Three tests, and the first is worth having on its own account: **a lone
`42` in the middle of a sheet is not a page number.** That is what the
band is FOR, and a band widened to the whole page reads a table cell as
the printed number — silently, and as a numbering defect that is not
there. The second places a number at 28% and at 40% of the width, which
is where `left` and `centre` actually part; the third puts the NUMBER
first in an ambiguous footer, because the existing ambiguity case put
the running head first and so passed a check that only looked at the
first word.

Two more went to the 3 pt tolerance in `_outermost_line`, which took
measuring before it could be tested at all. The obvious case does not
work: **PyMuPDF gives every word on one baseline the same box** — `7`,
`page` and `Introduction` inserted at the same y all report y1 805.289 —
so descenders cannot separate them and the tolerance never applies
within a line. It applies across BASELINES: a footer holding a number
and a running head at different sizes, or a footnote sitting above the
footer. So it has a floor and a ceiling, and 2.5 pt apart is one line
while 3.5 pt apart is two. A test built on the descender theory would
have passed for the wrong reason.

The 19 that remain are equivalent, each by a construction in the code
around it. `line[0]` -> `line[-1]` sits under `if len(line) != 1:
continue`, so the list has one element and the two indexes are the same
object. `elif now > was + 1` sits under `if now <= was`, so `>` and `!=`
cannot separate. `edge == "lower"` -> `<=` or `is` is the closed-domain
and interned-literal pair recorded above. And the rest need an input
text metrics cannot produce: `(x0 + x1) / 2` -> `// 2` moves a midpoint
by less than a point, `<` -> `<=` needs one EXACTLY on a threshold, and
`width / 3` -> `width // 3` — the sharpest — needs a number whose centre
falls in a 0.4-point window.

---

### A pinned complexity number rots downward in silence
<!-- status: note -->

`tests/test_complexity_debt.py` gates the DEBT list in three directions and
not the fourth. It fails when a function JOINS the list, when a pinned one
GROWS, and when one drops below the threshold and the entry is left behind.
It says nothing when a pinned number simply gets SMALLER while staying over
the threshold — and the file describes that number as "what a later reader
measures against".

Measured on 2026-09-03, walking the package with the same `--isolated` ruff
call the test uses, three of the five entries were wrong:

    _cite_audit._audit_findings   pinned 31   actually 30
    refstyle.audit                pinned 26   actually 25
    edit.replace_in_para          pinned 26   actually 24

Not a ruff version artifact: the numbers were last touched on 2026-08-23
(`79cbad8`) and all three modules were edited through 2026-09-02, so the
functions were simplified under the pin. `edit.replace_in_para` had been
carrying a number 2 too high for ten days, which is the one that matters —
a reader deciding whether a split is worth it starts from the recorded
figure, and here it overstated the job.

**Not a defect, and deliberately not filed as one.** The one-directional
gate is the design: the file argues that shrinking the list should be a
deliberate act, and a test demanding exact equality would turn every
incidental simplification red. The note exists because the cost of that
choice is invisible — the numbers were corrected only because somebody
happened to re-measure before paying the debt down.

DEBT is empty as of 2026-09-03, so nothing is rotting today. This is for
whoever adds the next entry: re-measure before trusting the number beside
a function, and consider recording the DATE with it, which is the cheap
half of the fix and needs no new gate.

**Built 2026-09-05, and the one-directional gate deliberately kept.** A
pin is now `Pin(<complexity>, "<YYYY-MM-DD>")`, so it states when it was
true; `test_every_pin_says_WHEN_it_was_measured` refuses a bare int, a
non-ISO date and a date that has not happened yet, and the pyproject
cross-check now wants the number AND the date on one line. Re-measured
first: DEBT is still empty and nothing in the package exceeds 20, so all
three figures above are historical — `cmd_revision_validate` at 20 is the
closest anything comes. `python tools/complexity_pins.py` walks the
package (importing the measurement from the gate, so the two cannot
disagree) and prints the dict to paste back, naming each pin GREW /
SHRANK / PAID / NEW. **SHRANK is the state nothing else reports**, and
the tool exits 0 whatever it finds — a non-zero exit is one line in
`tools/gates.py` away from becoming the exact-equality gate this entry
rejects, and `test_it_exits_0_on_STALE_pins_because_it_is_not_a_gate`
holds it to that.

One thing the build found, worth knowing before the next entry: the
pyproject cross-check anchored on `<name>\s+<number>`, while the comment
around it wraps names in backticks — so an entry written in the file's
own style would have been refused with a message about drift. The
backtick is optional now.

### S2 — `compare` cannot see a manual page break: deleting the empty ¶ that holds `<w:br w:type="page"/>` reports 0 changes
<!-- status: open -->

**Measured 2026-12-19 on Weddings** (the tracked file of
`protocol_calendar_resilience`, `e11539b`). A copy with ONLY the empty
paragraph between the last Conclusions paragraph and the "References"
Heading1 removed — `<w:p><w:pPr><w:rPr>…</w:rPr></w:pPr><w:r><w:rPr>…</w:rPr><w:br w:type="page"/></w:r></w:p>`,
no text, no bookmark, no sectPr — against the original:
`docxkit compare A B --expect-clean` prints STRUCTURE (none), TEXT
(none), PARAGRAPH (none) and `REAL change locations: 0`. It exits 1 only
because of three dangling anchors already in BUILT-DOC INTEGRITY on both
sides; on a paper without those it would have exited 0. In Word the
change moves References from a fresh page to straight after the
Conclusions — a visible layout change that no layer reports.

The same paragraph was the reason for the edit: after a prose round it
fell onto a page of its own and left a BLANK sheet (36 → 37 pp in Word;
LibreOffice did not reproduce it). The repair — remove the ¶, then
`find.page_break_before(xml, "References")` — showed in PARAGRAPH only
through its `pageBreakBefore` half.

Diagnosis, inferred from the output and not read in the code: STRUCTURE
and TEXT pair paragraphs by visible text and pass over empty ones, a
`w:br type="page"` contributes no visible text, and PARAGRAPH reads
`w:pPr` only, so a break carried in a RUN belongs to no layer. Not
measured: a page break inside a paragraph that has text, a
`w:type="column"` break, an ADDED break paragraph. `lastRenderedPageBreak`
must stay ignored — Word rewrites it on every save.

Suggested fix: list manual breaks (`w:br[@w:type='page']`, perhaps
`column`) per part, each keyed by the visible text of the next non-empty
paragraph, and report added/removed ones beside `pageBreakBefore` in
PARAGRAPH — `manual page break before 'References': 1 -> 0` — gated like
it. A test: the same document with and without one empty break ¶ must
not compare clean.

Workaround in use: the Weddings fix asserted the removal itself
(paragraph count −1; the ¶ held exactly one page break and nothing else)
and gated the result on a Word render (36 pp, no blank sheet, every
caption and heading on the same page as the backup).

### S4 — no way to delete a span that holds whole links: `replace_in_para` refuses, and `allow_hyperlink=True` leaves label-less link shells
<!-- status: open -->

**Measured 2026-12-20 on AFI r22** (cut C1: delete " Kim et al. (2025)
apply the US scores to one country, and Feng et al. (2026) build a
separate index for China." from a paragraph whose two citations are
`w:hyperlink` elements to `ref_kim_2025` and `ref_feng_2026`).
`replace_in_para(p, find, "")` refuses, correctly ("the match spans a
hyperlink -- emptying 'Kim et al. (2025)' would leave the link with no
label"). With `allow_hyperlink=True` the visible text is right, but the
paragraph still holds 3 links where it should hold 1: the two citation
links survive as EMPTY `w:hyperlink` shells, exactly the failure the
refusal names, and `internal_links` still counts them. `replace_keeping_links`
needs the labels in `new`, and `remove_link` keeps the words. So no call
deletes a sentence together with the links wholly inside it. Three of
r22's thirteen cuts needed that (C1; C9, with an element link to
Table 4; C10, with a Gmyrek link, the cut ending where `fig8_firstref`
and a field link begin).

Suggested fix: `edit.delete_span(para, start, end)` in visible-text
offsets (or `delete_text(para, old, occurrence=)`). Whole `w:hyperlink`
elements and whole fldChar fields inside the span go; a run cut by a
boundary is split and keeps its `w:rPr`. It refuses a link or field cut
partway, a bookmark start or end or a note reference strictly inside,
any part of an `m:oMath`, and a run holding more than text. Something
exactly AT a boundary stays. The result's visible text is checked. Test:
a paragraph with an element link and a field link inside the span, a
link and a bookmark starting at its end, both kept.

Workaround in use: `AFI/revision/scripts/r22_spans.py` (`delete_span`,
and `what_it_removes` for the survey), built on `_xml.run_spans`,
`field_spans` and `element_spans`.

### S4 — a `w:hyperlink` nested inside an identical one passes every audit and counts twice in `invariants["links"]`
<!-- status: open -->

**Measured 2026-12-20 on AFI truth `80406cd0`**: the Table A1 caption
holds `<w:hyperlink w:anchor="tblA1_firstref"><w:hyperlink
w:anchor="tblA1_firstref"><w:r>…Table A1…</w:r></w:hyperlink></w:hyperlink>`.
`batch.invariants(doc)["links"]` is 237, because `citations.internal_links`
counts both, while `_xml.element_spans(doc, "hyperlink")` gives 125
outermost elements and the `HYPERLINK` fields number 111, 236 in all.
`docxkit crossrefs --audit` (exit 0) and `docxkit lint` (exit 0) say
nothing about it, and `revision validate`'s lint was clean on a redline
carrying it. The page shows one link. But the census is off by one, and
a tool that edits links one element at a time can change the inner one
and leave the outer.

Suggested fix: the crossrefs audit, or lint, reports a hyperlink nested
in a hyperlink, collapsing it when the anchors match and refusing when
they differ. Decide whether `invariants` counts outermost links.

Workaround: none needed in r22, since every count was compared like for
like on both sides; recorded in that round's report.

### S4 — the accepted-view CELL PROPERTIES refusal blames a save normalisation; when Compare PAIRED the new table with a different deleted one, the cause is the pairing
<!-- status: open -->

**Measured 2026-12-19/20 on FLOPs** (JITED R&R1, submitted anonymous
manuscript -> v35 anonymous): `tracked.build(..., reject_check=False)`
refuses with "the redline's accepted view does not carry the same CELL
PROPERTIES ... 116 cell(s) differ — table 10 row 1 cell 1 ...". Table 10
is the NEW Table 4 ("Data choices"). In the accepted view its cells'
`w:tcPr` gain `w:gridSpan` 5, 4 and 3 (and `w:tcW` moves first): Word's
Compare laid the new table over the deleted Table A1 (another grid) and
interleaved the two cell by cell, which the redline's page shows. The
refusal says "the usual cause is a property spelled in a form Word
normalises on save — save the clean copy through Word once and compare",
which sends you to the clean copy; the cause is the pairing. The text of
both views was right (`docxkit compare` on the XML accept and reject:
TEXT and FORMULA none). Not measured: how the accepted table renders.

Suggested fix: when the differing cells GAIN `gridSpan`, or the table's
`w:tblGrid` differs from the clean copy's, say that Compare paired this
table with a different deleted one, name the caption on each side, and
suggest the ways out (keep the two tables apart in the clean edit, or
insert the new table in a round of its own).

Workaround: `accept_check=False` from Python, with both views checked by
`docxkit compare`; recorded as flag F49 in the FLOPs trim pass.

### S2 — `tables.update` writes a number into a cell with no number as `1e+06`, which every reader here reads as 1.0
<!-- status: open -->

**Found 2026-12-20 by Hypothesis** (`tests/test_properties_tables.py`,
2000 examples), then measured directly: `update(xml, t, [[v]])` into a
cell showing NO number to copy a shape from — an empty `<w:p/>`, `n/a`,
`(0.05)`, a word, a merged group header — writes:

| value | printed | `parse_number` reads | same `update` again |
|---|---|---|---|
| 999999 | `999999` | 999999.0 | `999999` |
| 1000000 | `1e+06` | 1.0 | `1000000e+06` |
| 1234567 | `1.23457e+06` | 1.23457 | `1234567.00000e+06` |
| 12000000 | `1.2e+07` | 1.2 | `12000000.0e+07` |
| -2500000.0 | `-2.5e+06` | -2.5 | `-2500000.0e+06` |
| 0.0001 | `0.0001` | 0.0001 | `0.0001` |
| 1e-05 | `1e-05` | 1.0 | `0e-05` |

A cell that already shows a number (`0.32`) is right for all of them. So:
exponent notation on the page; an integer that loses digits (1234567 has
six significant figures left); a reading — `CellChange.moved`, and any
paper check that reads the table back through `parse_number` — off by
the exponent; and the documented no-op proof ("regenerate with the same
data" reports zero changes) broken, because the second run reads `1e+06`
as the number 1 followed by the suffix `e+06` and compounds it.

Diagnosis, read in the code: `_table_core._render_value`'s fallback for
an old cell with no leading number is `f"{value:g}"`, and `:g` switches
to exponent form for |v| ≥ 1e6 and for 0 < |v| < 1e-4. `_leading` and
`parse_number` do not read an exponent, so the next pass takes it as a
suffix. Typical trigger: a table built with blank cells and then filled
by `update` with counts or populations.

Suggested fix: never write an exponent from the fallback — an `int`
prints every digit, a float `:g`'s six significant figures positionally
(`format(Decimal(f"{v:.6g}"), "f")`, trailing zeros and point dropped).
Then widen the strategy in the workaround below to the full range and
delete the pin.

Workaround: `tests/test_properties_tables.py` draws `update` values
inside `|v| < 1e6`, `|v| >= 1e-4` or `0` (`_NO_EXPONENT`), and
`test_update_into_a_blank_cell_writes_an_exponent_BACKLOG` pins the
defect with `xfail(strict=True)`, so the fix turns it red until both
are removed.

### S1 — `styles.apply_template` never reads headers or footers: their styles are not remapped, and `missing` reports `[]` while they fall back
<!-- status: open -->

**Found 2026-12-20 by Hypothesis** (`tests/test_properties_package.py`),
then measured directly. A package whose body, `header1.xml` and
`footer1.xml` each hold one paragraph styled `Header` / `Header` /
`Footer`, a template defining only `JnlHeader`, and
`remap={"Header": "JnlHeader", "Footer": "JnlFooter"}`:

    word/document.xml ['JnlHeader']
    word/header1.xml  ['Header']
    word/footer1.xml  ['Footer']
    remapped {'Header': 1}   missing []

The running head and the footer keep ids the new styles part does not
define, so Word sets them in its defaults, and the report whose
docstring says "read `missing` — every id in it is a place the
manuscript will fall back" says nothing falls back. `Header` and
`Footer` are the styles Word itself puts on those paragraphs, so a
journal template that renames them hits this every time.

Diagnosis, read in the code: `_REFERRING_PARTS` is document, footnotes,
endnotes and comments, under a comment that calls it "every part that
can reference a style by id". Both the remap loop and the `missing`
audit walk only that tuple. The same rule `_xml.TEXT_PARTS`'s docstring
states — an operation describing the DOCUMENT is wrong if it stops at
the body — with headers and footers the parts left out
(`HDR_FTR_PART_RE` names them).

Suggested fix: walk `_REFERRING_PARTS` plus every part matching
`HDR_FTR_PART_RE`, for the remap and for `missing`. Test: the package
above, `header1.xml == ['JnlHeader']` and `missing == ['JnlFooter']`.

Workaround: none in a paper yet.
`test_apply_template_remaps_and_audits_a_header_like_the_body` pins it
with `xfail(strict=True)`; the fix turns it red, and the marker comes
off.

### S4 — `comments.annotate`'s docstring says its second number counts comments that "fell back to `generic`"; with `generic=None` it counts the bare revisions
<!-- status: open -->

**Measured 2026-12-20** (`tests/test_properties_package.py`): one
insertion no rule matches, `annotate(parts, classify, generic=None)`
returns `(0, 1)`: no comment written, and 1 in the slot the docstring
calls "comments that fell back to `generic`". A second run returns
`(0, 1)` again, because the revision is still bare. The behaviour is
deliberate — `test_annotate_generic_none_leaves_unmatched_revisions_bare`
pins `(1, 1)`, and `_annotate` names the value `unclassified` — and is
what a caller wants for its "add a rule" warning. Only the sentence is
wrong, and a caller reading it would expect 0 and write
`assert fell_back <= added`, as the property here first did.

Suggested fix: "comments, or with `generic=None` revisions left bare,
that no rule matched", in the docstring of `annotate`.

Workaround: `test_annotate_adds_balloons_and_nothing_else` reads the
number by the behaviour, not the sentence: equal to the generic balloons
when there is a generic text, only non-negative when there is not.

### S2 — an EXTERNAL hyperlink Word flattened is in no loss kind: `losses()` is `[]` and `baseline` passes
<!-- status: open -->

**Found by the review of 2026-12-20 (rev-4), on a document built by
hand — not measured on a paper.** `_tracked_gates._links` reads internal
links only, so a reference-list DOI link (`w:hyperlink r:id`) that comes
back as plain text is reported nowhere by the gate: expected one loss
and a refusal, actual `losses()` = `[]` and `baseline` goes through.
Ingest's content layer does show it (`hyperlinks: built-only`), which
is a line among many and refuses nothing.

Repro: `D:/docxkit-winter-ref/review/revision/rev_4_5_unlisted_kinds.py`
(6 DEFECT lines, still 6 after the review's fixes).

**Not fixed, on purpose.** A new LOST kind is a new CHECK, and
CONTRIBUTING's "Measure a proposed CHECK before writing it" applies:
Word may rewrite or re-mint these relationships on an ordinary save,
and a kind that fires on every hand-back teaches `--accept-loss`.
The measurement needs real prev / hand-back pairs: count, per pair,
external links by (resolved target, label) on each side, and read
what a clean author save does to them before any refusal is written.
Proposed shape if it survives: an `extlink` kind keyed by (target,
label), the target resolved through the part's rels.

### S2 — a Word cross-reference eaten while another is inserted reads as a RE-LABEL, and `baseline` passes
<!-- status: open -->

**The review's rev-3 of 2026-12-20, withdrawn the same day to a count
rule and still open.** `_tracked_gates._links` files every Word-minted
anchor (`_Ref…`, `_Toc…`) under one stand-in, because Compare re-mints
the names. So when Figure 4's cross-reference comes back as plain
words and the author inserted one to Table 5 in the same sitting, the
`_Ref` family holds as many links as before: `revision baseline`
prints `Figure 4 -> Table 5` under RE-LABELLED, refuses nothing, and
the lost link becomes one that was never there. The same holds for a
field flattened in the body beside one typed into a footnote.

Two tighter rules were written and both refused innocent hand-backs
(two independent reads; cases in
`D:/docxkit-winter-ref/recheck/revision/loss_rules.py` and
`D:/docxkit-winter-ref/recheck2/revision/xref_rule.py`):

- by PLACE (`769a8d9`): refused every renumbering after a figure was
  inserted (X1, X2, X4);
- "a name gone is a field gone" (`a89f8bd`): refused a sentence moved
  into a footnote (I2, I2b), a caption deleted and re-inserted (I1), a
  rebuilt table of contents (I3), and `_Ref` names re-minted beside an
  `_ENREF_` that kept its own (I4).

What stands (`revision._losses._word_changes`, `8a14c38`): match by
name over the whole document; count what is left per anchor family; a
family has lost something only when more of its links are unmatched
before than after. On the reviewer's fuzz of 4,000 hand-backs it
refuses no innocent one and exactly the real losses the pre-pass code
refused; it misses 927 that `a89f8bd` caught.

**Not to be tightened on built documents again.** Every rule so far
was argued from what Word is believed to do to `_Ref` names, and none
of it was measured. Needed first, on real prev / hand-back pairs from
papers that use Word's cross-references: for an ordinary author save,
a field update (F9), a caption deleted and re-inserted, and a Compare
— which `_Ref` names survive, which are re-minted, and whether a
re-mint is ever partial. Only a name behaviour Word is SEEN to keep
can carry a rule that tells an eaten field from a re-inserted one.

Tests that pin the residue as it is: `tests/test_revision.py`, the
three named `test_KNOWN_RESIDUE_…` in the cross-reference block.

### S2 — `update` reads a raised numeric note marker as more digits of the number
<!-- status: open -->

**Seen by the fixer of the 2026-12-20 review; older than that pass.**
A cell `0.32` followed by a raised (or lowered) `2` reads as `0.322`,
so `tables.update` writes the new value to three places and the marker
is absorbed. Expected: the marker is not part of the number, as a
raised letter already is not. Not fixed: outside the review's items,
and it changes what `update` writes for every such cell.

### S2 — a caption's SEQ field typed over, and an equation retyped as text, pass the loss gate
<!-- status: open -->

**Found by the review of 2026-12-20 (rev-5), on documents built by
hand — not measured on a paper.** Two shapes `losses()` answers `[]`
for, and `baseline` passes:

- a caption whose `SEQ` field came back as a typed number (the caption
  no longer renumbers);
- an `m:oMath` retyped as plain text. The glyph kind sees a downgrade
  INSIDE maths that survived, and says nothing when the maths is gone.

Ingest's content layer mentions each (`hyperlinks built-only '3'`,
`formula: tokens`); the gate does not.

Repro: `D:/docxkit-winter-ref/review/revision/rev_4_5_unlisted_kinds.py`.

**Not fixed, on purpose**, for the reason in the entry above: both are
new loss kinds. Measure first, on real prev / hand-back pairs — the
count of `m:oMath` and of non-link fields (SEQ, the citation add-ins')
per side, across ordinary author saves and across Compare, which is
known to drop `oMathPara` and rename maths untracked. Proposed shape if
it survives: report a DROP in either count as a loss, named by the
caption or by the equation's joined text.

### S2 — `keep_together` never sets `keepNext` on a table's LAST row, so nothing binds the notes under it
<!-- status: open -->

**Found by the review of 2026-12-20 (struct-11), in the XML only — the
page was not rendered.** With a note in the block the last row's
`keepNext` is `[False]`, and `placement.audit` reads rows `[:-1]` and
reports nothing. Expected, if the house rule "notes never alone on the
next sheet" is to hold from the XML: the last row keeps with the note.

**Not fixed, on purpose: the author's call.** It would put `keepNext`
on the last row of every table with notes in every paper, and whether
Word then moves a whole table to keep a two-line note is a question for
a render, not for a reading. The other half of struct-11 (clearing the
flag left an empty `w:pPr`) is fixed in `41fbe13`.

Repro: `D:/docxkit-winter-ref/review/structure/` (REPORT.md, item 11).

### S2 — `reorder_rows` leaves a rule where it was: the row moves and its border does not
<!-- status: open -->

**Found by the review of 2026-12-20 (tables-2, the second half).** A
mid-rule or the bottom rule is written on the row that carried it, so a
reorder that moves that row moves the rule with it, and the table's
last row can end without one. The vertical-merge half is fixed in
`2648050` (a refusal); this half is documented in the docstring only.

**Not fixed, on purpose.** Which rule belongs to the POSITION (the
bottom rule) and which to the ROW (a panel's mid-rule) is a guess from
the XML. A caller reorders, then calls `booktabs` again.

### S4 — `link_all` advises a/b suffixes for two works that differ in their co-authors
<!-- status: open -->

**Found by the review of 2026-12-20 (cite, "noted").** "Acemoglu and
Restrepo (2019)" and "Acemoglu and Autor (2019)" share a surname+year
key: both are reported as matching 2 entries, the advice is a/b
suffixes, and neither is linked. Author-date style does not suffix
there — the co-author tells them apart. Expected: each linked to its
own entry, by the co-author the citation names.

**Not fixed: it follows from the surname+year key**, and a key that
carries the second author changes every bookmark name the papers hold.
Workaround: `aliases`.

Repro: `D:/docxkit-winter-ref/review/cite/probe1.py` (B3b).

### S4 — a lead-in before a listed Russian pair costs the pair its link; in English it links the lead-in's entry
<!-- status: open -->

**Found by the review of 2026-12-20; a fix was made and withdrawn the
same day.** In "По данным Росстат, Иванов и Сидоров (2020)" the scanner
takes Росстат as the chain's first name, no entry has those three, and
the citation is cut to an unmatched "Сидоров (2020)" while "Иванов,
И., и Сидоров, С. (2020)" is reported uncited. That miss is visible.

**The simple fix (`4ae8dc9`: keep the chain whole when its tail is a
listed pair, let `resolve_lead` drop the head) was reverted in
`d682791`.** When the head has an entry of its own in that year,
`resolve_lead` keeps it and the whole span is linked to the HEAD's
entry with no audit finding — a visible miss turned into an invisible
wrong link. English has always done exactly that, and still does:
"According to Eurostat, Jones and Brown (2020)" with a Eurostat (2020)
entry listed links the span to `Eurostat2020`.

A real fix decides between head and pair from the list before any link
is written, for both languages, and passes both rows of
`test_KNOWN_GAP_a_lead_in_before_a_listed_pair_costs_the_pair_its_link`.
Cases: `D:/docxkit-winter-ref/recheck3/cite/battery4.py` (x01–x06).

### S3 — `pages.number` reads a footer's relationship by its own rule, and an absolute Target raises `KeyError`
<!-- status: open -->

**Read from the code during the `_rels` move of 2026-12-20, not run.**
`pages._FOOTER_TARGET_RE` and the `footer()` closure in `number`
resolve a Target with `normpath(join("word", target))`, do not exclude
`TargetMode="External"`, and do not normalise a backslash. An absolute
Target (`/word/footer1.xml`) becomes a name that is not a parts key,
so `parts[name]` raises a bare `KeyError`. It is the defect fixed in
`figures` on 2026-12-16 (`package.resolve_target`). Needs a repro
first; the reader filters by Type, which `Relationship` does not
carry, so it cannot simply sit on `relationships`.

### S4 — eight more pairs of relationship readers and writers that disagree
<!-- status: open -->

**Inventory of the `_rels` move, 2026-12-20; none merged, because none
is textually identical.** (1) Three id patterns in `_rels`:
`_REL_ID_RE` takes any id, `_ID_RE` only `rIdN` behind a word
boundary, `next_rid`'s inline one has no `\b` and so counts
`ContentId="rId9"`; an id not of the form `rIdN` is invisible to
`next_rid` and `_free_rid`. (2) Three writers of a `<Relationship>`:
`add_relationship` escapes attributes and inserts before the FIRST
close tag; `carry_properties` and `restore_parts` splice before the
LAST and `carry_properties` writes attributes unescaped. (3) "Which
media does a part draw" is asked three ways (`_hygiene_parts._reached`:
any quoted value equal to the id; `_compare_read._drawings`:
`r:(embed|link|id)`; `figures._EMBED_RE`: `r:embed`). (4) "Is this a
rels part": any `_rels/` folder in `_is_rels`, `word/_rels/` only in
`tracked` and `_compare_read`. (5) Furniture decodes one rels part
strictly in four places and with `"replace"` in three. (6) The
document rels name has four spellings of one value. (7)
`figures._IMAGE_REL_ID_RE` filters by Type. (8) No writer probe
reaches `add_relationship` (`tools/oracle_reach.py` holds an
exemption that says so).

### S4 — `docxkit count --exclude <typo>` is an "internal error"; `api --signatures` prints frozensets in a varying order
<!-- status: open -->

**Seen by the independent read of the 2026-12-20 moves; both older.**
`docxkit count --exclude References` exits 70 with `ValueError:
unknown bucket(s)` for what is a user's typo (expected: usage, exit
2, naming the buckets). `docxkit api <topic> --signatures` prints a
frozenset default in an order that differs between runs, so its
output cannot be diffed.

### S2 — `placement.place` takes the page break under a table with it
<!-- status: open -->

**Found by the review of 2026-12-20 (struct-6); a fix was made and
withdrawn the same day.** When `place` moves a table up to its mention,
a paragraph directly under the table that holds only a page break
travels with it, so the page that followed the table's old position
loses its break.

**The fix (`0be782c`, leave the break behind) was reverted in
`072011a`.** In the house layout — exhibits at the end, separated by
page-break paragraphs — it left every break behind, and three stood in
a row at the tail, which is how blank sheets are made. Whether the
break belongs to the table or to the page after it cannot be told from
the XML: it needs a Word render of both outcomes. The reviewer's cases
are pinned at the pre-fix outcome, and are in
`D:/docxkit-winter-ref/recheck/structure/t_place.py` (`pb_between`).

### S2 — a range opened above a caption and closed beyond the block is stretched or inverted when the table moves
<!-- status: open -->

**Found by the review of 2026-12-20 (struct-12); a fix was made and
withdrawn the same day.** A body-level `bookmarkStart` or
`commentRangeStart` directly above a caption travels with the table
even when its end lies outside the block, so the range is stretched
when the table moves up and inverted when it moves down.

**The fix (`bd14b4c`, leave such a start behind) was reverted in
`3ba3730`.** When the end sits in the next table's caption and that
table moves too, the start left behind ends up after its end; and a
block already under its anchor was moved out of the range that
enclosed it. Which order Word tolerates, and what the range should
cover afterwards, needs a Word render. Cases:
`D:/docxkit-winter-ref/recheck/structure/t_place.py`
(`range_end_in_next_caption`, `beyond_range_block_in_place`,
`own_range_end_after_pb`).

### S2 — `dedupe_comments` drops a real note: "the paragraph a comment is on" is the last `w:p` to OPEN before it
<!-- status: open -->

Found 2026-12-21 by the mutation sweep of `_hygiene_comments.py`
(`_comment_paragraphs`, lines 126-135). The owner of a comment mark is
taken as the last `<w:p` to open before it, with no depth and no closes
read. Two comments by the same author with the same text are then one
paragraph's duplicate when they are not:

- comment 1 inside P1, comment 2 opened at body level between P1 and a
  table (its reference in a cell): comment 2 is dropped — a note that is
  on the table;
- comment 1 in a text box's inner paragraph, comment 2 in the host
  paragraph after the box: dropped as one paragraph;
- both in the host paragraph, one before the box and one after: kept as
  two.

Four surviving mutants on line 127 are left open on purpose: they differ
from the code only on these inputs, and there their answer is the better
one. Not run on a corpus document.

### S4 — `smarten` curls the opener of `'ln_'` and leaves the closer straight
<!-- status: open -->

Found 2026-12-21 (`_hygiene_typography.py:347` and `:384`). The closing
quote is found with `\w'`, which takes an underscore; the apostrophe rule
curls only after `isalnum()`. `variables prefixed 'ln_' are in logs`
comes out with a curly opener and a straight closer (openings 1,
ambiguous 1). The surviving mutant on line 393 (`changed = False`) is
reachable only through this and is left open.

### S3 — a relationship closed `</Relationship >` is not seen as closed
<!-- status: open -->

Found 2026-12-21 (`_rels.py:154`). The close tag is looked for as the
literal `</Relationship>`; a space before `>` is well-formed XML and is
missed. With `<Relationship Id="rId3" ...></Relationship ><Relationship
Id="rId5" ... Target="styles.xml"></Relationship>`, `relationships()`
gives rId3 a span that runs through rId5's close, so
`hygiene.strip_parts` removes the styles relationship with the customXml
one; where the spaced close is the last paired element the span stops at
the open tag and an orphan close is left — the part no longer parses.
No known producer writes that spelling. Same literal, read not run:
`add_relationship` (line 198) tests `"</Relationships>" in xml`. Six
surviving mutants on `if close != -1:` are neither pinned nor claimed
until the close tag is read with a pattern.

### S2 — an uncaptioned picture above "Figure 1." turns a captions-above paper into captions-below
<!-- status: open -->

Found 2026-12-21 while testing `_compare_read._owners` (an observation,
not a mutant). Layout `[picture, "Figure 1. First", picture, "Figure 2.
Second", picture, "Figure 3. Third", picture, "Note: sources."]` is
labelled Figure 1, 2, 3, 3 where the three figures should be 1, 2, 3:
the logo votes "below" and cancels the last figure's vote, the stranded
count ties 0-0, and a tie reads down. The same shape as the LI7 case
once a logo or photo precedes the first caption. One mutant on line 749
(`<=`) is left open: it only differs on mixed-convention documents with
no clear right answer.

### S2 — `compare` reports no FORMAT change in a block that gained or lost a paragraph
<!-- status: open -->

Found 2026-12-21 (`_compare_diff.py:783-789`, `replaced`). FORMAT is
skipped for a replaced block of unequal length because "every paragraph
after the odd one out is paired with its NEIGHBOUR". That stopped being
true when `_pair_block` began pairing unequal blocks by content, so a
format change riding on a text edit goes unreported whenever the same
block gained or lost a paragraph. Input: a paragraph deleted ahead of
two edited notes, "Standard errors" made bold; `format == []`.
`test_a_block_that_LOST_a_paragraph_compares_no_format_either` pins
today's behaviour as the documented rule — it is to be turned round
with the fix, not read as a decision.

### S4 — three drawings under one repeated caption are paired by place; the docstring says by name
<!-- status: open -->

Found 2026-12-21 (`_compare_diff.py:1059-1061`, `media_pairs.unique`).
Since `05e916f` `drawn_media` numbers drawings under a caption across
the whole figure, so keys are unique by construction and the `unique`
filter can never drop one (dead code, one mutant left open). The
docstrings at 1048-1053 and 1002-1003 still promise pairing by name for
a repeated caption. Three drawings under "Panel." reordered c, a, b with
names and bytes kept give three MEDIA CHANGED. Which rule is wanted is
the author's call.

### S4 — small things the 2026-12-21 mutation sweep showed, none giving a wrong answer
<!-- status: note -->

- `_tracked_gates.py:962-963` (`said`): the paragraph-property refusal
  prints `entry['from']` / `entry['to']` through an f-string, so the
  reader gets a Python list repr (`['indent left 720', 'indent right
  720'] -> (none)`). The exact line is pinned in
  `tests/test_reject_properties.py` (`_WAS_INDENTED`).
- `_tracked_gates.py:839` (`_cell_edges`): `len(edges) > 1` differs from
  the next conjunct only for a gridless table with `w:gridSpan
  w:val="0"`; pinned by
  `test_with_NO_grid_there_are_no_edges_whatever_the_span_says`.
- `_hygiene_furniture.py`: `:366` `held is None or owner is None or` is
  redundant with the two tests below it; `:411` the `DOCUMENT not in`
  guard is dead; `:492` `if at < len(theirs) else {}` is dead since the
  length guard at 484; `:619` and `:688` `at < len(titles)` is always
  true; `:362` the `break` is only an early exit.
- `_compare_diff.py:633`: only the middle conjunct decides; `:591`
  `n == m or` saves work, not the answer.
- `_compare_diff.py:613` `best = {(n, m): 0.0}`: two mutants (`-1.0`,
  `1.0`) are left open — only the float rounding of an exactly tied
  pair of totals can differ.
- The harness map (`tools/harness_map.py`) had not named
  `tests/test_section_gates.py`, `test_reject_properties.py`,
  `test_moved_note_risks.py` and `test_revision.py` for the modules they
  test; about 180 "survivors" of this sweep were that omission. Every
  recorded survival figure for `_tracked_gates`, `_compare_diff`,
  `_compare_read` and `_hygiene_furniture` from before 2026-12-21 is
  void.

## Where the fixed entries are

Closed entries live in [`BACKLOG-ARCHIVE.md`](BACKLOG-ARCHIVE.md) — 213
of them, under its `## Fixed`, and they are kept: *"did we ever fix
that?"* is a real question later, and several are cited from the papers
by heading. They moved out on 2026-08-30 because this file had become
91 % archive — 11 entries under `## Open` behind 213 closed ones, in
10,792 lines. A backlog is the working list, and the working list could
not be seen.

**`## Fixed` is a heading in the ARCHIVE and nowhere else**, which is
what makes the split gated rather than merely tidy: a closed entry left
in this file has no section it is allowed to sit under, so
`tools/backlog_status.py` fails on it instead of finding it a home.
That section heading is load-bearing — this one is deliberately not
called `## Fixed`.

`tools/backlog_refs.py` reads the pair too: a `Refs BACKLOG.md` commit
counts as recorded once a later commit closes an entry in EITHER file.
