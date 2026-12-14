# S7-DECISIONS — Decision Packets Refresh (Shift 7, Lane D)

**Date:** 2026-12-13 (Shift 7). **Scope: accuracy work only.** No
decision was adopted, no grant was made, no default was changed, no
package was re-staged, and nothing was re-zipped. Option A (NFC
shadowing) is not re-proposed anywhere in this refresh — Option B
stands as decided. Every factual claim in each packet below was
re-checked against the current tree artifacts on 2026-12-13; where a
claim no longer matched, a dated correction note was appended **in
the packet itself** (listed per packet). Verification methods:
direct file reads, `sha256sum` on every cited binary/zip, RSF/source
greps, the S4 audit ctrtool record, and fresh re-runs of the two
PC-side prototypes (audio + COMSEG).

**Global state confirmed before the per-packet work (2026-12-13):**
- Packages unchanged: #2 zip `3b4acc7e…`, #5 zip `97907bdf…`,
  #6 zip `a229c633…` — all hash-identical to the Shift 6 closeout.
- Nothing has run on a console; the one-session hardware run
  (Packages #5 → #6 → #2) is still pending. Every hardware-gated
  precondition in the packets is therefore still open.
- No adoption has leaked into the spec: PROTOCOL.md still pins
  `colour_format == 0` (§2.3/§2.6 rule 5), contains zero `WCFX`
  text, and DECISIONS.md still ends at D28 — no D29/D30/D31 has
  been allocated by anyone.

---

## (1) B2 — SVC grant for the audio tap

**Packet located:** `lanes/s6-svccheck/SVCCHECK.md` (the B2 packet;
the underlying design is `lanes/s6-audio/AUDIO-DESIGN.md` §8.2/§9).

**Verdict: CORRECTED — one addendum appended (actionability, not
facts).** The packet's facts all re-verify today:
- Audited streaming CXI `b32550117699e384…` — hash re-verified in
  both preserved copies (`module-stream/superseded/…` and Package
  #6's SD copy, identical).
- Allowed syscalls end at 0x3D: `svcQueryMemory` (0x02) **PRESENT**,
  `svcInvalidateProcessDataCache` (0x55) **ABSENT** — matches
  SVCCHECK §3.1, the S4 audit ctrtool record
  (`lanes/s4-audit-pkg/ctrtool-final-b3255011.txt`), and the source
  RSF (`stream.rsf` lists `QueryMemory: 2`, no invalidate entry;
  the probe RSF carries both 84 and 85, as the packet says).
- §3.5's side note is still accurate: the live-tree CXI is the
  Shift 6 rebuild `bf1b2607…` (392,192 B, re-hashed today), neither
  the audited nor the ladder CXI, with the same SVC conclusion.

**What was missing:** the packet stated the decision (§4) but not
in one-word form, and carried no explicit "what happens on no."
A dated addendum now appended to SVCCHECK.md states: question
(grant SVC 0x55, one RSF line, nothing else), words `grant55` /
`no`, **no crew recommendation on record** (deliberate — it is a
capability grant), and consequences of each answer (yes → AUDIO
§9 step 2 passes, still gated by B1 + B3; no/no word → audio
console build stays blocked at step 2, everything else
unaffected). **Nothing was granted.**

## (2) Audio B1 / B3 / B4

**Packet located:** `lanes/s6-audio/AUDIO-DESIGN.md` — B1 = §3 +
§8.3/§9 step 3 (adopt the WCF audio packet revision), B3 = §1's
qualifying-yes rule + §8.3/§9 precondition, B4 = §2.1 codec table +
§8.3 (ADPCM default vs µ-law ears call). There is no separate
audio packet folder; this design document is the packet, as the
Shift 6 closeout recorded it.

**Verdict: CORRECTED — one dated correction note appended to
AUDIO-DESIGN.md covering two stale blockers:**
1. **B2 cross-reference stale:** §8.2/§9 step 2 spoke of the SVC
   check as unverified. It has since been run (packet (1) above):
   0x02 present, 0x55 absent — B2 is a live grant decision, not a
   pending check. The note in the packet says so.
2. **B6 stale:** §8.3 claimed the Witness tab still rejects
   half-res frames. Lane S6-WITNESS-HALFRES proved the tab-side
   fix had already landed in Shift 5 (F-HALF), re-verified live
   half-res on every decoder route, and the tab selftest now
   stands at **218/218**. B6 is closed; §9 step 7's "closes B6"
   framing is already-satisfied. (The shipped Witness ZIP was not
   rebuilt — see (6).)

**Everything else re-verified current:** §6.2 memory funding
(module total 1,409,336 B / headroom 163,528 B — STREAM-IMPL
records the Shift 6 log fix at delta 0 B), and the §7 prototype
numbers re-run this shift: `audio_proto.py` **SELFTEST PASS** —
1,640 B wire packet, 33,546 B/s, lossy run 36 gaps / 57,600
samples concealed, +300 ppm drift estimated at exactly 1.000300.

**Actionability audit:** B1 — question (§3 adoption), options
yes/no, consequences in §9 (yes → steps 3+ execute in order; no →
design stays design, PROTOCOL unchanged). B3 — the rule itself is
the question (accept the sysmodule-vehicle + sound-playing +
ears-pass definition as the only unlock); the design's position is
on record in §1, and §9's closing branches state what each
non-qualifying probe outcome does. B4 — recommendation on record
is **ADPCM as default** (§2.1); µ-law stays codec 1, PCM16
diagnostic-only either way; B4 blocks only the final codec
default, nothing else. All three still await Nate; the Package #5
V7 app-vehicle reading remains opportunistic-only, exactly as B3
says (SESSION-CARD's branch table agrees).

## (3) COMSEG C1 / C2

**Packet located:** `lanes/s6-comseg-adopt/` (README +
COMSEG-EVIDENCE.md + COMSEG-DIFFS.md + COMSEG-ROLLBACK.md +
TRACEABILITY.md); source proposal `lanes/s6-comseg/`.

**Verdict: CURRENT — no correction needed.** Re-verified today:
- Prototype re-run: `test_comseg.py` **PASS, all 17 checks**
  (36 B/frame wire cost, 37 ms dwell / 21 ms encode recovered
  exact, +15.00 ms transit spike, 3,000-mutation parser safety) —
  matches the packet's 17/17 claim and `results.txt`.
- DECISIONS.md still ends at D28, so the packet's D⟨next free⟩
  collision handling (D29 if COMSEG lands first, D31 if Q1/Q2 land
  first) is still exactly right; PROTOCOL.md contains no COM text.
- Packet states, confirmed present: question C1 (4 ticks vs
  severed 3 ticks vs no), question C2 (flag bit 4 `EXT_TICKS` vs
  no bit), words `4tick`/`3tick`/`no` and `bit`/`nobit`,
  **recommendations on record: C1 = `4tick`, C2 = `nobit`**
  (DIFFS §H reasoning intact), and consequences of each answer
  incl. the 3-tick variant keeping the 32-byte block with
  send-start reserved, and rollback at three depths.
- The packet's own flagged caveats (proposal-asserted patch cost,
  the 0.531 MB/s R0 base behind the 0.27% figure, tx_buf vs
  in-ring patch wording) were already corrected inside the packet
  by its TRACEABILITY.md; nothing newer in the tree contradicts
  them. No hardware precondition is claimed — correctly, per the
  proposal.

## (4) Q1 — Half-res adoption

**Packet located:** `lanes/s6-adopt/` (README +
Q1-HALFRES-EVIDENCE.md + Q1-HALFRES-DIFFS.md +
Q1-HALFRES-ROLLBACK.md + TRACEABILITY.md); proposal
`lanes/s4-polish/PROTOCOL-AMENDMENT-HALFRES.md`.

**Verdict: CORRECTED — dated notes appended to
Q1-HALFRES-EVIDENCE.md and Q1-HALFRES-DIFFS.md.** One factual
claim had gone stale:
- The packet cited the ladder CXI `e8e586b0…` (388,096 B) as the
  tree artifact and priced the adoption rebuild at 388,096 B. The
  live tree CXI is now the Shift 6 rebuild `bf1b2607…`,
  **392,192 B** (re-hashed today); `e8e586b0…` survives only in
  the s6-cleanroom attempt-1 copy and the s6-verifier-id fixture.
  The correction notes state the new lineage and that an adoption
  rebuild will be sized/hashed from the current tree.

**Everything else re-verified current:** default still
`LADDER_PINNED` (`module-stream/source/main.c`,
`config_defaults()`); Package #6's `config.txt` still has no
`ladder_variant` line; Package #6 still ships the audited
`b3255011…` CXI; the 213 host checks / variant facts are as
recorded in Shift 5 and re-verified in Shift 5's VERIFICATION-5.

**Actionability audit:** question, words `halfres_a` /
`halfres_b` / `no`, the proposal's own recommendation (variant
(a) — R5′/R6′/R7′ replace R5-full), full diffs per variant, and
rollback at three depths are all present. **The gating condition
is stated in the packet and is still unmet:** adoption condition
(1) — Spike #2 hardware calibration not killing the amended
rungs — has not happened; nothing has run on a console and the
Spike #2 log does not exist yet. A yes today is explicitly a yes
ahead of that gate, with amendment §8's kill/demote lines
becoming a post-adoption check; "wait for the log" leaves every
diff in the packet applicable unchanged. That framing is the
packet's own and is still accurate.

## (5) Q2 — 4:4:4 chroma adoption

**Packet located:** `lanes/s6-adopt/` (Q2-CHROMA444-EVIDENCE.md +
Q2-CHROMA444-DIFFS.md + Q2-CHROMA444-ROLLBACK.md +
TRACEABILITY.md); evidence `lanes/s2-chroma/`, integration spec
`lanes/s2-chroma-prep/CHROMA-PREP.md`.

**Verdict: CORRECTED — one dated note appended to the packet's
TRACEABILITY.md (flagged item 1 superseded in part).** The
numbers themselves all re-verify:
- **Bytes: +25% at q70 / +26% at q85** (6-scene mean frame
  11,245 B → 14,029 B at q70) — `lanes/s2-chroma/numbers.md`
  re-read today; worst scene +41% (game-platform q85).
- **Encode: ×1.54 modelled** — ENCOPT §1 IFAST basis: 28.78 ms
  (4:4:4) vs 18.65 ms (4:2:0), top q70, QEMU instruction-count
  model, explicitly *modelled, not hardware*. (The ×1.58 figure
  in QEMU-MEASURE is the older ISLOW-basis number for the same
  comparison — not a contradiction; the packet's ×1.54 is the
  IFAST figure it cites.)
- Edge-PSNR and "quality cannot buy back subsampling" rows trace
  to numbers.md exactly as the packet's traceability recorded.

**The staleness:** TRACEABILITY flagged item 1 said DESIGN.md
§9.4 overstates the byte cost at ~+35%. Later the same day,
S6-DOCFIX already corrected §9.4 in place (spike-scoped +35%,
+25%/+26% averages stated, dated correction box) — verified by
direct read today. The appended note records that, and that the
Q2 DIFFS step F adoption note's byte-cost sentence is therefore
already in §9.4 and need not be re-added on adoption (its
supersession sentence still stands).

**Actionability audit:** question, words `444` / `no`,
recommendation on record (**adopt 4:4:4 as the Phase 2 default**
— evidence card, restated in the packet, counter-position also
stated), full diffs, honest readiness gap (a small code lane —
`chroma` config key + `colour_format=1` emission + receiver
relax — not a pure flip), and rollback at three depths are all
present. No formal precondition; the console encode-CPU unknown
is a measure-after-the-flip item contained by the governor, as
the packet states. Default today is still 4:2:0 everywhere
(PROTOCOL §2.3/§2.6 re-read today).

## (6) WITNESS-REZIP — status only

**Packet located:** `lanes/s2-witness-rezip/REZIP.md`.

**Verdict: STILL BLOCKED — left completely untouched, as
ordered.** No re-zip was attempted, nothing was built, unpacked,
run, or copied from the Witness tree by this lane, and neither
REZIP.md nor the zip was modified. Status re-verified read-only:
- The stale zip is still in place, byte-identical:
  `~/workspace/the-witness/the-witness-app.zip`, **184,046 B,
  SHA-256 `45e0af08e53fa7c6c5c598cbf9f1a4cef3167798bd56e5415e4d74202f5ca41f`**
  (re-hashed 2026-12-13) — the Dec-9 v4.1-era archive, no Capture
  modules, no wheel.
- It still needs **Nate's explicit go-ahead** before any follow-up
  lane re-zips and verifies. Nothing in Shifts 3–7 changed that.

**One staleness flag, recorded here only (packet untouched):**
REZIP.md §2/§4 describe the re-zip source as the v4.2.2 tree with
a 206/206 selftest expectation. The tree has moved since: Shift 5
landed the half-res Capture-tab handling and the selftest rose to
211/211, and Shift 6's S6-WITNESS-HALFRES added 7 more checks —
**218/218** is the current in-tree expectation. If/when Nate
gives the go-ahead, the re-zip lane must build from the current
tree and verify against 218/218, not the packet's 206/206 —
REZIP.md's §1 staleness proof for the old zip (hash, size,
missing modules) is unaffected and still exact.

