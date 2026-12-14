# BRANCH MAP — Test Package #5 outcomes → pre-built action (Shift 7, Lane B)

**Date:** 2026-12-13. **Home:** `~/workspace/3ds-capture/lanes/s7-branches/`
**Input:** probe2's branch structure (PROBE2-IMPL.md §2/§3/§5), the
per-PATH triage table (`lanes/s2-triage/PROBE2-TRIAGE-ADDENDUM.md`
§2/§3), the DSP branch table (`lanes/s2-audioprobe/AUDIO-PROBE.md`
§3, AUDIO-DESIGN.md §1/§9), the O1–O9 base tree
(`lanes/s2-triage/DRY-RUN.md`).

**Hard constraints honoured throughout:** nothing ran on a console;
nothing was packaged into a test package; §0 absolute — every
artifact below is SD-only by source-level check, zero NAND, no
replacement of stock anything, Option B stands and Option A is not
re-proposed anywhere in this lane's output.

**How to use this map:** when `app-probe.log` lands, find the row
whose *activating log lines* match (read the `PATH` lines and the
`DSP VERDICT` line, not just `PROBE VERDICT outcome=`), then do
what the row says. Rows are combinations, not single paths — a
real log will match one capture row **and** one DSP row.

---

## Capture rows

| # | Outcome | Activating log lines (in `app-probe.log`) | Pre-built | Brief-only / action |
|---|---|---|---|---|
| B1 | **bit-31 window wins** (regs + pixels) | `PATH name=bit31-regs result=WORKS` **and** `PATH name=bit31-pixels result=WORKS` | **Streamer CXI with real bit-31 capture** — `bit31-window/tree/3dscapture.cxi` (392,192 B, sha256 `16765c51…`, verify_cxi PASS) + §0 source check (`bit31-window/S0-CHECK.md`) + host-proven conversion (`shared/`) | Packaging checklist in `bit31-window/README.md` (audit round, boot-log fix, perf pass, CXI-vehicle gate — all still owed) |
| B1b | bit-31 regs WORKS, pixels DENIED | `PATH name=bit31-regs result=WORKS` + `PATH name=bit31-pixels result=DENIED reason=frame-all-zero` | — | Desk action in BRANCH-MAP §Notes-1: check census/SEL choice from the log's own lines; **no artifact activates**. If static or GX worked, that row governs instead. |
| B2 | **static window wins** (static-only) | `PATH name=static-window result=WORKS` + bit31-pixels not WORKS (+ bit31-regs WORKS — discovery dependency) | **Streamer CXI with static-window capture + read-only StaticMapping RSF line** — `static-window/tree/3dscapture.cxi` (392,192 B, sha256 `10d75908…`, verify_cxi PASS, ctrtool confirms `StaticMapping: 0x1F000000-0x1F5FFFFF:r`) + `static-window/S0-CHECK.md` | Packaging checklist in `static-window/README.md`. If bit31-pixels *also* WORKS, prefer B1 (no exheader delta); this stays the fallback. |
| B3a | gsp-info WORKS, redundant | `PATH name=gsp-info result=WORKS` + any pixel path WORKS | — | **No action.** Record as second discovery route (session record). |
| B3b | **gsp-info is the only discovery** | `PATH name=gsp-info result=WORKS` + `gsp-info-xcheck … match=yes` + bit31-regs not WORKS | Scaffold: `gsp-info/capture_gspinfo.c` (complete discovery fn, compile-checked clean) | **Cold-executable brief:** `gsp-info/BRIEF.md` — gated on Nate's `gsp::Gpu` grant decision (streamer exheader has none; grant changes are never lane-made). Pairs with B2's pixel path. |
| B4a | GX WORKS, redundant | `PATH name=gx-transfer result=WORKS` + any direct-read path WORKS | — | **No action.** Record GX as fallback mechanism. |
| B4b | **GX-only** | `PATH name=gx-transfer result=WORKS reason=transfer-nonzero` + no direct-read path WORKS | Scaffold: `gx-transfer/capture_gx.c` (probe2 V6 machinery behind `capture.h`, compile-checked clean) | **Cold-executable brief:** `gx-transfer/BRIEF.md` — same `gsp::Gpu` grant gate as B3b, plus Flush/Invalidate SVC lines, plus a measurement-first hardware run (GPU-right coexistence). |
| B4c | GX FAULTED (queue-timeout) | `PATH name=gx-transfer result=FAULTED reason=queue-timeout` | — | Desk-only (BRIEF §B4c): read `src_kind=`; bit31-window source ⇒ revised-probe question, static/formula source ⇒ report to Nate. GX unproven, not disproven. No build. |
| B5 | **backdoor-only** | `PATH name=backdoor result=WORKS` + bit31-pixels / static-window / gx-transfer all not-WORKS | — (by design — the backdoor is app-only and never becomes the CXI plan) | **Decision-packet brief:** `backdoor-only/BRIEF.md` — assembles Nate's three options (CXI-vehicle probe run [recommended] / app-shaped product / stop Phase 1). No lane build on activation. Corroboration sub-case (backdoor + bit31 both WORKS, `match_window64=yes`) is B1, not this row. |
| B6 | **all-denied** (complete log, nothing WORKS; O1/O2/O5) | All six `PATH` lines present, none WORKS; `PROBE VERDICT fb_access=none` | Configs: `all-denied/configs/config-desk-recheck.txt` (`V1,V2,V5,V8`), `config-dsp-only.txt` (`V7,V8`) — single-line diffs vs Package #5's config, diff-verified | **Brief:** `all-denied/BRIEF.md` — Phase-1-stops conclusion, desk-work order (classify by regs `reason=`; offsets cross-check; **no memory scanning**). Re-runs only on Nate's word. |
| B7 | **truncated / faulted mid-battery** (O8) | No `PATH` lines, no `PROBE VERDICT`; last `PROBE2 try=` line names the step (incl. log ending at the V9 `POINT OF NO RETURN` line) | Configs: `truncated-faulted/configs/config-skip-{V2,V3,V4,V9}.txt` — one per fault site, single-line diffs, diff-verified | **Brief:** `truncated-faulted/BRIEF.md` — per-fault-site table (what faulted, what evidence still stands, NOT-REPORTED discipline). Never re-run unchanged; re-runs only on Nate's word. |