---

## Summary table

| Packet | Location | Verdict |
|---|---|---|
| B2 SVC grant | `lanes/s6-svccheck/SVCCHECK.md` | Corrected — one-word addendum appended; facts all current |
| Audio B1/B3/B4 | `lanes/s6-audio/AUDIO-DESIGN.md` §§1–3, 8, 9 | Corrected — B2-resolved + B6-closed note appended; prototype re-run PASS |
| COMSEG C1/C2 | `lanes/s6-comseg-adopt/` | **Current** — prototype re-run 17/17 PASS, no correction |
| Q1 half-res | `lanes/s6-adopt/` Q1 files | Corrected — tree-CXI hash/size notes appended; Spike #2 gate still unmet, as packet states |
| Q2 4:4:4 | `lanes/s6-adopt/` Q2 files | Corrected — TRACEABILITY note (§9.4 already fixed by DOCFIX); +25%/+26% and ×1.54 IFAST-modelled verified |
| WITNESS-REZIP | `lanes/s2-witness-rezip/REZIP.md` | **Blocked, untouched** — zip byte-identical; one staleness flag (206/206 → 218/218 expectation) recorded in this refresh only |

**Packets not located:** none — all six named packets were found
in the tree. **Defaults changed by this lane:** none.
**Files changed by this lane:** the four dated correction/addendum
appends listed above, plus this record.