## DSP row (independent of the capture row)

| # | Outcome | Activating log line | Pre-built / done | Brief / action |
|---|---|---|---|---|
| D1 | V7 PASS-CANDIDATE (app vehicle) | `DSP VERDICT tap=READABLE branch=C1-PASS-CANDIDATE` | **B2 SVC check executed:** `dsp-audio/B2-CHECK.md` — `QueryMemory` present, `Flush/InvalidateProcessDataCache` (84/85) **absent** from the streamer exheader ⇒ named Nate decision, ready to bundle | `dsp-audio/BRIEF.md` D1: record the drift pair, prep (not package) the sysmodule-vehicle qualifying run, bundle B1/B2/B4 decisions for Nate. **Not a build unlock** — app vehicle + no sound arranged cannot be the qualifying yes (AUDIO-DESIGN §1). |
| D2 | V7 COUNTER-ONLY / UNPROVEN-STATIC | `DSP VERDICT … branch=C1-COUNTER-ONLY` / `C1-UNPROVEN-STATIC` | — | Decision packet only: a `dsp::DSP`-grant probe variant needs Nate's C2 decision before it is even built (`dsp-audio/BRIEF.md` D2). |
| D3 | V7 DENIED | `DSP VERDICT tap=DENIED branch=C1-FAIL` | — | Record; weak (app-vehicle) evidence; sysmodule run still decides, prior lowered (`dsp-audio/BRIEF.md` D3). |
| D4 | V7 FAULTED (log ends in DSP step) | last line is a `DSP try=`/`DSP read` line, no DSP VERDICT | Config: `all-denied/configs/config-dsp-only.txt` | `dsp-audio/BRIEF.md` D4. Rest of the battery's verdicts stand. |
| D5 | V7 SKIPPED | `DSP VERDICT tap=SKIPPED branch=not-run` | — | Impossible under Package #5's `probe_paths=all`; if seen, the card's config was not Package #5's — say so in triage. |

## §Vehicle — the caveat that gates B1/B2 packaging (read once)

Every Package #5 verdict is the **app vehicle's** (Homebrew
Launcher grants). The triage addendum is explicit that the CXI
vehicle needs its own result before the sysmodule design relies on
any path. Two facts shape that run: (1) it launches under the
Option B shape (launcher + `pm:app` LaunchTitle), and (2) probe2's
existing CXIs carry program ID `00040130000caa01` — the retired
TID that PM **panics** on under LaunchTitle (MECHANISM.md §3.1).
So the CXI-vehicle run's prep includes a **re-TID build of probe2**
(new TID ending `02`-class, e.g. the next free `00040130000caaXX`
— a build-lane task with its own audit of the one-line RSF change)
before any CXI probe package exists. This is prep work for the
post-verdict session, named here so it is never discovered
mid-session. The streamer CXIs in B1/B2 already carry the correct
`…caa02` identity.

## Notes-1 (B1b desk action)

bit31-regs WORKS + bit31-pixels DENIED (`frame-all-zero`): from the
log, check (a) the V1-supplement census line for `label=bit31-vram`
(`mapped=` value), (b) the SEL values in the `bit31-regs` line vs
the A0/A1 pair — a wrong SEL pick reads the inactive (possibly
blank) buffer; (c) whether static-window or GX in the same log
read the *same* address nonzero (if yes, the address is live and
the bit-31 pixel VA specifically is the problem → B2/B4b governs).
No new probe and no memory scan; if (a)–(c) are inconclusive the
row closes as "path not proven, do not design on it" (addendum §2).

## Audit status summary (honest)

- **Pre-built CXIs (B1, B2): §0 source-level check done by the
  building lane (`S0-CHECK.md` in each folder); NOT independently
  audited.** A full AUDIT-1/AUDIT-4-form round by a non-building
  lane is owed before either may be packaged. Neither has run on
  a console; neither is in any test package.
- **Scaffolds (B3b, B4b):** compile-checked only; no binary exists;
  the §0 treatment they need is specified inside their briefs.
- **Configs (B6, B7, D4):** text files, diff-verified against
  Package #5's config; they change which probe steps run, nothing
  else; they are not packages.
- **B2-CHECK (D1):** a completed desk check, evidence = `stream.rsf`
  vs `probe2.rsf` (RSF→exheader mapping is makerom-deterministic);
  an audit lane can re-verify from kernel-capability descriptors.

## Branches where neither pre-build nor new brief was needed

- **B3a / B4a (redundant-path WORKS):** the correct action is
  "record, do nothing" — stated in the rows above; a brief would
  be ceremony.
- **D5:** an impossibility flag, one line in the DSP table.
Everything else has either an artifact, a scaffold + brief, a
brief, or pre-built configs, per the rows.

---

## Note — 2026-12-13 (Shift 7, Lane F refill): Lane B vehicle flag — probe2 CXI retired TID

The probe2 CXIs carry the retired TID `…caa01`; `pm:app` LaunchTitle panics on that TID. A re-TID probe2 build is required before any CXI-vehicle confirmation can be made with probe2. Do not treat the existing probe2 CXIs as a valid CXI vehicle until that re-TID build exists.