---

## Correction — 2026-12-13 23:37 UTC (Shift 7, Lane G; append-only, supersedes two citations above)

Lane E (`lanes/s7-verify/VERIFICATION.md`) partially DISAGREED with
this refresh on two record-level points. Lane G re-derived both
independently; Lane E is right on both. The original text above is
left unchanged; this note supersedes the two citations named.

**1. Live-tree CXI hash — the `bf1b2607…` citation is superseded.**
This refresh cites the live-tree module
(`module-stream/3dscapture.cxi`) as the Shift 6 rebuild `bf1b2607…`
(392,192 B, "re-hashed today") in the B2 packet verdict and in the
Q1 correction. Re-hashed by Lane G on 2026-12-13 23:37 UTC, the file
currently hashes to
`f6caf067b0ffffcbbb50d52fbde08c24e6ce2c9f527e82603ea203385f28e125`
(392,192 B — size unchanged). It hashed `bf1b2607…` early in the
Shift 7 window (Lane E's first check) and `f6caf067…` at Lane E's
verification close; Lane G's hash agrees with the close value. Any
future adoption rebuild must be sized/hashed from the tree as it
then stands, not from `bf1b2607…`. The packaged audited CXI
`b3255011…` is **unaffected**: Package #6's zip
(`a229c63306d4b3d87da4141564a77f59020d660e827aca1d30fa72f4b3d93511`)
and its `sd/` copy both re-verified `b3255011…` by Lane G today.

**Cause check for the mid-shift change — UNEXPLAINED on the
in-tree evidence.** What the evidence does establish: both
`module-stream/3dscapture.cxi` and
`module-stream/superseded/pre-s5-ladder-b3255011.cxi` carry the
same mtime, 2026-12-13 23:23:38 UTC (12 ms apart) — one write event
touched both files. It was **not** a rebuild: no build output in
`module-stream/build/` and not `module-stream/3dscapture.elf`
changed (all still carry the 2026-12-13 06:04 UTC timestamps of the
Shift 6 s6-log rebuild), and no build log or script in the tree
records or performs this rewrite (the package verifiers write only
to their own temporary selftest fixtures). Structurally, both files
were rewritten in the same mangled form: the 0x200-byte RSA
signature + NCCH header is gone, the exheader now sits at file
offset 0, bytes 0x600–0x800 are duplicated at 0x800–0xA00, total
size is unchanged, and neither file is currently a parseable NCCH
(no `NCCH` magic at 0x100; the vendored ctrtool reports "input file
type was undetermined" for both). No copy of the former `bf1b2607…`
live-tree CXI survives anywhere in the tree (every `.cxi` in the
tree was hashed by Lane G). Which process performed the 23:23:38
UTC rewrite, and why, is **not explained by any record, log, or
script in the tree** — Lane G does not speculate beyond this.

**2. B2 preserved-copy path — the `module-stream/superseded/…`
claim is wrong.** The B2 verdict above states the audited CXI
`b3255011…` was "hash re-verified in both preserved copies
(`module-stream/superseded/…` and Package #6's SD copy,
identical)". The Package #6 SD copy is indeed `b3255011…`
(re-verified by Lane G). But
`module-stream/superseded/pre-s5-ladder-b3255011.cxi` currently
hashes to
`e9f4ef8e26bbc1bf208e7c3d1e6a34f63ec31c71946ec43cc9f669b68fb791d8`
(388,096 B) — **not** `b3255011…`, despite its filename. The
genuine preserved copy of the audited CXI is at
`lanes/s5-ladder-module/recovered/pre-s5-ladder-b3255011.cxi` —
hash-verified by Lane G today to exactly
`b32550117699e384c92669466c02a934c7416e093d257eb499f486c270c79da5`
(388,096 B). (The s5-readme cleanroom copy,
`lanes/s5-readme/cleanroom/module-stream/3dscapture.cxi`, also
re-verifies to `b3255011…`.)

**What the `superseded/` file actually is:** it is not documented
anywhere in the records as anything else — the only mentions of
the `e9f4ef8e…` hash in the tree are Lane E's VERIFICATION.md and
SHIFT7-QUEUE.md. Lane G's byte-level comparison against the
genuine audited CXI shows it is **not a different build**: its
first 0x800 bytes are byte-identical to the genuine CXI's own
exheader region (genuine offsets 0x200–0xA00), and every byte from
offset 0x800 to end-of-file is byte-identical to the genuine
audited CXI. It is the same audited build's bytes with the header
region mangled by the same 23:23:38 UTC write event described
above — as it stands it is not a valid NCCH and must not be used
as a preserved copy of anything. The B2 SVC conclusion itself
(0x02 PRESENT / 0x55 ABSENT on the audited `b3255011…`) is
unaffected: it rests on the RSF and on genuine copies of the
audited binary, both of which still verify.

*Lane G changed no package, zip, or binary; nothing ran on a
console. This note and the parallel notes in
`test-package-6/PACKAGE-6.md` and `lanes/s6-svccheck/SVCCHECK.md`
are the only edits.*

---
**HEAL NOTE — 2026-12-13, Shift 7 coordinator (after Lane I):** Both files mangled by the unexplained 23:23:38 UTC write event have been RESTORED and hash-verified. module-stream/3dscapture.cxi is again bf1b2607… (Lane I reproduced it byte-identically from current module-stream source in a scratch clean-room build — the loss was fully recoverable). module-stream/superseded/pre-s5-ladder-b3255011.cxi is again the genuine b3255011…, restored from lanes/s5-ladder-module/recovered/. The mangled bytes are preserved forensically at lanes/s7-forensics/ (with REBUILD.md). The write event itself remains UNEXPLAINED — no record, log, or script in the tree accounts for it. The correction notes above describe the interim state accurately for the window in which it held.
